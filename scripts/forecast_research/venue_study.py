"""Venue reliability on common season/confidence support plus one pooled calibration."""
import numpy as np

from . import calibration, diagnostics, metrics, panel, study, venue


def contrasts(g, sport, blocks):
    confidence = np.maximum(g.p, 1-g.p).to_numpy()
    won = (g.margin * g.actual > 0).to_numpy()
    neutral = (g.neutral == 1).to_numpy()
    flagged = (g.postseason == 1).to_numpy()
    regular = diagnostics.groups(g, sport)["Regular subset"]
    home = ~neutral & (g.margin > 0).to_numpy()
    road = ~neutral & (g.margin < 0).to_numpy()
    picked = (g.margin != 0).to_numpy()
    groups = {
        "Road − home": (road, home),
        "Neutral − others": (neutral, ~neutral),
        "Road − home, regular subset": (road & regular, home & regular),
        "Neutral − others, unflagged": (neutral & ~flagged, ~neutral & ~flagged),
        "Flagged − unflagged, neutral": (neutral & flagged, neutral & ~flagged),
    }
    return {k: venue.overlap(confidence, won, a & picked, b & picked, blocks)
            for k, (a, b) in groups.items()}


def _references(scores, sport):
    targets = {"cfb": ((.5328633554753, .1800220704462), (.5320498049643, .1797549856906)),
               "cbb": ((.5304884036445, .1792686798991), (.5305576550680, .1792930928387))}
    for name, expected in zip(("Archived", "Temperature"), targets[sport], strict=True):
        if not np.allclose([scores[name][k][0] for k in ("loss", "brier")], expected, atol=1e-12, rtol=0):
            raise ValueError("Prior calibration scores changed")


def compare(g, sport):
    y, m, original = g.win.to_numpy(), g.margin.to_numpy(), g.p.to_numpy()
    if ((g.actual == 0).any() or not np.array_equal(y, g.actual > 0)
            or not np.array_equal(original, panel.chances(m, sport)) or g.game_id.duplicated().any()):
        raise ValueError("Unpaired outcome or probability")
    blocks, exact = metrics.Blocks(g), metrics.ExactSeasons(g.year)
    prob = {"Archived": original, "Temperature": g.Temperature.to_numpy(), "Pooled": g.Pooled.to_numpy()}
    scores, changes, losses, briers = {}, {}, {}, {}
    for name, p in prob.items():
        if not np.array_equal(np.sign(p-.5), np.sign(m)):
            raise ValueError("Inconsistent favorite")
        scores[name] = diagnostics.probability_scores(y, p, blocks)
        briers[name], losses[name] = metrics.errors(y, p)
    _references(scores, sport)
    tail = .025 / venue.FAMILY
    for ref in ("Archived", "Temperature"):
        diff = losses["Pooled"] - losses[ref]
        brier = briers["Pooled"] - briers[ref]
        changes[ref] = dict(loss=metrics.differences(g, diff, blocks, venue.FAMILY),
                            exact=exact.quantiles(diff, [tail, 1-tail]),
                            brier=metrics.differences(g, brier, blocks, 1))
    fixed, simple = changes["Archived"], changes["Temperature"]
    advance = bool(calibration.advances(fixed["loss"], fixed["brier"]["mean"])
                   and simple["loss"]["simultaneous"][1] < 0)
    masks = diagnostics.groups(g, sport)
    for year in g.year.unique():
        masks[str(year)] = (g.year == year).to_numpy()
    slices = {}
    for k, mask in masks.items():
        selected = mask & (m != 0)
        slices[k] = dict(n=int(mask.sum()), decided=int(selected.sum()), methods={
            name: dict(loss=losses[name][mask].mean(), brier=briers[name][mask].mean(),
                       gap=((y-p)*np.sign(m))[selected].mean()) for name, p in prob.items()})
    return dict(scores=scores, changes=changes, advance=advance, slices=slices,
                matches=contrasts(g, sport, blocks),
                points=diagnostics.margin_scores(g.actual.to_numpy(), m))


def run(data=study.DATA, results=()):
    out = {}
    for sport in panel.SPORT:
        games, coverage = study.verified_panel(data, sport, results)
        g, fits = venue.walk(games, sport)
        changed = games.copy()
        chosen = (changed.year == 2024) & (changed.week == 3)
        changed.loc[chosen, "win"] = 1 - changed.win[chosen]
        changed["postseason"] = 1 - changed.postseason
        after, revised = venue.walk(changed, sport)
        early = g.year <= 2024
        if (not g.game_id.equals(after.game_id) or not g.Pooled[early].equals(after.Pooled[early])
                or any(fits[k] != revised[k] for k in fits if k <= 2024) or fits[2025] == revised[2025]):
            raise ValueError("Timing or input leakage")
        out[sport] = dict(coverage=coverage, fits=fits, digest=study.fit_digest(fits),
                          intervention=int(chosen.sum()), **compare(g, sport))
    return out
