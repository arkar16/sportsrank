"""All-time closing-season leaderboards and era comparisons for both sports."""

from html import escape
from itertools import zip_longest

from .archive_charts import season_figure
from .archive_forms import conferences, era_bounds, field, form, lookup_program, select
from .render import _conference_slug, _fmt_num, _fmt_pct, _layout, sport_crumbs
from .render_conferences import _sortable_table, _UNAFFILIATED

_TITLES = {
    "peak": "Peak single-season CORS ratings",
    "sos": "Toughest schedules (played SOS)",
    "streaks": "Longest final-ranking streaks",
    "turnarounds": "Biggest single-season turnarounds",
    "conferences": "Most dominant conference seasons",
}
_STREAKS = ("rank_1", "top_10", "top_25")


def _team_link(slug, row, year):
    return f'<a href="/{slug}/teams/{escape(row["slug"])}/{year}">{escape(row["canonical_name"])}</a>'


def _team_seasons(con, slug, key, where, args, limit):
    minimum = 8 if slug == "cfb" else 20
    if key == "sos":
        where += " AND r.played_games>=? AND r.played_sos IS NOT NULL"
        args = [*args, minimum]
    elif key == "turnarounds":
        where += " AND r.cors_delta>0"
    measure = {"peak": "closing_cors", "sos": "played_sos", "turnarounds": "cors_delta"}[key]
    result = con.execute(f"""
        SELECT r.*, p.slug, p.canonical_name FROM season_records_summary r JOIN programs p USING(program_id)
        WHERE {where} ORDER BY r.{measure} DESC, r.year DESC, p.canonical_name LIMIT ?
    """, (*args, limit))
    columns = {
        "peak": ["Closing CORS", "Final rank", "Record", "Played SOS"],
        "sos": ["Played SOS", "Rated opponents / games", "Record", "Closing CORS"],
        "turnarounds": ["Prior season", "Prior CORS", "Closing CORS", "ΔCORS"],
    }
    rows = []
    for place, r in enumerate(result, 1):
        year = r["year"]
        if key == "peak":
            cells = [_fmt_num(r["closing_cors"]), f'#{r["closing_rank"]}', escape(r["record_text"]), _fmt_num(r["played_sos"])]
        elif key == "sos":
            cells = [_fmt_num(r["played_sos"]), f'{r["rated_opponents"]} / {r["played_games"]}',
                     escape(r["record_text"]), _fmt_num(r["closing_cors"])]
        else:
            prev = r["prev_year"]
            cells = [f'<a href="/{slug}/teams/{escape(r["slug"])}/{prev}">{prev}</a>',
                     _fmt_num(r["prev_cors"]), _fmt_num(r["closing_cors"]), f'{r["cors_delta"]:+.2f}']
        rows.append(f'<tr><td>{place}</td><th scope="row">{_team_link(slug, r, year)}</th><td>{year}</td>'
                    + "".join(f'<td class="num">{v}</td>' for v in cells) + "</tr>")
    if not rows:
        return "<p>No qualifying team seasons.</p>"
    note = ""
    if key == "sos":
        note = (f"<p>At least {minimum} completed games. Each game against a rated opponent contributes "
                "that opponent’s final CORS once.</p>")
    if key == "turnarounds":
        note = "<p>Change from the previous calendar season. Filters apply to the season of the improvement.</p>"
    return note + _sortable_table(_TITLES[key], ["Place", "Team", "Season", *columns[key]], rows)


