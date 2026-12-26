"""One other game that changes a team's postseason outlook or CORS standing."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import re
import sqlite3
from typing import TYPE_CHECKING, Literal
from urllib.parse import urlencode

from .bubble_scenarios import game_outcomes, upcoming_games
from .conference_policies import policy_for
from .render import _conference_slug, _win_probability
from .render_brackets import calculate, field_selection, load_bracket
from .render_bubble import LAST_IN, _game_forecast, _place
from .render_simulator import prepare_schedules
from .render_watch import _day_text, _when
from .rooting_slate import rooting_slate
from .season_clock import season_clock

if TYPE_CHECKING:
    from .team_file import FilePanel


@dataclass(frozen=True)
class RootingInterest:
    sport: str
    program_id: int
    year: int
    kind: Literal["bubble", "playoff", "conference", "ranking", "idle"]
    preferred_team: str
    opponent_team: str
    game_label: str
    when_text: str
    win_prob: float | None
    headline: str
    verdict: str
    href: str
    link_label: str
    accent: Literal["rise", ""] = "rise"


@lru_cache(maxsize=8)
def _tournament_listed(con, season_id, _revision):
    """Match Bubble Watch's schedule guard once for all teams on a release."""
    return con.execute("SELECT 1 FROM games WHERE season_id=? AND ncaa_round!='' LIMIT 1",
                       (season_id,)).fetchone() is not None


def _bubble_teams(selection):
    return selection.at_large[-LAST_IN:] + selection.out[:4]


@lru_cache(maxsize=8)
def _bubble_games(con, season_id, year, days, _revision):
    """Share both outcomes of each game across all teams near the cut."""
    selection = field_selection(con, year)
    teams = selection.sheets.teams
    games = upcoming_games(con, season_id, selection.sheets.cutoff)
    # Only a participant can move past a bystander, by at most one WAB.
    nearby = _bubble_teams(selection)
    low, high = teams[nearby[-1]["slug"]].wab - 1, teams[nearby[0]["slug"]].wab + 1
    contenders = {row["slug"] for row in selection.at_large + selection.out
                  if low <= teams[row["slug"]].wab <= high}
    rows = []
    for day in days:
        for game in games[day]:
            if game["home"] not in contenders and game["away"] not in contenders:
                continue
            away, home = teams.get(game["away"]), teams.get(game["home"])
            if not away or not home:
                continue
            margin, _, _ = _game_forecast(game, away, home)
            home_p = _win_probability(margin, sport_slug="cbb")
            # Neither side of a near-certain result is a useful rooting choice.
            if min(home_p, 1 - home_p) >= .01 and (outcomes := game_outcomes(selection, game)):
                rows.append((day, game, away, home, home_p, outcomes))
    return rows


def _bubble(con, season_id, year, program_id, slug):
    selection = field_selection(con, year)
    if not selection or not selection.at_large or not selection.out:
        return None
    cut = len(selection.at_large)
    # Bubble Watch's last four in and first four out.
    start = max(0, cut - LAST_IN)
    before = next((i for i, row in enumerate(_bubble_teams(selection), start) if row["slug"] == slug), None)
    if before is None:
        return None
    days = sorted(upcoming_games(con, season_id, selection.sheets.cutoff))
    # Stay on Bubble Watch's default two game dates whenever they offer a choice.
    for window in (days[:2], days[2:3]):
        best = None
        games = _bubble_games(con, season_id, year, tuple(window), con.total_changes)
        for day, game, away, home, home_p, outcomes in games:
            if slug in (game["away"], game["home"]):
                continue
            a, b = (outcome.positions[slug] for outcome in outcomes)
            if a == b:
                continue
            winner, loser, chance = (away, home, 1 - home_p) if a < b else (home, away, home_p)
            good, bad = sorted((a, b))
            # Prefer a bid changing hands, then the likelihood of the result that
            # moves this team (including the danger to a team currently in).
            impact = chance if good < before else 1 - chance
            rank = (good < cut <= bad, impact * (bad - good))
            if best is not None and rank <= best[0]:
                continue
            name = selection.sheets.teams[slug].name
            if good < cut <= bad:
                change = "stays in" if before < cut else "moves into"
                effect = f"{name} {change} the projected field"
            else:
                effect = (f"{name} is {_place(good, cut).lower()} in the at-large race "
                          f"instead of {_place(bad, cut).lower()}")
            params = {"team": slug}
            if day not in days[:2]:
                params["day"] = day
            site = "vs." if game["neutral_site"] else "at"
            best = rank, RootingInterest(
                "cbb", program_id, year, "bubble", winner.name, loser.name, f"{away.name} {site} {home.name}",
                _day_text(day) if game["date_only"] else _when(game), chance, f"Root for {winner.name}",
                f"If {winner.name} beats {loser.name} on {_day_text(day)} ({chance:.1%} chance), "
                f"{effect}, holding other games fixed.",
                "/cbb/bubble?" + urlencode(params) + "#who-gets-bumped", "Bubble Watch",
            )
        if best is not None:
            return best[1]
    return None


