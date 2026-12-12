"""Separate venue, gap, schedule and form errors on archived forecasts (#313)."""
from contextlib import closing

import numpy as np

from . import adjustments, diagnostics, metrics, panel, references, spreads, study


def overlap(g, sport):
    """Attribute squared error once per game even when the descriptive slices overlap."""
    sparse, large = g.prior <= 1, abs(g.margin) >= 1.5 * panel.SD[sport]
    old, new = g.actual - g.margin, g.actual - g.Form
    rows = {}
    for a, left in (("0–1 prior", sparse), ("2+ prior", ~sparse)):
        for b, right in (("large", large), ("other", ~large)):
            mask = left & right
            rows[f"{a}, {b}"] = dict(n=int(mask.sum()), bias=old[mask].mean(), adjusted=new[mask].mean(),
                                      saved=(old[mask]**2 - new[mask]**2).sum(),
                                      rmse=np.sqrt((new[mask]**2).mean()) - np.sqrt((old[mask]**2).mean()))
    if not np.isclose(sum(row["saved"] for row in rows.values()), (old**2 - new**2).sum()):
        raise ValueError("Overlapping groups")
    return rows


def intervention(games, scored, fits, sport):
    """Change one score only. Other archived CORS inputs deliberately stay frozen."""
    changed = games.copy()
    row = changed[(changed.year == 2024) & (changed.week == 3)].iloc[0]
    changed.at[row.name, "actual"] += 60
    changed["win"] = (changed.actual > 0).astype(int)
    replay, revised = adjustments.walk(changed, sport)
    if not scored.game_id.equals(replay.game_id) or revised[2024] != fits[2024]:
        raise ValueError("Target year outcomes entered the fit")
    early = (scored.year < 2024) | ((scored.year == 2024) & (scored.week < row.release))
    for name in adjustments.MODELS:
        allowed = ((scored.year == 2024) & ~early & (name == "Form")) | (scored.year > 2024)
        if not scored.loc[~allowed, name].equals(replay.loc[~allowed, name]):
            raise ValueError("Pregame boundary failure")
    affected = int(((scored.year == 2024) & (scored.Form != replay.Form)).sum())
    if not affected:
        raise ValueError("Intervention had no effect after release")
    return dict(pre_release=int(early.sum()), later=affected)


def market(g, lines):
    matched = np.isfinite(lines)
    if matched.sum() != 6758:
        raise ValueError("Unexpected matched market cohort")
    paired = g[matched].assign(Market=lines[matched])
    actual = paired.actual.to_numpy()
    baseline = paired.margin.to_numpy()
    report = {}
    blocks = metrics.Blocks(paired)
    for name in ["Archived", *adjustments.MODELS, "Market"]:
        m = baseline if name == "Archived" else paired[name].to_numpy()
        scores = diagnostics.margin_scores(actual, m)
        report[name] = dict(**scores, change=spreads.change(paired, m, baseline, blocks, 1))
    if (round(report["Market"]["rmse"], 4), round(report["Archived"]["rmse"], 4)) != (15.5159, 16.0316):
        raise ValueError("Market reference does not reproduce")
    return report


def run(data=study.DATA, results=()):
    out = {}
    for sport in panel.SPORT:
        games, coverage = study.verified_panel(data, sport, results)
        g, fits = adjustments.walk(games, sport)
        intervention_counts = intervention(games, g, fits, sport)
        masks = diagnostics.groups(g, sport)
        scores = spreads.compare(g, sport, adjustments.MODELS, adjustments.FAMILY, masks)
        nested = spreads.change(g, g.Form.to_numpy(), g.Context.to_numpy(), metrics.Blocks(g), 1)
        # Market quotes and game credits enter only after predictions are fixed.
        with closing(panel.archive(data / f"{sport}-archive.sqlite3")) as db:
            references.check_credits(db, sport)
            if sport == "cfb":
                scores["market"] = market(g, references.market_lines(db, g))
        rating_order = diagnostics.margin_scores(g.actual.to_numpy(), g.gap.to_numpy())
        out[sport] = dict(fits=fits, digest=study.fit_digest(fits), coverage=coverage, nested=nested,
                          intervention=intervention_counts, overlap=overlap(g, sport),
                          rating_order=rating_order, **scores)
    return out
