"""Dynamic server-side HTML renderer for CBB-specific pages (seasons index, progression, tournaments, current, NCAA champions)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from html import escape
import json
import sqlite3
import zlib
from zoneinfo import ZoneInfo

from .render import _layout, _mark_img, _team_label, _updated_time
from .render_conferences import conference_slug
from .render_excitement import format_aev_html, format_bev_html

_EASTERN = ZoneInfo("America/New_York")
_MISSING = "—"
_ESTIMATE_NOTE = "* AEV estimated from the available scoring totals and comparable games."
_NCAA_COVERAGE_URL = "https://api.collegebasketballdata.com/data-availability"

_PROGRESSION_STYLE = (
    "<style>.archive-progression .table-scroll{max-height:70vh;border:1px solid var(--rule);isolation:isolate}"
    ".archive-progression table{border-collapse:separate;border-spacing:0}"
    ".archive-progression thead th{position:sticky;top:0;z-index:2;min-width:4.5rem}"
    ".archive-progression tbody th{position:sticky;left:0;z-index:1;background:var(--paper)}"
    ".archive-progression thead th:first-child{left:0;z-index:3}"
    ".archive-progression th:first-child{min-width:9rem}"
    ".archive-progression td.points,.archive-progression td.rank{text-align:right}</style>"
)


def _season_label(year: int) -> str:
    return f"{year - 1}–{str(year)[-2:]}"


def render_cbb_seasons_index(con: sqlite3.Connection) -> str | None:
    sport = con.execute("SELECT * FROM sports WHERE slug = 'cbb'").fetchone()
    if sport is None:
        return None
    seasons = con.execute(
        """
        SELECT sn.season_id, sn.year, sn.label, sn.latest_checkpoint,
               (SELECT COUNT(*) FROM checkpoints cp WHERE cp.season_id = sn.season_id AND cp.code LIKE 'W%') AS wk_count,
               (SELECT COUNT(*) FROM games g WHERE g.season_id = sn.season_id AND g.home_score IS NOT NULL AND g.away_score IS NOT NULL AND g.home_division = 'd1' AND g.away_division = 'd1') AS game_count,
               (SELECT COUNT(*) FROM rankings r JOIN checkpoints cp ON cp.checkpoint_id = r.checkpoint_id
                WHERE cp.season_id = sn.season_id AND cp.code = sn.latest_checkpoint) AS team_count
        FROM seasons sn
        WHERE sn.sport_id = ? AND sn.is_ranked = 1
        ORDER BY sn.year DESC
        """,
        (sport["sport_id"],),
    ).fetchall()
    if not seasons:
        return None
    rows = "".join(
        f'<tr><td><a href="/cbb/seasons/{s["year"]}">{escape(s["label"])}</a></td>'
        f'<td class="num">{s["team_count"]}</td>'
        f'<td class="num">{s["wk_count"]}</td>'
        f'<td class="num">{s["game_count"]:,}</td>'
        f'<td><a href="/cbb/performance/{s["year"]}">Report</a></td></tr>'
        for s in seasons
    )
    body = (
        '<div class="sr-report sr-report-index">'
        "<h1>Basketball season archive</h1>"
        "<p>Seasons and game results come from retained CollegeBasketballData API responses. "
        "Each season lists the games available in the archive. "
        f'<a href="{_NCAA_COVERAGE_URL}">Provider coverage</a></p>'
        '<div class="table-scroll" tabindex="0"><table><thead><tr>'
        '<th scope="col">Season</th><th scope="col">Teams</th><th scope="col">Weekly checkpoints</th>'
        '<th scope="col">Completed games</th><th scope="col">Performance</th>'
        f"</tr></thead><tbody>{rows}</tbody></table></div></div>"
    )
    return _layout(
        con,
        "Basketball season archive | SportsRank basketball",
        body,
        active="cbb",
        body_class="archive-content",
        extra_css=("/cfb/assets/report-pages.css",),
        sport_slug="cbb",
    )


def build_cbb_progression_json(con: sqlite3.Connection, year: int) -> dict | None:
    """Build /cbb/seasons/{year}/progression.json dynamically from normalized rankings."""
    season = con.execute(
        "SELECT sn.*, s.sport_id FROM seasons sn JOIN sports s ON s.sport_id = sn.sport_id "
        "WHERE s.slug = 'cbb' AND sn.year = ? AND sn.is_ranked = 1",
        (year,),
    ).fetchone()
    if season is None:
        return None
    cps = con.execute(
        "SELECT checkpoint_id, code, label, sort_order FROM checkpoints "
        "WHERE season_id = ? ORDER BY sort_order ASC",
        (season["season_id"],),
    ).fetchall()
    if not cps:
        return None
    rows = con.execute(
        "SELECT r.checkpoint_id, p.canonical_name, r.rank, r.rating_num, r.conference "
        "FROM rankings r JOIN programs p ON p.program_id = r.program_id "
        "JOIN checkpoints cp ON cp.checkpoint_id = r.checkpoint_id "
        "WHERE cp.season_id = ?",
        (season["season_id"],),
    ).fetchall()
    by_cp: dict[int, dict[str, sqlite3.Row]] = {int(c["checkpoint_id"]): {} for c in cps}
    latest_cp_id = int(cps[-1]["checkpoint_id"])
    for r in rows:
        by_cp[int(r["checkpoint_id"])][r["canonical_name"]] = r
    roster = sorted(by_cp[latest_cp_id].values(), key=lambda r: (r["canonical_name"].casefold(), r["canonical_name"]))
    json_rows = []
    for entry in roster:
        school = entry["canonical_name"]
        point_map = {}
        for c in cps:
            r = by_cp[int(c["checkpoint_id"])].get(school)
            if r is None:
                point_map[c["code"]] = {"available": False}
            else:
                point_map[c["code"]] = {"available": True, "points": float(r["rating_num"]), "rank": int(r["rank"])}
        json_rows.append({"team": school, "conference": entry["conference"] or "—", "checkpoints": point_map})
    return {
        "schema_version": 1,
        "sport": "cbb",
        "classification": "D1",
        "season": year,
        "season_label": season["label"],
        "model_version": season["model_version"] or "CORS v1.1.0",
        "checkpoints": [{"key": c["code"], "label": c["label"]} for c in cps],
        "rows": json_rows,
    }


def render_cbb_progression(con: sqlite3.Connection, year: int) -> tuple[str | None, bool]:
    season = con.execute(
        "SELECT sn.*, s.sport_id FROM seasons sn JOIN sports s ON s.sport_id = sn.sport_id "
        "WHERE s.slug = 'cbb' AND sn.year = ? AND sn.is_ranked = 1",
        (year,),
    ).fetchone()
    if season is None:
        return None, False

    cps = con.execute(
        "SELECT checkpoint_id, code, label, sort_order FROM checkpoints "
        "WHERE season_id = ? ORDER BY sort_order ASC",
        (season["season_id"],),
    ).fetchall()
    if not cps:
        return None, False

    rows = con.execute(
        "SELECT r.checkpoint_id, p.canonical_name, p.slug, p.mark_path, r.rank, r.rating_num, r.conference "
        "FROM rankings r JOIN programs p ON p.program_id = r.program_id "
        "JOIN checkpoints cp ON cp.checkpoint_id = r.checkpoint_id "
        "WHERE cp.season_id = ?",
        (season["season_id"],),
    ).fetchall()

    by_cp: dict[int, dict[str, sqlite3.Row]] = {int(c["checkpoint_id"]): {} for c in cps}
    latest_cp_id = int(cps[-1]["checkpoint_id"])
    for r in rows:
        by_cp[int(r["checkpoint_id"])][r["canonical_name"]] = r

    roster = sorted(by_cp[latest_cp_id].values(), key=lambda r: (r["canonical_name"].casefold(), r["canonical_name"]))

    def _cp_href(code: str) -> str:
        if code == "FINAL":
            return f"/cbb/seasons/{year}/weeks/final"
        return f"/cbb/seasons/{year}/weeks/{int(code[1:])}"

    nav_links = [
        f'<a href="/cbb/seasons/{year}/progression.json">Ratings and ranks (JSON)</a>',
        *(f'<a href="{_cp_href(c["code"])}">{escape(c["label"])}</a>' for c in cps),
    ]
    headers = (
        '<th scope="col">Team</th><th scope="col">Conference</th>'
        + "".join(
            f'<th scope="col" class="num">{escape(c["label"])} Points</th>'
            f'<th scope="col" class="num">{escape(c["label"])} Rank</th>'
            for c in cps
        )
    )
    tr_html = []
    for entry in roster:
        school = entry["canonical_name"]
        conf = entry["conference"] or ""
        conf_html = (
            f'<a href="/cbb/conferences/{conference_slug(conf)}/{year}">{escape(conf)}</a>'
            if conf and conf != _MISSING
            else _MISSING
        )
        cells = []
        for c in cps:
            r = by_cp[int(c["checkpoint_id"])].get(school)
            if r is None:
                cells.append('<td class="num">—</td><td class="num">—</td>')
            else:
                cells.append(f'<td class="points num">{float(r["rating_num"]):.2f}</td><td class="rank num">{r["rank"]}</td>')
        tr_html.append(
            f'<tr><th scope="row">{_team_label(school, f"/cbb/teams/{entry["slug"]}/{year}", entry["mark_path"])}</th>'
            f'<td>{conf_html}</td>{"".join(cells)}</tr>'
        )

    label = season["label"]
    title = f"{label} ranking progression"
    model = season["model_version"] or "CORS v1.1.0"
    body = (
        f"<h1>{escape(title)}</h1>"
        f'<nav aria-label="Checkpoints">{" · ".join(nav_links)}</nav>'
        f'<p id="table-help">Scroll for later weeks. {escape(model)}.</p>'
        '<div class="table-scroll" role="region" aria-label="Ranking progression" '
        f'aria-describedby="table-help" tabindex="0"><table><thead><tr>{headers}</tr></thead>'
        f'<tbody>{"".join(tr_html)}</tbody></table></div>'
    )
    related = [
        (f"/cbb/seasons/{year}", f"{label} season"),
        (f"/cbb/performance/{year}", "Model performance"),
    ]
    return (
        _layout(
            con,
            f"{title} | SportsRank basketball",
            body,
            active="cbb",
            body_class="record-book archive-content archive-progression",
            related_nav=related,
            sport_slug="cbb",
            extra_head=(_PROGRESSION_STYLE,),
        ),
        bool(season["is_final"]),
    )


def render_cbb_current(con: sqlite3.Connection) -> str | None:
    sport = con.execute("SELECT * FROM sports WHERE slug = 'cbb'").fetchone()
    if sport is None:
        return None
    season = con.execute(
        "SELECT * FROM seasons WHERE sport_id = ? AND is_ranked = 1 ORDER BY year DESC LIMIT 1",
        (sport["sport_id"],),
    ).fetchone()
    if season is None:
        return None
    year = int(season["year"])
    cp = con.execute(
        "SELECT * FROM checkpoints WHERE season_id = ? AND code = ?",
        (season["season_id"], season["latest_checkpoint"]),
    ).fetchone()
    if cp is None:
        return None
    wk = int(cp["code"][1:]) if cp["code"].startswith("W") else 0
    games = con.execute(
        "SELECT * FROM games WHERE season_id = ? AND week = ? AND home_division = 'd1' AND away_division = 'd1' "
        "AND home_handicap IS NOT NULL ORDER BY start_utc ASC, game_id ASC",
        (season["season_id"], wk),
    ).fetchall()
    if not games:
        games = con.execute(
            "SELECT * FROM games WHERE season_id = ? AND week = ? AND home_division = 'd1' AND away_division = 'd1' "
            "ORDER BY start_utc ASC, game_id ASC",
            (season["season_id"], wk),
        ).fetchall()
    ranked_slugs = {
        r["canonical_name"]: r["slug"]
        for r in con.execute(
            "SELECT DISTINCT p.canonical_name, p.slug FROM rankings r "
            "JOIN checkpoints c ON c.checkpoint_id = r.checkpoint_id "
            "JOIN programs p ON p.program_id = r.program_id WHERE c.season_id = ?",
            (season["season_id"],),
        ).fetchall()
    }
    marks = {
        m["school_name"]: m["mark_path"]
        for m in con.execute(
            "SELECT school_name, mark_path FROM school_marks WHERE sport_id = ?", (sport["sport_id"],)
        ).fetchall()
    }
    latest_ed = con.execute(
        "SELECT slug FROM editions WHERE sport_id = ? ORDER BY slug DESC LIMIT 1",
        (sport["sport_id"],),
    ).fetchone()

    def _tcell(name: str) -> str:
        href = f"/cbb/teams/{ranked_slugs[name]}/{year}" if name in ranked_slugs else None
        return _team_label(name, href, marks.get(name))

    has_exc = any(g["bev"] is not None for g in games)
    has_est = False
    tr_list = []
    for g in games:
        when = g["tipoff_label"] or g["game_date"] or _MISSING
        if g["start_utc"]:
            try:
                dt = datetime.fromisoformat(g["start_utc"]).astimezone(_EASTERN)
                when = dt.strftime("%b %d, %Y") if g["date_only"] else dt.strftime("%b %d, %Y · %I:%M %p")
            except ValueError:
                pass
        court = "Neutral" if g["neutral_site"] else "Home"
        pick_s = _MISSING
        if g["home_handicap"] is not None:
            margin = -Decimal(g["home_handicap"])
            if margin == 0:
                pick_s = "Pick’em"
            else:
                fav = g["home_school"] if margin > 0 else g["away_school"]
                pick_s = f"{escape(fav)} by {abs(margin):.2f}"
            if g["pick_path"]:
                pick_s = f'<a class="share-spread" href="{escape(g["pick_path"])}">{pick_s}</a>'
        score_s = f"{g['away_score']}–{g['home_score']}" if (g["home_score"] is not None and g["away_score"] is not None) else _MISSING
        extra = ""
        if has_exc:
            bev_c = format_bev_html(g["bev"], g["bev_basis"], sport_slug="cbb")
            aev_c = format_aev_html(g["aev"], bool(g["aev_estimated"]), g["aev_evidence"], sport_slug="cbb")
            if g["aev_estimated"]:
                has_est = True
            extra = f'<td class="num">{bev_c}</td><td class="num">{aev_c}</td>'
        tr_list.append(
            f"<tr><td>{escape(when)}</td><td>{_tcell(g['away_school'])}</td>"
            f"<td>{_tcell(g['home_school'])}</td><td>{court}</td>"
            f"<td>{pick_s}</td><td class=\"num\">{score_s}</td>{extra}</tr>"
        )

    headers = (
        '<th scope="col">Tipoff (Eastern)</th><th scope="col">Away</th><th scope="col">Home</th>'
        '<th scope="col">Court</th><th scope="col">Reconstructed pick</th><th scope="col">Final (away–home)</th>'
        + ('<th scope="col">BEV</th><th scope="col">AEV</th>' if has_exc else "")
    )
    ed_link = (
        f' · <a href="/cbb/editions/{escape(latest_ed["slug"])}">Dated edition</a>'
        if latest_ed
        else ""
    )
    model = season["model_version"] or "CORS v1.1.0"
    body = (
        '<div class="sr-report">'
        f'<h1>{escape(season["label"])} men’s basketball forecasts</h1>'
        f'<p><a href="/cbb">Basketball record book</a> · <a href="/cbb/seasons/{year}">{escape(season["label"])} season</a>'
        f'{ed_link}</p>'
        f'<section id="forecasts"><h2>{escape(model)} weekly picks</h2>'
        '<div class="table-scroll" tabindex="0"><table>'
        f'<thead><tr>{headers}</tr></thead><tbody>{"".join(tr_list)}</tbody></table></div>'
        + (f"<p>{_ESTIMATE_NOTE}</p>" if has_est else "")
        + "</section></div>"
    )
    return _layout(
        con,
        f'{season["label"]} men’s basketball forecasts | SportsRank basketball',
        body,
        active="cbb",
        body_class="archive-content",
        extra_css=("/cfb/assets/report-pages.css",),
        sport_slug="cbb",
    )


def render_cbb_tournaments_index(con: sqlite3.Connection) -> str | None:
    sport = con.execute("SELECT * FROM sports WHERE slug = 'cbb'").fetchone()
    if sport is None:
        return None
    trows = con.execute(
        "SELECT year, method_html, models_json, games_json_zlib FROM tournaments "
        "WHERE sport_id = ? ORDER BY year DESC",
        (sport["sport_id"],),
    ).fetchall()
    if not trows:
        return None

    list_rows = []
    # Aggregate across tournaments by model label using stored grades or exact game data
    agg: dict[str, dict] = {}
    model_order: list[str] = []
    method_html = trows[0]["method_html"]

    for tr in trows:
        yr = int(tr["year"])
        rounds = json.loads(zlib.decompress(tr["games_json_zlib"]).decode("utf-8"))
        gcount = sum(len(rnd["games"]) for rnd in rounds)
        list_rows.append(
            f'<tr><td><a href="/cbb/tournaments/{yr}">{yr} tournament</a></td><td class="num">{gcount}</td></tr>'
        )
        mmeta = json.loads(tr["models_json"])
        for g_row in mmeta.get("grades", []):
            if len(g_row) < 6:
                continue
            lbl = g_row[0]
            if lbl not in agg:
                agg[lbl] = {"games": 0, "sq_err": 0.0, "correct": 0, "picks": 0, "pick_ems": 0}
                model_order.append(lbl)
            n_g = int(g_row[1])
            agg[lbl]["games"] += n_g
            if g_row[2] != _MISSING:
                agg[lbl]["sq_err"] += (float(g_row[2]) ** 2) * n_g
            if "/" in g_row[3]:
                c_s, p_s = g_row[3].split("/", 1)
                agg[lbl]["correct"] += int(c_s)
                agg[lbl]["picks"] += int(p_s)
            agg[lbl]["pick_ems"] += int(g_row[5])

    grade_rows = []
    for lbl in model_order:
        st = agg[lbl]
        rmse = f"{(st['sq_err'] / st['games']) ** 0.5:.2f}" if st["games"] else _MISSING
        acc = f"{st['correct'] / st['picks']:.1%}" if st["picks"] else _MISSING
        grade_rows.append(
            f"<tr><td>{escape(lbl)}</td><td class=\"num\">{st['games']}</td><td class=\"num\">{rmse}</td>"
            f"<td class=\"num\">{st['correct']}/{st['picks']}</td><td class=\"num\">{acc}</td>"
            f"<td class=\"num\">{st['pick_ems']}</td></tr>"
        )

    body = (
        '<div class="sr-report sr-report-index">'
        "<h1>March Madness picks and results</h1>"
        '<div class="table-scroll" tabindex="0"><table><thead><tr>'
        '<th scope="col">Men’s NCAA tournament</th><th scope="col">Games</th>'
        f'</tr></thead><tbody>{"".join(list_rows)}</tbody></table></div>'
        "<h2>Across tournaments</h2>"
        f"{method_html}"
        "<p>RMSE measures margin error in points. Lower is better. Winner accuracy counts games with a predicted winner.</p>"
        '<div class="table-scroll" tabindex="0"><table><thead><tr>'
        '<th scope="col">Model and cutoff</th><th scope="col">Games</th><th scope="col">RMSE (points)</th>'
        '<th scope="col">Correct / picks</th><th scope="col">Winner accuracy</th><th scope="col">Pick’ems</th>'
        f'</tr></thead><tbody>{"".join(grade_rows)}</tbody></table></div></div>'
    )
    return _layout(
        con,
        "March Madness picks and results | SportsRank basketball",
        body,
        active="tournaments",
        body_class="archive-content",
        extra_css=("/cfb/assets/report-pages.css",),
        sport_slug="cbb",
    )


def render_cbb_tournament_year(con: sqlite3.Connection, year: int) -> tuple[str | None, bool]:
    row = con.execute(
        "SELECT t.*, s.sport_id FROM tournaments t JOIN sports s ON s.sport_id = t.sport_id "
        "WHERE s.slug = 'cbb' AND t.year = ?",
        (year,),
    ).fetchone()
    if row is None:
        return None, False

    mmeta = json.loads(row["models_json"])
    models = mmeta.get("models", [])
    grades = mmeta.get("grades", [])
    rounds = json.loads(zlib.decompress(row["games_json_zlib"]).decode("utf-8"))
    marks = {
        m["school_name"]: m["mark_path"]
        for m in con.execute(
            "SELECT school_name, mark_path FROM school_marks WHERE sport_id = ?", (row["sport_id"],)
        ).fetchall()
    }

    grade_trs = "".join(
        "<tr>" + "".join(f"<td>{escape(str(c))}</td>" for c in gr) + "</tr>"
        for gr in grades
    )
    grades_tbl = (
        '<div class="table-scroll" tabindex="0"><table><thead><tr>'
        '<th scope="col">Model and cutoff</th><th scope="col">Games</th><th scope="col">RMSE (points)</th>'
        '<th scope="col">Correct / picks</th><th scope="col">Winner accuracy</th><th scope="col">Pick’ems</th>'
        f"</tr></thead><tbody>{grade_trs}</tbody></table></div>"
    )

    round_nav = (
        '<nav aria-label="Tournament rounds"><p>'
        + " · ".join(f'<a href="#round-{i}">{escape(rnd["name"])}</a>' for i, rnd in enumerate(rounds, 1))
        + "</p></nav>"
    )

    round_sections = []
    for i, rnd in enumerate(rounds, 1):
        r_rows = []
        for g in rnd["games"]:
            sides = []
            for side in (g["away"], g["home"]):
                name = side["team"]
                tid = side.get("team_id")
                href = f"/cbb/teams/{tid}/{year}" if tid is not None else None
                pts = side.get("points")
                pts_s = f" {pts}" if pts is not None else ""
                sides.append(f"{_team_label(name, href, marks.get(name))}{pts_s}")
            pick_cells = "".join(f"<td>{escape(p)}</td>" for p in g["picks"])
            r_rows.append(f'<tr><td>{escape(g["tipoff"])}</td><td>{"<br>".join(sides)}</td>{pick_cells}</tr>')
        heads = (
            '<th scope="col">Tipoff (Eastern)</th><th scope="col">Final score</th>'
            + "".join(f'<th scope="col">{escape(lbl)}</th>' for lbl in models)
        )
        round_sections.append(
            f'<h2 id="round-{i}">{escape(rnd["name"])}</h2>'
            f'<div class="table-scroll" tabindex="0"><table><thead><tr>{heads}</tr></thead>'
            f'<tbody>{"".join(r_rows)}</tbody></table></div>'
        )

    body = (
        '<div class="sr-report">'
        f"<h1>{year} March Madness picks and results</h1>"
        f'<p><a href="/cbb/tournaments">Tournament archive</a> · '
        f'<a href="/cbb/seasons/{year}">{escape(_season_label(year))} season</a> · '
        f'<a href="/cbb/performance/{year}">Model performance</a></p>'
        f'{row["method_html"]}{grades_tbl}{round_nav}{"".join(round_sections)}</div>'
    )
    return (
        _layout(
            con,
            f"{year} March Madness picks and results | SportsRank basketball",
            body,
            active="tournaments",
            body_class="archive-content",
            extra_css=("/cfb/assets/report-pages.css",),
            sport_slug="cbb",
        ),
        True,
    )


def render_cbb_ncaa_champions(con: sqlite3.Connection) -> str | None:
    sport = con.execute("SELECT * FROM sports WHERE slug = 'cbb'").fetchone()
    if sport is None:
        return None
    rows = con.execute(
        "SELECT * FROM ncaa_champions WHERE sport_id = ? ORDER BY year ASC",
        (sport["sport_id"],),
    ).fetchall()
    if not rows:
        return None
    final_years = {
        int(r[0])
        for r in con.execute(
            "SELECT year FROM seasons WHERE sport_id = ? AND is_final = 1", (sport["sport_id"],)
        ).fetchall()
    }
    prog_slugs = {
        r["canonical_name"]: r["slug"]
        for r in con.execute(
            "SELECT canonical_name, slug FROM programs WHERE sport_id = ?", (sport["sport_id"],)
        ).fetchall()
    }
    marks = {
        m["school_name"]: m["mark_path"]
        for m in con.execute(
            "SELECT school_name, mark_path FROM school_marks WHERE sport_id = ?", (sport["sport_id"],)
        ).fetchall()
    }

    team_seasons = {tuple(pair) for pair in con.execute(
        "SELECT p.slug, sn.year FROM seasons sn JOIN checkpoints cp "
        "ON cp.season_id=sn.season_id AND cp.code='FINAL' JOIN rankings r USING(checkpoint_id) "
        "JOIN programs p USING(program_id) WHERE sn.sport_id=?", (sport["sport_id"],)
    )}

    def _school_link(name: str, yr: int) -> str:
        slug = prog_slugs.get(name)
        if slug:
            href = f"/cbb/teams/{slug}/{yr}" if (slug, yr) in team_seasons else f"/cbb/teams/{slug}"
        else:
            href = None
        return _team_label(name, href, marks.get(name))

    trs = []
    for r in rows:
        yr = int(r["year"])
        lbl = _season_label(yr)
        season_cell = f'<a href="/cbb/seasons/{yr}">{escape(lbl)}</a>' if yr in final_years else escape(lbl)
        trs.append(
            f'<tr><td>{season_cell}</td><td>{_school_link(r["winner"], yr)}</td>'
            f'<td class="num">{escape(r["record"])}</td><td>{_school_link(r["runner_up"], yr)}</td>'
            f'<td class="num">{escape(r["score"])}</td></tr>'
        )
    body = (
        "<h1>NCAA tournament champions</h1>"
        '<div class="table-scroll" tabindex="0"><table data-sortable><thead><tr>'
        '<th scope="col">Season</th><th scope="col">Tournament champion</th>'
        '<th scope="col" class="num">Record</th><th scope="col">Runner-up</th>'
        '<th scope="col" class="num">Final score</th>'
        f'</tr></thead><tbody>{"".join(trs)}</tbody></table></div>'
        f'<p><a href="{_NCAA_COVERAGE_URL}">CollegeBasketballData championship game coverage</a></p>'
    )
    related = [
        ("/cbb", "Basketball record book"),
        ("/cbb/history/champions", "CORS national champions"),
        ("/cbb/history/last-place", "Last-place finishers"),
    ]
    return _layout(
        con,
        "NCAA tournament champions | SportsRank",
        body,
        active="cbb",
        related_nav=related,
        sport_slug="cbb",
        extra_head=('<script src="/cfb/assets/sort-history.js" defer></script>',),
    )
