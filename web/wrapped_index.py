"""Season Wrapped data: one team's season, told only with rows stored for that exact season.

Everything here is a read. A section with no evidence comes back empty, so the page can leave it out.
Football seasons before 1897 have games but no rankings, and those come back without a rank arc.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
import json
import re
import sqlite3

from .archive_forms import lookup_program
from .conference_policies import rules_for
from .render import _excitement_url, _schedule_order, _season_team_directory, game_card_path, game_name
from .render_bowls import _ARMY_NAVY, _BOWL_OR_PLAYOFF, _CHAMPIONSHIP
from .render_conferences import _UNAFFILIATED, _Record
from .render_excitement import letter_grade
from .render_watch import _day_text, _eastern_day
from .season_clock import title_week
from .team_file import SEASON_PANEL_PROVIDERS, FilePanel, _collect
from .wire_index import _safe_href, load_wire_stories

PATH = "/wrapped"
SPORTS = ("cfb", "cbb")
_FINAL = "g.status!='cancelled' AND g.home_score IS NOT NULL AND g.away_score IS NOT NULL"
_WEEK = re.compile(r"W(\d+)")
# A climb counts for the front of /wrapped only when it ends among the teams most visitors follow.
_FEATURED_RANK = 25


@dataclass(frozen=True)
class RankPoint:
    code: str
    label: str
    rank: int
    rating: str
    rating_num: float
    record: str
    conference: str

    @property
    def name(self) -> str:
        """The ranking in running text, such as "Week 3 ranking"."""
        return f'{self.label if _WEEK.fullmatch(self.code) and self.label != "Preseason" else self.label.lower()} ranking'


@dataclass(frozen=True)
class RankMove:
    before: RankPoint
    after: RankPoint

    @property
    def spots(self) -> int:
        """Positive when the team climbed."""
        return self.before.rank - self.after.rank


@dataclass(frozen=True)
class SeasonGame:
    game_id: int
    own_score: int
    opponent_score: int
    opponent: str
    opponent_id: int | None
    opponent_href: str
    opponent_mark: str
    opponent_rank: int | None
    site: str
    when: str
    event: str
    delta: float | None
    # A rating change from the live ranking, which the next weekly one can revise.
    delta_live: bool
    # Points the team was favored by before the game. Negative for an underdog.
    favored_by: float | None
    bev: float | None
    bev_basis: str
    aev: float | None
    aev_estimated: bool
    aev_evidence: str
    card_href: str
    excitement_href: str

    @property
    def margin(self) -> int:
        return self.own_score - self.opponent_score

    @property
    def score(self) -> str:
        return f"{self.own_score}–{self.opponent_score}"


@dataclass(frozen=True)
class Pick:
    """A game and what made it stand out: ``rating``, ``spread``, ``rank`` or ``margin``."""

    game: SeasonGame
    basis: str


@dataclass(frozen=True)
class WrappedSeason:
    sport: str
    year: int
    label: str
    is_final: bool
    is_ranked: bool
    updated_at: str
    school: str
    slug: str
    mark_path: str
    record: str
    # "", "division" when lower-division games are left out of the record, "ranking" when newer results are waiting,
    # "partial" when a finished basketball record leaves out other games, or "listed" when a finished football
    # season's stored record disagrees with its results, which then supply the record.
    record_scope: str
    conference: str
    league_record: str
    opening: RankPoint | None
    latest: RankPoint | None
    peak: RankPoint | None
    low: RankPoint | None
    climb: RankMove | None
    drop: RankMove | None
    games: tuple[SeasonGame, ...]
    defining_win: Pick | None
    toughest_loss: Pick | None
    drama: SeasonGame | None
    panels: tuple[FilePanel, ...]
    wire: tuple[Mapping, ...]
    previous: tuple[int, str] | None
    following: tuple[int, str] | None

    @property
    def path(self) -> str:
        return wrapped_path(self.sport, self.slug, self.year)


@dataclass(frozen=True)
class Featured:
    kind: str
    sport: str
    year: int
    label: str
    is_final: bool
    slug: str
    school: str
    mark_path: str
    facts: Mapping


def wrapped_path(sport: str, slug: str, year: int) -> str:
    return f"/{sport}/wrapped/{slug}/{year}"


def _rows(con: sqlite3.Connection, sql: str, *args) -> list[sqlite3.Row]:
    cursor = con.cursor()
    cursor.row_factory = sqlite3.Row
    return cursor.execute(sql, args).fetchall()


def _one(con: sqlite3.Connection, sql: str, *args) -> sqlite3.Row | None:
    return next(iter(_rows(con, sql, *args)), None)


def _dashes(text: str | None) -> str:
    return re.sub(r"(?<=\d)\s*-\s*(?=\d)", "–", (text or "").strip())


# One team season.

def _rank_points(con, season_id: int, program_id: int) -> list[RankPoint]:
    return [
        RankPoint(r["code"], r["label"], r["rank"], r["rating"], r["rating_num"], _dashes(r["record_text"]), r["conference"])
        for r in _rows(con, "SELECT cp.code,cp.label,r.* FROM checkpoints cp JOIN rankings r USING(checkpoint_id) "
                            "WHERE cp.season_id=? AND r.program_id=? ORDER BY cp.sort_order", season_id, program_id)
    ]


def _weekly_moves(points: list[RankPoint]) -> list[RankMove]:
    """Moves between rankings one week apart. The live and final rankings can cover any stretch, so they don't count."""
    weekly = [(int(m[1]) if (m := _WEEK.fullmatch(p.code)) else None, p) for p in points
              if p.code == "PRESEASON" or _WEEK.fullmatch(p.code)]
    return [RankMove(before, after) for (first, before), (second, after) in zip(weekly, weekly[1:])
            if second is not None and (second - first == 1 if first is not None else second <= 1)]


