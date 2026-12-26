"""Dynamic server-side HTML renderer for excitement guides, leaderboards, grades, and pick cards."""

from __future__ import annotations

from bisect import bisect_right
from decimal import Decimal
from functools import lru_cache
from html import escape, unescape
import json
import re
import sqlite3
from zoneinfo import ZoneInfo
from datetime import datetime
from urllib.parse import urlencode

from .forecast_cards import archived_card_result, stored_pick
from .legacy import PUBLIC_ORIGIN
from .ranking_movement import delta_cors
from .spread_bands import band_for, release_bands
from .render import (THEME_TOGGLE, _fmt_pct, _layout, _mark_img, _season_team_directory, _team_label,
                     _versioned_asset, clip_description, game_name, json_ld_script, mark_src, render_masthead,
                     share_actions, sport_crumbs)

_EASTERN = ZoneInfo("America/New_York")
_SCRIPT = "/cfb/assets/spread-card.js?v=8"
_METHOD = "https://github.com/arkar16/sportsrank/blob/main/docs/plans/2026-game-excitement-scoring-v1.md"
_SCALE_LINK = '<a href="/excitement/grades">Letter grade scale</a>'

_SPORTS = {"cfb": "College football", "cbb": "Men’s basketball"}
_PROVIDERS = {"cfb": "CollegeFootballData", "cbb": "CollegeBasketballData"}
_METRICS = ("AEV", "BEV")

LETTERS = ("F", "D-", "D", "D+", "C-", "C", "C+", "B-", "B", "B+", "A-", "A", "A+")
# Exact frozen lower bounds matching excitement_grades.MINIMUMS.
MINIMUMS = {
    ("cfb", "BEV"): (17.8, 21.4, 24.8, 31.6, 37.9, 45.6, 50.0, 56.3, 64.8, 70.7, 78.3, 89.6),
    ("cfb", "AEV"): (18.3, 22.1, 25.5, 32.2, 38.5, 48.0, 54.7, 61.0, 67.2, 70.5, 74.1, 79.8),
    ("cbb", "BEV"): (1.6, 2.7, 4.1, 8.4, 14.3, 25.0, 32.1, 37.9, 41.4, 46.9, 58.6, 78.7),
    ("cbb", "AEV"): (10.8, 14.4, 17.9, 24.5, 31.3, 41.7, 48.0, 53.9, 59.7, 62.7, 66.5, 71.5),
}
_SCORE_RE = re.compile(r"(?P<number>100\.0|[0-9]{1,2}\.[0-9])(?P<star>\*?)(?: \([ABCDF][+-]?\))?(?:\s*·\s*(?P<basis>.+))?")


@lru_cache(maxsize=4096)
def letter_grade(sport: str, metric: str, displayed_value: str) -> str:
    value = float(displayed_value)
    if not 0.0 <= value <= 100.0:
        raise ValueError(f"Invalid {metric} score: {displayed_value!r}")
    return LETTERS[bisect_right(MINIMUMS[sport, metric], value)]


def graded_number(sport: str, metric: str, number: str) -> str:
    return f"{number} ({letter_grade(sport, metric, number.removesuffix('*'))})"


def format_bev_html(bev: float | None, basis: str, *, sport_slug: str) -> str:
    if bev is None:
        return "&mdash;"
    val = graded_number(sport_slug, "BEV", f"{bev:.1f}")
    return f'<span title="{escape(basis)}">{val}</span>' if basis else val


def format_aev_html(aev: float | None, estimated: bool, evidence: str, *, sport_slug: str) -> str:
    if aev is None:
        return "&mdash;"
    val = graded_number(sport_slug, "AEV", f"{aev:.1f}")
    return f'<span title="{escape(evidence)}">{val}</span>' if evidence else val


def _clean_leader_href(raw_href: str, sport: str, year: int, anchor: str) -> str:
    if sport == "cfb":
        return f"/cfb/{year}/excitement#{anchor}"
    return f"/cbb/seasons/{year}/excitement#{anchor}"


def _nav_links(options: list[tuple[str, str, str]], active: str) -> str:
    return " · ".join(
        f'<strong aria-current="page">{escape(label)}</strong>'
        if key == active
        else f'<a href="{escape(url)}">{escape(label)}</a>'
        for key, label, url in options
    )


