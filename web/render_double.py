"""The Double: cross-sport college football + men's college basketball academic-year ledger."""

from __future__ import annotations

from html import escape
import sqlite3
from urllib.parse import urlencode

from .archive_charts import season_figure
from .archive_forms import era_bounds, field, form, select
from .double_index import academic_year_label, has_double_table, _school_slug
from .render import _layout, _team_label

_PATH = "/double"
_NUM = ' class="num"'
_OVERVIEW_ROWS = 15
_LEADERBOARD_ROWS = 50
_LEAN_ROWS = 25
_CAREER_MIN_SEASONS = 5

_VIEWS = (
    ("overview", "Overview"),
    ("best", "Best doubles"),
    ("worst", "Worst doubles"),
    ("lean", "Football vs. basketball"),
)
_VIEW_KEYS = {k for k, _ in _VIEWS}


def _fmt_signed(value: float, digits: int = 2) -> str:
    """Format a signed number using typographic minus (−) and avoiding −0.00."""
    rounded = round(float(value), digits)
    if rounded == 0:
        return f"{0.0:.{digits}f}"
    if rounded > 0:
        return f"+{rounded:.{digits}f}"
    return f"−{abs(rounded):.{digits}f}"


def _fmt_rating(value: float) -> str:
    rounded = round(float(value), 2)
    if rounded == 0:
        return "0.00"
    if rounded < 0:
        return f"−{abs(rounded):.2f}"
    return f"{rounded:.2f}"


def _score_class(value: float) -> str:
    rounded = round(float(value), 2)
    if rounded > 0:
        return "num rise"
    if rounded < 0:
        return "num fall"
    return "num"


def _lean_label(diff: float) -> str:
    if diff >= 0.35:
        return "Football school"
    if diff <= -0.35:
        return "Basketball school"
    return "Balanced"


def _panel(key: str, title: str, content: str, note: str = "") -> str:
    return (
        f'<section class="movers-panel" id="{escape(key)}"><h2>{escape(title)}</h2>'
        f'{f"<p>{note}</p>" if note else ""}{content}</section>'
    )


def _table(label: str, heads: list[tuple[str, bool]], body: list[str], *, sortable: bool = False) -> str:
    columns = "".join(f'<th scope="col"{_NUM if num else ""}>{head}</th>' for head, num in heads)
    sort = ' data-sortable="rankings"' if sortable else ""
    return (
        f'<div class="table-scroll" role="region" aria-label="{escape(label)}" tabindex="0">'
        f'<table class="movers-table"{sort}><thead><tr>{columns}</tr></thead>'
        f'<tbody>{"".join(body)}</tbody></table></div>'
    )


def _school_href(school_slug: str, era: str = "") -> str:
    params: dict[str, str] = {"school": school_slug}
    if era:
        params["era"] = era
    return f"{_PATH}?{urlencode(params)}"


def _year_href(year: int) -> str:
    return f"{_PATH}?{urlencode({'year': str(year)})}"


def _view_href(view: str, era: str = "") -> str:
    params: dict[str, str] = {}
    if view and view != "overview":
        params["view"] = view
    if era:
        params["era"] = era
    return f"{_PATH}?{urlencode(params)}" if params else _PATH


def _mark_map(con: sqlite3.Connection) -> dict[int, str | None]:
    return {
        int(row[0]): row[1]
        for row in con.execute("SELECT program_id, mark_path FROM programs WHERE mark_path IS NOT NULL")
    }


def _school_cell(row: sqlite3.Row, marks: dict[int, str | None], *, era: str = "") -> str:
    mark = marks.get(int(row["cfb_program_id"])) or marks.get(int(row["cbb_program_id"]))
    return _team_label(row["name"], _school_href(row["school_slug"], era), mark)


def _sport_cell(sport: str, slug: str, year: int, rank: int, z: float) -> str:
    href = f"/{sport}/teams/{escape(slug)}/{year}"
    return f'<a href="{href}">#{rank}</a> ({_fmt_signed(z)})'


