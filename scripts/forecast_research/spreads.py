"""Game-weighted and paired evaluation of forecast margins with fixed win odds."""
import numpy as np

from . import diagnostics, metrics, panel


def picks(actual, candidate, reference):
    new, old = candidate != 0, reference != 0
    common = new & old
    right, was_right = candidate * actual > 0, reference * actual > 0
    return dict(common=int(common.sum()), gains=int((common & right & ~was_right).sum()),
                losses=int((common & was_right & ~right).sum()),
                added=int((new & ~old).sum()), dropped=int((old & ~new).sum()))


def advances(rmse, mae, loss):
    return bool(rmse["mean"] <= -.02 and rmse["simultaneous"][1] < 0
                and 3 * rmse["wins"] >= 2 * rmse["years"] and mae <= 0 and loss <= 0)


def change(games, candidate, reference, blocks, family):
    """Compare RMSE, taking a separate root for each side of each paired draw."""
    actual = games.actual.to_numpy()
    if np.shape(candidate) != actual.shape or np.shape(reference) != actual.shape:
        raise ValueError("Unpaired forecast margins")
    new, old = (actual - candidate)**2, (actual - reference)**2
    season, week = [np.sqrt(a) - np.sqrt(b) for a, b in
                    zip(blocks.means(new), blocks.means(old), strict=True)]
    year = games.year.to_numpy()

    def delta(mask):
        return np.sqrt(new[mask].mean()) - np.sqrt(old[mask].mean())

    years = np.unique(year)
    omitted = [delta(year != y) for y in years]
    return dict(mean=delta(slice(None)), season=metrics.interval(season), week=metrics.interval(week),
                simultaneous=metrics.interval(season, family), loo=[min(omitted), max(omitted)],
                wins=sum(int(delta(year == y) < 0) for y in years), years=len(years))


def _summary(actual, m, brier, loss, mask):
    r = diagnostics.margin_scores(actual[mask], m[mask])
    return dict(n=int(mask.sum()), brier=brier[mask].mean(), loss=loss[mask].mean(), **r)


def compare(games, sport, names, family, masks):
    """One paired population for all methods, with separate counts for decided picks."""
    if (games.game_id.isna().any() or games.game_id.duplicated().any()
            or not games.year.between(panel.VALIDATION, panel.LAST[sport]).all()):
        raise ValueError("Invalid evaluation year or game identity")
    y, actual = games.win.to_numpy(), games.actual.to_numpy()
    if (actual == 0).any() or not np.array_equal(y, actual > 0):
        raise ValueError("Inconsistent outcomes")
    reference = games.margin.to_numpy()
    bs, ll = metrics.errors(y, games.p.to_numpy())
    blocks = metrics.Blocks(games)
    season = games.year.to_numpy()
    years = {int(year): {} for year in np.unique(season)}
    slices = {key: {} for key in masks}
    pooled, deltas = {}, {}
    for name in ["Archived", *names]:
        m = reference if name == "Archived" else games[name].to_numpy()
        p = panel.chances(m, sport)
        brier, loss = metrics.errors(y, p)
        pooled[name] = dict(**diagnostics.margin_scores(actual, m),
                            **diagnostics.probability_scores(y, p, blocks))
        for year, row in years.items():
            row[name] = _summary(actual, m, brier, loss, season == year)
        for key, mask in masks.items():
            slices[key][name] = _summary(actual, m, brier, loss, mask)
        if name == "Archived":
            if not np.array_equal(p, games.p):
                raise ValueError("Baseline conversion mismatch")
            continue
        rmse = change(games, m, reference, blocks, family)
        mae = metrics.differences(games, abs(actual-m) - abs(actual-reference), blocks, 1)
        loss_change = metrics.differences(games, loss - ll, blocks, 1)
        deltas[name] = dict(rmse=rmse, mae=mae, loss=loss_change,
                            brier=metrics.differences(games, brier - bs, blocks, 1),
                            picks=picks(actual, m, reference),
                            advance=advances(rmse, mae["mean"], loss_change["mean"]))
    return dict(pooled=pooled, deltas=deltas, years=years, slices=slices)