@lru_cache(maxsize=8)
def _playoff_games(con, year, _revision):
    """Two exact picks per open matchup, shared by every team in this field."""
    field = load_bracket(con, "cfb", year)
    if (not field or (field.confirmed and not field.semifinals_verified)
            or any(t.rating is None for t in field.teams)):
        return {}
    fixtures = {(g.stage, frozenset((g.home, g.away))): g for g in season_clock(con, "cfb", year).games}
    programs = dict(con.execute("SELECT p.slug,p.program_id FROM programs p JOIN sports sp USING(sport_id) "
                                "WHERE sp.slug='cfb'"))
    base = calculate(field, {})
    best = {}
    for node, (match, choices) in enumerate(zip(field.matches, base.choices), len(field.teams)):
        if node in field.results or len(choices) != 2:
            continue
        a, b = choices
        left, right = field.teams[a], field.teams[b]
        game = fixtures.get((match.stage, frozenset((left.name, right.name))))
        if field.confirmed and not game:
            continue
        label, when = field.rounds[match.stage].lower(), ""
        if game:
            scheduled = con.execute(
                "SELECT tipoff_label,start_utc,date_only,game_date,week FROM games WHERE game_id=? "
                "AND status='scheduled' AND home_score IS NULL AND away_score IS NULL", (game.game_id,),
            ).fetchone()
            if not scheduled:
                continue
            bowl = re.search(r"\b(\w+ Bowl)\b", game.label, re.I)
            if bowl:
                label = bowl[1]
            when = _when(scheduled)
        key = "pick_" + match.key
        first, second = (calculate(field, {key: t.slug}).odds for t in (left, right))
        for i, team in enumerate(field.teams):
            if i in choices or base.odds[i][-1] <= 0:
                continue
            pa, pb = first[i][-1], second[i][-1]
            swing = abs(pa - pb)
            if swing < .003 or (team.slug in best and swing <= best[team.slug][0]):
                continue
            winner, loser = (a, b) if pa > pb else (b, a)
            preferred, other = field.teams[winner], field.teams[loser]
            query = urlencode({"sim_mode": "independent", key: preferred.slug})
            intro = "If" if field.confirmed else "In the projected bracket, if"
            verdict = (f"{intro} {preferred.name} beats {other.name} in the {label}, "
                       f"{team.name}’s national title odds are {max(pa, pb):.1%} versus {min(pa, pb):.1%} if {other.name} wins.")
            best[team.slug] = swing, RootingInterest(
                "cfb", programs[team.slug], year, "playoff", preferred.name, other.name, label, when,
                field.probability[winner][loser], f"Root for {preferred.name}", verdict,
                f"/cfb/playoff?{query}#advancement", "Playoff bracket",
            )
    return {slug: choice for slug, (_, choice) in best.items()}


def _conference(con, sport, season_id, year, program_id, clock):
    team = con.execute(
        "SELECT m.conference,p.canonical_name FROM season_members m JOIN programs p USING(program_id) "
        "JOIN conference_sim_baselines b USING(season_id,program_id) WHERE season_id=? AND program_id=? "
        "AND b.win_title_prob>0 AND b.win_title_prob<1", (season_id, program_id),
    ).fetchone()
    if not team:
        return None
    league, name = team
    conf = _conference_slug(league)
    final = clock.championships.get(league)
    if (final and final.winner) or not policy_for(sport, year, conf).seeding_verified:
        return None
    schedule = prepare_schedules(con).get(season_id, {}).get(conf)
    if not schedule or schedule.legacy:
        return None
    # Use only the simulator's published swing for this specific team. Small
    # differences in sampled conference odds can be noise, unlike exact CFP odds.
    best = None
    for fixture in schedule.fixtures:
        if len(fixture) < 6 or not isinstance(fixture[5], dict):
            continue
        swing = fixture[5].get("title_swing")
        if not swing or swing["team"] != name:
            continue
        home, away = swing["home"], swing["away"]
        gap = abs(home - away)
        if round(gap, 4) < .02 or (best and gap <= best[0]):
            continue
        _, game_id, home_p, label, when = fixture[:5]
        if not (0 < home_p < 1 and 0 <= home <= 1 and 0 <= away <= 1):
            continue
        game = con.execute(
            "SELECT h.canonical_name,a.canonical_name FROM games g "
            "JOIN programs h ON h.program_id=g.home_program_id JOIN programs a ON a.program_id=g.away_program_id "
            "WHERE g.game_id=? AND g.season_id=? AND g.status='scheduled' AND g.home_score IS NULL "
            "AND g.away_score IS NULL AND ? NOT IN (g.home_program_id,g.away_program_id)",
            (game_id, season_id, program_id),
        ).fetchone()
        if not game:
            continue
        winner, loser, chance = (game[0], game[1], home_p) if home > away else (game[1], game[0], 1 - home_p)
        date = _day_text(when[:10]) if re.match(r"\d{4}-\d{2}-\d{2}", when) else when
        timing = f" on {date}" if date and date != when else f" in {when}" if when else ""
        best = gap, RootingInterest(
            sport, program_id, year, "conference", winner, loser, label, date, chance, f"Root for {winner}",
            f"If {winner} beats {loser}{timing}, {name}’s projected {league} title odds are {max(home, away):.1%} "
            f"versus {min(home, away):.1%} if {loser} wins.",
            f"/{sport}/simulator?" + urlencode({"conf": conf}), "Conference race",
        )
    return best[1] if best else None