def _season_games(con, sport: str, season: sqlite3.Row, program_id: int, latest_ranks: Mapping[int, int]) -> list[SeasonGame]:
    """The team's completed games in date order."""
    links, marks = _season_team_directory(con, season["season_id"])
    rows = _rows(con, f"SELECT g.* FROM games g WHERE g.season_id=? AND ? IN (g.home_program_id,g.away_program_id) AND {_FINAL}",
                 season["season_id"], program_id)
    games = []
    for g in sorted(rows, key=lambda g: (int(g["week"]), _schedule_order(g))):
        home = g["home_program_id"] == program_id
        own, other = ("home", "away") if home else ("away", "home")
        day = _eastern_day(g)
        week = f'Week {g["week"]}' if sport == "cfb" and not g["postseason"] else ""
        event = game_name(g) or (f'NCAA tournament, {g["ncaa_round"]}' if g["ncaa_round"] else "")
        line = g["home_handicap_num"]
        opponent = g[f"{other}_school"]
        anchor = g["excitement_anchor"]
        games.append(SeasonGame(
            game_id=g["game_id"], own_score=g[f"{own}_score"], opponent_score=g[f"{other}_score"],
            opponent=opponent, opponent_id=g[f"{other}_program_id"],
            opponent_href=links.get(opponent, ""), opponent_mark=marks.get(opponent) or "",
            opponent_rank=latest_ranks.get(g[f"{other}_program_id"]),
            site="vs" if home or g["neutral_site"] else "at",
            when=" · ".join(filter(None, (week, _day_text(day) if day else ""))) or f'Week {g["week"]}', event=event,
            delta=g[f"{own}_cors_delta"], delta_live=bool(g["impact_provisional"]),
            favored_by=None if line is None else -line if home else line,
            bev=g["bev"], bev_basis=g["bev_basis"], aev=g["aev"], aev_estimated=bool(g["aev_estimated"]),
            aev_evidence=g["aev_evidence"], card_href=game_card_path(g, sport, season["year"]),
            excitement_href=f'{_excitement_url(sport, season["year"])}#{anchor}' if anchor else "",
        ))
    return games


def defining_win(games) -> Pick | None:
    """The win that raised the rating most, or else the one over the highest-ranked team, or the widest."""
    wins = [g for g in games if g.margin > 0]
    if gains := [g for g in wins if g.delta is not None and round(g.delta, 2) > 0]:
        return Pick(max(gains, key=lambda g: g.delta), "rating")
    if ranked := [g for g in wins if g.opponent_rank is not None]:
        return Pick(min(ranked, key=lambda g: (g.opponent_rank, -g.margin)), "rank")
    return Pick(max(wins, key=lambda g: g.margin), "margin") if wins else None


