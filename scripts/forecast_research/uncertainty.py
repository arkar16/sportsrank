"""Paired interval quality and win probability comparisons on unchanged margins."""
import hashlib

import numpy as np

from . import calibration, diagnostics, dispersion, intervals, metrics, panel, state_inputs, study


def grade(sport, margin, error, scale, q):
    if (scale.shape != margin.shape or not np.isfinite(scale).all() or (scale <= 0).any()
            or error.shape != margin.shape):
        raise ValueError("Unpaired or invalid scale")
    half = scale[:, None] * q
    score = intervals.wis(error, half)
    p = panel.chances(margin * (panel.SD[sport] / scale), sport)
    if not np.array_equal(np.sign(p - .5), np.sign(margin)):
        raise ValueError("Scale changed a pick")
    return dict(p=p, widths=2*half, wis=score, inside=abs(error[:, None]) <= half,
                below=error[:, None] < -half, above=error[:, None] > half)


def _groups(r, mask, error, scale):
    return dict(n=int(mask.sum()), rmse=np.sqrt(np.mean(error[mask]**2)),
                sd=scale[mask].mean(), wis=r["wis"][mask].mean(), loss=r["loss"][mask].mean(),
                brier=r["brier"][mask].mean(), coverage=r["inside"][mask].mean(axis=0).tolist())


def _summarize(r, y, blocks):
    ranges = {}
    for i, level in enumerate(intervals.LEVELS):
        ranges[level] = dict(coverage=diagnostics.estimate(r["inside"][:, i], blocks),
                             width=r["widths"][:, i].mean(), below=r["below"][:, i].mean(),
                             above=r["above"][:, i].mean())
    return dict(ranges=ranges, wis=diagnostics.estimate(r["wis"], blocks),
                scores=diagnostics.probability_scores(y, r["p"], blocks))


def _diff(g, delta, blocks, exact):
    family = dispersion.FAMILY
    tail = .025 / family
    return dict(**metrics.differences(g, delta, blocks, family),
                exact=exact.quantiles(delta, [tail, 1-tail]))


def compare(g, sport):
    if (g.game_id.duplicated().any() or not np.array_equal(g.win, g.actual > 0)
            or (g.actual == 0).any() or not g.year.between(panel.VALIDATION, panel.LAST[sport]).all()):
        raise ValueError("Invalid uncertainty cohort")
    margin, y = g.margin.to_numpy(), g.win.to_numpy()
    error = g.actual.to_numpy() - margin
    blocks, exact = metrics.Blocks(g), metrics.ExactSeasons(g.year)
    q = intervals.quantiles(sport)
    raw, pooled, years, slices, changes = {}, {}, {}, {}, {}
    masks = diagnostics.groups(g, sport)
    season = g.year.to_numpy()
    for name in dispersion.CONTROLS + dispersion.MODELS:
        scale = g[name].to_numpy()
        r = raw[name] = grade(sport, margin, error, scale, q)
        r["brier"], r["loss"] = metrics.errors(y, r["p"])
        if name == "Fixed" and not np.array_equal(g.p, r["p"]):
            raise ValueError("Baseline probability changed")
        pooled[name] = _summarize(r, y, blocks)
        for year in np.unique(season):
            years.setdefault(int(year), {})[name] = _groups(r, season == year, error, scale)
        for k, mask in masks.items():
            slices.setdefault(k, {})[name] = _groups(r, mask, error, scale)

    def coverage(name):
        return {k: v["coverage"][0] for k, v in pooled[name]["ranges"].items()}

    base = raw["Fixed"]
    control = metrics.differences(g, raw["RMSE scale"]["wis"] - base["wis"], blocks, 1)
    for name in dispersion.MODELS:
        r = raw[name]
        fixed = _diff(g, r["wis"] - base["wis"], blocks, exact)
        nested = _diff(g, r["wis"] - raw["RMSE scale"]["wis"], blocks, exact)
        loss = _diff(g, r["loss"] - base["loss"], blocks, exact)
        brier = metrics.differences(g, r["brier"] - base["brier"], blocks, 1)
        changes[name] = dict(wis=fixed, nested=nested, loss=loss, brier=brier,
                             ranges=intervals.advances(fixed, nested, coverage(name), coverage("Fixed")),
                             odds=bool(calibration.advances(loss, brier["mean"])))
    return dict(pooled=pooled, years=years, slices=slices, changes=changes, control=control,
                points=diagnostics.margin_scores(g.actual.to_numpy(), margin))


def sensitivity(games, sport, primary, alternative):
    """Change only the uncertainty input. The center, observed games and clocks stay fixed."""
    test, _ = dispersion.walk(games.assign(variance=alternative), sport)
    if not test.game_id.equals(primary.game_id):
        raise ValueError("Changed sensitivity cohort")
    err = (primary.actual - primary.margin).to_numpy()
    q = intervals.quantiles(sport)
    output = {}
    for k in dispersion.MODELS:
        pair = [grade(sport, primary.margin.to_numpy(), err, g[k].to_numpy(), q) for g in (primary, test)]
        ll = [metrics.errors(primary.win, r["p"])[1] for r in pair]
        output[k] = dict(wis=(pair[1]["wis"] - pair[0]["wis"]).mean(), loss=(ll[1] - ll[0]).mean(),
                         max_p=abs(pair[1]["p"] - pair[0]["p"]).max())
    return output


def run(data=study.DATA, results=()):
    report = {}
    for sport in panel.SPORT:
        g, coverage = study.verified_panel(data, sport, results)
        v, clean, impact = state_inputs.recover(data / f"{sport}-archive.sqlite3", sport, g)
        scored, fits = dispersion.walk(g.assign(variance=v), sport)
        alt = sensitivity(g, sport, scored, clean) if clean is not None else {}
        paired = np.column_stack((g.game_id, np.rint(v * 1e6))).astype("<i8")
        digest = study.fit_digest(dict(states=hashlib.sha256(paired.tobytes()).hexdigest(), folds=fits))
        report[sport] = dict(fits=fits, coverage=coverage, intervention=impact, sensitivity=alt,
                             digest=digest, **compare(scored, sport))
    return report
