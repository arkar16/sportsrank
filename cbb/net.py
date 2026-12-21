"""Independent estimate of men's NCAA NET using @bchare's 2026–27 model."""

from dataclasses import dataclass
from typing import Iterable

import numpy as np

MODEL_VERSION = "net-est-v2"
MIN_COVERAGE = 0.95


@dataclass(frozen=True)
class NetGameInput:
    game_id: int
    home_team_id: int
    away_team_id: int
    home_score: int
    away_score: int
    neutral_site: bool
    home_fga: int | None = None
    home_orb: int | None = None
    home_tov: int | None = None
    home_fta: int | None = None
    away_fga: int | None = None
    away_orb: int | None = None
    away_tov: int | None = None
    away_fta: int | None = None


@dataclass(frozen=True)
class NetTeamRating:
    team_id: int
    rank: int
    combined_score: float
    efficiency: float
    efficiency_rank: int
    value: float
    value_rank: int
    games_played: int
    box_score_games: int
    wab: float
    wab_rank: int
    net_off_eff: float
    net_def_eff: float


@dataclass(frozen=True)
class NetEstimate:
    model_version: str
    ratings: dict[int, NetTeamRating]
    ordered: tuple[NetTeamRating, ...]
    games_counted: int
    box_score_games: int
    missing_box_score_games: int
    hca_eff: float
    hca_val: float
    bubble_pythag: float


class InsufficientCoverage(ValueError):
    """Keep the last good estimate if either coverage check fails."""


def possessions(fga: int, orb: int, tov: int, fta: int) -> float:
    if any(type(v) is not int or v < 0 for v in (fga, orb, tov, fta)):
        raise ValueError("Expected nonnegative integer box scores")
    count = fga - orb + tov + .475 * fta
    if count <= 0 or not np.isfinite(count):
        raise ValueError("Expected positive possessions")
    return count


def _ridge(centered, mean, y):
    target_mean = y.mean(axis=0)
    beta = np.linalg.solve(centered.T @ centered + np.eye(centered.shape[1]), centered.T @ (y - target_mean))
    return beta, target_mean - mean @ beta


def _efficiency(n, rows):
    x = np.zeros((2 * len(rows), 2 * n + 1))
    margins = np.empty(len(x))
    scoring = np.empty((len(x), 2))
    for i, (home, away, site, margin, home_eff, away_eff) in enumerate(rows):
        j = 2 * i
        x[j, home] = x[j, n + away] = x[j + 1, away] = x[j + 1, n + home] = 1
        x[j:j + 2, -1] = site, -site
        margins[j:j + 2] = margin, -margin
        scoring[j] = home_eff, away_eff
        scoring[j + 1] = away_eff, home_eff
    # Center once for both fits, leaving their intercepts unpenalized.
    mean = x.mean(axis=0)
    x -= mean
    beta, intercept = _ridge(x, mean, margins)
    # WAB fits offense and defense together, without NET's site indicator.
    components, means = _ridge(x[:, :-1], mean[:-1], scoring)
    return beta[:n] + intercept, beta[-1], components[:n] + means


def _pythag(off, defense):
    # Scale before exponentiation to keep extreme synthetic scores finite.
    scale = np.maximum(off, defense)
    scored, allowed = (off / scale) ** 11.5, (defense / scale) ** 11.5
    return scored / (scored + allowed)


def _log5_credit(bubble, off, defense, site):
    # Opponent's probability of beating the reference team, from our site.
    if site == 1:
        attack, defend, pb = .987, 1.013, min(bubble * 1.013, 1 - 1e-12)
    elif site == -1:
        attack, defend, pb = 1.013, .987, max(bubble * .987, 1e-12)
    elif site == 0:
        attack, defend, pb = 1., 1., np.clip(bubble, 1e-12, 1 - 1e-12)
    else:
        raise ValueError("Expected home (+1), neutral (0), or away (-1)")
    opponent = _pythag(off * attack, defense * defend)
    win = opponent * (1 - pb)
    return win / (win + pb * (1 - opponent))


def game_wab_credit(bubble_pythag: float, opp_off_eff: float, opp_def_eff: float,
                    site: int, won: bool) -> float:
    """Estimated NCAA WAB for one result using a fitted snapshot's opponent pair."""
    return float(_log5_credit(bubble_pythag, opp_off_eff, opp_def_eff, site)) - (not won)


def _wab(efficiencies, ranks, results):
    n = len(ranks)
    off, defense = np.maximum(efficiencies, 1e-6).T
    strength = _pythag(off, defense)
    # Teams are already in ID order. Tied NET ranks get the same strength.
    ladder = np.argsort(-strength, kind="stable")
    bubble = strength[ladder[min(54, n - 1)]]
    assigned = ladder[np.minimum(ranks - 1, n - 1)]
    off, defense = off[assigned], defense[assigned]

    credit = {site: _log5_credit(bubble, off, defense, site) for site in (1, 0, -1)}
    totals = np.zeros(n)
    for home, away, site, home_won in results:
        totals[home] += credit[site][away] - (not home_won)
        totals[away] += credit[-site][home] - home_won
    return totals, float(bubble), off, defense