def toughest_loss(games) -> Pick | None:
    """The loss that cost the most rating, or else the biggest upset, the lowest-ranked winner, or the widest margin."""
    losses = [g for g in games if g.margin < 0]
    if drops := [g for g in losses if g.delta is not None and round(g.delta, 2) < 0]:
        return Pick(min(drops, key=lambda g: g.delta), "rating")
    if upsets := [g for g in losses if g.favored_by is not None and round(g.favored_by, 1) > 0]:
        return Pick(max(upsets, key=lambda g: g.favored_by), "spread")
    if ranked := [g for g in losses if g.opponent_rank is not None]:
        return Pick(max(ranked, key=lambda g: (g.opponent_rank, -g.margin)), "rank")
    return Pick(min(losses, key=lambda g: g.margin), "margin") if losses else None


def most_dramatic(games) -> SeasonGame | None:
    """The highest AEV. An estimate only counts when no game that season has a measured one."""
    return max((g for g in games if g.aev is not None), key=lambda g: (not g.aev_estimated, g.aev), default=None)


# First FBS conference championship game was the 1992 SEC Championship.
_FIRST_CFB_TITLE_YEAR = 1992


def _field(game: Mapping, key: str, default=None):
    return game[key] if key in game.keys() else default


def _is_wrapped_league_game(
    game: Mapping,
    home_conf: str,
    away_conf: str,
    *,
    sport: str = "cfb",
    year: int = 0,
    first_post_week: int | None = None,
    nonleague: tuple = (),
) -> bool:
    """Count regular-season league games plus conference tournament and title games,
    while excluding bowls, CFP/NCAA tournament rematches, Army–Navy, and non-league exceptions.
    """
    if home_conf in _UNAFFILIATED or home_conf != away_conf:
        return False
    if _field(game, "ncaa_round", ""):
        return False
    home_school = _field(game, "home_school", "")
    away_school = _field(game, "away_school", "")
    week = _field(game, "week")
    if sport == "cfb" and {home_school, away_school} == _ARMY_NAVY:
        return False
    if any(
        conf == home_conf and wk == week and school in (None, home_school, away_school)
        for conf, wk, school in nonleague
    ):
        return False

    name = game_name(game) if "game_name" in game.keys() else ""
    if name:
        if _BOWL_OR_PLAYOFF.search(name):
            return False
        if _CHAMPIONSHIP.search(name):
            return True
        if _field(game, "postseason", 0):
            return False

    cg = _field(game, "conference_game")
    if not _field(game, "postseason", 0):
        return cg is None or bool(cg)
    if cg is not None:
        return bool(cg)
    if sport != "cfb" or year < _FIRST_CFB_TITLE_YEAR:
        return False

    day = _eastern_day(game) if ("start_utc" in game.keys() or "game_date" in game.keys()) else ""
    if day:
        monday = title_week(year)
        if str(monday) <= day < str(monday + timedelta(days=7)):
            return True
        # Calendar-shifted title weekends (e.g., 2001 after 9/11, 2020 COVID) still open
        # postseason before bowl season begins around Dec 21.
        return first_post_week is not None and week == first_post_week and day <= f"{year}-12-20"
    # Undated archived rows (e.g., 2024 and 2025 Week 15 conference championships) open
    # the postseason ahead of Army–Navy, bowls, and CFP rounds (matches web/render_bowls.py).
    return first_post_week is not None and week == first_post_week


def _first_postseason_week(con: sqlite3.Connection, season_id: int) -> int | None:
    row = _one(
        con,
        f"SELECT MIN(g.week) AS w FROM games g WHERE g.season_id=? AND g.postseason=1 AND {_FINAL}",
        season_id,
    )
    return int(row["w"]) if row and row["w"] is not None else None


