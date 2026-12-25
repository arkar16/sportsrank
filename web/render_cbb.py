"""Dynamic server-side HTML renderer for CBB-specific pages (seasons index, progression, tournaments, current, NCAA champions)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from html import escape
import json
import re
import sqlite3
import zlib
from zoneinfo import ZoneInfo

from .bracket_format import basketball_bracket_link
from .render import (
    _checkpoint_url, _game_score, _layout, _live_slate, _mark_img, _season_team_directory,
    _team_label, _updated_time, game_card_path, plural, sport_crumbs,
)
from .render_brackets import champion_odds
from .render_conferences import conference_slug
from .render_excitement import format_aev_html, format_bev_html

_EASTERN = ZoneInfo("America/New_York")
_MISSING = "—"
_NCAA_COVERAGE_URL = "https://api.collegebasketballdata.com/data-availability"
_SYNTHETIC_MIDNIGHT = re.compile(r"\s*[·,]\s*12:00\s*AM(?:\s*ET)?$", re.IGNORECASE)
_ANY_TIPOFF_TIME = re.compile(r"\s*[·,]\s*\d{1,2}:\d{2}\s*[AP]M(?:\s*ET)?$", re.IGNORECASE)


def _tournament_tipoff(tipoff: str, *, date_only: bool = False) -> tuple[str, bool]:
    """Return (display_label, has_time), stripping synthetic 12:00 AM times on date-only games."""
    text = str(tipoff or "").strip()
    if date_only:
        return _ANY_TIPOFF_TIME.sub("", text), False
    stripped = _SYNTHETIC_MIDNIGHT.sub("", text)
    if stripped != text:
        return stripped, False
    return text, bool(_ANY_TIPOFF_TIME.search(text))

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


SEASON_FINALS_KEY = "cbb_season_finals"


def count_season_finals(con: sqlite3.Connection, sport_id: int) -> dict[int, int]:
    """Count each basketball season's completed games between Division I teams."""
    return {year: count for year, count in con.execute(
        "SELECT sn.year, COUNT(*) FROM games g JOIN seasons sn USING(season_id) "
        "WHERE sn.sport_id = ? AND g.home_score IS NOT NULL AND g.away_score IS NOT NULL "
        "AND g.home_division = 'd1' AND g.away_division = 'd1' GROUP BY sn.year",
        (sport_id,),
    )}


