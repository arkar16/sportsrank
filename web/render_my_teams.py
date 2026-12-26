"""My Teams: schools a visitor follows on their own device.

The followed list lives in the visitor's browser (``sr-my-teams``) or in the address of
``/my-teams?teams=...``. Nothing here stores it, and the public pages never depend on it.
``/my-teams/panel`` returns the cards as an HTML fragment for ``my-teams.js`` to place on ``/``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from html import escape
import re
import sqlite3
from urllib.parse import quote

from . import ranking_movement
from .archive_forms import select
from .render import (
    _basketball_estimates,
    _format_win_chance,
    _layout,
    _provisional_lines,
    _schedule_line,
    _schedule_order,
    _season_team_directory,
    _team_label,
    _versioned_asset,
    football_next_week,
    game_card_path,
    game_name,
)
from .render_home import _normalize_record
from .render_watch import _EASTERN, _day_text, _eastern_day, _parse_utc, _ranks_at, _when

try:
    from .rooting_index import team_rooting_interest
except ImportError:
    team_rooting_interest = None

PATH = "/my-teams"
PANEL_PATH = "/my-teams/panel"
SCRIPT = "/cfb/assets/my-teams.js"
MAX_FOLLOWED_TEAMS = 12
# Entries read from one address. Unknown schools do not use up the limit above, so allow some slack.
_MAX_ENTRIES = 64
_SPORT_NOUNS = {"cfb": "football", "cbb": "basketball"}
_SPORT_LABELS = {"cfb": "College football", "cbb": "Men’s basketball"}
_SLUG = re.compile(r"[a-z0-9-]{1,80}")
_NOT_PLAYED = frozenset({"cancelled", "canceled", "postponed"})
# Bubble Watch covers the teams near the cut line. Everyone else has a conference race to follow.
_BUBBLE_OUT = "Out"


@dataclass(frozen=True)
class _Season:
    """What every card for one sport shares."""

    slug: str
    season: sqlite3.Row
    checkpoint: sqlite3.Row | None
    clock: datetime | None
    next_week: int | None
    complete: bool
    ranks: dict[str, int]
    links: dict[str, str]
    marks: dict[str, str]
    provisional: dict[int, str]

    @property
    def year(self) -> int:
        return int(self.season["year"])

    def is_ahead(self, game: sqlite3.Row) -> bool:
        """Whether a game is still to start by the data's own clock. A past date without a score is not."""
        if self.complete or game["home_score"] is not None or game["away_score"] is not None:
            return False
        if game["status"] in _NOT_PLAYED:
            return False
        start, day = _parse_utc(game["start_utc"]), _eastern_day(game)
        if self.clock is not None and start is not None and not game["date_only"]:
            return start > self.clock
        if self.clock is not None and day:
            return day >= self.clock.astimezone(_EASTERN).date().isoformat()
        return self.next_week is not None and int(game["week"]) >= self.next_week


def follow_script(con: sqlite3.Connection) -> str:
    return f'<script src="{escape(_versioned_asset(con, SCRIPT))}" defer></script>'


def follow_team_button(sport_slug: str, team_slug: str, school_name: str) -> str:
    """Stays hidden until my-teams.js confirms that this browser can save the choice."""
    sport, slug = escape(sport_slug), escape(team_slug)
    return (
        f'<button type="button" class="follow-team-btn" data-follow-team="{sport}:{slug}" data-follow-sport="{sport}" '
        f'data-follow-slug="{slug}" data-follow-name="{escape(school_name)}" aria-pressed="false" hidden>Follow</button>'
    )


def is_personal(query: Mapping[str, str]) -> bool:
    """Whether an address carries someone's list, so shared caches must not keep the page."""
    return not {"teams", *_SPORT_NOUNS}.isdisjoint(query)


def parse_teams(raw: str) -> list[tuple[str, str]]:
    """Well-formed ``sport:slug`` entries in order, without repeats."""
    pairs: dict[tuple[str, str], None] = {}
    for entry in raw.split(",", _MAX_ENTRIES)[:_MAX_ENTRIES]:
        sport, _, slug = (part.strip().lower() for part in entry.partition(":"))
        if sport in _SPORT_NOUNS and _SLUG.fullmatch(slug):
            pairs[sport, slug] = None
    return list(pairs)