def render_excitement_grades(con: sqlite3.Connection) -> str:
    columns = [(sport, metric) for sport in ("cfb", "cbb") for metric in ("BEV", "AEV")]
    rows = []
    for i in reversed(range(len(LETTERS))):
        bounds = [
            f"{MINIMUMS[key][i - 1]:.1f}" if i else f"Below {MINIMUMS[key][0]:.1f}"
            for key in columns
        ]
        rows.append(
            f'<tr><th scope="row">{LETTERS[i]}</th>'
            + "".join(f'<td class="num">{bound}</td>' for bound in bounds)
            + "</tr>"
        )
    heads = "".join(f'<th scope="col">{_SPORTS[sport]} {metric}</th>' for sport, metric in columns)
    body = (
        "<h1>Excitement letter grades</h1>"
        "<p>A+ marks roughly the top 1% of the reference games for that sport and metric. BEV grades pregame appeal. "
        "AEV grades how the game unfolded.</p>"
        '<div class="table-scroll" tabindex="0"><table><caption>Minimum score for each grade</caption>'
        f'<thead><tr><th scope="col">Grade</th>{heads}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>'
        "<p>The cutoffs are fixed. They use ten football seasons (2014–2023) and ten men's basketball seasons "
        "(2014–15 through 2023–24). BEV uses games with pregame CORS ranks and spreads. AEV uses games "
        "with verified play-by-play. A score right on a cutoff earns that grade.</p>"
        '<p><a href="/excitement/bev">All-time BEV leaders</a> · <a href="/excitement/aev">All-time AEV leaders</a> · '
        '<a href="/excitement/hype-vs-reality">Hype vs. Reality</a></p>'
    )
    return _layout(
        con, "Excitement letter grades | SportsRank", body, active="excitement", body_class="archive-content",
        canonical_path="/excitement/grades",
        description=("The fixed score cutoffs behind SportsRank’s A+ to F letter grades for pregame appeal (BEV) "
                     "and game drama (AEV) in college football and men’s basketball."),
    )


def _top_leaders(games: list[dict], metric: str) -> list[dict]:
    field = metric.lower()
    ranked = sorted(
        games,
        key=lambda g: (
            -float(g[field]),
            int(g["year"]),
            str(g["when"]),
            str(g["away"]),
            str(g["home"]),
            str(g["sport"]),
            str(g["anchor"]),
        ),
    )
    if len(ranked) <= 10:
        return ranked
    cutoff = ranked[9][field]
    return ranked[:10] + [g for g in ranked[10:] if g[field] == cutoff]


def _game_day(g: sqlite3.Row) -> str:
    if g["start_utc"]:
        try:
            return datetime.fromisoformat(g["start_utc"]).astimezone(_EASTERN).date().isoformat()
        except ValueError:
            pass
    return g["game_date"] or ""


def render_excitement_leaders(con: sqlite3.Connection, scope: str, metric: str) -> str | None:
    """Render /excitement/{bev,aev}, /cfb/excitement/{bev,aev}, or /cbb/excitement/{bev,aev}."""
    metric = metric.upper()
    if metric not in _METRICS:
        return None

    rows = con.execute(
        "SELECT s.slug, el.count, el.games_json FROM excitement_leaders el "
        "JOIN sports s ON s.sport_id = el.sport_id WHERE el.metric = ?",
        (metric,),
    ).fetchall()
    by_sport = {r["slug"]: (int(r["count"]), json.loads(r["games_json"])) for r in rows}
    if scope and scope not in by_sport:
        return None
    if not by_sport:
        return None

    if scope:
        count, games = by_sport[scope]
    else:
        count = sum(c for c, _ in by_sport.values())
        games = _top_leaders([g for _, gs in by_sport.values() for g in gs], metric)

    available_scopes = [""] + [s for s in ("cfb", "cbb") if s in by_sport]
    if len(by_sport) == 1:
        available_scopes = list(by_sport.keys())

    def _url(sc: str, m: str) -> str:
        prefix = f"/{sc}" if sc else ""
        return f"{prefix}/excitement/{m.lower()}"

    sport_name = _SPORTS.get(scope, "All sports")
    full_name = "After Excitement Value" if metric == "AEV" else "Before Excitement Value"
    intro = (
        f"Game drama across {count:,} verified finals."
        if metric == "AEV"
        else f"Pregame appeal across {count:,} matchups, including scheduled games."
    )
    scope_links = _nav_links([(k, _SPORTS.get(k, "All sports"), _url(k, metric)) for k in available_scopes], scope)
    hvr_url = f"/{scope}/excitement/hype-vs-reality" if scope else "/excitement/hype-vs-reality"
    metric_links = _nav_links(
        [(m, m, _url(scope, m)) for m in _METRICS] + [("HVR", "Hype vs. Reality", hvr_url)],
        metric,
    )

    field = metric.lower()
    tr_html = []
    previous = None
    rank = 0
    for position, g in enumerate(games, 1):
        val = str(g[field])
        if val != previous:
            rank = position
            previous = val
        evidence = g.get("aev_basis", "") if metric == "AEV" else g.get("bev_basis", "")
        g_sport = g["sport"]
        yr = int(g["year"])
        season_lbl = str(yr) if g_sport == "cfb" else f"{yr - 1}–{str(yr)[-2:]}"
        sport_cell = "" if scope else f"<td>{'CFB' if g_sport == 'cfb' else 'MBB'}</td>"
        grade = letter_grade(g_sport, metric, val)
        href = _clean_leader_href("", g_sport, yr, g["anchor"])
        tr_html.append(
            f'<tr><td class="num">{rank}</td>'
            f'<td class="num"><strong>{escape(val)}</strong> ({grade})</td>'
            f'<th scope="row"><a href="{escape(href)}">{escape(g["away"])} vs. {escape(g["home"])}</a></th>'
            f"{sport_cell}<td>{season_lbl}</td><td>{escape(g['when'])}</td>"
            f'<td class="num">{escape(g.get("final") or "Pending")}</td>'
            f'<td>{escape(evidence)}</td></tr>'
        )

    headers = ["Rank", metric, "Matchup"] + ([] if scope else ["Sport"]) + ["Season", "Date / week", "Final", "Evidence"]
    table = (
        '<div class="table-scroll" tabindex="0"><table><thead><tr>'
        + "".join(f'<th scope="col">{h}</th>' for h in headers)
        + f'</tr></thead><tbody>{"".join(tr_html)}</tbody></table></div>'
        if tr_html
        else "<p>No qualifying games yet.</p>"
    )
    sources = " and ".join(_PROVIDERS[s] for s in ("cfb", "cbb") if s in by_sport and (not scope or s == scope))
    body = (
        f"<h1>All-time {metric} leaders</h1>"
        f'<p class="edition">{escape(sport_name)} · {escape(full_name)}</p>'
        f'<nav aria-label="Excitement score">{metric_links}</nav>'
        f'<nav aria-label="Sport">{scope_links}</nav>'
        f"<p>{intro} Scores run from 0 to 100. Equal scores share a rank, including ties at tenth. {_SCALE_LINK}.</p>"
        f"{table}"
        f"<p>Final scores follow the team order shown. Game data from {sources}.</p>"
    )
    scope_words = {"cfb": "college football", "cbb": "men’s college basketball"}.get(scope, "college football and men’s basketball")
    leader_text = (
        f"The highest-rated {scope_words} games by game drama (AEV) across {count:,} verified finals."
        if metric == "AEV"
        else f"The highest-rated {scope_words} matchups by pregame appeal (BEV) across {count:,} games."
    )
    return _layout(
        con,
        f"All-time {metric} leaders · {sport_name} | SportsRank",
        body,
        active="excitement",
        body_class="archive-content",
        sport_slug=scope or "cfb",
        canonical_path=_url(scope, metric),
        description=leader_text,
    )


