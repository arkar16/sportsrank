"""Paired comparison of normal vs t(14) errors and three-year vs expanding scales."""
import numpy as np

from . import diagnostics, intervals, metrics, panel, shape, study, uncertainty


def check_controls(pooled, sport):
    """Lock both controls to the previous interval study before reading comparisons."""
    targets = {
        "cfb": ((6.10889992, .532863355, .180022070), (6.08983474, .531912079, .179708087)),
        "cbb": ((4.34018049, .530488404, .179268680), (4.33987476, .530475098, .179263087)),
    }
    for name, expected in zip(shape.CONTROLS, targets[sport], strict=True):
        d = pooled[name]
        actual = d["wis"][0], d["scores"]["loss"][0], d["scores"]["brier"][0]
        if not np.allclose(actual, expected, atol=5e-9, rtol=0):
            raise ValueError(f"Unexpected {sport} {name} control")


def _contrast(g, test, reference, blocks, exact=None):
    result = {}
    for k in ("wis", "loss", "brier"):
        delta = test[k] - reference[k]
        primary = exact is not None and k != "brier"
        family = shape.FAMILY if primary else 1
        result[k] = metrics.differences(g, delta, blocks, family)
        if primary:
            tail = .025 / family
            result[k]["exact"] = exact.quantiles(delta, [tail, 1-tail])
    return result


def compare(g, sport):
    m, y, actual = g.margin.to_numpy(), g.win.to_numpy(), g.actual.to_numpy()
    if ((actual == 0).any() or not np.array_equal(actual > 0, y) or g.game_id.duplicated().any()
            or not g.year.between(panel.VALIDATION, panel.LAST[sport]).all()):
        raise ValueError("Invalid distribution cohort")
    blocks, exact = metrics.Blocks(g), metrics.ExactSeasons(g.year)
    fixed = np.full(len(g), panel.SD[sport])
    long, short = g["expanding"].to_numpy(), g.recent.to_numpy()
    q = intervals.quantiles(sport)
    err, season = actual - m, g.year.to_numpy()
    groups = diagnostics.groups(g, sport)
    groups.update({"Before 2020": season < 2020, "2020–24": (season >= 2020) & (season <= 2024),
                   "After 2024": season > 2024})
    raw, pooled, years, slices = {}, {}, {}, {}
    for name, scale in zip(shape.CONTROLS + shape.MODELS, (fixed, long, long, short, short), strict=True):
        normal = name in ("Normal", "Recent normal")
        r = shape.normal(m, err, scale) if normal else uncertainty.grade(sport, m, err, scale, q)
        if name == "Fixed" and not np.array_equal(g.p, r["p"]):
            raise ValueError("Changed archived probabilities")
        r["brier"], r["loss"] = metrics.errors(y, r["p"])
        raw[name] = r
        pooled[name] = uncertainty._summarize(r, y, blocks)
        for year in np.unique(season):
            years.setdefault(int(year), {})[name] = uncertainty._groups(r, season == year, err, scale)
        for k, mask in groups.items():
            slices.setdefault(k, {})[name] = uncertainty._groups(r, mask, err, scale)
        if name == "RMSE scale":
            check_controls(pooled, sport)

    def coverage(name):
        return {k: r["coverage"][0] for k, r in pooled[name]["ranges"].items()}

    changes = {}
    for name in shape.MODELS:
        baseline, prior = [_contrast(g, raw[name], raw[ref], blocks, exact) for ref in shape.CONTROLS]
        ranges = intervals.advances(baseline["wis"], prior["wis"], coverage(name), coverage("Fixed"))
        odds = shape.odds_advance(baseline["loss"], prior["loss"], baseline["brier"]["mean"])
        changes[name] = dict(fixed=baseline, prior=prior, ranges=ranges, odds=odds)
    paired = {f"{a} minus {b}": _contrast(g, raw[a], raw[b], blocks) for a, b in shape.PAIRS}
    return dict(pooled=pooled, changes=changes, paired=paired, years=years, slices=slices,
                points=diagnostics.margin_scores(actual, m))


def run(data=study.DATA, results=()):
    out = {}
    for sport in panel.SPORT:
        g, coverage = study.verified_panel(data, sport, results)
        scored, fits = shape.windows(g, sport)
        changed = g.copy()
        y = (changed.year == 2024) & (changed.week == 3)
        changed.loc[y, "actual"] += 60
        _, shifted = shape.windows(changed, sport)
        if (any(fits[k] != shifted[k] for k in fits if k <= 2024)
                or any(fits[2025][k] == shifted[2025][k] for k in ("expanding", "recent"))):
            raise ValueError("Window intervention failed")
        out[sport] = dict(coverage=coverage, fits=fits, digest=study.fit_digest(fits),
                          intervention=int(y.sum()), **compare(scored, sport))
    return out