def _resolve(con: sqlite3.Connection, pairs: list[tuple[str, str]]) -> list[sqlite3.Row]:
    """Known programs for these entries. Older addresses and numeric ids lead to the current slug, as on team pages."""
    fields = "SELECT p.*, s.slug AS sport_slug FROM programs p JOIN sports s ON s.sport_id = p.sport_id"
    lookups = [f"{fields} WHERE s.slug = ? AND p.slug = ?"]
    if con.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'program_aliases'").fetchone():
        lookups.insert(0, f"{fields} JOIN program_aliases a ON a.program_id = p.program_id AND a.sport_id = p.sport_id "
                          "WHERE s.slug = ? AND a.alias_slug = ?")
    found: dict[int, sqlite3.Row] = {}
    for pair in pairs:
        row = next(filter(None, (con.execute(sql, pair).fetchone() for sql in lookups)), None)
        if row is not None:
            found.setdefault(row["program_id"], row)
        if len(found) == MAX_FOLLOWED_TEAMS:
            break
    return list(found.values())


def _followed(con: sqlite3.Connection, query: Mapping[str, str]) -> list[sqlite3.Row]:
    """The list in the address, plus schools just chosen in the form."""
    pairs = parse_teams(query.get("teams", ""))
    chosen = parse_teams(",".join(f"{sport}:{query[sport]}" for sport in _SPORT_NOUNS if query.get(sport)))
    return _resolve(con, pairs + [pair for pair in chosen if pair not in pairs])


def _key(program: sqlite3.Row) -> str:
    return f'{program["sport_slug"]}:{program["slug"]}'


def _joined(programs: list[sqlite3.Row]) -> str:
    return ",".join(map(_key, programs))


def _load_season(con: sqlite3.Connection, slug: str) -> _Season | None:
    season = con.execute(
        "SELECT sn.*, s.current_season, s.updated_at AS sport_updated FROM seasons sn JOIN sports s USING(sport_id) "
        "WHERE s.slug = ? AND sn.is_ranked = 1 ORDER BY sn.year = s.current_season DESC, sn.year DESC LIMIT 1",
        (slug,),
    ).fetchone()
    if season is None:
        return None
    season_id = int(season["season_id"])
    cp = con.execute(
        "SELECT * FROM checkpoints WHERE season_id = ? ORDER BY sort_order DESC LIMIT 1", (season_id,),
    ).fetchone()
    # Football ranking times say when an archive was rebuilt, so the sport's own update is its clock.
    times = [season["updated_at"], season["sport_updated"]]
    times = times[::-1] if slug == "cfb" else [*((cp["cutoff_utc"], cp["updated_at"]) if cp else ()), *times]
    links, marks = _season_team_directory(con, season_id)
    return _Season(
        slug=slug, season=season, checkpoint=cp,
        clock=next(filter(None, map(_parse_utc, times)), None),
        next_week=football_next_week(con, season_id, cp["code"]) if cp and slug == "cfb" else None,
        complete=bool(season["is_final"]) or (cp is not None and cp["code"] == "FINAL"),
        ranks=_ranks_at(con, cp["checkpoint_id"] if cp else None), links=links, marks=marks,
        provisional=_provisional_lines(con, season_id) if slug == "cfb" else {},
    )


def _opponent(season: _Season, game: sqlite3.Row, at_home: bool, *, ranked: bool) -> str:
    name = game["away_school"] if at_home else game["home_school"]
    site = "vs" if at_home or game["neutral_site"] else "at"
    rank = f"#{season.ranks[name]} " if ranked and name in season.ranks else ""
    return f'{site} <span class="my-team-opponent">{rank}{_team_label(name, season.links.get(name), season.marks.get(name))}</span>'