def _conference_seasons(con, slug, where, args, limit):
    result = con.execute(f"""
        SELECT * FROM conference_season_records r
        WHERE {where} AND r.team_count>=4 AND r.conference NOT IN ({','.join('?' for _ in _UNAFFILIATED)})
        ORDER BY r.mean_cors DESC, r.year DESC, r.conference LIMIT ?
    """, (*args, *sorted(_UNAFFILIATED), limit))
    rows = []
    for place, r in enumerate(result, 1):
        name, year = r["conference"], r["year"]
        rows.append(f'<tr><td>{place}</td><th scope="row"><a href="/{slug}/conferences/{_conference_slug(name)}/{year}">'
                    f'{escape(name)}</a></th><td>{year}</td><td>{r["team_count"]}</td>'
                    f'<td>{r["mean_cors"]:.2f}</td><td>{r["top_cors"]:.2f}</td><td>{_fmt_pct(r["ooc_win_pct"])}</td></tr>')
    if not rows:
        return "<p>No qualifying conference seasons.</p>"
    return "<p>Conferences with at least four rated teams. Out-of-conference ties count as half a win.</p>" + _sortable_table(
        _TITLES["conferences"], ["Place", "Conference", "Season", "Teams", "Mean CORS", "Top CORS", "OOC win %"], rows
    )


def _streak_table(con, slug, sid, where, args, limit, *, filtered):
    if filtered:
        # Trim each run to the selected seasons. Membership can change and change
        # back, so the remaining years can form multiple distinct runs.
        runs = f"""
            SELECT program_id, kind, MIN(year) AS start_year, MAX(year) AS end_year,
                   COUNT(*) AS length, MAX(closing_cors) AS peak_cors
            FROM (
                SELECT r.program_id, k.kind, r.year, r.closing_cors, r.year - ROW_NUMBER() OVER (
                    PARTITION BY r.program_id,k.kind ORDER BY r.year) AS run
                FROM season_records_summary r JOIN program_streaks k USING(sport_id, program_id)
                WHERE {where} AND r.year BETWEEN k.start_year AND k.end_year
            ) GROUP BY program_id, kind, run
        """
    else:
        runs = "SELECT * FROM program_streaks WHERE sport_id=?"
    rows = con.execute(f"""
        WITH runs AS ({runs}), placed AS (
            SELECT r.*, p.slug, p.canonical_name, ROW_NUMBER() OVER (
                PARTITION BY kind ORDER BY length DESC, peak_cors DESC, end_year DESC, p.canonical_name
            ) AS place
            FROM runs r JOIN programs p USING(program_id)
        ) SELECT * FROM placed WHERE place<=? ORDER BY place
    """, (*args, limit))
    last_final = con.execute("SELECT MAX(year) FROM seasons WHERE sport_id=? AND is_final=1 AND is_ranked=1",
                             (sid,)).fetchone()[0]
    by_kind = {kind: [] for kind in _STREAKS}
    for r in rows:
        start, end = r["start_year"], r["end_year"]
        span = str(start) if start == end else f"{start}–{end}"
        active = " · active" if end == last_final else ""
        by_kind[r["kind"]].append(
            f'{_team_link(slug, r, end)} · {r["length"]} {"season" if r["length"] == 1 else "seasons"}'
            f'<br>{span}{active} · peak {r["peak_cors"]:.2f}'
        )
    lines = [
        f'<tr><th scope="row">{place}</th>' + "".join(f"<td>{cell}</td>" for cell in cells) + "</tr>"
        for place, cells in enumerate(zip_longest(*by_kind.values(), fillvalue="—"), 1)
    ]
    if not lines:
        return "<p>No qualifying final-ranking streaks.</p>"
    return (
        "<p>Each column ranks consecutive seasons independently. Active streaks reach the sport’s latest FINAL.</p>"
        + _sortable_table(_TITLES["streaks"], ["Place", "#1", "Top 10", "Top 25"], lines)
    )