def _double_table(
    label: str,
    rows: list[sqlite3.Row],
    marks: dict[int, str | None],
    *,
    show_place: bool = True,
    show_year: bool = True,
    show_school: bool = True,
    show_lean: bool = True,
    show_status: bool = False,
    sortable: bool = False,
    era: str = "",
) -> str:
    if not rows:
        return "<p>No qualifying seasons match this selection.</p>"
    heads: list[tuple[str, bool]] = []
    if show_place:
        heads.append(("#", True))
    if show_year:
        heads.append(("Academic year", False))
    if show_school:
        heads.append(("School", False))
    if show_status:
        heads.append(("Status", False))
    heads.extend([
        ("Double score", True),
        ("Football (rank / z)", True),
        ("Basketball (rank / z)", True),
    ])
    if show_lean:
        heads.append(("Lean (CFB − CBB)", True))

    body: list[str] = []
    for place, r in enumerate(rows, 1):
        ay = int(r["academic_year"])
        ay_label = academic_year_label(ay)
        score = float(r["score"])
        cfb_z = float(r["cfb_z"])
        cbb_z = float(r["cbb_z"])
        lean = cfb_z - cbb_z
        status = "Final" if int(r["closed"]) else "Provisional"

        cells: list[str] = []
        if show_place:
            cells.append(f'<td class="num">{place}</td>')
        if show_year:
            yr_cell = f'<a href="{escape(_year_href(ay))}">{escape(ay_label)}</a>'
            cells.append(
                f'<th scope="row" data-sort-value="{ay}">{yr_cell}</th>'
                if not show_school
                else f'<td data-sort-value="{ay}">{yr_cell}</td>'
            )
        if show_school:
            cells.append(f'<th scope="row">{_school_cell(r, marks, era=era)}</th>')
        if show_status:
            cells.append(f'<td data-sort-value="{int(r["closed"])}">{status}</td>')
        cells.append(
            f'<td class="{_score_class(score)}" data-sort-value="{score:.6f}">'
            f"<strong>{_fmt_signed(score)}</strong></td>"
        )
        cells.append(
            f'<td class="num" data-sort-value="{cfb_z:.6f}">'
            f'{_sport_cell("cfb", r["cfb_slug"], int(r["cfb_year"]), int(r["cfb_rank"]), cfb_z)}</td>'
        )
        cells.append(
            f'<td class="num" data-sort-value="{cbb_z:.6f}">'
            f'{_sport_cell("cbb", r["cbb_slug"], int(r["cbb_year"]), int(r["cbb_rank"]), cbb_z)}</td>'
        )
        if show_lean:
            cells.append(
                f'<td class="{_score_class(lean)}" data-sort-value="{lean:.6f}">{_fmt_signed(lean)}</td>'
            )
        body.append("<tr>" + "".join(cells) + "</tr>")
    return _table(label, heads, body, sortable=sortable)


def _career_lean_table(
    label: str,
    rows: list[sqlite3.Row],
    marks: dict[int, str | None],
    *,
    era: str = "",
    sortable: bool = False,
) -> str:
    if not rows:
        return "<p>No schools meet the minimum closed-season count for this selection.</p>"
    heads = [
        ("#", True),
        ("School", False),
        ("Seasons", True),
        ("Lean (CFB − CBB)", True),
        ("Avg CFB z", True),
        ("Avg CBB z", True),
        ("Avg Double", True),
    ]
    body: list[str] = []
    for place, r in enumerate(rows, 1):
        lean = float(r["avg_lean"])
        cfb_z = float(r["avg_cfb_z"])
        cbb_z = float(r["avg_cbb_z"])
        avg_score = float(r["avg_score"])
        mark = marks.get(int(r["cfb_program_id"])) or marks.get(int(r["cbb_program_id"]))
        school_html = _team_label(r["name"], _school_href(r["school_slug"], era), mark)
        body.append(
            "<tr>"
            f'<td class="num">{place}</td>'
            f'<th scope="row">{school_html}</th>'
            f'<td class="num">{int(r["seasons"])}</td>'
            f'<td class="{_score_class(lean)}" data-sort-value="{lean:.6f}"><strong>{_fmt_signed(lean)}</strong></td>'
            f'<td class="num" data-sort-value="{cfb_z:.6f}">{_fmt_signed(cfb_z)}</td>'
            f'<td class="num" data-sort-value="{cbb_z:.6f}">{_fmt_signed(cbb_z)}</td>'
            f'<td class="{_score_class(avg_score)}" data-sort-value="{avg_score:.6f}">{_fmt_signed(avg_score)}</td>'
            "</tr>"
        )
    return _table(label, heads, body, sortable=sortable)