def _next_game(con: sqlite3.Connection, season: _Season, program: sqlite3.Row, ranked: bool, game: sqlite3.Row) -> str:
    at_home = game["home_program_id"] == program["program_id"]
    title = f' <span class="my-team-event">{escape(game_name(game))}</span>' if game_name(game) else ""
    facts = []
    line = _schedule_line(game, season.provisional)
    if line is not None:
        handicap = Decimal(line) if at_home else Decimal(line).copy_negate()
        spread = format(handicap.normalize(), "+f") if handicap else "Pick’em"
        facts = [f"CORS spread <strong>{spread}</strong>",
                 f"Win chance <strong>{_format_win_chance(handicap, sport_slug=season.slug)}</strong>"]
    elif season.slug == "cbb" and ranked and not game["postseason"]:
        team = {"program_id": program["program_id"], "season_id": season.season["season_id"],
                "home_advantage": season.season["home_advantage"]}
        facts = [f"Win chance <strong>{chance:.0%}</strong>"
                 for chance in _basketball_estimates(con, team, season.checkpoint, [game])]
    card = game_card_path(game, season.slug, season.year, provisional=game["game_id"] in season.provisional)
    facts.append(f'<a href="{escape(card)}">Game card</a>' if card else '<a href="/watch">Watch guide</a>')
    return (
        f'<p class="my-team-game"><span class="my-team-label">Next game</span> '
        f'<span class="my-team-when">{escape(_when(game))}</span><br>{_opponent(season, game, at_home, ranked=True)}{title}</p>'
        f'<p class="my-team-line">{" · ".join(facts)}</p>'
    )


def _last_game(season: _Season, program: sqlite3.Row, game: sqlite3.Row) -> str:
    at_home = game["home_program_id"] == program["program_id"]
    own, other = (game["home_score"], game["away_score"]) if at_home else (game["away_score"], game["home_score"])
    letter, meaning = ("W", "Win") if own > other else ("L", "Loss") if own < other else ("T", "Tie")
    day = _eastern_day(game)
    when = _day_text(day) if day else f'Week {game["week"]}'
    return (
        f'<p class="my-team-game"><span class="my-team-label">Last game</span> '
        f'<span class="my-team-when">{escape(when)}</span><br><abbr title="{meaning}">{letter}</abbr> '
        f'<strong>{own}–{other}</strong> {_opponent(season, game, at_home, ranked=False)}</p>'
    )


def _games_html(con: sqlite3.Connection, season: _Season, program: sqlite3.Row, ranked: bool) -> str:
    games = sorted(con.execute(
        "SELECT * FROM games WHERE season_id = ? AND (home_program_id = ? OR away_program_id = ?)",
        (season.season["season_id"], program["program_id"], program["program_id"]),
    ), key=_schedule_order)
    if ahead := next(filter(season.is_ahead, games), None):
        return _next_game(con, season, program, ranked, ahead)
    finals = [g for g in games if g["home_score"] is not None and g["away_score"] is not None]
    # Undated games sort last, so the week decides between them and dated ones.
    last = max(finals, key=lambda g: (int(g["week"]), _eastern_day(g), g["start_utc"], g["game_id"]), default=None)
    label = escape(season.season["label"])
    note = f"The {label} season is complete." if season.complete else "No upcoming game is listed."
    return (_last_game(season, program, last) if last else "") + f'<p class="my-team-line">{note}</p>'


def _rooting_html(con: sqlite3.Connection, season: _Season, program: sqlite3.Row) -> str:
    """The same rooting interest as the team's Season File."""
    interest = team_rooting_interest(con, season.slug, program["program_id"], season.year) if team_rooting_interest else None
    if not interest:
        return ""
    return _stake("Who to root for", f"<strong>{escape(interest.headline)}.</strong> {escape(interest.verdict)}",
                  f'<a href="{escape(interest.href)}">{escape(interest.link_label)}</a>')


def _stake(label: str, text: str, link: str) -> str:
    return f'<p class="my-team-stake"><span class="my-team-label">{escape(label)}</span> {" · ".join(filter(None, (text, link)))}</p>'