def _ranking(con, sport, program_id, year):
    result = rooting_slate(con, sport, year, program_id)
    if result is None:
        return None
    slate, choice = result
    if not slate:
        return RootingInterest(
            sport, program_id, year, "idle", "", "", "", "", None, "No outside game to pick",
            "There’s no other matchup between ranked teams to root for on the remaining schedule.",
            f"/{sport}", "CORS rankings", accent="",
        )
    pick, = slate.picks.values()
    game = pick.game
    team = slate.season.teams[slate.team]
    winner = pick.winner.name
    loser = game.away.name if pick.side == "home" else game.home.name
    date = _day_text(slate.window) if sport == "cbb" else game.when.split(" · ")[0]
    when = f"in {date}" if date.startswith("Week ") else f"on {date}"
    a, b = choice.better, choice.worse
    if choice.metric == "rank":
        effect = f"{team.name} projects at #{a} in CORS if {winner} wins and #{b} if {loser} wins"
    elif choice.metric == "rating":
        effect = f"{team.name}’s CORS rating is {a:.2f} if {winner} wins and {b:.2f} if {loser} wins"
    elif a <= 0:
        effect = f"{team.name} trails {loser} by {-a:.2f} CORS points instead of {-b:.2f}"
    elif b >= 0:
        effect = f"{team.name} leads {loser} by {a:.2f} CORS points instead of {b:.2f}"
    else:
        effect = f"{team.name} leads {loser} by {a:.2f} CORS points instead of trailing by {-b:.2f}"
    chance = _win_probability(game.line if pick.side == "home" else -game.line, sport_slug=sport)
    label = f"{game.away.name} {'vs.' if game.neutral else 'at'} {game.home.name}"
    return RootingInterest(
        sport, program_id, year, "ranking", winner, loser, label, game.when, chance, f"Root for {winner}",
        (f"With a {pick.margin:g}-point margin {when}, {effect}." if choice.metric != "gap" else
         f"If {winner} beats {loser} by {pick.margin:g} {when}, {effect} for a {pick.margin:g}-point {loser} win."),
        f"/{sport}/slate?" + urlencode(choice.query) + "#slate-results", "Play the Slate",
    )


def team_rooting_interest(con: sqlite3.Connection, sport_slug: str, program_id: int, year: int) -> RootingInterest | None:
    """Prefer an active race, then compare rankings even for teams out of the postseason."""
    if sport_slug not in ("cfb", "cbb"):
        return None
    try:
        row = con.execute(
            "SELECT s.season_id,p.slug FROM seasons s JOIN sports sp USING(sport_id) JOIN programs p USING(sport_id) "
            "WHERE sp.slug=? AND p.program_id=? AND s.year=? AND s.year=sp.current_season AND s.is_final=0",
            (sport_slug, program_id, year),
        ).fetchone()
        if not row:
            return None
        season_id, slug = row
        clock = season_clock(con, sport_slug, year)
        if clock.phase == "final":
            return None
        tournament = clock.games or (sport_slug == "cbb" and _tournament_listed(con, season_id, con.total_changes))
        if sport_slug == "cbb" and not tournament:
            if choice := _bubble(con, season_id, year, program_id, slug):
                return choice
        elif sport_slug == "cfb":
            if choice := _playoff_games(con, year, con.total_changes).get(slug):
                return choice
        if not tournament:
            if choice := _conference(con, sport_slug, season_id, year, program_id, clock):
                return choice
        return _ranking(con, sport_slug, program_id, year)
    except (sqlite3.OperationalError, KeyError, IndexError, TypeError, ValueError):
        # Older releases may lack a source table, a rating, or a complete fixture payload.
        return None


def rooting_file_panel(con, sport_slug, program_id, year) -> FilePanel | None:
    from .team_file import FilePanel

    choice = team_rooting_interest(con, sport_slug, program_id, year)
    if not choice:
        return None
    return FilePanel("rooting", "stakes", "Who to Root For", choice.headline, choice.verdict, choice.href,
                     choice.accent, link_label=choice.link_label)
