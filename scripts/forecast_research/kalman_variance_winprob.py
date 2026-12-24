"""Walk-forward variance calibration using private observers on the v1.1 filters."""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
from types import SimpleNamespace

if __name__ == "__main__":
    os.environ["OPENBLAS_NUM_THREADS"] = "1"

import numpy as np
import pandas as pd

from cbb import cors_v1 as basketball
from cfb import cors_v1 as football
from scripts.evaluate_cors_v12_challengers import variant
from web import archive_basketball
from web.archive import _read_cfb_inputs
from . import calibration, ledger, metrics, panel, study, verify

REPORT = study.ROOT / "docs/evidence/2026-12-24-kalman-variance-calibration.md"
ARCHIVES = {
    "cfb": "c705abf38b94312e4bb62295027f9949011d86187f1d847df24490bd3d59faff",
    "cbb": "c9804222ae81777b20db8d6e77dd1f70f1004ee03c3bdd229230b010853cf3aa",
}


@dataclass(frozen=True)
class Opening:
    """Preseason only. Last two nodes are the tier pools (CFB) or tier and court (CBB)."""
    index: dict[int, int]
    mean: np.ndarray
    cov: np.ndarray
    court: np.ndarray


def _variance(cov, h, a):
    return cov[h, h] + cov[a, a] - 2 * cov[h, a]


def _football(db, games):
    seasons = _read_cfb_inputs(db)
    ids = {name: key for key, name in db.execute("SELECT school_id, canonical_name FROM schools")}
    openings, values, history = {}, {}, []
    state = football.KalmanState()

    def observe(mu, cov, obs):
        week = obs[0][0].week
        # A capped week can perform a second fit from the same prior. Count it once.
        if week not in seen:
            seen.add(week)
            if year >= panel.FIRST and year not in openings:
                initial = cov.copy()
                diag = np.arange(len(index))
                initial[diag, diag] -= week * football.SIGMA_WK**2
                openings[year] = Opening(index, mu.copy(), initial, np.full(len(index), hfa))
            for g, h, a, adjusted, noise in obs:
                if noise != football.SIGMA_G**2:
                    continue
                gap = mu[h] - mu[a]
                variance = _variance(cov, h, a)
                if year >= 1960:
                    history.append((week, adjusted - gap, variance))
                if year >= panel.FIRST:
                    key = (year, week, ids[g.home_team], ids[g.away_team])
                    if key in values:
                        raise ValueError(f"Ambiguous FBS fixture {key}")
                    values[key] = (variance, football.rounded(gap + (0 if g.neutral_site else hfa)))
        return football._fit_week(mu, cov, obs)

    replay = variant(football.replay_seasons, _fit_week=observe)
    for season in seasons:
        year = season.year
        if year > panel.LAST["cfb"]:
            break
        seen = set()
        hfa = state.hfa_est
        index = {ids[name]: i for i, (name, _) in enumerate(sorted(season.members))}
        replay([season], state=state, genesis_year=seasons[0].year)
    paired = [values[g.year, g.week, g.home, g.away] for g in games.itertuples()]
    return openings, paired, np.asarray(history)


def _basketball(db, games):
    """Observe each Monday's posterior before the NEXT update mutates its diagonal."""
    ids = {provider: key for key, provider in db.execute("SELECT school_id, provider_id FROM schools")}
    openings, values = {}, {}
    checkpoints, observations = {}, {}
    year = None

    def weekly(season, idx, effect, *args):
        nonlocal year, index, courts
        year = season["season"]
        fixtures, obs, results = basketball._weekly_games(season, idx, effect, *args)
        checkpoints.clear()
        observations.clear()
        if year >= panel.FIRST:
            index = {ids[tid]: pos for tid, pos in idx.items()}
            courts = effect.copy()
            observations.update({id(rows): cutoff for cutoff, rows in obs.items()})
        return fixtures, obs, results

    def update(mu, cov, rows, *args, **kwargs):
        if year >= panel.FIRST and year not in openings:
            openings[year] = Opening(index, mu.copy(), cov.copy(), courts + mu[-1])
        m, p = basketball._update(mu, cov, rows, *args, **kwargs)
        if year >= panel.FIRST:
            checkpoints[observations[id(rows)]] = p.copy()
        return m, p

    # Bind private wrappers, never mutate either production module's globals.
    index, courts = {}, None
    filtered = variant(basketball.iter_cors_v1_seasons, _weekly_games=weekly, _update=update)
    replay = variant(archive_basketball.replay_inputs,
                     cors_v1=SimpleNamespace(iter_cors_v1_seasons=filtered))
    inputs = (s for s in archive_basketball.season_inputs(db) if s.season.year <= panel.LAST["cbb"])
    for model in replay(inputs):
        if year < panel.FIRST:
            continue
        opening = openings[year]
        cov = opening.cov
        by_cutoff = {}
        for cp in model["rankings"]:
            cutoff = cp["cutoff_utc"]
            if cutoff in checkpoints:
                cov = checkpoints[cutoff]
            by_cutoff[cutoff] = cov
        for g in model["forecasts"]:
            h, a = (index[ids[g[k]]] for k in ("home_team_id", "away_team_id"))
            cov = by_cutoff[g["cutoff_utc"]]
            values[year, str(g["game_id"]), g["cutoff_utc"]] = (_variance(cov, h, a), g["home_margin"])
    paired = [values[g.year, str(g.provider_game_id), g.cutoff_utc] for g in games.itertuples()]
    return openings, paired, None