def _race_html(con: sqlite3.Connection, season: _Season, program: sqlite3.Row) -> str:
    """The race this team is still in: a playoff or tournament, the bubble, or its conference."""
    from .render_brackets import load_bracket
    from .render_outlook import _active, _conference_rows, _national_rows
    from .season_clock import season_clock

    sport, slug, year, season_id = season.slug, program["slug"], season.year, int(season.season["season_id"])
    if season.complete or year != season.season["current_season"]:
        return ""
    phase = season_clock(con, sport, year).phase
    if phase == "final":
        return ""
    if phase.startswith("postseason"):
        field = load_bracket(con, sport, year)
        if field is None or not field.confirmed:
            return ""
        place = next((i for i, team in enumerate(field.teams) if team.slug == slug), None)
        if place is None or any(place in field.entrants[node] and winner != place for node, winner in field.results.items()):
            return ""
        if sport == "cfb":
            return _stake("Still in it", "College Football Playoff", '<a href="/cfb/playoff">Playoff bracket</a>')
        return _stake("Still in it", "NCAA tournament", '<a href="/cbb/bracket">Bracket</a>')
    if not _active(con, sport, season_id):
        return ""
    national = _national_rows(con, sport, year).get(slug)
    if national and national[0][1] != _BUBBLE_OUT:
        facts = dict(national)
        label, status = national[0]
        seed = f' · Seed {escape(facts["Seed"])}' if "Seed" in facts else ""
        link = ('<a href="/cfb/playoff">Playoff bracket</a>' if sport == "cfb"
                else f'<a href="/cbb/bubble?team={quote(slug)}">Bubble Watch</a>')
        return _stake(label, f"{escape(status)}{seed}", link)
    if race := _conference_rows(con, season_id, year).get(slug):
        conference, ((label, value), *_) = race
        return _stake(label, escape(value), f'<a href="/{sport}/simulator?conf={quote(conference)}">Conference race</a>')
    return ""


def _card_html(con: sqlite3.Connection, season: _Season | None, program: sqlite3.Row, remove: str) -> str:
    sport, school = program["sport_slug"], program["canonical_name"]
    history = f'/{sport}/teams/{program["slug"]}'
    row = con.execute(
        "SELECT * FROM rankings WHERE checkpoint_id = ? AND program_id = ?",
        (season.checkpoint["checkpoint_id"], program["program_id"]),
    ).fetchone() if season and season.checkpoint else None
    if row is None:
        when = f' in {escape(season.season["label"])}' if season else ""
        body = f'<p class="my-team-line">Not ranked{when}. <a href="{escape(history)}">Season records</a></p>'
    else:
        stats = (("CORS rank", f'#{row["rank"]}'), ("Rating", ranking_movement.format_rating(row["rating"])),
                 ("Record", escape(_normalize_record(row["record_text"]))))
        body = (
            '<dl class="my-team-stats">' + "".join(f"<div><dt>{name}</dt><dd>{value}</dd></div>" for name, value in stats) + "</dl>"
            + _games_html(con, season, program, True)
            + (_rooting_html(con, season, program) or _race_html(con, season, program))
        )
    href = f"{history}/{season.year}" if row is not None else history
    return (
        f'<li class="my-team" data-team="{escape(_key(program))}"><div class="my-team-head">'
        f'<h3>{_team_label(school, href, program["mark_path"])}</h3>'
        f'<span class="my-team-sport">{_SPORT_NOUNS[sport].title()}</span>{remove}</div>{body}</li>'
    )


def _remove_button(program: sqlite3.Row, kind: str = "button") -> str:
    label = f'Unfollow {program["canonical_name"]} {_SPORT_NOUNS[program["sport_slug"]]}'
    return (f'<button type="{kind}" class="my-team-remove" data-unfollow="{escape(_key(program))}" '
            f'aria-label="{escape(label)}">Remove</button>')


def _remove_form(program: sqlite3.Row, programs: list[sqlite3.Row]) -> str:
    """Removal that needs no script: load the same page with a list that leaves this school out."""
    rest = _joined([p for p in programs if p is not program])
    return (f'<form class="my-team-remove-form" method="get" action="{PATH}"><input type="hidden" name="teams" '
            f'value="{escape(rest)}">{_remove_button(program, "submit")}</form>')


def _cards_html(con: sqlite3.Connection, programs: list[sqlite3.Row], *, forms: bool = False) -> str:
    seasons = {sport: _load_season(con, sport) for sport in dict.fromkeys(p["sport_slug"] for p in programs)}
    return '<ul class="my-teams-grid">' + "".join(
        _card_html(con, seasons[p["sport_slug"]], p, _remove_form(p, programs) if forms else _remove_button(p))
        for p in programs
    ) + "</ul>"


