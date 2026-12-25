"""Home-Field & Home-Court Advantage Atlas ("Fortresses & Road Warriors")."""

from __future__ import annotations

from html import escape
from itertools import groupby
from math import ceil, floor
import re
import sqlite3
from urllib.parse import urlencode

from .archive_charts import line_figure, season_figure
from .archive_forms import (
    conferences,
    era_bounds,
    field,
    form,
    lookup_program,
    program_list,
    season_choices,
    select,
)
from .legacy import PUBLIC_ORIGIN
from .render import _conference_slug, _layout, _team_label, sport_crumbs
from .render_conferences import _sortable_table
from .share_card import feature_card_head_html, share_card_controls

NUM = ' class="num"'
_DEFAULT_MIN_GAMES = {
    ("cfb", True): 3,
    ("cfb", False): 15,
    ("cbb", True): 8,
    ("cbb", False): 40,
}
_MIN_GAME_PRESETS = (1, 3, 5, 8, 10, 15, 25, 40, 75, 100)
_LEADER_LIMIT = 25
_SEASON_LIMIT = 50


def has_venue_tables(con: sqlite3.Connection) -> bool:
    """Return True when both v17 venue summary tables exist in the database."""
    rows = con.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name IN ('season_venue_summary', 'program_venue_seasons')"
    ).fetchall()
    return len(rows) == 2


def _has_home_courts_table(con: sqlite3.Connection) -> bool:
    return (
        con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='home_courts'"
        ).fetchone()
        is not None
    )


def _signed(value: float | None, precision: int = 2) -> str:
    if value is None:
        return "—"
    rounded = round(float(value), precision)
    if rounded == 0:
        return f"{0.0:.{precision}f}"
    if rounded > 0:
        return f"+{rounded:.{precision}f}"
    return f"−{abs(rounded):.{precision}f}"


def _signed_cls(value: float | None) -> str:
    if value is None:
        return ""
    rounded = round(float(value), 2)
    if rounded > 0:
        return " rise"
    if rounded < 0:
        return " fall"
    return ""


def _wlt(wins: int, losses: int, ties: int) -> str:
    return f"{wins}–{losses}" + (f"–{ties}" if ties else "")


def _win_pct(wins: int, ties: int, games: int) -> float | None:
    if not games:
        return None
    return (wins + 0.5 * ties) / games


def _pct_text(ratio: float | None) -> str:
    return "—" if ratio is None else f"{100.0 * ratio:.1f}%"


def _table(label: str, heads: list[tuple[str, bool]], body: list[str], *, sortable: bool = True) -> str:
    columns = "".join(f'<th scope="col"{NUM if number else ""}>{head}</th>' for head, number in heads)
    sort = ' data-sortable="rankings"' if sortable else ""
    return (
        f'<div class="table-scroll" role="region" aria-label="{escape(label)}" tabindex="0">'
        f'<table class="movers-table"{sort}><thead><tr>{columns}</tr></thead><tbody>{"".join(body)}</tbody></table></div>'
    )


def _panel(key: str, title: str, content: str, note: str = "") -> str:
    return (
        f'<section class="movers-panel" id="{escape(key)}"><h2>{escape(title)}</h2>'
        f'{f"<p>{note}</p>" if note else ""}{content}</section>'
    )


def _resid_cell(resid_sum: float, resid_n: int) -> str:
    if not resid_n:
        return '<td class="num" data-sort-value="">—</td>'
    avg = resid_sum / resid_n
    return f'<td class="num{_signed_cls(avg)}" data-sort-value="{avg:.6f}"><strong>{_signed(avg)}</strong></td>'


def _cover_cell(covers: int, cover_n: int) -> str:
    if not cover_n:
        return '<td class="num" data-sort-value="">—</td>'
    rate = covers / cover_n
    losses = cover_n - covers
    return (
        f'<td class="num" data-sort-value="{rate:.6f}">'
        f'{100.0 * rate:.1f}% <small>({covers}–{losses})</small></td>'
    )


def _delta_cell(delta_sum: float) -> str:
    return f'<td class="num{_signed_cls(delta_sum)}" data-sort-value="{delta_sum:.6f}">{_signed(delta_sum)}</td>'


def _wlt_cell(wins: int, losses: int, ties: int, games: int) -> str:
    pct = _win_pct(wins, ties, games)
    sort_val = f"{pct:.6f}" if pct is not None else ""
    text = _wlt(wins, losses, ties) if games else "—"
    return f'<td class="num" data-sort-value="{sort_val}">{text}</td>'


def home_court_badge(con: sqlite3.Connection, sport: str, slug: str, program_id: int, year: int) -> str:
    """Compact CBB home-court rating badge for team-season pages."""
    if sport != "cbb" or not _has_home_courts_table(con):
        return ""
    rows = con.execute(
        "SELECT hc.program_id, hc.points, sn.home_advantage "
        "FROM home_courts hc "
        "JOIN seasons sn USING(season_id) "
        "JOIN sports s USING(sport_id) "
        "WHERE s.slug = ? AND sn.year = ?",
        (sport, year),
    ).fetchall()
    if not rows:
        return ""
    mine = next((r for r in rows if r["program_id"] == program_id), None)
    if mine is None:
        return ""
    points = float(mine["points"])
    hfa = float(mine["home_advantage"])
    rank = 1 + sum(1 for r in rows if float(r["points"]) > points)
    total = len(rows)
    delta = points - hfa
    href = f"/{sport}/home-advantage?" + urlencode({"team": slug})
    return (
        '<p class="metrics home-court-badge">'
        f'<a href="{escape(href)}">Home court: {_signed(points)} pts · #{rank} of {total}</a> '
        f"({_signed(delta)} vs. the {hfa:.2f} D-I average)"
        "</p>"
    )


