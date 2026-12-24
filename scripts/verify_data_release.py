"""Fast data-only verification gate for scheduled SportsRank archive updates."""

from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import timedelta
import json
from pathlib import Path
import re
import sqlite3
import sys
import time
from urllib.parse import quote

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lxml import html

from scripts import archive_doctor
from scripts.verify_web_parity import _call, _load_legacy_paths, has_retired_link
from web.app import create_app
from web.archive import ARCHIVE_SCHEMA_VERSION, provisional_spreads
from web.conference_policies import rules_notes
from web.legacy import HISTORICAL_SOURCE_SHEETS, PUBLIC_ORIGIN, checkpoint_url
from web.render import mark_src
from web.render_conferences import _UNAFFILIATED, conference_slug
from web.schema import SCHEMA_VERSION
from web.simulator_index import title_week

_PNG_HEADER = b"\x89PNG\r\n\x1a\n"
_CANDIDATE_RE = re.compile(r"^candidate-[0-9a-f]{64}$")
_PUBLISHED_RE = re.compile(r"^[0-9a-f]{40}-[1-9][0-9]*-[1-9][0-9]*$")
_DEV_RELEASE_RE = re.compile(r"^(?:[0-9]{8}T[0-9]{6}Z|dev(?:-[A-Za-z0-9._-]+)?)$")
_UPDATED_AT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")
_CANONICAL_RE = re.compile(rb'<link rel="canonical" href="([^"]*)"')
_DESCRIPTION_RE = re.compile(rb'<meta name="description" content="([^"]*)"')


def head_metadata_problem(body: bytes) -> str | None:
    """Why a rendered page lacks one public canonical URL and a description, or None."""
    head = body.split(b"</head>", 1)[0]
    canonicals = _CANONICAL_RE.findall(head)
    if len(canonicals) != 1:
        return f"{len(canonicals)} canonical links"
    if not canonicals[0].startswith(PUBLIC_ORIGIN.encode() + b"/"):
        return f"canonical {canonicals[0].decode(errors='replace')} is off {PUBLIC_ORIGIN}"
    descriptions = _DESCRIPTION_RE.findall(head)
    if len(descriptions) != 1 or not descriptions[0].strip():
        return "no description"
    return None

_CORE_HTML_ROUTES: tuple[str, ...] = (
    "/",
    "/cfb",
    "/cbb",
    "/cfb/teams",
    "/cbb/teams",
    "/cfb/conferences",
    "/cbb/conferences",
    "/cfb/performance",
    "/cbb/performance",
    "/cfb/playoff",
    "/cbb/bracket",
    "/cbb/bubble",
    "/cfb/records",
    "/cbb/records",
    "/cfb/performance/explore",
    "/cbb/performance/explore",
    "/excitement/grades",
    "/excitement/bev",
    "/excitement/aev",
    "/cfb/games",
    "/cbb/games?scope=current",
    "/cfb/simulator?conf=sec",
    "/cbb/simulator?conf=acc",
    "/cbb/current",
    "/cbb/seasons",
    "/watch",
)

_HOT_LEGACY_PATHS: tuple[str, ...] = (
    "/index.html",
    "/cfb/index.html",
    "/cfb/cfb.html",
    "/cbb/index.html",
    "/cbb/current.html",
    "/cfb/teams/index.html",
    "/cbb/teams/index.html",
    "/cfb/conferences/index.html",
    "/cbb/conferences/index.html",
    "/cfb/performance/index.html",
    "/cbb/performance/index.html",
    "/excitement/grades.html",
    "/excitement/bev.html",
    "/excitement/aev.html",
    "/cfb/history/nc_FBS_CFB_output.html",
    "/cfb/history/wt_FBS_CFB_output.html",
    "/cfb/history/conference-honors.html",
    "/cbb/history/ncaa-champions.html",
    "/cbb/seasons/index.html",
    "/cbb/tournaments/index.html",
)

_SERVING_TABLES = (
    "meta",
    "sports",
    "programs",
    "seasons",
    "checkpoints",
    "rankings",
    "games",
    "provisional_spreads",
    "pages",
    "conference_meta",
    "conference_ooc_meta",
    "conference_season_records",
    "conference_sim_schedules",
    "card_preview_scores",
    "blobs",
)

_ARCHIVE_TABLES = (
    "meta",
    "schools",
    "conferences",
    "seasons",
    "checkpoints",
    "rankings",
    "games",
    "early_excitement_games",
    "picks",
    "performance_seasons",
    "performance_blobs",
    "tournaments",
    "ncaa_champions",
    "editions",
    "excitement_leaders",
    "provenance_blobs",
)

_SEASON_HISTORY_TABLES = (
    "seasons",
    "checkpoints",
    "games",
    "early_excitement_games",
    "performance_seasons",
    "tournaments",
    "ncaa_champions",
    "home_courts",
    "conference_year_meta",
    "spread_digests",
    "replay_inputs",
)


