"""Season state from one release's fixtures and results, independent of wall time."""

from dataclasses import dataclass
from datetime import date, timedelta
from functools import lru_cache
import json
import sqlite3
from typing import Literal
import zlib

from .bracket_format import BasketballFormat, basketball_format


@dataclass(frozen=True)
class FootballFormat:
    champion_byes: bool
    field_size: int = 12
    rounds: tuple[str, ...] = ("First round", "Quarterfinal", "Semifinal", "Title Game")


def football_format(year: int) -> FootballFormat:
    """In the expanded CFP, only the inaugural field reserved byes for champions."""
    return FootballFormat(champion_byes=year == 2024)


def title_week(year: int) -> date:
    """Monday after Thanksgiving (the 4th Thursday in November). Some feeds omit the phase on conference finals."""
    nov1 = date(year, 11, 1)
    thanksgiving = date(year, 11, 22 + (3 - nov1.weekday()) % 7)
    return thanksgiving + timedelta(days=4)


@dataclass(frozen=True)
class Game:
    home: str
    away: str
    home_score: int | None
    away_score: int | None
    stage: int | None
    label: str
    week: int | None = None
    start: str = ""
    game_id: int | None = None

    @property
    def winner(self) -> str | None:
        if self.home_score is None or self.away_score is None or self.home_score == self.away_score:
            return None
        return self.home if self.home_score > self.away_score else self.away


@dataclass(frozen=True)
class SeasonClock:
    phase: Literal["regular", "conf_champs", "postseason_set", "postseason_active", "final"]
    format: FootballFormat | BasketballFormat
    games: tuple[Game, ...]  # national tournament only
    championships: dict[str, Game]  # conference name -> title game

    @property
    def round_sizes(self) -> tuple[int, ...]:
        if isinstance(self.format, FootballFormat):
            return (4, 4, 2, 1)
        return (self.format.play_in_games, 32, 16, 8, 4, 2, 1)


_NCAA_STAGES = {
    "first four": 0, "opening round": 0, "play-in": 0,
    "1st round": 1, "first round": 1, "round of 64": 1,
    "2nd round": 2, "second round": 2, "round of 32": 2, "r32": 2,
    "sweet 16": 3, "sweet sixteen": 3, "elite 8": 4, "elite eight": 4,
    "final four": 5, "national semifinal": 5, "national championship": 6,
    "championship": 6, "title game": 6,
}


def _cfp_stage(label):
    label = label.replace("-", "").replace(" ", "")
    for stage, marker in enumerate(("firstround", "quarterfinal", "semifinal", "championship")):
        if marker in label:
            return stage
    return None


def _columns(con, table):
    return {r[1] for r in con.execute(f"PRAGMA table_info({table})")}


def _tournament_games(con, sport_id, year, providers):
    """Some releases have the NCAA matchup payload before the game rows."""
    if not {"sport_id", "year", "games_json_zlib"} <= _columns(con, "tournaments"):
        return
    row = con.execute("SELECT games_json_zlib FROM tournaments WHERE sport_id=? AND year=?",
                      (sport_id, year)).fetchone()
    if not row or not row[0]:
        return
    try:
        rounds = json.loads(zlib.decompress(row[0]))
    except (ValueError, TypeError, zlib.error):
        return  # the schedule can still identify games in an incomplete release
    if not isinstance(rounds, list):
        return
    for rnd in rounds:
        label = rnd.get("name") or ""
        for game in rnd.get("games", ()):
            home, away = game.get("home") or {}, game.get("away") or {}
            yield Game(providers.get(home.get("team_id")) or home.get("team", ""),
                       providers.get(away.get("team_id")) or away.get("team", ""),
                       home.get("points"), away.get("points"), _NCAA_STAGES.get(label.casefold()), label)


def season_clock(con: sqlite3.Connection, sport: str, year: int) -> SeasonClock:
    """Read the serving DB, tolerating releases without optional tables or labels.

    A named national matchup retires the projection even if other slots are
    still missing. A bowl alone cannot tell us who's in the playoff.
    """
    # Release connections are immutable. In an export or fixture, re-read after writes.
    return _read_clock(con, sport, year, con.total_changes)


