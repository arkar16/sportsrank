"""/cbb/bubble: the projected at-large cut line by CORS wins above bubble (WAB)."""

from __future__ import annotations

from datetime import datetime
from html import escape
import sqlite3
from zoneinfo import ZoneInfo

from .bracket_format import basketball_bracket_link, basketball_format
from .render import _MISSING, _MONTHS, _layout, sport_crumbs
from .render_brackets import field_selection, load_bracket

PATH = "/cbb/bubble"
LAST_IN = 4
# First four out, next four out, then this many more teams below the cut line.
OUT_SHOWN = 16
_GROUPS = ("First four out", "Next four out")


def _signed(value: float) -> str:
    text = f"{value:+.2f}"
    return "0.00" if text in ("+0.00", "-0.00") else text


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


def render_bubble(con: sqlite3.Connection) -> str | None:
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
                        "with Division I and quadrant records.",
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
    cut = sheets.teams[selection.out[0]["slug"]].wab if selection.out else None
    first_out = selection.key(selection.out[0]) if selection.out else None

    pool = list(selection.at_large) + list(selection.out[:OUT_SHOWN])
    rows = []
    for index, row in enumerate(pool):
        if index == len(selection.at_large):
            rows.append('</tbody><tbody class="bubble-below"><tr class="bubble-cut">'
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
