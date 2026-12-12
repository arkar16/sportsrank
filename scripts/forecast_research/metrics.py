"""Game-weighted scores and paired cluster uncertainty for fixed predictions."""
from itertools import combinations_with_replacement
from math import factorial

import numpy as np

SEED = 311312
EPS = 1e-12


def logit(p):
    p = np.clip(p, EPS, 1 - EPS)
    return np.log(p) - np.log1p(-p)


def expit(x):
    return np.exp(-np.logaddexp(0, -x))


def errors(y, p):
    y, p = np.asarray(y), np.asarray(p)
    if (y.ndim != 1 or not len(y) or y.shape != p.shape or not np.isin(y, [0, 1]).all()
            or not np.isfinite(p).all() or (p < 0).any() or (p > 1).any()):
        raise ValueError("Expected paired binary observations and finite probabilities")
    safe = np.clip(p, EPS, 1 - EPS)
    return (y - p)**2, -np.where(y, np.log(safe), np.log1p(-safe))


def auc(y, p):
    """Home win vs loss concordance with half credit for tied predictions."""
    _, inverse = np.unique(p, return_inverse=True)
    positive = np.bincount(inverse, weights=y)
    negative = np.bincount(inverse, weights=1 - y)
    return positive @ (negative.cumsum() - .5 * negative) / (positive.sum() * negative.sum())


def decile(p):
    return np.minimum((10 * p).astype(int), 9)


def ece(y, p):
    """Mean absolute gap weighted by game count in ten equal-width bands."""
    return abs(np.bincount(decile(p), weights=y-p)).sum() / len(y)


def decompose(y, p):
    """Murphy decomposition on decile means plus the exact within-band correction."""
    band = decile(p)
    size = np.bincount(band)[band]
    observed = np.bincount(band, weights=y)[band] / size
    forecast = np.bincount(band, weights=p)[band] / size
    within = (p - forecast)**2 - 2 * (p - forecast) * (y - observed)
    return dict(uncertainty=y.mean() * (1 - y.mean()), resolution=np.mean((observed - y.mean())**2),
                reliability=np.mean((forecast - observed)**2), within=within.mean())


def logistic(x, y, *, penalty=0., center=None):
    """Newton fit of a small fixed logit model, penalizing distance from center."""
    center = np.zeros(x.shape[1]) if center is None else np.asarray(center, float)
    beta = center.copy()
    for _ in range(40):
        p = expit(x @ beta)
        h = (x.T * (p * (1 - p))) @ x + penalty * np.eye(len(beta))
        step = np.linalg.solve(h, x.T @ (y - p) - penalty * (beta - center))
        beta += step
        if np.max(np.abs(step)) < 1e-10:
            return beta
    raise ValueError("Logistic fit did not converge")


def calibration(y, p):
    return logistic(np.column_stack((np.ones(len(p)), logit(p))), y)


def interval(draws, family=1):
    tail = .025 / family
    return np.quantile(draws, [tail, 1 - tail])


class Blocks:
    """Draw whole seasons or whole weeks within seasons, reusing draws across models.

    Ratio of resampled totals preserves game weighting, including for a subgroup
    whose size differs across clusters. Predictions are never refitted on draws.
    """
    def __init__(self, frame, season_draws=50_000, week_draws=4_000):
        rng = np.random.default_rng(SEED)
        years, self.year = np.unique(frame.year, return_inverse=True)
        weeks, self.week = np.unique(frame[["year", "week"]].to_numpy(), axis=0, return_inverse=True)
        self.seasons = rng.multinomial(len(years), np.full(len(years), 1 / len(years)), season_draws)
        draws = []
        for y in years:
            n = np.sum(weeks[:, 0] == y)
            draws.append(rng.multinomial(n, np.full(n, 1 / n), week_draws))
        self.weeks = np.column_stack(draws)

    def means(self, values, mask=None):
        values = np.asarray(values, float)
        if values.shape != self.year.shape or not np.isfinite(values).all():
            raise ValueError("Unpaired or nonfinite cluster scores")
        if mask is None:
            mask = np.ones_like(values, bool)
        result = []
        for ix, weights in ((self.year, self.seasons), (self.week, self.weeks)):
            sums = weights @ np.bincount(ix, weights=values * mask)
            n = weights @ np.bincount(ix, weights=mask)
            valid = n > 0
            if not valid.any():
                raise ValueError("Empty subgroup")
            result.append(sums[valid] / n[valid])
        return result


class ExactSeasons:
    """Check small-sample tails without Monte Carlo error, conditional on forecasts."""
    def __init__(self, season):
        years, self.group = np.unique(season, return_inverse=True)
        n = len(years)
        if not 2 <= n <= 10:
            raise ValueError("Exact enumeration is bounded to 2–10 seasons")
        draws = np.fromiter(combinations_with_replacement(range(n), n), dtype=(np.int16, n))
        self.counts = np.column_stack([(draws == i).sum(axis=1) for i in range(n)])
        # Unordered draws stand for n! / product(k_i!) equally likely orders.
        fact = np.array([factorial(i) for i in range(n + 1)])
        self.mass = factorial(n) // fact[self.counts].prod(axis=1)
        if self.mass.sum() != n**n:
            raise ValueError("Incomplete season enumeration")
        self.sizes = self.counts @ np.bincount(self.group)

    def quantiles(self, delta, qs):
        if np.shape(delta) != self.group.shape or not np.isfinite(delta).all():
            raise ValueError("Expected one finite score per game")
        values = (self.counts @ np.bincount(self.group, weights=delta)) / self.sizes
        order = np.argsort(values)
        index = np.searchsorted(self.mass[order].cumsum(), self.mass.sum() * np.asarray(qs))
        return values[order[index]]


def differences(frame, delta, blocks, family):
    """Negative favors candidate. Summarize paired changes and temporal stability."""
    year = np.asarray(frame.year)
    seasons, weeks = blocks.means(delta)
    by_year = np.array([delta[year == y].mean() for y in np.unique(year)])
    omitted = [delta[year != y].mean() for y in np.unique(year)]
    return dict(mean=delta.mean(), season=interval(seasons), week=interval(weeks),
                simultaneous=interval(seasons, family), wins=int((by_year < 0).sum()),
                years=len(by_year), loo=(min(omitted), max(omitted)))
