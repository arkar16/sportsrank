"""Single-game changes to the projected basketball at-large field."""

from collections import defaultdict
from functools import lru_cache
import sqlite3

from .render_brackets import Selection
from .render_watch import _EASTERN, _eastern_day, _parse_utc
from .team_sheets import bubble_win_probability


@lru_cache(maxsize=4)
def upcoming_games(con: sqlite3.Connection, season_id: int, cutoff: str) -> dict[str, list[sqlite3.Row]]:
    """Group the release's remaining games by Eastern date, including games with no tipoff time."""
    stamp = _parse_utc(cutoff)
    if stamp is None:
        return {}
    today = stamp.astimezone(_EASTERN).date().isoformat()
    days = defaultdict(list)
    for game in con.execute(
        "SELECT g.week,g.game_date,g.start_utc,g.tipoff_label,g.date_only,g.neutral_site,g.home_handicap,"
        "h.canonical_name AS home_school,a.canonical_name AS away_school,"
        "h.slug AS home,a.slug AS away,COALESCE(c.points,s.home_advantage) AS court "
        "FROM games g JOIN seasons s USING(season_id) "
        "JOIN programs h ON h.program_id=g.home_program_id JOIN programs a ON a.program_id=g.away_program_id "
        "LEFT JOIN home_courts c ON c.season_id=g.season_id AND c.program_id=g.home_program_id "
        "WHERE g.season_id=? AND g.status='scheduled' AND g.home_score IS NULL AND g.away_score IS NULL "
        "AND g.home_program_id!=g.away_program_id AND (g.date_only OR julianday(g.start_utc)>julianday(?)) "
        "ORDER BY g.date_only,julianday(g.start_utc),g.game_id", (season_id, cutoff),
    ):
        day = _eastern_day(game)
        if day >= today:
            days[day].append(game)
    return dict(days)


def _swap(selection: Selection, changes: dict[str, float]) -> tuple[sqlite3.Row, sqlite3.Row] | None:
    """Only the winner can gain WAB and only the loser can lose it, so at most one bid changes hands."""
    def key(row):
        return selection.key(row, changes.get(row["slug"], 0.))

    # Either side of the exchange may be idle. Automatic qualifiers stay out of both pools.
    incoming = min(selection.out, key=key)
    displaced = max(selection.at_large, key=key)
    if key(incoming) < key(displaced):
        return incoming, displaced
    return None


def game_swaps(selection: Selection, game: sqlite3.Row):
    """Return the swaps for an away win and a home win, or None for a game with no impact."""
    home, away = game["home"], game["away"]
    sheets = selection.sheets
    if not selection.at_large or not selection.out or home not in sheets.teams or away not in sheets.teams:
        return None
    venue = 0. if game["neutral_site"] else game["court"]
    home_p = bubble_win_probability(sheets.bubble, sheets.teams[away].rating, venue)
    away_p = bubble_win_probability(sheets.bubble, sheets.teams[home].rating, -venue)
    away_win = _swap(selection, {away: 1 - away_p, home: -home_p})
    home_win = _swap(selection, {away: -away_p, home: 1 - home_p})
    return (away_win, home_win) if away_win or home_win else None