def _league_record(
    con,
    sport: str,
    year: int,
    season_id: int,
    program_id: int,
    conference: str,
    conferences: Mapping[int, str],
) -> str:
    """Results against teams in the same conference, conference tournament and title games included."""
    games = _rows(
        con,
        f"SELECT g.* FROM games g WHERE g.season_id=? AND ? IN (g.home_program_id,g.away_program_id) AND {_FINAL}",
        season_id,
        program_id,
    )
    needs_post_week = sport == "cfb" and any(
        g["postseason"] and g["conference_game"] is None and not g["game_name"] for g in games
    )
    first_post_week = _first_postseason_week(con, season_id) if needs_post_week else None
    nonleague = rules_for(sport, year).exceptions.nonleague
    record = _Record()
    for g in games:
        home = g["home_program_id"] == program_id
        other = conferences.get(g["away_program_id"] if home else g["home_program_id"], "")
        if _is_wrapped_league_game(
            g,
            conference,
            other,
            sport=sport,
            year=year,
            first_post_week=first_post_week,
            nonleague=nonleague,
        ):
            margin = g["home_score"] - g["away_score"]
            record.add_game(margin if home else -margin)
    return str(record) if record.games else ""


def _tally(games) -> _Record:
    record = _Record()
    for g in games:
        record.add_game(g.margin)
    return record


def _record_scope(sport: str, season, latest: RankPoint, games, ranked_ids) -> str:
    """Why the ranking's record can differ from the results listed for the season."""
    stated = _Record.from_text(latest.record)
    if stated is None:
        return ""
    def same(record):
        return (record.wins, record.losses, record.ties) == (stated.wins, stated.losses, stated.ties)
    if same(_tally(games)):
        return ""
    if sport == "cbb" and same(_tally(g for g in games if g.opponent_id in ranked_ids)):
        return "division"
    if not season["is_final"]:
        return "ranking"
    return "listed" if sport == "cfb" else "partial"


def team_wire_stories(con, sport: str, slug: str, school: str, year: int, current_season: int, game_ids) -> list[Mapping]:
    """Current Wire stories about this team in this sport. Stories carry no season, so older seasons get none."""
    if year != current_season:
        return []
    stories = []
    for row in load_wire_stories(con, sport=sport):
        kind, _, rest = row["subject_key"].partition(":")
        subject = rest.split(":")
        if subject[0] != sport or len(subject) < 2 or not _safe_href(row["evidence_href"]):
            continue
        if kind == "game":
            matched = subject[1] in game_ids
        elif kind == "dead-heat":
            try:
                facts = json.loads(row["facts_json"])
            except ValueError:
                continue
            matched = subject[1] == str(year) and school in (facts.get("leader"), facts.get("runner_up"))
        elif kind == "resume":
            matched = subject[1:] == [slug, str(year)]
        else:
            matched = kind in ("mover", "bubble", "couch") and subject[1] == slug
        if matched:
            stories.append(row)
    return stories


def wrapped_years(con, program_id: int) -> list[tuple[int, str]]:
    """Seasons this program can wrap, oldest first: every ranked one, and football's earlier ones with games."""
    return [(r["year"], r["label"]) for r in _rows(
        con,
        "SELECT s.year,s.label FROM seasons s WHERE s.season_id IN ("
        "SELECT cp.season_id FROM rankings r JOIN checkpoints cp USING(checkpoint_id) WHERE r.program_id=?) "
        "UNION SELECT s.year,s.label FROM seasons s JOIN programs p ON p.sport_id=s.sport_id AND p.program_id=? "
        "WHERE s.is_ranked=0 AND EXISTS (SELECT 1 FROM games g WHERE g.season_id=s.season_id "
        f"AND (g.home_program_id=p.program_id OR g.away_program_id=p.program_id) AND {_FINAL}) ORDER BY 1",
        program_id, program_id,
    )]