def render_my_teams_panel(con: sqlite3.Connection, query: Mapping[str, str]) -> str:
    """The cards as a fragment. ``data-canonical-teams`` lets the browser save current slugs in place of old ones."""
    programs = _followed(con, query)
    head = (
        '<div class="my-teams-head"><h2>My Teams</h2><a href="/my-teams">Edit teams</a></div>' + _cards_html(con, programs)
    ) if programs else ""
    return f'<div class="my-teams-panel" data-canonical-teams="{escape(_joined(programs))}">{head}</div>'


def _picker_html(con: sqlite3.Connection, programs: list[sqlite3.Row]) -> str:
    """One list per sport of the schools in its newest ranking."""
    controls = []
    for sport, label in _SPORT_LABELS.items():
        schools = con.execute(
            "SELECT p.slug, p.canonical_name FROM rankings r JOIN programs p USING(program_id) WHERE r.checkpoint_id = ("
            "SELECT cp.checkpoint_id FROM checkpoints cp JOIN seasons sn USING(season_id) JOIN sports s USING(sport_id) "
            "WHERE s.slug = ? AND sn.is_ranked = 1 "
            "ORDER BY sn.year = s.current_season DESC, sn.year DESC, cp.sort_order DESC LIMIT 1) "
            "ORDER BY p.canonical_name COLLATE NOCASE",
            (sport,),
        ).fetchall()
        if schools:
            controls.append(select(sport, label, [("", "Choose a school"), *map(tuple, schools)], ""))
    if not controls:
        return ""
    current = f'<input type="hidden" name="teams" value="{escape(_joined(programs))}">' if programs else ""
    return (
        f'<form class="my-teams-picker" method="get" action="{PATH}">{current}{"".join(controls)}'
        '<button type="submit" class="my-teams-submit">Follow</button></form>'
    )


def render_my_teams(con: sqlite3.Connection, query: Mapping[str, str]) -> str:
    """The page for choosing schools. It shows the list in its address, or the one saved in this browser."""
    personal = is_personal(query)
    programs = _followed(con, query)
    unmatched = personal and not programs and any(query.get(name) for name in ("teams", *_SPORT_NOUNS))
    empty = (
        f'<div id="my-teams-empty"{" hidden" if programs else ""}><p>'
        + ("None of those schools matched. Choose from the lists above." if unmatched
           else "You aren’t following any schools yet. Choose one above, or select Follow on any team page.")
        + '</p><p>Browse <a href="/cfb/teams">football teams</a> or <a href="/cbb/teams">basketball teams</a>.</p></div>'
    )
    full = (f'<p class="my-teams-note">You’re following {MAX_FOLLOWED_TEAMS} schools, the most this page can show.</p>'
            if len(programs) == MAX_FOLLOWED_TEAMS else "")
    body = (
        f'<div id="my-teams-page" data-list="{"address" if personal else "saved"}" data-teams="{escape(_joined(programs))}">'
        "<h1>My Teams</h1>"
        f"<p>Follow up to {MAX_FOLLOWED_TEAMS} football and basketball schools. Their rank, record and next game appear here "
        "and on the front page. Your list stays in this browser, with no account.</p>"
        '<p class="my-teams-note" data-storage-unavailable hidden>This browser isn’t saving data for SportsRank, so it can’t '
        "remember your teams. Choose schools below, then bookmark the page to keep your list.</p>"
        "<noscript><p class=\"my-teams-note\">Choose schools below, then bookmark the page to keep your list.</p></noscript>"
        f'{_picker_html(con, programs)}{full}'
        '<p id="my-teams-status" class="my-teams-note" role="status"></p>'
        '<p id="my-teams-save" hidden><button type="button" class="my-teams-submit">Save these teams in this browser</button></p>'
        '<section aria-labelledby="my-teams-heading"><h2 id="my-teams-heading" tabindex="-1">Teams you follow</h2>'
        f'<div id="my-teams-list">{_cards_html(con, programs, forms=True) if programs else ""}</div>{empty}</section></div>'
    )
    return _layout(
        con, "My Teams: follow your schools | SportsRank", body, active="my-teams", body_class="",
        canonical_path=PATH, noindex=personal, extra_head=(follow_script(con),),
        description=("Follow college football and men’s basketball schools to see their CORS rank, record, next game "
                     "and postseason race in one place, with no account."),
    )