def render_cfb_season_excitement(con: sqlite3.Connection, year: int) -> tuple[str | None, bool]:
    """Render /cfb/{year}/excitement for both pre-1897 (1869-1896) and ranked (1897-2026) seasons."""
    season = con.execute(
        "SELECT sn.*, s.sport_id FROM seasons sn JOIN sports s ON s.sport_id = sn.sport_id "
        "WHERE s.slug = 'cfb' AND sn.year = ?",
        (year,),
    ).fetchone()
    if season is None or not season["has_excitement"]:
        return None, False

    if not season["is_ranked"]:
        rows = con.execute(
            "SELECT *,excitement_anchor AS anchor,excitement_source_game AS source_game FROM games "
            "WHERE season_id=? ORDER BY game_id", (season["season_id"],),
        ).fetchall()
        if not rows:
            return None, False
        tr_html = []
        for r in rows:
            bev_html = format_bev_html(float(r["bev"]), r["bev_basis"], sport_slug="cfb")
            aev_html = format_aev_html(
                float(r["aev"]) if r["aev"] is not None else None,
                True,
                r["aev_evidence"],
                sport_slug="cfb",
            )
            tr_html.append(
                f'<tr id="{escape(r["anchor"])}" data-cfbd-game="{escape(r["source_game"])}">'
                f'<td>{escape(r["game_date"])}</td><td>{escape(r["away_school"])}</td>'
                f'<td>{escape(r["home_school"])}</td><td class="num">{bev_html}</td>'
                f'<td class="num">{r["away_score"]}–{r["home_score"]}</td><td class="num">{aev_html}</td></tr>'
            )
        body = (
            f"<h1>{year} football game excitement</h1>"
            "<p>BEV rates pregame appeal using the preceding CORS checkpoint. AEV estimates drama from the verified final "
            "when scoring history is unavailable. Scores run from 0 to 100. Game results and rosters come from CollegeFootballData.</p>"
            f'<p>{_SCALE_LINK}</p>'
            '<div class="table-scroll" tabindex="0"><table><thead><tr>'
            "<th>Date</th><th>Away</th><th>Home</th><th>BEV</th><th>Final (away–home)</th><th>AEV</th>"
            f'</tr></thead><tbody>{"".join(tr_html)}</tbody></table></div>'
        )
        return (
            _layout(
                con,
                f"{year} football game excitement | SportsRank",
                body,
                active="excitement",
                related_nav=[("/cfb", "Football seasons")],
                sport_slug="cfb",
                canonical_path=f"/cfb/{year}/excitement",
                description=(f"{year} college football game excitement: pregame appeal (BEV) and game drama (AEV) for "
                             f"{'1 game' if len(rows) == 1 else f'{len(rows):,} games'}, scored 0 to 100 with letter grades."),
                breadcrumbs=sport_crumbs("cfb", (f"/cfb/{year}/excitement", f"{year} game excitement")),
            ),
            True,
        )

    # Ranked season (1897-2026)
    games = con.execute(
        "SELECT * FROM games WHERE season_id = ? AND bev IS NOT NULL ORDER BY week ASC, game_id ASC",
        (season["season_id"],),
    ).fetchall()
    if not games:
        return None, False

    team_links, marks = _season_team_directory(con, season["season_id"])

    def _school_html(name: str) -> str:
        return _team_label(name, team_links.get(name), marks.get(name))

    pending = [g for g in games if g["home_score"] is None or g["away_score"] is None]
    completed = [g for g in games if g["home_score"] is not None and g["away_score"] is not None]
    pending.sort(key=lambda g: (-float(g["bev"]), int(g["week"]), g["home_school"], g["away_school"], int(g["neutral_site"])))
    completed.sort(
        key=lambda g: (
            -(float(g["aev"]) if g["aev"] is not None else -1.0),
            int(g["week"]),
            g["home_school"],
            g["away_school"],
            int(g["neutral_site"]),
        )
    )
    is_final = bool(season["is_final"])

    def _render_table(rows: list[sqlite3.Row], is_pending: bool) -> str:
        if not rows:
            return ""
        heading = (
            ("Games awaiting a verified final" if is_final else "Upcoming games by BEV")
            if is_pending
            else "Completed games by AEV"
        )
        tr_list = []
        for g in rows:
            wk = int(g["week"])
            wk_href = f"/cfb/{year}/w{wk}/{'spreads' if is_pending else 'results'}"
            bev_cell = format_bev_html(float(g["bev"]), g["bev_basis"], sport_slug="cfb")
            cells = (
                f'<td><a href="{wk_href}">{wk}</a></td>'
                f'<td>{_school_html(g["away_school"])}</td>'
                f'<td>{_school_html(g["home_school"])}</td>'
                f'<td class="num">{bev_cell}</td>'
            )
            if not is_pending:
                score_txt = f'{g["away_score"]}&ndash;{g["home_score"]}'
                if g["excitement_source_game"]:
                    score_txt = f'<span data-cfbd-game="{escape(g["excitement_source_game"])}">{score_txt}</span>'
                aev_cell = format_aev_html(
                    float(g["aev"]) if g["aev"] is not None else None,
                    bool(g["aev_estimated"]),
                    g["aev_evidence"],
                    sport_slug="cfb",
                )
                cells += f'<td class="num">{score_txt}</td><td class="num">{aev_cell}</td>'
            anchor = g["excitement_anchor"]
            tr_attr = f' id="{escape(anchor)}"' if anchor else ""
            tr_list.append(f"<tr{tr_attr}>{cells}</tr>")
        from .render import render_chunked_table

        headers = ["Week", "Away", "Home", "BEV"] + ([] if is_pending else ["Score (away–home)", "AEV"])
        cols = ("wk", "team-m", "team-m", "ev") + (() if is_pending else ("score", "ev"))
        thead_cells = "".join(f'<th scope="col">{h}</th>' for h in headers)
        table_html = render_chunked_table(
            [("", tr_list)],
            thead_cells,
            cols,
            row_h_desk="2.0rem",
            row_h_mob="2.5rem",
        )
        return f"<h2>{heading}</h2>{table_html}"

    body = (
        f"<h1>{year} game excitement</h1>"
        "<p>Before Excitement Value (BEV) rates a matchup from its pregame CORS ranks and predicted margin. "
        "After Excitement Value (AEV) rates how long the score stayed close, lead changes, comebacks and overtime. "
        f"Both run from 0 to 100. Game data comes from CollegeFootballData. {_SCALE_LINK} · "
        f'<a href="/cfb/excitement/hype-vs-reality?season={year}">Hype vs. Reality</a>.</p>'
        "<p>A pregame baseline uses only information available before kickoff.</p>"
        + _render_table(pending, True)
        + _render_table(completed, False)
        + "<p>BEV keeps the pregame ranks and spread from the CORS edition that first scored the matchup. "
        f'A missing team rating uses a pregame baseline. These scores use no market bonus. '
        f'<a href="{_METHOD}">Scoring method</a></p>'
    )
    return (
        _layout(
            con,
            f"{year} game excitement · CORS | SportsRank",
            body,
            active="excitement",
            related_nav=[(f"/cfb/{year}", f"{year} college football")],
            sport_slug="cfb",
            canonical_path=f"/cfb/{year}/excitement",
            description=_season_excitement_description(f"{year} college football", len(pending), len(completed)),
            breadcrumbs=sport_crumbs(
                "cfb", (f"/cfb/{year}", f"{year} season"), (f"/cfb/{year}/excitement", "Game excitement")
            ),
        ),
        is_final,
    )


