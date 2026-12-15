"""Pregame, partially pooled venue calibration and matched reliability gaps."""
import numpy as np
import pandas as pd

from . import metrics, panel

SITES = ("Home favorite", "Road favorite", "Neutral")
FAMILY = 2 * len(panel.SPORT)


def bands(confidence):
    if not np.isfinite(confidence).all() or not ((.5 <= confidence) & (confidence <= 1)).all():
        raise ValueError("Expected favorite confidence from .5 through 1")
    return np.searchsorted(np.arange(55, 100, 5)/100, confidence, side="right")


def overlap(confidence, won, a, b, blocks):
    """Use all games in each shared season × confidence cell, downweighting the larger side."""
    if (not a.shape == b.shape == won.shape == confidence.shape == blocks.year.shape
            or a.dtype != bool or b.dtype != bool or (a & b).any() or not a.any() or not b.any()
            or not np.isin(won, [0, 1]).all() or (confidence[a | b] == .5).any()):
        raise ValueError("Invalid group overlap")
    residual = won - confidence
    cell = 10 * blocks.year + bands(confidence)
    size = blocks.seasons.shape[1] * 10
    counts, means = [], []
    for mask in (a, b):
        n = np.bincount(cell[mask], minlength=size)
        total = np.bincount(cell[mask], weights=residual[mask], minlength=size)
        counts.append(n)
        means.append(total / np.maximum(n, 1))
    weight = np.minimum(*counts)
    yearly = weight.reshape(-1, 10).sum(axis=1)
    years = int(np.count_nonzero(yearly))
    if years < 2:
        raise ValueError("Insufficient common support")
    changes = (weight * (means[0] - means[1])).reshape(-1, 10).sum(axis=1)
    samples = blocks.seasons @ yearly
    totals = blocks.seasons @ changes
    valid = samples > 0
    limits = metrics.interval(totals[valid] / samples[valid])
    return dict(total=[int(n.sum()) for n in counts], supported=[int(n[weight > 0].sum()) for n in counts],
                cells=int(np.count_nonzero(weight)), years=years, weight=int(weight.sum()),
                raw=residual[a].mean()-residual[b].mean(),
                matched=[changes.sum()/weight.sum(), *limits])


def sites(g):
    if (not g.neutral.isin([0, 1]).all() or not np.isfinite(g.p).all()
            or not ((g.p > 0) & (g.p < 1)).all()):
        raise ValueError("Invalid venue or probability")
    return np.where(g.neutral == 1, 2, (g.p < .5).astype(int))


def _slopes(z, y, site, pooled):
    # Profiling out the unpenalized common slope leaves a penalty on
    # distance from the mean of the three site coefficients.
    x = np.eye(3)[site] * z[:, None]
    penalty = 25 * (np.eye(3) - np.ones((3, 3))/3)
    beta = np.full(3, pooled)
    for _ in range(40):
        p = metrics.expit(x @ beta)
        h = (x.T * (p * (1-p))) @ x + penalty
        step = np.linalg.solve(h, x.T @ (y-p) - penalty @ beta)
        beta += step
        if abs(step).max() < 1e-10:
            return beta
    raise ValueError("Venue calibration failed to converge")


def predict(train, target):
    if (train.empty or target.empty or not np.isfinite(train.year).all()
            or not np.isfinite(target.year).all() or train.year.max() >= target.year.min()):
        raise ValueError("Fit only on earlier seasons")
    ix, iy = sites(train), sites(target)
    z, out = metrics.logit(train.p.to_numpy()), metrics.logit(target.p.to_numpy())
    y = train.win.to_numpy()
    if not np.isin(y, [0, 1]).all() or not z.any():
        raise ValueError("Expected informative training games")
    temperature = metrics.logistic(z[:, None], y)[0]
    beta = _slopes(z, y, ix, temperature)
    clipped = beta.clip(.35, 2.)
    predictions = {"Temperature": metrics.expit(temperature * out),
                   "Pooled": metrics.expit(clipped[iy] * out)}
    if (not np.isfinite(beta).all() or any(not np.array_equal(np.sign(p - .5), np.sign(out))
                                           for p in predictions.values())):
        raise ValueError("Invalid venue calibration or changed winner")
    return predictions, dict(n=len(train), temperature=temperature, common=beta.mean(),
                             slopes=beta.tolist(), clipped=int(np.sum(beta != clipped)))


def walk(g, sport):
    if (g.empty or g.game_id.duplicated().any() or g.game_id.isna().any()
            or not g.year.between(panel.FIRST, panel.LAST[sport]).all()
            or g.year.max() < panel.VALIDATION):
        raise ValueError("Invalid venue cohort")
    parts, fits = [], {}
    for year in range(panel.VALIDATION, int(g.year.max()) + 1):
        test = g[g.year == year]
        values, fits[year] = predict(g[g.year < year], test)
        parts.append(test.assign(**values))
    out = pd.concat(parts, ignore_index=True)
    if not np.array_equal(out.game_id, g.loc[g.year >= panel.VALIDATION, "game_id"]):
        raise ValueError("Unpaired venue predictions")
    return out, fits
