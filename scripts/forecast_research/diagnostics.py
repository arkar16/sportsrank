"""Descriptive checks on archived margins, probabilities and temporal stability."""
import numpy as np

from . import metrics, panel


def margin_scores(actual, margin):
    if (actual.shape != margin.shape or not len(actual)
            or not np.isfinite(actual).all() or not np.isfinite(margin).all()):
        raise ValueError("Expected paired finite margins")
    error = actual - margin
    return dict(mae=abs(error).mean(), rmse=np.sqrt(np.mean(error**2)), bias=error.mean(),
                correct=int(np.sum(actual * margin > 0)),
                decided=int(np.sum((actual != 0) & (margin != 0))))


def estimate(values, blocks, mask=None, transform=lambda x: x):
    seasons, _ = blocks.means(values, mask)
    point = values if mask is None else values[mask]
    return [transform(point.mean()), *metrics.interval(transform(seasons))]


def probability_scores(y, p, blocks):
    """Point, lower and upper 95% limits. Keep non-linear diagnostics clustered."""
    brier, loss = metrics.errors(y, p)
    scores = dict(brier=estimate(brier, blocks), loss=estimate(loss, blocks))
    n = blocks.seasons.shape[1]
    gaps = np.bincount(10 * blocks.year + metrics.decile(p), weights=y-p,
                       minlength=10*n).reshape(n, 10)
    totals = blocks.seasons @ np.bincount(blocks.year)
    ece = abs(blocks.seasons @ gaps).sum(axis=1) / totals
    scores["ece"] = [metrics.ece(y, p), *metrics.interval(ece)]

    def diagnostics(yy, pp):
        return np.array([metrics.auc(yy, pp), *metrics.calibration(yy, pp)])

    # Delete-one-season jackknife. t critical values for the 9 and 10
    # season panels avoid pretending the thousands of fixtures are iid.
    critical = {9: 2.306004, 10: 2.262157}[n]
    full = diagnostics(y, p)
    omitted = np.array([diagnostics(y[blocks.year != i], p[blocks.year != i]) for i in range(n)])
    half = critical * np.sqrt(n - 1) * omitted.std(axis=0)
    for key, val, h in zip(("auc", "intercept", "slope"), full, half, strict=True):
        scores[key] = [val, val-h, val+h]
    return scores


def slice_scores(g, mask, blocks):
    """Keep one home-oriented row and flip only the favorite-gap diagnostic."""
    y, p = g.win.to_numpy(), g.p.to_numpy()
    actual, m = g.actual.to_numpy(), g.margin.to_numpy()
    brier, loss = metrics.errors(y[mask], p[mask])
    result = margin_scores(actual[mask], m[mask])
    picks = mask & (m != 0)
    result.update(n=int(mask.sum()), forecast=p[mask].mean(), observed=y[mask].mean(),
                  gap=estimate(y-p, blocks, mask), bias=estimate(actual-m, blocks, mask),
                  favorite=(.5 + abs(p[picks] - .5)).mean(),
                  favorite_gap=estimate((y-p)*np.sign(m), blocks, picks),
                  brier=brier.mean(), loss=loss.mean())
    return result


def groups(g, sport):
    early, middle = (3, 8) if sport == "cfb" else (4, 12)
    regular = g.week <= (13 if sport == "cfb" else 12)
    flag = g.postseason == 1
    site = g.neutral == 0
    large = abs(g.margin) >= 1.5 * panel.SD[sport]
    independent = np.zeros(len(g), bool)
    if sport == "cfb":
        independent = (g.home_conf.str.contains("Independent", na=False)
                       | g.away_conf.str.contains("Independent", na=False))
    masks = {
        "2017–20": g.year <= 2020, "2021+": g.year >= 2021,
        "Omit 2020–21": ~g.year.isin([2020, 2021]),
        "Early": g.week <= early, "Middle": g.week.between(early + 1, middle),
        "Late": g.week > middle, "0–1 prior games": g.prior <= 1,
        "2+ prior games": g.prior >= 2,
        "Non-neutral": site, "Home favorite": site & (g.margin > 0),
        "Road favorite": site & (g.margin < 0), "Neutral": ~site,
        "Large mismatch": large, "Other margins": ~large,
        "Conference": g.conference == 1, "Nonconference": (g.conference == 0) & ~independent,
        "Conference unknown": g.conference == -1,
        "Regular subset": regular & ~flag, "Postseason flag": flag,
        "Phase uncertain": ~regular & ~flag,
    }
    if sport == "cfb":
        masks["Independent involved"] = independent
    return {name: np.asarray(mask, bool) for name, mask in masks.items() if mask.any()}
