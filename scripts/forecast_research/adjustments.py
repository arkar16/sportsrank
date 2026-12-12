"""Forecast-only residual regressions. Never update rankings or feed errors back to CORS."""
from collections import Counter

import numpy as np
import pandas as pd

from cfb.cors_v1 import rounded
from . import panel

VENUE = ["site", "site_early"]
GAP = ["gap", "gap_early"]
CONTEXT = VENUE + GAP + ["site_size", "site_cross", "gap_cross"]
MODELS = {"Venue": VENUE, "Gap": GAP, "Context": CONTEXT, "Form": CONTEXT + ["form"]}
FAMILY = len(MODELS) * len(panel.SPORT)


def form(games, sd):
    """Signed prior surprises in SD units, shrunk with four zero-residual games."""
    if ((games.release <= games.week).any()
            or not pd.MultiIndex.from_frame(games[["year", "week"]]).is_monotonic_increasing):
        raise ValueError("Invalid result release or unsorted checkpoint")
    totals, counts = Counter(), Counter()
    residual = games.actual - games.margin
    pending = iter(sorted(zip(games.year, games.release, games.home, games.away, residual, strict=True)))
    event = next(pending, None)
    result = np.empty(len(games))
    for i, r in enumerate(games.itertuples()):
        while event and event[:2] <= (r.year, r.week):
            year, _, home, away, err = event
            totals[year, home] += err
            totals[year, away] -= err
            counts[year, home] += 1
            counts[year, away] += 1
            event = next(pending, None)
        h, a = (r.year, r.home), (r.year, r.away)
        result[i] = (totals[h] / (4 + counts[h]) - totals[a] / (4 + counts[a])) / sd
    return result


def features(g, sport):
    sd = panel.SD[sport]
    h, a = g.home_conf.fillna(""), g.away_conf.fillna("")
    known = (h != "") & (a != "")
    independent = h.str.contains("Indep") | a.str.contains("Indep")
    cross = known & (independent | (h != a))
    v = (g.neutral == 0).astype(float)
    d = g.gap / sd
    e = 4 / (4 + g.prior) - .25
    x = pd.DataFrame(dict(site=v, site_early=v*e, gap=d, gap_early=d*e, site_size=v*abs(d),
                          site_cross=v*cross, gap_cross=d*cross, form=form(g, sd)))
    if not np.isfinite(x.to_numpy()).all():
        raise ValueError("Nonfinite adjustment input")
    return x


def walk(games, sport):
    """Fit on strictly earlier complete seasons. Only Form sees released residuals this year."""
    if (games.empty or games.game_id.duplicated().any() or games.game_id.isna().any()
            or not games.year.between(panel.FIRST, panel.LAST[sport]).all()
            or games.year.max() < panel.VALIDATION
            or not np.isfinite(games[["actual", "margin"]].to_numpy()).all()):
        raise ValueError("Invalid study period, margin or game identity")
    sd = panel.SD[sport]
    x = features(games, sport)
    residual = (games.actual - games.margin).to_numpy()
    folds, fits = [], {}
    for year in range(panel.VALIDATION, int(games.year.max()) + 1):
        before = (games.year < year).to_numpy()
        target = (games.year == year).to_numpy()
        if not before.any() or not target.any():
            raise ValueError("Missing training or validation season")
        g = games.loc[target].copy()
        fits[year] = dict(n=int(before.sum()))
        for name, columns in MODELS.items():
            train = x.loc[before, columns].to_numpy()
            beta = np.linalg.solve(train.T @ train + 100 * np.eye(len(columns)),
                                   train.T @ residual[before])
            fits[year][name] = dict(zip(columns, beta, strict=True))
            change = x.loc[target, columns].to_numpy() @ beta
            if not np.isfinite(change).all():
                raise ValueError("Nonfinite margin adjustment")
            g[name] = [rounded(m) for m in g.margin + change.clip(-sd, sd)]
        folds.append(g)
    scored = pd.concat(folds, ignore_index=True)
    expected = games.loc[games.year >= panel.VALIDATION, "game_id"]
    if not np.array_equal(scored.game_id, expected):
        raise ValueError("Unpaired margin forecasts")
    return scored, fits