def career_venue_summary(con: sqlite3.Connection, sport: str, program_id: int) -> str:
    """Compact Home / Away / Neutral record and avg residual vs. CORS for program history pages."""
    if not has_venue_tables(con):
        return ""
    row = con.execute(
        "SELECT p.slug, "
        "SUM(pvs.home_g) AS home_g, SUM(pvs.home_w) AS home_w, SUM(pvs.home_l) AS home_l, SUM(pvs.home_t) AS home_t, "
        "SUM(pvs.away_g) AS away_g, SUM(pvs.away_w) AS away_w, SUM(pvs.away_l) AS away_l, SUM(pvs.away_t) AS away_t, "
        "SUM(pvs.neut_g) AS neut_g, SUM(pvs.neut_w) AS neut_w, SUM(pvs.neut_l) AS neut_l, SUM(pvs.neut_t) AS neut_t, "
        "SUM(pvs.home_resid_sum) AS home_resid_sum, SUM(pvs.home_resid_n) AS home_resid_n, "
        "SUM(pvs.away_resid_sum) AS away_resid_sum, SUM(pvs.away_resid_n) AS away_resid_n "
        "FROM program_venue_seasons pvs "
        "JOIN sports s USING(sport_id) "
        "JOIN programs p USING(program_id) "
        "WHERE s.slug = ? AND pvs.program_id = ? "
        "GROUP BY p.program_id",
        (sport, program_id),
    ).fetchone()
    if row is None or (row["home_g"] + row["away_g"] + row["neut_g"]) == 0:
        return ""

    def _site_desc(w: int, l: int, t: int, g: int, resid_sum: float = 0.0, resid_n: int = 0) -> str:
        if not g:
            return "—"
        text = f'{_wlt(w, l, t)} ({_pct_text(_win_pct(w, t, g))})'
        if resid_n:
            text += f" · {_signed(resid_sum / resid_n)} vs. CORS"
        return text

    href = f"/{sport}/home-advantage?" + urlencode({"team": row["slug"]})
    cards = [
        ("Home", _site_desc(row["home_w"], row["home_l"], row["home_t"], row["home_g"],
                            row["home_resid_sum"], row["home_resid_n"])),
        ("Away", _site_desc(row["away_w"], row["away_l"], row["away_t"], row["away_g"],
                            row["away_resid_sum"], row["away_resid_n"])),
        ("Neutral", _site_desc(row["neut_w"], row["neut_l"], row["neut_t"], row["neut_g"])),
    ]
    items = "".join(f"<div><dt>{escape(k)}</dt><dd>{escape(v)}</dd></div>" for k, v in cards)
    items += f'<div><dt>Venue splits</dt><dd><a href="{escape(href)}">Full atlas</a></dd></div>'
    return f'<dl class="metrics conference-summary" aria-label="Career venue splits">{items}</dl>'


def _build_where(
    sid: int,
    *,
    year: int | None,
    era_range: tuple[int, int] | None,
    conf_name: str | None,
    alias: str = "pvs",
) -> tuple[str, list]:
    clauses = [f"{alias}.sport_id = ?"]
    args: list = [sid]
    if year is not None:
        clauses.append(f"{alias}.year = ?")
        args.append(year)
    elif era_range is not None:
        clauses.append(f"{alias}.year BETWEEN ? AND ?")
        args.extend(era_range)
    if conf_name is not None:
        clauses.append(f"{alias}.conference = ?")
        args.append(conf_name)
    return " AND ".join(clauses), args


def _render_home_courts_season(
    con: sqlite3.Connection,
    sport: str,
    sid: int,
    year: int,
    *,
    conf_name: str | None,
    limit: int | None,
    season_label: str,
    show_all_link: bool = False,
) -> str:
    params: list = [sid, year]
    where_conf = ""
    if conf_name is not None:
        where_conf = "WHERE conference = ? "
        params.append(conf_name)
    limit_sql = ""
    if limit is not None:
        limit_sql = " LIMIT ?"
        params.append(limit)
    rows = con.execute(
        "WITH ranked AS ("
        "  SELECT pvs.*, sn.home_advantage, sn.label, p.slug, p.canonical_name, p.mark_path, "
        "         RANK() OVER (ORDER BY pvs.court_points DESC) AS court_rank, "
        "         COUNT(*) OVER () AS court_total "
        "  FROM program_venue_seasons pvs "
        "  JOIN seasons sn USING(sport_id, year) "
        "  JOIN programs p USING(program_id) "
        "  WHERE pvs.sport_id = ? AND pvs.year = ? AND pvs.court_points IS NOT NULL"
        ") "
        "SELECT * FROM ranked "
        + where_conf
        + "ORDER BY court_points DESC, canonical_name ASC"
        + limit_sql,
        params,
    ).fetchall()
    if not rows:
        return _panel(
            "home-courts",
            f"Basketball’s toughest home courts ({season_label})",
            "<p>Per-arena CORS home-court estimates are unavailable for this selection.</p>",
        )
    hfa = float(rows[0]["home_advantage"])
    total = int(rows[0]["court_total"])
    body = []
    for r in rows:
        pts = float(r["court_points"])
        delta = pts - hfa
        team_html = _team_label(r["canonical_name"], f'/{sport}/teams/{r["slug"]}/{r["year"]}', r["mark_path"])
        conf_txt = escape(r["conference"]) if r["conference"] else "—"
        body.append(
            f'<tr><td class="num">{r["court_rank"]}</td>'
            f'<th scope="row">{team_html}</th>'
            f"<td>{conf_txt}</td>"
            f'<td class="num" data-sort-value="{pts:.6f}"><strong>{_signed(pts)}</strong></td>'
            f'<td class="num{_signed_cls(delta)}" data-sort-value="{delta:.6f}">{_signed(delta)}</td>'
            f'{_wlt_cell(r["home_w"], r["home_l"], r["home_t"], r["home_g"])}'
            f'{_resid_cell(r["home_resid_sum"], r["home_resid_n"])}</tr>'
        )
    heads = [
        ("D-I rank", True),
        ("Team", False),
        ("Conference", False),
        ("Home court (pts)", True),
        ("vs. D-I avg", True),
        ("Home W–L", True),
        ("Home vs. CORS", True),
    ]
    note = (
        f"CORS per-arena home-court ratings for {escape(season_label)} "
        f"(D-I average: {hfa:.2f} pts across {total} rated arenas)."
    )
    extra = ""
    if show_all_link:
        extra = f'<p><a href="/{sport}/home-advantage?season={year}">All {escape(season_label)} home-court ratings</a></p>'
    return _panel(
        "home-courts",
        f"Basketball’s toughest home courts ({season_label})",
        _table(f"{season_label} home-court ratings", heads, body, sortable=True) + extra,
        note,
    )


