"""Compare the registered venue forecasts on identical games and prior histories."""
from contextlib import closing
import hashlib

import numpy as np

from . import diagnostics, metrics, panel, references, spreads, study, team_venue, team_venue_audit
from . import team_venue_checks as checks

CONTROLS = {
    "League": ("Archived",),
    "Season host": ("Archived", "League"),
    "Live host": ("Archived", "League", "Season host"),
    "Both teams": ("Archived", "League", "Live host"),
}
FAMILY = sum(map(len, CONTROLS.values())) * len(panel.SPORT)


def exact_interval(exact, actual, new, old, family):
    """Inverse empirical CDF over all ordered season resamples, via multiplicities."""
    def rmse(m):
        totals = np.bincount(exact.group, weights=(actual - m)**2)
        return np.sqrt((exact.counts @ totals) / exact.sizes)

    return checks.bounds(exact, rmse(new) - rmse(old), family)


def advances(comparisons, mae, loss):
    """The archive threshold plus evidence for each incremental comparison."""
    return bool(spreads.advances(comparisons["Archived"], mae, loss)
                and all(max(v["exact"][1], v["simultaneous"][1]) < 0 for v in comparisons.values()))


def _comparisons(g, scores, blocks):
    exact = metrics.ExactSeasons(g.year)
    lines = {"Archived": g.margin.to_numpy(), **{k: g[k].to_numpy() for k in CONTROLS}}
    for model, controls in CONTROLS.items():
        row = scores["deltas"][model]
        comparisons = {"Archived": row["rmse"]}
        for ref in controls:
            if ref != "Archived":
                comparisons[ref] = spreads.change(g, lines[model], lines[ref], blocks, FAMILY)
            comparisons[ref]["exact"] = exact_interval(exact, g.actual.to_numpy(), lines[model],
                                                        lines[ref], FAMILY)
        row["other_controls"] = {k: v for k, v in comparisons.items() if k != "Archived"}
        row["advance"] = advances(comparisons, row["mae"]["mean"], row["loss"]["mean"])


def repeatability(games):
    """Descriptive prior and next-year association. Never used for prediction."""
    site = games[games.neutral == 0]
    error = site.actual - site.margin
    home = error.groupby([site.year, site.home]).mean().rename_axis(["year", "team"])
    away = error.groupby([site.year, site.away]).mean().rename_axis(["year", "team"])
    # The road team has the opposite signed residual. Require both roles in both years.
    signal = ((home + away) / 2).dropna().rename("raw").reset_index()
    signal["centered"] = signal.raw - signal.groupby("year").raw.transform("mean")
    pairs = signal.merge(signal.assign(year=signal.year + 1), on=["year", "team"],
                         suffixes=("", "_prior"), validate="one_to_one")
    pairs = pairs[pairs.year >= panel.VALIDATION]
    exact = metrics.ExactSeasons(pairs.year)
    years = np.unique(pairs.year)
    x, y = pairs.centered.to_numpy(), pairs.centered_prior.to_numpy()

    def means(values):
        return (exact.counts @ np.bincount(exact.group, weights=values)) / exact.sizes

    mx, my = means(x), means(y)
    draws = (means(x*y) - mx*my) / np.sqrt((means(x*x) - mx**2) * (means(y*y) - my**2))

    def corr(keep):
        return np.corrcoef(x[keep], y[keep])[0, 1]

    # Drop both adjacent transitions that share an omitted year.
    omit = [corr(~pairs.year.isin([year, year + 1])) for year in np.union1d(years, years - 1)]
    return dict(n=len(pairs), raw=pairs.raw.corr(pairs.raw_prior), centered=corr(slice(None)),
                interval=checks.bounds(exact, draws),
                omitted=[min(omit), max(omit)],
                by_year={int(year): corr(pairs.year == year) for year in years})


def _intervention(games, g, sport):
    changed = games.copy()
    row = games[(games.year == 2024) & (games.week == 3) & (games.neutral == 0)].iloc[0]
    changed.at[row.name, "actual"] += 60
    changed["win"] = (changed.actual > 0).astype(int)
    alt = team_venue.walk(changed, sport)
    same = g.year == row.year
    before = (g.year < row.year) | (same & (g.week < row.release))
    cols = [*team_venue.MODELS, "league", "preseason", "host", "visitor"]
    if (not g.game_id.equals(alt.game_id) or not g.loc[before, cols].equals(alt.loc[before, cols])
            or not g.preseason[same].equals(alt.preseason[same])):
        raise ValueError("A result crossed its forecast cutoff")
    later = int((same & (g.neutral == 0) & (g.host != alt.host)).sum())
    if not later:
        raise ValueError("No change in eligible live host terms")
    return dict(before=int(before.sum()), later=later)


def _movement(g):
    site = g[g.neutral == 0]
    summary = {}
    for model in team_venue.MODELS:
        size = (site[model] - site.margin).abs()
        summary[model] = dict(moved=int((size > 0).sum()), mean=size.mean(), p95=size.quantile(.95),
                              max=size.max(), vs_league=int((site[model] != site.League).sum()))
    return dict(n=len(site), host=int((site.host_n > 0).sum()), median=site.host_n.median(),
                both=int(((site.host_n > 0) & (site.visitor_n > 0)).sum()), models=summary)


def _fingerprints(g):
    # Keep no team or game table in the public ledger. Ignore floating-point dust.
    cols = ["game_id", "league", "preseason", "host", "visitor", "host_n", "visitor_n", *team_venue.MODELS]
    result = {}
    for year, part in g.groupby("year"):
        packed = np.rint(part[cols].to_numpy() * 1e9).astype("<i8")
        packed[part.neutral == 1, 1:7] = 0  # No venue components used on neutral ground.
        result[int(year)] = hashlib.sha256(packed.tobytes()).hexdigest()
    return result


def run(data=study.DATA, results=()):
    out = {}
    for sport in panel.SPORT:
        games, coverage = study.verified_panel(data, sport, results)
        g = team_venue.walk(games, sport)
        checked = team_venue_audit.check(games, g, sport)
        intervention = _intervention(games, g, sport)
        masks = diagnostics.groups(g, sport)
        if g.reverse.any():
            masks["Earlier reverse fixture"] = g.reverse.to_numpy()
        masks["Non-neutral conference, smaller margins"] = (
            (g.neutral == 0) & (g.conference == 1) & (abs(g.margin) < 1.5*panel.SD[sport])).to_numpy()
        scores = spreads.compare(g, sport, team_venue.MODELS, FAMILY, masks)
        blocks = metrics.Blocks(g)
        _comparisons(g, scores, blocks)
        with closing(panel.archive(data / f"{sport}-archive.sqlite3")) as db:
            references.check_credits(db, sport)
        fits = dict(sd=panel.SD[sport], league_memory=team_venue.LEAGUE_MEMORY,
                    team_memory=team_venue.TEAM_MEMORY, k=team_venue.SHRINK, cap=team_venue.CAP,
                    forecasts=_fingerprints(g))
        out[sport] = dict(coverage=coverage, checked=checked, intervention=intervention,
                          repeatability=repeatability(games), movement=_movement(g),
                          hindsight=checks.ceiling(g), roles=checks.roles(g),
                          common={model: checks.picks(g, model, blocks) for model in CONTROLS},
                          fits=fits, digest=study.fit_digest(fits), **scores)
    return out
