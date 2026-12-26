"""Multi-sport front page at /: Top 25 + Next 5 and biggest movers for both sports."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from html import escape
import re
import sqlite3

from . import ranking_movement
from .bracket_format import basketball_bracket_link
from .front_ticker import front_ticker_html
from .render import _MONTHS, _layout, _rankings_at_checkpoint, _team_label, website_ld
from .render_wire import wire_home_strip

TOP_COUNT = 25
NEXT_COUNT = 5
SHOWN_COUNT = TOP_COUNT + NEXT_COUNT
MOVER_POOL = 50
MOVER_LIMIT = 3

_SPORT_HEADINGS = {"cfb": "College football", "cbb": "Men’s college basketball"}
_SPORT_SHORT = {"cfb": "Football", "cbb": "Basketball"}
_HYPHEN_BETWEEN_DIGITS = re.compile(r"(?<=\d)-(?=\d)")


@dataclass(frozen=True)
class _Mover:
    rank: int
    school: str
    href: str
    mark_path: str | None
    delta_value: Decimal
    delta_text: str
    delta_class: str
    rank_shift: int
    rank_shift_text: str
    rank_shift_class: str


@dataclass(frozen=True)
class _SportPanel:
    slug: str
    sport_id: int
    season_id: int
    year: int
    season_label: str
    is_final: bool
    checkpoint_code: str
    checkpoint_day: date | None
    edition_html: str
    baseline_label: str | None
    entries: list[sqlite3.Row]
    prior: dict[int, sqlite3.Row]
    risers: list[_Mover]
    fallers: list[_Mover]
    movers_note: str
    total_ranked: int


def _normalize_record(record_text: str) -> str:
    return _HYPHEN_BETWEEN_DIGITS.sub("–", record_text)


def _parse_day(value: str | None) -> date | None:
    if not value:
        return None
    try:
        if len(value) > 10:
            stamp = datetime.fromisoformat(value)
            return (stamp.astimezone(timezone.utc) if stamp.tzinfo else stamp).date()
        return date.fromisoformat(value)
    except ValueError:
        return None


def _format_date_text(value: str | None) -> str:
    day = _parse_day(value)
    return f"{_MONTHS[day.month - 1]} {day.day}, {day.year}" if day is not None else ""


def _format_date_html(value: str | None) -> str:
    day = _parse_day(value)
    if day is None:
        return ""
    return f'<time datetime="{day.isoformat()}">{_MONTHS[day.month - 1]} {day.day}, {day.year}</time>'


def _edition_html(
    slug: str,
    sport: sqlite3.Row,
    season: sqlite3.Row,
    cp: sqlite3.Row,
) -> str:
    code = cp["code"]
    if slug == "cfb":
        if code == "FINAL":
            cp_text = "Final"
        elif code == "PRESEASON":
            cp_text = "Preseason"
        elif code.startswith("W") and code[1:].isdigit():
            cp_text = f"Through Week {int(code[1:])}"
        else:
            cp_text = cp["label"]
        # Football checkpoint timestamps are rebuild stamps; only sports.updated_at is its clock.
        when = _format_date_html(sport["updated_at"] or season["updated_at"])
    else:
        cp_text = cp["label"]
        when = _format_date_html(cp["cutoff_utc"] or cp["updated_at"] or season["updated_at"] or sport["updated_at"])
    parts = [f'{escape(season["label"])} {escape(sport["classification"])}', escape(cp_text)]
    if when:
        parts.append(when)
    return " &middot; ".join(parts)


def _rank_movers(
    slug: str,
    year: int,
    entries: list[sqlite3.Row],
    prior: dict[int, sqlite3.Row],
    *,
    include_prior_pool: bool = True,
) -> tuple[list[_Mover], list[_Mover]]:
    risers: list[_Mover] = []
    fallers: list[_Mover] = []
    for entry in entries:
        prev = prior.get(entry["program_id"])
        if prev is None:
            continue
        rank = int(entry["rank"])
        prior_rank = int(prev["rank"])
        if rank > MOVER_POOL and (not include_prior_pool or prior_rank > MOVER_POOL):
            continue
        delta_text, delta_sort, delta_cls = ranking_movement.delta_cors(entry["rating"], prev["rating"])
        if not delta_sort:
            continue
        delta_val = Decimal(delta_sort)
        if delta_val == 0:
            continue
        rk_text, rk_sort, rk_cls = ranking_movement.rank_change(rank, prior_rank)
        rk_shift = int(rk_sort) if rk_sort else 0
        mover = _Mover(
            rank=rank,
            school=entry["canonical_name"],
            href=f"/{slug}/teams/{entry['slug']}/{year}",
            mark_path=entry["mark_path"],
            delta_value=delta_val,
            delta_text=delta_text,
            delta_class=delta_cls,
            rank_shift=rk_shift,
            rank_shift_text=rk_text,
            rank_shift_class=rk_cls,
        )
        if delta_val > 0:
            risers.append(mover)
        else:
            fallers.append(mover)

    risers.sort(key=lambda m: (-m.delta_value, -m.rank_shift, m.rank, m.school))
    fallers.sort(key=lambda m: (m.delta_value, m.rank_shift, m.rank, m.school))
    return risers[:MOVER_LIMIT], fallers[:MOVER_LIMIT]


def _compute_checkpoint_movers(
    slug: str,
    year: int,
    entries: list[sqlite3.Row],
    prior: dict[int, sqlite3.Row],
    checkpoint_code: str,
    baseline_code: str,
    baseline_cp: sqlite3.Row,
) -> tuple[list[_Mover], list[_Mover], str]:
    risers, fallers = _rank_movers(slug, year, entries, prior, include_prior_pool=True)
    base_label = ranking_movement.checkpoint_label(slug, baseline_code)
    if checkpoint_code == "FINAL":
        phrase = f"Since {base_label}"
    elif slug == "cbb" and checkpoint_code == "LIVE":
        base_date = _format_date_text(baseline_cp["cutoff_utc"] or baseline_cp["updated_at"])
        phrase = f"vs {base_label} ({base_date})" if base_date else f"vs {base_label}"
    else:
        phrase = f"vs {base_label}"
    note = f"{phrase} · Top {MOVER_POOL} pool · by Δ CORS"
    return risers, fallers, note


def _compute_preseason_movers(
    con: sqlite3.Connection,
    slug: str,
    sport_id: int,
    year: int,
    entries: list[sqlite3.Row],
) -> tuple[list[_Mover], list[_Mover], str]:
    prior_season = con.execute(
        "SELECT season_id, label FROM seasons "
        "WHERE sport_id = ? AND year < ? AND is_ranked = 1 AND is_final = 1 "
        "ORDER BY year DESC LIMIT 1",
        (sport_id, year),
    ).fetchone()
    if prior_season is None:
        return [], [], ""
    prior_cp = con.execute(
        "SELECT checkpoint_id FROM checkpoints WHERE season_id = ? ORDER BY sort_order DESC LIMIT 1",
        (prior_season["season_id"],),
    ).fetchone()
    if prior_cp is None:
        return [], [], ""
    prior = _rankings_at_checkpoint(con, prior_cp)
    if not prior:
        return [], [], ""
    risers, fallers = _rank_movers(slug, year, entries, prior, include_prior_pool=True)
    note = f"vs {prior_season['label']} Final · Top {MOVER_POOL} pool · by Δ CORS"
    return risers, fallers, note


def _load_sport_panel(con: sqlite3.Connection, slug: str) -> _SportPanel | None:
    sport = con.execute("SELECT * FROM sports WHERE slug = ?", (slug,)).fetchone()
    if sport is None:
        return None
    season = con.execute(
        "SELECT * FROM seasons WHERE sport_id = ? AND is_ranked = 1 ORDER BY year DESC LIMIT 1",
        (sport["sport_id"],),
    ).fetchone()
    if season is None:
        return None
    season_id = int(season["season_id"])
    year = int(season["year"])
    cps = con.execute(
        "SELECT checkpoint_id, code, label, sort_order, cutoff_utc, updated_at FROM checkpoints "
        "WHERE season_id = ? ORDER BY sort_order ASC",
        (season_id,),
    ).fetchall()
    if not cps:
        return None
    latest_cp = cps[-1]
    key = latest_cp["code"]
    checkpoints = {c["code"]: c for c in cps}
    baseline_code = ranking_movement.baseline_checkpoint(slug, key, checkpoints)
    baseline_cp = checkpoints.get(baseline_code) if baseline_code else None
    prior = _rankings_at_checkpoint(con, baseline_cp)

    entries = con.execute(
        "SELECT r.rank, r.rating, r.record_text, r.conference, "
        "p.program_id, p.slug, p.canonical_name, p.mark_path "
        "FROM rankings r JOIN programs p ON p.program_id = r.program_id "
        "WHERE r.checkpoint_id = ? ORDER BY r.rank ASC, p.canonical_name ASC",
        (latest_cp["checkpoint_id"],),
    ).fetchall()
    if not entries:
        return None

    if baseline_code is not None and baseline_cp is not None:
        risers, fallers, movers_note = _compute_checkpoint_movers(
            slug, year, entries, prior, key, baseline_code, baseline_cp,
        )
        baseline_label = ranking_movement.checkpoint_label(slug, baseline_code)
    else:
        risers, fallers, movers_note = _compute_preseason_movers(con, slug, int(sport["sport_id"]), year, entries)
        baseline_label = None

    cp_day = _parse_day(
        (sport["updated_at"] or season["updated_at"])
        if slug == "cfb"
        else (latest_cp["cutoff_utc"] or latest_cp["updated_at"] or season["updated_at"] or sport["updated_at"])
    )
    return _SportPanel(
        slug=slug,
        sport_id=int(sport["sport_id"]),
        season_id=season_id,
        year=year,
        season_label=season["label"],
        is_final=bool(season["is_final"]),
        checkpoint_code=key,
        checkpoint_day=cp_day,
        edition_html=_edition_html(slug, sport, season, latest_cp),
        baseline_label=baseline_label,
        entries=entries,
        prior=prior,
        risers=risers,
        fallers=fallers,
        movers_note=movers_note,
        total_ranked=len(entries),
    )


def _sport_order(panels: dict[str, _SportPanel]) -> tuple[str, str]:
    cfb, cbb = panels["cfb"], panels["cbb"]
    cfb_dormant = cfb.checkpoint_code in ("PRESEASON", "FINAL")
    cbb_active = cbb.checkpoint_code not in ("W0", "PRESEASON", "FINAL")
    return ("cbb", "cfb") if (cfb_dormant and cbb_active) else ("cfb", "cbb")


def _mover_group_html(title: str, movers: list[_Mover]) -> str:
    if not movers:
        return f'<div class="front-mover-group"><h4>{escape(title)}</h4><p class="front-movers-note">None</p></div>'
    items = []
    for m in movers:
        team = _team_label(m.school, m.href, m.mark_path)
        shift = (
            f' <span class="front-mover-shift{m.rank_shift_class}">({escape(m.rank_shift_text)})</span>'
            if m.rank_shift_text not in ("—", "0", "")
            else ""
        )
        items.append(
            f'<li><span class="front-mover-rank num">#{m.rank}{shift}</span>'
            f'<span class="front-mover-team">{team}</span>'
            f'<span class="front-mover-delta num{m.delta_class}">{escape(m.delta_text)}</span></li>'
        )
    return (
        f'<div class="front-mover-group"><h4>{escape(title)}</h4>'
        f'<ol class="front-mover-list">{"".join(items)}</ol></div>'
    )


def _movers_html(panel: _SportPanel) -> str:
    if not (panel.risers or panel.fallers):
        return ""
    return (
        '<div class="front-movers">'
        '<div class="front-movers-head">'
        '<h3>Biggest movers</h3>'
        f'<a href="/{panel.slug}/movers">All movers</a>'
        "</div>"
        f'<p class="front-movers-note">{escape(panel.movers_note)}</p>'
        '<div class="front-movers-grid">'
        f'{_mover_group_html("Top 3 risers", panel.risers)}'
        f'{_mover_group_html("Top 3 fallers", panel.fallers)}'
        "</div></div>"
    )


def _rankings_table_html(panel: _SportPanel) -> str:
    shown = panel.entries[:SHOWN_COUNT]
    rows: list[str] = []
    for index, entry in enumerate(shown):
        if index == TOP_COUNT:
            rows.append('<tr class="front-cut"><th colspan="6" scope="colgroup">Next 5</th></tr>')
        rank = int(entry["rank"])
        prev = panel.prior.get(entry["program_id"])
        rk_text, _, rk_cls = ranking_movement.rank_change(rank, int(prev["rank"]) if prev is not None else None)
        cors_text, _, cors_cls = ranking_movement.delta_cors(
            entry["rating"], prev["rating"] if prev is not None else None,
        )
        rk_inline = (
            f' <span class="front-rk-inline{rk_cls}">({escape(rk_text)})</span>'
            if rk_text not in ("—", "0")
            else ""
        )
        team = _team_label(entry["canonical_name"], f"/{panel.slug}/teams/{entry['slug']}/{panel.year}", entry["mark_path"])
        rows.append(
            f'<tr><td class="num">{rank}{rk_inline}</td>'
            f'<th scope="row">{team}</th>'
            f'<td class="num front-rk-col{rk_cls}">{escape(rk_text)}</td>'
            f'<td class="num{cors_cls}">{escape(cors_text)}</td>'
            f'<td class="num">{escape(_normalize_record(entry["record_text"]))}</td>'
            f'<td class="num">{ranking_movement.format_rating(entry["rating"])}</td></tr>'
        )

    vs = f"<small>vs {escape(panel.baseline_label)}</small>" if panel.baseline_label else ""
    delta_label = f"Δ CORS, change in CORS rating vs {panel.baseline_label}" if panel.baseline_label else "Δ CORS, change in CORS rating"
    scale_label = f"{_SPORT_SHORT[panel.slug]} CORS"
    return (
        f'<div class="table-scroll" role="region" aria-labelledby="front-{panel.slug}-heading" tabindex="0">'
        f'<table class="front-rankings" aria-labelledby="front-{panel.slug}-heading">'
        "<thead><tr>"
        '<th scope="col" class="num">Rk</th>'
        '<th scope="col">Team</th>'
        f'<th scope="col" class="num front-rk-col">Rank Δ{vs}</th>'
        f'<th scope="col" class="num" aria-label="{escape(delta_label)}"><abbr title="Change in CORS rating">Δ CORS</abbr>{vs}</th>'
        '<th scope="col" class="num">Rec</th>'
        f'<th scope="col" class="num" aria-label="{escape(scale_label)}">CORS</th>'
        f'</tr></thead><tbody>{"".join(rows)}</tbody></table></div>'
    )


def _sport_links_html(panel: _SportPanel) -> str:
    if panel.slug == "cfb":
        links = [
            f'<a href="/cfb">Full FBS rankings ({panel.total_ranked} teams)</a>',
            '<a href="/watch">Watch guide</a>',
            '<a href="/cfb/movers">Movers</a>',
            '<a href="/cfb/remaining">Remaining SOS</a>',
            '<a href="/cfb/playoff">Playoff simulator</a>',
            '<a href="/cfb/simulator">Conference simulator</a>',
            '<a href="/cfb/teams">Teams</a>',
            '<a href="/cfb/records">Records</a>',
        ]
    else:
        links = [
            f'<a href="/cbb">Full Division I rankings ({panel.total_ranked} teams)</a>',
            '<a href="/watch">Watch guide</a>',
            '<a href="/cbb/movers">Movers</a>',
            '<a href="/cbb/remaining">Remaining SOS</a>',
            f'<a href="/cbb/bubble">{panel.year} Bubble Watch</a>',
            basketball_bracket_link(panel.year),
            '<a href="/cbb/simulator">Conference simulator</a>',
            '<a href="/cbb/teams">Teams</a>',
            '<a href="/cbb/records">Records</a>',
        ]
    return f'<p class="front-links">{" &middot; ".join(links)}</p>'


def _sport_section_html(panel: _SportPanel) -> str:
    return (
        f'<section class="front-sport" id="front-{panel.slug}" aria-labelledby="front-{panel.slug}-heading">'
        f'<h2 id="front-{panel.slug}-heading"><a href="/{panel.slug}">{_SPORT_HEADINGS[panel.slug]}</a></h2>'
        f'<p class="front-edition">{panel.edition_html}</p>'
        f"{_movers_html(panel)}"
        f"{_rankings_table_html(panel)}"
        f"{_sport_links_html(panel)}"
        "</section>"
    )


def _bubble_strip_html(con: sqlite3.Connection, cbb: _SportPanel) -> str:
    """Render a compact Last Four In / First Four Out strip on / from January through March."""
    if cbb.is_final or cbb.checkpoint_day is None or cbb.checkpoint_day.month not in (1, 2, 3):
        return ""
    started = con.execute(
        "SELECT 1 FROM games WHERE season_id = ? AND ncaa_round != '' LIMIT 1",
        (cbb.season_id,),
    ).fetchone() is not None
    if started:
        return ""
    from .render_brackets import field_selection
    from .team_sheets import format_wab

    selection = field_selection(con, cbb.year)
    if selection is None or not selection.at_large or not selection.out:
        return ""

    sheets = selection.sheets.teams
    last_in = list(selection.at_large[-4:])
    first_out = list(selection.out[:4])

    def group(title: str, rows: list) -> str:
        items = []
        for row in rows:
            sheet = sheets.get(row["slug"])
            if sheet is None:
                continue
            q1_w, q1_l = sheet.quadrants[0]
            items.append(
                f'<li><a href="/cbb/teams/{escape(row["slug"])}/{cbb.year}">{escape(row["canonical_name"])}</a>'
                f'<span class="front-bubble-meta num">WAB {format_wab(sheet.wab)} &middot; Q1 {q1_w}–{q1_l}</span></li>'
            )
        if not items:
            return ""
        return f'<div class="front-bubble-group"><h3>{escape(title)}</h3><ol>{"".join(items)}</ol></div>'

    left = group("Last four in", last_in)
    right = group("First four out", first_out)
    if not (left and right):
        return ""
    return (
        '<section class="front-bubble" aria-labelledby="front-bubble-heading">'
        '<div class="front-bubble-head">'
        f'<h2 id="front-bubble-heading"><a href="/cbb/bubble">{cbb.year} NCAA Bubble Watch</a></h2>'
        f'<p><a href="/cbb/bubble">Full cut line</a> &middot; {basketball_bracket_link(cbb.year)}</p>'
        "</div>"
        f'<div class="front-bubble-grid">{left}{right}</div>'
        "</section>"
    )


def _sport_report_card_html(con: sqlite3.Connection, panel: _SportPanel) -> str:
    row = con.execute(
        "SELECT MAX(week) AS max_week FROM eval_game_facts WHERE sport_id = ? AND year = ?",
        (panel.sport_id, panel.year),
    ).fetchone()
    if row is None or row["max_week"] is None:
        return ""
    week = int(row["max_week"])
    stats = con.execute(
        "SELECT COUNT(*) AS games, SUM(fav_won IS NOT NULL) AS decisions, "
        "SUM(COALESCE(fav_won, 0)) AS correct, AVG(abs_err) AS mae, "
        "SUM(market_ats = 'Win') AS ats_w, SUM(market_ats = 'Loss') AS ats_l, SUM(market_ats = 'Push') AS ats_p "
        "FROM eval_game_facts WHERE sport_id = ? AND year = ? AND week = ?",
        (panel.sport_id, panel.year, week),
    ).fetchone()
    if stats is None or not stats["games"]:
        return ""
    decisions = int(stats["decisions"] or 0)
    correct = int(stats["correct"] or 0)
    losses = decisions - correct
    mae = float(stats["mae"]) if stats["mae"] is not None else None
    metrics: list[str] = []
    if decisions > 0:
        pct = 100.0 * correct / decisions
        metrics.append(f"<strong>{correct}–{losses}</strong> favorites ({pct:.1f}%)")
    if mae is not None:
        metrics.append(f"<strong>{mae:.2f}</strong> pts avg error")

    ats_w = int(stats["ats_w"] or 0)
    ats_l = int(stats["ats_l"] or 0)
    ats_p = int(stats["ats_p"] or 0)
    ats_note = ""
    if ats_w + ats_l + ats_p > 0:
        ats_record = f"{ats_w}–{ats_l}" + (f"–{ats_p}" if ats_p else "")
        ats_note = f"vs. market {ats_record}"
    else:
        prior_ats = con.execute(
            "SELECT week, SUM(market_ats = 'Win') AS ats_w, SUM(market_ats = 'Loss') AS ats_l, "
            "SUM(market_ats = 'Push') AS ats_p FROM eval_game_facts "
            "WHERE sport_id = ? AND year = ? AND market_ats IS NOT NULL "
            "GROUP BY week ORDER BY week DESC LIMIT 1",
            (panel.sport_id, panel.year),
        ).fetchone()
        if prior_ats is not None and int(prior_ats["ats_w"] or 0) + int(prior_ats["ats_l"] or 0) + int(prior_ats["ats_p"] or 0) > 0:
            pw, pl, pp = int(prior_ats["ats_w"] or 0), int(prior_ats["ats_l"] or 0), int(prior_ats["ats_p"] or 0)
            ats_record = f"{pw}–{pl}" + (f"–{pp}" if pp else "")
            ats_note = f"Week {int(prior_ats['week'])} vs. market {ats_record}"
    if ats_note:
        metrics.append(ats_note)
    if not metrics:
        return ""

    return (
        f'<div class="front-report-item">'
        f'<h3><a href="/{panel.slug}/performance">{_SPORT_HEADINGS[panel.slug]}</a> '
        f'<span class="front-report-week">Week {week}</span></h3>'
        f'<p class="front-report-stats">{" &middot; ".join(metrics)}</p>'
        f'<p class="front-report-links"><a href="/{panel.slug}/performance">Season report</a> '
        f'&middot; <a href="/{panel.slug}/performance/explore">Calibration explorer</a></p>'
        "</div>"
    )


def _report_card_html(con: sqlite3.Connection, panels: dict[str, _SportPanel], order: tuple[str, str]) -> str:
    items = [card for slug in order if (card := _sport_report_card_html(con, panels[slug]))]
    if not items:
        return ""
    return (
        '<section class="front-report" aria-labelledby="front-report-heading">'
        '<h2 id="front-report-heading">Weekly model report card</h2>'
        f'<div class="front-report-grid">{"".join(items)}</div>'
        "</section>"
    )


def render_front_page(con: sqlite3.Connection) -> str | None:
    """Render the two-sport front page at / when both CFB and CBB have ranked seasons."""
    from .render_my_teams import follow_script

    cfb = _load_sport_panel(con, "cfb")
    cbb = _load_sport_panel(con, "cbb")
    if cfb is None or cbb is None:
        return None
    panels = {"cfb": cfb, "cbb": cbb}
    order = _sport_order(panels)

    ticker = front_ticker_html(con)
    wire = wire_home_strip(con)
    bubble = _bubble_strip_html(con, cbb)
    report = _report_card_html(con, panels, order)

    jump_links = " &middot; ".join(
        f'<a href="#front-{slug}">{_SPORT_HEADINGS[slug]}</a>' for slug in order
    )
    search_form = (
        '<form class="front-search" method="get" action="/search" role="search">'
        '<label>Search archive <input type="search" name="q" placeholder="Team, conference, or year"></label>'
        '<button type="submit">Search</button></form>'
    )
    bar = (
        '<div class="front-bar">'
        f"{search_form}"
        '<a class="front-my-teams" href="/my-teams">My Teams</a>'
        f'<nav class="front-jump" aria-label="Jump to sport"><span>Jump to:</span> {jump_links}</nav>'
        "</div>"
    )
    columns = "".join(_sport_section_html(panels[slug]) for slug in order)
    body = (
        "<h1>College football &amp; men’s basketball rankings</h1>"
        '<p class="front-deck">Current Top 25, next five, and biggest movers in each sport. '
        "Each sport uses its own CORS scale; ratings are not comparable across sports.</p>"
        f"{ticker}"
        f"{bar}"
        # Every visitor gets this same empty section. my-teams.js fills it for those who follow schools.
        '<section id="my-teams-home" aria-label="My Teams" hidden></section>'
        f"{wire}"
        f"{bubble}"
        f'<div class="front-columns">{columns}</div>'
        f"{report}"
    )
    title = "College Football & Men’s Basketball Rankings | SportsRank"
    description = (
        f"{cfb.season_label} college football and {cbb.season_label} men’s basketball CORS Top 25 rankings, "
        "biggest movers, game forecasts and team records."
    )
    return _layout(
        con,
        title,
        body,
        active="",
        body_class="",
        description=description,
        canonical_path="/",
        sortable=False,
        extra_head=(follow_script(con),),
        json_ld=(website_ld(),),
    )
