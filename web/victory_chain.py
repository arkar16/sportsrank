"""Shortest chains of wins between ranked programs in one season."""

from collections import deque
from dataclasses import dataclass
import sqlite3


def _bfs(edges, start):
    """Yield each newly reached team, its predecessor and its distance once."""
    seen = {start}
    queue = deque([(start, 0)])
    while queue:
        team, distance = queue.popleft()
        # Equal-length paths prefer the lowest sequence of program IDs.
        for opponent in sorted(edges[team]):
            if opponent not in seen:
                seen.add(opponent)
                queue.append((opponent, distance + 1))
                yield opponent, team, distance + 1


@dataclass
class VictoryGraph:
    teams: dict[int, sqlite3.Row]  # CORS order, with program ID breaking ties.
    wins: dict[int, dict[int, int]]  # winner -> loser -> game ID

    def shortest_chain(self, start: int, end: int) -> list[int] | None:
        """Return game IDs in chain order, or None if no chain exists."""
        if start not in self.teams or end not in self.teams:
            return None
        if start == end:
            return []
        previous = {}
        for team, winner, _ in _bfs(self.wins, start):
            previous[team] = winner
            if team == end:
                games = []
                while team != start:
                    winner = previous[team]
                    games.append(self.wins[winner][team])
                    team = winner
                return games[::-1]
        return None

    def distances_to(self, target: int) -> dict[int, int]:
        """One reverse traversal finds every team's minimum wins to the target."""
        beaten_by = {team: [] for team in self.teams}
        for winner, opponents in self.wins.items():
            for loser in opponents:
                beaten_by[loser].append(winner)
        distances = {target: 0}
        for team, _, distance in _bfs(beaten_by, target):
            distances[team] = distance
        return distances


def load_graph(con: sqlite3.Connection, season_id: int) -> VictoryGraph:
    """Keep the first win in each direction, even if the programs split a series.

    Prefer the earliest week, then earliest known game date, largest margin
    and lowest game ID. Only fetch full scorecards for the games actually shown.
    """
    teams = {row["program_id"]: row for row in con.execute("""
        SELECT program_id, rank, record_text, slug, canonical_name, mark_path
        FROM season_members JOIN programs USING(program_id)
        WHERE season_id=? ORDER BY rank, program_id
    """, (season_id,))}
    wins = {team: {} for team in teams}
    games = con.execute("""
        SELECT game_id, home_program_id, away_program_id, home_score > away_score
        FROM games WHERE season_id=? AND status IN ('final', '')
          AND home_score IS NOT NULL AND away_score IS NOT NULL AND home_score != away_score
        ORDER BY week, game_date='', game_date, ABS(home_score-away_score) DESC, game_id
    """, (season_id,))
    for game_id, home, away, home_won in games:
        if home in teams and away in teams and home != away:
            winner, loser = (home, away) if home_won else (away, home)
            wins[winner].setdefault(loser, game_id)
    return VictoryGraph(teams, wins)
