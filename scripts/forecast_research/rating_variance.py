"""Recover pregame rating-gap uncertainty using private, read-only replay observers."""
from collections import deque

import numpy as np

from cbb import cors_v1 as basketball
from cfb import cors_v1 as football
from scripts.evaluate_cors_v12_challengers import variant
from . import panel


def gap(cov, h, a, *, innovation=0.):
    """Variance of rating[h] − rating[a], excluding current-week innovation."""
    value = cov[h, h] + cov[a, a] - cov[h, a] - cov[a, h] - 2 * innovation
    if not np.isfinite(value) or value <= 0:
        raise ValueError("Invalid rating difference variance")
    return float(value)


def football_states(seasons):
    records, current = {}, {}

    def observe(mu, cov, observations):
        # The football filter emits lines, adds one diagonal innovation, then
        # calls _fit_week. The capped and raw fits must see the same prior.
        for g, h, a, _, _ in observations:
            if g.home_division.lower() == g.away_division.lower() == "fbs":
                key = g.week, g.home_team, g.away_team, bool(g.neutral_site)
                innovation = football.SIGMA_WK**2 if g.week else 0.
                value = gap(cov, h, a, innovation=innovation)
                if current.setdefault(key, value) != value:
                    raise ValueError("Different pregame states in the same week")
        return football._fit_week(mu, cov, observations)

    def collect(*, year, weekly_spreads, **_):
        if year >= panel.FIRST:
            for week, rows in weekly_spreads.items():
                for row in rows:
                    key = week, row["home_team"], row["away_team"], row["neutral_site"] == "True"
                    if (year, *key) in records or key not in current:
                        raise ValueError("Ambiguous or missing football state")
                    records[year, *key] = float(row["home_margin"]), current.pop(key)
            if current:
                raise ValueError("Unmatched football state")
        current.clear()

    replay = variant(football.replay_seasons, _fit_week=observe, SeasonReplay=collect)
    replay(seasons)
    return records


class _BasketballObserver:
    """Read the state before each batch mutates it, keeping empty checkpoints intact."""

    def schedule(self, season, idx, effect, tier_games, live_window):
        batches = basketball._weekly_games(season, idx, effect, tier_games, live_window)
        fixtures, observations, results = batches
        self.index = idx
        self.pending = deque(sorted(fixtures.items()))
        # The frozen filter skips week zero. One supplemental result in
        # the 1951 warm-up falls on this cutoff. Never skip a D-I final.
        first = season["rankings"][0]
        start = first["cutoff_utc"]
        if first["week"] != 0 or results.get(start):
            raise ValueError("Unexpected basketball preseason batch")
        self.updates = deque((t, rows) for t, rows in sorted(observations.items()) if t != start)
        self.variances = {}
        return batches

    def update(self, mu, cov, observations, adaptive, **kwargs):
        cutoff, expected = self.updates.popleft()
        if observations is not expected:
            raise ValueError("Unexpected basketball release order")
        # This covariance already includes all earlier updates. Forecasts
        # at exactly this cutoff see the new update, so they must wait.
        while self.pending and self.pending[0][0] < cutoff:
            _, batch = self.pending.popleft()
            for game in batch:
                h, a = self.index[game["home_team_id"]], self.index[game["away_team_id"]]
                self.variances[game["game_id"]] = gap(cov, h, a)
        return basketball._update(mu, cov, observations, adaptive, **kwargs)


def basketball_states(inputs):
    observer, records = _BasketballObserver(), {}
    replay = variant(basketball.iter_cors_v1_seasons, _weekly_games=observer.schedule,
                     _update=observer.update)
    for season in replay(inputs.seasons, inputs.keys, nond1_by_season=inputs.tiers, use_roster=True):
        # The study includes only completed seasons. Every final has a
        # release strictly later than its forecast, including the last game.
        if observer.pending or observer.updates:
            raise ValueError("Incomplete basketball releases")
        if season["season"] >= panel.FIRST:
            for g in season["forecasts"]:
                key = g["game_id"]
                if key in records or key not in observer.variances:
                    raise ValueError("Ambiguous or missing basketball state")
                records[key] = g["home_margin"], observer.variances.pop(key)
            if observer.variances:
                raise ValueError("Unmatched basketball state")
    return records