def _render_home_courts_career(
    con: sqlite3.Connection,
    sport: str,
    sid: int,
    *,
    era_range: tuple[int, int] | None,
    conf_name: str | None,
    section_id: str,
    title: str,
    limit: int = _LEADER_LIMIT,
) -> str:
    where, args = _build_where(sid, year=None, era_range=era_range, conf_name=conf_name)
    # Require >= 3 rated seasons only when the database has enough seasons in scope.
    season_span = con.execute(
        f"SELECT COUNT(DISTINCT pvs.year) FROM program_venue_seasons pvs "
        f"WHERE {where} AND pvs.court_points IS NOT NULL",
        args,
    ).fetchone()[0]
    min_seasons = 3 if (era_range is None and season_span >= 5) else 1
    rows = con.execute(
        f"SELECT p.program_id, p.slug, p.canonical_name, p.mark_path, "
        f"COUNT(pvs.court_points) AS seasons_n, "
        f"AVG(pvs.court_points) AS avg_court, "
        f"AVG(pvs.court_points - sn.home_advantage) AS avg_delta, "
        f"SUM(pvs.home_g) AS home_g, SUM(pvs.home_w) AS home_w, SUM(pvs.home_l) AS home_l, SUM(pvs.home_t) AS home_t, "
        f"SUM(pvs.home_resid_sum) AS home_resid_sum, SUM(pvs.home_resid_n) AS home_resid_n "
        f"FROM program_venue_seasons pvs "
        f"JOIN seasons sn USING(sport_id, year) "
        f"JOIN programs p USING(program_id) "
        f"WHERE {where} AND pvs.court_points IS NOT NULL "
        f"GROUP BY p.program_id "
        f"HAVING COUNT(pvs.court_points) >= ? "
        f"ORDER BY avg_delta DESC, avg_court DESC, p.canonical_name ASC "
        f"LIMIT ?",
        (*args, min_seasons, limit),
    ).fetchall()
    if not rows:
        return _panel(
            section_id,
            title,
            "<p>Per-arena CORS home-court estimates are unavailable for this selection.</p>",
        )
    body = []
    for idx, r in enumerate(rows, 1):
        avg_pts = float(r["avg_court"])
        avg_delta = float(r["avg_delta"])
        href = f"/{sport}/home-advantage?" + urlencode({"team": r["slug"]})
        team_html = _team_label(r["canonical_name"], href, r["mark_path"])
        body.append(
            f'<tr><td class="num">{idx}</td>'
            f'<th scope="row">{team_html}</th>'
            f'<td class="num">{r["seasons_n"]}</td>'
            f'<td class="num" data-sort-value="{avg_pts:.6f}"><strong>{_signed(avg_pts)}</strong></td>'
            f'<td class="num{_signed_cls(avg_delta)}" data-sort-value="{avg_delta:.6f}">{_signed(avg_delta)}</td>'
            f'{_wlt_cell(r["home_w"], r["home_l"], r["home_t"], r["home_g"])}'
            f'{_resid_cell(r["home_resid_sum"], r["home_resid_n"])}</tr>'
        )
    heads = [
        ("Rank", True),
        ("Team", False),
        ("Seasons", True),
        ("Avg home court (pts)", True),
        ("Avg vs. D-I avg", True),
        ("Home W–L", True),
        ("Home vs. CORS", True),
    ]
    note = (
        f"Ranked by average delta above each season’s D-I home-court baseline"
        + (f" (at least {min_seasons} rated seasons)." if min_seasons > 1 else ".")
    )
    return _panel(section_id, title, _table(title, heads, body, sortable=True), note)


