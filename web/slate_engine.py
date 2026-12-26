"""A read-only, single-period CORS experiment on one playable schedule window."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from functools import lru_cache
from math import gamma, pi, sqrt
import sqlite3
from typing import Mapping

from . import correlated_sim as sim
from . import render_brackets as brackets
from .bubble_scenarios import _outcome
from .conference_policies import rules_for
from .render import _MARGIN_ERROR, _RECORD_RE, _win_probability
from .render_conferences import _is_conference_game, conference_slug
from .render_watch import _EASTERN, _eastern_day, _parse_utc, _when
from .season_clock import SeasonClock, season_clock
from .simulator_index import _fixture_key, _fixture_period, load_race, project
from .team_sheets import bubble_win_probability

PAGE_SIZE = 25
MARGINS = {"cfb": {"close": 3, "solid": 17}, "cbb": {"close": 2, "solid": 14}}


@dataclass(frozen=True)
class Team:
    pid: int
    slug: str
    name: str
    rank: int
    rating: float
    record: str
    conference: str
    wins: float | None
    games: int | None
    title: tuple[float, float] | None


@dataclass(frozen=True)
class Game:
    game_id: int
    key: str
    home: Team
    away: Team
    venue: float
    neutral: bool
    line: float
    when: str
    label: str
    bev: float | None
    league: bool
    stage: int | None


@dataclass(frozen=True)
class Pick:
    game: Game
    side: str
    margin: float

    @property
    def winner(self):
        return self.game.home if self.side == "home" else self.game.away


@dataclass(frozen=True)
class Season:
    slug: str
    sport_id: int
    year: int
    label: str
    code: str
    hfa: float
    clock: SeasonClock
    teams: dict[str, Team]
    windows: dict[str, list[Game]]
    finals: list[sqlite3.Row]
    selection: brackets.Selection | None


@dataclass(frozen=True)
class Slate:
    season: Season
    window: str
    conference: str
    focus: str
    page: int
    total: int
    games: list[Game]
    mode: str
    picks: dict[int, Pick]
    team: str = ""


@dataclass(frozen=True)
class Bubble:
    cut: int
    before: dict[str, int]
    after: dict[str, int]
    wab: dict[str, tuple[float, float]]


@dataclass(frozen=True)
class Effects:
    after: dict[str, Team]
    bubble: Bubble | None
    advancement: dict[str, tuple[list[float], list[float]]]
    seeds: dict[str, tuple[int | None, int | None]]


@lru_cache(maxsize=4)
def _season(con, slug, revision):
    s = con.execute(
        "SELECT s.*,c.checkpoint_id,c.cutoff_utc FROM sports p JOIN seasons s USING(sport_id) "
        "LEFT JOIN checkpoints c ON c.season_id=s.season_id AND c.code=s.latest_checkpoint "
        "WHERE p.slug=? AND s.year=p.current_season", (slug,),
    ).fetchone()
    if not s:
        return None
    year, sid = s["year"], s["season_id"]
    clock = season_clock(con, slug, year)
    teams = {}
    for r in con.execute(
        "SELECT r.*,p.slug,p.canonical_name,b.actual_conf_wins,b.actual_conf_games,b.win_title_prob,b.title_upper "
        "FROM rankings r JOIN programs p USING(program_id) LEFT JOIN conference_sim_baselines b "
        "ON b.program_id=p.program_id AND b.season_id=? WHERE r.checkpoint_id=? ORDER BY r.rank,p.slug",
        (sid, s["checkpoint_id"]),
    ):
        title = None if r["win_title_prob"] is None else (r["win_title_prob"], r["title_upper"])
        final = clock.championships.get(r["conference"])
        if final and final.winner:
            title = (float(final.winner == r["canonical_name"]),) * 2
        teams[r["program_id"]] = Team(
            r["program_id"], r["slug"], r["canonical_name"], r["rank"], r["rating_num"], r["record_text"],
            r["conference"], r["actual_conf_wins"], r["actual_conf_games"], title,
        )
    finals = con.execute(
        "SELECT game_id,home_school,away_school,home_score,away_score,game_date,start_utc,date_only,week,tipoff_label "
        "FROM games WHERE season_id=? AND status='final' AND home_score IS NOT NULL AND away_score IS NOT NULL "
        "ORDER BY game_date DESC,start_utc DESC,game_id DESC LIMIT 8", (sid,),
    ).fetchall()
    windows = defaultdict(list)
    live = clock.phase != "final" and bool(teams)
    if live:
        cutoff = _parse_utc(s["cutoff_utc"] or s["updated_at"])
        today = cutoff.astimezone(_EASTERN).date().isoformat() if cutoff else ""
        national = {g.game_id: g.stage for g in clock.games if not g.winner}
        titles = {g.game_id for g in clock.championships.values()}
        exceptions = rules_for(slug, year).exceptions.nonleague
        played = {(_fixture_period(slug, r), frozenset((r["home_program_id"], r["away_program_id"])))
                  for r in con.execute(
                      "SELECT week,game_date,home_program_id,away_program_id FROM games WHERE season_id=? "
                      "AND status='final' AND home_score IS NOT NULL AND away_score IS NOT NULL", (sid,))}
        for g in con.execute(
            "SELECT game_id,week,game_date,start_utc,date_only,tipoff_label,home_school,away_school,game_name,"
            "home_program_id,away_program_id,neutral_site,home_handicap_num,postseason,conference_game,bev,"
            "COALESCE(h.points,?) AS court FROM games g LEFT JOIN home_courts h "
            "ON h.season_id=g.season_id AND h.program_id=g.home_program_id "
            "WHERE g.season_id=? AND g.status='scheduled' AND home_score IS NULL AND away_score IS NULL "
            "AND home_program_id!=away_program_id ORDER BY game_date,start_utc,game_id", (s["home_advantage"], sid),
        ):
            home, away = teams.get(g["home_program_id"]), teams.get(g["away_program_id"])
            if not home or not away or (_fixture_period(slug, g), frozenset((home.pid, away.pid))) in played:
                continue
            day = _eastern_day(g)
            start = None if g["date_only"] else _parse_utc(g["start_utc"])
            if day < today or (start and cutoff and start <= cutoff):
                continue
            window = day if slug == "cbb" else ("postseason" if g["postseason"] else str(g["week"]))
            venue = 0. if g["neutral_site"] else g["court"]
            line = g["home_handicap_num"]
            league = g["game_id"] not in titles and _is_conference_game(g, home.conference, away.conference)
            if any(name == home.conference and week == g["week"] and school in (None, home.name, away.name)
                   for name, week, school in exceptions):
                league = False
            windows[window].append(Game(
                g["game_id"], _fixture_key(slug, year, g), home, away, venue, bool(g["neutral_site"]),
                -line if line is not None else home.rating - away.rating + venue, _when(g), g["game_name"],
                g["bev"], league, national.get(g["game_id"]),
            ))
    selection = brackets.field_selection(con, year) if slug == "cbb" and live else None
    return Season(slug, s["sport_id"], year, s["label"], s["latest_checkpoint"], s["home_advantage"],
                  clock, {t.slug: t for t in teams.values()}, dict(windows), finals, selection)


def assumed_margin(slug, line, mode):
    """Conditional mean of a variance-matched t14 margin, given this side wins.

    For a standard t variable, E[T | T > z] = (14 + z²) f(z) / (13 P(T > z)).
    Round before fitting so the margin on the ballot is exactly the observation.
    """
    if mode in MARGINS[slug]:
        return MARGINS[slug][mode]
    scale = _MARGIN_ERROR[slug] * sqrt(12 / 14)
    z = -line / scale
    density = gamma(7.5) / (sqrt(14 * pi) * gamma(7)) * (1 + z*z / 14) ** -7.5
    p = _win_probability(line, sport_slug=slug)
    mean = line + scale * (14 + z*z) * density / (13 * max(p, 1e-15))
    return max(.5, round(2 * mean) / 2)


def _value(query, key):
    value = query.get(key, "")
    return value if isinstance(value, str) else ""


def load_slate(con: sqlite3.Connection, slug: str, query: Mapping[str, str]) -> Slate | None:
    if slug not in MARGINS or not (season := _season(con, slug, con.total_changes)):
        return None
    windows = season.windows
    window = _value(query, "date" if slug == "cbb" else "week")
    if window not in windows:
        window = next(iter(windows), "")
    games = windows.get(window, [])
    conf = _value(query, "conf")
    if conf and conf in {conference_slug(t.conference) for t in season.teams.values()}:
        games = [g for g in games if any(conference_slug(t.conference) == conf for t in (g.home, g.away))]
    else:
        conf = ""
    focus = _value(query, "focus")
    selection = season.selection
    if slug == "cbb" and focus == "bubble" and selection:
        bubble = {r["slug"] for r in selection.at_large[-4:] + selection.out[:8]}
        games = [g for g in games if g.home.slug in bubble or g.away.slug in bubble]
    elif slug == "cbb" and focus == "top25":
        games = [g for g in games if min(g.home.rank, g.away.rank) <= 25]
    elif slug == "cfb" and focus in ("cfp", "bowls") and window == "postseason":
        games = [g for g in games if (g.stage is not None) == (focus == "cfp")]
    else:
        focus = ""
    total = len(games)
    page = 1
    if slug == "cbb":
        requested = _value(query, "page")
        if requested in {str(i) for i in range(1, (total + PAGE_SIZE - 1) // PAGE_SIZE + 1)}:
            page = int(requested)
        games = sorted(games, key=lambda g: -(g.bev or 0))[(page - 1) * PAGE_SIZE:page * PAGE_SIZE]
    mode = _value(query, "margin")
    if mode not in MARGINS[slug]:
        mode = "expected"
    picks = {}
    # Resolve only visible, unscored fixtures. Stable keys survive database row renumbering.
    for g in games:
        keys = ("pick_" + g.key, f"pick_{g.game_id}")
        sides = {_value(query, k) for k in keys if k in query}
        if len(sides) == 1 and (side := sides.pop()) in ("home", "away"):
            margin = assumed_margin(slug, g.line if side == "home" else -g.line, mode)
            picks[g.game_id] = Pick(g, side, margin)
    team = _value(query, "team")
    return Slate(season, window, conf, focus, page, total, games, mode, picks, team if team in season.teams else "")


def project_ratings(con, season, picks):
    """Apply only the CORS part of a ballot, shared with the rooting guide."""
    teams = list(season.teams.values())
    pos = {t.pid: i for i, t in enumerate(teams)}
    cov, _ = sim.posterior_covariance(con, season.slug, season.year, pos, checkpoint_code=season.code)
    basketball = season.slug == "cbb"
    if basketball:
        for row in cov:
            row.append(0.)
        cov.append([0.] * len(teams) + [.25])
    changes = [0.] * len(cov)
    observations = []
    for pick in picks:
        g = pick.game
        prior = g.home.rating - g.away.rating + g.venue
        matchup = sim.Game(pos[g.home.pid], pos[g.away.pid], prior, neutral=g.neutral)
        observations.append((matchup, pick.margin if pick.side == "home" else -pick.margin, g.line))
    sim._update(changes, cov, observations, basketball, elapsed=1)
    center = sum(changes[:len(teams)]) / len(teams)
    updated = [replace(t, rating=t.rating + changes[i] - center) for i, t in enumerate(teams)]
    updated.sort(key=lambda t: (-t.rating, t.rank))
    return {t.slug: replace(t, rank=i) for i, t in enumerate(updated, 1)}


@lru_cache(maxsize=64)
def _race(con, slug, sport_id, year, conf, choices, revision):
    race = load_race(con, slug, sport_id, year, conf)
    by_id = dict(choices)
    locks = {g.key: by_id[g.game_id] for g in race.pending if g.game_id in by_id}
    if not locks:
        return {}
    result = project(race, slug, locks, year, conference_slug(conf), include_swings=False)
    return {r["slug"]: (result.titles[i], result.titles_high[i]) for i, r in enumerate(race.members)}


def _standings(con, season, picks, after):
    races = defaultdict(list)
    championships = season.clock.championships.copy()
    for pick in picks:
        g = pick.game
        conf = g.home.conference
        final = championships.get(conf)
        title = final and final.game_id == g.game_id and not final.winner
        if title:
            championships[conf] = replace(final, home_score=int(pick.side == "home"), away_score=int(pick.side == "away"))
        if g.league:
            races[conf].append((g.game_id, pick.side))
        for team in (g.away, g.home):
            t = after[team.slug]
            won = team == pick.winner
            record = t.record
            if match := _RECORD_RE.fullmatch(record or ""):
                w, l, ties = match.groups()
                record = f"{int(w) + won}–{int(l) + (not won)}" + (f"–{ties}" if ties else "")
            after[t.slug] = replace(
                t, record=record,
                wins=t.wins + won if g.league and t.wins is not None else t.wins,
                games=t.games + 1 if g.league and t.games is not None else t.games,
                title=(float(won),) * 2 if title else t.title,
            )
    for conf, choices in races.items():
        if conf in championships and championships[conf].winner:
            continue
        odds = _race(con, season.slug, season.sport_id, season.year, conf, tuple(choices), con.total_changes)
        for slug, title in odds.items():
            if slug in after:
                after[slug] = replace(after[slug], title=title)
    return championships


def _bubble(selection, picks):
    if not selection:
        return None
    sheets = selection.sheets
    delta = Counter()
    for pick in picks:
        g = pick.game
        for team, opponent, venue in ((g.home, g.away, g.venue), (g.away, g.home, -g.venue)):
            expected = bubble_win_probability(sheets.bubble, opponent.rating, venue)
            delta[team.slug] += float(team == pick.winner) - expected
    order = selection.at_large + selection.out
    before = {r["slug"]: i for i, r in enumerate(order)}
    after = _outcome(selection, delta).positions if delta else before
    wab = {slug: (t.wab, t.wab + delta[slug]) for slug, t in sheets.teams.items()}
    return Bubble(len(selection.at_large), before, after, wab)


def _playoff(con, slate, after, championships):
    season = slate.season
    field = brackets.load_bracket(con, "cfb", season.year)
    if not field:
        return {}, {}
    if not field.confirmed:
        rows = [dict(slug=t.slug, canonical_name=t.name, rank=t.rank, rating_num=t.rating,
                     conference=t.conference, actual_conf_games=t.games, actual_conf_wins=t.wins)
                for t in after.values()]
        projected = brackets._football(rows, season.year, True, season.hfa, season.code, championships)
        before = {t.slug: t.seed for t in field.teams}
        later = {t.slug: t.seed for t in projected.teams} if projected else {}
        return {}, {s: (before.get(s), later.get(s)) for s in season.teams}
    locks = {}
    for pick in slate.picks.values():
        g = pick.game
        if g.stage is None:
            continue
        for match in field.matches:
            if match.stage != g.stage:
                continue
            left, right = ({field.teams[i].slug for i in field.entrants[node]} for node in (match.left, match.right))
            if (g.home.slug in left and g.away.slug in right) or (g.away.slug in left and g.home.slug in right):
                locks["pick_" + match.key] = pick.winner.slug
                break
    before = brackets.calculate_correlated(field, {}, con=con, year=season.year).odds
    later = brackets.calculate_correlated(field, locks, con=con, year=season.year).odds if locks else before
    return {t.slug: (before[i], later[i]) for i, t in enumerate(field.teams) if before[i][-1] or later[i][-1]
            or any(t.slug in (g.home.slug, g.away.slug) for g in slate.games if g.stage is not None)}, {}


def project_slate(con: sqlite3.Connection, slate: Slate) -> Effects:
    season = slate.season
    picks = slate.picks.values()
    after = project_ratings(con, season, picks) if picks else season.teams.copy()
    championships = _standings(con, season, picks, after)
    odds, seeds = _playoff(con, slate, after, championships) if season.slug == "cfb" and season.windows else ({}, {})
    return Effects(after, _bubble(season.selection, picks), odds, seeds)