def _newton(x, y, weights):
    """Weighted logistic loss plus ||theta||² / (2 C), with C=10."""
    theta = np.zeros(x.shape[1])
    penalty = np.eye(len(theta)) / 10
    if not all(np.isfinite(a).all() for a in (x, y, weights)):
        raise ValueError("Non-finite logistic input")

    def loss(t):
        z = x @ t
        return weights @ (np.logaddexp(0, z) - y * z) + (t @ t) / 20

    for _ in range(80):
        p = np.exp(-np.logaddexp(0, -(x @ theta)))
        grad = x.T @ (weights * (p - y)) + theta / 10
        if np.max(np.abs(grad)) < 1e-10:
            return theta
        hessian = x.T @ ((weights * p * (1 - p))[:, None] * x) + penalty
        step = np.linalg.solve(hessian, grad)
        before = loss(theta)
        if not np.isfinite(before) or not np.isfinite(step).all():
            raise ValueError("Non-finite NET Newton step")
        # Near the optimum the predicted decrease can be smaller than a loss ulp.
        tolerance = 8 * np.spacing(before)
        scale = 1.
        while scale > 2.**-40:
            trial = theta - scale * step
            if loss(trial) <= before - 1e-4 * scale * (grad @ step) + tolerance:
                theta = trial
                break
            scale *= .5
        else:
            raise ValueError("NET line search failed")
    raise ValueError("NET Newton iteration did not converge")


def _value(counts, rows):
    n = len(counts)
    x = np.zeros((2 * (len(rows) + n), n + 2))
    y = np.empty(len(x))
    weights = np.ones(len(x))
    for i, (home, away, site, won) in enumerate(rows):
        j = 2 * i
        x[j, home], x[j, away], x[j, -1] = 1, -1, site
        x[j + 1] = -x[j]
        y[j:j + 2] = won, not won
    for i, count in enumerate(counts):
        pair = slice(2 * (len(rows) + i), 2 * (len(rows) + i + 1))
        x[pair, i], x[pair, n] = 1, -1  # shared ZZZ_FICTIONAL
        y[pair] = 0, 1
        weights[pair] = count / 30
    theta = _newton(x, y, weights)
    return theta[:n], theta[-1]


def _ranks(values):
    # Numerical roundoff can otherwise break symmetric schedules.
    scores = np.round(values, 12)
    return np.searchsorted(np.sort(-scores), -scores) + 1


def estimate_net(games: Iterable[NetGameInput], *, min_box_score_coverage: float = MIN_COVERAGE) -> NetEstimate:
    games = sorted(games, key=lambda g: g.game_id)
    if not 0 <= min_box_score_coverage <= 1:
        raise ValueError("Coverage must be between zero and one")
    if len({g.game_id for g in games}) != len(games):
        raise ValueError("Duplicate game ID")
    teams = sorted({t for g in games for t in (g.home_team_id, g.away_team_id)})
    index = {t: i for i, t in enumerate(teams)}
    counts = [0] * len(teams)
    boxes = counts.copy()
    results, validated = [], []
    for g in games:
        home, away = index[g.home_team_id], index[g.away_team_id]
        if (home == away or g.home_score == g.away_score or
                any(type(s) is not int or s < 0 for s in (g.home_score, g.away_score))):
            raise ValueError(f"Invalid final {g.game_id}")
        site = 0 if g.neutral_site else 1
        results.append((home, away, site, g.home_score > g.away_score))
        counts[home] += 1
        counts[away] += 1
        box = (g.home_fga, g.home_orb, g.home_tov, g.home_fta, g.away_fga, g.away_orb, g.away_tov, g.away_fta)
        if any(v is None for v in box):
            if any(v is not None and (type(v) is not int or v < 0) for v in box):
                raise ValueError("Invalid partial box score")
            continue
        hp, ap = possessions(*box[:4]), possessions(*box[4:])
        margin = 100 * (g.home_score / hp - g.away_score / ap)
        validated.append((home, away, site, margin, 100 * g.home_score / hp, 100 * g.away_score / ap))
        boxes[home] += 1
        boxes[away] += 1
    missing = boxes.count(0)
    if not games or missing or len(validated) / len(games) < min_box_score_coverage:
        raise InsufficientCoverage(f"{len(validated)}/{len(games)} games with boxes, {missing} teams without boxes")
    eff, hca_eff, efficiencies = _efficiency(len(teams), validated)
    value, hca_val = _value(counts, results)
    combined = .3 * eff + .7 * value
    if not np.isfinite(combined).all() or not np.isfinite([hca_eff, hca_val]).all():
        raise ValueError("Non-finite NET estimate")
    ranks, er, vr = map(_ranks, (combined, eff, value))
    wab, bubble, off, defense = _wab(efficiencies, ranks, results)
    if not np.isfinite(wab).all():
        raise ValueError("Non-finite Estimated NCAA WAB")
    wab_rank = _ranks(wab)
    ratings = {t: NetTeamRating(t, int(ranks[i]), float(combined[i]), float(eff[i]), int(er[i]),
                               float(value[i]), int(vr[i]), counts[i], boxes[i], float(wab[i]), int(wab_rank[i]),
                               float(off[i]), float(defense[i]))
               for i, t in enumerate(teams)}
    ordered = tuple(sorted(ratings.values(), key=lambda r: (r.rank, r.team_id)))
    return NetEstimate(MODEL_VERSION, ratings, ordered, len(games), len(validated), len(games) - len(validated),
                       float(hca_eff), float(hca_val), bubble)