def _render_split_leaderboards(
    con: sqlite3.Connection,
    sport: str,
    sid: int,
    *,
    year: int | None,
    era_range: tuple[int, int] | None,
    conf_name: str | None,
    min_games: int,
) -> str:
    where, args = _build_where(sid, year=year, era_range=era_range, conf_name=conf_name)
    limit = _SEASON_LIMIT if (year is not None or conf_name is not None) else _LEADER_LIMIT
    base_sql = (
        "SELECT p.program_id, p.slug, p.canonical_name, p.mark_path, "
        "COUNT(*) AS seasons_n, "
        "SUBSTR(MAX(printf('%04d:%s', pvs.year, pvs.conference)), 6) AS latest_conf, "
        "SUM(pvs.home_g) AS home_g, SUM(pvs.home_w) AS home_w, SUM(pvs.home_l) AS home_l, SUM(pvs.home_t) AS home_t, "
        "SUM(pvs.away_g) AS away_g, SUM(pvs.away_w) AS away_w, SUM(pvs.away_l) AS away_l, SUM(pvs.away_t) AS away_t, "
        "SUM(pvs.neut_g) AS neut_g, SUM(pvs.neut_w) AS neut_w, SUM(pvs.neut_l) AS neut_l, SUM(pvs.neut_t) AS neut_t, "
        "SUM(pvs.home_resid_sum) AS home_resid_sum, SUM(pvs.home_resid_n) AS home_resid_n, "
        "SUM(pvs.away_resid_sum) AS away_resid_sum, SUM(pvs.away_resid_n) AS away_resid_n, "
        "SUM(pvs.home_covers) AS home_covers, SUM(pvs.home_cover_n) AS home_cover_n, "
        "SUM(pvs.away_covers) AS away_covers, SUM(pvs.away_cover_n) AS away_cover_n, "
        "SUM(pvs.home_delta_sum) AS home_delta_sum, SUM(pvs.away_delta_sum) AS away_delta_sum, "
        "SUM(pvs.home_upsets) AS home_upsets "
        f"FROM program_venue_seasons pvs JOIN programs p USING(program_id) "
        f"WHERE {where} GROUP BY p.program_id "
    )
    fortresses = con.execute(
        base_sql + "HAVING SUM(pvs.home_resid_n) >= ? "
        "ORDER BY 1.0 * SUM(pvs.home_resid_sum) / SUM(pvs.home_resid_n) DESC, "
        "SUM(pvs.home_resid_n) DESC, p.canonical_name ASC LIMIT ?",
        (*args, min_games, limit),
    ).fetchall()
    warriors = con.execute(
        base_sql + "HAVING SUM(pvs.away_resid_n) >= ? "
        "ORDER BY 1.0 * SUM(pvs.away_resid_sum) / SUM(pvs.away_resid_n) DESC, "
        "SUM(pvs.away_resid_n) DESC, p.canonical_name ASC LIMIT ?",
        (*args, min_games, limit),
    ).fetchall()

    def _team_href(slug: str) -> str:
        if year is not None:
            return f"/{sport}/teams/{slug}/{year}"
        return f"/{sport}/home-advantage?" + urlencode({"team": slug})

    f_rows = []
    for idx, r in enumerate(fortresses, 1):
        team_html = _team_label(r["canonical_name"], _team_href(r["slug"]), r["mark_path"])
        conf_txt = escape(r["latest_conf"]) if r["latest_conf"] else "—"
        f_rows.append(
            f'<tr><td class="num">{idx}</td>'
            f'<th scope="row">{team_html}</th>'
            f"<td>{conf_txt}</td>"
            f'{_wlt_cell(r["home_w"], r["home_l"], r["home_t"], r["home_g"])}'
            f'{_resid_cell(r["home_resid_sum"], r["home_resid_n"])}'
            f'{_cover_cell(r["home_covers"], r["home_cover_n"])}'
            f'{_delta_cell(r["home_delta_sum"])}'
            f'<td class="num">{r["home_upsets"]}</td>'
            f'{_wlt_cell(r["away_w"], r["away_l"], r["away_t"], r["away_g"])}'
            f'{_wlt_cell(r["neut_w"], r["neut_l"], r["neut_t"], r["neut_g"])}</tr>'
        )
    f_heads = [
        ("Rank", True),
        ("Team", False),
        ("Conference", False),
        ("Home W–L", True),
        ("Home vs. CORS", True),
        ("Home cover %", True),
        ("Home Δ CORS", True),
        ("Home upsets", True),
        ("Away W–L", True),
        ("Neutral W–L", True),
    ]
    f_content = (
        _table("Home fortresses", f_heads, f_rows, sortable=True)
        if f_rows
        else f"<p>No teams meet the minimum of {min_games} priced home games for this selection.</p>"
    )

    w_rows = []
    for idx, r in enumerate(warriors, 1):
        team_html = _team_label(r["canonical_name"], _team_href(r["slug"]), r["mark_path"])
        conf_txt = escape(r["latest_conf"]) if r["latest_conf"] else "—"
        w_rows.append(
            f'<tr><td class="num">{idx}</td>'
            f'<th scope="row">{team_html}</th>'
            f"<td>{conf_txt}</td>"
            f'{_wlt_cell(r["away_w"], r["away_l"], r["away_t"], r["away_g"])}'
            f'{_resid_cell(r["away_resid_sum"], r["away_resid_n"])}'
            f'{_cover_cell(r["away_covers"], r["away_cover_n"])}'
            f'{_delta_cell(r["away_delta_sum"])}'
            f'{_wlt_cell(r["home_w"], r["home_l"], r["home_t"], r["home_g"])}'
            f'{_wlt_cell(r["neut_w"], r["neut_l"], r["neut_t"], r["neut_g"])}</tr>'
        )
    w_heads = [
        ("Rank", True),
        ("Team", False),
        ("Conference", False),
        ("Away W–L", True),
        ("Away vs. CORS", True),
        ("Away cover %", True),
        ("Away Δ CORS", True),
        ("Home W–L", True),
        ("Neutral W–L", True),
    ]
    w_content = (
        _table("Road warriors", w_heads, w_rows, sortable=True)
        if w_rows
        else f"<p>No teams meet the minimum of {min_games} priced road games for this selection.</p>"
    )

    return _panel(
        "fortresses",
        "Home fortresses",
        f_content,
        f"Teams outperforming pregame CORS spreads the most in non-neutral home games "
        f"(at least {min_games} priced home {'game' if min_games == 1 else 'games'}). "
        "Home upsets count wins as a home CORS underdog.",
    ) + _panel(
        "road-warriors",
        "Road warriors",
        w_content,
        f"Teams outperforming pregame CORS spreads the most in non-neutral road games "
        f"(at least {min_games} priced road {'game' if min_games == 1 else 'games'}).",
    )


