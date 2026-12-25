"""/cbb/bubble: the projected at-large cut line by CORS wins above bubble (WAB)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from html import escape
import sqlite3
from zoneinfo import ZoneInfo

from .archive_forms import form, lookup_program, select
from .bracket_format import basketball_bracket_link, basketball_format
from .bubble_scenarios import _outcome, game_outcomes, upcoming_games
from .render import _MISSING, _MONTHS, _layout, _win_probability, plural, sport_crumbs
from .render_brackets import Selection, field_selection, load_bracket
from .render_net import bubble_strength, format_rank_delta, game_wab, has_cbb_net_wab, wab_values
from .render_watch import _day_text, _days_text, _when, format_issued_spread
from .team_sheets import format_wab as _signed
from .schema import has_cbb_net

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


def _place(index: int, cut: int, *, compact: bool = False) -> str:
    """Count at-large bids from the top and teams outside the field from the cut."""
    if index == cut - 1:
        return "Last in"
    if index < cut:
        return "Safe" if compact else f"Bid #{index + 1}"
    n = index - cut + 1
    suffix = "th" if 11 <= n % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix} out"


def _move(tag: str, before: int, after: int, cut: int) -> str:
    if before == after:
        if tag == "td":
            return '<td class="bump-same" aria-label="No change">—</td>'
        return f'<span class="bump-same">Stays {_place(before, cut).lower()}</span>'
    arrow, style = ("↑", "up") if after < before else ("↓", "down")
    place = _place(after, cut, compact=tag == "td")
    return f'<{tag} class="bump-{style}">{arrow} {place}</{tag}>'


def _movement_table(away, home, moves, cut, focus):
    if not moves:
        return ""
    # A winner who moves nobody would leave an entire column of dashes.
    columns = [i for i in (0, 1) if any(after[i] != before for _, before, after in moves)]
    winners = (away.name, home.name)
    heads = "".join(f'<th scope="col">{escape(winners[i])} wins</th>' for i in columns)
    rows = []
    for name, before, after in moves:
        cells = "".join(_move("td", before, after[i], cut) for i in columns)
        rows.append(f'<tr><th scope="row">{escape(name)}</th><td>{_place(before, cut, compact=True)}</td>{cells}</tr>')
    label = "Who else moves?" if focus else "Bubble moves"
    return (
        f'<details class="bump-moves"><summary>{label} · {plural(len(moves), "team")}</summary>'
        '<table aria-label="At-large positions by winner"><thead><tr><th scope="col">Team</th>'
        f'<th scope="col">Now</th>{heads}</tr></thead><tbody>{"".join(rows)}</tbody></table></details>'
    )


def _scenario_card(game, date, selection, outcomes, moves, team, before) -> str:
    sheets = selection.sheets
    cut = len(selection.at_large)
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
    estimate = "<span> · Estimated odds</span>" if estimated else ""
    lines = [
        f'<article><div class="bump-time">{escape(when)}{estimate}</div>',
        f'<h3>{escape(away_label)} {site} {escape(home_label)}</h3>',
    ]
    for i, (winner, chance, outcome) in enumerate(zip((away, home), chances, outcomes)):
        label = f"If {escape(winner.name)} wins"
        row_class = ""
        if team:
            after = outcome.positions[team]
            if after < outcomes[1 - i].positions[team]:
                label = f"Root for {escape(winner.name)}"
                row_class = ' class="bump-root"'
            result = _move("span", before, after, cut)
        elif outcome.swap:
            incoming, displaced = outcome.swap
            result = (f'<span><span><b class="bump-in">In</b> {_team(incoming, sheets.year)}</span> '
                      f'<span><b class="bump-out">Out</b> {_team(displaced, sheets.year)}</span></span>')
        else:
            result = '<span class="bump-same">Field unchanged</span>'
        lines.append(f'<p{row_class}><strong>{label}</strong> <b class="bump-chance">{escape(chance)}</b> {result}</p>')
    lines.append(_movement_table(away, home, moves, cut, team))
    return "".join(lines) + "</article>"


def _scenarios(con: sqlite3.Connection, season_id: int, selection: Selection, day: str, team: str = "",
               *, replay=game_outcomes, cutoff: str = "", net: bool = False) -> str:
    sheets = selection.sheets
    games = upcoming_games(con, season_id, cutoff or sheets.cutoff)
    days = sorted(games)
    if not days or not selection.at_large or not selection.out:
        return ""
    pool = selection.at_large + selection.out
    cut = len(selection.at_large)
    current = {row["slug"]: i for i, row in enumerate(pool)}
    if team not in current:
        team = ""
    if day not in games:
        day = ""
    window = [day] if day else days[:2]
    teams = sorted(((slug, sheets.teams[slug].name) for slug in current), key=lambda item: item[1].casefold())
    controls = [select("team", "Rooting guide", [("", "All teams")] + teams, team)]
    if len(days) > 1:
        choices = [("", _days_text(days[:2]))] + [(d, _day_text(d)) for d in days]
        controls.append(select("day", "Game date", choices, day))
    if net:
        controls.append('<input type="hidden" name="view" value="net">')
    picker = form(PATH + "#who-gets-bumped", controls, "Show games")
    cards, other = [], []
    nearby = range(cut - 1, cut + 4)  # Last in and first four out, before or after the game.
    for date in window:
        for game in games[date]:
            outcomes = replay(selection, game)
            if not outcomes:
                continue
            left, right = outcomes
            if team and left.positions[team] == right.positions[team] == current[team]:
                continue
            # The two main rows already name either the selected team or the bid swaps.
            shown = {team} if team else {r["slug"] for result in outcomes if result.swap for r in result.swap}
            moves = []
            for slug, before in current.items():
                if slug in shown:
                    continue
                a, b = left.positions[slug], right.positions[slug]
                if before not in nearby and a not in nearby and b not in nearby:
                    continue
                # All places above the last bid read as Safe in the compact table.
                if before < cut - 1:
                    a = before if a < cut - 1 else a
                    b = before if b < cut - 1 else b
                if a != before or b != before:
                    moves.append((sheets.teams[slug].name, before, (a, b)))
            primary = team or left.swap or right.swap
            if primary or moves:
                card = _scenario_card(game, date, selection, outcomes, moves, team, current.get(team))
                (cards if primary else other).append(card)
    heading = f"{escape(sheets.teams[team].name)} · {_place(current[team], cut)}" if team else "Who gets bumped?"
    style = ' class="bump-guide"' if team else ""
    body = [
        f'<section id="who-gets-bumped"{style} aria-labelledby="bump-heading">',
        f'<div class="bump-head"><h2 id="bump-heading">{heading}</h2>',
        picker, '<a href="#cut-line">Jump to the cut line</a></div>',
        f'<p>{"CORS game" if net else "Game"} win chances · One result at a time, with ratings and automatic bids fixed.</p>',
    ]
    if not cards:
        message = f"No games move {escape(sheets.teams[team].name)}" if team else "No projected at-large bids change hands"
        body.append(f'<p>{message} on {_days_text(window)}.</p>')
    else:
        body.append('<div class="bump-grid">' + "".join(cards[:4]) + '</div>')
        if len(cards) > 4:
            body.append(f'<details><summary>{plural(len(cards) - 4, "more game")}</summary>'
                        '<div class="bump-grid">' + "".join(cards[4:]) + '</div></details>')
    if other:
        body.append(f'<details><summary>{plural(len(other), "game")} with movement but no bid changes</summary>'
                    '<div class="bump-grid">' + "".join(other) + '</div></details>')
    return "".join(body) + "</section>"


def _net_cells(entry):
    rank = entry["rank"] if entry else _MISSING
    delta = format_rank_delta(rank, entry["prev_rank"]) if entry else _MISSING
    return f'<td class="num">{rank}</td><td class="num">{delta}</td>'


def _cut_line(columns):
    return ('</tbody><tbody class="bubble-below"><tr id="cut-line" class="bubble-cut">'
            f'<th scope="rowgroup" colspan="{columns}"><span>Cut line</span></th></tr>')


@dataclass(frozen=True)
class _NetSelection(Selection):
    """The same automatic bids, with the at-large pool in Estimated NCAA WAB order."""

    net: dict[str, sqlite3.Row]
    bubble: float | None

    def key(self, row, delta=0.):
        entry = self.net[row["slug"]]
        return -(entry["wab"] + delta), entry["rank"], row["slug"]


def _net_outcomes(field: _NetSelection, game):
    """Reorder the NET cut for an away win and a home win, holding all ratings fixed."""
    away, home = game["away"], game["home"]
    if any(team not in field.net or team not in field.sheets.teams for team in (away, home)):
        return None
    away_site, home_site = ("neutral", "neutral") if game["neutral_site"] else ("away", "home")
    away_win = game_wab(field.bubble, field.net[home], away_site, True)
    home_win = game_wab(field.bubble, field.net[away], home_site, True)
    if away_win is None or home_win is None:
        return None
    # A loss costs exactly one win less than winning the same game would have earned.
    return (_outcome(field, {away: away_win, home: home_win - 1}),
            _outcome(field, {away: away_win - 1, home: home_win}))


def _net_comparison(con, season_id, selection, net, snapshot, day, team):
    year = selection.sheets.year
    bids = len(selection.at_large)
    baseline = f' · Change since {escape(snapshot["baseline_date"])}' if snapshot["baseline_date"] else ""
    body = [
        f'<p class="edition">Results through {escape(snapshot["as_of_date"])}{baseline}</p>',
        '<p>Estimated NCAA WAB compares wins with what the 55th-strongest team would expect on the same schedule. '
        'We assign team strengths in <a href="/cbb/net">Estimated NET</a> order. Q1–Q4 use opponents’ Estimated NET '
        'ranks and game sites. These estimates are independent of CORS and are not official NCAA metrics.</p>',
        f'<p>We keep the same conference leaders as automatic qualifiers and award the {bids} at-large bids '
        'by Estimated NCAA WAB, breaking ties by Estimated NET rank. This comparison leaves the projected bracket unchanged.</p>',
    ]

    bubble = bubble_strength(snapshot, net.values())
    key = _NetSelection(selection.automatic, (), (), selection.sheets, net, bubble).key
    candidates = selection.at_large + selection.out
    pool = tuple(sorted((r for r in candidates if r["slug"] in net and net[r["slug"]]["wab"] is not None), key=key))
    if len(pool) < len(candidates):
        body.append('<p>Only teams with an Estimated NCAA WAB appear in the at-large order.</p>')
    if bubble is not None:
        field = _NetSelection(selection.automatic, pool[:bids], pool[bids:], selection.sheets, net, bubble)
        body.append(_scenarios(con, season_id, field, day, team, replay=_net_outcomes,
                               cutoff=snapshot["cutoff_utc"], net=True))
    first_out = pool[bids] if len(pool) > bids else None
    cut = net[first_out["slug"]]["wab"] if first_out else None
    common = ("Est. NET", "Δ NET", "CORS rank", "D-I record", "Q1", "Q2", "Q3", "Q4")

    def cells(row, automatic=False):
        entry = net.get(row["slug"])
        wab = entry["wab"] if entry else None
        value, delta = wab_values(entry) if entry else (_MISSING, _MISSING)
        comparison = _MISSING
        if cut is not None and wab is not None:
            if automatic:
                comparison = "Yes" if key(row) < key(first_out) else "No"
            else:
                comparison = _signed(wab - cut)
        if entry:
            records = [_record(entry["wins"], entry["losses"])]
            records.extend(_record(entry[f"q{q}_w"], entry[f"q{q}_l"]) for q in range(1, 5))
        else:
            records = [_MISSING] * 5
        style = "" if automatic else ' class="num"'
        return (f'<td class="num">{value}</td><td class="num">{delta}</td><td{style}>{comparison}</td>'
                f'{_net_cells(entry)}<td class="num">{row["rank"]}</td>'
                + "".join(f'<td class="num">{v}</td>' for v in records))

    heads = ("Team", "Status", "Est. WAB", "Δ WAB", "Vs. cut line", *common)
    rows = []
    for index, row in enumerate(pool[:bids + OUT_SHOWN]):
        if index == bids:
            rows.append(_cut_line(len(heads)))
        status = _status(index, bids)
        rows.append(f'<tr class="bubble-{status.split()[0].lower()}"><th scope="row">{_team(row, year)}</th>'
                    f'<td>{status}</td>{cells(row)}</tr>')
    body.append('<h2 id="at-large">At-large bubble</h2>' +
                _table("At-large bubble", heads, "<tbody>" + "".join(rows) + "</tbody>"))
    leaders = "".join(f'<tr><th scope="row">{_team(row, year)}</th><td>{escape(row["conference"])}</td>'
                      f'{cells(row, automatic=True)}</tr>' for row in selection.automatic)
    body.append('<h2 id="automatic">Automatic qualifiers</h2>' +
                _table("Automatic qualifiers", ("Team", "Conference", "Est. WAB", "Δ WAB", "Above cut line", *common),
                       f"<tbody>{leaders}</tbody>"))
    body.append(f"<p>{basketball_bracket_link(year)}</p>")
    return "".join(body)


def render_bubble(con: sqlite3.Connection, day: str = "", team: str = "", view: str = "") -> str | None:
    sport = con.execute("SELECT sport_id,current_season FROM sports WHERE slug='cbb'").fetchone()
    if sport is None:
        return None
    if team:
        program = lookup_program(con, sport["sport_id"], team)
        if program is not None:
            team = program["slug"]
    year = sport["current_season"]
    season = con.execute(
        "SELECT season_id,label,is_final FROM seasons WHERE sport_id=? AND year=?", (sport["sport_id"], year),
    ).fetchone()
    if season is None:
        return None
    season_id = season["season_id"]
    comparison = view == "net"
    has_wab = has_cbb_net_wab(con, season_id)
    if comparison and not has_wab:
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
            description=("Compare the at-large cut line by Estimated NCAA WAB with Estimated NET quadrant records."
                         if comparison else f"The projected {year} NCAA tournament at-large cut line by CORS wins above bubble, "
                         "with upcoming games that could change the field and team records by quadrant."),
            breadcrumbs=sport_crumbs("cbb", (PATH, title)), noindex=comparison,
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

    if has_wab:
        cors = '<a href="/cbb/bubble">CORS WAB</a>' if comparison else '<strong>CORS WAB</strong>'
        label = "Estimated NET &amp; NCAA WAB"
        link = f'<strong>{label}</strong>' if comparison else f'<a href="/cbb/bubble?view=net">{label}</a>'
        body.append(f'<p class="bubble-views">{cors} · {link}</p>')

    net = {}
    if has_cbb_net(con, season_id):
        net = {r["slug"]: r for r in con.execute("""SELECT p.slug,r.* FROM cbb_net_rankings r
            JOIN programs p USING(program_id) WHERE season_id=?""", (season_id,))}
        snapshot = con.execute("SELECT * FROM cbb_net_snapshots WHERE season_id=?",
                               (season_id,)).fetchone()
        if comparison:
            body.append(_net_comparison(con, season_id, selection, net, snapshot, day, team))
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
    if net:
        net_day = snapshot["as_of_date"]
        body.append(f'<p><a href="/cbb/net">Estimated NET</a> through {escape(net_day)} is shown for comparison. '
                    'The cut line and quadrant records here use CORS.</p>')
    net_head = ("Est. NET", "Δ NET") if net else ()

    def net_cell(row):
        return _net_cells(net.get(row["slug"])) if net else ""

    body.append(_scenarios(con, season["season_id"], selection, day, team))
    cut = sheets.teams[selection.out[0]["slug"]].wab if selection.out else None
    first_out = selection.key(selection.out[0]) if selection.out else None

    pool = list(selection.at_large) + list(selection.out[:OUT_SHOWN])
    rows = []
    for index, row in enumerate(pool):
        if index == len(selection.at_large):
            rows.append(_cut_line(12 + len(net_head)))
        sheet = sheets.teams[row["slug"]]
        status = _status(index, len(selection.at_large))
        rows.append(
            f'<tr class="bubble-{status.split()[0].lower()}"><th scope="row">{_team(row, year)}</th>'
            f"<td>{status}</td>"
            f'<td class="num">{_signed(sheet.wab)}</td>'
            f'<td class="num">{_MISSING if cut is None else _signed(sheet.wab - cut)}</td>'
            f'<td class="num">{sheet.rank}</td><td class="num">{sheet.rating:.2f}</td>'
            f'{net_cell(row)}<td class="num">{sheet.record}</td>{_quadrant_cells(sheet)}'
            f"<td>{seeds.get(row['slug'], _MISSING)}</td></tr>"
        )
    body.append(
        '<h2 id="at-large">At-large bubble</h2>'
        + _table("At-large bubble", ("Team", "Status", "WAB", "Vs. cut line", "CORS rank", "Rating", *net_head, "D-I record",
                                     "Q1", "Q2", "Q3", "Q4", "Seed"), "<tbody>" + "".join(rows) + "</tbody>")
    )

    automatic = []
    for row in selection.automatic:
        sheet = sheets.teams[row["slug"]]
        clears = _MISSING if first_out is None else "Yes" if selection.key(row) < first_out else "No"
        automatic.append(
            f'<tr><th scope="row">{_team(row, year)}</th><td>{escape(row["conference"])}</td>'
            f'<td class="num">{_signed(sheet.wab)}</td><td>{clears}</td><td class="num">{sheet.rank}</td>'
            f'{net_cell(row)}<td class="num">{sheet.record}</td>{_quadrant_cells(sheet)}'
            f"<td>{seeds.get(row['slug'], _MISSING)}</td></tr>"
        )
    body.append(
        '<h2 id="automatic">Automatic qualifiers</h2>'
        + _table("Automatic qualifiers", ("Team", "Conference", "WAB", "Above cut line", "CORS rank",
                                          *net_head, "D-I record", "Q1", "Q2", "Q3", "Q4", "Seed"),
                 "<tbody>" + "".join(automatic) + "</tbody>")
    )
    body.append(f"<p>{basketball_bracket_link(year)}</p>")
    return page()