def render_cbb_season_excitement(con: sqlite3.Connection, year: int) -> tuple[str | None, bool]:
    """Render /cbb/seasons/{year}/excitement dynamically from normalized SQLite games."""
    season = con.execute(
        "SELECT sn.*, s.sport_id FROM seasons sn JOIN sports s ON s.sport_id = sn.sport_id "
        "WHERE s.slug = 'cbb' AND sn.year = ?",
        (year,),
    ).fetchone()
    if season is None or not season["has_excitement"]:
        return None, False

    games = con.execute(
        "SELECT * FROM games WHERE season_id = ? AND bev IS NOT NULL ORDER BY week ASC, game_id ASC",
        (season["season_id"],),
    ).fetchall()
    if not games:
        return None, False

    team_links, marks = _season_team_directory(con, season["season_id"])

    def _school_html(name: str) -> str:
        return _team_label(name, team_links.get(name), marks.get(name))

    cancelled = [g for g in games if g["status"] == "cancelled"]
    pending = [g for g in games if g["status"] != "cancelled" and (g["home_score"] is None or g["away_score"] is None)]
    completed = [g for g in games if g["home_score"] is not None and g["away_score"] is not None]
    pending.sort(key=lambda g: (-float(g["bev"]), _game_day(g), g["away_school"], g["home_school"]))
    completed.sort(
        key=lambda g: (
            -(float(g["aev"]) if g["aev"] is not None else -1.0),
            -float(g["bev"]),
            _game_day(g),
            g["away_school"],
            g["home_school"],
        )
    )
    is_final = bool(season["is_final"])

    from .render import latest_week
    official_week = latest_week(con, season["season_id"])

    def _render_table(rows: list[sqlite3.Row], heading: str, *, show_result: bool = False) -> str:
        if not rows:
            return ""
        tr_list = []
        for g in rows:
            wk = int(g["week"])
            if not season["is_final"]:
                wk = min(wk, official_week)
            cp_lbl = "Preseason" if wk == 0 else f"Week {wk}"
            wk_link = f'<a href="/cbb/seasons/{year}/weeks/{wk}">{cp_lbl}</a>'
            bev_cell = format_bev_html(float(g["bev"]), g["bev_basis"], sport_slug="cbb")
            cells = (
                f"<td>{escape(_game_day(g))}</td>"
                f"<td>{wk_link}</td>"
                f"<td>{_school_html(g['away_school'])}</td>"
                f"<td>{_school_html(g['home_school'])}</td>"
                f'<td class="num">{bev_cell}</td>'
            )
            if show_result:
                aev_cell = format_aev_html(
                    float(g["aev"]) if g["aev"] is not None else None,
                    bool(g["aev_estimated"]),
                    g["aev_evidence"],
                    sport_slug="cbb",
                )
                cells += f'<td class="num">{g["away_score"]}–{g["home_score"]}</td><td class="num">{aev_cell}</td>'
            anchor = g["excitement_anchor"]
            tr_attr = f' id="{escape(anchor)}"' if anchor else ""
            tr_list.append(f"<tr{tr_attr}>{cells}</tr>")
        from .render import render_chunked_table

        headers = ["Date", "Checkpoint", "Away", "Home", "BEV"] + (["Final (away–home)", "AEV"] if show_result else [])
        cols = ("date", "cp", "team-m", "team-m", "ev") + (("score", "ev") if show_result else ())
        thead_cells = "".join(f'<th scope="col">{h}</th>' for h in headers)
        table_html = render_chunked_table(
            [("", tr_list)],
            thead_cells,
            cols,
            row_h_desk="2.0rem",
            row_h_mob="2.5rem",
        )
        return f"<h2>{heading}</h2>{table_html}"

    label = season["label"]
    body = (
        f"<h1>{escape(label)} basketball game excitement</h1>"
        "<p>Before Excitement Value (BEV) rates a matchup from its pregame CORS ranks and predicted margin. "
        "After Excitement Value (AEV) rates how long the score stayed close, lead changes, comebacks and overtime. "
        f"Both run from 0 to 100. Game data comes from CollegeBasketballData. {_SCALE_LINK} · "
        f'<a href="/cbb/excitement/hype-vs-reality?season={year}">Hype vs. Reality</a>.</p>'
        "<p>A pregame baseline uses only information available before tipoff.</p>"
        + _render_table(pending, "Upcoming games by BEV")
        + _render_table(completed, "Completed games by AEV", show_result=True)
        + _render_table(cancelled, "Cancelled games")
    )
    return (
        _layout(
            con,
            f"{label} basketball game excitement | SportsRank",
            body,
            active="excitement",
            related_nav=[(f"/cbb/seasons/{year}", f"{label} season")],
            sport_slug="cbb",
            canonical_path=f"/cbb/seasons/{year}/excitement",
            description=_season_excitement_description(f"{label} men’s basketball", len(pending), len(completed)),
            breadcrumbs=sport_crumbs(
                "cbb", (f"/cbb/seasons/{year}", f"{label} season"), (f"/cbb/seasons/{year}/excitement", "Game excitement")
            ),
        ),
        is_final,
    )


