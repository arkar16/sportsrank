"""Incremental venue forecasts from earlier, released CORS margin errors (#326)."""
from collections import defaultdict, deque
from dataclasses import dataclass
from math import fsum

import numpy as np
import pandas as pd

from cfb.cors_v1 import rounded
from . import panel

MODELS = ("League", "Season host", "Live host", "Both teams")
LEAGUE_MEMORY, TEAM_MEMORY, SHRINK, CAP = .5, .85, 40., 3.


@dataclass
class _Record:
    home_sum: float = 0.
    home_n: float = 0.
    away_sum: float = 0.
    away_n: float = 0.

    def decay(self, weight):
        self.home_sum *= weight
        self.home_n *= weight
        self.away_sum *= weight
        self.away_n *= weight

    @property
    def support(self):
        return min(self.home_n, self.away_n)


class _History:
    def __init__(self):
        self.teams = defaultdict(_Record)
        self.total = self.count = 0.
        self.played = set()

    def next_year(self, elapsed):
        self.played.clear()
        self.total *= LEAGUE_MEMORY**elapsed
        self.count *= LEAGUE_MEMORY**elapsed
        for team in self.teams.values():
            team.decay(TEAM_MEMORY**elapsed)

    def observe(self, game):
        # The archived line already prices the venue, including the basketball host.
        r = game.actual - game.margin
        self.total += r
        self.count += 1
        home, away = self.teams[game.home], self.teams[game.away]
        home.home_sum += r
        home.home_n += 1
        away.away_sum -= r
        away.away_n += 1
        self.played.add((game.home, game.away))

    def terms(self):
        values = {}
        for team, t in self.teams.items():
            n = t.support
            if n:
                raw = .5 * (t.home_sum/t.home_n - t.away_sum/t.away_n)
                values[team] = raw * n/(n + SHRINK), n
        if not values:
            return {}
        center = fsum(x*n for x, n in values.values()) / fsum(n for _, n in values.values())
        return {k: (x - center, n) for k, (x, n) in values.items()}


def _features(games, sd):
    history = _History()
    previous = games.year.min()
    for year, season in games.groupby("year", sort=False):
        history.next_year(year - previous)
        previous = year
        eligible = season[season.neutral == 0].sort_values(["release", "game_id"])
        pending = deque(eligible.itertuples(index=False))
        if year >= panel.VALIDATION:
            frozen = history.terms()
            for week, slate in season.groupby("week", sort=False):
                while pending and pending[0].release <= week:
                    history.observe(pending.popleft())
                league = history.total / (history.count + sd**2)
                live = history.terms()
                for g in slate.itertuples(index=False):
                    # Keep the latent terms for a neutral-site diagnostic only.
                    preseason, _ = frozen.get(g.home, (0., 0.))
                    host, hn = live.get(g.home, (0., 0.))
                    visitor, an = live.get(g.away, (0., 0.))
                    reverse = not g.neutral and (g.away, g.home) in history.played
                    yield league, preseason, host, visitor, hn, an, reverse
        # Every pinned season is closed before the next one starts.
        for game in pending:
            history.observe(game)


def walk(games, sport):
    """Return only evaluation games, sorted by checkpoint and stable fixture ID."""
    fields = ["year", "week", "release", "game_id", "home", "away", "actual", "margin", "neutral"]
    if (games.empty or games.game_id.duplicated().any()
            or not np.isfinite(games[fields].to_numpy(dtype=float)).all()
            or not games.year.between(panel.FIRST, panel.LAST[sport]).all()
            or games.year.max() < panel.VALIDATION or (games.release <= games.week).any()
            or (games.home == games.away).any() or not games.neutral.isin([0, 1]).all()):
        raise ValueError("Invalid fixture, season, result release or venue")
    ordered = games.sort_values(["year", "week", "game_id"])
    g = ordered[ordered.year >= panel.VALIDATION].reset_index(drop=True)
    columns = ["league", "preseason", "host", "visitor", "host_n", "visitor_n", "reverse"]
    features = pd.DataFrame.from_records(_features(ordered[fields], panel.SD[sport]), columns=columns)
    if len(features) != len(g):
        raise ValueError("Unpaired venue forecasts")
    g[columns] = features
    # A team that travels poorly increases the HOME margin when visiting.
    for name, adjustment in zip(MODELS, (0., g.preseason, g.host, g.host + g.visitor), strict=True):
        change = (g.league + adjustment).clip(-CAP, CAP)
        g[name] = np.where(g.neutral, g.margin, [rounded(m) for m in g.margin + change])
    return g