def _lookup_school(con: sqlite3.Connection, value: str) -> sqlite3.Row | None:
    key = value.strip().casefold()
    if not key:
        return None
    slug_key = _school_slug(value)
    rows = con.execute(
        "SELECT DISTINCT school_slug, name, cfb_program_id, cbb_program_id, cfb_slug, cbb_slug "
        "FROM double_years ORDER BY name COLLATE NOCASE"
    ).fetchall()
    for r in rows:
        if key in (str(r["school_slug"]).casefold(), str(r["name"]).casefold()):
            return r
    slug_matches = [r for r in rows if _school_slug(str(r["name"])) == slug_key]
    return slug_matches[0] if len(slug_matches) == 1 else None


def _school_datalist(con: sqlite3.Connection) -> str:
    rows = con.execute(
        "SELECT DISTINCT school_slug, name FROM double_years ORDER BY name COLLATE NOCASE"
    ).fetchall()
    options = "".join(
        f'<option value="{escape(str(r["school_slug"]))}">{escape(str(r["name"]))}</option>'
        for r in rows
    )
    return f'<datalist id="double-schools">{options}</datalist>'


def _era_choices(years: list[int]) -> list[tuple[str, str]]:
    decades = sorted({(y // 10) * 10 for y in years}, reverse=True)
    return [("", "All eras"), *((f"{d}s", f"{d}s") for d in decades)]


def _era_sql(era_value: str) -> tuple[str, list[int], str]:
    bounds = era_bounds(era_value)
    if bounds is None:
        return "", [], ""
    start, end = bounds
    if start > end:
        start, end = end, start
    label = f"{start}–{end}" if era_value.find("s") == -1 else era_value
    return " AND academic_year BETWEEN ? AND ?", [start, end], label


def _career_min_seasons(con: sqlite3.Connection, where_era: str, era_args: list[int]) -> int:
    row = con.execute(
        f"SELECT MAX(cnt) FROM (SELECT COUNT(*) AS cnt FROM double_years WHERE closed = 1{where_era} "
        "GROUP BY school_slug)",
        era_args,
    ).fetchone()
    max_cnt = int(row[0]) if row and row[0] is not None else 0
    return _CAREER_MIN_SEASONS if max_cnt >= _CAREER_MIN_SEASONS else 1


def _view_tabs(active_view: str, era: str = "") -> str:
    links = []
    for key, label in _VIEWS:
        href = _view_href(key, era)
        attr = ' aria-current="page"' if key == active_view else ""
        links.append(f'<a href="{escape(href)}"{attr}>{escape(label)}</a>')
    return f'<nav class="archive-nav" aria-label="Double views">{" · ".join(links)}</nav>'


def _how_section() -> str:
    return (
        '<section id="how"><h2>How it works</h2>'
        "<p>Each academic year pairs a school’s fall college football season (<code>Y</code>) with its "
        "immediately following men’s college basketball season (<code>Y+1</code>). For example, the "
        "<strong>2006–07</strong> academic year combines 2006 football with 2006–07 basketball. Schools must "
        "appear in both sports’ CORS rankings for that academic year to qualify.</p>"
        "<p>Because football and basketball CORS ratings sit on different scales, each season’s ratings are "
        "standardized within that sport and season into z-scores using the population standard deviation "
        "(<code>z = (rating − mean) / std</code>). A school’s <strong>Double score</strong> is the average "
        "of the two z-scores: <code>(cfb_z + cbb_z) / 2</code>. Its <strong>lean</strong> is "
        "<code>cfb_z − cbb_z</code>: positive values lean toward football, negative values lean toward basketball.</p>"
        "<p>All-time best, worst and lean leaderboards include only closed academic years where both the "
        "football and basketball seasons are final. In-progress academic years are marked provisional.</p></section>"
    )


def _render_empty(con: sqlite3.Connection, *, query_note: str = "") -> str:
    body = (
        "<h1>The Double</h1>"
        "<p>Cross-sport academic-year standings combining college football and men’s college basketball "
        "CORS ratings.</p>"
        f"{query_note}"
        "<p>No paired football and basketball seasons are available in this archive yet. Once both sports "
        "have overlapping academic-year rankings for matched schools, combined leaderboards and school "
        "histories will appear here.</p>"
        + _how_section()
    )
    return _layout(
        con,
        "The Double: Football + Basketball Academic-Year Ledger | SportsRank",
        body,
        sport_slug="",
        active="double",
        canonical_path=_PATH,
        description=(
            "Cross-sport academic-year college football and men’s basketball standings, "
            "combining within-season CORS z-scores across matched programs."
        ),
        breadcrumbs=[("/", "SportsRank"), (_PATH, "The Double")],
        related_nav=[
            ("/cfb", "Football rankings"),
            ("/cbb", "Basketball rankings"),
            ("/cfb/records", "Football records"),
            ("/cbb/records", "Basketball records"),
        ],
    )


def render_double(con: sqlite3.Connection, query: dict[str, str]) -> str:
    """Render the cross-sport /double ledger page with school/year/era/view filters."""
    if not has_double_table(con):
        return _render_empty(con)

    year_rows = con.execute(
        "SELECT academic_year, MIN(closed) AS is_closed, COUNT(*) AS schools "
        "FROM double_years GROUP BY academic_year ORDER BY academic_year DESC"
    ).fetchall()
    if not year_rows:
        return _render_empty(con)

    marks = _mark_map(con)
    available_years = [int(r["academic_year"]) for r in year_rows]
    year_meta = {int(r["academic_year"]): (int(r["is_closed"]), int(r["schools"])) for r in year_rows}

    raw_view = query.get("view", "").strip().casefold()
    view = raw_view if raw_view in _VIEW_KEYS else "overview"
    raw_year = query.get("year", "").strip()
    selected_year: int | None = None
    if raw_year.isascii() and raw_year.isdigit() and int(raw_year) in year_meta:
        selected_year = int(raw_year)
    raw_era = query.get("era", "").strip()
    where_era, era_args, era_label = _era_sql(raw_era)
    era_value = raw_era if era_label else ""
    raw_school = query.get("school", "").strip()
    school_row = _lookup_school(con, raw_school) if raw_school else None

    year_choices: list[tuple[str, str]] = [("", "All years")]
    for y in available_years:
        is_closed, _ = year_meta[y]
        lbl = academic_year_label(y) + ("" if is_closed else " (provisional)")
        year_choices.append((str(y), lbl))

    era_choices = _era_choices(available_years)
    if era_value and not any(k == era_value for k, _ in era_choices):
        era_choices.append((era_value, era_label))

    controls = [
        select("view", "View", list(_VIEWS), view),
        select("year", "Academic year", year_choices, str(selected_year) if selected_year is not None else ""),
        select("era", "Era", era_choices, era_value),
        field("school", "School", raw_school, listing="double-schools"),
    ]

    earliest_label = academic_year_label(available_years[-1])
    latest_label = academic_year_label(available_years[0])
    total_schools = con.execute("SELECT COUNT(DISTINCT school_slug) FROM double_years").fetchone()[0]
    total_pairs = con.execute("SELECT COUNT(*) FROM double_years").fetchone()[0]

    active_tab = "" if (school_row is not None or selected_year is not None) else view
    content = [
        "<h1>The Double</h1>",
        "<p>The academic-year ledger pairing fall college football (<code>Y</code>) with winter–spring "
        "men’s college basketball (<code>Y+1</code>) by within-season CORS z-score. "
        f"{total_schools:,} matched schools across {len(available_years):,} academic years "
        f"({escape(earliest_label)} to {escape(latest_label)}; {total_pairs:,} paired seasons).</p>",
        _view_tabs(active_tab, era_value),
        form(_PATH, controls, "Show"),
        _school_datalist(con),
    ]

    sortable = False
    era_suffix = f" ({escape(era_label)})" if era_label else ""

    if raw_school and school_row is None:
        content.append(f"<p>No matched school matches “{escape(raw_school)}”.</p>")
    elif school_row is not None:
        slug = str(school_row["school_slug"])
        name = str(school_row["name"])
        rows = con.execute(
            f"SELECT * FROM double_years WHERE school_slug = ?{where_era} ORDER BY academic_year DESC",
            (slug, *era_args),
        ).fetchall()
        closed_rows = [r for r in rows if int(r["closed"]) == 1]
        stat_rows = closed_rows or rows
        open_count = len(rows) - len(closed_rows)

        links = (
            f'<p><a href="/cfb/teams/{escape(str(school_row["cfb_slug"]))}">{escape(name)} football history</a> · '
            f'<a href="/cbb/teams/{escape(str(school_row["cbb_slug"]))}">{escape(name)} basketball history</a></p>'
        )
        if stat_rows:
            avg_score = sum(float(r["score"]) for r in stat_rows) / len(stat_rows)
            avg_lean = sum(float(r["cfb_z"]) - float(r["cbb_z"]) for r in stat_rows) / len(stat_rows)
            best_row = max(stat_rows, key=lambda r: float(r["score"]))
            best_ay = academic_year_label(int(best_row["academic_year"]))
            scope_note = "closed seasons" if closed_rows else "provisional seasons"
            stats_html = (
                '<div class="season-stats">'
                f'<div><small>Paired years</small><strong>{len(rows)}</strong>'
                f'<p>{len(closed_rows)} final{f", {open_count} provisional" if open_count else ""}</p></div>'
                f'<div><small>Avg Double ({scope_note})</small><strong>{_fmt_signed(avg_score)}</strong>'
                f"<p>Combined z-score</p></div>"
                f'<div><small>Best Double</small><strong>{_fmt_signed(float(best_row["score"]))}</strong>'
                f"<p>{escape(best_ay)}</p></div>"
                f'<div><small>Program lean</small><strong>{escape(_lean_label(avg_lean))}</strong>'
                f"<p>{_fmt_signed(avg_lean)} (CFB − CBB)</p></div>"
                "</div>"
            )
        else:
            stats_html = ""

        chart_html = ""
        if len(rows) >= 2:
            histories = {
                "Double score": {int(r["academic_year"]): float(r["score"]) for r in rows},
                "Football z": {int(r["academic_year"]): float(r["cfb_z"]) for r in rows},
                "Basketball z": {int(r["academic_year"]): float(r["cbb_z"]) for r in rows},
            }
            chart_html = season_figure(f"{name} Double z-score history", "z-score", histories)

        sortable = bool(rows)
        provisional_note = (
            '<p class="edition">Includes provisional in-progress academic year</p>' if open_count else ""
        )
        content.append(
            _panel(
                "school-history",
                f"{name}: career Double history{era_suffix}",
                links
                + provisional_note
                + stats_html
                + chart_html
                + _double_table(
                    f"{name} Double history",
                    rows,
                    marks,
                    show_place=False,
                    show_year=True,
                    show_school=False,
                    show_lean=True,
                    show_status=True,
                    sortable=True,
                    era=era_value,
                ),
                f"Every academic year in which {escape(name)} was ranked in both FBS football and Division I basketball.",
            )
        )
    elif selected_year is not None:
        is_closed, count = year_meta[selected_year]
        ay_label = academic_year_label(selected_year)
        rows = con.execute(
            "SELECT * FROM double_years WHERE academic_year = ? ORDER BY score DESC, name COLLATE NOCASE",
            (selected_year,),
        ).fetchall()
        sortable = True
        badge = (
            f'<p class="edition">Provisional · {escape(ay_label)} in progress · excluded from all-time closed tables</p>'
            if not is_closed
            else f'<p class="edition">Final · {escape(ay_label)} · {count:,} matched schools</p>'
        )
        content.append(
            _panel(
                "year-standings",
                f"{ay_label} Double standings" + ("" if is_closed else " (Provisional)"),
                badge
                + _double_table(
                    f"{ay_label} Double standings",
                    rows,
                    marks,
                    show_year=False,
                    show_school=True,
                    show_lean=True,
                    sortable=True,
                ),
                "Sorted by combined z-score. Select a column heading to re-sort.",
            )
        )
    elif view == "best":
        rows = con.execute(
            f"SELECT * FROM double_years WHERE closed = 1{where_era} "
            "ORDER BY score DESC, academic_year DESC, name COLLATE NOCASE LIMIT ?",
            (*era_args, _LEADERBOARD_ROWS),
        ).fetchall()
        sortable = bool(rows)
        content.append(
            _panel(
                "best-doubles",
                f"All-time best doubles{era_suffix}",
                _double_table(
                    "All-time best doubles",
                    rows,
                    marks,
                    sortable=True,
                    era=era_value,
                ),
                "Highest combined football + basketball z-scores across closed academic years.",
            )
        )
    elif view == "worst":
        rows = con.execute(
            f"SELECT * FROM double_years WHERE closed = 1{where_era} "
            "ORDER BY score ASC, academic_year DESC, name COLLATE NOCASE LIMIT ?",
            (*era_args, _LEADERBOARD_ROWS),
        ).fetchall()
        sortable = bool(rows)
        content.append(
            _panel(
                "worst-doubles",
                f"All-time worst doubles{era_suffix}",
                _double_table(
                    "All-time worst doubles",
                    rows,
                    marks,
                    sortable=True,
                    era=era_value,
                ),
                "Lowest combined football + basketball z-scores across closed academic years.",
            )
        )
    elif view == "lean":
        min_seasons = _career_min_seasons(con, where_era, era_args)
        fb_single = con.execute(
            f"SELECT * FROM double_years WHERE closed = 1{where_era} "
            "ORDER BY (cfb_z - cbb_z) DESC, score DESC, academic_year DESC, name COLLATE NOCASE LIMIT ?",
            (*era_args, _LEAN_ROWS),
        ).fetchall()
        bb_single = con.execute(
            f"SELECT * FROM double_years WHERE closed = 1{where_era} "
            "ORDER BY (cfb_z - cbb_z) ASC, score DESC, academic_year DESC, name COLLATE NOCASE LIMIT ?",
            (*era_args, _LEAN_ROWS),
        ).fetchall()
        career_query = (
            "SELECT school_slug, name, MIN(cfb_program_id) AS cfb_program_id, MIN(cbb_program_id) AS cbb_program_id, "
            "COUNT(*) AS seasons, AVG(cfb_z - cbb_z) AS avg_lean, AVG(cfb_z) AS avg_cfb_z, "
            "AVG(cbb_z) AS avg_cbb_z, AVG(score) AS avg_score "
            f"FROM double_years WHERE closed = 1{where_era} "
            "GROUP BY school_slug, name HAVING COUNT(*) >= ? "
        )
        fb_career = con.execute(
            career_query + "ORDER BY avg_lean DESC, seasons DESC, name COLLATE NOCASE LIMIT ?",
            (*era_args, min_seasons, _LEAN_ROWS),
        ).fetchall()
        bb_career = con.execute(
            career_query + "ORDER BY avg_lean ASC, seasons DESC, name COLLATE NOCASE LIMIT ?",
            (*era_args, min_seasons, _LEAN_ROWS),
        ).fetchall()
        sortable = bool(fb_career or bb_career or fb_single or bb_single)
        season_req = (
            f"Schools with at least {min_seasons} closed paired academic years."
            if min_seasons > 1
            else "All schools with closed paired academic years."
        )
        content.append(
            '<div class="movers-grid">'
            + _panel(
                "career-football-schools",
                f"Career football schools{era_suffix}",
                _career_lean_table("Career football schools", fb_career, marks, era=era_value, sortable=True),
                f"Highest career average (cfb_z − cbb_z). {season_req}",
            )
            + _panel(
                "career-basketball-schools",
                f"Career basketball schools{era_suffix}",
                _career_lean_table("Career basketball schools", bb_career, marks, era=era_value, sortable=True),
                f"Most negative career average (cfb_z − cbb_z). {season_req}",
            )
            + "</div>"
            + '<div class="movers-grid">'
            + _panel(
                "single-football-lean",
                f"Most football-heavy years{era_suffix}",
                _double_table("Most football-heavy years", fb_single, marks, era=era_value, sortable=True),
                "Biggest positive single-year gap between football z-score and basketball z-score.",
            )
            + _panel(
                "single-basketball-lean",
                f"Most basketball-heavy years{era_suffix}",
                _double_table("Most basketball-heavy years", bb_single, marks, era=era_value, sortable=True),
                "Biggest single-year advantage for basketball over football.",
            )
            + "</div>"
        )
    else:
        # Overview: Current academic year + All-time Best / Worst + Football vs Basketball preview.
        if not era_value:
            latest_year = available_years[0]
            latest_closed, latest_count = year_meta[latest_year]
            latest_ay_label = academic_year_label(latest_year)
            current_rows = con.execute(
                "SELECT * FROM double_years WHERE academic_year = ? "
                "ORDER BY score DESC, name COLLATE NOCASE LIMIT ?",
                (latest_year, _OVERVIEW_ROWS),
            ).fetchall()
            badge = (
                f'<p class="edition">Provisional · {escape(latest_ay_label)} in progress · '
                f"{latest_count:,} matched schools</p>"
                if not latest_closed
                else f'<p class="edition">Final · {escape(latest_ay_label)} · {latest_count:,} matched schools</p>'
            )
            content.append(
                _panel(
                    "current-year",
                    f"{latest_ay_label} Double leaders" + ("" if latest_closed else " (Provisional)"),
                    badge
                    + _double_table(
                        f"{latest_ay_label} Double leaders",
                        current_rows,
                        marks,
                        show_year=False,
                        show_school=True,
                        show_lean=True,
                    )
                    + f'<p><a href="{escape(_year_href(latest_year))}">Full {escape(latest_ay_label)} table '
                    f"({latest_count:,} schools)</a></p>",
                    "Combined football + basketball standings for the current academic year.",
                )
            )

        best_rows = con.execute(
            f"SELECT * FROM double_years WHERE closed = 1{where_era} "
            "ORDER BY score DESC, academic_year DESC, name COLLATE NOCASE LIMIT ?",
            (*era_args, _OVERVIEW_ROWS),
        ).fetchall()
        worst_rows = con.execute(
            f"SELECT * FROM double_years WHERE closed = 1{where_era} "
            "ORDER BY score ASC, academic_year DESC, name COLLATE NOCASE LIMIT ?",
            (*era_args, _OVERVIEW_ROWS),
        ).fetchall()
        content.append(
            _panel(
                "best-doubles",
                f"All-time best doubles{era_suffix}",
                _double_table("All-time best doubles", best_rows, marks, era=era_value)
                + f'<p><a href="{escape(_view_href("best", era_value))}">Top {_LEADERBOARD_ROWS} best doubles</a></p>',
                "Closed academic years with the highest average of football and basketball CORS z-scores.",
            )
            + _panel(
                "worst-doubles",
                f"All-time worst doubles{era_suffix}",
                _double_table("All-time worst doubles", worst_rows, marks, era=era_value)
                + f'<p><a href="{escape(_view_href("worst", era_value))}">Worst {_LEADERBOARD_ROWS} doubles</a></p>',
                "Closed academic years with the lowest combined z-scores across both sports.",
            )
        )

        min_seasons = _career_min_seasons(con, where_era, era_args)
        career_query = (
            "SELECT school_slug, name, MIN(cfb_program_id) AS cfb_program_id, MIN(cbb_program_id) AS cbb_program_id, "
            "COUNT(*) AS seasons, AVG(cfb_z - cbb_z) AS avg_lean, AVG(cfb_z) AS avg_cfb_z, "
            "AVG(cbb_z) AS avg_cbb_z, AVG(score) AS avg_score "
            f"FROM double_years WHERE closed = 1{where_era} "
            "GROUP BY school_slug, name HAVING COUNT(*) >= ? "
        )
        fb_career = con.execute(
            career_query + "ORDER BY avg_lean DESC, seasons DESC, name COLLATE NOCASE LIMIT 10",
            (*era_args, min_seasons),
        ).fetchall()
        bb_career = con.execute(
            career_query + "ORDER BY avg_lean ASC, seasons DESC, name COLLATE NOCASE LIMIT 10",
            (*era_args, min_seasons),
        ).fetchall()
        content.append(
            '<div class="movers-grid">'
            + _panel(
                "football-schools",
                f"Football schools{era_suffix}",
                _career_lean_table("Football schools", fb_career, marks, era=era_value),
                f"Biggest career football advantage (cfb_z − cbb_z, min {min_seasons} closed years).",
            )
            + _panel(
                "basketball-schools",
                f"Basketball schools{era_suffix}",
                _career_lean_table("Basketball schools", bb_career, marks, era=era_value),
                f"Biggest career basketball advantage (cfb_z − cbb_z, min {min_seasons} closed years).",
            )
            + "</div>"
            + f'<p><a href="{escape(_view_href("lean", era_value))}">Full football vs. basketball lean tables '
            "(career &amp; single-year)</a></p>"
        )

    content.append(_how_section())
    return _layout(
        con,
        "The Double: Football + Basketball Academic-Year Ledger | SportsRank",
        "".join(content),
        sport_slug="",
        active="double",
        sortable=sortable,
        canonical_path=_PATH,
        description=(
            "Cross-sport academic-year college football and men’s basketball standings, "
            "all-time best and worst doubles, and football vs. basketball school lean."
        ),
        breadcrumbs=[("/", "SportsRank"), (_PATH, "The Double")],
        related_nav=[
            ("/cfb", "Football rankings"),
            ("/cbb", "Basketball rankings"),
            ("/cfb/records", "Football records"),
            ("/cbb/records", "Basketball records"),
        ],
    )