def load_wrapped(con: sqlite3.Connection, sport: str, slug: str, year: int) -> WrappedSeason | None:
    """Everything the page shows, or None when this school has no such season."""
    season = _one(con, "SELECT p.program_id,p.slug,p.canonical_name,p.mark_path,s.*,sp.current_season FROM programs p "
                       "JOIN sports sp USING(sport_id) JOIN seasons s USING(sport_id) WHERE sp.slug=? AND p.slug=? AND s.year=?",
                  sport, slug, year)
    if season is None:
        return None
    season_id, program_id = season["season_id"], season["program_id"]
    points = _rank_points(con, season_id, program_id)
    if not points and season["is_ranked"]:
        return None
    # Compare opponents where the season stands now, or where it ended.
    standings = {r["program_id"]: r for r in _rows(
        con, "SELECT r.program_id,r.rank,r.conference FROM rankings r JOIN checkpoints cp USING(checkpoint_id) "
             "WHERE cp.season_id=? AND cp.code=?", season_id, season["latest_checkpoint"])}
    games = _season_games(con, sport, season, program_id, {pid: r["rank"] for pid, r in standings.items()})
    if not points and not games:
        return None

    latest = next((p for p in points if p.code == season["latest_checkpoint"]), points[-1] if points else None)
    conference = latest.conference if latest and latest.conference not in ("", "—") else ""
    moves = _weekly_moves(points)
    climb = max(moves, key=lambda m: (m.spots, m.after.rating_num - m.before.rating_num), default=None)
    drop = min(moves, key=lambda m: (m.spots, m.after.rating_num - m.before.rating_num), default=None)
    scheduled = {str(r["game_id"]) for r in _rows(
        con, "SELECT game_id FROM games WHERE season_id=? AND ? IN (home_program_id,away_program_id)", season_id, program_id)}
    years = wrapped_years(con, program_id)
    scope = _record_scope(sport, season, latest, games, standings) if latest else "listed"
    return WrappedSeason(
        sport=sport, year=year, label=season["label"], is_final=bool(season["is_final"]), is_ranked=bool(points),
        updated_at=season["updated_at"], school=season["canonical_name"], slug=season["slug"], mark_path=season["mark_path"] or "",
        record=str(_tally(games)) if scope == "listed" else latest.record, record_scope=scope,
        conference=conference,
        league_record=_league_record(con, sport, year, season_id, program_id, conference,
                                     {pid: r["conference"] for pid, r in standings.items()}) if conference else "",
        opening=points[0] if points else None, latest=latest,
        peak=min(points, key=lambda p: p.rank, default=None), low=max(points, key=lambda p: p.rank, default=None),
        climb=climb if climb and climb.spots > 0 else None, drop=drop if drop and drop.spots < 0 else None,
        games=tuple(games), defining_win=defining_win(games), toughest_loss=toughest_loss(games), drama=most_dramatic(games),
        panels=tuple(_collect(SEASON_PANEL_PROVIDERS, con, sport, program_id, year)),
        wire=tuple(team_wire_stories(con, sport, season["slug"], season["canonical_name"], year, season["current_season"], scheduled)),
        previous=next(((y, label) for y, label in reversed(years) if y < year), None),
        following=next(((y, label) for y, label in years if y > year), None),
    )


def graded(sport: str, metric: str, value: float) -> str:
    """A score with its letter, such as "80.6 (A+)"."""
    number = f"{value:.1f}"
    return f"{number} ({letter_grade(sport, metric, number)})"


# Choosing a season.

def sport_seasons(con, sport: str) -> list[sqlite3.Row]:
    return _rows(con, "SELECT s.year,s.label,s.is_final FROM seasons s JOIN sports sp USING(sport_id) WHERE sp.slug=? "
                      "ORDER BY s.year DESC", sport)


def sport_schools(con, sport: str) -> list[sqlite3.Row]:
    """Every school with a ranked season, and its newest one."""
    return _rows(con, "SELECT p.slug,p.canonical_name AS school,MAX(s.year) AS year FROM seasons s "
                      "JOIN sports sp USING(sport_id) JOIN checkpoints cp ON cp.season_id=s.season_id AND cp.code=s.latest_checkpoint "
                      "JOIN rankings r USING(checkpoint_id) JOIN programs p USING(program_id) WHERE sp.slug=? "
                      "GROUP BY p.program_id ORDER BY p.canonical_name COLLATE NOCASE", sport)


@dataclass(frozen=True)
class Choice:
    """What a ``?sport=&team=&year=`` address asks for. ``years`` lists the school's seasons when the year doesn't fit."""

    sport: str = ""
    team: str = ""
    year: str = ""
    school: str = ""
    slug: str = ""
    path: str = ""
    years: tuple[tuple[int, str], ...] = ()