def render_cbb_seasons_index(con: sqlite3.Connection) -> str | None:
    sport = con.execute("SELECT * FROM sports WHERE slug = 'cbb'").fetchone()
    if sport is None:
        return None
    seasons = con.execute(
        """
        SELECT sn.season_id, sn.year, sn.label, sn.latest_checkpoint,
               (SELECT COUNT(*) FROM checkpoints cp WHERE cp.season_id = sn.season_id AND cp.code LIKE 'W%') AS wk_count,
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
    # Counting reads every basketball game, so the export stores the result with the release.
    stored = con.execute("SELECT value FROM meta WHERE key = ?", (SEASON_FINALS_KEY,)).fetchone()
    finals = ({int(year): count for year, count in json.loads(stored[0]).items()} if stored
              else count_season_finals(con, sport["sport_id"]))
    rows = "".join(
        f'<tr><td><a href="/cbb/seasons/{s["year"]}">{escape(s["label"])}</a></td>'
        f'<td class="num">{s["team_count"]}</td>'
        f'<td class="num">{s["wk_count"]}</td>'
        f'<td class="num">{finals.get(s["year"], 0):,}</td>'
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
        "Men’s College Basketball Season Archive | SportsRank",
        body,
        active="cbb",
        body_class="archive-content",
        extra_css=("/cfb/assets/report-pages.css",),
        sport_slug="cbb",
        canonical_path="/cbb/seasons",
        description=(f"{plural(len(seasons), 'men’s Division I basketball season')}"
                     + (f", {seasons[-1]['label']} to {seasons[0]['label']}," if len(seasons) > 1 else f", {seasons[0]['label']},")
                     + " with team counts, weekly CORS rankings, completed games and forecast reports."),
        breadcrumbs=sport_crumbs("cbb", ("/cbb/seasons", "Seasons")),
    )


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

    nav_links = [f'<a href="{_checkpoint_url("cbb", year, c["code"])}">{escape(c["label"])}</a>' for c in cps]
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
            canonical_path=f"/cbb/seasons/{year}/progression",
            description=(f"{label} men’s basketball CORS ranking progression: weekly ratings and ranks for "
                         f"{plural(len(roster), 'team')} across {plural(len(cps), 'checkpoint')}."),
            breadcrumbs=sport_crumbs(
                "cbb", (f"/cbb/seasons/{year}", f"{label} season"), (f"/cbb/seasons/{year}/progression", "Ranking progression")
            ),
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
    if cp["code"] == "LIVE":
        games = _live_slate(con, season["season_id"], cp["cutoff_utc"])
    else:
        wk = int(cp["code"][1:]) if cp["code"].startswith("W") else 0
        games = con.execute(
            "SELECT * FROM games WHERE season_id = ? AND week = ? AND home_division = 'd1' AND away_division = 'd1' "
            "ORDER BY start_utc ASC, game_id ASC",
            (season["season_id"], wk),
        ).fetchall()
        if any(g["home_handicap"] is not None for g in games):
            games = [g for g in games if g["home_handicap"] is not None or g["status"] == "cancelled"]
    team_links, marks = _season_team_directory(con, season["season_id"])
    latest_ed = con.execute(
        "SELECT slug FROM editions WHERE sport_id = ? ORDER BY slug DESC LIMIT 1",
        (sport["sport_id"],),
    ).fetchone()

    def _tcell(name: str) -> str:
        return _team_label(name, team_links.get(name), marks.get(name))

    has_exc = any(g["bev"] is not None for g in games)
    tr_list = []
    for g in games:
        when = g["tipoff_label"] or g["game_date"] or _MISSING
        if g["start_utc"]:
            try:
                dt = datetime.fromisoformat(g["start_utc"]).astimezone(_EASTERN)
                when = dt.strftime("%b %d, %Y") if (g["date_only"] or season["date_only"]) else dt.strftime("%b %d, %Y · %I:%M %p")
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
            if path := game_card_path(g, "cbb", year):
                pick_s = f'<a class="share-spread" href="{escape(path)}">{pick_s}</a>'
        score_s = _game_score(g)
        extra = ""
        if has_exc:
            bev_c = format_bev_html(g["bev"], g["bev_basis"], sport_slug="cbb")
            aev_c = format_aev_html(g["aev"], bool(g["aev_estimated"]), g["aev_evidence"], sport_slug="cbb")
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
    slate_label = "upcoming picks" if cp["code"] == "LIVE" else "weekly picks"
    body = (
        '<div class="sr-report">'
        f'<h1>{escape(season["label"])} men’s basketball forecasts</h1>'
        f'<p><a href="/cbb">Basketball record book</a> · <a href="/cbb/seasons/{year}">{escape(season["label"])} season</a>'
        f'{ed_link}</p>'
        f'<section id="forecasts"><h2>{escape(model)} {slate_label}</h2>'
        '<div class="table-scroll" tabindex="0"><table>'
        f'<thead><tr>{headers}</tr></thead><tbody>{"".join(tr_list)}</tbody></table></div>'
        + "</section></div>"
    )
    priced = sum(1 for g in games if g["home_handicap"] is not None)
    return _layout(
        con,
        f'{season["label"]} men’s basketball forecasts | SportsRank basketball',
        body,
        active="cbb",
        body_class="archive-content",
        extra_css=("/cfb/assets/report-pages.css",),
        sport_slug="cbb",
        canonical_path="/cbb/current",
        description=(f'{season["label"]} men’s basketball {slate_label} from {model}: CORS spreads for {priced} '
                     f"of {plural(len(games), 'Division I game')}, with tipoff times and excitement scores."
                     if games else f'{season["label"]} men’s basketball {slate_label} from {model}: CORS spreads, '
                     "tipoff times and excitement scores."),
        breadcrumbs=sport_crumbs("cbb", ("/cbb/current", "Forecasts")),
    )


def _pool_tournament_grades(model_sets):
    totals = {}
    for models in model_sets:
        for grade in models.get("grades", []):
            if len(grade) < 6:
                continue
            label, n, rmse, ratio, _, pick_ems = grade
            stats = totals.setdefault(label, [0, 0., 0, 0, 0])
            stats[0] += int(n)
            if rmse != _MISSING:
                stats[1] += models.get("sum_squared_errors", {}).get(label, float(rmse) ** 2 * int(n))
            if "/" in ratio:
                correct, picks = map(int, ratio.split("/"))
                stats[2] += correct
                stats[3] += picks
            stats[4] += int(pick_ems)
    return [
        (label, games, f"{(error / games) ** 0.5:.2f}" if games else _MISSING, f"{correct}/{picks}",
         f"{correct / picks:.1%}" if picks else _MISSING, pick_ems)
        for label, (games, error, correct, picks, pick_ems) in totals.items()
    ]


_TOURNAMENT_MODELS = {
    "CORS v1.1.0 · Monday": (
        "uses the current production basketball CORS ratings, frozen at the Monday checkpoint before the round."
    ),
    "Margin model · Monday": (
        "uses the older, pre-Kalman research benchmark at the same Monday cutoff. "
        "It rates teams by scoring margin adjusted for opponent strength."
    ),
    "Margin model · before tipoff": (
        "updates that same scoring-margin benchmark with results from earlier tournament games "
        "that tipped off more than six hours before this game."
    ),
}


def _tournament_method(grades, archived_method):
    labels = {grade[0] for grade in grades}
    notes = " ".join(f"<strong>{label}</strong> {note}" for label, note in _TOURNAMENT_MODELS.items() if label in labels)
    if "Margin model · Monday" in labels:
        # The research rows have more detailed cutoff descriptions below.
        archived_method = "<p>These forecasts reconstruct matchups after the tournament using results available at each cutoff.</p>"
    return archived_method + (f"<p>{notes}</p>" if notes else "")


def _tournament_grades(grades):
    grade_trs = "".join(
        "<tr>" + "".join(f"<td>{escape(str(c))}</td>" for c in gr) + "</tr>"
        for gr in grades
    )
    return (
        '<div class="table-scroll" tabindex="0"><table><thead><tr>'
        '<th scope="col">Model and cutoff</th><th scope="col">Games</th><th scope="col">RMSE (points)</th>'
        '<th scope="col">Correct / picks</th><th scope="col">Winner accuracy</th><th scope="col">Pick’ems</th>'
        f"</tr></thead><tbody>{grade_trs}</tbody></table></div>"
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

    entries = []
    model_sets, research_sets = [], {}
    for tr in trows:
        yr = int(tr["year"])
        rounds = json.loads(zlib.decompress(tr["games_json_zlib"]))
        gcount = sum(len(rnd["games"]) for rnd in rounds)
        models = json.loads(tr["models_json"])
        model_sets.append(models)
        entries.append((yr, gcount, {g[0]: g for g in models.get("grades", []) if len(g) >= 6}))
        if "Margin model · before tipoff" in models.get("models", []):
            research_sets[yr] = models

    # One winner-accuracy column per model, in the order models first appear.
    labels = list(dict.fromkeys(label for _, _, grades in reversed(entries) for label in grades))
    champions = {int(r["year"]): r["winner"] for r in con.execute(
        "SELECT year, winner FROM ncaa_champions WHERE sport_id = ?", (sport["sport_id"],))}
    programs = {r["canonical_name"]: (r["slug"], r["mark_path"]) for r in con.execute(
        "SELECT p.canonical_name, p.slug, m.mark_path FROM programs p LEFT JOIN school_marks m "
        "ON m.sport_id = p.sport_id AND m.school_name = p.canonical_name WHERE p.sport_id = ?",
        (sport["sport_id"],))}
    ranked = {tuple(pair) for pair in con.execute(
        "SELECT p.slug, sn.year FROM seasons sn JOIN checkpoints cp ON cp.season_id = sn.season_id "
        "AND cp.code = 'FINAL' JOIN rankings r USING(checkpoint_id) JOIN programs p USING(program_id) "
        "WHERE sn.sport_id = ?", (sport["sport_id"],))}
    list_rows = []
    for yr, gcount, grades in entries:
        winner = champions.get(yr)
        odds = champion_odds(con, yr)
        if winner is None:
            champion_cells = f'<td>{_MISSING}</td><td class="num">{_MISSING}</td>'
        else:
            slug, mark = programs.get(winner, (None, None))
            href = None if slug is None else f"/cbb/teams/{slug}/{yr}" if (slug, yr) in ranked else f"/cbb/teams/{slug}"
            team_cell = _team_label(winner, href, mark)
            if odds is not None and odds[0] == winner:
                chance = odds[1]
                shown = "<0.1%" if 0 < chance < .0005 else f"{chance:.1%}"
                odds_cell = f'<td class="num" title="{escape(odds[2])} CORS">{shown}</td>'
            else:
                odds_cell = f'<td class="num">{_MISSING}</td>'
            champion_cells = f"<td>{team_cell}</td>{odds_cell}"
        cells = [champion_cells]
        for label in labels:
            grade = grades.get(label)
            if grade is None or grade[4] == _MISSING:
                cells.append(f'<td class="num">{_MISSING}</td>')
            else:
                cells.append(f'<td class="num" title="{escape(grade[3])} correct">{escape(grade[4])}</td>')
        list_rows.append(
            f'<tr><td><a href="/cbb/tournaments/{yr}">{yr} tournament</a></td>'
            f'<td class="num">{gcount}</td>{"".join(cells)}</tr>'
        )
    accuracy_heads = "".join(f'<th scope="col">{escape(label)} winner accuracy</th>' for label in labels)

    coverage = ""
    if research_sets:
        years = ", ".join(f'<a href="/cbb/tournaments/{y}">{y}</a>' for y in sorted(research_sets))
        coverage = ('<h2>Models on the same tournament games</h2>'
                    f'<p>Retained Monday and pre-tipoff research forecasts cover {years}. '
                    'All models in this comparison use those finals.</p>'
                    + _tournament_grades(_pool_tournament_grades(research_sets.values())))
    pooled = _pool_tournament_grades(model_sets)
    body = (
        '<div class="sr-report sr-report-index">'
        "<h1>March Madness picks and results</h1>"
        f'<p>{basketball_bracket_link(sport["current_season"])}</p>'
        '<div class="table-scroll" tabindex="0"><table><thead><tr>'
        f'<th scope="col">Men’s NCAA tournament</th><th scope="col">Games</th>'
        '<th scope="col">Champion</th><th scope="col">Champion’s pre-tournament title odds</th>'
        f'{accuracy_heads}'
        f'</tr></thead><tbody>{"".join(list_rows)}</tbody></table></div>'
        "<p>Title odds use the champion’s CORS rating at the last checkpoint before the tournament, "
        "with exact odds over every possible matchup in the actual bracket on neutral courts. Odds appear "
        "from 1985 onward when the archived games cover the whole field. Winner accuracy is the share of "
        "each tournament’s games, "
        "excluding pick’ems, where the model picked the winner.</p>"
        "<h2>Across tournaments</h2>"
        "<p>RMSE measures margin error in points. Lower is better. Winner accuracy counts games with a predicted winner.</p>"
        + _tournament_method(pooled, trows[0]["method_html"])
        + _tournament_grades(pooled)
        + coverage + "</div>"
    )
    tournament_years = [yr for yr, _, _ in entries]
    return _layout(
        con,
        "March Madness picks and results | SportsRank basketball",
        body,
        active="tournaments",
        body_class="archive-content",
        extra_css=("/cfb/assets/report-pages.css",),
        sport_slug="cbb",
        canonical_path="/cbb/tournaments",
        description=(f"CORS picks and results for {plural(len(tournament_years), 'men’s NCAA tournament')}, "
                     f"{min(tournament_years)}–{max(tournament_years)}, with champions’ title odds and model winner accuracy."
                     if tournament_years else "CORS picks and results for the men’s NCAA tournament."),
        breadcrumbs=sport_crumbs("cbb", ("/cbb/tournaments", "Tournaments")),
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
    slug_by_tid = {
        int(r["provider_id"]): r["slug"]
        for r in con.execute(
            "SELECT provider_id, slug FROM programs WHERE sport_id = ? AND provider_id IS NOT NULL",
            (row["sport_id"],),
        ).fetchall()
    }

    grades_tbl = _tournament_method(grades, row["method_html"]) + _tournament_grades(grades)

    round_nav = (
        '<nav aria-label="Tournament rounds"><p>'
        + " · ".join(f'<a href="#round-{i}">{escape(rnd["name"])}</a>' for i, rnd in enumerate(rounds, 1))
        + "</p></nav>"
    )

    season_row = con.execute(
        "SELECT date_only FROM seasons WHERE sport_id = ? AND year = ?",
        (row["sport_id"], year),
    ).fetchone()
    season_date_only = bool(season_row["date_only"]) if season_row is not None else False

    round_sections = []
    for i, rnd in enumerate(rounds, 1):
        r_rows = []
        round_has_time = False
        for g in rnd["games"]:
            sides = []
            for side in (g["away"], g["home"]):
                name = side["team"]
                tid = side.get("team_id")
                href = f"/cbb/teams/{slug_by_tid.get(int(tid), tid)}/{year}" if tid is not None else None
                pts = side.get("points")
                pts_s = f" {pts}" if pts is not None else ""
                sides.append(f"{_team_label(name, href, marks.get(name))}{pts_s}")
            when, has_time = _tournament_tipoff(
                g.get("tipoff", ""),
                date_only=season_date_only or bool(g.get("date_only")),
            )
            round_has_time = round_has_time or has_time
            pick_cells = "".join(f"<td>{escape(p)}</td>" for p in g["picks"])
            r_rows.append(f'<tr><td>{escape(when)}</td><td>{"<br>".join(sides)}</td>{pick_cells}</tr>')
        first_col = "Tipoff (Eastern)" if round_has_time else "Date"
        heads = (
            f'<th scope="col">{first_col}</th><th scope="col">Final score</th>'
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
        f'{grades_tbl}{round_nav}{"".join(round_sections)}</div>'
    )
    game_count = sum(len(rnd["games"]) for rnd in rounds)
    return (
        _layout(
            con,
            f"{year} March Madness picks and results | SportsRank basketball",
            body,
            active="tournaments",
            body_class="archive-content",
            extra_css=("/cfb/assets/report-pages.css",),
            sport_slug="cbb",
            canonical_path=f"/cbb/tournaments/{year}",
            description=(f"{year} men’s NCAA tournament: picks from {plural(len(models), 'model')} "
                         f"and final scores for {plural(game_count, 'game')} across {plural(len(rounds), 'round')}, "
                         "with winner accuracy."),
            breadcrumbs=sport_crumbs("cbb", ("/cbb/tournaments", "Tournaments"), (f"/cbb/tournaments/{year}", str(year))),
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
    latest = rows[-1]
    return _layout(
        con,
        "NCAA tournament champions | SportsRank",
        body,
        active="cbb",
        related_nav=related,
        sport_slug="cbb",
        sortable=True,
        canonical_path="/cbb/history/ncaa-champions",
        description=(f"Every men’s NCAA tournament champion and runner-up with records and title-game scores, "
                     f"{_season_label(int(rows[0]['year']))} to {_season_label(int(latest['year']))}. "
                     f"Latest: {latest['winner']}."),
        breadcrumbs=sport_crumbs("cbb", ("/cbb/history/ncaa-champions", "NCAA tournament champions")),
    )