def _season_excitement_description(season_name: str, upcoming: int, completed: int) -> str:
    """Counts only: these pages keep results out of anything shown before a reader opens them."""
    parts = []
    if upcoming:
        parts.append(f"{upcoming:,} upcoming game{'s' if upcoming != 1 else ''} by pregame appeal (BEV)")
    if completed:
        parts.append(f"{completed:,} completed game{'s' if completed != 1 else ''} by game drama (AEV)")
    listing = " and ".join(parts) or "games by pregame appeal (BEV)"
    return f"{season_name} game excitement: {listing}, scored 0 to 100 with letter grades."


def render_pick_card(con: sqlite3.Connection, canonical_path: str) -> tuple[str | None, bool]:
    """Render a shareable CFB or CBB pick card with exact Open Graph and BEV metadata."""
    row = stored_pick(con, canonical_path)
    if row is None:
        return None, False
    return pick_card_html(con, canonical_path, row, result=archived_card_result(con, row)), False


def pick_history_html(con: sqlite3.Connection, sport: str, margin: Decimal | None) -> str:
    """How often CORS favorites in this card's spread bucket have won, across the archive.

    The figures equal the explorer's accuracy for the same sport and bucket with no
    other filters: favorite wins over decisions, excluding pick'ems and ties. Most
    archived seasons were rated after the fact, so the sentence does not call them picks,
    and it says "decided games" because football's denominator leaves out ties.
    """
    if margin is None or not margin.is_finite() or not margin:
        return ""
    band = band_for(release_bands(con, sport), abs(margin))
    decisions, correct = con.execute(
        "SELECT COALESCE(SUM(decisions),0), COALESCE(SUM(correct),0) FROM eval_group_totals "
        "WHERE sport_id=(SELECT sport_id FROM sports WHERE slug=?) AND spread_bucket=?",
        (sport, band.key),
    ).fetchone()
    if not decisions:
        return ""
    href = f"/{sport}/performance/explore?{urlencode({'bucket': band.key})}"
    text = (f"Across the full archive, CORS favorites {band.phrase} have won {_fmt_pct(correct / decisions)} "
            f"of decided games in {_SPORTS[sport].lower()} ({correct:,} of {decisions:,}).")
    return f'<p class="pick-history"><a href="{escape(href)}">{escape(text)}</a></p>'