def reconstruct(data, sport):
    """Use the December snapshots, with the prior study's cohort and independent checks."""
    path = data / f"{sport}-archive.sqlite3"
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != ARCHIVES[sport]:
            raise ValueError(f"Expected the December 24 {sport} archive")
    with closing(panel.archive(path)) as db:
        games, coverage = panel._cohort(db, sport)
        games["margin"] = -games.home_handicap / 100
        games["actual"] = games.home_score - games.away_score
        games["win"] = (games.actual > 0).astype(int)
        games["p"] = panel.chances(games.margin, sport)
        verify.check_games(db, games[games.year >= panel.VALIDATION], sport)
        if sport == "cfb":
            games["release"] = games.week + 1
            openings, paired, history = _football(db, games)
        else:
            games["release"] = [panel.basketball_release(g.week, g.cutoff_utc, g.start_utc, g.date_only)
                                for g in games.itertuples()]
            openings, paired, history = _basketball(db, games)
    games["variance"], replay = np.asarray(paired).T
    if (not np.isfinite(games.variance).all() or (games.variance <= 0).any()
            or (games.release <= games.week).any()):
        raise ValueError("Invalid variance or result release")
    if not np.array_equal(replay, games.margin):
        raise ValueError(f"{sport}: {sum(replay != games.margin)} replay lines differ")
    return games, openings, coverage, history


def fit(train, year):
    """Project squared misses on [1, V] by nonnegative least squares."""
    if set(train.year) != set(range(panel.FIRST, year)):
        raise ValueError("Fit requires all and only prior seasons")
    x = train.variance.to_numpy()
    y = (train.actual - train.margin).to_numpy()**2
    a, b = np.linalg.lstsq(np.column_stack((np.ones(len(x)), x)), y, rcond=None)[0]
    if b < 0:
        a, b = y.mean(), 0.
    elif a < 0:
        a, b = 0., (x @ y) / (x @ x)
    return dict(n=len(y), s0=np.sqrt(a), c=b, rmse=np.sqrt(y.mean()))


def walk(games, sport):
    folds, fits = [], {}
    for year in range(panel.VALIDATION, panel.LAST[sport] + 1):
        test = games[games.year == year]
        if test.empty:
            raise ValueError(f"Missing evaluation season {year}")
        params = fits[year] = fit(games[games.year < year], year)
        sd = np.sqrt(params["s0"]**2 + params["c"] * test.variance)
        if not np.isfinite(sd).all() or (sd <= 0).any():
            raise ValueError("Invalid fitted variance")
        # Rescaling margins uses exactly the published t(14) implementation.
        scaled = panel.chances(test.margin * panel.SD[sport] / sd, sport)
        control = panel.chances(test.margin * panel.SD[sport] / params["rmse"], sport)
        folds.append(test.assign(scaled=scaled, control=control))
    return pd.concat(folds, ignore_index=True), fits


def buckets(data, width):
    rows = []
    for start in range(0, 4 * width + 1, width):
        final = start == 4 * width
        mask = data[:, 0] >= start
        if not final:
            mask &= data[:, 0] < start + width
        chunk = data[mask]
        rows.append(dict(weeks=f"{start}+" if final else f"{start}–{start+width-1}", n=len(chunk),
                         stated=chunk[:, 2].mean(), miss=chunk[:, 1].var()))
    return rows


