"""Descriptive diagnostics on frozen forecasts. Nothing here supplies a prediction."""
import numpy as np
import pandas as pd

from . import metrics, panel, team_venue


def bounds(exact, values, family=1):
    if values.shape != exact.mass.shape or not np.isfinite(values).all():
        raise ValueError("Invalid whole-season statistic")
    order = np.argsort(values)
    cumulative = exact.mass[order].cumsum()
    targets = cumulative[-1] * np.array([.025/family, 1 - .025/family])
    return values[order[np.searchsorted(cumulative, targets)]]


def picks(g, model, blocks):
    common = (g.margin != 0) & (g[model] != 0)
    delta = ((g[model] * g.actual > 0).astype(int) - (g.margin * g.actual > 0).astype(int))
    _, weeks = blocks.means(delta.to_numpy(), common.to_numpy())
    exact = metrics.ExactSeasons(g.year[common])
    net = delta[common].groupby(g.year[common]).sum()
    draws = (exact.counts @ net.to_numpy()) / exact.sizes
    family = len(team_venue.MODELS) * len(panel.SPORT)
    return dict(common=int(common.sum()), net=int(net.sum()), mean=delta[common].mean(), years=net.to_dict(),
                interval=bounds(exact, draws), simultaneous=bounds(exact, draws, family),
                week=metrics.interval(weeks))


def _slope(rows):
    # Center both the term and the team-oriented error within each season.
    rows = rows[rows.support > 0]
    xy = rows[["signal", "error"]]
    x, y = (xy - xy.groupby(rows.year).transform("mean")).to_numpy().T
    exact = metrics.ExactSeasons(rows.year)
    numerator = exact.counts @ np.bincount(exact.group, weights=x*y)
    denominator = exact.counts @ np.bincount(exact.group, weights=x*x)
    return dict(n=len(rows), mean=(x @ y)/(x @ x), interval=bounds(exact, numerator/denominator))


def roles(g):
    """Both orientations of a neutral game travel together in each whole-year draw."""
    r = g.actual - g.margin
    h = pd.DataFrame(dict(year=g.year, support=g.host_n, signal=g.host, error=r))
    a = pd.DataFrame(dict(year=g.year, support=g.visitor_n, signal=g.visitor, error=-r))
    site = g.neutral == 0
    return {"Home": _slope(h[site]), "Road": _slope(a[site]),
            "Neutral": _slope(pd.concat([h[~site], a[~site]], ignore_index=True))}


def ceiling(g):
    """An in-sample algebraic bound on reweighting the four fixed margin changes.

    Project the outcome residual onto their column space. Return only aggregate
    energy, never weights or lines. The bound says nothing about a different signal.
    """
    e = (g.actual - g.margin).to_numpy()
    x = g[list(team_venue.MODELS)].to_numpy() - g.margin.to_numpy()[:, None]
    u, s, _ = np.linalg.svd(x, full_matrices=False)
    basis = u[:, s > s.max() * max(x.shape) * np.finfo(float).eps]
    saved = np.linalg.norm(basis.T @ e)**2
    # Check the same length using the Gram matrix, without the left singular vectors.
    cross = x.T @ e
    if not np.isclose(saved, cross @ np.linalg.pinv(x.T @ x) @ cross, rtol=1e-9, atol=1e-9):
        raise ValueError("Inconsistent squared-error ceiling")
    gain = np.sqrt(e @ e / len(e)) - np.sqrt(max(0., e @ e - saved) / len(e))
    models = {}
    for name, change in zip(team_venue.MODELS, x.T, strict=True):
        cost, alignment = np.mean(change**2), 2 * np.mean(change * e)
        direct = np.mean((g.actual - g[name])**2 - e**2)
        if not np.isclose(cost - alignment, direct, rtol=0, atol=1e-10):
            raise ValueError("Squared-error decomposition failed")
        models[name] = dict(cost=cost, alignment=alignment, delta=direct)
    return dict(gain=gain, models=models)
