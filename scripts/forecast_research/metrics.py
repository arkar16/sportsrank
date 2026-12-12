"""Game-weighted scores and paired cluster uncertainty for fixed predictions."""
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


def ece(y, p):
    """Mean absolute gap weighted by game count in ten equal-width bands."""
    band = np.minimum((10 * p).astype(int), 9)
    return abs(np.bincount(band, weights=y-p)).sum() / len(y)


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


def differences(frame, delta, blocks, family):
    """Negative favors candidate. Summarize paired changes and temporal stability."""
    year = np.asarray(frame.year)
    seasons, weeks = blocks.means(delta)
    by_year = np.array([delta[year == y].mean() for y in np.unique(year)])
    omitted = [delta[year != y].mean() for y in np.unique(year)]
    return dict(mean=delta.mean(), season=interval(seasons), week=interval(weeks),
                simultaneous=interval(seasons, family), wins=int((by_year < 0).sum()),
                years=len(by_year), loo=(min(omitted), max(omitted)))
