"""Two independent game-only ratings and a prior-season blend (#315)."""
from collections import defaultdict
from math import exp, floor, pi, sqrt

import numpy as np
import pandas as pd

from . import panel

SITE = {"cfb": 3., "cbb": 3.5}
INPUTS = ["game_id", "year", "week", "release", "home", "away", "neutral", "actual"]
MODELS = ("Elo", "Ridge", "Blend")
FAMILY = 2 * len(MODELS)


def rounded(value):
    """Round half away, suppressing solver noise below 5e-12 points at a tie."""
    cents = floor(round(abs(float(value))*100, 9) + .5)
    return (-cents if value < 0 else cents) / 100


def _ridge(history, prior):
    """Solve only for teams in released results. Unobserved teams keep their prior."""
    if not history:
        return prior.copy()
    ids = sorted({team for home, away, _ in history for team in (home, away)})
    index = {team: i for i, team in enumerate(ids)}
    lhs = 4 * np.eye(len(ids))
    rhs = 4 * np.array([prior.get(team, 0.) for team in ids])
    for home, away, net in history:
        i, j = index[home], index[away]
        lhs[i, i] += 1
        lhs[j, j] += 1
        lhs[i, j] -= 1
        lhs[j, i] -= 1
        rhs[i] += net
        rhs[j] -= net
    fit = np.linalg.solve(lhs, rhs)
    return prior | dict(zip(ids, fit, strict=True))


def _season(fixtures, sport, elo, prior):
    sd = panel.SD[sport]
    scale = sd * sqrt(3) / pi
    starts, releases = defaultdict(list), defaultdict(list)
    for r in fixtures.itertuples():
        starts[r.week].append(r)
    history, rows = [], []
    ridge = prior.copy()
    for week in sorted(set(starts) | set(fixtures.release)):
        # Each Elo residual uses that game's own forecast, even if an
        # intervening result has already moved the current rating.
        for r, site, q in releases[week]:
            gain = .2 * sd * (float(r.actual > 0) - q)
            elo[r.home] = elo.get(r.home, 0.) + gain
            elo[r.away] = elo.get(r.away, 0.) - gain
            history.append((r.home, r.away, r.actual - site))
        if releases[week]:
            ridge = _ridge(history, prior)
        for r in starts[week]:
            site = 0. if r.neutral else SITE[sport]
            a = elo.get(r.home, 0.) - elo.get(r.away, 0.)
            b = ridge.get(r.home, 0.) - ridge.get(r.away, 0.)
            q = 1 / (1 + exp(-(a+site)/scale))
            rows.append((r.game_id, rounded(a + site), rounded(b + site), rounded(a), rounded(b)))
            releases[r.release].append((r, site, q))
    return rows, elo, ridge


def replay(games, sport):
    """No CORS, market or season-end inputs. Return rows in original fixture order."""
    data = games[INPUTS].sort_values(["year", "week", "game_id"])
    if (data.empty or not np.isfinite(data.to_numpy()).all() or data.game_id.duplicated().any()
            or not data.year.between(panel.FIRST, panel.LAST[sport]).all()
            or not data.neutral.isin([0, 1]).all() or (data.home == data.away).any()
            or (data.release <= data.week).any() or (data.actual == 0).any()):
        raise ValueError("Invalid replay identity, clock or result")
    rows, elo, ridge, last = [], {}, {}, None
    for year, fixtures in data.groupby("year"):
        if last != year - 1:
            elo, ridge = {}, {}
        predictions, final_elo, final_ridge = _season(fixtures, sport, elo, ridge)
        rows.extend(predictions)
        # Membership is used only after the final release to carry into the
        # next season. A returning team absent last year starts at zero.
        played = set(fixtures.home) | set(fixtures.away)
        elo = {t: .7 * final_elo[t] for t in played}
        ridge = {t: .8 * final_ridge[t] for t in played}
        last = year
    frame = pd.DataFrame(rows, columns=["game_id", "Elo", "Ridge", "Elo_gap", "Ridge_gap"])
    paired = games[["game_id"]].merge(frame, on="game_id", how="left", validate="1:1")
    if len(frame) != len(games) or not np.isfinite(paired.to_numpy()).all():
        raise ValueError("Unpaired or nonfinite replay output")
    return paired


def blend(games, predictions):
    """Fit one convex weight on paired out-of-season predictions, starting in 2010."""
    if (games.game_id.duplicated().any() or not np.array_equal(games.game_id, predictions.game_id)
            or not np.isfinite(predictions.Ridge).all()):
        raise ValueError("Expected paired independent predictions")
    g = games.merge(predictions, on="game_id", validate="1:1", how="left")
    diff = (g.Ridge - g.margin).to_numpy()
    residual = (g.actual - g.margin).to_numpy()
    weights, parts = {}, []
    for year in range(panel.VALIDATION, int(g.year.max()) + 1):
        fit = g.year.between(2010, year-1).to_numpy()
        target = g.year == year
        if not fit.any() or not target.any():
            raise ValueError("Missing blend history or target season")
        x = diff[fit]
        denom = x @ x
        w = float(np.clip(x @ residual[fit] / denom, 0., 1.)) if denom else 0.
        weights[year] = w
        forecast = g.loc[target, "margin"] + w * diff[target]
        parts.append(g[target].assign(Blend=[rounded(m) for m in forecast]))
    scored = pd.concat(parts, ignore_index=True)
    if not np.array_equal(scored.game_id, games.loc[games.year >= panel.VALIDATION, "game_id"]):
        raise ValueError("Unpaired blend output")
    return scored, weights
