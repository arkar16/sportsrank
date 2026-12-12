"""Change the distribution and the scale window independently, keeping the center fixed."""
from math import erfc, sqrt
from statistics import NormalDist

import numpy as np
import pandas as pd

from . import calibration, intervals, panel

CONTROLS = ("Fixed", "RMSE scale")
MODELS = ("Normal", "Recent t", "Recent normal")
FAMILY = len(panel.SPORT) * len(MODELS) * len(CONTROLS) * 2
PAIRS = (("Normal", "RMSE scale"), ("Recent normal", "Recent t"),
         ("Recent t", "RMSE scale"), ("Recent normal", "Normal"))


def windows(g, sport):
    if (g.empty or g.game_id.duplicated().any() or g.game_id.isna().any()
            or not np.isfinite(g[["margin", "actual"]].to_numpy()).all()
            or not g.year.between(panel.FIRST, panel.LAST[sport]).all()
            or g.year.max() < panel.VALIDATION or not g.year.is_monotonic_increasing
            or not np.array_equal(g.year.unique(), np.arange(panel.FIRST, g.year.max() + 1))):
        raise ValueError("Incomplete or unpaired window panel")
    fits, parts = {}, []
    squared = (g.actual - g.margin).to_numpy()**2
    for year in range(panel.VALIDATION, int(g.year.max()) + 1):
        train = (g.year < year).to_numpy()
        last = train & (g.year >= year - 3).to_numpy()
        expanding, recent = (np.sqrt(squared[mask].mean()) for mask in (train, last))
        if min(expanding, recent) <= 0 or not np.isfinite([expanding, recent]).all():
            raise ValueError("Invalid estimated scale")
        fits[year] = dict(n=int(train.sum()), recent_n=int(last.sum()), expanding=expanding, recent=recent)
        parts.append(g[g.year == year].assign(expanding=expanding, recent=recent))
    out = pd.concat(parts, ignore_index=True)
    if not np.array_equal(out.game_id, g.loc[g.year >= panel.VALIDATION, "game_id"]):
        raise ValueError("Unpaired window forecasts")
    return out, fits


def normal(margin, error, scale):
    if (scale.shape != margin.shape or error.shape != margin.shape
            or (scale <= 0).any() or not np.isfinite(scale).all()):
        raise ValueError("Expected one positive scale per game")
    q = [NormalDist().inv_cdf(1 - a/2) for a in intervals.ALPHA]
    half = scale[:, None] * q
    p = np.fromiter((erfc(-x/sqrt(2))/2 for x in margin/scale), float, count=len(scale))
    if not np.array_equal(np.sign(p - .5), np.sign(margin)):
        raise ValueError("Distribution changed a pick")
    return dict(p=p, wis=intervals.wis(error, half), widths=2*half, inside=abs(error[:, None]) <= half,
                below=error[:, None] < -half, above=error[:, None] > half)


def odds_advance(fixed, prior, brier):
    return bool(calibration.advances(fixed, brier) and prior["simultaneous"][1] < 0)
