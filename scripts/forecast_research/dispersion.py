"""Earlier-season models for the variance of errors around a fixed CORS line."""
from collections import Counter

import numpy as np
import pandas as pd

from . import panel

CONTROLS = ("Fixed", "RMSE scale")
MODELS = ("Add", "State", "Context")
FAMILY = len(MODELS) * len(panel.SPORT) * 3
REFERENCE = {"cfb": 50., "cbb": 140.}


def scoring_environment(games, sport):
    """Mean of two shrunk, centered prior totals. Only released games count."""
    if ((games.release <= games.week).any()
            or not pd.MultiIndex.from_frame(games[["year", "week"]]).is_monotonic_increasing):
        raise ValueError("Invalid release order")
    counts, totals = Counter(), Counter()
    centered = games.home_score + games.away_score - REFERENCE[sport]
    events = iter(sorted(zip(games.year, games.release, games.home, games.away, centered, strict=True)))
    event = next(events, None)
    feature = np.empty(len(games))
    for i, g in enumerate(games.itertuples()):
        while event and event[:2] <= (g.year, g.week):
            year, _, home, away, total = event
            for team in (home, away):
                counts[year, team] += 1
                totals[year, team] += total
            event = next(events, None)
        feature[i] = sum(totals[g.year, t] / (4 + counts[g.year, t]) for t in (g.home, g.away))
    return feature / (2 * panel.SD[sport])


def _features(g, sd):
    if not np.isfinite(g.variance).all() or (g.variance <= 0).any():
        raise ValueError("Expected positive finite pregame variance")
    return np.column_stack((np.ones(len(g)), g.variance / sd**2,
                            np.minimum(abs(g.margin) / sd, 3), g.environment))


def predict(train, target, sport):
    if train.empty or target.empty or train.year.max() >= target.year.min():
        raise ValueError("Fit on earlier complete seasons only")
    sd = panel.SD[sport]
    train_x, test_x = _features(train, sd), _features(target, sd)
    err = (train.actual - train.margin).to_numpy()
    scale = np.sqrt((err**2).mean())
    fits = dict(n=len(train), scale=scale)
    widths = {"Fixed": np.full(len(target), sd), "RMSE scale": np.full(len(target), scale),
              "Add": np.sqrt(sd**2 + target.variance.to_numpy())}
    for name, size in (("State", 2), ("Context", 4)):
        x = train_x[:, :size]
        penalty = np.diag([0.] + [25.] * (size - 1))
        beta = np.linalg.solve(x.T @ x + penalty, x.T @ ((err/sd)**2))
        ratio = test_x[:, :size] @ beta
        fits[name] = dict(beta=beta.tolist(), lower=int((ratio < .5).sum()), upper=int((ratio > 2.5).sum()))
        widths[name] = sd * np.sqrt(ratio.clip(.5, 2.5))
    if not all(np.isfinite(w).all() and (w > 0).all() for w in widths.values()):
        raise ValueError("Invalid predictive scale")
    return widths, fits


def walk(games, sport):
    if (games.empty or games.game_id.duplicated().any() or games.game_id.isna().any()
            or not games.year.between(panel.FIRST, panel.LAST[sport]).all()
            or games.year.max() < panel.VALIDATION
            or not np.array_equal(games.actual, games.home_score - games.away_score)):
        raise ValueError("Invalid study sample or inconsistent scores")
    g = games.assign(environment=scoring_environment(games, sport))
    fits, parts = {}, []
    for year in range(panel.VALIDATION, int(g.year.max()) + 1):
        target = g[g.year == year]
        widths, fits[year] = predict(g[g.year < year], target, sport)
        parts.append(target.assign(**widths))
    scored = pd.concat(parts, ignore_index=True)
    if not np.array_equal(scored.game_id, g.loc[g.year >= panel.VALIDATION, "game_id"]):
        raise ValueError("Unpaired uncertainty forecasts")
    return scored, fits