def _open_readonly(path: Path) -> sqlite3.Connection:
    uri = f"file:{quote(str(path.resolve()))}?mode=ro"
    con = sqlite3.connect(uri, uri=True, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA query_only = ON")
    return con


def _table_names(con: sqlite3.Connection) -> set[str]:
    return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _check_sqlite_db(path: Path, label: str, required_tables: tuple[str, ...], failures: list[str]) -> sqlite3.Connection | None:
    if not path.is_file() or path.stat().st_size <= 0:
        failures.append(f"{label} missing or empty: {path}")
        return None
    try:
        con = _open_readonly(path)
        qc = con.execute("PRAGMA quick_check").fetchall()
        if [tuple(r) for r in qc] != [("ok",)]:
            failures.append(f"{label} PRAGMA quick_check failed: {[tuple(r) for r in qc]}")
            con.close()
            return None
        tables = _table_names(con)
        missing = [t for t in required_tables if t not in tables]
        if missing:
            failures.append(f"{label} missing required tables: {', '.join(missing)}")
            con.close()
            return None
        return con
    except sqlite3.Error as exc:
        failures.append(f"{label} SQLite check failed: {exc}")
        return None


def _check_release_id(serving_meta: dict[str, str], expected_release_id: str | None, failures: list[str]) -> str:
    release_id = serving_meta.get("release_id", "").strip()
    if not release_id:
        failures.append("serving DB meta.release_id is missing or empty")
        return ""
    if expected_release_id is not None:
        if release_id != expected_release_id:
            failures.append(f"serving release_id {release_id!r} != expected {expected_release_id!r}")
        if not (_CANDIDATE_RE.fullmatch(release_id) or _PUBLISHED_RE.fullmatch(release_id)):
            failures.append(f"serving release_id {release_id!r} does not match candidate/published format")
    elif not (_CANDIDATE_RE.fullmatch(release_id) or _PUBLISHED_RE.fullmatch(release_id) or _DEV_RELEASE_RE.fullmatch(release_id)):
        failures.append(f"serving release_id {release_id!r} has invalid format")
    return release_id


def _check_archive_and_consistency(
    serving: sqlite3.Connection,
    archives: dict[str, sqlite3.Connection],
    serving_meta: dict[str, str],
    failures: list[str],
) -> None:
    if serving_meta.get("schema_version") != SCHEMA_VERSION:
        failures.append(f"serving schema_version {serving_meta.get('schema_version')!r} != {SCHEMA_VERSION!r}")

    sport_rows = {r["slug"]: r for r in serving.execute("SELECT * FROM sports")}
    if set(sport_rows) != {"cfb", "cbb"}:
        failures.append(f"serving sports mismatch: expected cfb & cbb, got {sorted(sport_rows)}")
        return

    pages_count = serving.execute("SELECT COUNT(*) FROM pages").fetchone()[0]
    if "stored_pages" in serving_meta and pages_count != int(serving_meta["stored_pages"]):
        failures.append(f"serving pages count {pages_count} != meta.stored_pages {serving_meta['stored_pages']}")

    for slug, arc in archives.items():
        arc_meta = dict(arc.execute("SELECT key, value FROM meta"))
        if arc_meta.get("schema_version") != ARCHIVE_SCHEMA_VERSION:
            failures.append(f"{slug} archive schema_version {arc_meta.get('schema_version')!r} != {ARCHIVE_SCHEMA_VERSION!r}")
        if arc_meta.get("sport_slug") != slug:
            failures.append(f"{slug} archive sport_slug {arc_meta.get('sport_slug')!r} != {slug!r}")
        arc_current = int(arc_meta.get("current_season") or 0)
        srv_sport = sport_rows[slug]
        srv_id = int(srv_sport["sport_id"])
        if arc_current <= 0 or int(srv_sport["current_season"]) != arc_current:
            failures.append(f"{slug} current_season mismatch: serving={srv_sport['current_season']}, archive={arc_current}")

        if arc.execute("SELECT COUNT(*) FROM conferences").fetchone()[0] <= 0:
            failures.append(f"{slug} archive has no conferences")

        srv_seasons = [
            tuple(r)
            for r in serving.execute(
                "SELECT year, is_ranked, is_final, latest_checkpoint FROM seasons WHERE sport_id=? ORDER BY year",
                (srv_id,),
            )
        ]
        arc_seasons = [
            tuple(r)
            for r in arc.execute(
                "SELECT year, is_ranked, is_final, latest_checkpoint FROM seasons ORDER BY year"
            )
        ]
        if not arc_seasons or srv_seasons != arc_seasons:
            failures.append(f"{slug} seasons mismatch between serving ({len(srv_seasons)}) and archive ({len(arc_seasons)})")

        arc_programs = arc.execute(
            "SELECT COUNT(*) FROM schools WHERE slug IS NOT NULL AND slug != ''"
        ).fetchone()[0]
        srv_programs = serving.execute("SELECT COUNT(*) FROM programs WHERE sport_id=?", (srv_id,)).fetchone()[0]
        if srv_programs <= 0 or srv_programs != arc_programs:
            failures.append(f"{slug} programs count mismatch: serving={srv_programs}, archive={arc_programs}")

        arc_cps = arc.execute("SELECT COUNT(*) FROM checkpoints c JOIN seasons s USING(year)").fetchone()[0]
        srv_cps = serving.execute(
            "SELECT COUNT(*) FROM checkpoints cp JOIN seasons sn USING(season_id) WHERE sn.sport_id=?", (srv_id,)
        ).fetchone()[0]
        if srv_cps <= 0 or srv_cps != arc_cps:
            failures.append(f"{slug} checkpoints count mismatch: serving={srv_cps}, archive={arc_cps}")

        arc_ranks = arc.execute(
            "SELECT COUNT(*) FROM rankings r JOIN checkpoints c USING(checkpoint_id) "
            "JOIN seasons s USING(year) JOIN schools sc USING(school_id) "
            "WHERE sc.slug IS NOT NULL AND sc.slug != ''"
        ).fetchone()[0]
        srv_ranks = serving.execute(
            "SELECT COUNT(*) FROM rankings r JOIN checkpoints cp USING(checkpoint_id) "
            "JOIN seasons sn USING(season_id) WHERE sn.sport_id=?",
            (srv_id,),
        ).fetchone()[0]
        if srv_ranks <= 0 or srv_ranks != arc_ranks:
            failures.append(f"{slug} rankings count mismatch: serving={srv_ranks}, archive={arc_ranks}")

        arc_games = (
            arc.execute("SELECT COUNT(*) FROM games g JOIN seasons s USING(year)").fetchone()[0]
            + arc.execute("SELECT COUNT(*) FROM early_excitement_games e JOIN seasons s USING(year)").fetchone()[0]
        )
        srv_games = serving.execute(
            "SELECT COUNT(*) FROM games g JOIN seasons sn USING(season_id) WHERE sn.sport_id=?", (srv_id,)
        ).fetchone()[0]
        if srv_games <= 0 or srv_games != arc_games:
            failures.append(f"{slug} games count mismatch: serving={srv_games}, archive={arc_games}")

        for table in (
            "picks",
            "performance_seasons",
            "performance_blobs",
            "tournaments",
            "ncaa_champions",
            "editions",
            "excitement_leaders",
        ):
            arc_cnt = arc.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            srv_cnt = serving.execute(f"SELECT COUNT(*) FROM {table} WHERE sport_id=?", (srv_id,)).fetchone()[0]
            if srv_cnt != arc_cnt:
                failures.append(f"{slug} {table} count mismatch: serving={srv_cnt}, archive={arc_cnt}")

        for sheet_row in arc.execute(
            "SELECT path FROM provenance_blobs WHERE is_public=1 AND path IN (?, ?)", HISTORICAL_SOURCE_SHEETS
        ):
            if not serving.execute("SELECT 1 FROM blobs WHERE path=?", (sheet_row["path"],)).fetchone():
                failures.append(f"{slug} missing public source blob {sheet_row['path']}")

        # Archived results and checkpoints must be usable in every season.
        bad_half_null = arc.execute(
            "SELECT COUNT(*) FROM games WHERE (home_score IS NULL) != (away_score IS NULL)"
        ).fetchone()[0]
        if bad_half_null:
            failures.append(f"{slug} archive has {bad_half_null} games with half-null scores")

        bad_scores = arc.execute(
            "SELECT COUNT(*) FROM games WHERE home_score IS NOT NULL AND "
            "(typeof(home_score) != 'integer' OR typeof(away_score) != 'integer' "
            "OR home_score < 0 OR away_score < 0)"
        ).fetchone()[0]
        if bad_scores:
            failures.append(f"{slug} archive has {bad_scores} games with invalid negative/non-integer scores")

        srv_bad_half_null = serving.execute(
            "SELECT COUNT(*) FROM games g JOIN seasons sn USING(season_id) "
            "WHERE sn.sport_id=? AND (g.home_score IS NULL) != (g.away_score IS NULL)",
            (srv_id,),
        ).fetchone()[0]
        if srv_bad_half_null:
            failures.append(f"{slug} serving DB has {srv_bad_half_null} games with half-null scores")

        srv_bad_scores = serving.execute(
            "SELECT COUNT(*) FROM games g JOIN seasons sn USING(season_id) "
            "WHERE sn.sport_id=? AND g.home_score IS NOT NULL AND g.away_score IS NOT NULL AND "
            "(typeof(g.home_score) != 'integer' OR typeof(g.away_score) != 'integer' "
            "OR g.home_score < 0 OR g.away_score < 0)",
            (srv_id,),
        ).fetchone()[0]
        if srv_bad_scores:
            failures.append(f"{slug} serving DB has {srv_bad_scores} games with invalid negative/non-integer scores")

        arc_game_scores = list(map(
            tuple,
            arc.execute(
                "SELECT g.year, g.game_id, g.home_score, g.away_score "
                "FROM games g JOIN seasons s USING(year) ORDER BY g.year, g.game_id"
            ),
        ))
        srv_game_scores = list(map(
            tuple,
            serving.execute(
                "SELECT sn.year, g.archive_game_id, g.home_score, g.away_score "
                "FROM games g JOIN seasons sn USING(season_id) "
                "WHERE sn.sport_id=? AND g.archive_game_id IS NOT NULL ORDER BY sn.year, g.archive_game_id",
                (srv_id,),
            ),
        ))
        if srv_game_scores != arc_game_scores:
            failures.append(f"{slug} serving DB game scores differ from archive")

        # A provisional line is display-only. It never sits beside an issued line or a result.
        srv_provisional, overlapping = serving.execute(
            "SELECT COUNT(*), COALESCE(SUM(g.home_handicap IS NOT NULL OR g.status != 'scheduled' "
            "OR sn.is_final), 0) FROM provisional_spreads p JOIN games g USING(game_id) "
            "JOIN seasons sn USING(season_id) WHERE sn.sport_id=?",
            (srv_id,),
        ).fetchone()
        if overlapping or srv_provisional != len(provisional_spreads(arc)):
            failures.append(f"{slug} serving provisional spreads differ from archive or overlap issued forecasts")

        arc_early_scores = list(map(
            tuple,
            arc.execute(
                "SELECT e.year, e.week, e.game_date, e.home_school, e.away_school, e.home_score, e.away_score "
                "FROM early_excitement_games e JOIN seasons s USING(year) "
                "ORDER BY e.year, e.week, e.game_date, e.home_school, e.away_school, e.home_score, e.away_score"
            ),
        ))
        srv_early_scores = list(map(
            tuple,
            serving.execute(
                "SELECT sn.year, g.week, g.game_date, g.home_school, g.away_school, g.home_score, g.away_score "
                "FROM games g JOIN seasons sn USING(season_id) "
                "WHERE sn.sport_id=? AND g.archive_game_id IS NULL "
                "ORDER BY sn.year, g.week, g.game_date, g.home_school, g.away_school, g.home_score, g.away_score",
                (srv_id,),
            ),
        ))
        if srv_early_scores != arc_early_scores:
            failures.append(f"{slug} serving DB early excitement game scores differ from archive")

        for srow in arc.execute("SELECT * FROM seasons ORDER BY year"):
            yr = int(srow["year"])
            if srow["is_final"] and srow["is_ranked"]:
                if srow["latest_checkpoint"] != "FINAL":
                    failures.append(f"{slug} finalized season {yr} latest_checkpoint={srow['latest_checkpoint']!r} != 'FINAL'")
                cps = arc.execute(
                    "SELECT cp.checkpoint_id, cp.code, "
                    "(SELECT COUNT(*) FROM rankings r WHERE r.checkpoint_id = cp.checkpoint_id) AS rank_cnt "
                    "FROM checkpoints cp WHERE cp.year=?",
                    (yr,),
                ).fetchall()
                if not cps or not any(c["code"] == "FINAL" for c in cps):
                    failures.append(f"{slug} finalized season {yr} missing FINAL checkpoint")
                if any(c["rank_cnt"] <= 0 for c in cps):
                    failures.append(f"{slug} finalized season {yr} has an empty checkpoint")
                fin_games = arc.execute(
                    "SELECT COUNT(*) FROM games WHERE year=? AND home_score IS NOT NULL AND away_score IS NOT NULL",
                    (yr,),
                ).fetchone()[0]
                if fin_games <= 0:
                    failures.append(f"{slug} finalized season {yr} has no completed games")
            elif srow["is_final"] and not srow["is_ranked"]:
                early_bad = arc.execute(
                    "SELECT COUNT(*) FROM early_excitement_games WHERE year=? AND "
                    "(home_score IS NULL OR away_score IS NULL OR home_score < 0 OR away_score < 0)",
                    (yr,),
                ).fetchone()[0]
                early_cnt = arc.execute("SELECT COUNT(*) FROM early_excitement_games WHERE year=?", (yr,)).fetchone()[0]
                if early_cnt <= 0 or early_bad:
                    failures.append(f"{slug} early finalized season {yr} invalid early_excitement_games (cnt={early_cnt}, bad={early_bad})")

            if not srow["is_final"] or yr == arc_current:
                if not srow["latest_checkpoint"]:
                    failures.append(f"{slug} active/current season {yr} missing latest_checkpoint")
                else:
                    cp_rank = arc.execute(
                        "SELECT COUNT(*) FROM rankings r JOIN checkpoints c USING(checkpoint_id) "
                        "WHERE c.year=? AND c.code=?",
                        (yr, srow["latest_checkpoint"]),
                    ).fetchone()[0]
                    if cp_rank <= 0:
                        failures.append(f"{slug} active/current season {yr} latest_checkpoint {srow['latest_checkpoint']!r} has no rankings")
                if not _UPDATED_AT_RE.match(srow["updated_at"] or ""):
                    failures.append(f"{slug} active/current season {yr} invalid updated_at {srow['updated_at']!r}")

    # Card preview scores consistency
    game_bevs = serving.execute(
        "SELECT DISTINCT s.slug, printf('%.1f', g.bev) AS score "
        "FROM games g JOIN seasons sn USING(season_id) JOIN sports s USING(sport_id) "
        "WHERE g.bev IS NOT NULL"
    ).fetchall()
    if game_bevs:
        preview_rows = {
            (r["sport"], r["score"]): r
            for r in serving.execute("SELECT sport, score, length(bottom_rows) AS rows_len, icon FROM card_preview_scores")
        }
        if not preview_rows:
            failures.append("card_preview_scores is empty despite games with BEV")
        for r in game_bevs:
            key = (r["slug"], r["score"])
            prow = preview_rows.get(key)
            if prow is None:
                failures.append(f"card_preview_scores missing {key}")
            elif prow["rows_len"] <= 0 or not bytes(prow["icon"]).startswith(_PNG_HEADER):
                failures.append(f"card_preview_scores invalid payload for {key}")


def _check_archive_history(
    archive: sqlite3.Connection,
    sport: str,
    candidate_path: Path,
    baseline_path: Path,
    failures: list[str],
) -> None:
    """Preserve archive content outside the predecessor's open season."""
    try:
        if baseline_path.samefile(candidate_path):
            failures.append(f"{sport} baseline archive must be separate from the candidate")
            return
        archive.execute("ATTACH DATABASE ? AS baseline", (baseline_path.resolve().as_uri() + "?mode=ro",))
        if [tuple(row) for row in archive.execute("PRAGMA baseline.quick_check")] != [("ok",)]:
            failures.append(f"{sport} baseline archive failed SQLite quick_check")
            return
        baseline_meta = dict(archive.execute("SELECT key, value FROM baseline.meta"))
        current = archive.execute("SELECT value FROM main.meta WHERE key='current_season'").fetchone()
        if (current is None or baseline_meta.get("current_season") != current[0]
                or baseline_meta.get("sport_slug") != sport
                or baseline_meta.get("schema_version") != ARCHIVE_SCHEMA_VERSION):
            failures.append(f"{sport} baseline archive must match the sport, schema, and active season")
            return
        open_season = archive.execute(
            "SELECT year FROM baseline.seasons WHERE year=? AND NOT is_final", (current[0],)
        ).fetchone()
        params = {"open_year": open_season[0] if open_season else None}

        history = [
            (f"historical {table}", f"SELECT * FROM {{db}}.{table} WHERE year IS NOT :open_year", False)
            for table in _SEASON_HISTORY_TABLES
        ]
        history.extend((
            ("historical rankings", "SELECT r.* FROM {db}.rankings r JOIN {db}.checkpoints c "
             "USING(checkpoint_id) WHERE c.year IS NOT :open_year", False),
            ("historical editions", "SELECT * FROM {db}.editions WHERE season_year IS NOT :open_year", False),
        ))
        # Existing identifiers and issued evidence are retained even as new rows are added.
        history.extend(
            (f"retained {table}", f"SELECT * FROM {{db}}.{table}", True)
            for table in ("schools", "conferences", "picks", "editions", "provenance_blobs")
        )
        for label, query, allow_additions in history:
            before = query.format(db="baseline")
            after = query.format(db="main")
            if archive.execute(f"{before} EXCEPT {after} LIMIT 1", params).fetchone() or (
                not allow_additions and archive.execute(f"{after} EXCEPT {before} LIMIT 1", params).fetchone()
            ):
                failures.append(f"{sport} {label} differ from the baseline archive")
    except (OSError, sqlite3.Error) as exc:
        failures.append(f"{sport} baseline archive comparison failed: {exc}")


def _rules_notes(serving: sqlite3.Connection) -> list[str]:
    """Report open-season simulators without their own confirmed rules. These notes never fail a release."""
    notes = []
    for slug, year, season_id in serving.execute(
        "SELECT s.slug, sn.year, sn.season_id FROM sports s JOIN seasons sn "
        "ON sn.sport_id=s.sport_id AND sn.year=s.current_season WHERE sn.is_final=0 ORDER BY s.slug"
    ):
        conferences = {
            conference_slug(name)
            for (name,) in serving.execute("SELECT DISTINCT conference FROM season_members WHERE season_id=?", (season_id,))
            if name not in _UNAFFILIATED
        }
        notes.extend(rules_notes(slug, year, conferences))
    return notes


def _safe_call(app, path: str) -> tuple[int, dict[str, str], bytes]:
    try:
        return _call(app, path)
    except Exception as exc:
        return 500, {}, repr(exc).encode("utf-8", "replace")


def _sample_teams(con: sqlite3.Connection, sport_id: int, season_id: int, latest_cp: str, limit: int = 30) -> list[str]:
    rows = con.execute(
        "SELECT p.slug FROM rankings r "
        "JOIN checkpoints cp ON cp.checkpoint_id = r.checkpoint_id "
        "JOIN programs p ON p.program_id = r.program_id "
        "WHERE cp.season_id = ? AND cp.code = ? ORDER BY r.rank ASC, p.slug ASC",
        (season_id, latest_cp),
    ).fetchall()
    slugs = [r["slug"] for r in rows]
    if not slugs:
        slugs = [
            r["slug"]
            for r in con.execute("SELECT slug FROM programs WHERE sport_id=? ORDER BY slug ASC LIMIT ?", (sport_id, limit))
        ]
    if len(slugs) <= limit:
        return slugs
    top = slugs[:15]
    bottom = slugs[-5:]
    middle_pool = slugs[15:-5]
    mid_count = limit - len(top) - len(bottom)
    step = len(middle_pool) / mid_count
    middle = [middle_pool[int(i * step)] for i in range(mid_count)]
    return list(dict.fromkeys(top + middle + bottom))


def _stratified_manifest_sample(paths: list[str]) -> list[str]:
    if len(paths) <= 150:
        return list(paths)
    path_set = set(paths)
    chosen: list[str] = [p for p in _HOT_LEGACY_PATHS if p in path_set]
    seen = set(chosen)
    buckets: dict[str, list[str]] = defaultdict(list)
    for p in paths:
        parts = p.split("/")
        prefix = "/".join(parts[:3]) if len(parts) >= 4 else "/"
        buckets[prefix].append(p)
    for prefix in sorted(buckets):
        group = buckets[prefix]
        take = min(len(group), 12)
        indices = [0] if take == 1 else sorted({round(i * (len(group) - 1) / (take - 1)) for i in range(take)})
        for idx in indices:
            item = group[idx]
            if item not in seen:
                seen.add(item)
                chosen.append(item)
    return chosen


def _advancement_columns(sport, label):
    """Columns after a loss, counting back from the national title.

    A quarterfinal loser can legitimately show 100% to reach the quarterfinal.
    A round we cannot place still rules out a national title.
    """
    rounds = (("first round", 4), ("quarterfinal", 3), ("semifinal", 2)) if sport == "cfb" else (
        ("first four", 7), ("opening round", 7), ("first round", 6), ("1st round", 6),
        ("round of 64", 6), ("second round", 5), ("2nd round", 5), ("round of 32", 5),
        ("sweet 16", 4), ("regional semifinal", 4), ("elite 8", 3), ("regional final", 3),
        ("final four", 2), ("national semifinal", 2),
    )
    return next((count for phrase, count in rounds if phrase in label.lower()), 1)


def _postseason_expectations(db):
    """Derive assertions from current fixtures, independently of simulator projections."""
    pages = defaultdict(list)
    columns = {r[1] for r in db.execute("PRAGMA table_info(games)")}
    if not {"postseason", "ncaa_round", "game_name", "status"} <= columns:
        return pages
    for sport, year, season in db.execute("""
        SELECT slug,year,season_id FROM sports JOIN seasons USING(sport_id)
        WHERE year=current_season AND NOT is_final"""):
        start = title_week(year)
        end = start + timedelta(days=7)
        for row in db.execute("""
            SELECT g.home_score,g.away_score,g.postseason,g.ncaa_round,g.game_name,g.status,
                   substr(coalesce(nullif(g.game_date,''),g.start_utc),1,10),g.conference_game,
                   h.slug,a.slug,h.canonical_name,a.canonical_name,m.conference,n.conference
            FROM games g JOIN programs h ON h.program_id=g.home_program_id
            JOIN programs a ON a.program_id=g.away_program_id
            LEFT JOIN season_members m ON m.season_id=g.season_id AND m.program_id=g.home_program_id
            LEFT JOIN season_members n ON n.season_id=g.season_id AND n.program_id=g.away_program_id
            WHERE g.season_id=? AND g.status NOT IN ('cancelled','postponed')""", (season,)):
            hs, aws, post, ncaa, name, status, day, league, home, away, hname, aname, hconf, aconf = row
            teams = [(f"/{sport}/teams/{home}/{year}", hname), (f"/{sport}/teams/{away}/{year}", aname)]
            if sport == "cfb" and post and status == "scheduled" and hs is None and aws is None:
                for href, team in teams:
                    pages["/cfb"].append(("bowl", href, team, 1))
            if hs is None or aws is None or hs == aws:
                continue
            winner, loser = teams if hs > aws else reversed(teams)
            cfp = sport == "cfb" and re.search(r"college football playoff|\bcfp\b", name or "", re.I)
            if cfp or (sport == "cbb" and ncaa):
                route = "/cfb/playoff" if cfp else "/cbb/bracket"
                pages[route].append(("eliminated", *loser, _advancement_columns(sport, name if cfp else ncaa)))
                continue
            # CFBD often leaves both the league flag and title game name blank.
            # Restrict that fallback to a same-league pairing in title week.
            in_title_week = (sport == "cfb" and league is None and day
                             and start.isoformat() <= day < end.isoformat())
            named_final = re.search(r"\bchampionship(?: game)?$|\btournament final$", name or "", re.I)
            if hconf and hconf == aconf and hconf not in _UNAFFILIATED and (in_title_week or named_final):
                route = f"/{sport}/simulator?conf={conference_slug(hconf)}"
                pages[route].append(("champion", *winner, 1))
    return pages


def _check_postseason_page(route, body, expectations, failures):
    """Inspect only the team's own row and the column(s) in question."""
    if not body:
        return
    tree = html.fromstring(body.decode("utf-8", errors="replace"))
    table = {"bowl": 'contains(concat(" ", normalize-space(@class), " "), " home-rankings ")',
             "eliminated": '@id="advancement"', "champion": '@id="race"'}[expectations[0][0]]
    rows = {link.get("href"): row.xpath("./td")
            for row in tree.xpath(f"//table[{table}]//tr") for link in row.xpath("./th//a[@href]")}
    for kind, href, name, count in expectations:
        cells = rows.get(href, [])
        if not cells:
            # A live bracket can omit eliminated teams. Only displayed claims are checked.
            continue
        if kind == "bowl":
            if cells[-1].text_content().strip().casefold() == "bye":
                failures.append(f"{route} scheduled bowl team {name} shows Bye as its next game")
            continue
        for cell in cells[-count:]:
            value = cell.text_content().strip()
            probabilities = [float(n) / 100 for n in re.findall(r"(\d+(?:\.\d+)?)\s*%", value)]
            if "data-probability" in cell.attrib:
                try:
                    probabilities.append(float(cell.get("data-probability")))
                except ValueError:
                    failures.append(f"{route} invalid probability for {name}")
            if kind == "eliminated" and any(p > 0 for p in probabilities):
                failures.append(f"{route} eliminated {name} has positive advancement odds ({value})")
                break
            if kind == "champion" and any(p < 1 for p in probabilities):
                failures.append(f"{route} decided champion {name} has less than 100% title odds ({value})")


def _check_routes(
    app,
    serving: sqlite3.Connection,
    assets_dir: Path,
    release_id: str,
    manifest: Path | None,
    failures: list[str],
) -> tuple[int, int]:
    checked_routes = 0
    expectations = _postseason_expectations(serving)
    stored_pages = {row[0] for row in serving.execute("SELECT canonical_path FROM pages")}

    def check_html(route: str) -> None:
        nonlocal checked_routes
        checked_routes += 1
        code, _, body = _safe_call(app, route)
        if code != 200 or not body:
            failures.append(f"route {route} returned {code} (bytes={len(body)})")
            return
        if route in expectations:
            _check_postseason_page(route, body, expectations[route], failures)
        if has_retired_link(body):
            failures.append(f"route {route} contains retired .html/download/api link")
        # Imported compatibility pages keep the markup they were published with.
        if route.partition("?")[0] not in stored_pages and (problem := head_metadata_problem(body)):
            failures.append(f"route {route} head metadata: {problem}")

    # /health, /robots.txt, /sitemap.xml
    checked_routes += 1
    code, _, body = _safe_call(app, "/health")
    if code != 200:
        failures.append(f"/health returned {code}")
    else:
        try:
            health = json.loads(body)
        except Exception as exc:
            failures.append(f"/health invalid JSON: {exc}")
        else:
            if health.get("status") != "ok" or health.get("release_id") != release_id:
                failures.append(f"/health mismatch: {health!r} expected release_id={release_id!r}")

    for route, marker in (("/robots.txt", b"User-agent"), ("/sitemap.xml", b"<urlset")):
        checked_routes += 1
        code, _, body = _safe_call(app, route)
        if code != 200 or marker not in body:
            failures.append(f"{route} invalid response (code={code}, bytes={len(body)})")

    for route in dict.fromkeys((*_CORE_HTML_ROUTES, *expectations)):
        check_html(route)

    cfb_year = cbb_year = None
    for srow in serving.execute("SELECT * FROM sports ORDER BY slug"):
        slug = srow["slug"]
        year = int(srow["current_season"])
        if slug == "cfb":
            cfb_year = year
        else:
            cbb_year = year

        sn = serving.execute(
            "SELECT * FROM seasons WHERE sport_id=? AND year=?", (srow["sport_id"], year)
        ).fetchone()
        if sn is None:
            failures.append(f"active {slug} season {year} missing in serving DB")
            continue

        if slug == "cfb":
            for suffix in ("", "/results", "/schedule", "/spreads"):
                check_html(f"/cfb/{year}{suffix}")
            if sn["has_excitement"]:
                check_html(f"/cfb/{year}/excitement")
            if serving.execute("SELECT 1 FROM performance_seasons WHERE sport_id=? AND year=?", (srow["sport_id"], year)).fetchone():
                check_html(f"/cfb/performance/{year}")
        else:
            check_html(f"/cbb/seasons/{year}")
            check_html(f"/cbb/seasons/{year}/progression")
            check_html(f"/cbb/performance/{year}")
            if sn["has_excitement"] and serving.execute(
                "SELECT 1 FROM games WHERE season_id=? AND bev IS NOT NULL LIMIT 1", (sn["season_id"],)
            ).fetchone():
                check_html(f"/cbb/seasons/{year}/excitement")

        # ALL active-season checkpoint routes
        cp_urls: list[str] = []
        for cp in serving.execute(
            "SELECT code FROM checkpoints WHERE season_id=? ORDER BY sort_order ASC", (sn["season_id"],)
        ):
            cp_urls.append(checkpoint_url(slug, year, cp["code"]))
        for route in dict.fromkeys(cp_urls):
            check_html(route)

        # ALL active-season conference routes
        check_html(f"/{slug}/conferences/{year}")
        confs = [
            r["conference"]
            for r in serving.execute(
                "SELECT DISTINCT r.conference FROM rankings r "
                "JOIN checkpoints cp USING(checkpoint_id) "
                "WHERE cp.season_id=? AND cp.code=? AND r.conference != '' AND r.conference != '—' "
                "ORDER BY r.conference",
                (sn["season_id"], sn["latest_checkpoint"]),
            )
        ]
        for conf in confs:
            check_html(f"/{slug}/conferences/{conference_slug(conf)}/{year}")

        # Representative sample of active-season team + program routes
        for team_slug in _sample_teams(serving, srow["sport_id"], sn["season_id"], sn["latest_checkpoint"]):
            check_html(f"/{slug}/teams/{team_slug}")
            check_html(f"/{slug}/teams/{team_slug}/{year}")

        # Sample active-season forecast / pick cards + /preview.png
        priced = serving.execute(
            "SELECT g.archive_game_id, g.bev, m.mark_path "
            "FROM games g LEFT JOIN school_marks m ON m.sport_id=? AND m.school_name=g.home_school "
            "WHERE g.season_id=? AND g.archive_game_id IS NOT NULL AND g.home_handicap IS NOT NULL "
            "ORDER BY (g.bev IS NOT NULL) DESC, g.game_id ASC LIMIT 5",
            (srow["sport_id"], sn["season_id"]),
        ).fetchall()
        for g in priced:
            card_path = f"/{slug}/picks/{year}/game-{g['archive_game_id']}"
            check_html(card_path)
            if g["bev"] is not None or g["mark_path"]:
                checked_routes += 1
                pcode, pheaders, pbody = _safe_call(app, card_path + "/preview.png")
                if (
                    pcode != 200
                    or not pheaders.get("Content-Type", "").startswith("image/png")
                    or not pbody.startswith(_PNG_HEADER)
                ):
                    failures.append(f"preview {card_path}/preview.png invalid (code={pcode}, type={pheaders.get('Content-Type')!r})")

        for prow in serving.execute(
            "SELECT canonical_path FROM picks WHERE sport_id=? ORDER BY canonical_path LIMIT 3",
            (srow["sport_id"],),
        ):
            check_html(prow["canonical_path"])

    # Static assets & source blobs
    for route, name in (("/cfb/assets/record-book.css", "record-book.css"), ("/favicon.ico", "favicon.ico"),
                        ("/apple-touch-icon.png", "apple-touch-icon.png")):
        if (assets_dir / "cfb" / "assets" / name).is_file():
            checked_routes += 1
            code, _, body = _safe_call(app, route)
            if code != 200 or not body:
                failures.append(f"{route} returned {code}")

    if serving.execute("SELECT 1 FROM blobs WHERE path=?", ("/cfb/years/history/CORS_NC_FBS_CFB.source.txt",)).fetchone():
        checked_routes += 1
        code, _, body = _safe_call(app, "/cfb/years/history/CORS_NC_FBS_CFB.source.txt")
        if code != 200 or not body:
            failures.append(f"/cfb/years/history/CORS_NC_FBS_CFB.source.txt returned {code}")

    # Pages link each football mark's thumbnails in place of its original.
    marks = {row[0] for row in serving.execute(
        "SELECT mark_path FROM programs WHERE mark_path IS NOT NULL UNION SELECT mark_path FROM school_marks")}
    thumbnails = sorted({src for mark in marks for size in (20, 60) if (src := mark_src(mark, size)) != mark})
    missing = [src for src in thumbnails if not (assets_dir / src.lstrip("/")).is_file()]
    if missing:
        failures.append(f"{len(missing)} football mark thumbnails are missing, such as {missing[0]}")
    elif thumbnails:
        checked_routes += 1
        code, _, body = _safe_call(app, thumbnails[0])
        if code != 200 or not body.startswith(_PNG_HEADER):
            failures.append(f"{thumbnails[0]} returned {code}")

    # Blocked private/retired URLs must return 404
    blocked = [
        "/historical-correction.json",
        "/cfb/assets/program-marks/manifest.json",
        "/cfb/performance/2025/games.csv",
        f"/cfb/years/{cfb_year or 2026}/metadata.json",
        f"/cfb/years/{cfb_year or 2026}/forecasts/ledger.json",
        f"/cbb/seasons/{cbb_year or 2027}/progression.json",
        "/api/health",
    ]
    for path in blocked:
        checked_routes += 1
        code, _, _ = _safe_call(app, path)
        if code != 404:
            failures.append(f"blocked path {path} returned {code}, expected 404")

    # Stratified legacy .html redirect sample
    sampled_redirects = 0
    if manifest is None or not manifest.is_file():
        failures.append(f"legacy redirect manifest missing or unreadable: {manifest}")
    else:
        try:
            legacy_paths = _load_legacy_paths(None, manifest)
        except Exception as exc:
            failures.append(f"legacy redirect manifest unreadable ({manifest}): {exc}")
            legacy_paths = []
        if not legacy_paths:
            failures.append(f"legacy redirect manifest empty: {manifest}")
        for legacy in _stratified_manifest_sample(legacy_paths):
            sampled_redirects += 1
            code, headers, _ = _safe_call(app, legacy)
            if code != 301:
                failures.append(f"legacy redirect {legacy} returned {code}, expected 301")
                continue
            dest = headers.get("Location", "")
            if not dest or dest.endswith(".html"):
                failures.append(f"legacy redirect {legacy} has bad target {dest!r}")
                continue
            cur = dest
            for _ in range(2):
                dcode, dheaders, dbody = _safe_call(app, cur)
                if dcode == 301:
                    cur = dheaders.get("Location", "")
                else:
                    break
            if dcode != 200:
                failures.append(f"legacy destination {dest} from {legacy} returned {dcode} at {cur}")
            elif has_retired_link(dbody):
                failures.append(f"legacy destination {dest} from {legacy} contains retired link")

    return checked_routes, sampled_redirects


def verify_data_release(
    db_path: Path,
    data_dir: Path,
    assets_dir: Path,
    *,
    manifest: Path | None = None,
    expected_release_id: str | None = None,
    baseline_data: Path | None = None,
    run_archive_doctor: bool = False,
) -> int:
    started = time.perf_counter()
    failures: list[str] = []
    archives: dict[str, sqlite3.Connection] = {}
    serving = _check_sqlite_db(db_path, "serving DB", _SERVING_TABLES, failures)
    for sport in ("cfb", "cbb"):
        con = _check_sqlite_db(data_dir / f"{sport}-archive.sqlite3", f"{sport} archive", _ARCHIVE_TABLES, failures)
        if con is not None:
            archives[sport] = con

    checked_routes = sampled_redirects = 0
    notes: list[str] = []
    try:
        if serving is None or len(archives) != 2:
            for msg in failures[:30]:
                print(f"FAIL: {msg}", file=sys.stderr)
            return 1

        serving_meta = dict(serving.execute("SELECT key, value FROM meta"))
        release_id = _check_release_id(serving_meta, expected_release_id, failures)
        _check_archive_and_consistency(serving, archives, serving_meta, failures)
        notes = _rules_notes(serving)
        if run_archive_doctor:
            for label, con in {"serving": serving, **archives}.items():
                try:
                    report = archive_doctor.diagnose(con)
                    failures.extend(f"archive doctor ({label}) {archive_doctor.describe(error)}"
                                    for error in report["errors"])
                except sqlite3.Error as exc:
                    failures.append(f"archive doctor ({label}) failed: {exc}")

        if baseline_data is not None:
            baseline_paths = {path.name: path for path in baseline_data.glob("*-archive.sqlite3")}
            compared = 0
            for sport, archive in archives.items():
                name = f"{sport}-archive.sqlite3"
                if name in baseline_paths:
                    compared += 1
                    _check_archive_history(archive, sport, data_dir / name, baseline_paths[name], failures)
            if not compared:
                failures.append("baseline data directory must contain at least one sport archive")

        app = create_app(db_path, assets_dir, immutable=True)
        try:
            checked_routes, sampled_redirects = _check_routes(app, serving, assets_dir, release_id, manifest, failures)
        finally:
            app.close()
    finally:
        if serving is not None:
            serving.close()
        for con in archives.values():
            con.close()

    elapsed = time.perf_counter() - started
    print(
        f"Data release verification: {checked_routes} routes, {sampled_redirects} sampled redirects, "
        f"{len(failures)} failures in {elapsed:.2f}s"
    )
    for msg in failures[:30]:
        print(f"  FAIL: {msg}")
    for msg in notes:
        print(f"  NOTE: {msg}")
    return 0 if not failures else 1


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path(".sportsrank/web/sportsrank.sqlite3"))
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--assets", type=Path, default=Path("website"))
    parser.add_argument("--manifest", type=Path, default=Path("tests/fixtures/legacy_html_paths.txt.gz"))
    parser.add_argument("--expected-release-id", default=None)
    parser.add_argument("--run-archive-doctor", action="store_true", help="Check history in all three databases")
    parser.add_argument("--baseline-data", type=Path, help="directory containing pinned predecessor sport archives")
    args = parser.parse_args(argv)
    raise SystemExit(
        verify_data_release(
            args.db,
            args.data,
            args.assets,
            manifest=args.manifest,
            expected_release_id=args.expected_release_id,
            baseline_data=args.baseline_data,
            run_archive_doctor=args.run_archive_doctor,
        )
    )


if __name__ == "__main__":
    main()
