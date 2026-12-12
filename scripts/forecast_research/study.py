"""Compare the six pre-registered alternatives on the two fixed cohorts (#312)."""
from contextlib import closing
import hashlib
import json
from pathlib import Path

import numpy as np

from . import calibration, diagnostics, metrics, panel, verify

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / ".sportsrank/study/phase2"


def source_digest(files):
    """Include relative names and contents, independent of checkout location."""
    h = hashlib.sha256()
    for f in sorted(files):
        h.update(f.encode() + b"\0" + hashlib.sha256((ROOT / f).read_bytes()).digest())
    return h.hexdigest()


def fit_digest(fits):
    # Quantize insignificant last-bit solver differences across machines.
    def stable(v):
        if isinstance(v, dict):
            return {k: stable(x) for k, x in v.items()}
        if isinstance(v, list):
            return [stable(x) for x in v]
        return round(float(v), 9) if isinstance(v, (np.floating, float)) else v

    return hashlib.sha256(json.dumps(stable(fits), sort_keys=True, allow_nan=False).encode()).hexdigest()


def verified_panel(data, sport, results=()):
    g, coverage = panel.load(data, sport)
    validation = g[g.year >= panel.VALIDATION]
    with closing(panel.archive(data / f"{sport}-archive.sqlite3")) as db:
        verify.check_games(db, validation, sport)
    verify.check_november(validation, sport)
    for result in results:
        if result["sport"] == sport:
            verify.check_cloud(validation, sport, result)
    coverage.update(delayed=int((g.release > g.week + 1).sum()),
                    delayed_validation=int((validation.release > validation.week + 1).sum()),
                    validation=len(validation), training=len(g)-len(validation))
    return g, coverage


def _season(g, changes):
    y, p = g.win.to_numpy(), g.p.to_numpy()
    brier, loss = metrics.errors(y, p)
    return dict(n=len(g), brier=brier.mean(), loss=loss.mean(), auc=metrics.auc(y, p),
                calibration=metrics.calibration(y, p), ece=metrics.ece(y, p),
                changes={k: v[g.index].mean() for k, v in changes.items()},
                **diagnostics.margin_scores(g.actual.to_numpy(), g.margin.to_numpy()))


def compare(g, sport):
    """Score fixed predictions. No model selection or refitting on bootstrap draws."""
    if not np.array_equal(g.index, np.arange(len(g))) or g.game_id.duplicated().any():
        raise ValueError("Unpaired game index")
    blocks = metrics.Blocks(g)
    exact = metrics.ExactSeasons(g.year)
    y, p = g.win.to_numpy(), g.p.to_numpy()
    actual, margin = g.actual.to_numpy(), g.margin.to_numpy()
    err = actual - margin
    correct = (actual * margin > 0).astype(float)
    brier, loss = metrics.errors(y, p)
    baseline = diagnostics.probability_scores(y, p, blocks)
    baseline.update(diagnostics.margin_scores(actual, margin),
                    mae_interval=diagnostics.estimate(abs(err), blocks),
                    rmse_interval=diagnostics.estimate(err**2, blocks, transform=np.sqrt),
                    accuracy=diagnostics.estimate(correct, blocks, margin != 0),
                    decomposition=metrics.decompose(y, p))
    masks = diagnostics.groups(g, sport)
    slices = {k: diagnostics.slice_scores(g, v, blocks) for k, v in masks.items()}
    bands = {}
    for band in np.unique(metrics.decile(p)):
        mask = metrics.decile(p) == band
        bands[int(band)*10] = dict(n=int(mask.sum()), wins=int(y[mask].sum()), p=p[mask].mean(),
                                   observed=y[mask].mean(), gap=diagnostics.estimate(y-p, blocks, mask))

    models, changes = {}, {}
    tail = .025 / calibration.FAMILY
    for name in calibration.MODELS:
        q = g[name].to_numpy()
        b, ll = metrics.errors(y, q)
        changes[name] = ll - loss
        delta = metrics.differences(g, ll - loss, blocks, calibration.FAMILY)
        models[name] = dict(
            scores=diagnostics.probability_scores(y, q, blocks),
            flattened=int(np.sum((q == .5) & (margin != 0))),
            loss=delta, brier=metrics.differences(g, b - brier, blocks, 1),
            exact=exact.quantiles(ll - loss, [tail, 1 - tail]),
            advance=bool(calibration.advances(delta, (b - brier).mean())),
            slices={k: (ll-loss)[v].mean() for k, v in masks.items()},
        )
    nested = metrics.differences(g, changes["Adaptive"] - changes["Temperature"], blocks, 1)
    years = {int(year): _season(part, changes) for year, part in g.groupby("year")}
    return dict(baseline=baseline, models=models, slices=slices, bands=bands, years=years,
                nested=nested, exact_mixes=len(exact.mass))


def run(data=DATA, results=()):
    if any(r["sport"] not in panel.SPORT for r in results):
        raise ValueError("Unknown cloud study sport")
    out = {}
    for sport in panel.SPORT:
        g, coverage = verified_panel(data, sport, results)
        scored, fits = calibration.walk(g, sport)
        out[sport] = dict(coverage=coverage, fits=fits, digest=fit_digest(fits), **compare(scored, sport))
    return out