def _sports_event_ld(row, name: str, url: str) -> dict | None:
    """A schema.org SportsEvent when the card's row carries a real start time.

    Cards stored in the picks table only keep a display date, so they get none.
    """
    keys = row.keys()
    if "start_utc" not in keys or not row["start_utc"]:
        return None
    try:
        start = datetime.fromisoformat(row["start_utc"])
    except ValueError:
        return None
    start_date = row["game_date"][:10] if "game_date" in keys and row["date_only"] and row["game_date"] else start.isoformat()
    event = {
        "@context": "https://schema.org",
        "@type": "SportsEvent",
        "name": name,
        "sport": "American football" if row["sport_slug"] == "cfb" else "Basketball",
        "startDate": start_date,
        "url": url,
        "homeTeam": {"@type": "SportsTeam", "name": row["home_school"]},
        "awayTeam": {"@type": "SportsTeam", "name": row["away_school"]},
    }
    if "status" in keys and row["status"] == "cancelled":
        event["eventStatus"] = "https://schema.org/EventCancelled"
    return event


def _margin_note(row, actual: int, expected: Decimal | None) -> str:
    """Compare the signed home margins on the card's own printed scale."""
    if not actual:
        return "The game ended in a tie."
    winner = row["home_school"] if actual > 0 else row["away_school"]
    outcome = f"{winner} won by {abs(actual)}"
    if not expected:
        return outcome + "."
    difference = (actual - expected) if actual > 0 else (expected - actual)
    if not difference:
        return outcome + ", matching the estimate."
    unit = "point" if abs(difference) == 1 else "points"
    direction = "better than expected" if difference > 0 else "short of the estimate"
    return f"{outcome}, {abs(difference)} {unit} {direction}."


def _game_impacts(result):
    """Use the same per-game change as the team log, never the week's movement."""
    if not result or all(result[f"{side}_cors_delta"] is None for side in ("away", "home")):
        return {}, "", ""
    cells = {}
    for side in ("away", "home"):
        change = result[f"{side}_cors_delta"]
        cells[side] = delta_cors(change, 0) if change is not None else ("—", "", "")
    note = "CORS impact shows how much this game changed each team’s rating."
    if "impact_provisional" in result.keys() and result["impact_provisional"]:
        return cells, "Live CORS impact", note + " Live estimates can change at the next weekly update."
    return cells, "CORS impact", note