def resolve_choice(con: sqlite3.Connection, query: Mapping[str, str]) -> Choice:
    sport, team, year = (str(query.get(name) or "").strip()[:80] for name in ("sport", "team", "year"))
    sport = sport.lower()
    row = _one(con, "SELECT sport_id FROM sports WHERE slug=?", sport) if sport in SPORTS else None
    if row is None:
        return Choice("", team, year)
    program = lookup_program(con, row["sport_id"], team)
    if program is None:
        return Choice(sport, team, year)
    slug, school = program["slug"], program["canonical_name"]
    years = tuple(wrapped_years(con, program["program_id"]))
    chosen = next((y for y, _ in years if str(y) == year), None) if year else years[-1][0] if years else None
    return Choice(sport, team, year, school, slug, wrapped_path(sport, slug, chosen) if chosen else "", years)


def wrapped_target(con: sqlite3.Connection, query: Mapping[str, str]) -> str | None:
    """The shareable address for a submitted form, for the app to redirect to, or None when nothing matched."""
    return resolve_choice(con, query).path or None


# Examples for a first visit.

def featured_seasons(con: sqlite3.Connection, sport: str) -> list[tuple[sqlite3.Row, list[Featured]]]:
    """The season under way and the last completed one, each with up to three teams."""
    seasons = _rows(con, "SELECT s.* FROM seasons s JOIN sports sp USING(sport_id) WHERE sp.slug=? AND s.is_ranked=1 "
                         "ORDER BY s.year DESC LIMIT 6", sport)
    chosen = [s for s in seasons[:1] if not s["is_final"]] + [s for s in seasons if s["is_final"]][:1]
    return [(s, teams) for s in chosen if (teams := _featured_teams(con, sport, s))]


def _featured_teams(con, sport: str, season: sqlite3.Row) -> list[Featured]:
    season_id = season["season_id"]
    first = _one(con, "SELECT checkpoint_id,label FROM checkpoints WHERE season_id=? ORDER BY sort_order LIMIT 1", season_id)
    teams = {r["program_id"]: r for r in _rows(
        con, "SELECT r.program_id,r.rank,r.rating,r.record_text,p.slug,p.canonical_name AS school,p.mark_path,o.rank AS opening "
             "FROM checkpoints cp JOIN rankings r USING(checkpoint_id) JOIN programs p USING(program_id) "
             "LEFT JOIN rankings o ON o.checkpoint_id=? AND o.program_id=r.program_id "
             "WHERE cp.season_id=? AND cp.code=? ORDER BY r.rank", first and first["checkpoint_id"], season_id, season["latest_checkpoint"])}
    picks: dict[int, Featured] = {}

    def feature(kind, team, **facts):
        picks.setdefault(team["program_id"], Featured(
            kind, sport, season["year"], season["label"], bool(season["is_final"]), team["slug"], team["school"],
            team["mark_path"] or "", {"rank": team["rank"], "record": _dashes(team["record_text"]), **facts}))

    if teams:
        top = next(iter(teams.values()))
        feature("top", top, rating=top["rating"])
    climbers = [t for t in teams.values() if t["opening"] is not None and t["rank"] <= _FEATURED_RANK and t["opening"] > t["rank"]]
    if climbers:
        climber = max(climbers, key=lambda t: (t["opening"] - t["rank"], -t["rank"]))
        feature("climb", climber, opening=climber["opening"], since=first["label"])
    for g in _rows(con, f"SELECT g.* FROM games g WHERE g.season_id=? AND g.aev_estimated=0 AND g.aev IS NOT NULL AND {_FINAL} "
                        "ORDER BY g.aev DESC,g.game_id LIMIT 1", season_id):
        sides = sorted((("home", "away"), ("away", "home")), key=lambda s: g[f"{s[1]}_score"] - g[f"{s[0]}_score"])
        # The winner, or the other side when the winner is already on the page or isn't ranked.
        for own, other in sides:
            team = teams.get(g[f"{own}_program_id"])
            if team is not None and team["program_id"] not in picks:
                feature("drama", team, aev=g["aev"], opponent=g[f"{other}_school"],
                        score=f'{g[f"{own}_score"]}–{g[f"{other}_score"]}', margin=g[f"{own}_score"] - g[f"{other}_score"])
                break
    return list(picks.values())