def _win_rate_figure(win_rates: dict[int, float]) -> str:
    """Render an inline SVG percentage chart + data table using archive_charts.line_figure."""
    if not win_rates:
        return "<p>No completed non-neutral games in this selection.</p>"
    years = sorted(win_rates)
    vals = list(win_rates.values())
    low = max(0, int(floor(min(vals) / 5.0) * 5))
    high = min(100, int(ceil(max(vals) / 5.0) * 5))
    if low == high:
        low, high = max(0, low - 5), min(100, high + 5)
    runs = groupby(enumerate(years), key=lambda item: item[1] - item[0])
    segments = [[(yr, win_rates[yr]) for _, yr in group] for _, group in runs]
    x_ticks = sorted({years[0], (years[0] + years[-1]) // 2, years[-1]})
    y_ticks = [low, (low + high) / 2, high]
    title = "Non-neutral home win rate by season"
    fig = line_figure(title, "Season", "Home win %", {"Home win %": segments}, x_ticks, y_ticks, percent=True)
    rows = [
        f'<tr><th scope="row">{yr}</th><td class="num">{win_rates[yr]:.1f}%</td></tr>'
        for yr in years
    ]
    tbl = _sortable_table(title, ["Season", "Home win %"], rows)
    return fig + f"<details><summary>Home win % by season</summary>{tbl}</details>"


def _render_league_over_time(
    con: sqlite3.Connection,
    sport: str,
    sid: int,
    *,
    era_range: tuple[int, int] | None,
) -> str:
    clauses = ["sport_id = ?"]
    args: list = [sid]
    if era_range is not None:
        clauses.append("year BETWEEN ? AND ?")
        args.extend(era_range)
    rows = con.execute(
        "SELECT * FROM season_venue_summary "
        f"WHERE {' AND '.join(clauses)} ORDER BY year ASC",
        args,
    ).fetchall()
    if not rows:
        return _panel("over-time", "League home advantage over time", "<p>No season data matches this selection.</p>")

    model_series = {int(r["year"]): float(r["model_hfa"]) for r in rows}
    margin_series = {
        int(r["year"]): float(r["avg_home_margin"])
        for r in rows
        if r["home_games"] > 0 and r["avg_home_margin"] is not None
    }
    win_series = {
        int(r["year"]): 100.0 * (r["home_wins"] + 0.5 * r["home_ties"]) / r["home_games"]
        for r in rows
        if r["home_games"] > 0
    }
    points_chart = season_figure(
        "League home advantage (points)",
        "Points",
        {"Model HFA": model_series, "Observed home margin": margin_series},
    )
    win_chart = _win_rate_figure(win_series)

    # Era (decade) summary table using additive sums for exact game-weighted averages.
    decades: dict[int, list[sqlite3.Row]] = {}
    for r in rows:
        dec = (int(r["year"]) // 10) * 10
        decades.setdefault(dec, []).append(r)

    era_body = []
    for dec in sorted(decades, reverse=True):
        group = decades[dec]
        y0, y1 = int(group[0]["year"]), int(group[-1]["year"])
        span = str(y0) if y0 == y1 else f"{y0}–{y1}"
        home_g = sum(r["home_games"] for r in group)
        neut_g = sum(r["neutral_games"] for r in group)
        home_w = sum(r["home_wins"] for r in group)
        home_t = sum(r["home_ties"] for r in group)
        margin_sum = sum(r["home_margin_sum"] for r in group)
        resid_sum = sum(r["residual_sum"] for r in group)
        resid_n = sum(r["residual_n"] for r in group)
        avg_hfa = sum(float(r["model_hfa"]) for r in group) / len(group)
        avg_margin = (margin_sum / home_g) if home_g else None
        win_pct = _win_pct(home_w, home_t, home_g)
        era_href = f"/{sport}/home-advantage?era={dec}s"
        era_body.append(
            f'<tr><th scope="row" data-sort-value="{dec}"><a href="{escape(era_href)}">{dec}s</a> <small>({span})</small></th>'
            f'<td class="num">{len(group)}</td>'
            f'<td class="num" data-sort-value="{home_g}">{home_g:,}</td>'
            f'<td class="num" data-sort-value="{neut_g}">{neut_g:,}</td>'
            f'<td class="num" data-sort-value="{avg_hfa:.6f}">{avg_hfa:.2f}</td>'
            f'<td class="num" data-sort-value="{"" if avg_margin is None else f"{avg_margin:.6f}"}">'
            f'{"—" if avg_margin is None else f"{avg_margin:.2f}"}</td>'
            f'<td class="num" data-sort-value="{"" if win_pct is None else f"{win_pct:.6f}"}">'
            f'{_pct_text(win_pct)}</td>'
            f'{_resid_cell(resid_sum, resid_n)}</tr>'
        )
    era_heads = [
        ("Era", False),
        ("Seasons", True),
        ("Home games", True),
        ("Neutral games", True),
        ("Avg model HFA", True),
        ("Avg home margin", True),
        ("Home win %", True),
        ("Avg vs. CORS", True),
    ]
    era_table = (
        '<section class="movers-panel" id="era-summary"><h3>Era summary</h3>'
        + _table("League home advantage by era", era_heads, era_body, sortable=True)
        + "</section>"
    )
    return _panel(
        "over-time",
        "League home advantage over time",
        points_chart + win_chart + era_table,
        "CORS model home advantage alongside observed non-neutral mean home margin and home win rate "
        "in games between two rated teams.",
    )


def _render_season_scorecard(con: sqlite3.Connection, sid: int, year: int, season_label: str) -> str:
    row = con.execute(
        "SELECT * FROM season_venue_summary WHERE sport_id = ? AND year = ?",
        (sid, year),
    ).fetchone()
    if row is None:
        return ""
    win_pct = _win_pct(row["home_wins"], row["home_ties"], row["home_games"])
    cards = [
        ("Model HFA", f'{float(row["model_hfa"]):.2f} pts'),
        ("Non-neutral rated games", f'{row["home_games"]:,}'),
        ("Home win %", _pct_text(win_pct)),
        ("Observed home margin", "—" if row["avg_home_margin"] is None else f'{row["avg_home_margin"]:.2f} pts'),
        ("Avg home vs. CORS", _signed(row["avg_residual"])),
        ("Neutral rated games", f'{row["neutral_games"]:,}'),
    ]
    items = "".join(f"<div><dt>{escape(k)}</dt><dd>{escape(v)}</dd></div>" for k, v in cards)
    return (
        f'<section id="season-summary"><h2>{escape(season_label)} league summary</h2>'
        f'<dl class="metrics conference-summary">{items}</dl></section>'
    )


def _render_team_view(
    con: sqlite3.Connection,
    sport: str,
    sid: int,
    program: sqlite3.Row,
    *,
    year: int | None,
    era_range: tuple[int, int] | None,
    conf_name: str | None,
    labels: dict[str, str],
) -> str:
    pid = program["program_id"]
    name = program["canonical_name"]
    slug = program["slug"]
    where, args = _build_where(sid, year=year, era_range=era_range, conf_name=conf_name)
    rows = con.execute(
        f"WITH court_ranks AS ("
        f"  SELECT year, program_id, "
        f"         RANK() OVER (PARTITION BY year ORDER BY court_points DESC) AS court_rank, "
        f"         COUNT(*) OVER (PARTITION BY year) AS court_total "
        f"  FROM program_venue_seasons "
        f"  WHERE sport_id = ? AND court_points IS NOT NULL"
        f") "
        f"SELECT pvs.*, sn.label, sn.home_advantage, cr.court_rank, cr.court_total "
        f"FROM program_venue_seasons pvs "
        f"JOIN seasons sn USING(sport_id, year) "
        f"LEFT JOIN court_ranks cr ON cr.year = pvs.year AND cr.program_id = pvs.program_id "
        f"WHERE {where} AND pvs.program_id = ? "
        f"ORDER BY pvs.year DESC",
        (sid, *args, pid),
    ).fetchall()
    scope = f"{labels[str(year)]} {name}" if year is not None and str(year) in labels else name
    if not rows:
        return _panel("team-summary", scope, "<p>No venue splits match this selection.</p>")

    home_g = sum(r["home_g"] for r in rows)
    home_w = sum(r["home_w"] for r in rows)
    home_l = sum(r["home_l"] for r in rows)
    home_t = sum(r["home_t"] for r in rows)
    away_g = sum(r["away_g"] for r in rows)
    away_w = sum(r["away_w"] for r in rows)
    away_l = sum(r["away_l"] for r in rows)
    away_t = sum(r["away_t"] for r in rows)
    neut_g = sum(r["neut_g"] for r in rows)
    neut_w = sum(r["neut_w"] for r in rows)
    neut_l = sum(r["neut_l"] for r in rows)
    neut_t = sum(r["neut_t"] for r in rows)
    h_res_s = sum(r["home_resid_sum"] for r in rows)
    h_res_n = sum(r["home_resid_n"] for r in rows)
    a_res_s = sum(r["away_resid_sum"] for r in rows)
    a_res_n = sum(r["away_resid_n"] for r in rows)
    h_cov = sum(r["home_covers"] for r in rows)
    h_cov_n = sum(r["home_cover_n"] for r in rows)
    a_cov = sum(r["away_covers"] for r in rows)
    a_cov_n = sum(r["away_cover_n"] for r in rows)
    h_delta = sum(r["home_delta_sum"] for r in rows)
    a_delta = sum(r["away_delta_sum"] for r in rows)
    h_upsets = sum(r["home_upsets"] for r in rows)

    has_courts = any(r["court_points"] is not None for r in rows)
    cards = [
        ("Home", f'{_wlt(home_w, home_l, home_t)} ({_pct_text(_win_pct(home_w, home_t, home_g))})' if home_g else "—"),
        ("Home vs. CORS", _signed(h_res_s / h_res_n) if h_res_n else "—"),
        ("Home cover %", f"{100.0 * h_cov / h_cov_n:.1f}% ({h_cov}–{h_cov_n - h_cov})" if h_cov_n else "—"),
        ("Home Δ CORS", _signed(h_delta)),
        ("Home upsets", str(h_upsets)),
        ("Away", f'{_wlt(away_w, away_l, away_t)} ({_pct_text(_win_pct(away_w, away_t, away_g))})' if away_g else "—"),
        ("Away vs. CORS", _signed(a_res_s / a_res_n) if a_res_n else "—"),
        ("Away cover %", f"{100.0 * a_cov / a_cov_n:.1f}% ({a_cov}–{a_cov_n - a_cov})" if a_cov_n else "—"),
        ("Away Δ CORS", _signed(a_delta)),
        ("Neutral", f'{_wlt(neut_w, neut_l, neut_t)} ({_pct_text(_win_pct(neut_w, neut_t, neut_g))})' if neut_g else "—"),
    ]
    if has_courts:
        court_rows = [r for r in rows if r["court_points"] is not None]
        avg_court = sum(float(r["court_points"]) for r in court_rows) / len(court_rows)
        avg_vs_hfa = sum(float(r["court_points"]) - float(r["home_advantage"]) for r in court_rows) / len(court_rows)
        if len(court_rows) == 1:
            r0 = court_rows[0]
            cards.insert(
                0,
                (
                    "Home court",
                    f'{_signed(r0["court_points"])} pts · #{r0["court_rank"]} of {r0["court_total"]} '
                    f'({_signed(avg_vs_hfa)} vs. D-I avg)',
                ),
            )
        else:
            cards.insert(
                0,
                (
                    "Avg home court",
                    f"{_signed(avg_court)} pts ({_signed(avg_vs_hfa)} vs. D-I avg · {len(court_rows)} seasons)",
                ),
            )

    summary_dl = (
        '<dl class="metrics conference-summary">'
        + "".join(f"<div><dt>{escape(k)}</dt><dd>{escape(v)}</dd></div>" for k, v in cards)
        + "</dl>"
    )
    team_link = f'<p><a href="/{sport}/teams/{escape(slug)}">{escape(name)} season history</a></p>'

    body = []
    for r in rows:
        yr_href = f'/{sport}/teams/{escape(slug)}/{r["year"]}'
        conf_txt = escape(r["conference"]) if r["conference"] else "—"
        court_cells = ""
        if has_courts:
            if r["court_points"] is not None:
                pts = float(r["court_points"])
                delta = pts - float(r["home_advantage"])
                court_cells = (
                    f'<td class="num" data-sort-value="{pts:.6f}"><strong>{_signed(pts)}</strong></td>'
                    f'<td class="num{_signed_cls(delta)}" data-sort-value="{delta:.6f}">{_signed(delta)}</td>'
                    f'<td class="num" data-sort-value="{r["court_rank"]}">#{r["court_rank"]}</td>'
                )
            else:
                court_cells = '<td class="num" data-sort-value="">—</td>' * 3
        body.append(
            f'<tr><th scope="row"><a href="{yr_href}">{escape(r["label"])}</a></th>'
            f"<td>{conf_txt}</td>"
            f"{court_cells}"
            f'{_wlt_cell(r["home_w"], r["home_l"], r["home_t"], r["home_g"])}'
            f'{_resid_cell(r["home_resid_sum"], r["home_resid_n"])}'
            f'{_cover_cell(r["home_covers"], r["home_cover_n"])}'
            f'{_delta_cell(r["home_delta_sum"])}'
            f'<td class="num">{r["home_upsets"]}</td>'
            f'{_wlt_cell(r["away_w"], r["away_l"], r["away_t"], r["away_g"])}'
            f'{_resid_cell(r["away_resid_sum"], r["away_resid_n"])}'
            f'{_cover_cell(r["away_covers"], r["away_cover_n"])}'
            f'{_delta_cell(r["away_delta_sum"])}'
            f'{_wlt_cell(r["neut_w"], r["neut_l"], r["neut_t"], r["neut_g"])}</tr>'
        )
    heads: list[tuple[str, bool]] = [("Season", False), ("Conference", False)]
    if has_courts:
        heads.extend([("Home court", True), ("vs. D-I avg", True), ("D-I rank", True)])
    heads.extend([
        ("Home W–L", True),
        ("Home vs. CORS", True),
        ("Home cover %", True),
        ("Home Δ CORS", True),
        ("Home upsets", True),
        ("Away W–L", True),
        ("Away vs. CORS", True),
        ("Away cover %", True),
        ("Away Δ CORS", True),
        ("Neutral W–L", True),
    ])
    return (
        _panel("team-summary", scope, summary_dl + team_link)
        + _panel(
            "team-seasons",
            f"{scope} by season",
            _table(f"{scope} venue splits by season", heads, body, sortable=True),
        )
    )


def _how_it_works(slug: str) -> str:
    court_note = (
        "<p>In men’s college basketball, CORS estimates a separate home-court advantage in points for each "
        "arena alongside the Division I season average. Deltas compare each arena against that season’s "
        "league baseline.</p>"
        if slug == "cbb"
        else "<p>In college football, CORS fits a single league-wide home-field advantage for each season. "
        "Fortress and road-warrior tables measure how much individual programs outperform or fall short of "
        "that pregame expectation.</p>"
    )
    return (
        '<section id="how"><h2>How it works</h2>'
        "<p><strong>Spread-adjusted residuals</strong> compare each decided non-neutral game’s actual margin "
        "minus CORS’s pregame expected margin. Positive values mean a team outperformed "
        "what CORS expected at that venue; pushes are excluded from spread cover rates.</p>"
        "<p><strong>Neutral-site games</strong> are tracked in their own column and never enter home or away "
        "records, residuals, cover rates, rating deltas, or home upsets. <strong>Home upsets</strong> count "
        "non-neutral home victories where the home team was a pregame CORS underdog.</p>"
        f"{court_note}"
        "<p>Observed league home margin can sit above model HFA because stronger teams host more "
        "non-conference games; spread-adjusted residuals remove opponent-strength scheduling bias.</p>"
        "</section>"
    )


def render_home_advantage(con: sqlite3.Connection, slug: str, query: dict[str, str]) -> str | None:
    """Render /{sport}/home-advantage (Home-Field & Home-Court Advantage Atlas)."""
    sport = con.execute("SELECT * FROM sports WHERE slug = ?", (slug,)).fetchone()
    if sport is None:
        return None
    sid = sport["sport_id"]
    path = f"/{slug}/home-advantage"
    is_cbb = slug == "cbb"
    heading = "Home-Court Advantage Atlas" if is_cbb else "Home-Field Advantage Atlas"
    title_noun = "Men’s college basketball" if is_cbb else "College football"
    page_title = f"{heading} | {title_noun} | SportsRank"
    description = (
        "Fortresses and road warriors in men’s college basketball: CORS per-arena home-court ratings, "
        "empirical home and road splits vs. pregame spreads, and league home-court advantage over time."
        if is_cbb
        else "Fortresses and road warriors in college football: empirical home and road splits vs. pregame "
        "CORS spreads, home upsets, and league home-field advantage over time."
    )
    other = "cbb" if slug == "cfb" else "cfb"
    related = [
        (f"/{slug}/moral-victories", "Moral Victories"),
        (f"/{slug}/records", "All-time records"),
        (f"/{other}/home-advantage", "Basketball home-court atlas" if other == "cbb" else "Football home-field atlas"),
    ]
    crumbs = sport_crumbs(slug, (path, "Home advantage"))

    if not has_venue_tables(con):
        body = (
            f"<h1>{escape(heading)}</h1>"
            "<p>Home-advantage and venue split summaries are not available in this database release.</p>"
        )
        return _layout(
            con,
            page_title,
            body,
            sport_slug=slug,
            active="home-advantage",
            canonical_path=path,
            description=description,
            breadcrumbs=crumbs,
            related_nav=related,
        )

    seasons = season_choices(con, sid)
    labels = {str(y): label for y, label in seasons}
    confs = conferences(con, sid)

    season_raw = query.get("season", "").strip()
    season = season_raw if season_raw in labels else ""
    year = int(season) if season else None

    era_raw = query.get("era", "").strip()
    era_range = era_bounds(era_raw) if (era_raw and era_raw != "all") else None
    era_invalid = bool(era_raw and era_raw != "all" and era_range is None)
    if era_range is not None and era_range[0] > era_range[1]:
        era_range = None
        era_invalid = True

    conf_raw = query.get("conference", "").strip()
    conf_slug = _conference_slug(conf_raw)
    conf_name = confs.get(conf_slug) if conf_raw and conf_raw != "all" else None
    conf_invalid = bool(conf_raw and conf_raw != "all" and conf_name is None)

    team_raw = query.get("team", "").strip()
    program = lookup_program(con, sid, team_raw) if team_raw else None

    default_min = _DEFAULT_MIN_GAMES[(slug, year is not None)]
    min_raw = query.get("min_games", "").strip()
    if re.fullmatch(r"[0-9]{1,4}", min_raw):
        min_games = max(1, min(500, int(min_raw)))
    else:
        min_games = default_min
    min_options = sorted({*_MIN_GAME_PRESETS, min_games})

    controls = [
        select("season", "Season", [("", "All seasons"), *seasons], season),
        field("era", "Era (e.g. 2010s or 2015–2025)", era_raw),
        select("conference", "Conference", [("", "All conferences"), *confs.items()], conf_slug if conf_name else ""),
        field("team", "Team", team_raw, listing="programs"),
        select("min_games", "Min. priced games", [(n, str(n)) for n in min_options], min_games),
    ]

    intro = (
        "<p><strong>Fortresses &amp; Road Warriors.</strong> Explore CORS per-arena home-court ratings, "
        "spread-adjusted home and road performance, home upsets, and league home-court advantage across seasons.</p>"
        if is_cbb
        else "<p><strong>Fortresses &amp; Road Warriors.</strong> Explore spread-adjusted home and road performance, "
        "home upsets, cumulative CORS rating gains, and league home-field advantage across seasons.</p>"
    )

    content = [
        f"<h1>{escape(heading)}</h1>",
        intro,
        form(path, controls, "Show"),
        program_list(con, sid),
    ]

    if team_raw and program is None:
        content.append(f"<p>No team matches “{escape(team_raw)}”.</p>")
    elif era_invalid and year is None:
        content.append(
            f"<p>No valid era matches “{escape(era_raw)}”. Try a decade like 2010s or a range like 2015–2025.</p>"
        )
    elif conf_invalid:
        content.append(f"<p>No conference matches “{escape(conf_raw)}”.</p>")
    elif program is not None:
        content.append(
            _render_team_view(
                con,
                slug,
                sid,
                program,
                year=year,
                era_range=era_range,
                conf_name=conf_name,
                labels=labels,
            )
        )
    else:
        if year is not None:
            season_label = labels[season]
            content.append(_render_season_scorecard(con, sid, year, season_label))
            if is_cbb:
                content.append(
                    _render_home_courts_season(
                        con,
                        slug,
                        sid,
                        year,
                        conf_name=conf_name,
                        limit=None,
                        season_label=season_label,
                    )
                )
            content.append(
                _render_split_leaderboards(
                    con,
                    slug,
                    sid,
                    year=year,
                    era_range=None,
                    conf_name=conf_name,
                    min_games=min_games,
                )
            )
        else:
            if is_cbb:
                if era_range is None:
                    latest_hc = con.execute(
                        "SELECT pvs.year, sn.label FROM program_venue_seasons pvs "
                        "JOIN seasons sn USING(sport_id, year) "
                        "WHERE pvs.sport_id = ? AND pvs.court_points IS NOT NULL "
                        "ORDER BY pvs.year DESC LIMIT 1",
                        (sid,),
                    ).fetchone()
                    if latest_hc is not None:
                        content.append(
                            _render_home_courts_season(
                                con,
                                slug,
                                sid,
                                int(latest_hc["year"]),
                                conf_name=conf_name,
                                limit=_LEADER_LIMIT,
                                season_label=latest_hc["label"],
                                show_all_link=True,
                            )
                        )
                        content.append(
                            _render_home_courts_career(
                                con,
                                slug,
                                sid,
                                era_range=None,
                                conf_name=conf_name,
                                section_id="career-home-courts",
                                title="All-time toughest home courts (multi-season average)",
                            )
                        )
                    else:
                        content.append(
                            _panel(
                                "home-courts",
                                "Basketball’s toughest home courts",
                                "<p>Per-arena CORS home-court estimates are unavailable in this dataset.</p>",
                            )
                        )
                else:
                    content.append(
                        _render_home_courts_career(
                            con,
                            slug,
                            sid,
                            era_range=era_range,
                            conf_name=conf_name,
                            section_id="home-courts",
                            title=f"Basketball’s toughest home courts ({era_range[0]}–{era_range[1]})",
                        )
                    )
            content.append(
                _render_split_leaderboards(
                    con,
                    slug,
                    sid,
                    year=None,
                    era_range=era_range,
                    conf_name=conf_name,
                    min_games=min_games,
                )
            )
            content.append(_render_league_over_time(con, slug, sid, era_range=era_range))

    content.append(_how_it_works(slug))
    share_bar = share_card_controls(
        f"{slug}-home-advantage-card",
        filename=f"sportsrank-{slug}-home-advantage.png",
        canonical_url=PUBLIC_ORIGIN + path,
        eyebrow=f"{'College football' if slug == 'cfb' else 'Men’s basketball'} · Home Advantage",
        title="Fortresses & road warriors",
        headline="Where home edge lives in CORS",
        subtitle="Toughest venues, best road teams, and season-by-season home advantage.",
        rows=(),
    )
    return _layout(
        con,
        page_title,
        share_bar + "".join(content),
        sport_slug=slug,
        active="home-advantage",
        sortable=True,
        extra_head=(feature_card_head_html(con),),
        canonical_path=path,
        description=description,
        breadcrumbs=crumbs,
        related_nav=related,
    )
