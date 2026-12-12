"""/cbb/bubble: the projected at-large cut line by CORS wins above bubble (WAB)."""

from __future__ import annotations

from datetime import datetime
from html import escape
import sqlite3
from zoneinfo import ZoneInfo

from .archive_forms import form, select
from .bracket_format import basketball_bracket_link, basketball_format
from .bubble_scenarios import game_swaps, upcoming_games
from .render import _MISSING, _MONTHS, _layout, _win_probability, plural, sport_crumbs
from .render_brackets import Selection, field_selection, load_bracket
from .render_watch import _day_text, _days_text, _when, format_issued_spread
from .team_sheets import format_wab as _signed

PATH = "/cbb/bubble"
LAST_IN = 4
# First four out, next four out, then this many more teams below the cut line.
OUT_SHOWN = 16
_GROUPS = ("First four out", "Next four out")


def _record(wins: int, losses: int) -> str:
    return f"{wins}–{losses}"


def _date(value: str) -> str:
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        return ""
    if stamp.tzinfo:
        stamp = stamp.astimezone(ZoneInfo("America/New_York"))
    return f"{_MONTHS[stamp.month - 1]} {stamp.day}, {stamp.year}"


def _status(index: int, at_large: int) -> str:
    """The group of the team at this place in the WAB order of the at-large pool."""
    if index < at_large - LAST_IN:
        return "In"
    if index < at_large:
        return "Last four in"
    out = index - at_large
    return _GROUPS[out // 4] if out < 4 * len(_GROUPS) else "Out"


def _seeds(field, rules) -> dict[str, str]:
    opening = {i for m in field.matches if m.stage == 0 for i in field.entrants[m.left] + field.entrants[m.right]}
    return {
        team.slug: f"{team.seed} {team.region}" + (f" · {rules.opening_round}" if i in opening else "")
        for i, team in enumerate(field.teams)
    }


def _team(row, year: int) -> str:
    return f'<a href="/cbb/teams/{escape(row["slug"])}/{year}">{escape(row["canonical_name"])}</a>'


_TEXT_COLUMNS = {"Team", "Status", "Conference", "Above cut line", "Seed"}


def _table(label: str, heads: tuple[str, ...], body: str) -> str:
    columns = "".join(
        f'<th scope="col">{h}</th>' if h in _TEXT_COLUMNS else f'<th scope="col" class="num">{h}</th>' for h in heads
    )
    return (
        f'<div class="table-scroll" role="region" aria-label="{label}" tabindex="0">'
        f'<table class="bubble-table"><thead><tr>{columns}</tr></thead>{body}</table></div>'
    )


def _quadrant_cells(sheet) -> str:
    return "".join(f'<td class="num">{_record(*q)}</td>' for q in sheet.quadrants)


def _game_forecast(game, away, home) -> tuple[float, bool, tuple[str, str]]:
    """Actual teams' game odds, independent of the reference team's WAB probabilities."""
    issued = format_issued_spread(game)
    if issued:
        margin = -float(game["home_handicap"])
    else:
        venue = 0. if game["neutral_site"] else game["court"]
        margin = round(home.rating - away.rating + venue, 2)

    home_tenths = round(1000 * _win_probability(margin, sport_slug="cbb"))
    if home_tenths == 0:
        return margin, not issued, (">99.9%", "<0.1%")
    if home_tenths == 1000:
        return margin, not issued, ("<0.1%", ">99.9%")
    return margin, not issued, (f"{(1000 - home_tenths) / 10:.1f}%", f"{home_tenths / 10:.1f}%")


def _scenario_card(game, date, sheets, swaps) -> str:
    away, home = (sheets.teams[game[side]] for side in ("away", "home"))
    site = "vs." if game["neutral_site"] else "at"
    when = _day_text(date) if game["date_only"] else _when(game)
    margin, estimated, chances = _game_forecast(game, away, home)
    away_label, home_label = away.name, home.name
    if margin < 0:
        away_label += f" ({margin:g})"
    elif margin > 0:
        home_label += f" (-{margin:g})"
    else:
        home_label += " (Pick’em)"
    estimate = "<span> · Estimated</span>" if estimated else ""
    lines = [
        f'<article><div class="bump-time">{escape(when)}{estimate}</div>',
        f'<h3>{escape(away_label)} {site} {escape(home_label)}</h3>',
    ]
    for winner, chance, swap in zip((away, home), chances, swaps):
        if swap:
            incoming, displaced = swap
            result = (f'<span><b class="bump-in">In</b> {_team(incoming, sheets.year)}</span> '
                      f'<span><b class="bump-out">Out</b> {_team(displaced, sheets.year)}</span>')
        else:
            result = '<span class="bump-same">Field unchanged</span>'
        lines.append(f'<p><strong>If {escape(winner.name)} wins</strong> '
                     f'<b class="bump-chance">{escape(chance)}</b> <span>{result}</span></p>')
    return "".join(lines) + "</article>"


def _scenarios(con: sqlite3.Connection, season_id: int, selection: Selection, day: str) -> str:
    sheets = selection.sheets
    games = upcoming_games(con, season_id, sheets.cutoff)
    days = sorted(games)
    if not days or not selection.at_large or not selection.out:
        return ""
    if day not in games:
        day = ""
    window = [day] if day else days[:2]
    choices = [("", _days_text(days[:2]))] + [(d, _day_text(d)) for d in days]
    picker = form(PATH + "#who-gets-bumped", [select("day", "Game date", choices, day)], "Show games")
    cards = [
        _scenario_card(game, date, sheets, swaps)
        for date in window for game in games[date]
        if (swaps := game_swaps(selection, game))
    ]
    body = [
        '<section id="who-gets-bumped" aria-labelledby="bump-heading">',
        '<div class="bump-head"><h2 id="bump-heading">Who gets bumped?</h2>',
        picker if len(days) > 1 else "",
        '<a href="#cut-line">Jump to the cut line</a></div>',
        '<p>Percentages show each team’s chance of winning the game. Each result updates both teams’ WAB '
        'with ratings, automatic bids and all other results fixed.</p>',
    ]
    if not cards:
        body.append(f'<p>No projected at-large bids change hands in the rated games on {_days_text(window)}.</p>')
    else:
        body.append('<div class="bump-grid">' + "".join(cards[:4]) + '</div>')
        if len(cards) > 4:
            body.append(f'<details><summary>{plural(len(cards) - 4, "more game")}</summary>'
                        '<div class="bump-grid">' + "".join(cards[4:]) + '</div></details>')
    return "".join(body) + "</section>"


def render_bubble(con: sqlite3.Connection, day: str = "") -> str | None:
    sport = con.execute("SELECT sport_id,current_season FROM sports WHERE slug='cbb'").fetchone()
    if sport is None:
        return None
    year = sport["current_season"]
    season = con.execute(
        "SELECT season_id,label,is_final FROM seasons WHERE sport_id=? AND year=?", (sport["sport_id"], year),
    ).fetchone()
    if season is None:
        return None
    title = f"{year} Bubble Watch"
    started = con.execute(
        "SELECT 1 FROM games WHERE season_id=? AND ncaa_round!='' LIMIT 1", (season["season_id"],),
    ).fetchone() is not None
    selection = None if started or season["is_final"] else field_selection(con, year)
    field = load_bracket(con, "cbb", year) if selection else None
    body = [f"<h1>{title}</h1>"]

    def page():
        return _layout(
            con, f"{title} | SportsRank", "".join(body), sport_slug="cbb", active="bubble", canonical_path=PATH,
            description=f"The projected {year} NCAA tournament at-large cut line by CORS wins above bubble, "
                        "with upcoming games that could change the field and team records by quadrant.",
            breadcrumbs=sport_crumbs("cbb", (PATH, title)),
        )

    if field is None:
        if started:
            state = f"The {year} NCAA tournament field is set."
        elif season["is_final"]:
            state = f"The {escape(season['label'])} season is over."
        else:
            state = "There is no projected field yet."
        body.append(f"<p>{state} {basketball_bracket_link(year)}</p>")
        return page()

    rules = basketball_format(year)
    sheets = selection.sheets
    seeds = _seeds(field, rules)
    when = "the live ranking" if sheets.checkpoint == "LIVE" else f"the {escape(sheets.label)} ranking"
    dated = _date(sheets.cutoff)
    body.append(
        f"<p>Projected at-large bids go by CORS WAB in {when}" + (f" of {dated}" if dated else "") + ". "
        "WAB is wins minus the wins a bubble team, rated as the mean of CORS Nos. 43 to 47, "
        "would expect against the same Division I schedule at the same sites.</p>"
    )
    body.append(_scenarios(con, season["season_id"], selection, day))
    cut = sheets.teams[selection.out[0]["slug"]].wab if selection.out else None
    first_out = selection.key(selection.out[0]) if selection.out else None

    pool = list(selection.at_large) + list(selection.out[:OUT_SHOWN])
    rows = []
    for index, row in enumerate(pool):
        if index == len(selection.at_large):
            rows.append('</tbody><tbody class="bubble-below"><tr id="cut-line" class="bubble-cut">'
                        '<th scope="rowgroup" colspan="12"><span>Cut line</span></th></tr>')
        sheet = sheets.teams[row["slug"]]
        status = _status(index, len(selection.at_large))
        rows.append(
            f'<tr class="bubble-{status.split()[0].lower()}"><th scope="row">{_team(row, year)}</th>'
            f"<td>{status}</td>"
            f'<td class="num">{_signed(sheet.wab)}</td>'
            f'<td class="num">{_MISSING if cut is None else _signed(sheet.wab - cut)}</td>'
            f'<td class="num">{sheet.rank}</td><td class="num">{sheet.rating:.2f}</td>'
            f'<td class="num">{sheet.record}</td>{_quadrant_cells(sheet)}'
            f"<td>{seeds.get(row['slug'], _MISSING)}</td></tr>"
        )
    body.append(
        '<h2 id="at-large">At-large bubble</h2>'
        + _table("At-large bubble", ("Team", "Status", "WAB", "Vs. cut line", "CORS rank", "Rating", "D-I record",
                                     "Q1", "Q2", "Q3", "Q4", "Seed"), "<tbody>" + "".join(rows) + "</tbody>")
    )

    automatic = []
    for row in selection.automatic:
        sheet = sheets.teams[row["slug"]]
        clears = _MISSING if first_out is None else "Yes" if selection.key(row) < first_out else "No"
        automatic.append(
            f'<tr><th scope="row">{_team(row, year)}</th><td>{escape(row["conference"])}</td>'
            f'<td class="num">{_signed(sheet.wab)}</td><td>{clears}</td><td class="num">{sheet.rank}</td>'
            f'<td class="num">{sheet.record}</td>{_quadrant_cells(sheet)}'
            f"<td>{seeds.get(row['slug'], _MISSING)}</td></tr>"
        )
    body.append(
        '<h2 id="automatic">Automatic qualifiers</h2>'
        + _table("Automatic qualifiers", ("Team", "Conference", "WAB", "Above cut line", "CORS rank",
                                          "D-I record", "Q1", "Q2", "Q3", "Q4", "Seed"),
                 "<tbody>" + "".join(automatic) + "</tbody>")
    )
    body.append(f"<p>{basketball_bracket_link(year)}</p>")
    return page()
