"""Measure independent ratings and their complementarity to the archived CORS panel."""
import hashlib

import numpy as np

from . import adjustments, diagnostics, independent, metrics, panel, spreads, study


def disagreement(g, sport):
    """Descriptive groups fixed on the original pair of lines, before outcomes."""
    product = g.Ridge.to_numpy() * g.margin.to_numpy()
    # The half-SD threshold is inclusive, even for 8.03 minus 0.53.
    far = np.rint(100 * abs(g.Ridge - g.margin).to_numpy()) >= 50 * panel.SD[sport]
    return {"Same pick": product > 0, "Opposite picks": product < 0, "Far apart": far, "Closer lines": ~far}


def intervention(games, sport, lines, scored, weights):
    """Reverse one result and input order. Hold the archived CORS signal fixed."""
    changed = games.copy()
    row = changed[(changed.year == 2024) & (changed.week == 3)].iloc[0]
    changed.at[row.name, "actual"] *= -1
    replay = independent.replay(changed.iloc[::-1], sport).iloc[::-1].reset_index(drop=True)
    test, revised = independent.blend(changed, replay)

    def before(g):
        return (g.year < 2024) | ((g.year == 2024) & (g.week < row.release))

    prior = before(games).to_numpy()
    if (not lines[prior].equals(replay[prior])
            or not scored.loc[before(scored), "Blend"].equals(test.loc[before(test), "Blend"])
            or any(revised[y] != w for y, w in weights.items() if y <= 2024)):
        raise ValueError("Pregame boundary failure")
    moved = {k: int(((lines[k] != replay[k]) & (games.year == 2024).to_numpy()).sum())
             for k in ("Elo", "Ridge")}
    if not all(moved.values()):
        raise ValueError("No change after result release")
    return dict(pre_release=int(prior.sum()), **moved)


def run(data=study.DATA, results=()):
    out = {}
    for sport in panel.SPORT:
        games, coverage = study.verified_panel(data, sport, results)
        lines = independent.replay(games, sport)
        g, weights = independent.blend(games, lines)
        impact = intervention(games, sport, lines, g, weights)
        paired = disagreement(g, sport)
        masks = diagnostics.groups(g, sport) | paired
        scores = spreads.compare(g, sport, independent.MODELS, independent.FAMILY, masks)
        blocks = metrics.Blocks(g)
        groups = {k: diagnostics.slice_scores(g, mask, blocks) for k, mask in paired.items()}
        order = {k: diagnostics.margin_scores(g.actual.to_numpy(), g[column].to_numpy())
                 for k, column in (("Archived", "gap"), ("Elo", "Elo_gap"), ("Ridge", "Ridge_gap"))}

        # A descriptive contrast with the earlier residual study, never a blend input.
        form, _ = adjustments.walk(games, sport)
        if not form.game_id.equals(g.game_id):
            raise ValueError("Unpaired Form forecasts")
        contrast = spreads.change(g, g.Blend.to_numpy(), form.Form.to_numpy(), blocks, 1)
        corr = np.corrcoef(g.Ridge - g.margin, form.Form - g.margin)[0, 1]
        # Fingerprint the paired, ordered game IDs and four rounded outputs without
        # serializing any game, team rating or intermediate state into the report.
        cents = np.rint(100 * lines.drop(columns="game_id").to_numpy())
        values = np.column_stack((lines.game_id, cents)).astype("<i8")
        fingerprint = hashlib.sha256(values.tobytes()).hexdigest()
        fits = dict(weights=weights, replay=fingerprint)
        out[sport] = dict(coverage=coverage, fits=fits, digest=study.fit_digest(fits),
                          intervention=impact, rating_order=order, disagreement=groups,
                          contrast=contrast, correlation=corr, **scores)
    return out