@lru_cache(maxsize=12)
def _read_clock(con, sport, year, _revision):
    rules = football_format(year) if sport == "cfb" else basketball_format(year)
    cursor = con.cursor()
    cursor.row_factory = sqlite3.Row
    if not ({"season_id", "sport_id", "year"} <= _columns(con, "seasons")
            and {"sport_id", "slug"} <= _columns(con, "sports")):
        return SeasonClock("regular", rules, (), {})
    row = cursor.execute("SELECT s.* FROM seasons s JOIN sports p USING(sport_id) "
                         "WHERE p.slug=? AND s.year=?", (sport, year)).fetchone()
    if not row:
        return SeasonClock("regular", rules, (), {})
    season = dict(row)
    sid = season["season_id"]
    names, providers, leagues = {}, {}, {}
    if {"sport_id", "program_id", "canonical_name"} <= _columns(con, "programs"):
        for p in cursor.execute("SELECT * FROM programs WHERE sport_id=?", (season["sport_id"],)):
            names[p["program_id"]] = p["canonical_name"]
            if "provider_id" in p.keys() and p["provider_id"] is not None:
                providers[p["provider_id"]] = p["canonical_name"]
    if {"program_id", "season_id", "conference"} <= _columns(con, "season_members"):
        leagues = {names[pid]: league for pid, league in con.execute(
            "SELECT program_id,conference FROM season_members WHERE season_id=?", (sid,)) if pid in names}

    games, finals = {}, {}
    columns = _columns(con, "games")
    filters = [f"{name} != ''" for name in ("ncaa_round", "game_name") if name in columns]
    if "postseason" in columns:
        filters.append("postseason=1")
    monday = title_week(year)
    if sport == "cfb":
        for name in ("game_date", "start_utc"):
            if name in columns:
                filters.append(f"{name} >= '{monday}' AND {name} < '{monday + timedelta(days=7)}'")
    if filters and "season_id" in columns:
        order = " ORDER BY game_id" if "game_id" in columns else ""
        for row in cursor.execute(f"SELECT * FROM games WHERE season_id=? AND ({' OR '.join(filters)}){order}", (sid,)):
            g = dict(row)
            if g.get("status") in ("cancelled", "canceled"):
                continue
            home = names.get(g.get("home_program_id")) or g.get("home_school", "")
            away = names.get(g.get("away_program_id")) or g.get("away_school", "")
            start = g.get("start_utc") or g.get("game_date") or ""
            label = (g.get("ncaa_round") if sport == "cbb" else g.get("game_name")) or ""
            key = label.casefold()
            national = bool(label) if sport == "cbb" else (
                "college football playoff" in key or "cfp" in key or "national championship" in key)
            stage = _NCAA_STAGES.get(key) if sport == "cbb" else _cfp_stage(key)
            live = g.get("status") in ("live", "in_progress", "in-progress", "postponed")
            game = Game(home, away, None if live else g.get("home_score"), None if live else g.get("away_score"), stage, label,
                        g.get("week"), start, g.get("game_id"))
            if national:
                pair = stage, frozenset((home, away))
                if pair not in games or game.winner:
                    games[pair] = game
                continue
            league = leagues.get(home)
            name = g.get("game_name") or ""
            named = "championship" in name.casefold() and "bowl" not in name.casefold()
            inferred = (sport == "cfb" and not name and g.get("conference_game") is None
                        and str(monday) <= start[:10] < str(monday + timedelta(days=7)))
            if (named or inferred) and league and league == leagues.get(away):
                finals[league] = game
            elif named and not league:
                finals[name] = game

    if sport == "cbb":
        for game in _tournament_games(con, season["sport_id"], year, providers):
            key = game.stage, frozenset((game.home, game.away))
            if key not in games or (game.winner and not games[key].winner):
                games[key] = game

    national_games = tuple(games.values())
    if season.get("is_final") or season.get("latest_checkpoint") == "FINAL" or any(
            g.winner and g.stage == len(rules.rounds) - 1 for g in national_games):
        phase = "final"
    elif any(g.winner for g in national_games):
        phase = "postseason_active"
    elif national_games:
        phase = "postseason_set"
    elif finals:
        phase = "conf_champs"
    else:
        phase = "regular"
    return SeasonClock(phase, rules, national_games, finals)