def compare(g, sport):
    brier, loss = metrics.errors(g.win, g.p)
    new_brier, new_loss = metrics.errors(g.win, g.scaled)
    _, control = metrics.errors(g.win, g.control)
    blocks = metrics.Blocks(g)
    delta = metrics.differences(g, new_loss - loss, blocks, calibration.FAMILY)
    tail = .025 / calibration.FAMILY
    exact = metrics.ExactSeasons(g.year).quantiles(new_loss - loss, [tail, 1 - tail])
    b = metrics.differences(g, new_brier - brier, blocks, 1)
    years = {}
    for year, part in g.groupby("year"):
        ix = part.index
        years[int(year)] = dict(n=len(ix), loss=loss[ix].mean(), new_loss=new_loss[ix].mean(),
                                brier=brier[ix].mean(), new_brier=new_brier[ix].mean())
    data = np.column_stack((g.week, g.actual - g.margin, g.variance))
    return dict(n=len(g), loss=loss.mean(), brier=brier.mean(), new_loss=new_loss.mean(),
                new_brier=new_brier.mean(), delta=delta, b=b, exact=exact, years=years,
                vs_rmse=metrics.differences(g, new_loss - control, blocks, 1),
                advance=bool(calibration.advances(delta, b["mean"]) and exact[1] < 0),
                buckets=buckets(data, 3 if sport == "cfb" else 4))


def run(data=study.DATA):
    results = {}
    for sport in panel.SPORT:
        games, _, coverage, history = reconstruct(data, sport)
        scored, fits = walk(games, sport)
        results[sport] = dict(fits=fits, coverage=coverage, **compare(scored, sport))
        if history is not None:
            results[sport]["history"] = buckets(history, 3)
    return results


def render(results):
    out = ["## Paired held-out games"]
    for sport, row in results.items():
        delta, b = row["delta"], row["b"]
        out.extend([f"### {panel.SPORT[sport].title()}",
                    f"{row['n']:,} games. Lower loss in {delta['wins']}/{delta['years']} seasons. "
                    f"Family screen **{'pass' if row['advance'] else 'miss'}**.",
                    ledger.table(["Score", "Fixed", "Fitted", "Change", "Season 95%", "Week 95%", "Omit one"],
                                 [(label, f"{row[key]:.6f}", f"{row['new_'+key]:.6f}", f"{change['mean']:+.6f}",
                                   *(ledger.bounds(change[k]) for k in ("season", "week", "loo")))
                                  for key, label, change in (("loss", "Log loss", delta), ("brier", "Brier", b))]),
                    f"Bonferroni log-loss interval {ledger.bounds(delta['simultaneous'])}, "
                    f"exact {ledger.bounds(row['exact'])}. Against a refitted constant SD (prior RMSE), "
                    f"the log-loss change is {row['vs_rmse']['mean']:+.6f}, "
                    f"season 95% {ledger.bounds(row['vs_rmse']['season'])}."])
        folds = []
        for year, part in row["years"].items():
            fit_row = row["fits"][year]
            folds.append([year, fit_row["n"], part["n"], f"{fit_row['s0']:.3f}", f"{fit_row['c']:.4f}",
                          f"{part['loss']:.6f}", f"{part['new_loss']:.6f}", f"{part['new_loss']-part['loss']:+.6f}",
                          f"{part['brier']:.6f}", f"{part['new_brier']:.6f}"])
        out.append(ledger.table(["Year", "Train", "Test", "s₀", "c", "Fixed LL", "Fitted LL", "Δ LL",
                                 "Fixed Brier", "Fitted Brier"], folds))
        for period, key in [("Held-out", "buckets"), ("1960–2025 football replay", "history")]:
            if key in row:
                out.extend([f"**{period} variance in points squared**",
                            ledger.table(["Weeks", "N", "Stated V", "Miss variance", "Miss minus fixed SD²"],
                                         [(r["weeks"], r["n"], f"{r['stated']:.2f}", f"{r['miss']:.2f}",
                                           f"{r['miss']-panel.SD[sport]**2:.2f}") for r in row[key]])])
        out.append(f"Archive SHA-256 `{ARCHIVES[sport]}`")
    return "\n\n".join(out)


def main(path, run_study, render_study):
    """No cloud inputs or mutable archive connections. Only the named report is writable."""
    import argparse
    import json

    parser = argparse.ArgumentParser(description=path.stem)
    parser.add_argument("--data", type=Path, default=study.DATA)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--check", action="store_true")
    actions.add_argument("--json", action="store_true")
    args = parser.parse_args()
    results = run_study(args.data)
    if args.json:
        print(json.dumps(results, allow_nan=False, default=lambda x: x.tolist(), indent=2))
    else:
        ledger.publish(path, render_study(results), args.check)
        print(f"{'Verified' if args.check else 'Updated'} {path.name}")


if __name__ == "__main__":
    main(REPORT, run, render)