def _game_line(row, result, impacts, impact_label):
    """Keep the pregame ranks and records with their teams even after the final."""
    headings = '<th scope="col">CORS rank · Team</th><th scope="col">Overall (conf)</th>'
    if result:
        headings = '<th scope="col">Team</th>'
        if impacts:
            headings += f'<th scope="col" class="impact-label">{impact_label}</th>'
        headings += '<th scope="col">Final</th>'
    rows = []
    for side in ("away", "home"):
        mark = row[f"{side}_mark"]
        logo = f'<img src="{escape(mark_src(mark, 60))}" width="60" height="60" alt="">' if mark else ""
        school = f'<span class="school">{escape(row[f"{side}_school"])}</span>'
        rank = f'<span class="rank">{escape(row[f"{side}_rank"])}</span>'
        record = escape(row[f"{side}_record"])
        if result:
            if not row[f"{side}_rank"] and record in ("", "—"):
                before = "Neutral site" if row["neutral_site"] else side.capitalize()
            else:
                position = f'{rank} · ' if row[f"{side}_rank"] else ""
                before = f'Pregame {position}<span class="record">{record}</span>'
            team = f'<span>{school}<small class="pregame">{before}</small></span>'
            cells = ""
            if impacts:
                value, _, trend = impacts[side]
                cells += f'<td class="impact{trend}">{value}</td>'
            cells += f'<td class="score">{result[f"{side}_score"]:d}</td>'
        else:
            team = rank + school
            cells = f"<td>{record}</td>"
        rows.append(f'<tr><th scope="row"><span class="team-line">{logo}{team}</span></th>{cells}</tr>')
    return (f'<table class="game-line"><thead><tr>{headings}</tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table>')


def _card_excitement(row, result):
    """Keep the issued BEV. AEV follows the latest verified final, including corrections."""
    fields, tags, labels = [], [], {}
    for metric, name, basis_key in (("bev", "Pregame appeal", "bev_basis"), ("aev", "Game drama", "aev_evidence")):
        raw = row[metric] or ""
        if metric == "aev" and not result:
            continue
        if result and result[metric] is not None and (metric == "aev" or not raw):
            raw = " · ".join(filter(None, (f'{result[metric]:.1f}', result[basis_key])))
        if not raw:
            continue
        title = ""
        if match := _SCORE_RE.fullmatch(raw.strip()):
            number = match["number"]
            grade = letter_grade(row["sport_slug"], metric.upper(), number)
            raw = labels[metric] = f"{number} ({grade})"
            if match["basis"]:
                title = f' title="{escape(match["basis"])}"'
            tags.extend((f'<meta name="sportsrank:{metric}" content="{number}">',
                         f'<meta name="sportsrank:{metric}-grade" content="{grade}">'))
        fields.append(f'<span class="{metric}">{name} ({metric.upper()}) <strong{title}>{escape(raw)}</strong></span>')
    paragraph = '<p class="game-excitement">' + " ".join(fields) + "</p>" if fields else ""
    return paragraph, tags, labels


