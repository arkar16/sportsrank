"""Build the versioned read-only SQLite serving database from offline archives."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import unicodedata
from urllib.parse import urljoin, urlsplit
import zlib
from zoneinfo import ZoneInfo

from lxml import html as lxml_html

from cbb.march_archive import METHOD, MODELS, _completed_games, _load_margins, pick_text
from cbb.record_book import _grade_row
from cfb.program_marks import program_logo_paths
from cfb.reference_archive import program_routes, read_archive

from .archive import (ARCHIVE_SCHEMA_VERSION, cancelled_game_ids, expand_basis, expand_evidence, expand_start,
                      game_names, postponed_game_ids, provisional_spreads, stores_rating_sources, unscale)
from .legacy import HISTORICAL_SOURCE_SHEETS, is_data_download, resolve_legacy_redirect, rewrite_html_links
from .render import build_cbb_performance_report
from .render_excitement import _game_day, _top_leaders, format_aev_html, format_bev_html
from .aging_index import build_aging_index
from .chaos_index import build_chaos_index
from .cliche_index import court_key, dump_court, hold_court
from .double_index import build_double_index
from .impact_index import build_impact_index
from .records_index import build_records_index
from .resume_index import build_resume_index
from .rooting_slate import build_rooting_index
from .simulator_index import build_simulator_index
from .venue_index import build_venue_index
from .wire_index import build_wire_index
from .schema import SCHEMA_VERSION, init_database
from .export_card_images import build_card_previews
from .render_brackets import bracket_odds_rows
from .render_cbb import SEASON_FINALS_KEY, count_season_finals

_EASTERN = ZoneInfo("America/New_York")

_MASTHEAD_RE = re.compile(
    r"(?:<!--sr-ui-->)?<header class=\"masthead\">.*?</header>(?:<!--/sr-ui-->)?",
    re.S | re.I,
)
_REL_HREF_FIX = re.compile(r'(<body\b[^>]*>)', re.I)

# CFB archive HTML prefixes that are rendered dynamically from normalized SQL tables
# rather than stored in the compressed `pages` table.
_SQL_RENDERED_CFB_PATTERNS = (
    re.compile(r"^/cfb/teams/"),
    re.compile(r"^/cfb/performance/"),
    re.compile(r"^/cfb/history/(?:nc|wt)_FBS_CFB_output\.html$"),
    re.compile(r"^/cfb/years/history/"),
    re.compile(r"^/cfb/years/[0-9]{4}/(?!excitement/)"),
)


def _slugify(name: str) -> str:
    slug = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", slug.replace("'", "").replace("&", " and ")).strip("-")


def readable_program_slug(name: str) -> str:
    """Convert a school name into a readable ASCII slug matching CFB conventions."""
    normalized = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii").lower()
    cleaned = normalized.replace("&", " and ").replace("'", "").replace("`", "")
    return re.sub(r"[^a-z0-9]+", "-", cleaned).strip("-")


def _unique_slugs(names: list[str]) -> dict[str, str]:
    used: dict[str, str] = {}
    slugs: dict[str, str] = {}
    for name in sorted(set(names)):
        base = _slugify(name) or "team"
        candidate = base
        suffix = 2
        while candidate in used:
            candidate = f"{base}-{suffix}"
            suffix += 1
        used[candidate] = name
        slugs[name] = candidate
    return slugs


def _cfb_checkpoint_sort(code: str) -> tuple[int, str]:
    if code == "PRESEASON":
        return (-1, "Preseason")
    if code == "FINAL":
        return (9999, "Final")
    week = int(code[1:])
    return (week, f"Week {week}")


def _compress_bytes(raw: bytes) -> bytes:
    return zlib.compress(raw, level=6)


def _matchup_pick_slug(away: str, home: str, neutral: bool) -> str:
    sep = "vs" if neutral else "at"
    raw = unicodedata.normalize("NFKD", f"{away} {sep} {home}").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", raw.lower()).strip("-")


def _export_cfb(con: sqlite3.Connection, site_dir: Path) -> dict[str, int]:
    from cfb.excitement_pages import aev_label, bev_label
    from cfb.game_excitement import Matchup, score_for, season_scores, site_reference

    seasons = read_archive(site_dir)
    if not seasons:
        return {"cfb_seasons": 0, "cfb_programs": 0, "cfb_rankings": 0, "cfb_games": 0}

    routes = program_routes(seasons)
    marks = program_logo_paths(site_dir)
    latest = seasons[-1]
    has_any_bev = any((site_dir / f"cfb/years/{s.year}/excitement/bev-v1.json").is_file() for s in seasons)
    excitement_ref = site_reference() if has_any_bev else None

    cur = con.execute(
        "INSERT INTO sports(slug, name, classification, current_season, updated_at) "
        "VALUES (?, ?, ?, ?, ?)",
        ("cfb", "College football", "FBS", latest.year, latest.updated_at),
    )
    sport_id = int(cur.lastrowid)

    con.executemany(
        "INSERT OR REPLACE INTO school_marks(sport_id, school_name, mark_path) VALUES (?, ?, ?)",
        [(sport_id, school, path) for school, path in marks.items()],
    )

    program_ids: dict[str, int] = {}
    for name, route in sorted(routes.items()):
        slug = route.strip("/").split("/")[2]
        cur = con.execute(
            "INSERT INTO programs(sport_id, slug, canonical_name, mark_path) VALUES (?, ?, ?, ?)",
            (sport_id, slug, name, marks.get(name)),
        )
        program_ids[name] = int(cur.lastrowid)

    total_rankings = 0
    total_games = 0
    for season in seasons:
        checkpoints = list(season.rankings.keys())
        latest_cp = checkpoints[-1] if checkpoints else ""
        is_final = 1 if "FINAL" in season.rankings else 0
        year_dir = site_dir / f"cfb/years/{season.year}"
        scores = {}
        if excitement_ref is not None and (year_dir / "excitement/bev-v1.json").is_file():
            scores, _ = season_scores(year_dir, season, excitement_ref)
        has_excitement = 1 if (scores or (year_dir / "excitement/index.html").is_file()) else 0

        cur = con.execute(
            "INSERT INTO seasons(sport_id, year, label, is_final, updated_at, latest_checkpoint, "
            "home_advantage, has_excitement) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                sport_id,
                season.year,
                str(season.year),
                is_final,
                season.updated_at,
                latest_cp,
                float(season.home_advantage),
                has_excitement,
            ),
        )
        season_id = int(cur.lastrowid)

        for cp_code, rows in season.rankings.items():
            sort_order, label = _cfb_checkpoint_sort(cp_code)
            cur = con.execute(
                "INSERT INTO checkpoints(season_id, code, label, sort_order, cutoff_utc) "
                "VALUES (?, ?, ?, ?, ?)",
                (season_id, cp_code, label, sort_order, ""),
            )
            cp_id = int(cur.lastrowid)
            ranking_rows = [
                (
                    cp_id,
                    program_ids[row.school],
                    row.rank,
                    format(row.rating, "f"),
                    float(row.rating),
                    row.record,
                    row.conference,
                )
                for row in rows
            ]
            con.executemany(
                "INSERT INTO rankings(checkpoint_id, program_id, rank, rating, rating_num, record_text, conference) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                ranking_rows,
            )
            total_rankings += len(ranking_rows)

        picks_year_dir = site_dir / "cfb" / "picks" / str(season.year)
        has_picks_dir = picks_year_dir.is_dir()
        game_rows = []
        for g in season.games:
            has_final = g.home_score is not None and g.away_score is not None
            score = None
            if scores:
                key = Matchup(g.week, g.home, g.away, g.neutral_site)
                score = score_for(scores, key, (g.home_score, g.away_score))
            bev_html = bev_label(score, sport="cfb") if score else ""
            aev_html = aev_label(score, sport="cfb") if (score and has_final and score.aev is not None) else ""
            aev_estimated = 1 if (score and has_final and score.estimated) else 0
            pick_path = ""
            if has_picks_dir:
                pslug = _matchup_pick_slug(g.away, g.home, g.neutral_site)
                if (picks_year_dir / f"week-{g.week}" / f"{pslug}.html").is_file():
                    pick_path = f"/cfb/picks/{season.year}/week-{g.week}/{pslug}"
            game_rows.append(
                (
                    season_id,
                    g.week,
                    g.home,
                    g.away,
                    program_ids.get(g.home),
                    program_ids.get(g.away),
                    g.home_score,
                    g.away_score,
                    format(g.home_handicap, "f") if g.home_handicap is not None else None,
                    float(g.home_handicap) if g.home_handicap is not None else None,
                    1 if g.neutral_site else 0,
                    g.start_utc,
                    "final" if has_final else "scheduled",
                    g.home_division,
                    g.away_division,
                    1 if g.postseason else 0,
                    g.tipoff_label,
                    bev_html,
                    aev_html,
                    aev_estimated,
                    pick_path,
                )
            )
        con.executemany(
            "INSERT INTO games(season_id, week, home_school, away_school, home_program_id, "
            "away_program_id, home_score, away_score, home_handicap, home_handicap_num, "
            "neutral_site, start_utc, status, home_division, away_division, postseason, "
            "tipoff_label, bev_html, aev_html, aev_estimated, pick_path) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            game_rows,
        )
        total_games += len(game_rows)

    perf_count = _export_cfb_performance(con, sport_id, site_dir)
    return {
        "cfb_seasons": len(seasons),
        "cfb_programs": len(program_ids),
        "cfb_rankings": total_rankings,
        "cfb_games": total_games,
        "cfb_performance_seasons": perf_count,
    }


def _export_cfb_performance(con: sqlite3.Connection, sport_id: int, site_dir: Path) -> int:
    perf_dir = site_dir / "cfb" / "performance"
    if not perf_dir.is_dir():
        return 0

    for filename, content_type in (
        ("seasons.csv", "text/csv; charset=utf-8"),
        ("market-lines.json", "application/json; charset=utf-8"),
    ):
        path = perf_dir / filename
        if path.is_file():
            con.execute(
                "INSERT OR REPLACE INTO performance_blobs(sport_id, name, content_type, data_zlib) "
                "VALUES (?, ?, ?, ?)",
                (sport_id, filename, content_type, _compress_bytes(path.read_bytes())),
            )

    count = 0
    for subdir in sorted(perf_dir.iterdir()):
        if not subdir.is_dir() or not subdir.name.isdecimal():
            continue
        report_path = subdir / "report.json"
        if not report_path.is_file():
            continue
        raw = report_path.read_bytes()
        data = json.loads(raw)
        summary = data.get("summary", {})
        con.execute(
            "INSERT OR REPLACE INTO performance_seasons(sport_id, year, summary_json, report_json_zlib) "
            "VALUES (?, ?, ?, ?)",
            (sport_id, int(subdir.name), json.dumps(summary, separators=(",", ":")), _compress_bytes(raw)),
        )
        count += 1
    return count


def _parse_cbb_edition_html(path: Path) -> dict | None:
    """Parse an issued static CBB edition page so it survives without external DBs."""
    try:
        doc = lxml_html.fromstring(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    title_nodes = doc.xpath("//title/text()")
    title = title_nodes[0].strip() if title_nodes else path.stem
    edition_nodes = doc.xpath("//p[@class='edition']/text()")
    edition_text = edition_nodes[0].strip() if edition_nodes else ""

    tables = doc.xpath("//table")
    rankings = []
    if tables:
        for tr in tables[0].xpath(".//tbody/tr"):
            cells = [c.text_content().strip() for c in tr if c.tag in ("td", "th")]
            if len(cells) >= 4 and cells[0].isdigit():
                rankings.append({
                    "rank": int(cells[0]),
                    "team": cells[1],
                    "record": cells[2],
                    "rating": cells[3],
                })
    forecasts = []
    prepared_at = ""
    if len(tables) >= 2:
        prep_nodes = doc.xpath("//section[h2[contains(.,'Game forecasts')]]/p/text()")
        if prep_nodes:
            prepared_at = prep_nodes[0].strip()
        for tr in tables[1].xpath(".//tbody/tr"):
            cells = [c.text_content().strip() for c in tr if c.tag in ("td", "th")]
            if len(cells) >= 5:
                forecasts.append({
                    "tipoff": cells[0],
                    "away": cells[1],
                    "home": cells[2],
                    "pick": cells[3],
                    "margin": cells[4],
                })
    season_year = 2027
    match = re.search(r"(\d{4})[–-](\d{2})", edition_text or title)
    if match:
        season_year = int(match[1]) + 1
    return {
        "slug": path.stem,
        "season_year": season_year,
        "cutoff_utc": edition_text,
        "prepared_at": prepared_at,
        "title": title,
        "rankings": rankings,
        "forecasts": forecasts,
    }


def _export_cbb_metadata(con: sqlite3.Connection, site_dir: Path, cbb_db: Path | None) -> dict[str, int]:
    """Register CBB sport, dated editions, and optional replay rows when cbb_db is present."""
    editions_dir = site_dir / "cbb" / "editions"
    edition_files = sorted(editions_dir.glob("*.html")) if editions_dir.is_dir() else []
    parsed_editions = [e for p in edition_files if (e := _parse_cbb_edition_html(p)) is not None]
    has_cbb_dir = (site_dir / "cbb").is_dir()

    replays = []
    if cbb_db is not None and cbb_db.is_file():
        from cbb.replay import replay_seasons

        cbb_con = sqlite3.connect(cbb_db)
        try:
            row = cbb_con.execute("SELECT MAX(season) FROM games").fetchone()
            through_season = int(row[0]) if row and row[0] is not None else 2024
        finally:
            cbb_con.close()
        replays = list(replay_seasons(cbb_db, through_season=through_season))

    if not replays and not parsed_editions and not has_cbb_dir:
        return {"cbb_seasons": 0, "cbb_programs": 0, "cbb_rankings": 0, "cbb_games": 0, "cbb_editions": 0}

    if replays:
        current_season = replays[-1]["season"]
        updated_at = replays[-1]["final_cutoff_utc"]
    elif parsed_editions:
        current_season = parsed_editions[-1]["season_year"]
        updated_at = parsed_editions[-1]["slug"]
    else:
        current_season = 2027
        updated_at = ""

    cur = con.execute(
        "INSERT INTO sports(slug, name, classification, current_season, updated_at) "
        "VALUES (?, ?, ?, ?, ?)",
        ("cbb", "Men’s college basketball", "Division I", current_season, updated_at),
    )
    sport_id = int(cur.lastrowid)

    for edition in parsed_editions:
        con.execute(
            "INSERT OR REPLACE INTO editions(sport_id, slug, season_year, cutoff_utc, prepared_at, "
            "title, rankings_json_zlib, forecasts_json_zlib) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                sport_id,
                edition["slug"],
                edition["season_year"],
                edition["cutoff_utc"],
                edition["prepared_at"],
                edition["title"],
                _compress_bytes(json.dumps(edition["rankings"]).encode("utf-8")),
                _compress_bytes(json.dumps(edition["forecasts"]).encode("utf-8")),
            ),
        )

    all_schools: set[str] = set()
    for season_replay in replays:
        for cp in season_replay["rankings"]:
            for row in cp["rows"]:
                all_schools.add(row["school"])
        for row in season_replay["final_rankings"]:
            all_schools.add(row["school"])
    if not replays and parsed_editions:
        for row in parsed_editions[-1]["rankings"]:
            all_schools.add(row["team"])

    cfb_marks = dict(
        con.execute(
            "SELECT sm.school_name, sm.mark_path FROM school_marks sm "
            "JOIN sports s ON s.sport_id = sm.sport_id WHERE s.slug = 'cfb'"
        ).fetchall()
    )
    slugs = _unique_slugs(list(all_schools))
    program_ids: dict[str, int] = {}
    for name, slug in sorted(slugs.items()):
        cur = con.execute(
            "INSERT INTO programs(sport_id, slug, canonical_name, mark_path) VALUES (?, ?, ?, ?)",
            (sport_id, slug, name, cfb_marks.get(name)),
        )
        program_ids[name] = int(cur.lastrowid)

    total_rankings = 0
    total_games = 0
    if replays:
        latest_season_year = replays[-1]["season"]
        for season_replay in replays:
            year = season_replay["season"]
            label = f"{year - 1}–{str(year)[-2:]}"
            has_scheduled = any(f["status"] != "final" for f in season_replay["forecasts"])
            is_final = 0 if (year == latest_season_year and has_scheduled) else 1
            checkpoints = list(season_replay["rankings"])
            latest_cp = "FINAL" if is_final else f"W{checkpoints[-1]['week']}"
            cur = con.execute(
                "INSERT INTO seasons(sport_id, year, label, is_final, updated_at, latest_checkpoint) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (sport_id, year, label, is_final, season_replay["final_cutoff_utc"], latest_cp),
            )
            season_id = int(cur.lastrowid)

            cutoff_to_week: dict[str, int] = {}
            for cp in checkpoints:
                week = int(cp["week"])
                code = f"W{week}"
                cutoff_to_week[cp["cutoff_utc"]] = week
                cur = con.execute(
                    "INSERT INTO checkpoints(season_id, code, label, sort_order, cutoff_utc) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (season_id, code, f"Week {week}", week, cp["cutoff_utc"]),
                )
                cp_id = int(cur.lastrowid)
                rows = [
                    (
                        cp_id,
                        program_ids[r["school"]],
                        int(r["rank"]),
                        f"{r['cors']:.2f}",
                        float(r["cors"]),
                        f"{r['wins']}–{r['losses']}",
                        "",
                    )
                    for r in cp["rows"]
                ]
                con.executemany(
                    "INSERT INTO rankings(checkpoint_id, program_id, rank, rating, rating_num, record_text, conference) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    rows,
                )
                total_rankings += len(rows)

            if is_final and season_replay["final_rankings"]:
                cur = con.execute(
                    "INSERT INTO checkpoints(season_id, code, label, sort_order, cutoff_utc) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (season_id, "FINAL", "Final", 9999, season_replay["final_cutoff_utc"]),
                )
                cp_id = int(cur.lastrowid)
                rows = [
                    (
                        cp_id,
                        program_ids[r["school"]],
                        int(r["rank"]),
                        f"{r['cors']:.2f}",
                        float(r["cors"]),
                        f"{r['wins']}–{r['losses']}",
                        "",
                    )
                    for r in season_replay["final_rankings"]
                ]
                con.executemany(
                    "INSERT INTO rankings(checkpoint_id, program_id, rank, rating, rating_num, record_text, conference) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    rows,
                )
                total_rankings += len(rows)

            game_rows = []
            for f in season_replay["forecasts"]:
                week = cutoff_to_week.get(f["cutoff_utc"], 0)
                handicap = -Decimal(f"{f['home_margin']:.2f}")
                game_rows.append(
                    (
                        season_id,
                        week,
                        f["home_team"],
                        f["away_team"],
                        program_ids.get(f["home_team"]),
                        program_ids.get(f["away_team"]),
                        f["home_points"],
                        f["away_points"],
                        format(handicap, "f"),
                        float(handicap),
                        1 if f["neutral_site"] else 0,
                        f["start_utc"],
                        f["status"],
                    )
                )
            con.executemany(
                "INSERT INTO games(season_id, week, home_school, away_school, home_program_id, "
                "away_program_id, home_score, away_score, home_handicap, home_handicap_num, "
                "neutral_site, start_utc, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                game_rows,
            )
            total_games += len(game_rows)
    elif parsed_editions:
        latest_ed = parsed_editions[-1]
        year = latest_ed["season_year"]
        label = f"{year - 1}–{str(year)[-2:]}"
        cur = con.execute(
            "INSERT INTO seasons(sport_id, year, label, is_final, updated_at, latest_checkpoint) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (sport_id, year, label, 0, latest_ed["slug"], "W1"),
        )
        season_id = int(cur.lastrowid)
        cur = con.execute(
            "INSERT INTO checkpoints(season_id, code, label, sort_order, cutoff_utc) VALUES (?, ?, ?, ?, ?)",
            (season_id, "W1", "Current", 1, latest_ed["cutoff_utc"]),
        )
        cp_id = int(cur.lastrowid)
        rows = [
            (
                cp_id,
                program_ids[r["team"]],
                int(r["rank"]),
                str(r["rating"]),
                float(r["rating"]),
                str(r["record"]),
                "",
            )
            for r in latest_ed["rankings"]
        ]
        con.executemany(
            "INSERT INTO rankings(checkpoint_id, program_id, rank, rating, rating_num, record_text, conference) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        total_rankings += len(rows)

    return {
        "cbb_seasons": len(replays) if replays else (1 if parsed_editions else 0),
        "cbb_programs": len(program_ids),
        "cbb_rankings": total_rankings,
        "cbb_games": total_games,
        "cbb_editions": len(parsed_editions),
    }


def _is_sql_rendered_cfb(legacy_path: str) -> bool:
    return any(p.match(legacy_path) for p in _SQL_RENDERED_CFB_PATTERNS)


def _page_meta(canonical_path: str) -> tuple[str, str, int]:
    """Return (sport_slug, active_nav, is_final) for a stored clean-URL page."""
    if canonical_path.startswith("/cbb"):
        sport_slug = "cbb"
        if canonical_path.startswith("/cbb/teams"):
            active = "teams"
        elif canonical_path.startswith("/cbb/conferences"):
            active = "conferences"
        elif canonical_path.startswith("/cbb/performance"):
            active = "performance"
        elif canonical_path.startswith("/cbb/tournaments"):
            active = "tournaments"
        else:
            active = "cbb"
    elif canonical_path.startswith("/excitement"):
        sport_slug = ""
        active = "excitement"
    else:
        sport_slug = "cfb"
        if canonical_path.startswith("/cfb/conferences"):
            active = "conferences"
        elif canonical_path.startswith("/cfb/excitement") or canonical_path.endswith("/excitement"):
            active = "excitement"
        elif canonical_path == "/":
            active = ""
        else:
            active = "cfb"

    # Historical years and dated editions are immutable; current-season/index pages refresh regularly.
    year_match = re.search(r"/([12][0-9]{3})(?:/|$)", canonical_path)
    is_final = 0
    if "/editions/" in canonical_path:
        is_final = 1
    elif year_match:
        yr = int(year_match[1])
        is_final = 1 if (yr < 2026 or (sport_slug == "cbb" and yr < 2027)) else 0
    return sport_slug, active, is_final


def _remove_download_links(text: str, legacy_path: str) -> str:
    """Remove retired local downloads from imported HTML, including relative links."""
    if not re.search(r"\.json|\.csv|/api/|#(?:sr-report-)?downloads", text, re.I):
        return text
    page = lxml_html.document_fromstring(text)
    removed = False
    for link in page.xpath("//a[@href]"):
        target = urlsplit(urljoin("https://sportsrank.top" + legacy_path, link.get("href")))
        if target.hostname in ("sportsrank.top", "www.sportsrank.top") and (
            is_data_download(target.path) or target.fragment in ("downloads", "sr-report-downloads")
        ):
            link.drop_tree()
            removed = True
    for section in page.xpath('//*[@id="downloads" or @id="sr-report-downloads"]'):
        section.drop_tree()
        removed = True
    return lxml_html.tostring(page.getroottree(), encoding="unicode", method="html") if removed else text


def _export_rich_pages_and_blobs(con: sqlite3.Connection, site_dir: Path) -> dict[str, int]:
    """Store rich origin/main pages (conferences, excitement, picks, CBB, landings) with clean URLs."""
    page_batch: list[tuple[str, str, str, int, bytes]] = []
    page_count = 0
    blob_count = 0

    def _flush_pages():
        nonlocal page_count
        if page_batch:
            con.executemany(
                "INSERT OR REPLACE INTO pages(canonical_path, sport_slug, active_nav, is_final, html_zlib) "
                "VALUES (?, ?, ?, ?, ?)",
                page_batch,
            )
            page_count += len(page_batch)
            page_batch.clear()

    for dirpath, dirnames, filenames in os.walk(site_dir):
        rel_dir = os.path.relpath(dirpath, site_dir).replace("\\", "/")
        # Skip static asset directories (served directly from disk) and legacy forecast shard JSONs
        if rel_dir in ("cfb/assets", "cbb/assets") or rel_dir.startswith(("cfb/assets/", "cbb/assets/")):
            dirnames[:] = []
            continue
        if rel_dir.endswith("/forecasts") or rel_dir.endswith("/snapshots"):
            dirnames[:] = []
            continue

        for filename in sorted(filenames):
            file_path = Path(dirpath) / filename
            rel = filename if rel_dir == "." else f"{rel_dir}/{filename}"
            legacy_path = "/" + rel

            if filename.endswith(".html"):
                if filename == "404.html" or _is_sql_rendered_cfb(legacy_path):
                    continue
                canonical = resolve_legacy_redirect(legacy_path)
                if canonical is None:
                    continue
                raw_bytes = file_path.read_bytes()
                try:
                    text = raw_bytes.decode("utf-8")
                except UnicodeDecodeError:
                    text = raw_bytes.decode("latin-1")
                # Replace baked masthead with dynamic placeholder and rewrite all internal .html links
                text = _MASTHEAD_RE.sub("<!--sr-masthead-->", text, count=1)
                text = rewrite_html_links(text, legacy_path)
                text = _remove_download_links(text, legacy_path)
                sport_slug, active_nav, is_final = _page_meta(canonical)
                page_batch.append((canonical, sport_slug, active_nav, is_final, _compress_bytes(text.encode("utf-8"))))
                if len(page_batch) >= 500:
                    _flush_pages()
            elif legacy_path in HISTORICAL_SOURCE_SHEETS:
                con.execute(
                    "INSERT INTO blobs(path,content_type,is_final,data_zlib) VALUES (?,'text/plain; charset=utf-8',0,?)",
                    (legacy_path, _compress_bytes(file_path.read_bytes())),
                )
                blob_count += 1

    _flush_pages()
    return {"stored_pages": page_count, "stored_blobs": blob_count}


def _store_bracket_odds(con: sqlite3.Connection) -> None:
    previous_factory, con.row_factory = con.row_factory, sqlite3.Row
    try:
        con.executemany("INSERT INTO meta(key, value) VALUES (?, ?)", bracket_odds_rows(con))
    finally:
        con.row_factory = previous_factory


def _store_season_finals(con: sqlite3.Connection) -> None:
    sport = con.execute("SELECT sport_id FROM sports WHERE slug = 'cbb'").fetchone()
    if sport is not None:
        con.execute("INSERT INTO meta(key, value) VALUES (?, ?)",
                    (SEASON_FINALS_KEY, json.dumps(count_season_finals(con, sport[0]))))


def _store_courts(con: sqlite3.Connection) -> None:
    for sport in ("cfb", "cbb"):
        if found := hold_court(con, sport):
            con.execute("INSERT INTO meta(key, value) VALUES (?, ?)", (court_key(sport), dump_court(found)))


def _store_asset_hashes(con: sqlite3.Connection, site_dir: Path) -> None:
    con.executemany(
        "INSERT INTO meta(key, value) VALUES (?, ?)",
        (
            (f"asset_hash:/{sport}/assets/{path.name}", hashlib.sha256(path.read_bytes()).hexdigest()[:8])
            for sport in ("cfb", "cbb")
            for path in sorted((site_dir / sport / "assets").glob("*"))
            if path.suffix in (".css", ".js") and path.is_file()
        ),
    )


def export_database(
    site_dir: Path,
    output_db: Path,
    *,
    cbb_db: Path | None = None,
    release_id: str | None = None,
) -> dict[str, int | str]:
    """Build a fresh, atomic, read-only-ready SQLite release database offline."""
    site_dir = site_dir.resolve()
    archives = site_dir.parent / "data"
    if site_dir.name == "website" and archives.is_dir() and not any(site_dir.glob("cfb/years/*/rankings/*.html")):
        return export_from_archives(archives, site_dir, output_db, release_id=release_id)
    output_db = output_db.resolve()
    output_db.parent.mkdir(parents=True, exist_ok=True)

    built_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    if release_id is None:
        release_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    fd, tmp_name = tempfile.mkstemp(prefix=".sportsrank-db-", suffix=".sqlite3", dir=output_db.parent)
    os.close(fd)
    tmp_path = Path(tmp_name)

    try:
        con = sqlite3.connect(tmp_path)
        con.execute("PRAGMA journal_mode = MEMORY")
        con.execute("PRAGMA synchronous = OFF")
        init_database(con)

        stats: dict[str, int | str] = {
            "schema_version": SCHEMA_VERSION,
            "release_id": release_id,
            "built_at_utc": built_at,
        }
        stats.update(_export_cfb(con, site_dir))
        stats.update(_export_cbb_metadata(con, site_dir, cbb_db))
        stats.update(_export_rich_pages_and_blobs(con, site_dir))

        build_impact_index(con)
        build_aging_index(con)
        build_records_index(con)
        build_chaos_index(con)
        build_resume_index(con)
        build_venue_index(con)
        build_double_index(con)
        build_simulator_index(con)
        build_rooting_index(con, built_at)
        _store_bracket_odds(con)
        from .og_image import export_og_images
        stats.update(export_og_images(con, site_dir))
        _store_season_finals(con)
        _store_courts(con)
        stats["wire_stories"] = build_wire_index(con)
        _store_asset_hashes(con, site_dir)
        con.executemany(
            "INSERT INTO meta(key, value) VALUES (?, ?)",
            [(k, str(v)) for k, v in stats.items()],
        )
        con.commit()
        con.execute("PRAGMA journal_mode = DELETE")
        con.execute("ANALYZE")
        con.execute("VACUUM")
        con.close()

        tmp_path.chmod(0o644)
        tmp_path.replace(output_db)
        stats["bytes"] = output_db.stat().st_size
        return stats
    finally:
        tmp_path.unlink(missing_ok=True)


def _format_tipoff_from_utc(start_utc: str, date_only: int, game_date: str) -> str:
    if start_utc:
        try:
            dt = datetime.fromisoformat(start_utc).astimezone(_EASTERN)
            if date_only:
                return dt.strftime("%b %d").replace(" 0", " ")
            tm = dt.strftime("%I:%M %p").lstrip("0")
            return f"{dt.strftime('%b %d').replace(' 0', ' ')} · {tm} ET"
        except ValueError:
            pass
    if game_date:
        try:
            d = datetime.strptime(game_date, "%Y-%m-%d")
            return d.strftime("%b %d").replace(" 0", " ")
        except ValueError:
            return game_date
    return ""


def _archived_pick_margin(pick, home, away):
    if pick == "Pick’em":
        return 0.
    name, _, points = pick.rpartition(" by ")
    if name not in (home, away):
        raise ValueError(f"Unmatched archived pick for {away} vs. {home}")
    return float(points) if name == home else -float(points)


def _tournament_payloads(src, sport_slug, as_of):
    margins = _load_margins() if sport_slug == "cbb" else {}
    for row in src.execute("SELECT year,method_html,models_json,games_json_zlib FROM tournaments"):
        year = row["year"]
        if year not in margins:
            yield tuple(row)
            continue
        forecasts = []
        for g in src.execute(
            "SELECT g.provider_game_id AS game_id,g.ncaa_round,g.start_utc,cp.cutoff_utc,"
            "h.provider_id AS home_team_id,a.provider_id AS away_team_id,"
            "h.canonical_name AS home_team,a.canonical_name AS away_team,g.home_score,g.away_score "
            "FROM games g JOIN schools h ON h.school_id=g.home_school_id "
            "JOIN schools a ON a.school_id=g.away_school_id "
            "JOIN checkpoints cp ON cp.year=g.year AND cp.code=('W'||g.week) "
            "WHERE g.year=? AND g.ncaa_round!='' AND g.home_score IS NOT NULL AND g.away_score IS NOT NULL",
            (year,),
        ):
            forecasts.append({**dict(g), "game_id": int(g["game_id"]), "status": "final",
                              "start_utc": expand_start(g["start_utc"]),
                              "actual_home_margin": g["home_score"] - g["away_score"]})
        # The static archive and the release DB share this source-ID and cutoff check.
        verified = _completed_games(forecasts, margins[year], as_of)
        if not verified:
            yield tuple(row)
            continue
        games = {(g["home_team_id"], g["away_team_id"]): g for g in verified}
        rounds = json.loads(zlib.decompress(row["games_json_zlib"]))
        models = json.loads(row["models_json"])
        research = MODELS[1:]
        labels = [label for _, label in research]
        # Replace any existing research columns as a unit, keeping other archived models.
        keep = [i for i, label in enumerate(models["models"]) if label not in labels]
        archived_labels = [models["models"][i] for i in keep]
        models["models"] = archived_labels + labels
        pairs = {label: [] for label in models["models"]}
        for rnd in rounds:
            for matchup in rnd["games"]:
                home, away = matchup["home"], matchup["away"]
                g = games.pop((home["team_id"], away["team_id"]), None)
                if g is None:
                    raise ValueError(f"Unmatched tournament teams in {year}: {away['team']} vs. {home['team']}")
                tipoff = datetime.fromisoformat(g["start_utc"]).astimezone(_EASTERN)
                if (g["ncaa_round"] != rnd["name"] or matchup["tipoff"] != f"{tipoff:%b %d · %I:%M %p}"
                        or (home["team"], home["points"]) != (g["home_team"], g["home_score"])
                        or (away["team"], away["points"]) != (g["away_team"], g["away_score"])):
                    raise ValueError(f"Archived tournament matchup changed for {year}, game {g['game_id']}")
                archived_picks = [matchup["picks"][i] for i in keep]
                for label, pick in zip(archived_labels, archived_picks):
                    margin = _archived_pick_margin(pick, home["team"], away["team"])
                    pairs[label].append((margin, g["actual_home_margin"]))
                for key, label in research:
                    pairs[label].append((g[key], g["actual_home_margin"]))
                matchup["picks"] = archived_picks + [pick_text(g, key) for key, _ in research]
        if games:
            raise ValueError(f"Missing archived tournament matchups for {year}")
        models["grades"] = [_grade_row(label, values) for label, values in pairs.items()]
        models["sum_squared_errors"] = {
            label: sum((p - result) ** 2 for p, result in values) for label, values in pairs.items()
        }
        yield year, METHOD, json.dumps(models), _compress_bytes(json.dumps(rounds).encode())


def _export_sport_from_archive(
    out: sqlite3.Connection,
    archive_path: Path,
    assets_dir: Path,
    cfb_marks: dict[str, str],
) -> dict[str, int]:
    src = sqlite3.connect(archive_path.resolve().as_uri() + "?mode=ro", uri=True)
    src.row_factory = sqlite3.Row
    try:
        meta = dict(src.execute("SELECT key, value FROM meta").fetchall())
        if meta["schema_version"] != ARCHIVE_SCHEMA_VERSION:
            raise ValueError(f"Unsupported archive schema in {archive_path}")
        sport_slug = meta["sport_slug"]
        sport_name = meta.get("sport_name") or ("College football" if sport_slug == "cfb" else "Men’s college basketball")
        classification = meta.get("classification") or ("FBS" if sport_slug == "cfb" else "Division I")
        current_season = int(meta.get("current_season") or 0)
        updated_at = meta.get("updated_at") or ""
        model_version = meta.get("model_version") or ""

        cur = out.execute(
            "INSERT INTO sports(slug, name, classification, current_season, updated_at, model_version) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (sport_slug, sport_name, classification, current_season, updated_at, model_version),
        )
        sport_id = int(cur.lastrowid)

        # School marks
        marks: dict[str, str] = {}
        if sport_slug == "cfb":
            marks.update(cfb_marks)
        else:
            cbb_logos_dir = assets_dir / "cbb" / "assets" / "team-logos"
            for srow in src.execute("SELECT canonical_name, provider_id FROM schools"):
                pid = srow["provider_id"]
                name = srow["canonical_name"]
                if pid is not None and (cbb_logos_dir / f"{pid}.png").is_file():
                    marks[name] = f"/cbb/assets/team-logos/{pid}.png"
                elif name in cfb_marks:
                    marks[name] = cfb_marks[name]
        if marks:
            out.executemany(
                "INSERT OR REPLACE INTO school_marks(sport_id, school_name, mark_path) VALUES (?, ?, ?)",
                [(sport_id, school, path) for school, path in marks.items()],
            )

        # Schools & ranked programs
        schools_by_id: dict[int, sqlite3.Row] = {}
        school_to_program: dict[int, int] = {}
        school_rows = src.execute(
            "SELECT school_id, canonical_name, slug, provider_id FROM schools ORDER BY school_id"
        ).fetchall()
        used_slugs = {
            str(r["slug"])
            for r in school_rows
            if r["slug"] and not (sport_slug == "cbb" and str(r["slug"]).isdigit())
        }
        for srow in school_rows:
            sid = int(srow["school_id"])
            schools_by_id[sid] = srow
            if srow["slug"]:
                raw_slug = str(srow["slug"])
                slug = raw_slug
                alias_slug: str | None = None
                if sport_slug == "cbb" and raw_slug.isdigit():
                    base = readable_program_slug(str(srow["canonical_name"])) or f"team-{raw_slug}"
                    candidate = base
                    if candidate in used_slugs:
                        suffix = str(srow["provider_id"] if srow["provider_id"] is not None else sid)
                        candidate = f"{base}-{suffix}"
                        n = 2
                        while candidate in used_slugs:
                            candidate = f"{base}-{suffix}-{n}"
                            n += 1
                    slug = candidate
                    alias_slug = raw_slug
                    used_slugs.add(slug)
                cur = out.execute(
                    "INSERT INTO programs(sport_id, slug, canonical_name, mark_path, provider_id) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (sport_id, slug, srow["canonical_name"], marks.get(srow["canonical_name"]), srow["provider_id"]),
                )
                program_id = int(cur.lastrowid)
                school_to_program[sid] = program_id
                if alias_slug and alias_slug != slug:
                    out.execute(
                        "INSERT OR REPLACE INTO program_aliases(sport_id, alias_slug, program_id) VALUES (?, ?, ?)",
                        (sport_id, alias_slug, program_id),
                    )

        confs_by_id = {
            int(r["conf_id"]): r["name"]
            for r in src.execute("SELECT conf_id, name FROM conferences")
        }

        # Seasons
        year_to_season_id: dict[int, int] = {}
        football_hfa = dict(src.execute(
            "SELECT year,hfa_used FROM spread_digests WHERE hfa_used IS NOT NULL ORDER BY year,week"
        ))
        for srow in src.execute("SELECT * FROM seasons ORDER BY year ASC"):
            cur = out.execute(
                "INSERT INTO seasons(sport_id, year, label, is_ranked, is_final, updated_at, "
                "latest_checkpoint, home_advantage, conference_note, has_excitement, date_only, model_version) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    sport_id,
                    srow["year"],
                    srow["label"],
                    srow["is_ranked"],
                    srow["is_final"],
                    srow["updated_at"],
                    srow["latest_checkpoint"],
                    football_hfa.get(srow["year"], srow["home_advantage"]),
                    srow["conference_note"],
                    srow["has_excitement"],
                    srow["date_only"],
                    srow["model_version"],
                ),
            )
            year_to_season_id[int(srow["year"])] = int(cur.lastrowid)

        out.executemany("INSERT INTO home_courts VALUES (?,?,?)", (
            (year_to_season_id[year], school_to_program[school], points)
            for year,school,points in src.execute("SELECT year,school_id,points FROM home_courts")
            if school in school_to_program
        ))

        # Checkpoints
        cp_map: dict[int, int] = {}
        for crow in src.execute("SELECT * FROM checkpoints ORDER BY year ASC, sort_order ASC"):
            sid = year_to_season_id.get(int(crow["year"]))
            if sid is None:
                continue
            cur = out.execute(
                "INSERT INTO checkpoints(season_id, code, label, sort_order, cutoff_utc, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (sid, crow["code"], crow["label"], crow["sort_order"], crow["cutoff_utc"], crow["updated_at"]),
            )
            cp_map[int(crow["checkpoint_id"])] = int(cur.lastrowid)

        # Rankings
        total_rankings = 0
        rank_batch: list[tuple] = []
        for rrow in src.execute("SELECT * FROM rankings"):
            out_cp = cp_map.get(int(rrow["checkpoint_id"]))
            out_prog = school_to_program.get(int(rrow["school_id"]))
            if out_cp is None or out_prog is None:
                continue
            rating_str = f"{rrow['rating'] / 100:.2f}"
            rank_batch.append((
                out_cp,
                out_prog,
                rrow["rank"],
                rating_str,
                float(rating_str),
                rrow["record_text"],
                confs_by_id.get(int(rrow["conf_id"]), ""),
                unscale(rrow["mov"], 100),
                unscale(rrow["sos"], 100),
            ))
            if len(rank_batch) >= 20000:
                out.executemany(
                    "INSERT INTO rankings(checkpoint_id, program_id, rank, rating, rating_num, "
                    "record_text, conference, mov, sos) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    rank_batch,
                )
                total_rankings += len(rank_batch)
                rank_batch.clear()
        if rank_batch:
            out.executemany(
                "INSERT INTO rankings(checkpoint_id, program_id, rank, rating, rating_num, "
                "record_text, conference, mov, sos) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                rank_batch,
            )
            total_rankings += len(rank_batch)

        if stores_rating_sources(src):
            out.executemany("INSERT INTO rating_sources VALUES (?,?,?,?)", (
                (cp_map[cp], school_to_program[school], unscale(inherited, 10000), unscale(weight, 10000))
                for cp, school, inherited, weight in src.execute(
                    "SELECT checkpoint_id,school_id,inherited,own_prior_weight FROM rating_sources")
                if cp in cp_map and school in school_to_program
            ))

        # Games (expand compact encodings for serving)
        cancelled = cancelled_game_ids(src)
        postponed = postponed_game_ids(src)
        cancelled_pick_paths = set()
        # A basketball daily fit can be replaced. Its exact observations include
        # buffered and late results, so the fixture week alone is insufficient.
        live_impacts = set()
        if sport_slug == "cbb" and src.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='live_impacts'"
        ).fetchone():
            live_impacts = {r[0] for r in src.execute("SELECT game_id FROM live_impacts")}
        elif sport_slug == "cfb":
            # Football can fit a partial week before its ranking closes.
            live_impacts = {r[0] for r in src.execute("""
                SELECT g.game_id FROM games g JOIN seasons s USING(year)
                JOIN checkpoints c ON c.year=g.year AND c.code=s.latest_checkpoint
                WHERE NOT s.is_final AND g.week>c.sort_order AND g.home_score IS NOT NULL
            """)}
        provisional = provisional_spreads(src)
        names = game_names(src)
        provisional_rows: list[tuple] = []
        total_games = 0
        game_batch: list[tuple] = []
        for grow in src.execute("SELECT * FROM games ORDER BY year ASC, week ASC, game_id ASC"):
            sid = year_to_season_id.get(int(grow["year"]))
            if sid is None:
                continue
            h_sid = int(grow["home_school_id"])
            a_sid = int(grow["away_school_id"])
            h_name = schools_by_id[h_sid]["canonical_name"]
            a_name = schools_by_id[a_sid]["canonical_name"]
            hs = grow["home_score"]
            as_ = grow["away_score"]
            has_final = hs is not None and as_ is not None
            status = "final" if has_final else "scheduled"
            if grow["game_id"] in cancelled:
                status = "cancelled"
                if grow["pick_path"]:
                    cancelled_pick_paths.add(grow["pick_path"])
            hc_str = None if grow["home_handicap"] is None else f"{grow['home_handicap'] / 100:.2f}"
            hc_num = float(hc_str) if hc_str is not None else None
            if grow["game_id"] in provisional and status == "scheduled":
                provisional_rows.append((f"{provisional[grow['game_id']] / 100:.2f}", sid, grow["game_id"]))
            start_utc = expand_start(grow["start_utc"])
            date_only = int(grow["date_only"])
            game_date = grow["game_date"]
            if not game_date and start_utc:
                try:
                    game_date = datetime.fromisoformat(start_utc).astimezone(_EASTERN).date().isoformat()
                except ValueError:
                    game_date = start_utc[:10]
            tipoff = grow["tipoff_label"]
            if not tipoff and sport_slug == "cbb":
                tipoff = _format_tipoff_from_utc(start_utc, date_only, game_date)
            h_div = grow["home_division"]
            a_div = grow["away_division"]
            if sport_slug == "cbb":
                h_div = h_div or "d1"
                a_div = a_div or "d1"
            bev = unscale(grow["bev"], 10)
            bev_basis = expand_basis(grow["bev_basis"]) if grow["bev_basis"] else ""
            if grow["game_id"] in postponed:
                # Retain the archive identity without advertising the superseded preview.
                status, tipoff, start_utc, game_date = "postponed", "Postponed", "", ""
                hc_str = hc_num = bev = None
            aev = unscale(grow["aev"], 10000)
            aev_est = int(grow["aev_estimated"])
            aev_ev = expand_evidence(grow["aev_evidence"]) if grow["aev_evidence"] else ""
            src_game = grow["excitement_source_game"] or grow["provider_game_id"]
            exc_anchor = grow["excitement_anchor"]
            if not exc_anchor and src_game and (bev is not None or aev is not None):
                exc_anchor = f"game-{src_game}"
            bev_html = format_bev_html(bev, bev_basis, sport_slug=sport_slug) if bev is not None else ""
            aev_html = format_aev_html(aev, bool(aev_est), aev_ev, sport_slug=sport_slug) if (aev is not None and has_final) else ""

            game_batch.append((
                sid,
                grow["game_id"],
                grow["week"],
                h_name,
                a_name,
                school_to_program.get(h_sid),
                school_to_program.get(a_sid),
                hs,
                as_,
                hc_str,
                hc_num,
                grow["neutral_site"],
                start_utc,
                status,
                h_div,
                a_div,
                grow["conference_game"],
                grow["postseason"],
                tipoff,
                date_only,
                game_date,
                unscale(grow["home_cors_delta"], 10000),
                unscale(grow["away_cors_delta"], 10000),
                int(grow["game_id"] in live_impacts),
                bev,
                bev_basis,
                aev,
                grow["aev_tier"],
                aev_est,
                aev_ev,
                exc_anchor,
                src_game,
                bev_html,
                aev_html,
                grow["pick_path"],
                grow["ncaa_round"],
                names.get(grow["game_id"], ""),
            ))
            if len(game_batch) >= 15000:
                out.executemany(
                    "INSERT INTO games(season_id, archive_game_id, week, home_school, away_school, home_program_id, "
                    "away_program_id, home_score, away_score, home_handicap, home_handicap_num, "
                    "neutral_site, start_utc, status, home_division, away_division, conference_game, "
                    "postseason, tipoff_label, date_only, game_date, home_cors_delta, away_cors_delta, "
                    "impact_provisional, bev, bev_basis, aev, aev_tier, aev_estimated, aev_evidence, excitement_anchor, "
                    "excitement_source_game, bev_html, aev_html, pick_path, ncaa_round, game_name) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    game_batch,
                )
                total_games += len(game_batch)
                game_batch.clear()
        if game_batch:
            out.executemany(
                "INSERT INTO games(season_id, archive_game_id, week, home_school, away_school, home_program_id, "
                "away_program_id, home_score, away_score, home_handicap, home_handicap_num, "
                "neutral_site, start_utc, status, home_division, away_division, conference_game, "
                "postseason, tipoff_label, date_only, game_date, home_cors_delta, away_cors_delta, "
                "impact_provisional, bev, bev_basis, aev, aev_tier, aev_estimated, aev_evidence, excitement_anchor, "
                "excitement_source_game, bev_html, aev_html, pick_path, ncaa_round, game_name) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                game_batch,
            )
            total_games += len(game_batch)
        out.executemany(
            "INSERT INTO provisional_spreads(game_id, home_handicap) SELECT game_id, ? FROM games "
            "WHERE season_id = ? AND archive_game_id = ? AND home_handicap IS NULL",
            provisional_rows,
        )

        # Guide-only football seasons still belong in program series and in
        # pregame records when their archived spread exists. They have no FINAL ranks.
        names_to_program = {schools_by_id[k]["canonical_name"]: v for k,v in school_to_program.items()}
        early_rows = []
        for g in src.execute("SELECT * FROM early_excitement_games ORDER BY year,entry_id"):
            handicap = unscale(g["home_handicap"],100)
            early_rows.append((year_to_season_id[g["year"]],g["week"],g["game_date"],g["away_school"],g["home_school"],
                               names_to_program.get(g["away_school"]),names_to_program.get(g["home_school"]),
                               g["away_score"],g["home_score"],g["neutral_site"],handicap,
                               None if handicap is None else f"{handicap:.2f}",g["bev"],expand_basis(g["bev_basis"]),
                               g["aev"],expand_evidence(g["aev_evidence"]),g["anchor"],g["source_game"]))
        out.executemany(
            "INSERT INTO games(season_id,week,game_date,away_school,home_school,away_program_id,home_program_id,"
            "away_score,home_score,neutral_site,home_handicap_num,home_handicap,bev,bev_basis,aev,aev_evidence,"
            "excitement_anchor,excitement_source_game,status,aev_estimated,date_only) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'final',1,1)",early_rows)
        total_games += len(early_rows)

        # Picks
        pick_rows = [
            (
                r["canonical_path"], sport_id, r["edition"], r["date_label"], r["source_path"],
                r["home_school"], r["home_rank"], r["home_record"], r["home_mark"],
                r["away_school"], r["away_rank"], r["away_record"], r["away_mark"],
                r["neutral_site"], r["home_margin"], r["win_chance"],
                " · ".join(filter(None, (r["play_label"], "Cancelled"))) if r["canonical_path"] in cancelled_pick_paths else r["play_label"],
                r["bev"], r["aev"], r["share_icon_path"], r["share_icon_size"],
            )
            for r in src.execute("SELECT * FROM picks")
        ]
        if pick_rows:
            out.executemany(
                "INSERT OR REPLACE INTO picks(canonical_path, sport_id, edition, date_label, source_path, "
                "home_school, home_rank, home_record, home_mark, away_school, away_rank, away_record, "
                "away_mark, neutral_site, home_margin, win_chance, play_label, bev, aev, "
                "share_icon_path, share_icon_size) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                pick_rows,
            )

        # Performance seasons & blobs
        perf_rows = [
            (sport_id, r["year"], r["summary_json"], r["report_json_zlib"] or b"")
            for r in src.execute("SELECT year, summary_json, report_json_zlib FROM performance_seasons")
        ]
        if perf_rows:
            out.executemany(
                "INSERT OR REPLACE INTO performance_seasons(sport_id, year, summary_json, report_json_zlib) "
                "VALUES (?, ?, ?, ?)",
                perf_rows,
            )
        pblob_rows = [
            (sport_id, r["name"], r["content_type"], r["data_zlib"])
            for r in src.execute("SELECT name, content_type, data_zlib FROM performance_blobs")
        ]
        if pblob_rows:
            out.executemany(
                "INSERT OR REPLACE INTO performance_blobs(sport_id, name, content_type, data_zlib) "
                "VALUES (?, ?, ?, ?)",
                pblob_rows,
            )

        # Tournaments & NCAA champions
        tourn_rows = [(sport_id, *payload) for payload in
                      _tournament_payloads(src, sport_slug, datetime.fromisoformat(meta["built_at_utc"]))]
        if tourn_rows:
            out.executemany(
                "INSERT OR REPLACE INTO tournaments(sport_id, year, method_html, models_json, games_json_zlib) "
                "VALUES (?, ?, ?, ?, ?)",
                tourn_rows,
            )
        ncaa_rows = [
            (sport_id, r["year"], r["winner"], r["record"], r["runner_up"], r["score"])
            for r in src.execute("SELECT * FROM ncaa_champions")
        ]
        if ncaa_rows:
            out.executemany(
                "INSERT OR REPLACE INTO ncaa_champions(sport_id, year, winner, record, runner_up, score) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                ncaa_rows,
            )

        # Dated editions
        ed_rows = [
            (
                sport_id, r["slug"], r["season_year"], r["cutoff_utc"], r["prepared_at"],
                r["title"], r["rankings_json_zlib"], r["forecasts_json_zlib"],
            )
            for r in src.execute("SELECT * FROM editions")
        ]
        if ed_rows:
            out.executemany(
                "INSERT OR REPLACE INTO editions(sport_id, slug, season_year, cutoff_utc, prepared_at, "
                "title, rankings_json_zlib, forecasts_json_zlib) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                ed_rows,
            )

        # Excitement leaders
        exc_rows = [
            (sport_id, r["metric"], r["count"], r["games_json"])
            for r in src.execute("SELECT * FROM excitement_leaders")
        ]
        if exc_rows:
            out.executemany(
                "INSERT OR REPLACE INTO excitement_leaders(sport_id, metric, count, games_json) "
                "VALUES (?, ?, ?, ?)",
                exc_rows,
            )

        # Expanded conference_year_meta -> conference_meta & conference_ooc_meta.
        # Open/active seasons derive conference standings and OOC tables live from games,
        # while finalized seasons keep their archived conference metadata.
        cm_batch: list[tuple] = []
        ooc_batch: list[tuple] = []
        for yrow in src.execute(
            "SELECT cym.year, cym.data_zlib "
            "FROM conference_year_meta cym JOIN seasons s USING(year) "
            "WHERE s.is_final = 1"
        ):
            yr = int(yrow["year"])
            payload = json.loads(zlib.decompress(yrow["data_zlib"]).decode("utf-8"))
            for item in payload.get("cm", []):
                cslug, sid, conf_rec, bw_html, bw_delta, wl_html, wl_delta, p_conf, p_ov = item
                prog_id = school_to_program.get(int(sid))
                if prog_id is not None:
                    cm_batch.append((sport_id, yr, cslug, prog_id, conf_rec, bw_html, bw_delta, wl_html, wl_delta, p_conf, p_ov))
            for item in payload.get("ooc", []):
                cslug, opp_conf, rec_txt, win_pct, avg_m, mslug = item
                ooc_batch.append((sport_id, yr, cslug, opp_conf, rec_txt, win_pct, avg_m, mslug))
        if cm_batch:
            out.executemany(
                "INSERT OR REPLACE INTO conference_meta(sport_id, year, conf_slug, program_id, "
                "conf_record, best_win_html, best_win_delta, worst_loss_html, worst_loss_delta, "
                "proj_conf, proj_overall) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                cm_batch,
            )
        if ooc_batch:
            out.executemany(
                "INSERT OR REPLACE INTO conference_ooc_meta(sport_id, year, conf_slug, opponent_conf, "
                "record_text, win_pct, avg_margin, matchup_slug) VALUES (?,?,?,?,?,?,?,?)",
                ooc_batch,
            )

        sheets = src.execute(
            "SELECT path,data_zlib FROM provenance_blobs WHERE is_public=1 AND path IN (?,?)", HISTORICAL_SOURCE_SHEETS,
        ).fetchall()
        out.executemany(
            "INSERT OR REPLACE INTO blobs(path,content_type,is_final,data_zlib) VALUES (?,'text/plain; charset=utf-8',0,?)",
            sheets,
        )

        if sport_slug == "cbb":
            _export_cbb_net(src, out, year_to_season_id, school_to_program)

        return {
            f"{sport_slug}_seasons": len(year_to_season_id),
            f"{sport_slug}_programs": len(school_to_program),
            f"{sport_slug}_rankings": total_rankings,
            f"{sport_slug}_games": total_games,
            f"{sport_slug}_picks": len(pick_rows),
            f"{sport_slug}_blobs": len(sheets),
        }
    finally:
        src.close()


def _export_cbb_net(src, out, seasons, programs):
    tables = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {"cbb_net_snapshots", "cbb_net_rankings"} <= tables:
        return
    from .archive_net import counted_games
    from .team_sheets import quadrant

    for snap in src.execute("""SELECT n.*,b.as_of_date AS baseline_date FROM cbb_net_snapshots n
            LEFT JOIN cbb_net_snapshots b ON b.snapshot_id=n.baseline_snapshot_id
            WHERE n.as_of_date=(SELECT max(as_of_date) FROM cbb_net_snapshots WHERE year=n.year)"""):
        if snap["year"] not in seasons:
            continue
        season = seasons[snap["year"]]
        rows = {r["school_id"]: dict(r) for r in src.execute(
            "SELECT * FROM cbb_net_rankings WHERE snapshot_id=?", (snap["snapshot_id"],))
            if r["school_id"] in programs}
        records = {team: [0] * 10 for team in rows}
        for game in counted_games(src, snap["year"], snap["cutoff_utc"]):
            home, away = game["home_school_id"], game["away_school_id"]
            if home not in rows or away not in rows:
                continue
            home_won = game["home_score"] > game["away_score"]
            for team, opp, site, lost in ((home, away, "home", not home_won), (away, home, "away", home_won)):
                q = quadrant(rows[opp]["rank"], "neutral" if game["neutral_site"] else site)
                records[team][lost] += 1
                records[team][2 * q + lost] += 1
        out.execute("INSERT INTO cbb_net_snapshots VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (season, snap["as_of_date"], snap["baseline_date"] or "", snap["cutoff_utc"],
                     snap["model_version"], snap["games_counted"], snap["box_score_games"],
                     snap["hca_eff"], snap["hca_val"], dict(snap).get("bubble_pythag")))
        out.executemany("INSERT INTO cbb_net_rankings VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", [
            (season, programs[team], r["rank"], r["prev_rank"], r["combined_score"], r["efficiency"],
             r["efficiency_rank"], r["value"], r["value_rank"], *records[team],
             r.get("wab"), r.get("wab_rank"), r.get("prev_wab"), r.get("prev_wab_rank"),
             r.get("net_off_eff"), r.get("net_def_eff"))
            for team, r in rows.items()])


def _refresh_basketball_summaries(con: sqlite3.Connection) -> None:
    """Derive basketball's season summaries and all-time leaders from the games being published.

    Basketball updates grade finals and price new fixtures without rewriting these archive rows.
    """
    sport = con.execute("SELECT sport_id FROM sports WHERE slug = 'cbb'").fetchone()
    if sport is None:
        return
    sport_id = sport[0]
    previous_factory, con.row_factory = con.row_factory, sqlite3.Row
    try:
        years = [r["year"] for r in con.execute("SELECT year FROM performance_seasons WHERE sport_id = ?", (sport_id,))]
        for year in years:
            report = build_cbb_performance_report(con, year)
            if report is not None:
                con.execute(
                    "UPDATE performance_seasons SET summary_json = ? WHERE sport_id = ? AND year = ?",
                    (json.dumps(report["summary"], separators=(",", ":")), sport_id, year),
                )

        for metric in ("BEV", "AEV"):
            field = metric.lower()
            scored = (
                "FROM games g JOIN seasons sn USING(season_id) "
                f"WHERE sn.sport_id = ? AND g.status != 'cancelled' AND g.{field} IS NOT NULL"
            )
            count = con.execute(f"SELECT COUNT(*) {scored}", (sport_id,)).fetchone()[0]
            tenth = con.execute(
                f"SELECT g.{field} {scored} ORDER BY g.{field} DESC LIMIT 1 OFFSET 9", (sport_id,)
            ).fetchone()
            # Ties are settled at the published precision, so keep every score that can round to tenth place.
            floor = round(tenth[0], 1) - 0.05 - 1e-9 if tenth else 0.0
            games = [
                {
                    "sport": "cbb",
                    "year": g["year"],
                    "when": _game_day(g),
                    "away": g["away_school"],
                    "home": g["home_school"],
                    "anchor": g["excitement_anchor"],
                    "bev": f'{g["bev"]:.1f}',
                    "aev": None if g["aev"] is None else f'{g["aev"]:.1f}',
                    "final": "" if g["home_score"] is None else f'{g["away_score"]}–{g["home_score"]}',
                    "bev_basis": g["bev_basis"] or "Pregame CORS",
                    "aev_basis": g["aev_evidence"] if g["aev"] is not None else "",
                }
                for g in con.execute(f"SELECT g.*, sn.year {scored} AND g.{field} >= ?", (sport_id, floor))
            ]
            con.execute(
                "UPDATE excitement_leaders SET count = ?, games_json = ? WHERE sport_id = ? AND metric = ?",
                (
                    count,
                    json.dumps(_top_leaders(games, metric), separators=(",", ":"), ensure_ascii=False),
                    sport_id,
                    metric,
                ),
            )
    finally:
        con.row_factory = previous_factory


def export_from_archives(
    data_dir: Path,
    assets_dir: Path,
    output_db: Path,
    *,
    release_id: str | None = None,
) -> dict[str, int | str]:
    """Compile the public read-only serving database purely from offline data/*.sqlite3 archives."""
    data_dir = data_dir.resolve()
    assets_dir = assets_dir.resolve()
    output_db = output_db.resolve()
    output_db.parent.mkdir(parents=True, exist_ok=True)

    built_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    if release_id is None:
        release_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    fd, tmp_name = tempfile.mkstemp(prefix=".sportsrank-db-", suffix=".sqlite3", dir=output_db.parent)
    os.close(fd)
    tmp_path = Path(tmp_name)

    try:
        con = sqlite3.connect(tmp_path)
        con.execute("PRAGMA journal_mode = MEMORY")
        con.execute("PRAGMA synchronous = OFF")
        init_database(con)

        stats: dict[str, int | str] = {
            "schema_version": SCHEMA_VERSION,
            "release_id": release_id,
            "built_at_utc": built_at,
            "stored_pages": 0,
        }

        cfb_marks = program_logo_paths(assets_dir) if assets_dir.is_dir() else {}
        for name in ("cfb-archive.sqlite3", "cbb-archive.sqlite3"):
            arc = data_dir / name
            if not arc.is_file():
                raise FileNotFoundError(f"Missing offline sport archive: {arc}")
            stats.update(_export_sport_from_archive(con, arc, assets_dir, cfb_marks))
        _refresh_basketball_summaries(con)
        from .attribution_index import export_attribution_tables
        from .schema import connect_readonly
        from .title_audit_index import export_uncertainty_tables
        cfb_arc = data_dir / "cfb-archive.sqlite3"
        cfb_inputs = None
        src_cfb = connect_readonly(cfb_arc)
        try:
            has_replay = src_cfb.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='replay_inputs'"
            ).fetchone() is not None
            if has_replay:
                missing = src_cfb.execute(
                    "SELECT 1 FROM seasons s WHERE s.is_ranked=1 "
                    "AND NOT EXISTS (SELECT 1 FROM replay_inputs r WHERE r.year=s.year) LIMIT 1"
                ).fetchone()
                if missing is None and src_cfb.execute("SELECT 1 FROM seasons WHERE is_ranked=1 LIMIT 1").fetchone():
                    from .archive import load_cfb_season_inputs
                    cfb_inputs = load_cfb_season_inputs(cfb_arc)
        finally:
            src_cfb.close()
        stats.update(export_attribution_tables(con, inputs=cfb_inputs))
        if cfb_inputs is not None:
            stats.update(export_uncertainty_tables(con, season_inputs=cfb_inputs))
        build_card_previews(con, assets_dir)

        # Include historical .source.txt text files as public blobs if present on disk
        for path in HISTORICAL_SOURCE_SHEETS:
            fp = assets_dir / path.lstrip("/")
            if fp.is_file():
                con.execute(
                    "INSERT OR REPLACE INTO blobs(path, content_type, is_final, data_zlib) VALUES (?, ?, 0, ?)",
                    (path, "text/plain; charset=utf-8", _compress_bytes(fp.read_bytes())),
                )

        stats["stored_blobs"] = con.execute("SELECT COUNT(*) FROM blobs").fetchone()[0]
        build_impact_index(con)
        build_aging_index(con)
        build_records_index(con)
        build_chaos_index(con)
        build_resume_index(con)
        build_venue_index(con)
        build_double_index(con)
        build_simulator_index(con)
        build_rooting_index(con, built_at)
        _store_bracket_odds(con)
        from .og_image import export_og_images
        stats.update(export_og_images(con, assets_dir))
        _store_season_finals(con)
        _store_courts(con)
        stats["wire_stories"] = build_wire_index(con)
        _store_asset_hashes(con, assets_dir)
        con.executemany(
            "INSERT INTO meta(key, value) VALUES (?, ?)",
            [(k, str(v)) for k, v in stats.items()],
        )
        con.commit()
        con.execute("PRAGMA journal_mode = DELETE")
        con.execute("ANALYZE")
        con.execute("VACUUM")
        con.close()

        tmp_path.chmod(0o644)
        tmp_path.replace(output_db)
        stats["bytes"] = output_db.stat().st_size
        return stats
    finally:
        tmp_path.unlink(missing_ok=True)
