"""Offline preseason forecasts. Conditional on the retrospective fixture list only."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
from functools import lru_cache
import os
from statistics import NormalDist

if __name__ == "__main__":
    os.environ["OPENBLAS_NUM_THREADS"] = "1"

import numpy as np

from cbb import cors_v1 as bb
from cfb import cors_v1 as fb
from web import correlated_sim as engine
from web.render_brackets import Bracket
from . import kalman_variance_winprob as kalman
from . import ledger, metrics, panel, study

REPORT = study.ROOT / "docs/evidence/2026-12-24-one-season-one-team.md"
GRID = (0., .125, .25, .5, .75, 1., 1.5, 2.)
TRIALS, BATCH, FIT_TRIALS = 512, 32, 8192
SEED = 24122026
MODELS = ("Independent", "Shared", "Raw", "Updating")
FAMILY = (len(MODELS) - 1) * 2


@dataclass(frozen=True)
class Season:
    sport: str
    year: int
    opening: kalman.Opening
    home: np.ndarray
    away: np.ndarray
    week: np.ndarray
    release: np.ndarray
    venue: np.ndarray
    line: np.ndarray
    conference: np.ndarray
    actual: np.ndarray

    @property
    def n(self):
        return len(self.opening.index)


def schedule(db, games, sport, year, opening):
    # Once the fixture list is fixed neither any in-year spread nor a closing
    # rating, court effect or bracket participant can enter these forecasts.
    rows = []
    for g in games.itertuples():
        if g.postseason or (sport == "cbb" and g.week > 16):
            continue
        if sport == "cfb":
            league = bool(g.home_conf and g.home_conf == g.away_conf and "Independent" not in g.home_conf)
        else:
            league = g.conference_game == 1
        rows.append((g.week, g.release, opening.index[g.home], opening.index[g.away],
                     int(not g.neutral), league, g.win))
    if sport == "cfb":
        # Orient lower-tier opponents as visitors to match the filter's pool nodes.
        for w, h, a, hd, ad, neutral, won in db.execute("""
            SELECT week,home_school_id,away_school_id,home_division,away_division,neutral_site,
                   home_score>away_score FROM games
            WHERE year=? AND postseason=0 AND home_score IS NOT NULL AND away_score IS NOT NULL
              AND (home_division='fbs') != (away_division='fbs') ORDER BY game_id
        """, (year,)):
            sign = 1 if hd == "fbs" else -1
            member, tier = (h, ad) if sign == 1 else (a, hd)
            rows.append((w, w+1, opening.index[member], len(opening.index) + int(tier != "fcs"),
                         sign * int(not neutral), False, won if sign == 1 else 1-won))
    week, release, home, away, venue, league, actual = np.array(sorted(rows, key=lambda row: row[:-1]), dtype=int).T
    line = opening.mean[home] - opening.mean[away] + venue * opening.court[home]
    if (home == away).any() or (release <= week).any():
        raise ValueError("Invalid fixture or same-week result")
    return Season(sport, year, opening, home, away, week, release, venue, line, league.astype(bool),
                  actual.astype(bool))


def counts(s, winners, mask=None):
    """Team by trial. Count a fixture once and allocate exactly one win."""
    total = np.zeros((s.n, *winners.shape[1:]), dtype=np.int16)
    for teams, result in ((s.home, winners), (s.away, ~winners)):
        for i in range(s.n):
            rows = teams == i
            if mask is not None:
                rows &= mask
            total[i] += result[np.flatnonzero(rows)].sum(axis=0, dtype=np.int16)
    return total


def _static(s, trials, scales, stream):
    """Gaussian copula, same latent and game normals at all scales within a fold."""
    rng = np.random.default_rng([SEED, s.year, stream])
    sd = panel.SD[s.sport]
    h, a = s.home, s.away
    cov = s.opening.cov
    # Offseason CORS restarts with independent team priors, even for returning teams.
    if np.count_nonzero(cov) != len(cov):
        raise ValueError("Non-diagonal opening covariance")
    v = cov[h, h] + cov[a, a] - 2 * cov[h, a]
    cut = np.array([NormalDist().inv_cdf(p) for p in panel.chances(s.line, s.sport)])
    out = {c: [] for c in scales}
    for start in range(0, trials, 512):
        size = min(512, trials - start)
        shocks = rng.normal(size=(len(cov), size)) * np.sqrt(cov.diagonal())[:, None]
        shared = shocks[h] - shocks[a]
        noise = rng.normal(size=(len(h), size)) * sd
        for c in scales:
            threshold = cut * np.sqrt(sd**2 + c * v)
            wins = noise + np.sqrt(c) * shared > -threshold[:, None]
            out[c].append((counts(s, wins), counts(s, wins, s.conference)))
    return {c: tuple(np.concatenate(v, axis=1) for v in zip(*chunks)) for c, chunks in out.items()}


def _football_update(mu, cov, h, a, margin, site):
    """The simultaneous robust fit in _fit_week, solved in game space per path."""
    n = mu.shape[1] - 2
    noise = np.where(a < n, fb.SIGMA_G, np.where(a == n, fb.SIGMA_FCS, fb.SIGMA_OTHER))**2
    expected = mu[:, h] - mu[:, a] + site
    cross = cov[:, :, h] - cov[:, :, a]
    block = cross[:, h, :] - cross[:, a, :]
    diag = np.arange(len(h))
    variance = noise + block[:, diag, diag]

    def solve(observed, posterior):
        residual = observed - expected
        effective = noise * (fb.NU + residual**2 / variance) / (fb.NU + 1)
        system = block.copy()
        system[:, diag, diag] += effective
        if not posterior:
            return mu + (cross @ np.linalg.solve(system, residual)[..., None])[..., 0]
        gain = np.linalg.solve(system, cross.swapaxes(1, 2)).swapaxes(1, 2)
        return mu + (gain @ residual[..., None])[..., 0], cov - gain @ cross.swapaxes(1, 2)

    ceiling = np.maximum(fb.FCS_BLOWOUT_MARGIN, expected + fb.FCS_MARGIN_HEADROOM)
    capped = np.where((a == n) & (expected > 0), np.minimum(ceiling, margin), margin)
    m, p = solve(capped, True)
    if (capped != margin).any():
        raw = solve(margin, False)
        m[:, n] = raw[:, n] - raw[:, :n].mean(axis=1) + m[:, :n].mean(axis=1)
    return m, p


def _basketball_update(mu, cov, h, a, venue, effect, margin, spread):
    """Batch cbb.cors_v1._update in information form, including the court node."""
    n = mu.shape[1] - 2
    diag = np.arange(n)
    cov[:, diag, diag] += bb.SIGMA_WK**2
    cov[:, -1, -1] += bb.SIGMA_HFA_WK**2
    node = mu[:, h] - mu[:, a] + venue * mu[:, -1:]
    residual = margin - venue * effect - node
    noise = (bb.SIGMA_G_BASE * bb.NOISE_SCALE)**2
    v = (noise + cov[:, h, h] + cov[:, a, a] - 2*cov[:, h, a]
         + venue * (cov[:, -1, -1:] + 2*(cov[:, h, -1] - cov[:, a, -1])))
    robust = (bb.NU + 1) / (bb.NU + residual**2 / v) / noise
    share = bb.MISMATCH_SPREAD**2 / (bb.MISMATCH_SPREAD**2 + spread**2)
    p = .5 * (1 + np.tanh((margin - residual) / (2 * bb.WIN_SCALE)))
    weight = share * robust + (1 - share) * p * (1 - p) / bb.WIN_SCALE**2
    score = share * robust * residual + (1 - share) * ((margin > 0) - p) / bb.WIN_SCALE
    precision = np.linalg.inv(cov)
    delta = np.zeros_like(mu)
    for i, sign in ((h, 1), (a, -1)):
        np.add.at(delta, (slice(None), i), sign * score)
        np.add.at(precision, (slice(None), i, i), weight)
        np.add.at(precision, (slice(None), i, -1), sign * venue * weight)
        np.add.at(precision, (slice(None), -1, i), sign * venue * weight)
    np.add.at(precision, (slice(None), h, a), -weight)
    np.add.at(precision, (slice(None), a, h), -weight)
    precision[:, -1, -1] += (venue * weight).sum(axis=1)
    delta[:, -1] = (venue * score).sum(axis=1)
    posterior = np.linalg.inv(precision)
    return mu + (posterior @ delta[..., None])[..., 0], posterior


def _updating_batch(s, rng):
    """Feed back simulated scores at their permitted checkpoint, never observed outcomes."""
    mu = np.tile(s.opening.mean, (BATCH, 1))
    cov = np.tile(s.opening.cov, (BATCH, 1, 1))
    noise = rng.standard_t(14, size=(BATCH, len(s.home))) * panel.SD[s.sport] * np.sqrt(12/14)
    margins = np.empty_like(noise)
    spreads = np.empty_like(noise)
    diag = np.arange(s.n)
    for week in range(int(s.week.max()) + 1):
        ix = np.flatnonzero(s.release == week)
        if s.sport == "cfb":
            if week > 1:
                cov[:, diag, diag] += fb.SIGMA_WK**2
            if len(ix):
                h, a = s.home[ix], s.away[ix]
                mu, cov = _football_update(mu, cov, h, a, margins[:, ix], s.venue[ix]*s.opening.court[h])
        elif len(ix):
            h, a = s.home[ix], s.away[ix]
            effect = s.opening.court[h] - s.opening.mean[-1]
            mu, cov = _basketball_update(mu, cov, h, a, s.venue[ix], effect, margins[:, ix], spreads[:, ix])
        ix = np.flatnonzero(s.week == week)
        h, a = s.home[ix], s.away[ix]
        site = s.opening.court[h]
        if s.sport == "cbb":
            site = site + mu[:, -1:] - s.opening.mean[-1]
        spreads[:, ix] = mu[:, h] - mu[:, a] + s.venue[ix] * site
        # Reassign the original t margins by the updated score order. Exchangeability
        # gives every path exactly the original unconditional single-fixture law.
        order = np.argsort(spreads[:, ix] + noise[:, ix], axis=0)
        margins[order, ix] = np.sort(s.line[ix] + noise[:, ix], axis=0)
    if not np.array_equal((margins > 0).sum(axis=0), (s.line + noise > 0).sum(axis=0)):
        raise ValueError("Reordering changed a fixture's win count")
    return (margins > 0).T


def updating(s):
    rng = np.random.default_rng([SEED, s.year, 3])
    wins = np.concatenate([_updating_batch(s, rng) for _ in range(TRIALS // BATCH)], axis=1)
    return counts(s, wins), counts(s, wins, s.conference)


def _games_played(s, league=False):
    mask = s.conference if league else slice(None)
    return np.bincount(np.r_[s.home[mask], s.away[mask]], minlength=s.n)[:s.n]


def _loss(s, wins):
    # Identical half-count smoothing across all attainable win totals.
    actual = counts(s, s.actual)
    games = _games_played(s)
    hit = (wins == actual[:, None]).sum(axis=1)
    return -np.log((hit + .5) / (wins.shape[1] + .5 * (games + 1)))


def _events(s, wins, league):
    games, conf = _games_played(s), _games_played(s, True)
    return {"Unbeaten": wins == games[:, None],
            "10+" if s.sport == "cfb" else "20+": wins >= (10 if s.sport == "cfb" else 20),
            **({"6+": wins >= 6} if s.sport == "cfb" else {}),
            "0–2": wins <= 2, "League ≥75%": 4 * league >= 3 * conf[:, None]}


def _score(s, paths):
    games = _games_played(s)
    actual = _events(s, counts(s, s.actual)[:, None], counts(s, s.actual, s.conference)[:, None])
    record = dict(n=int((games > 0).sum()), fixtures=len(s.home), models={})
    for name, (wins, league) in paths.items():
        tails = {}
        for event, forecast in _events(s, wins, league).items():
            eligible = (_games_played(s, True) >= 4) if event == "League ≥75%" else games > 0
            p = forecast[eligible].mean(axis=1)
            y = actual[event][eligible, 0]
            tails[event] = dict(n=len(y), observed=int(y.sum()), expected=p.sum(), error=((p-y)**2).sum())
        record["models"][name] = dict(loss=_loss(s, wins)[games > 0].mean(), tails=tails)
    return record


def scale(history, year):
    if not history or max(history) >= year:
        raise ValueError("Select the scale strictly before the forecast season")
    return min(GRID, key=lambda c: sum(row[c] for row in history.values()))


def _evaluate(s, chosen):
    # Evaluation uses fresh random numbers and equal sample sizes for all models.
    static = _static(s, TRIALS, sorted({0., 1., *chosen.values()}), 2)
    dynamic = updating(s)
    result = {}
    for group, c in chosen.items():
        record = _score(s, {"Independent": static[0.], "Shared": static[c], "Raw": static[1.],
                            "Updating": dynamic})
        result[group] = dict(year=s.year, c=c, **record)
    return result


def _train(s):
    return {c: _loss(s, wins)[_games_played(s) > 0].sum()
            for c, (wins, _) in _static(s, FIT_TRIALS, GRID, 1).items()}


def walk(seasons, sport):
    groups = {"Football": set(), "Football without 2020": {2020}} if sport == "cfb" else {"Basketball": set()}
    histories = {key: {} for key in groups}
    folds = {key: [] for key in groups}
    jobs = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        for s in seasons:
            if s.year >= panel.VALIDATION:
                chosen = {k: scale(histories[k], s.year) for k, excluded in groups.items() if s.year not in excluded}
                jobs.append(pool.submit(_evaluate, s, chosen))
            if s.year < panel.LAST[sport]:
                row = _train(s)
                for group, excluded in groups.items():
                    if s.year not in excluded:
                        histories[group][s.year] = row
        for job in jobs:
            for key, record in job.result().items():
                folds[key].append(record)
    return folds


def _summary(folds):
    sizes = np.array([r["n"] for r in folds])
    exact = metrics.ExactSeasons(np.repeat([r["year"] for r in folds], sizes))
    tail = .025 / FAMILY
    models = {}
    for key in MODELS:
        records = [r["models"][key] for r in folds]
        losses = np.array([r["loss"] for r in records])
        base = np.array([r["models"]["Independent"]["loss"] for r in folds])
        # Whole team-seasons are the units, clustered by year (no week resampling).
        ci = exact.quantiles(np.repeat(losses - base, sizes), [tail, 1-tail])
        tails = {}
        for event in records[0]["tails"]:
            totals = {k: sum(r["tails"][event][k] for r in records)
                      for k in ("n", "observed", "expected", "error")}
            tails[event] = dict(**totals, brier=totals["error"]/totals["n"])
        models[key] = dict(loss=np.average(losses, weights=sizes),
                           delta=np.average(losses-base, weights=sizes), interval=ci,
                           better=int((losses < base).sum()), worse=int((losses > base).sum()), tails=tails)
    return dict(n=int(sizes.sum()), games=sum(r["fixtures"] for r in folds), models=models, years=folds)


def _playoff(db, s, c):
    """A path check only. No future field, selected participants or scores as inputs."""
    members = db.execute("""
        SELECT r.school_id, s.canonical_name FROM rankings r JOIN schools s USING(school_id)
        JOIN checkpoints c USING(checkpoint_id) JOIN conferences f USING(conf_id)
        WHERE c.year=? AND c.code=? AND f.name='Big Ten' ORDER BY r.rank
    """, (s.year, "W0" if s.sport == "cbb" else "PRESEASON")).fetchall()
    ix = [s.opening.index[key] for key, _ in members]
    position = {team: i for i, team in enumerate(ix)}
    games = [engine.Game(position[h], position[a], float(s.line[j]), int(s.week[j]),
                         not s.venue[j], int(s.release[j]))
             for j, (h, a) in enumerate(zip(s.home, s.away))
             if s.conference[j] and h in position and a in position]
    played = [sum(i in (g.home, g.away) for g in games) for i in range(len(ix))]
    rows = [dict(slug=str(i), canonical_name=name, rating_num=s.opening.mean[ix[i]])
            for i, (_, name) in enumerate(members)]
    size = 2 if s.sport == "cfb" else 4

    @lru_cache(maxsize=1024)
    def bracket(seeds):
        field = Bracket(s.sport, [rows[i] for i in seeds], "", ("Final",) if size == 2 else ("Semi", "Final"))
        if size == 2:
            field.match(0, 0, 1)
        else:
            field.match(1, field.match(0, 0, 3), field.match(0, 1, 2))
        return field, seeds

    def qualify(outcomes):
        wins = [0] * len(ix)
        for g, won in zip(games, outcomes, strict=True):
            wins[g.home if won else g.away] += 1
        order = sorted(range(len(ix)), key=lambda i: -wins[i] / played[i])
        return bracket(tuple(order[:size]))

    cov = s.opening.cov[np.ix_(ix, ix)]
    odds = []
    for model, scale in zip(MODELS, (0., c, 1., 1.), strict=True):
        sim = engine.simulate_correlated_season(
            games, cov, sport_slug=s.sport, trials=TRIALS, seed=SEED, postseason=qualify,
            c_team=scale, mode="updating" if model == "Updating" else "shared",
            court_variance=s.opening.cov[-1, -1])
        if not np.isclose(sum(sim.titles), 1.):
            raise ValueError("A title path lost probability mass")
        odds.append(sim.titles[0])
    return [s.year, members[0][1], len(games), size, *(f"{p:.1%}" for p in odds)]


def run(data=study.DATA):
    results = {}
    for sport in panel.SPORT:
        games, openings, _, _ = kalman.reconstruct(data, sport)
        with closing(panel.archive(data / f"{sport}-archive.sqlite3")) as db:
            seasons = [schedule(db, g, sport, int(year), openings[year]) for year, g in games.groupby("year")
                       if sport == "cfb" or (year >= 2014 and year not in (2020, 2021))]
        folds = walk(seasons, sport)
        for group, group_folds in folds.items():
            results[group] = _summary(group_folds)
        primary = results[panel.SPORT[sport].title()]
        with closing(panel.archive(data / f"{sport}-archive.sqlite3")) as db:
            primary["playoff"] = _playoff(db, seasons[-1], primary["years"][-1]["c"])
    return results


def render(results):
    out = []
    for group, row in results.items():
        out.extend([f"## {group}", f"{row['n']:,} team-seasons over {row['games']:,} fixtures.",
                    ledger.table(["Model", "Win-count LL", "Δ LL", "Better–worse years", "Family 95%"],
                                 [(k, f"{m['loss']:.5f}", f"{m['delta']:+.5f}" if k != "Independent" else "—",
                                   f"{m['better']}–{m['worse']}" if k != "Independent" else "—",
                                   ledger.bounds(m["interval"], 5) if k != "Independent" else "—")
                                  for k, m in row["models"].items()]),
                    ledger.table(["Year", "Teams", "Games", "c_team", *MODELS],
                                 [[r["year"], r["n"], r["fixtures"], r["c"],
                                   *(f"{r['models'][k]['loss']:.5f}" for k in MODELS)] for r in row["years"]]),
                    "Each model column gives the expected count and Brier score."])
        tails = []
        for event, counts_row in row["models"]["Independent"]["tails"].items():
            cells = [r["tails"][event] for r in row["models"].values()]
            tails.append([event, counts_row["n"], counts_row["observed"],
                          *(f"{c['expected']:.2f} / {c['brier']:.6f}" for c in cells)])
        out.append(ledger.table(["Record", "N", "Observed", *MODELS], tails))
    out.extend(["## Illustrative Big Ten tournament paths",
                ledger.table(["Year", "Preseason leader", "League games", "Field", *MODELS],
                             [r["playoff"] for r in results.values() if "playoff" in r])])
    return "\n\n".join(out)


if __name__ == "__main__":
    kalman.main(REPORT, run, render)
