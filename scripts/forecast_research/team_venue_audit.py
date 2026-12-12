"""Independent batch recalculation of #326 without a running team state."""
import numpy as np

from . import panel


def check(games, scored, sport):
    """Re-select prior rows at every cutoff and compare all terms and cents."""
    validation = games[games.year >= panel.VALIDATION].sort_values(["year", "week", "game_id"])
    if not validation.reset_index(drop=True).equals(scored[list(games)].reset_index(drop=True)):
        raise ValueError("Changed fixture or archived input")
    # The index only allocates storage. Only teams with support enter a mean.
    ids = np.union1d(games.home, games.away)
    past = games[games.neutral == 0]
    h, a = np.searchsorted(ids, past.home), np.searchsorted(ids, past.away)
    years, ready = past.year.to_numpy(), past.release.to_numpy()
    residual = (past.actual - past.margin).to_numpy()

    def terms(year, keep):
        weight = .85 ** (year - years[keep])

        def by_side(teams):
            count = np.bincount(teams[keep], weight, minlength=len(ids))
            total = np.bincount(teams[keep], weight * residual[keep], minlength=len(ids))
            return count, np.divide(total, count, out=np.zeros(len(ids)), where=count > 0)

        nh, mh = by_side(h)
        na, ma = by_side(a)
        n = np.minimum(nh, na)
        # Both residual means are in the game's home orientation here.
        effect = (mh + ma) * n / (2*n + 80)
        if n.any():
            effect[n > 0] -= np.average(effect, weights=n)
        return effect, n

    names = ["League", "Season host", "Live host", "Both teams"]
    for year, season in scored.groupby("year"):
        prior = years < year
        frozen, _ = terms(year, prior)
        for week, slate in season.groupby("week"):
            recent = (years == year) & (ready <= week)
            before = prior | recent
            w = .5 ** (year - years[before])
            league = (w @ residual[before]) / (w.sum() + panel.SD[sport]**2)
            live, n = terms(year, before)
            x, y = np.searchsorted(ids, slate.home), np.searchsorted(ids, slate.away)
            site = slate.neutral.to_numpy() == 0
            earlier = set(zip(h[recent], a[recent], strict=True))
            reverse = [(j, i) in earlier for i, j in zip(x, y, strict=True)]
            features = np.column_stack([np.full(len(x), league), frozen[x], live[x], live[y], n[x], n[y]])
            columns = ["league", "preseason", "host", "visitor", "host_n", "visitor_n"]
            if (not np.array_equal(site & reverse, slate.reverse)
                    or not np.allclose(features, slate[columns], rtol=0, atol=1e-10)):
                raise ValueError(f"Venue state mismatch for {sport} {year} week {week}")
            offsets = np.column_stack([np.zeros(len(x)), frozen[x], live[x], live[x] + live[y]])
            original = slate.margin.to_numpy()[:, None]
            lines = original + np.clip(league + offsets, -3, 3)
            cents = np.sign(lines) * np.floor(abs(lines) * 100 + .5)
            if not np.array_equal(np.where(site[:, None], cents/100, original), slate[names]):
                raise ValueError(f"Venue forecast mismatch for {sport} {year} week {week}")
    return len(scored) * len(names)