def _overlay(con, sid, confs, query, where, args):
    teams, leagues = query.get("teams", "").strip(), query.get("conferences", "").strip()
    if not teams and not leagues:
        return ""
    heading = "<h2>Era trajectory</h2>"
    values = [item.strip() for item in (teams or leagues).split(",")]
    if (teams and leagues) or not 2 <= len(values) <= 5:
        return heading + "<p>Enter two to five teams or two to five conferences in one field.</p>"
    histories = {}
    for value in values:
        if teams:
            p = lookup_program(con, sid, value)
            if not p:
                return heading + f"<p>Unknown team “{escape(value)}”. Choose a ranked program in this sport.</p>"
            name = p["canonical_name"]
            history = con.execute(f"SELECT year,closing_cors FROM season_records_summary r "
                                  f"WHERE {where} AND program_id=? ORDER BY year", (*args, p["program_id"]))
        else:
            name = confs.get(_conference_slug(value))
            if not name:
                return heading + f"<p>Unknown conference “{escape(value)}”. Choose a conference in this sport.</p>"
            history = con.execute(f"SELECT year,mean_cors FROM conference_season_records r "
                                  f"WHERE {where} AND r.conference=? ORDER BY year", (*args, name))
        if name in histories:
            return heading + "<p>Choose distinct teams or conferences for the overlay.</p>"
        histories[name] = dict(history)
    measure = "Closing CORS" if teams else "Mean closing CORS"
    return heading + season_figure(f"{measure} by season", measure, histories)


def render_records(con, slug, query):
    sport = con.execute("SELECT sport_id,name FROM sports WHERE slug=?", (slug,)).fetchone()
    if not sport:
        return None
    sid = sport["sport_id"]
    confs = conferences(con, sid)
    selected = query.get("table", "all")
    limit = int(query["limit"]) if query.get("limit") in ("25", "50", "100") else 25
    era = query.get("era", "").strip()
    conference = _conference_slug(query.get("conference", ""))
    where, args = "r.sport_id=? AND r.is_final=1", [sid]
    if era and era != "all":
        where += " AND r.year BETWEEN ? AND ?"
        args.extend(era_bounds(era) or (1, 0))
    if conference and conference != "all":
        where += " AND r.conference=?"
        args.append(confs.get(conference))
    controls = [
        field("era", "Era (e.g. 1990s or 2000–2025)", era),
        select("conference", "Conference", [("all", "All conferences"), *confs.items()], conference or "all"),
        select("table", "Table", [("all", "All tables"), *_TITLES.items()], selected),
        select("limit", "Rows", [(n, n) for n in (25, 50, 100)], limit),
        "<fieldset><legend>Compare two to five teams or conferences</legend>"
        + field("teams", "Teams (comma-separated)", query.get("teams", ""))
        + " " + field("conferences", "Conferences (comma-separated)", query.get("conferences", "")) + "</fieldset>",
    ]
    body = [
        f"<h1>All-time season records</h1><p>{escape(sport['name'])} · Final rankings of completed seasons."
        + (" Basketball seasons use their ending year." if slug == "cbb" else "") + "</p>",
        form(f"/{slug}/records", controls, "Show records"),
        _overlay(con, sid, confs, query, where, args),
    ]
    if selected != "all" and selected not in _TITLES:
        body.append("<p>Choose a record table from the list.</p>")
    for key, title in _TITLES.items():
        if selected not in ("all", key):
            continue
        if key == "conferences":
            table = _conference_seasons(con, slug, where, args, limit)
        elif key == "streaks":
            table = _streak_table(con, slug, sid, where, args, limit, filtered=len(args) > 1)
        else:
            table = _team_seasons(con, slug, key, where, args, limit)
        body.append(f'<section id="{key}"><h2>{title}</h2>{table}</section>')
    # Table, era, conference, overlay and limit choices are filters on one record book.
    return _layout(con, f"All-time season records | {sport['name']} | SportsRank", "".join(body),
                   active="records", sport_slug=slug,
                   related_nav=[(f"/{slug}/games", "Most impactful games")],
                   canonical_path=f"/{slug}/records",
                   description=(f"All-time {sport['name'].lower()} season records by CORS: peak ratings, toughest "
                                "schedules, ranking streaks, turnarounds and the most dominant conference seasons."),
                   breadcrumbs=sport_crumbs(slug, (f"/{slug}/records", "All-time season records")))