def pick_card_html(con: sqlite3.Connection, canonical_path: str, row, *, result=None,
                   origin: str = PUBLIC_ORIGIN) -> str:
    sport = row["sport_slug"]
    sport_label = "CFB" if sport == "cfb" else "MBB"
    neutral = bool(row["neutral_site"])
    at = "vs." if neutral else "@"
    matchup = f'{row["away_school"]} {at} {row["home_school"]}'

    margin = Decimal(row["home_margin"]) if row["home_margin"] is not None else None
    line = ""
    if margin is not None:
        prediction = "Pick’em"
        if margin:
            verb = "by" if margin > 0 else "to lose by"
            prediction = f'{row["home_school"]} {verb} {abs(margin)}'
        line = f'{prediction} · {row["win_chance"]} to win'
    context = f'{sport_label} · {row["date_label"]}'
    site_label = "Neutral site" if neutral else f'@ {row["home_school"]}'
    details = f'{row["play_label"]} · {site_label}' if row["play_label"] else site_label
    if (bowl := game_name(row)) and neutral:
        # The play label already carries the bowl, which says where it is played better than "Neutral site".
        site_label = bowl
        details = row["play_label"] or bowl

    away_summary = " ".join(filter(None, (row["away_rank"], row["away_school"], row["away_record"])))
    home_summary = " ".join(filter(None, (row["home_rank"], row["home_school"], row["home_record"])))
    description = clip_description(f"{away_summary} vs. {home_summary} · {context} · {details} · {line}")
    canonical = origin + canonical_path
    headline = f"{matchup} · {line}"
    pick_html = f'<strong>{escape(line)}</strong> <span class="game-details">{escape(details)}</span>'
    if "tier_note" in row.keys():
        pick_html += f'<span class="game-details">{escape(row["tier_note"])}</span>'
    image_edition = ""
    if result is not None and (result["status"] != "final" or result["home_score"] is None
                               or result["away_score"] is None):
        result = None
    appeal_html, metric_tags, metrics = _card_excitement(row, result)
    from .render_aging import game_aging_line
    aging_html = game_aging_line(con, result["game_id"]) if result else ""
    impacts, impact_label, impact_note = _game_impacts(result)
    if result:
        home, away = result["home_score"], result["away_score"]
        score = f'Final · {row["away_school"]} {away}, {row["home_school"]} {home}'
        if margin is None:
            label = "Game result"
            line = _margin_note(row, home - away, None)
            outcome = "No pregame CORS spread on record."
            headline = score
        else:
            outcome = _margin_note(row, home - away, margin)
            label = "Archived CORS pick" if "canonical_path" in row.keys() else "Pregame CORS estimate"
            headline = f"{score} · {label} · {line}"
        context += " · Final"
        day = row["date_label"].partition(" · ")[0] if sport == "cbb" else row["date_label"]
        image_context = f"{sport_label} · {day} · {site_label} · Final"
        image_edition = f' data-image-edition="{escape(image_context)}"'
        pick_html = (f'<span class="estimate-label">{label}</span><strong>{escape(line)}</strong>'
                     f'<span class="outcome">{escape(outcome)}</span>')
        summary = ""
        if impacts:
            changes = ", ".join(f'{row[f"{side}_school"]} {impacts[side][0]}' for side in ("away", "home"))
            summary = f" · {impact_label} · {changes}"
            impact_note = f'<p class="impact-note">{impact_note}</p>'
        excitement = "".join(f" · {key.upper()} {value}" for key, value in metrics.items())
        description = clip_description(f"{score} · {line}{summary}{excitement} · {day} · {details}")

    bev_label = metrics.get("bev")
    og_title = headline + (f" · BEV {bev_label}" if bev_label else "")
    tags = [
        f'<meta property="og:url" content="{escape(canonical)}">'
        f'<meta property="og:title" content="{escape(og_title)}">',
        f'<meta property="og:description" content="{escape(description)}">',
        '<meta name="twitter:card" content="summary">',
        f'<meta name="twitter:title" content="{escape(og_title)}">',
        f'<meta name="twitter:description" content="{escape(description)}">',
    ]
    tags.extend(metric_tags)
    if event := _sports_event_ld(row, matchup, canonical):
        tags.append(json_ld_script(event))
    if row["share_icon_path"]:
        icon_url = origin + row["share_icon_path"]
        sz = int(row["share_icon_size"] or 120)
        alt = (
            f'{row["home_school"]} · Pregame appeal (BEV) {bev_label}'
            if bev_label
            else f'{row["home_school"]} school mark'
        )
        tags.extend([
            f'<link rel="apple-touch-icon" sizes="{sz}x{sz}" href="{escape(icon_url)}">',
            f'<link rel="icon" type="image/png" sizes="{sz}x{sz}" href="{escape(icon_url)}">',
            f'<meta property="og:image" content="{escape(icon_url)}"><meta property="og:image:alt" content="{escape(alt)}">',
            f'<meta property="og:image:width" content="{sz}"><meta property="og:image:height" content="{sz}">',
            f'<meta name="twitter:image" content="{escape(icon_url)}"><meta name="twitter:image:alt" content="{escape(alt)}">',
        ])

    back = row["source_path"] if sport == "cfb" else "/cbb/current#forecasts"
    edition_link = (
        f' · <a href="{escape(row["source_path"])}">Dated edition</a>'
        if (sport == "cbb" and row["source_path"] and "/editions/" in row["source_path"])
        else ""
    )

    masthead_html = (
        '<header class="masthead"><a class="nameplate" href="/">SportsRank</a>'
        f'<nav aria-label="Site"><a href="/cfb">CFB</a><a href="/cbb">MBB</a></nav>{THEME_TOGGLE}</header>'
    )
    html = (
        "<!doctype html>\n"
        f'<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{escape(headline)} | SportsRank</title>"
        f'<link rel="canonical" href="{escape(canonical)}">'
        f'<meta name="description" content="{escape(description)}">'
        '<meta property="og:type" content="website"><meta property="og:site_name" content="SportsRank">'
        + "\n".join(tags)
        + f'<link rel="stylesheet" href="{_versioned_asset(con, "/cfb/assets/record-book.css")}">'
        f'<link rel="stylesheet" href="{_versioned_asset(con, "/cfb/assets/spread-card.css?v=4")}">'
        f'<script src="{_versioned_asset(con, _SCRIPT)}" defer></script></head><body>{masthead_html}'
        f'<main class="spread-page{" recap" if result else ""}"><h1 class="sr-only">{escape(matchup)}</h1>'
        f'<p class="edition"{image_edition}>{escape(context)}</p>'
        f'{_game_line(row, result, impacts, impact_label)}'
        + (f'<p class="game-details">{escape(details)}</p>' if result else "")
        + f'<p class="pick">{pick_html}</p>{appeal_html}{impact_note}{aging_html}'
        f'{pick_history_html(con, sport, margin)}{share_actions("game", canonical)}'
        f'<nav aria-label="Forecasts"><a class="back" href="{escape(back)}">{sport_label} forecasts</a>{edition_link}</nav>'
        "</main></body></html>\n"
    )
    return html
