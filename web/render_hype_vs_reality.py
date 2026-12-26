"""Hype vs. Reality: compare pregame excitement (BEV) against actual game drama (AEV).

Highlights the biggest disappointments (high BEV, low AEV) and unexpected classics
(low BEV, high AEV) across college football and men's basketball while preserving
the pregame BEV boundary and transparently labeling missing, baseline, or estimated inputs.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
import heapq
from html import escape
import sqlite3
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from .legacy import PUBLIC_ORIGIN
from .render import (
    _layout,
    _team_label,
    _versioned_asset,
    game_card_path,
    game_name,
    sport_crumbs,
)
from .render_excitement import _nav_links, letter_grade
from .share_card import FEATURE_CARD_ASSETS, feature_card_head_html, share_card_controls

_EASTERN = ZoneInfo("America/New_York")
_SPORTS = {"cfb": "College football", "cbb": "Men’s basketball"}
_PROVIDERS = {"cfb": "CollegeFootballData", "cbb": "CollegeBasketballData"}
_LIMIT = 20
_SCALE_LINK = '<a href="/excitement/grades">Letter grade scale</a>'
_METHOD = "https://github.com/arkar16/sportsrank/blob/main/docs/plans/2026-game-excitement-scoring-v1.md"

_STYLES = """<style>
.hvr-summary{display:grid;grid-template-columns:repeat(auto-fit,minmax(16rem,1fr));gap:.85rem;margin:1rem 0 1.25rem}
.hvr-card{border:1px solid var(--rule,#d7d2c8);border-radius:6px;padding:.85rem 1rem;background:var(--surface,rgba(127,127,127,.04))}
.hvr-card-kicker{margin:0 0 .25rem;font-size:.78rem;letter-spacing:.04em;text-transform:uppercase;color:var(--muted,#666)}
.hvr-card-title{margin:0 0 .35rem;font-size:1.05rem;line-height:1.3}
.hvr-card-stat{margin:0 0 .35rem;font-size:1.35rem;font-weight:700;font-variant-numeric:tabular-nums}
.hvr-card-meta{margin:0;font-size:.88rem;color:var(--muted,#666)}
.hvr-gap-down{color:var(--fall,#b42318);font-weight:700;font-variant-numeric:tabular-nums}
.hvr-gap-up{color:var(--rise,#0f6b3e);font-weight:700;font-variant-numeric:tabular-nums}
.hvr-controls{display:flex;flex-wrap:wrap;gap:.65rem 1rem;align-items:end;margin:.9rem 0 1rem;padding:.75rem .9rem;border:1px solid var(--rule,#d7d2c8);border-radius:6px;background:var(--surface,rgba(127,127,127,.03))}
.hvr-controls label{display:flex;flex-direction:column;gap:.2rem;font-size:.85rem;font-weight:600;max-width:100%;min-width:0}
.hvr-controls select,.hvr-controls button{font:inherit;padding:.35rem .55rem;min-height:2.1rem;max-width:100%;box-sizing:border-box}
.hvr-note{padding:.65rem .85rem;border-left:3px solid var(--accent,#8c2d19);background:var(--surface,rgba(127,127,127,.05));margin:.85rem 0}
.hvr-badge{display:inline-block;font-size:.76rem;line-height:1.25;padding:.12rem .4rem;border:1px solid var(--rule,#d7d2c8);border-radius:999px;margin-right:.25rem;white-space:nowrap}
.hvr-badge-est{border-style:dashed}
.hvr-jump{display:flex;flex-wrap:wrap;gap:.5rem 1rem;margin:.6rem 0 1rem;font-size:.92rem}
.hvr-coverage{display:grid;grid-template-columns:repeat(auto-fit,minmax(11rem,1fr));gap:.6rem;margin:.75rem 0 1rem}
.hvr-cov-item{border:1px solid var(--rule,#d7d2c8);border-radius:6px;padding:.55rem .75rem}
.hvr-cov-item strong{display:block;font-size:1.15rem;font-variant-numeric:tabular-nums}
.hvr-cov-item span{font-size:.82rem;color:var(--muted,#666)}
.hvr-evidence-links{white-space:nowrap;font-size:.86rem}
</style>"""


@dataclass(frozen=True)
class _Coverage:
    paired_total: int = 0
    strict_verified: int = 0
    estimated_aev: int = 0
    baseline_bev: int = 0
    missing_score_side: int = 0
    upcoming_excluded: int = 0
    cancelled_excluded: int = 0


@dataclass(frozen=True)
class _Entry:
    sport: str
    year: int
    season_label: str
    week: int
    when: str
    away_school: str
    home_school: str
    away_slug: str
    home_slug: str
    away_score: int
    home_score: int
    bev: float
    aev: float
    bev_rounded: float
    aev_rounded: float
    gap_display: float
    gap_raw: float
    bev_basis: str
    aev_estimated: bool
    aev_evidence: str
    card_href: str
    excitement_href: str
    game_label: str
    game_id: int


def _season_label(sport: str, year: int, raw_label: str | None) -> str:
    if raw_label:
        return str(raw_label)
    return str(year) if sport == "cfb" else f"{year - 1}–{str(year)[-2:]}"


def _when_label(row: sqlite3.Row) -> str:
    if row["sport_slug"] == "cfb":
        wk = int(row["week"]) if row["week"] is not None else 0
        if row["postseason"] and row["game_name"]:
            return f"Wk {wk} · {row['game_name']}" if wk else str(row["game_name"])
        return f"Week {wk}" if wk else (row["game_date"] or "")
    if row["start_utc"]:
        try:
            return datetime.fromisoformat(row["start_utc"]).astimezone(_EASTERN).date().isoformat()
        except ValueError:
            pass
    return (row["game_date"] or "")[:10]


def _excitement_href(sport: str, year: int, anchor: str | None) -> str:
    base = f"/cfb/{year}/excitement" if sport == "cfb" else f"/cbb/seasons/{year}/excitement"
    return f"{base}#{anchor}" if anchor else base


def _entry_from_row(row: sqlite3.Row) -> _Entry:
    sport = str(row["sport_slug"])
    year = int(row["year"])
    bev = float(row["bev"])
    aev = float(row["aev"])
    bev_r = round(bev, 1)
    aev_r = round(aev, 1)
    gap_display = round(aev_r - bev_r, 1)
    gap_raw = aev - bev
    card_href = game_card_path(row, sport, year)
    anchor = row["excitement_anchor"] or ""
    exc_href = _excitement_href(sport, year, anchor)
    gname = game_name(row)
    return _Entry(
        sport=sport,
        year=year,
        season_label=_season_label(sport, year, row["season_label"]),
        week=int(row["week"]) if row["week"] is not None else 0,
        when=_when_label(row),
        away_school=str(row["away_school"]),
        home_school=str(row["home_school"]),
        away_slug=str(row["away_slug"] or ""),
        home_slug=str(row["home_slug"] or ""),
        away_score=int(row["away_score"]),
        home_score=int(row["home_score"]),
        bev=bev,
        aev=aev,
        bev_rounded=bev_r,
        aev_rounded=aev_r,
        gap_display=gap_display,
        gap_raw=gap_raw,
        bev_basis=str(row["bev_basis"] or "").strip(),
        aev_estimated=bool(row["aev_estimated"]),
        aev_evidence=str(row["aev_evidence"] or "").strip(),
        card_href=card_href,
        excitement_href=exc_href,
        game_label=gname,
        game_id=int(row["game_id"]),
    )


def _season_filter_sql(
    scope: str,
    season_mode: str,
    selected_year: int | None,
) -> tuple[str, list[object]]:
    clauses: list[str] = []
    params: list[object] = []
    if scope:
        clauses.append("s.slug = ?")
        params.append(scope)
    else:
        clauses.append("s.slug IN ('cfb', 'cbb')")
    if season_mode == "current":
        clauses.append("sn.year = s.current_season")
    elif season_mode == "year" and selected_year is not None:
        clauses.append("sn.year = ?")
        params.append(selected_year)
    return " AND ".join(clauses), params


def _load_coverage(
    con: sqlite3.Connection,
    where_sql: str,
    params: list[object],
) -> _Coverage:
    row = con.execute(
        f"""
        SELECT
            SUM(CASE WHEN g.status != 'cancelled' AND g.home_score IS NOT NULL AND g.away_score IS NOT NULL
                      AND g.bev IS NOT NULL AND g.aev IS NOT NULL THEN 1 ELSE 0 END) AS paired_total,
            SUM(CASE WHEN g.status != 'cancelled' AND g.home_score IS NOT NULL AND g.away_score IS NOT NULL
                      AND g.bev IS NOT NULL AND g.aev IS NOT NULL
                      AND COALESCE(g.aev_estimated, 0) = 0
                      AND COALESCE(TRIM(g.bev_basis), '') = '' THEN 1 ELSE 0 END) AS strict_verified,
            SUM(CASE WHEN g.status != 'cancelled' AND g.home_score IS NOT NULL AND g.away_score IS NOT NULL
                      AND g.bev IS NOT NULL AND g.aev IS NOT NULL
                      AND COALESCE(g.aev_estimated, 0) != 0 THEN 1 ELSE 0 END) AS estimated_aev,
            SUM(CASE WHEN g.status != 'cancelled' AND g.home_score IS NOT NULL AND g.away_score IS NOT NULL
                      AND g.bev IS NOT NULL AND g.aev IS NOT NULL
                      AND COALESCE(TRIM(g.bev_basis), '') != '' THEN 1 ELSE 0 END) AS baseline_bev,
            SUM(CASE WHEN g.status != 'cancelled' AND g.home_score IS NOT NULL AND g.away_score IS NOT NULL
                      AND (g.bev IS NULL OR g.aev IS NULL) THEN 1 ELSE 0 END) AS missing_score_side,
            SUM(CASE WHEN g.status != 'cancelled' AND (g.home_score IS NULL OR g.away_score IS NULL)
                      THEN 1 ELSE 0 END) AS upcoming_excluded,
            SUM(CASE WHEN g.status = 'cancelled' THEN 1 ELSE 0 END) AS cancelled_excluded
        FROM games g
        JOIN seasons sn ON sn.season_id = g.season_id
        JOIN sports s ON s.sport_id = sn.sport_id
        WHERE {where_sql}
        """,
        params,
    ).fetchone()
    if row is None:
        return _Coverage()
    return _Coverage(
        paired_total=int(row["paired_total"] or 0),
        strict_verified=int(row["strict_verified"] or 0),
        estimated_aev=int(row["estimated_aev"] or 0),
        baseline_bev=int(row["baseline_bev"] or 0),
        missing_score_side=int(row["missing_score_side"] or 0),
        upcoming_excluded=int(row["upcoming_excluded"] or 0),
        cancelled_excluded=int(row["cancelled_excluded"] or 0),
    )


def _query_extremes(
    con: sqlite3.Connection,
    where_sql: str,
    params: list[object],
    *,
    strict_only: bool,
    limit: int = _LIMIT,
) -> tuple[list[_Entry], list[_Entry]]:
    """Fetch biggest disappointments (AEV < BEV) and unexpected classics (AEV > BEV)."""
    extra = ""
    if strict_only:
        extra = " AND COALESCE(g.aev_estimated, 0) = 0 AND COALESCE(TRIM(g.bev_basis), '') = ''"
    base_where = (
        f"{where_sql} AND g.status != 'cancelled' "
        "AND g.home_score IS NOT NULL AND g.away_score IS NOT NULL "
        f"AND g.bev IS NOT NULL AND g.aev IS NOT NULL{extra}"
    )
    select_cols = """
        SELECT g.game_id, g.archive_game_id, g.week, g.away_school, g.home_school,
               g.away_score, g.home_score, g.bev, g.bev_basis, g.aev, g.aev_estimated,
               g.aev_evidence, g.excitement_anchor, g.pick_path, g.home_handicap,
               g.start_utc, g.game_date, g.postseason, g.game_name,
               s.slug AS sport_slug, sn.year, sn.label AS season_label,
               pa.slug AS away_slug, ph.slug AS home_slug
        FROM games g
        JOIN seasons sn ON sn.season_id = g.season_id
        JOIN sports s ON s.sport_id = sn.sport_id
        LEFT JOIN programs pa ON pa.program_id = g.away_program_id
        LEFT JOIN programs ph ON ph.program_id = g.home_program_id
    """
    # Over-fetch slightly before deterministic tie-break on printed 1-decimal gap so displayed
    # Gap == displayed AEV - displayed BEV matches the exact table order.
    fetch_n = limit * 3
    dis_rows = con.execute(
        f"{select_cols} WHERE {base_where} AND (g.aev - g.bev) < 0 "
        "ORDER BY (g.aev - g.bev) ASC, g.bev DESC, sn.year DESC, g.game_id ASC LIMIT ?",
        [*params, fetch_n],
    ).fetchall()
    cls_rows = con.execute(
        f"{select_cols} WHERE {base_where} AND (g.aev - g.bev) > 0 "
        "ORDER BY (g.aev - g.bev) DESC, g.aev DESC, sn.year DESC, g.game_id ASC LIMIT ?",
        [*params, fetch_n],
    ).fetchall()

    disappointments = heapq.nsmallest(
        limit,
        (_entry_from_row(r) for r in dis_rows),
        key=lambda e: (e.gap_display, e.gap_raw, -e.bev, -e.year, e.away_school, e.home_school, e.game_id),
    )
    classics = heapq.nsmallest(
        limit,
        (_entry_from_row(r) for r in cls_rows),
        key=lambda e: (-e.gap_display, -e.gap_raw, -e.aev, -e.year, e.away_school, e.home_school, e.game_id),
    )
    disappointments = [e for e in disappointments if e.gap_display < 0]
    classics = [e for e in classics if e.gap_display > 0]
    return disappointments, classics


def _available_years(con: sqlite3.Connection, scope: str) -> list[tuple[int, str, bool]]:
    clause = "s.slug = ?" if scope else "s.slug IN ('cfb', 'cbb')"
    params: list[object] = [scope] if scope else []
    rows = con.execute(
        f"""
        SELECT sn.year,
               MAX(sn.label) AS label,
               MIN(sn.is_final) AS all_final
        FROM seasons sn
        JOIN sports s ON s.sport_id = sn.sport_id
        WHERE {clause} AND sn.has_excitement = 1
        GROUP BY sn.year
        ORDER BY sn.year DESC
        """,
        params,
    ).fetchall()
    out: list[tuple[int, str, bool]] = []
    for r in rows:
        yr = int(r["year"])
        lbl = str(r["label"]) if scope and r["label"] else str(yr)
        out.append((yr, lbl, bool(r["all_final"])))
    return out


def _evidence_badges(entry: _Entry) -> str:
    badges: list[str] = []
    if entry.aev_estimated:
        label = entry.aev_evidence or "Estimated drama"
        badges.append(f'<span class="hvr-badge hvr-badge-est" title="AEV estimated without full play-by-play">{escape(label)}</span>')
    else:
        label = entry.aev_evidence or "Play-by-play"
        badges.append(f'<span class="hvr-badge">{escape(label)}</span>')
    if entry.bev_basis:
        badges.append(
            f'<span class="hvr-badge hvr-badge-est" title="Pregame rating unavailable before kickoff/tipoff">'
            f"{escape(entry.bev_basis)}</span>"
        )
    return "".join(badges)


def _game_links_html(entry: _Entry) -> str:
    links: list[str] = []
    if entry.card_href:
        links.append(f'<a href="{escape(entry.card_href)}">Game card</a>')
    if entry.excitement_href:
        links.append(f'<a href="{escape(entry.excitement_href)}">Excitement log</a>')
    return " · ".join(links) if links else "&mdash;"


def _matchup_cell(entry: _Entry) -> str:
    away_href = f"/{entry.sport}/teams/{entry.away_slug}/{entry.year}" if entry.away_slug else ""
    home_href = f"/{entry.sport}/teams/{entry.home_slug}/{entry.year}" if entry.home_slug else ""
    away_html = _team_label(entry.away_school, away_href, None)
    home_html = _team_label(entry.home_school, home_href, None)
    primary = entry.card_href or entry.excitement_href
    score_html = f'<a href="{escape(primary)}">{entry.away_score}&ndash;{entry.home_score}</a>' if primary else f"{entry.away_score}&ndash;{entry.home_score}"
    return f"{away_html} vs. {home_html}", score_html


def _render_table(
    entries: list[_Entry],
    *,
    scope: str,
    show_season: bool,
    kind: str,
) -> str:
    if not entries:
        return (
            "<p>No completed games in this filter had a negative gap between drama and pregame appeal.</p>"
            if kind == "disappointments"
            else "<p>No completed games in this filter outperformed their pregame appeal.</p>"
        )
    gap_cls = "hvr-gap-down" if kind == "disappointments" else "hvr-gap-up"
    tr_html: list[str] = []
    prev_gap: float | None = None
    rank = 0
    for idx, entry in enumerate(entries, 1):
        if entry.gap_display != prev_gap:
            rank = idx
            prev_gap = entry.gap_display
        matchup_html, score_html = _matchup_cell(entry)
        bev_grade = letter_grade(entry.sport, "BEV", f"{entry.bev_rounded:.1f}")
        aev_grade = letter_grade(entry.sport, "AEV", f"{entry.aev_rounded:.1f}")
        gap_txt = f"{entry.gap_display:+.1f}".replace("-", "−")
        sport_cell = "" if scope else f"<td>{'CFB' if entry.sport == 'cfb' else 'MBB'}</td>"
        season_cell = f"<td>{escape(entry.season_label)}</td>" if show_season else ""
        tr_html.append(
            f'<tr><td class="num">{rank}</td>'
            f'<th scope="row">{matchup_html}</th>'
            f"{sport_cell}{season_cell}"
            f"<td>{escape(entry.when)}</td>"
            f'<td class="num">{score_html}</td>'
            f'<td class="num">{entry.bev_rounded:.1f} ({bev_grade})</td>'
            f'<td class="num">{entry.aev_rounded:.1f} ({aev_grade})</td>'
            f'<td class="num {gap_cls}">{gap_txt}</td>'
            f'<td>{_evidence_badges(entry)}<span class="hvr-evidence-links">{_game_links_html(entry)}</span></td></tr>'
        )
    headers = (
        ["Rank", "Matchup"]
        + ([] if scope else ["Sport"])
        + (["Season"] if show_season else [])
        + ["Date / week", "Final", "Pregame BEV", "Actual AEV", "Gap (AEV − BEV)", "Evidence"]
    )
    head_html = "".join(f'<th scope="col">{escape(h)}</th>' for h in headers)
    aria = "Biggest disappointments" if kind == "disappointments" else "Unexpected classics"
    return (
        f'<div class="table-scroll" role="region" aria-label="{aria}" tabindex="0">'
        f"<table><thead><tr>{head_html}</tr></thead><tbody>{''.join(tr_html)}</tbody></table></div>"
    )


def _summary_card(kicker: str, entry: _Entry | None, *, positive: bool) -> str:
    if entry is None:
        return (
            f'<article class="hvr-card"><p class="hvr-card-kicker">{escape(kicker)}</p>'
            "<p class=\"hvr-card-meta\">No qualifying game in this filter.</p></article>"
        )
    gap_txt = f"{entry.gap_display:+.1f}".replace("-", "−")
    gap_cls = "hvr-gap-up" if positive else "hvr-gap-down"
    bev_grade = letter_grade(entry.sport, "BEV", f"{entry.bev_rounded:.1f}")
    aev_grade = letter_grade(entry.sport, "AEV", f"{entry.aev_rounded:.1f}")
    href = entry.card_href or entry.excitement_href
    matchup = f"{entry.away_school} {entry.away_score}–{entry.home_score} {entry.home_school}"
    title_html = f'<a href="{escape(href)}">{escape(matchup)}</a>' if href else escape(matchup)
    sport_tag = "CFB" if entry.sport == "cfb" else "MBB"
    return (
        f'<article class="hvr-card">'
        f'<p class="hvr-card-kicker">{escape(kicker)}</p>'
        f'<h2 class="hvr-card-title">{title_html}</h2>'
        f'<p class="hvr-card-stat {gap_cls}">{gap_txt} pts</p>'
        f'<p class="hvr-card-meta">BEV {entry.bev_rounded:.1f} ({bev_grade}) → '
        f'AEV {entry.aev_rounded:.1f} ({aev_grade}) · {sport_tag} · {escape(entry.season_label)} · {escape(entry.when)}</p>'
        "</article>"
    )


def _page_url(scope: str, *, season_param: str = "", evidence: str = "verified") -> str:
    base = f"/{scope}/excitement/hype-vs-reality" if scope else "/excitement/hype-vs-reality"
    params: dict[str, str] = {}
    if season_param and season_param != "current":
        params["season"] = season_param
    if evidence == "all":
        params["evidence"] = "all"
    return f"{base}?{urlencode(params)}" if params else base


def render_hype_vs_reality(
    con: sqlite3.Connection,
    scope: str = "",
    query: Mapping[str, str] | None = None,
) -> tuple[str | None, bool]:
    """Render /excitement/hype-vs-reality or /{cfb,cbb}/excitement/hype-vs-reality."""
    if scope not in ("", "cfb", "cbb"):
        return None, False

    sports_rows = con.execute(
        "SELECT sport_id, slug, current_season FROM sports WHERE slug IN ('cfb', 'cbb') ORDER BY sport_id"
    ).fetchall()
    available_sports = {str(r["slug"]): int(r["current_season"]) for r in sports_rows}
    if not available_sports:
        return None, False
    if scope and scope not in available_sports:
        return None, False

    years_list = _available_years(con, scope)
    valid_years = {yr: (lbl, is_final) for yr, lbl, is_final in years_list}

    q = query or {}
    raw_season = str(q.get("season", "") or "").strip().lower()
    season_mode = "current"
    selected_year: int | None = None
    season_param = "current"
    is_final_page = False

    if raw_season == "all":
        season_mode = "all"
        season_param = "all"
    elif raw_season.isdigit() and int(raw_season) in valid_years:
        season_mode = "year"
        selected_year = int(raw_season)
        season_param = str(selected_year)
        is_final_page = valid_years[selected_year][1]

    raw_evidence = str(q.get("evidence", "") or "").strip().lower()
    requested_strict = raw_evidence != "all"

    where_sql, params = _season_filter_sql(scope, season_mode, selected_year)
    coverage = _load_coverage(con, where_sql, params)

    # Graceful fallback for older seasons that have only estimated AEV or baseline BEV.
    fell_back_to_all = False
    effective_strict = requested_strict
    if requested_strict and coverage.strict_verified == 0 and coverage.paired_total > 0:
        effective_strict = False
        fell_back_to_all = True

    disappointments, classics = _query_extremes(
        con, where_sql, params, strict_only=effective_strict, limit=_LIMIT
    )

    available_scopes = [""] + [s for s in ("cfb", "cbb") if s in available_sports]
    if len(available_sports) == 1:
        available_scopes = list(available_sports.keys())

    def _leader_url(sc: str, key: str) -> str:
        prefix = f"/{sc}" if sc else ""
        if key == "HVR":
            return _page_url(sc, season_param=season_param, evidence="verified" if requested_strict else "all")
        return f"{prefix}/excitement/{key.lower()}"

    metric_links = _nav_links(
        [
            ("BEV", "BEV", _leader_url(scope, "BEV")),
            ("AEV", "AEV", _leader_url(scope, "AEV")),
            ("HVR", "Hype vs. Reality", _leader_url(scope, "HVR")),
        ],
        "HVR",
    )
    scope_links = _nav_links(
        [
            (k, _SPORTS.get(k, "All sports"), _page_url(k, season_param=season_param, evidence="verified" if requested_strict else "all"))
            for k in available_scopes
        ],
        scope,
    )

    sport_name = _SPORTS.get(scope, "All sports")
    if season_mode == "current":
        if scope:
            yr = available_sports[scope]
            season_desc = valid_years[yr][0] if yr in valid_years else str(yr)
        else:
            season_desc = "Current seasons"
    elif season_mode == "all":
        season_desc = "All seasons"
    else:
        season_desc = valid_years[selected_year][0] if selected_year in valid_years else str(selected_year)

    base_action = f"/{scope}/excitement/hype-vs-reality" if scope else "/excitement/hype-vs-reality"
    season_options = [
        f'<option value="current"{" selected" if season_mode == "current" else ""}>Current season{"s" if not scope else ""}</option>',
        f'<option value="all"{" selected" if season_mode == "all" else ""}>All seasons</option>',
    ]
    for yr, lbl, _ in years_list:
        sel = " selected" if season_mode == "year" and selected_year == yr else ""
        season_options.append(f'<option value="{yr}"{sel}>{escape(lbl)}</option>')

    ev_options = [
        f'<option value="verified"{" selected" if requested_strict else ""}>Play-by-play &amp; full pregame ratings</option>',
        f'<option value="all"{" selected" if not requested_strict else ""}>Include estimated drama &amp; baseline BEV</option>',
    ]

    filter_form = (
        f'<form class="hvr-controls" method="get" action="{escape(base_action)}" aria-label="Filter Hype vs. Reality">'
        f'<label>Season<select name="season">{"".join(season_options)}</select></label>'
        f'<label>Data scope<select name="evidence">{"".join(ev_options)}</select></label>'
        '<button type="submit">Apply filter</button>'
        "</form>"
    )

    fallback_note = ""
    if fell_back_to_all:
        fallback_note = (
            '<p class="hvr-note">No games in this season have both play-by-play drama and a full pregame rating, '
            "so estimated drama and pregame-baseline games are shown below and tagged in the Evidence column.</p>"
        )
    elif not effective_strict:
        fallback_note = (
            '<p class="hvr-note">Showing all completed games with both BEV and AEV, including games whose drama '
            "was estimated from quarter, halftime or final scores or whose BEV used a pregame baseline. "
            "Each row’s Evidence column identifies those inputs.</p>"
        )

    shown_pool = coverage.strict_verified if effective_strict else coverage.paired_total
    show_season_col = season_mode == "all" or not scope
    cards_html = (
        '<div class="hvr-summary">'
        + _summary_card("Biggest disappointment", disappointments[0] if disappointments else None, positive=False)
        + _summary_card("Unexpected classic", classics[0] if classics else None, positive=True)
        + "</div>"
    )

    cov_items = [
        (f"{shown_pool:,}", "Games ranked in this view"),
        (f"{coverage.strict_verified:,}", "Play-by-play + full pregame BEV"),
        (f"{coverage.estimated_aev:,}", "Estimated AEV (quarter, half or final)"),
        (f"{coverage.baseline_bev:,}", "Pregame baseline BEV"),
    ]
    if coverage.missing_score_side:
        cov_items.append((f"{coverage.missing_score_side:,}", "Completed games missing BEV or AEV"))
    if coverage.upcoming_excluded:
        cov_items.append((f"{coverage.upcoming_excluded:,}", "Scheduled games excluded (not final)"))
    if coverage.cancelled_excluded:
        cov_items.append((f"{coverage.cancelled_excluded:,}", "Cancelled games excluded"))
    coverage_grid = (
        '<div class="hvr-coverage">'
        + "".join(
            f'<div class="hvr-cov-item"><strong>{val}</strong><span>{escape(lbl)}</span></div>'
            for val, lbl in cov_items
        )
        + "</div>"
    )

    canonical_path = _page_url(scope, season_param=season_param, evidence="verified" if requested_strict else "all")
    share_rows: list[tuple[str, str, str]] = []
    if disappointments:
        d0 = disappointments[0]
        share_rows.append((
            "Biggest dud",
            f"{d0.away_school} {d0.away_score}–{d0.home_score} {d0.home_school} ({d0.gap_display:+.1f})".replace("-", "−"),
            "fall",
        ))
    if classics:
        c0 = classics[0]
        share_rows.append((
            "Surprise classic",
            f"{c0.away_school} {c0.away_score}–{c0.home_score} {c0.home_school} ({c0.gap_display:+.1f})",
            "rise",
        ))
    share_rows.append(("Pool", f"{shown_pool:,} completed games", ""))
    headline = (
        f"Gap {disappointments[0].gap_display:+.1f} to {classics[0].gap_display:+.1f}".replace("-", "−")
        if disappointments and classics
        else f"{shown_pool:,} games compared"
    )
    share_html = share_card_controls(
        "hype-vs-reality-card",
        filename=f"sportsrank-{scope or 'all'}-hype-vs-reality.png",
        canonical_url=PUBLIC_ORIGIN + canonical_path,
        eyebrow=f"{sport_name} · {season_desc}",
        title="Hype vs. Reality",
        headline=headline,
        subtitle="Pregame appeal (BEV) compared against actual game drama (AEV).",
        rows=share_rows,
    )

    sources = " and ".join(
        _PROVIDERS[s] for s in ("cfb", "cbb") if s in available_sports and (not scope or s == scope)
    )
    body = (
        _STYLES
        + share_html
        + "<h1>Hype vs. Reality</h1>"
        + f'<p class="edition">{escape(sport_name)} · {escape(season_desc)}</p>'
        + f'<nav aria-label="Excitement score">{metric_links}</nav>'
        + f'<nav aria-label="Sport">{scope_links}</nav>'
        + "<p>Compare pregame appeal (BEV) with how the game actually unfolded (AEV). "
        "A negative gap marks a hyped matchup that fizzled; a positive gap marks an overlooked matchup that turned into a thriller. "
        f"BEV uses only information available before kickoff or tipoff. {_SCALE_LINK}.</p>"
        + filter_form
        + fallback_note
        + '<nav class="hvr-jump" aria-label="On this page">'
        '<a href="#disappointments">Biggest disappointments</a>'
        '<a href="#classics">Unexpected classics</a>'
        '<a href="#coverage">Data coverage</a>'
        "</nav>"
        + cards_html
        + '<section id="disappointments" aria-labelledby="disappointments-h">'
        + '<h2 id="disappointments-h">Biggest disappointments</h2>'
        + "<p>Completed games whose actual drama (AEV) fell farthest below their pregame hype (BEV).</p>"
        + _render_table(disappointments, scope=scope, show_season=show_season_col, kind="disappointments")
        + "</section>"
        + '<section id="classics" aria-labelledby="classics-h">'
        + '<h2 id="classics-h">Unexpected classics</h2>'
        + "<p>Completed games whose actual drama (AEV) cleared their pregame appeal (BEV) by the widest margin.</p>"
        + _render_table(classics, scope=scope, show_season=show_season_col, kind="classics")
        + "</section>"
        + '<section id="coverage" aria-labelledby="coverage-h">'
        + '<h2 id="coverage-h">Data coverage &amp; pregame boundaries</h2>'
        + coverage_grid
        + "<p>Every game listed here is a completed final with both a pregame BEV and a postgame AEV. "
        "Scheduled and cancelled games are excluded, and BEV never reads postgame scores or ratings. "
        "By default, rankings use games with verified play-by-play AEV and full pregame CORS ratings; "
        "switch Data scope to inspect games with estimated AEV or pregame baselines. "
        f'Game data from {sources}. <a href="{_METHOD}">Scoring method</a>.</p>'
        + "</section>"
    )

    scope_words = {
        "cfb": "college football",
        "cbb": "men’s college basketball",
    }.get(scope, "college football and men’s basketball")
    desc = (
        f"Hype vs. Reality in {scope_words} ({season_desc}): the biggest disappointments and unexpected classics "
        "comparing pregame appeal (BEV) against actual game drama (AEV)."
    )
    crumbs = (
        sport_crumbs(scope, (f"/{scope}/excitement/hype-vs-reality", "Hype vs. Reality"))
        if scope
        else [("/", "SportsRank"), ("/excitement/bev", "Excitement"), ("/excitement/hype-vs-reality", "Hype vs. Reality")]
    )
    head = (feature_card_head_html(con),)
    html = _layout(
        con,
        f"Hype vs. Reality · {sport_name} | SportsRank",
        body,
        active="excitement",
        body_class="archive-content",
        sport_slug=scope or "cfb",
        canonical_path=canonical_path,
        description=desc,
        breadcrumbs=crumbs,
        extra_head=head,
    )
    return html, is_final_page
