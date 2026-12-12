"""Single-game changes to the projected basketball at-large field."""

from collections import defaultdict
from dataclasses import dataclass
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


@dataclass(frozen=True)
class Outcome:
    """Zero-based places in the at-large order after one result, including teams outside the field."""

    positions: dict[str, int]
    swap: tuple[sqlite3.Row, sqlite3.Row] | None


def _outcome(selection: Selection, changes: dict[str, float]) -> Outcome:
    pool = selection.at_large + selection.out
    order = sorted(pool, key=lambda row: selection.key(row, changes.get(row["slug"], 0.)))
    positions = {row["slug"]: i for i, row in enumerate(order)}
    # Only the winner gains WAB and only the loser loses it, so at most one bid changes hands.
    cut = len(selection.at_large)
    incoming = next((row for row in selection.out if positions[row["slug"]] < cut), None)
    swap = None
    if incoming is not None:
        displaced = next(row for row in selection.at_large if positions[row["slug"]] >= cut)
        swap = incoming, displaced
    return Outcome(positions, swap)


def game_outcomes(selection: Selection, game: sqlite3.Row) -> tuple[Outcome, Outcome] | None:
    """Reorder both sides of the cut for an away win and a home win, holding all other games fixed."""
    home, away = game["home"], game["away"]
    sheets = selection.sheets
    if not selection.at_large or not selection.out or home not in sheets.teams or away not in sheets.teams:
        return None
    venue = 0. if game["neutral_site"] else game["court"]
    home_p = bubble_win_probability(sheets.bubble, sheets.teams[away].rating, venue)
    away_p = bubble_win_probability(sheets.bubble, sheets.teams[home].rating, -venue)
    away_win = _outcome(selection, {away: 1 - away_p, home: -home_p})
    home_win = _outcome(selection, {away: -away_p, home: 1 - home_p})
    return away_win, home_win
