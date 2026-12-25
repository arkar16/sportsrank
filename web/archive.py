"""Compact, reconstructible offline SQLite source archives (CFB & CBB).

Each sport has one self-contained normalized SQLite archive under ``data/``
(``data/cfb-archive.sqlite3`` and ``data/cbb-archive.sqlite3``) holding all
historical rankings, games, Kalman impacts, excitement scores, performance
reports, tournaments, pick-card metadata, immutable dated editions, and
cryptographic provenance receipts.

Public serving databases (``.sportsrank/web/sportsrank.sqlite3``) are compiled
from these archives plus static assets without touching generated ``.html``
files, and sealed provenance receipts (``is_public = 0``) never enter the
public serving database.
"""

from __future__ import annotations

from collections import defaultdict, deque
from contextlib import closing, contextmanager
from dataclasses import astuple
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
from urllib.parse import urlsplit
import zlib

from bs4 import BeautifulSoup

from cfb.reference_archive import Game, Season, Standing, program_routes, read_archive
from cfb.reference_markup import source_bytes

ARCHIVE_SCHEMA_VERSION = "sportsrank-archive/v3"

ARCHIVE_DDL = """
PRAGMA foreign_keys = ON;

CREATE TABLE meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE schools (
    school_id INTEGER PRIMARY KEY,
    canonical_name TEXT UNIQUE NOT NULL,
    slug TEXT UNIQUE,
    provider_id INTEGER
);

CREATE TABLE conferences (
    conf_id INTEGER PRIMARY KEY,
    name TEXT UNIQUE NOT NULL
);

CREATE TABLE seasons (
    year INTEGER PRIMARY KEY,
    label TEXT NOT NULL,
    is_ranked INTEGER NOT NULL DEFAULT 1,
    is_final INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT '',
    latest_checkpoint TEXT NOT NULL DEFAULT '',
    home_advantage REAL NOT NULL DEFAULT 3.0,
    conference_note TEXT NOT NULL DEFAULT '',
    has_excitement INTEGER NOT NULL DEFAULT 0,
    date_only INTEGER NOT NULL DEFAULT 0,
    model_version TEXT NOT NULL DEFAULT ''
);

CREATE TABLE checkpoints (
    checkpoint_id INTEGER PRIMARY KEY,
    year INTEGER NOT NULL REFERENCES seasons(year),
    code TEXT NOT NULL,
    label TEXT NOT NULL,
    sort_order INTEGER NOT NULL,
    cutoff_utc TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT '',
    source_sha256 TEXT NOT NULL DEFAULT '',
    model_version TEXT NOT NULL DEFAULT '',
    UNIQUE(year, code)
);

CREATE TABLE rankings (
    checkpoint_id INTEGER NOT NULL REFERENCES checkpoints(checkpoint_id),
    school_id INTEGER NOT NULL REFERENCES schools(school_id),
    rank INTEGER NOT NULL,
    rating INTEGER NOT NULL,
    record_text TEXT NOT NULL,
    conf_id INTEGER NOT NULL DEFAULT 0,
    mov INTEGER,
    sos INTEGER,
    PRIMARY KEY(checkpoint_id, school_id)
) WITHOUT ROWID;

CREATE TABLE games (
    game_id INTEGER PRIMARY KEY AUTOINCREMENT,
    year INTEGER NOT NULL REFERENCES seasons(year),
    week INTEGER NOT NULL,
    home_school_id INTEGER NOT NULL REFERENCES schools(school_id),
    away_school_id INTEGER NOT NULL REFERENCES schools(school_id),
    home_score INTEGER,
    away_score INTEGER,
    home_handicap INTEGER,
    neutral_site INTEGER NOT NULL DEFAULT 0,
    start_utc TEXT NOT NULL DEFAULT '',
    tipoff_label TEXT NOT NULL DEFAULT '',
    date_only INTEGER NOT NULL DEFAULT 0,
    home_division TEXT NOT NULL DEFAULT '',
    away_division TEXT NOT NULL DEFAULT '',
    conference_game INTEGER,
    postseason INTEGER NOT NULL DEFAULT 0,
    provider_game_id TEXT NOT NULL DEFAULT '',
    game_date TEXT NOT NULL DEFAULT '',
    home_cors_delta INTEGER,
    away_cors_delta INTEGER,
    bev INTEGER,
    bev_basis TEXT NOT NULL DEFAULT '',
    aev INTEGER,
    aev_tier TEXT NOT NULL DEFAULT '',
    aev_estimated INTEGER NOT NULL DEFAULT 0,
    aev_evidence TEXT NOT NULL DEFAULT '',
    excitement_anchor TEXT NOT NULL DEFAULT '',
    excitement_source_game TEXT NOT NULL DEFAULT '',
    pick_path TEXT NOT NULL DEFAULT '',
    ncaa_round TEXT NOT NULL DEFAULT ''
);

CREATE TABLE early_excitement_games (
    entry_id INTEGER PRIMARY KEY AUTOINCREMENT,
    year INTEGER NOT NULL REFERENCES seasons(year),
    week INTEGER NOT NULL,
    game_date TEXT NOT NULL,
    away_school TEXT NOT NULL,
    home_school TEXT NOT NULL,
    away_score INTEGER NOT NULL,
    home_score INTEGER NOT NULL,
    bev REAL NOT NULL,
    bev_basis TEXT NOT NULL DEFAULT '',
    aev REAL,
    aev_evidence TEXT NOT NULL DEFAULT '',
    anchor TEXT NOT NULL,
    source_game TEXT NOT NULL DEFAULT '',
    neutral_site INTEGER NOT NULL,
    home_handicap INTEGER
);

CREATE TABLE picks (
    canonical_path TEXT PRIMARY KEY,
    edition TEXT NOT NULL,
    date_label TEXT NOT NULL,
    source_path TEXT NOT NULL,
    home_school TEXT NOT NULL,
    home_rank TEXT NOT NULL,
    home_record TEXT NOT NULL,
    home_mark TEXT NOT NULL,
    away_school TEXT NOT NULL,
    away_rank TEXT NOT NULL,
    away_record TEXT NOT NULL,
    away_mark TEXT NOT NULL,
    neutral_site INTEGER NOT NULL,
    home_margin TEXT NOT NULL,
    win_chance TEXT NOT NULL,
    play_label TEXT NOT NULL,
    bev TEXT NOT NULL DEFAULT '',
    aev TEXT NOT NULL DEFAULT '',
    share_icon_path TEXT NOT NULL DEFAULT '',
    share_icon_size INTEGER NOT NULL DEFAULT 120
);

CREATE TABLE performance_seasons (
    year INTEGER PRIMARY KEY,
    summary_json TEXT NOT NULL,
    report_json_zlib BLOB
);

CREATE TABLE performance_blobs (
    name TEXT PRIMARY KEY,
    content_type TEXT NOT NULL,
    data_zlib BLOB NOT NULL
);

CREATE TABLE tournaments (
    year INTEGER PRIMARY KEY,
    method_html TEXT NOT NULL,
    models_json TEXT NOT NULL,
    games_json_zlib BLOB NOT NULL
);

CREATE TABLE ncaa_champions (
    year INTEGER PRIMARY KEY,
    winner TEXT NOT NULL,
    record TEXT NOT NULL,
    runner_up TEXT NOT NULL,
    score TEXT NOT NULL
);

CREATE TABLE editions (
    slug TEXT PRIMARY KEY,
    season_year INTEGER NOT NULL,
    cutoff_utc TEXT NOT NULL,
    prepared_at TEXT NOT NULL,
    title TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    rankings_json_zlib BLOB NOT NULL,
    forecasts_json_zlib BLOB NOT NULL,
    raw_html_zlib BLOB
);

CREATE TABLE excitement_leaders (
    metric TEXT PRIMARY KEY,
    count INTEGER NOT NULL,
    games_json TEXT NOT NULL
);

CREATE TABLE spread_digests (
    year INTEGER NOT NULL,
    week INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    model_version TEXT NOT NULL DEFAULT '',
    hfa_used REAL,
    PRIMARY KEY(year, week)
);

CREATE TABLE replay_inputs (
    year INTEGER PRIMARY KEY REFERENCES seasons(year),
    ranking_weeks TEXT NOT NULL,
    reconstructed INTEGER NOT NULL,
    upcoming_zlib BLOB NOT NULL,
    completed_override_zlib BLOB
);

CREATE TABLE home_courts (
    year INTEGER NOT NULL REFERENCES seasons(year),
    school_id INTEGER NOT NULL REFERENCES schools(school_id),
    points REAL NOT NULL,
    PRIMARY KEY(year, school_id)
) WITHOUT ROWID;

CREATE TABLE conference_year_meta (
    year INTEGER PRIMARY KEY,
    data_zlib BLOB NOT NULL
);

CREATE TABLE provenance_blobs (
    path TEXT PRIMARY KEY,
    sha256 TEXT NOT NULL,
    is_public INTEGER NOT NULL DEFAULT 0,
    content_type TEXT NOT NULL,
    data_zlib BLOB NOT NULL
);
"""

_EVIDENCE_TO_CODE = {
    "Play-by-play": "f",
    "Quarter scores": "q",
    "Halftime score": "h",
    "Final score only": "s",
}
CODE_TO_EVIDENCE = {v: k for k, v in _EVIDENCE_TO_CODE.items()}
_BASIS_TO_CODE = {"Pregame baseline": "b"}
CODE_TO_BASIS = {"b": "Pregame baseline"}


def expand_evidence(code: str) -> str:
    return CODE_TO_EVIDENCE.get(code, code)


def expand_basis(code: str) -> str:
    return CODE_TO_BASIS.get(code, code)


def _scaled(value, factor: int) -> int | None:
    """Store published fixed-point values without binary floats on disk."""
    return None if value is None else round(float(value) * factor)


def cancelled_game_ids(db):
    """Older archives and seasons without confirmed cancellations have no marker table."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='cancelled_games'").fetchone():
        return set()
    return {row[0] for row in db.execute("SELECT game_id FROM cancelled_games")}


def postponed_game_ids(db):
    """Unissued basketball previews awaiting a replacement date."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='postponed_games'").fetchone():
        return set()
    return {row[0] for row in db.execute("SELECT game_id FROM postponed_games")}


# Bowl and playoff titles from the provider, kept beside football fixtures. Older
# archives gain this table on the first update that carries a name.
GAME_NAMES_TABLE = "game_names"
GAME_NAME_LIMIT = 120


def game_names(db) -> dict[int, str]:
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (GAME_NAMES_TABLE,)).fetchone():
        return {}
    return dict(db.execute(f"SELECT game_id, name FROM {GAME_NAMES_TABLE}"))


# Each football update replaces these lines for fixtures after the first open week.
# Schedules and cards show these like other spreads. They stay out of games.home_handicap,
# grading and the contest. Older archives gain this table on their next update.
PROVISIONAL_SPREADS_DDL = """
CREATE TABLE IF NOT EXISTS provisional_spreads (
    game_id INTEGER PRIMARY KEY REFERENCES games(game_id),
    home_handicap INTEGER NOT NULL
) WITHOUT ROWID
"""


def provisional_spreads(db) -> dict[int, int]:
    """Provisional lines of unplayed, unissued games in open seasons, in hundredths."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='provisional_spreads'").fetchone():
        return {}
    return {row[0]: row[1] for row in db.execute("""
        SELECT p.game_id, p.home_handicap FROM provisional_spreads p JOIN games g USING(game_id)
        JOIN seasons s USING(year) WHERE NOT s.is_final AND g.home_score IS NULL AND g.home_handicap IS NULL
    """)}


# How much of each football rating is left from the preseason, beside its ranking row.
# Both columns are in ten-thousandths. Earned points are the rating minus inherited.
# Older archives gain this table on their next update; backfill-cfb-sources adds past seasons.
RATING_SOURCES_DDL = """
CREATE TABLE IF NOT EXISTS rating_sources(
    checkpoint_id INTEGER NOT NULL,
    school_id INTEGER NOT NULL,
    inherited INTEGER NOT NULL,
    own_prior_weight INTEGER NOT NULL,
    PRIMARY KEY(checkpoint_id, school_id)
) WITHOUT ROWID
"""


def stores_rating_sources(db) -> bool:
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='rating_sources'").fetchone() is not None


def unscale(value: int | None, factor: int) -> float | None:
    return None if value is None else value / factor


def expand_start(value: str) -> str:
    return value + ":00+00:00" if len(value) == 16 else value


def _pack_start(value: str) -> str:
    return value[:-9] if len(value) == 25 and value.endswith(":00+00:00") else value


def _compress(raw: bytes) -> bytes:
    return zlib.compress(raw, level=9)


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _cfb_checkpoint_sort(code: str) -> tuple[int, str]:
    if code == "PRESEASON":
        return (-1, "Preseason")
    if code == "FINAL":
        return (9999, "Final")
    week = int(code[1:])
    return (week, f"Week {week}")


def _float_or_none(val: str | None) -> float | None:
    if val is None or val in ("", "—", "nan", "None"):
        return None
    try:
        return float(val)
    except ValueError:
        return None


def _parse_pick_html(path: Path, canonical_path: str, sport_slug: str) -> dict | None:
    """Extract structured pick-card fields from a generated pick HTML file."""
    from .legacy import resolve_legacy_redirect

    try:
        soup = BeautifulSoup(path.read_bytes(), "html.parser", from_encoding="utf-8")
    except Exception:
        return None

    edition_el = soup.select_one("p.edition")
    edition_text = edition_el.get_text(strip=True) if edition_el else ""
    # e.g. "CFB · 2026 · Week 13" or "MBB · Nov 23, 2026 · 1:30 PM ET"
    parts = [p.strip() for p in edition_text.split("·")]
    date_label = " · ".join(parts[1:]) if len(parts) > 1 else edition_text

    # Edition slug from canonical path: /cfb/picks/{edition}/{slug} or /cbb/picks/{edition}/{slug}
    path_parts = canonical_path.strip("/").split("/")
    edition_slug = "/".join(path_parts[2:-1])

    rows = soup.select("table.game-line tbody tr")
    if len(rows) < 2:
        return None

    def _parse_team(tr):
        img = tr.select_one("img")
        rank = tr.select_one(".rank")
        school = tr.select_one(".school")
        td = tr.select_one("td")
        return {
            "mark": img["src"] if img and img.has_attr("src") else "",
            "rank": rank.get_text(strip=True) if rank else "",
            "school": school.get_text(strip=True) if school else tr.th.get_text(strip=True),
            "record": td.get_text(strip=True) if td else "—",
        }

    away = _parse_team(rows[0])
    home = _parse_team(rows[1])

    pick_el = soup.select_one("p.pick")
    pick_strong = pick_el.select_one("strong").get_text(strip=True) if (pick_el and pick_el.select_one("strong")) else ""
    details_el = pick_el.select_one(".game-details") if pick_el else None
    details_text = details_el.get_text(strip=True) if details_el else ""

    # Parse pick_strong: e.g. "New Mexico by 6.17 · 67% to win" or "Pick’em · 50% to win"
    pred_part, _, chance_part = pick_strong.partition("·")
    pred_part = pred_part.strip()
    win_chance = chance_part.replace("to win", "").strip()
    if pred_part.lower().startswith("pick"):
        home_margin = "0"
    elif " to lose by " in pred_part:
        home_margin = "-" + pred_part.rsplit(" to lose by ", 1)[1].strip()
    elif " by " in pred_part:
        home_margin = pred_part.rsplit(" by ", 1)[1].strip()
    else:
        home_margin = "0"

    # Parse details: e.g. "Conference (Mountain West) · @ New Mexico" or "OOC (MAC vs Horizon) · Neutral site"
    play_label = details_text
    neutral_site = 0
    if " · " in details_text:
        play_label, site_part = details_text.rsplit(" · ", 1)
        neutral_site = 1 if "neutral" in site_part.lower() else 0
    elif "neutral" in details_text.lower():
        neutral_site = 1

    # Excitement paragraph: Pregame appeal (BEV) <strong>49.0 (C+)</strong> [· Game drama (AEV) <strong>...</strong>]
    bev = ""
    aev = ""
    exc_el = soup.select_one("p.game-excitement")
    if exc_el:
        strongs = [s.get_text(strip=True) for s in exc_el.select("strong")]
        text = exc_el.get_text(" ", strip=True)
        if strongs:
            if "BEV" in text:
                bev = strongs[0]
            if "AEV" in text and len(strongs) >= 2:
                aev = strongs[1]

    # Share icon from og:image
    share_icon_path = ""
    share_icon_size = 120
    og_img = soup.select_one('meta[property="og:image"]')
    if og_img and og_img.has_attr("content"):
        share_icon_path = urlsplit(og_img["content"]).path
    og_w = soup.select_one('meta[property="og:image:width"]')
    if og_w and og_w.has_attr("content") and og_w["content"].isdigit():
        share_icon_size = int(og_w["content"])

    # Source / back link
    source_path = ""
    if sport_slug == "cbb":
        nav_links = soup.select('nav[aria-label="Forecasts"] a')
        for a in nav_links:
            if "edition" in a.get_text(strip=True).lower():
                href = a.get("href", "")
                source_path = resolve_legacy_redirect(href) or href
                break
        if not source_path and nav_links:
            href = nav_links[0].get("href", "")
            source_path = resolve_legacy_redirect(href.split("#")[0]) or href
    else:
        back = soup.select_one('nav[aria-label="Forecasts"] a.back')
        if back and back.has_attr("href"):
            href = back["href"]
            source_path = resolve_legacy_redirect(href) or href

    return {
        "canonical_path": canonical_path,
        "edition": edition_slug,
        "date_label": date_label,
        "source_path": source_path,
        "home_school": home["school"],
        "home_rank": home["rank"],
        "home_record": home["record"],
        "home_mark": home["mark"],
        "away_school": away["school"],
        "away_rank": away["rank"],
        "away_record": away["record"],
        "away_mark": away["mark"],
        "neutral_site": neutral_site,
        "home_margin": home_margin,
        "win_chance": win_chance,
        "play_label": play_label,
        "bev": bev,
        "aev": aev,
        "share_icon_path": share_icon_path,
        "share_icon_size": share_icon_size,
    }


def _extract_cfb_ranking_extras(path: Path) -> tuple[str, str, dict[str, tuple[float | None, float | None]]]:
    """Read (source_sha256, model_version, {school: (mov, sos)}) from a CFB ranking HTML sheet."""
    from cfb.historical_rebuild import _school
    from cfb.reference_archive import _rows

    raw = source_bytes(path.read_bytes())
    digest = _sha256(raw)
    m = re.search(rb"CORS (v[0-9]+(?:\.[0-9]+)+) rankings", raw)
    version = m[1].decode("ascii") if m else ""
    extras: dict[str, tuple[float | None, float | None]] = {}
    for row in _rows(path):
        school = _school(row["school"])
        extras[school] = (_float_or_none(row.get("mov")), _float_or_none(row.get("sos")))
    return digest, version, extras


def _extract_cfb_results_extras(path: Path) -> dict[tuple[int, str, str, int | None, int | None, bool], tuple[str, str]]:
    """Read (game_id, game_date) keyed by completed-game identity from a CFB results HTML table."""
    from cfb.historical_rebuild import _school
    from cfb.reference_archive import _rows, _score

    extras: dict[tuple[int, str, str, int | None, int | None, bool], tuple[str, str]] = {}
    if not path.is_file():
        return extras
    for row in _rows(path):
        key = (
            int(row["week"]),
            _school(row["home_team"]),
            _school(row["away_team"]),
            _score(row.get("home_score")),
            _score(row.get("away_score")),
            row["neutral_site"].lower() == "true",
        )
        extras.setdefault(key, (row.get("game_id", ""), row.get("game_date", "")))
    return extras


def _matchup_pick_slug(away: str, home: str, neutral: bool) -> str:
    import unicodedata

    sep = "vs" if neutral else "at"
    raw = unicodedata.normalize("NFKD", f"{away} {sep} {home}").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", raw.lower()).strip("-")


def build_cfb_archive_from_site(site_dir: Path, output_db: Path) -> dict[str, int | str]:
    """Build compact offline ``data/cfb-archive.sqlite3`` from the committed CFB site tree."""
    from alltime_excitement import football_anchor
    from cfb.cors_v1 import MODEL_VERSION, load_site_seasons, replay_seasons
    from cfb.early_excitement import build_guides, early_seasons
    from cfb.football_impact import attach_football_impacts
    from cfb.game_excitement import Matchup, ranking_version, score_for, season_scores, site_reference

    site_dir = site_dir.resolve()
    output_db = output_db.resolve()
    output_db.parent.mkdir(parents=True, exist_ok=True)

    seasons = read_archive(site_dir)
    if not seasons:
        raise ValueError(f"No CFB seasons found in {site_dir}")

    # Replay to attach exact Kalman per-game impacts (home_cors_delta / away_cors_delta)
    latest_dir = site_dir / f"cfb/years/{seasons[-1].year}"
    inputs = {s.year: s for s in load_site_seasons(site_dir)}
    replays = None
    if ranking_version(latest_dir, seasons[-1].year) == MODEL_VERSION:
        replays, _ = replay_seasons(list(inputs.values()))
    attach_football_impacts(seasons, replays)

    routes = program_routes(seasons)
    excitement_ref = site_reference()

    fd, tmp_name = tempfile.mkstemp(prefix=".cfb-archive-", suffix=".sqlite3", dir=output_db.parent)
    os.close(fd)
    tmp_path = Path(tmp_name)

    try:
        con = sqlite3.connect(tmp_path)
        con.execute("PRAGMA journal_mode = MEMORY")
        con.execute("PRAGMA synchronous = OFF")
        con.executescript(ARCHIVE_DDL)

        school_ids: dict[str, int] = {}
        conf_ids: dict[str, int] = {"": 0}
        con.execute("INSERT INTO conferences(conf_id, name) VALUES (0, '')")

        def _ensure_conf(name: str) -> int:
            name = name or ""
            cid = conf_ids.get(name)
            if cid is not None:
                return cid
            cur = con.execute("INSERT INTO conferences(name) VALUES (?)", (name,))
            cid = int(cur.lastrowid)
            conf_ids[name] = cid
            return cid

        def _ensure_school(name: str) -> int:
            sid = school_ids.get(name)
            if sid is not None:
                return sid
            route = routes.get(name)
            slug = route.strip("/").split("/")[2] if route else None
            cur = con.execute(
                "INSERT INTO schools(canonical_name, slug, provider_id) VALUES (?, ?, NULL)",
                (name, slug),
            )
            sid = int(cur.lastrowid)
            school_ids[name] = sid
            return sid

        # Register all ranked programs first in deterministic order
        for name in sorted(routes):
            _ensure_school(name)

        # 1. Pre-1897 early excitement seasons (1869-1896)
        early_count = 0
        if seasons[0].year == 1897:
            early_sources = early_seasons()
            for year, _html, ledger in build_guides():
                con.execute(
                    "INSERT INTO seasons(year, label, is_ranked, is_final, has_excitement, model_version) "
                    "VALUES (?, ?, 0, 1, 1, ?)",
                    (year, str(year), ledger.get("model", "")),
                )
                # Also store public bev-v1.json if present on disk (or generated ledger)
                bev_disk = site_dir / f"cfb/years/{year}/excitement/bev-v1.json"
                bev_raw = (
                    bev_disk.read_bytes()
                    if bev_disk.is_file()
                    else (json.dumps(ledger, separators=(",", ":")) + "\n").encode("utf-8")
                )
                con.execute(
                    "INSERT OR REPLACE INTO provenance_blobs(path, sha256, is_public, content_type, data_zlib) "
                    "VALUES (?, ?, 1, 'application/json; charset=utf-8', ?)",
                    (f"/cfb/years/{year}/excitement/bev-v1.json", _sha256(bev_raw), _compress(bev_raw)),
                )
                # Extract structured early games directly from the excitement HTML (preserves exact AEV + evidence)
                guide_html = site_dir / f"cfb/years/{year}/excitement/index.html"
                if guide_html.is_file():
                    soup = BeautifulSoup(guide_html.read_bytes(), "html.parser", from_encoding="utf-8")
                    from cfb.cors_v1 import CompletedGame
                    ledger_by_gid = {str(g["game"]): g for g in json.loads(bev_raw)["games"]}
                    venues = {str(g.game_id): g.neutral_site for g in
                              (CompletedGame(*raw) for raw in early_sources[year]["games"])}
                    early_rows = []
                    for tr in soup.select("tbody tr"):
                        tds = [td.get_text(" ", strip=True) for td in tr.select("td")]
                        if len(tds) < 6:
                            continue
                        anchor = tr.get("id", "")
                        gid = tr.get("data-cfbd-game", anchor.removeprefix("game-"))
                        lrow = ledger_by_gid[str(gid)]
                        wk = int(lrow.get("week", 0))
                        gdate, away, home, bev_txt, score_txt, aev_txt = tds[:6]
                        parts = re.split(r"[–-]", score_txt)
                        as_, hs = int(parts[0].strip()), int(parts[1].strip())
                        bev_val = float(bev_txt.split()[0])
                        bev_basis = bev_txt.partition("·")[2].strip() if "·" in bev_txt else ""
                        aev_val = None
                        aev_ev = ""
                        if aev_txt and aev_txt != "—":
                            aev_val = float(aev_txt.split()[0].rstrip("*"))
                            aev_ev = aev_txt.partition("·")[2].strip() if "·" in aev_txt else ""
                        early_rows.append((
                            year, wk, gdate, away, home, as_, hs,
                            bev_val, bev_basis, aev_val, aev_ev, anchor, str(gid),
                            venues[str(gid)], _scaled(-lrow["home_margin"],100) if lrow["home_margin"] is not None else None,
                        ))
                    con.executemany(
                        "INSERT INTO early_excitement_games(year, week, game_date, away_school, home_school, "
                        "away_score, home_score, bev, bev_basis, aev, aev_evidence, anchor, source_game,neutral_site,home_handicap) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        early_rows,
                    )
                    early_count += len(early_rows)

        # 2. Ranked CFB seasons (1897-2026)
        total_rankings = 0
        total_games = 0
        total_deltas = 0
        for season in seasons:
            year = season.year
            year_dir = site_dir / f"cfb/years/{year}"
            checkpoints = list(season.rankings.keys())
            latest_cp = checkpoints[-1] if checkpoints else ""
            is_final = 1 if "FINAL" in season.rankings else 0
            model_ver = ranking_version(year_dir, year)

            scores = {}
            if (year_dir / "excitement/bev-v1.json").is_file():
                scores, _ = season_scores(year_dir, season, excitement_ref)
            has_excitement = 1 if scores else 0

            con.execute(
                "INSERT INTO seasons(year, label, is_ranked, is_final, updated_at, latest_checkpoint, "
                "home_advantage, conference_note, has_excitement, date_only, model_version) "
                "VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?, 0, ?)",
                (
                    year,
                    str(year),
                    is_final,
                    season.updated_at,
                    latest_cp,
                    float(season.home_advantage),
                    season.conference_note,
                    has_excitement,
                    model_ver,
                ),
            )

            # Checkpoints & rankings (with mov, sos, source_sha256)
            for cp_code, rows in season.rankings.items():
                sort_order, label = _cfb_checkpoint_sort(cp_code)
                rank_html = year_dir / f"rankings/{year}_{cp_code}_FBS_cors.html"
                src_sha = ""
                cp_ver = model_ver
                extras: dict[str, tuple[float | None, float | None]] = {}
                cp_updated = ""
                if rank_html.is_file():
                    raw_bytes = rank_html.read_bytes()
                    ts_m = re.search(rb"Last updated:\s*([0-9][0-9T:.+ Z-]*)", raw_bytes)
                    cp_updated = ts_m[1].decode("ascii").strip() if ts_m else ""
                    src_sha, cp_ver_found, extras = _extract_cfb_ranking_extras(rank_html)
                    if cp_ver_found:
                        cp_ver = cp_ver_found
                cur = con.execute(
                    "INSERT INTO checkpoints(year, code, label, sort_order, cutoff_utc, updated_at, "
                    "source_sha256, model_version) VALUES (?, ?, ?, ?, '', ?, ?, ?)",
                    (year, cp_code, label, sort_order, cp_updated, src_sha, cp_ver),
                )
                cp_id = int(cur.lastrowid)
                r_batch = []
                for r in rows:
                    sid = _ensure_school(r.school)
                    cid = _ensure_conf(r.conference)
                    mov, sos = extras.get(r.school, (None, None))
                    r_batch.append((
                        cp_id, sid, r.rank, _scaled(r.rating, 100), r.record, cid, _scaled(mov, 100), _scaled(sos, 100),
                    ))
                con.executemany(
                    "INSERT INTO rankings(checkpoint_id, school_id, rank, rating, record_text, conf_id, mov, sos) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    r_batch,
                )
                total_rankings += len(r_batch)

            # Spread page SHA-256 digests (ADR-0019/0020 provenance)
            spread_dir = year_dir / "spread"
            if spread_dir.is_dir():
                for sp in sorted(spread_dir.glob(f"{year}_W*_FBS_spread.html")):
                    wk = int(sp.stem.split("_W", 1)[1].split("_", 1)[0])
                    raw_sp = source_bytes(sp.read_bytes())
                    ver_m = re.search(rb"CORS (v[0-9]+(?:\.[0-9]+)+) spreads", raw_sp)
                    hfa_m = re.search(rb"league HFA ([-+0-9.]+) pts", raw_sp)
                    con.execute(
                        "INSERT OR REPLACE INTO spread_digests(year, week, sha256, model_version, hfa_used) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (
                            year,
                            wk,
                            _sha256(raw_sp),
                            ver_m[1].decode("ascii") if ver_m else "",
                            float(hfa_m[1]) if hfa_m else None,
                        ),
                    )

            # Games (with provider_game_id, game_date, Kalman deltas, numeric BEV/AEV, pick_path)
            res_extras = _extract_cfb_results_extras(year_dir / f"data/results/{year}_FBS_results.html")
            picks_year_dir = site_dir / "cfb/picks" / str(year)
            has_picks_dir = picks_year_dir.is_dir()
            g_batch = []
            for g in season.games:
                has_final = g.home_score is not None and g.away_score is not None
                h_id = _ensure_school(g.home)
                a_id = _ensure_school(g.away)
                rkey = (g.week, g.home, g.away, g.home_score, g.away_score, g.neutral_site)
                prov_gid, gdate = res_extras.get(rkey, ("", ""))

                score = None
                anchor = ""
                if scores:
                    mkey = Matchup(g.week, g.home, g.away, g.neutral_site)
                    score = score_for(scores, mkey, (g.home_score, g.away_score))
                    if score is not None:
                        # Match exact anchor key used by cfb/excitement_pages.py
                        actual_key = mkey if mkey in scores else mkey._replace(rematch=(g.home_score, g.away_score))
                        anchor = football_anchor(actual_key)

                bev_val = float(score.bev) if score is not None else None
                bev_basis = (score.bev_basis or "") if score is not None else ""
                aev_val = float(score.aev) if (score is not None and has_final and score.aev is not None) else None
                aev_tier = (score.tier or "") if (score is not None and has_final and score.aev is not None) else ""
                aev_est = 1 if (score is not None and has_final and score.estimated) else 0
                aev_ev = score.evidence_label if (score is not None and has_final and score.aev is not None) else ""
                exc_src = (score.source_game or "") if score is not None else ""

                pick_path = ""
                if has_picks_dir:
                    pslug = _matchup_pick_slug(g.away, g.home, g.neutral_site)
                    if (picks_year_dir / f"week-{g.week}" / f"{pslug}.html").is_file():
                        pick_path = f"/cfb/picks/{year}/week-{g.week}/{pslug}"

                if g.home_cors_delta is not None or g.away_cors_delta is not None:
                    total_deltas += 1

                g_batch.append((
                    year,
                    g.week,
                    h_id,
                    a_id,
                    g.home_score,
                    g.away_score,
                    _scaled(g.home_handicap, 100),
                    1 if g.neutral_site else 0,
                    _pack_start(g.start_utc),
                    g.tipoff_label,
                    0,
                    g.home_division,
                    g.away_division,
                    None if g.conference_game is None else (1 if g.conference_game else 0),
                    1 if g.postseason else 0,
                    prov_gid,
                    gdate,
                    _scaled(g.home_cors_delta, 10000),
                    _scaled(g.away_cors_delta, 10000),
                    _scaled(bev_val, 10),
                    _BASIS_TO_CODE.get(bev_basis, bev_basis),
                    _scaled(aev_val, 10000),
                    aev_tier,
                    aev_est,
                    _EVIDENCE_TO_CODE.get(aev_ev, aev_ev),
                    anchor,
                    exc_src,
                    pick_path,
                    "",
                ))
            con.executemany(
                "INSERT INTO games(year, week, home_school_id, away_school_id, home_score, away_score, "
                "home_handicap, neutral_site, start_utc, tipoff_label, date_only, home_division, "
                "away_division, conference_game, postseason, provider_game_id, game_date, home_cors_delta, "
                "away_cors_delta, bev, bev_basis, aev, aev_tier, aev_estimated, aev_evidence, "
                "excitement_anchor, excitement_source_game, pick_path, ncaa_round) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                g_batch,
            )
            total_games += len(g_batch)

            # The record book can already reflect score corrections received after
            # the last scored ranking run. Preserve that run's actual inputs.
            model = inputs[year]
            published = [(g.week, g.home, g.home_division.lower(), g.home_score, g.away,
                          g.away_division.lower(), g.away_score, g.neutral_site,
                          *res_extras.get((g.week, g.home, g.away, g.home_score, g.away_score, g.neutral_site), ("", "")))
                         for g in season.games if g.home_score is not None and g.away_score is not None]
            original = [astuple(g) for g in model.completed_games]
            override = None if original == published else _compress(json.dumps(original).encode())
            con.execute("INSERT INTO replay_inputs VALUES (?,?,?,?,?)", (
                year, json.dumps(model.existing_ranking_weeks), model.has_reconstructed,
                _compress(json.dumps([astuple(g) for g in model.upcoming_games]).encode()), override,
            ))

            # Public excitement JSON ledgers & progression JSON for this season
            for rel_sub, is_pub in (
                (f"cfb/years/{year}/excitement/bev-v1.json", 1),
                (f"cfb/years/{year}/excitement/cfbd-schedule-v1.json", 1),
                (f"cfb/years/{year}/history/{year}_FBS_progression.json", 1),
                (f"cfb/years/{year}/metadata.json", 0),
                (f"cfb/years/{year}/data/snapshot.json", 0),
            ):
                p = site_dir / rel_sub
                if p.is_file():
                    raw = p.read_bytes()
                    con.execute(
                        "INSERT OR REPLACE INTO provenance_blobs(path, sha256, is_public, content_type, data_zlib) "
                        "VALUES (?, ?, ?, 'application/json; charset=utf-8', ?)",
                        ("/" + rel_sub, _sha256(raw), is_pub, _compress(raw)),
                    )

            # Sealed snapshots & forecast ledgers (ADR-0019/0020)
            for sealed_dir in (year_dir / "data/snapshots", year_dir / "forecasts"):
                if sealed_dir.is_dir():
                    for p in sorted(sealed_dir.rglob("*.json")):
                        rel = "/" + p.relative_to(site_dir).as_posix()
                        raw = p.read_bytes()
                        con.execute(
                            "INSERT OR REPLACE INTO provenance_blobs(path, sha256, is_public, content_type, data_zlib) "
                            "VALUES (?, ?, 0, 'application/json; charset=utf-8', ?)",
                            (rel, _sha256(raw), _compress(raw)),
                        )

        # 3. Root sealed receipts
        for root_json in ("historical-correction.json", "manifest.json", "release.json"):
            p = site_dir / root_json
            if p.is_file():
                raw = p.read_bytes()
                con.execute(
                    "INSERT OR REPLACE INTO provenance_blobs(path, sha256, is_public, content_type, data_zlib) "
                    "VALUES (?, ?, 0, 'application/json; charset=utf-8', ?)",
                    ("/" + root_json, _sha256(raw), _compress(raw)),
                )

        analysis = site_dir / "cfb/years/spread_analysis.csv"
        if analysis.is_file():
            raw = analysis.read_bytes()
            con.execute("INSERT INTO provenance_blobs VALUES (?, ?, 1, ?, ?)",
                        ("/cfb/years/spread_analysis.csv", _sha256(raw), "text/csv; charset=utf-8", _compress(raw)))

        # 4. CFB performance reports & blobs
        perf_dir = site_dir / "cfb/performance"
        perf_count = 0
        if perf_dir.is_dir():
            for fname, ctype in (
                ("seasons.csv", "text/csv; charset=utf-8"),
                ("market-lines.json", "application/json; charset=utf-8"),
            ):
                fp = perf_dir / fname
                if fp.is_file():
                    con.execute(
                        "INSERT OR REPLACE INTO performance_blobs(name, content_type, data_zlib) VALUES (?, ?, ?)",
                        (fname, ctype, _compress(fp.read_bytes())),
                    )
            for sub in sorted(perf_dir.iterdir()):
                if sub.is_dir() and sub.name.isdecimal():
                    rp = sub / "report.json"
                    if rp.is_file():
                        raw = rp.read_bytes()
                        summary = json.loads(raw).get("summary", {})
                        con.execute(
                            "INSERT OR REPLACE INTO performance_seasons(year, summary_json, report_json_zlib) "
                            "VALUES (?, ?, ?)",
                            (int(sub.name), json.dumps(summary, separators=(",", ":")), _compress(raw)),
                        )
                        perf_count += 1

        # 5. CFB all-time excitement leaders
        leaders_path = site_dir / "cfb/excitement/leaders-v1.json"
        if leaders_path.is_file():
            raw = leaders_path.read_bytes()
            con.execute(
                "INSERT OR REPLACE INTO provenance_blobs(path, sha256, is_public, content_type, data_zlib) "
                "VALUES (?, ?, 1, 'application/json; charset=utf-8', ?)",
                ("/cfb/excitement/leaders-v1.json", _sha256(raw), _compress(raw)),
            )
            ldata = json.loads(raw)
            for metric in ("BEV", "AEV"):
                con.execute(
                    "INSERT OR REPLACE INTO excitement_leaders(metric, count, games_json) VALUES (?, ?, ?)",
                    (
                        metric,
                        int(ldata["counts"].get(metric, 0)),
                        json.dumps(ldata["games"].get(metric, []), separators=(",", ":"), ensure_ascii=False),
                    ),
                )

        # 6. CFB pick share cards
        pick_count = 0
        picks_root = site_dir / "cfb/picks"
        if picks_root.is_dir():
            for p in sorted(picks_root.rglob("*.html")):
                rel = p.relative_to(site_dir).as_posix()
                canonical = "/" + rel.removesuffix(".html")
                parsed = _parse_pick_html(p, canonical, "cfb")
                if parsed:
                    con.execute(
                        "INSERT OR REPLACE INTO picks("
                        "canonical_path, edition, date_label, source_path, home_school, home_rank, "
                        "home_record, home_mark, away_school, away_rank, away_record, away_mark, "
                        "neutral_site, home_margin, win_chance, play_label, bev, aev, "
                        "share_icon_path, share_icon_size) "
                        "VALUES (:canonical_path, :edition, :date_label, :source_path, :home_school, :home_rank, "
                        ":home_record, :home_mark, :away_school, :away_rank, :away_record, :away_mark, "
                        ":neutral_site, :home_margin, :win_chance, :play_label, :bev, :aev, "
                        ":share_icon_path, :share_icon_size)",
                        parsed,
                    )
                    pick_count += 1

        # 7. Public .source.txt historical sheets (also served from static assets)
        for src_txt in ("cfb/years/history/CORS_NC_FBS_CFB.source.txt", "cfb/years/history/CORS_WT_FBS_CFB.source.txt"):
            sp = site_dir / src_txt
            if sp.is_file():
                raw = sp.read_bytes()
                con.execute(
                    "INSERT OR REPLACE INTO provenance_blobs(path, sha256, is_public, content_type, data_zlib) "
                    "VALUES (?, ?, 1, 'text/plain; charset=utf-8', ?)",
                    ("/" + src_txt, _sha256(raw), _compress(raw)),
                )

        latest = seasons[-1]
        meta = {
            "schema_version": ARCHIVE_SCHEMA_VERSION,
            "sport_slug": "cfb",
            "sport_name": "College football",
            "classification": "FBS",
            "current_season": str(latest.year),
            "updated_at": latest.updated_at,
            "model_version": MODEL_VERSION,
            "built_at_utc": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "seasons": str(len(seasons)),
            "early_excitement_games": str(early_count),
            "schools": str(len(school_ids)),
            "rankings": str(total_rankings),
            "games": str(total_games),
            "games_with_deltas": str(total_deltas),
            "performance_seasons": str(perf_count),
            "picks": str(pick_count),
        }
        con.executemany("INSERT INTO meta(key, value) VALUES (?, ?)", list(meta.items()))
        con.commit()
        con.execute("PRAGMA journal_mode = DELETE")
        con.execute("VACUUM")
        con.close()

        tmp_path.chmod(0o644)
        tmp_path.replace(output_db)
        meta["bytes"] = str(output_db.stat().st_size)
        return meta
    finally:
        tmp_path.unlink(missing_ok=True)


def _open_archive(path: Path, sport: str, *, writable: bool = False) -> sqlite3.Connection:
    mode = "rw" if writable else "ro"
    con = sqlite3.connect(path.resolve().as_uri() + "?mode=" + mode, uri=True)
    try:
        meta = dict(con.execute("SELECT key,value FROM meta WHERE key IN ('sport_slug','schema_version')"))
        if meta.get("sport_slug") != sport or meta.get("schema_version") != ARCHIVE_SCHEMA_VERSION:
            name = "football" if sport == "cfb" else "basketball"
            raise ValueError(f"Expected a {ARCHIVE_SCHEMA_VERSION} {name} archive at {path}")
    except (ValueError, sqlite3.Error):
        con.close()
        raise
    con.row_factory = sqlite3.Row
    return con


@contextmanager
def _edit_archive(path: Path, sport: str):
    """Hold one snapshot from input selection through integrity checks and commit."""
    with closing(_open_archive(path, sport, writable=True)) as con, con:
        con.execute("PRAGMA foreign_keys = ON")
        con.execute("BEGIN IMMEDIATE")
        yield con
        if [r[0] for r in con.execute("PRAGMA quick_check")] != ["ok"]:
            raise ValueError("Archive failed SQLite quick_check")


def _store_rankings(con, rows):
    con.executemany("""
        INSERT INTO rankings(checkpoint_id,school_id,rank,rating,record_text,conf_id,mov,sos)
        VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(checkpoint_id,school_id) DO UPDATE SET
            rank=excluded.rank, rating=excluded.rating, record_text=excluded.record_text,
            conf_id=excluded.conf_id, mov=excluded.mov, sos=excluded.sos
        WHERE (rank,rating,record_text,conf_id,mov,sos) IS NOT
              (excluded.rank,excluded.rating,excluded.record_text,excluded.conf_id,excluded.mov,excluded.sos)
    """, rows)


def read_cfb_archive(db_path: Path) -> list[Season]:
    """Read ``data/cfb-archive.sqlite3`` back into ``cfb.reference_archive.Season`` objects."""
    con = _open_archive(db_path, "cfb")
    try:
        schools = {
            int(r["school_id"]): r["canonical_name"]
            for r in con.execute("SELECT school_id, canonical_name FROM schools").fetchall()
        }
        confs = {
            int(r["conf_id"]): r["name"]
            for r in con.execute("SELECT conf_id, name FROM conferences").fetchall()
        }
        season_rows = con.execute(
            "SELECT * FROM seasons WHERE is_ranked = 1 ORDER BY year ASC"
        ).fetchall()
        cp_rows = con.execute(
            "SELECT * FROM checkpoints ORDER BY year ASC, sort_order ASC"
        ).fetchall()
        cps_by_year: dict[int, list[sqlite3.Row]] = defaultdict(list)
        for cp in cp_rows:
            cps_by_year[int(cp["year"])].append(cp)

        rankings_by_cp: dict[int, list[Standing]] = defaultdict(list)
        for r in con.execute(
            "SELECT checkpoint_id, school_id, rank, rating, record_text, conf_id "
            "FROM rankings ORDER BY checkpoint_id ASC, rank ASC"
        ):
            rankings_by_cp[int(r["checkpoint_id"])].append(
                Standing(
                    schools[int(r["school_id"])],
                    int(r["rank"]),
                    Decimal(r["rating"]).scaleb(-2),
                    r["record_text"],
                    confs.get(int(r["conf_id"]), ""),
                )
            )

        games_by_year: dict[int, list[Game]] = defaultdict(list)
        for g in con.execute("SELECT * FROM games ORDER BY year ASC, game_id ASC"):
            games_by_year[int(g["year"])].append(
                Game(
                    week=int(g["week"]),
                    home=schools[int(g["home_school_id"])],
                    away=schools[int(g["away_school_id"])],
                    home_score=g["home_score"],
                    away_score=g["away_score"],
                    home_handicap=Decimal(g["home_handicap"]).scaleb(-2) if g["home_handicap"] is not None else None,
                    neutral_site=bool(g["neutral_site"]),
                    tipoff_label=g["tipoff_label"],
                    home_division=g["home_division"],
                    away_division=g["away_division"],
                    conference_game=None if g["conference_game"] is None else bool(g["conference_game"]),
                    postseason=bool(g["postseason"]),
                    home_cors_delta=unscale(g["home_cors_delta"], 10000),
                    away_cors_delta=unscale(g["away_cors_delta"], 10000),
                    start_utc=expand_start(g["start_utc"]),
                )
            )

        out: list[Season] = []
        for s in season_rows:
            yr = int(s["year"])
            rankings = {cp["code"]: rankings_by_cp[int(cp["checkpoint_id"])] for cp in cps_by_year[yr]}
            out.append(
                Season(
                    year=yr,
                    rankings=rankings,
                    games=games_by_year[yr],
                    updated_at=s["updated_at"],
                    home_advantage=float(s["home_advantage"]),
                    conference_note=s["conference_note"],
                )
            )
        return out
    finally:
        con.close()


def load_cfb_season_inputs(db_path: Path):
    """Build ``cfb.cors_v1.SeasonInput`` objects directly from ``data/cfb-archive.sqlite3``."""
    with closing(_open_archive(db_path, "cfb")) as con:
        con.execute("BEGIN")
        return _read_cfb_inputs(con)


def _read_cfb_inputs(con, *, from_year=None):
    from cfb.cors_v1 import CompletedGame, ScheduledGame, SeasonInput

    schools = {
        int(r["school_id"]): r["canonical_name"]
        for r in con.execute("SELECT school_id, canonical_name FROM schools").fetchall()
    }
    confs = {
        int(r["conf_id"]): r["name"]
        for r in con.execute("SELECT conf_id, name FROM conferences").fetchall()
    }
    season_rows = con.execute("""
        SELECT * FROM seasons WHERE is_ranked = 1 AND (:first IS NULL OR year >= :first) ORDER BY year
    """, {"first": from_year}).fetchall()
    inputs = []
    for s in season_rows:
        yr = int(s["year"])
        cps = con.execute(
            "SELECT checkpoint_id, code FROM checkpoints WHERE year = ? ORDER BY sort_order ASC", (yr,)
        ).fetchall()
        pre_cp = next((c for c in cps if c["code"] == "PRESEASON"), None) or next(
            (c for c in cps if c["code"] == "W0"), cps[0]
        )
        members = tuple(
            sorted(
                (schools[int(r["school_id"])], confs.get(int(r["conf_id"]), "") or "—")
                for r in con.execute(
                    "SELECT school_id, conf_id FROM rankings WHERE checkpoint_id = ?",
                    (pre_cp["checkpoint_id"],),
                )
            )
        )
        replay = con.execute("SELECT * FROM replay_inputs WHERE year=?", (yr,)).fetchone()
        if replay["completed_override_zlib"] is not None:
            completed = [CompletedGame(*fields) for fields in
                         json.loads(zlib.decompress(replay["completed_override_zlib"]))]
        else:
            completed = [
                CompletedGame(g["week"], schools[g["home_school_id"]], g["home_division"].lower(),
                              g["home_score"], schools[g["away_school_id"]], g["away_division"].lower(),
                              g["away_score"], bool(g["neutral_site"]), g["provider_game_id"], g["game_date"])
                for g in con.execute("SELECT * FROM games WHERE year=? AND home_score IS NOT NULL "
                                     "AND away_score IS NOT NULL ORDER BY game_id", (yr,))
            ]
        upcoming = [ScheduledGame(*fields) for fields in json.loads(zlib.decompress(replay["upcoming_zlib"]))]
        existing_ranking_weeks = tuple(json.loads(replay["ranking_weeks"]))
        existing_spread_weeks = tuple(
            r[0]
            for r in con.execute(
                "SELECT week FROM spread_digests WHERE year = ? ORDER BY week ASC", (yr,)
            )
        )
        inputs.append(
            SeasonInput(
                year=yr,
                members=members,
                completed_games=tuple(completed),
                upcoming_games=tuple(upcoming),
                is_final=bool(s["is_final"]),
                existing_ranking_weeks=existing_ranking_weeks,
                existing_spread_weeks=existing_spread_weeks,
                has_reconstructed=bool(replay["reconstructed"]),
            )
        )
    return inputs


def reconstruct_cfb_archive(db_path: Path, *, updated_at: str | None = None) -> dict[str, int | str]:
    """Re-run offline CFB CORS v1.1.0 replay directly on ``data/cfb-archive.sqlite3``."""
    from cfb.cors_v1 import MODEL_VERSION, CompletedGame, replay_seasons

    db_path = db_path.resolve()
    stamp = updated_at or datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    inputs = load_cfb_season_inputs(db_path)
    replays, _ = replay_seasons(inputs, use_fcs=True, use_other=True, track_sources=True)

    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    try:
        schools = {
            r["canonical_name"]: int(r["school_id"])
            for r in con.execute("SELECT school_id, canonical_name FROM schools").fetchall()
        }
        conf_ids = {
            r["name"]: int(r["conf_id"])
            for r in con.execute("SELECT conf_id, name FROM conferences").fetchall()
        }

        def _ensure_conf_id(name: str) -> int:
            name = name or ""
            cid = conf_ids.get(name)
            if cid is not None:
                return cid
            cur = con.execute("INSERT INTO conferences(name) VALUES (?)", (name,))
            cid = int(cur.lastrowid)
            conf_ids[name] = cid
            return cid

        updated_rankings = 0
        updated_deltas = 0
        for replay in replays:
            yr = replay.year
            con.execute(
                "UPDATE seasons SET home_advantage = ?, updated_at = ?, model_version = ? WHERE year = ?",
                (float(replay.hfa_used), stamp, MODEL_VERSION, yr),
            )
            cp_map = {
                r["code"]: int(r["checkpoint_id"])
                for r in con.execute("SELECT checkpoint_id, code FROM checkpoints WHERE year = ?", (yr,)).fetchall()
            }
            all_cps: dict[str, list[dict]] = {"PRESEASON": replay.preseason}
            for wk, rows in replay.weekly_rankings.items():
                all_cps[f"W{wk}"] = rows
            if replay.final_ranking is not None:
                all_cps["FINAL"] = replay.final_ranking

            for code, rows in all_cps.items():
                cp_id = cp_map.get(code)
                if cp_id is None:
                    continue
                con.execute("DELETE FROM rankings WHERE checkpoint_id = ?", (cp_id,))
                batch = [
                    (
                        cp_id,
                        schools[r["school"]],
                        int(r["rank"]),
                        _scaled(r["cors"], 100),
                        str(r["record"]),
                        _ensure_conf_id(str(r.get("conference", ""))),
                        _scaled(_float_or_none(r.get("mov")), 100),
                        _scaled(_float_or_none(r.get("sos")), 100),
                    )
                    for r in rows
                    if r["school"] in schools
                ]
                con.executemany(
                    "INSERT INTO rankings(checkpoint_id, school_id, rank, rating, record_text, conf_id, mov, sos) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    batch,
                )
                updated_rankings += len(batch)

            impacts = {
                (g.week, g.home_team, g.away_team, g.home_score, g.away_score, g.neutral_site): changes
                for g, changes in replay.game_impacts.items()
            }
            id_to_name = {v: k for k, v in schools.items()}
            g_rows = con.execute(
                "SELECT game_id, week, home_school_id, away_school_id, home_score, away_score, neutral_site "
                "FROM games WHERE year = ? AND home_score IS NOT NULL AND away_score IS NOT NULL",
                (yr,),
            ).fetchall()
            delta_updates = []
            for gr in g_rows:
                hname = id_to_name[int(gr["home_school_id"])]
                aname = id_to_name[int(gr["away_school_id"])]
                key = (int(gr["week"]), hname, aname, int(gr["home_score"]), int(gr["away_score"]), bool(gr["neutral_site"]))
                ch = impacts.get(key)
                if ch is not None:
                    delta_updates.append((_scaled(ch.get(hname), 10000), _scaled(ch.get(aname), 10000), int(gr["game_id"])))
            con.executemany(
                "UPDATE games SET home_cors_delta = ?, away_cors_delta = ? WHERE game_id = ?",
                delta_updates,
            )
            updated_deltas += len(delta_updates)

        if stores_rating_sources(con):
            from .archive_football import store_rating_sources
            store_rating_sources(con, replays)
        con.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('updated_at', ?)", (stamp,))
        con.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('model_version', ?)", (MODEL_VERSION,))
        con.commit()
        con.execute("VACUUM")
        return {
            "seasons": len(replays),
            "updated_rankings": updated_rankings,
            "updated_deltas": updated_deltas,
            "model_version": MODEL_VERSION,
        }
    finally:
        con.close()


def _parse_cbb_edition_full(path: Path) -> dict | None:
    """Parse an issued CBB edition HTML file preserving exact SHA-256 and raw bytes."""
    from lxml import html as lxml_html

    raw = path.read_bytes()
    try:
        doc = lxml_html.fromstring(raw.decode("utf-8"))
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
        f_headers = [th.text_content().strip() for th in tables[1].xpath(".//thead/tr/th")]
        has_bev = any(h.upper() == "BEV" for h in f_headers)
        for tr in tables[1].xpath(".//tbody/tr"):
            cells = [c.text_content().strip() for c in tr if c.tag in ("td", "th")]
            if len(cells) >= 5:
                entry = {
                    "tipoff": cells[0],
                    "away": cells[1],
                    "home": cells[2],
                    "pick": cells[3],
                    "margin": cells[4],
                }
                if has_bev and len(cells) >= 6:
                    entry["bev"] = cells[5]
                forecasts.append(entry)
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
        "sha256": _sha256(raw),
        "rankings": rankings,
        "forecasts": forecasts,
        "raw_bytes": raw,
    }


def _parse_cbb_tournament_html(path: Path, year: int) -> dict | None:
    """Extract structured rounds, models, scores, and picks from a CBB tournament page."""
    from lxml import html as lxml_html

    doc = lxml_html.parse(str(path), parser=lxml_html.HTMLParser(encoding="utf-8"))
    # Method paragraph(s): the paragraph immediately after the top nav paragraph and before the grades table
    ps = doc.xpath("//div[contains(@class,'sr-report')]/p")
    method_html = ""
    for p in ps:
        txt = p.text_content().strip()
        if "reconstruct" in txt.lower() or "forecast" in txt.lower():
            method_html = lxml_html.tostring(p, encoding="unicode")
            break

    tables = doc.xpath("//main//table")
    if len(tables) < 2:
        return None
    # Model column labels from the first round table (columns 2+)
    model_headers = [th.text_content().strip() for th in tables[1].xpath("./thead/tr/th")][2:]
    round_h2s = [h.text_content().strip() for h in doc.xpath("//main//h2")]
    rounds = []
    for h2, tbl in zip(round_h2s, tables[1:]):
        rgames = []
        for tr in tbl.xpath("./tbody/tr"):
            tds = tr.xpath("./td")
            if len(tds) < 2 + len(model_headers):
                continue
            tipoff = tds[0].text_content().strip()
            # Score cell has: <a>Away</a> score<br><a>Home</a> score (or plain text if unlinked)
            score_cell = tds[1]
            # Split HTML on <br> to get away and home lines cleanly
            cell_html = lxml_html.tostring(score_cell, encoding="unicode")
            inner = re.sub(r"^<td[^>]*>|</td>$", "", cell_html)
            lines = re.split(r"<br\s*/?>", inner)
            sides = []
            for line in lines[:2]:
                frag = lxml_html.fromstring(f"<span>{line}</span>")
                a = frag.xpath(".//a")
                tid = None
                if a:
                    m = re.search(r"/cbb/teams/(\d+)/", a[0].get("href", ""))
                    if m:
                        tid = int(m[1])
                    school = a[0].text_content().strip()
                    tail_txt = frag.text_content().strip().removeprefix(school).strip()
                    pts = int(tail_txt) if tail_txt.isdigit() else None
                else:
                    parts = frag.text_content().strip().rsplit(" ", 1)
                    school = parts[0]
                    pts = int(parts[1]) if len(parts) == 2 and parts[1].isdigit() else None
                sides.append({"team": school, "team_id": tid, "points": pts})
            if len(sides) < 2:
                continue
            picks = [td.text_content().strip() for td in tds[2 : 2 + len(model_headers)]]
            rgames.append({
                "tipoff": tipoff,
                "away": sides[0],
                "home": sides[1],
                "picks": picks,
            })
        rounds.append({"name": h2, "games": rgames})

    # Also capture the precomputed grades table rows for exact parity
    grade_rows = [
        [c.text_content().strip() for c in tr.xpath("./td|./th")]
        for tr in tables[0].xpath("./tbody/tr")
    ]
    return {
        "year": year,
        "method_html": method_html,
        "models": model_headers,
        "grades": grade_rows,
        "rounds": rounds,
    }


def build_cbb_archive_from_site(site_dir: Path, output_db: Path, model_db: Path) -> dict[str, int | str]:
    """Build compact offline ``data/cbb-archive.sqlite3`` from the committed CBB site tree."""
    from lxml import html as lxml_html
    from zoneinfo import ZoneInfo

    from cbb.cors_v1 import VERSION as CBB_MODEL_VERSION, cors_v1_seasons
    from cbb.replay import replay_seasons
    from .legacy import rewrite_html_links

    site_dir = site_dir.resolve()
    output_db = output_db.resolve()
    output_db.parent.mkdir(parents=True, exist_ok=True)
    cbb_dir = site_dir / "cbb"
    if not cbb_dir.is_dir():
        raise ValueError(f"No CBB site found in {site_dir}")

    eastern = ZoneInfo("America/New_York")
    parser = lxml_html.HTMLParser(encoding="utf-8")

    # 1. Read all 396 D-I teams from cbb/teams/index.html
    teams_doc = lxml_html.parse(str(cbb_dir / "teams/index.html"), parser=parser)
    d1_teams: dict[int, str] = {}
    name_to_tid: dict[str, int] = {}
    for a in teams_doc.xpath('//ul[@class="program-list"]/li/a'):
        m = re.search(r"/cbb/teams/(\d+)/index\.html", a.get("href", ""))
        if not m:
            continue
        tid = int(m[1])
        name = a.text_content().strip()
        d1_teams[tid] = name
        name_to_tid[name] = tid

    fd, tmp_name = tempfile.mkstemp(prefix=".cbb-archive-", suffix=".sqlite3", dir=output_db.parent)
    os.close(fd)
    tmp_path = Path(tmp_name)

    try:
        con = sqlite3.connect(tmp_path)
        con.execute("PRAGMA journal_mode = MEMORY")
        con.execute("PRAGMA synchronous = OFF")
        con.executescript(ARCHIVE_DDL)

        school_ids: dict[str, int] = {}
        conf_ids: dict[str, int] = {"": 0}
        con.execute("INSERT INTO conferences(conf_id, name) VALUES (0, '')")

        def _ensure_conf(name: str) -> int:
            name = name or ""
            cid = conf_ids.get(name)
            if cid is not None:
                return cid
            cur = con.execute("INSERT INTO conferences(name) VALUES (?)", (name,))
            cid = int(cur.lastrowid)
            conf_ids[name] = cid
            return cid

        def _ensure_school(name: str, tid: int | None = None) -> int:
            sid = school_ids.get(name)
            if sid is not None:
                return sid
            if tid is None:
                tid = name_to_tid.get(name)
            slug = str(tid) if tid is not None else None
            cur = con.execute(
                "INSERT INTO schools(canonical_name, slug, provider_id) VALUES (?, ?, ?)",
                (name, slug, tid),
            )
            sid = int(cur.lastrowid)
            school_ids[name] = sid
            return sid

        for tid, name in sorted(d1_teams.items()):
            _ensure_school(name, tid)

        season_dirs = sorted(
            (int(d.name), d)
            for d in (cbb_dir / "seasons").iterdir()
            if d.is_dir() and d.name.isdecimal()
        )
        if not season_dirs:
            raise ValueError(f"No CBB seasons found in {cbb_dir / 'seasons'}")

        # 2. Parse tournaments first so we can tag postseason & ncaa_round on games
        tourn_by_year: dict[int, dict] = {}
        tourn_games_lookup: dict[tuple[int, str, str, int | None, int | None], str] = {}
        tourn_dir = cbb_dir / "tournaments"
        if tourn_dir.is_dir():
            for tp in sorted(tourn_dir.glob("[0-9][0-9][0-9][0-9].html")):
                yr = int(tp.stem)
                parsed = _parse_cbb_tournament_html(tp, yr)
                if parsed:
                    tourn_by_year[yr] = parsed
                    con.execute(
                        "INSERT OR REPLACE INTO tournaments(year, method_html, models_json, games_json_zlib) "
                        "VALUES (?, ?, ?, ?)",
                        (
                            yr,
                            parsed["method_html"],
                            json.dumps(
                                {"models": parsed["models"], "grades": parsed["grades"]},
                                separators=(",", ":"),
                                ensure_ascii=False,
                            ),
                            _compress(json.dumps(parsed["rounds"], separators=(",", ":"), ensure_ascii=False).encode("utf-8")),
                        ),
                    )
                    for rnd in parsed["rounds"]:
                        for g in rnd["games"]:
                            tourn_games_lookup[(
                                yr, g["home"]["team"], g["away"]["team"], g["home"]["points"], g["away"]["points"]
                            )] = rnd["name"]

        # 3. Parse NCAA champions
        ncaa_path = cbb_dir / "history/ncaa-champions.html"
        ncaa_count = 0
        if ncaa_path.is_file():
            ndoc = lxml_html.parse(str(ncaa_path), parser=parser)
            for tr in ndoc.xpath("//main//table/tbody/tr"):
                cells = [c.text_content().strip() for c in tr.xpath("./td|./th")]
                if len(cells) >= 5:
                    m = re.match(r"(\d{4})[–-](\d{2})", cells[0])
                    if m:
                        yr = int(m[1]) + 1
                        con.execute(
                            "INSERT OR REPLACE INTO ncaa_champions(year, winner, record, runner_up, score) "
                            "VALUES (?, ?, ?, ?, ?)",
                            (yr, cells[1], cells[2], cells[3], cells[4]),
                        )
                        ncaa_count += 1

        # 4. Collect seasons, checkpoints, rankings, games, excitement, and replay structures

        total_rankings = 0
        total_games = 0
        latest_year = season_dirs[-1][0]
        latest_updated = ""

        # Track game DB IDs to attach Kalman deltas after 79-season replay
        game_keys = defaultdict(deque)  # Keep individual provider occurrences, even for identical scores.
        conf_meta_count = 0
        ooc_meta_count = 0

        for year, sdir in season_dirs:
            label = f"{year - 1}–{str(year)[-2:]}"
            weeks_dir = sdir / "weeks"
            week_files = sorted(
                (int(p.stem), p) for p in weeks_dir.glob("[0-9]*.html") if p.stem.isdecimal()
            )
            final_file = weeks_dir / "final.html"
            is_final = 1 if final_file.is_file() else 0

            # Parse excitement HTML for exact BEV/AEV/anchor/supplemental non-D1 games
            exc_by_matchup = defaultdict(deque)
            exc_pending: dict[tuple[str, frozenset[str]], dict] = {}
            exc_all_rows: list[dict] = []
            exc_html = sdir / "excitement/index.html"
            has_excitement = 1 if exc_html.is_file() else 0
            if exc_html.is_file():
                edoc = lxml_html.parse(str(exc_html), parser=parser)
                for tbl in edoc.xpath("//main//table"):
                    ths = [th.text_content().strip() for th in tbl.xpath("./thead/tr/th")]
                    is_pending_tbl = "AEV" not in ths
                    for tr in tbl.xpath("./tbody/tr"):
                        tds = [td.text_content().strip() for td in tr.xpath("./td|./th")]
                        if len(tds) < 5:
                            continue
                        anchor = tr.get("id", "")
                        src_gid = anchor.removeprefix("game-") if anchor.startswith("game-") else ""
                        gdate = tds[0]
                        cp_txt = tds[1]
                        wk_num = 0 if cp_txt.lower() == "preseason" else (
                            int(cp_txt.split()[-1]) if cp_txt.split()[-1].isdigit() else 0
                        )
                        away_name = tds[2]
                        home_name = tds[3]
                        bev_part, _, bev_basis = tds[4].partition("·")
                        bev_val = float(bev_part.strip().split()[0])
                        bev_basis = bev_basis.strip()
                        a_score = h_score = None
                        aev_val = None
                        aev_est = 0
                        aev_ev = ""
                        if not is_pending_tbl and len(tds) >= 7:
                            sc_parts = re.split(r"[–-]", tds[5])
                            if len(sc_parts) == 2 and sc_parts[0].strip().isdigit() and sc_parts[1].strip().isdigit():
                                a_score, h_score = int(sc_parts[0].strip()), int(sc_parts[1].strip())
                            aev_raw = tds[6]
                            if aev_raw and aev_raw != "—":
                                aev_part, _, aev_ev_s = aev_raw.partition("·")
                                tok = aev_part.strip().split()[0]
                                aev_est = 1 if tok.endswith("*") else 0
                                aev_val = float(tok.rstrip("*"))
                                aev_ev = aev_ev_s.strip()
                        rec = {
                            "date": gdate,
                            "week": wk_num,
                            "away": away_name,
                            "home": home_name,
                            "away_score": a_score,
                            "home_score": h_score,
                            "bev": bev_val,
                            "bev_basis": bev_basis,
                            "aev": aev_val,
                            "aev_estimated": aev_est,
                            "aev_evidence": aev_ev,
                            "anchor": anchor,
                            "source_game": src_gid,
                            "matched": False,
                        }
                        exc_all_rows.append(rec)
                        if a_score is not None and h_score is not None:
                            exc_by_matchup[gdate, home_name, away_name, h_score, a_score].append(rec)
                        else:
                            exc_pending[(gdate, frozenset((home_name, away_name)))] = rec

            # Parse week checkpoints (and detect date_only)
            cp_entries = []
            date_only = 0
            for wk_num, wp in week_files:
                wdoc = lxml_html.parse(str(wp), parser=parser)
                dt_list = wdoc.xpath("//div[@id='season-notes']//time/@datetime")
                cutoff_utc = dt_list[0] if dt_list else ""
                tables = wdoc.xpath("//main//table")
                if len(tables) >= 3:
                    g_hdr = [th.text_content().strip() for th in tables[2].xpath("./thead/tr/th")]
                    if g_hdr and g_hdr[0] == "Date":
                        date_only = 1
                rows = []
                for tr in tables[0].xpath("./tbody/tr"):
                    cells = tr.xpath("./td|./th")
                    if len(cells) < 9:
                        continue
                    a = cells[1].xpath(".//a")
                    school = cells[1].text_content().strip()
                    tid = name_to_tid.get(school)
                    if a:
                        tm = re.search(r"/cbb/teams/(\d+)/", a[0].get("href", ""))
                        if tm:
                            tid = int(tm[1])
                    rec_txt = cells[5].text_content().strip()
                    conf_txt = cells[6].text_content().strip()
                    if conf_txt == "—":
                        conf_txt = ""
                    mov_val = _float_or_none(cells[7].text_content().strip())
                    sos_val = _float_or_none(cells[8].text_content().strip())
                    w_l = re.split(r"[–-]", rec_txt)
                    wins = int(w_l[0]) if len(w_l) >= 2 and w_l[0].isdigit() else 0
                    losses = int(w_l[1]) if len(w_l) >= 2 and w_l[1].isdigit() else 0
                    rows.append({
                        "rank": int(cells[0].text_content().strip()),
                        "school": school,
                        "team_id": tid,
                        "rating": cells[4].text_content().strip(),
                        "record": rec_txt,
                        "wins": wins,
                        "losses": losses,
                        "conference": conf_txt,
                        "mov": mov_val,
                        "sos": sos_val,
                    })
                cp_entries.append({
                    "code": f"W{wk_num}",
                    "week": wk_num,
                    "label": "Preseason" if wk_num == 0 else f"Week {wk_num}",
                    "sort_order": wk_num,
                    "cutoff_utc": cutoff_utc,
                    "rows": rows,
                })

            final_cutoff = cp_entries[-1]["cutoff_utc"] if cp_entries else ""
            if is_final:
                fdoc = lxml_html.parse(str(final_file), parser=parser)
                dt_list = fdoc.xpath("//div[@id='season-notes']//time/@datetime")
                final_cutoff = dt_list[0] if dt_list else final_cutoff
                ftables = fdoc.xpath("//main//table")
                frows = []
                for tr in ftables[0].xpath("./tbody/tr"):
                    cells = tr.xpath("./td|./th")
                    if len(cells) < 9:
                        continue
                    a = cells[1].xpath(".//a")
                    school = cells[1].text_content().strip()
                    tid = name_to_tid.get(school)
                    if a:
                        tm = re.search(r"/cbb/teams/(\d+)/", a[0].get("href", ""))
                        if tm:
                            tid = int(tm[1])
                    rec_txt = cells[5].text_content().strip()
                    conf_txt = cells[6].text_content().strip()
                    if conf_txt == "—":
                        conf_txt = ""
                    frows.append({
                        "rank": int(cells[0].text_content().strip()),
                        "school": school,
                        "team_id": tid,
                        "rating": cells[4].text_content().strip(),
                        "record": rec_txt,
                        "conference": conf_txt,
                        "mov": _float_or_none(cells[7].text_content().strip()),
                        "sos": _float_or_none(cells[8].text_content().strip()),
                    })
                cp_entries.append({
                    "code": "FINAL",
                    "week": None,
                    "label": "Final",
                    "sort_order": 9999,
                    "cutoff_utc": final_cutoff,
                    "rows": frows,
                })

            latest_cp_code = "FINAL" if is_final else cp_entries[-1]["code"]
            if year == latest_year:
                latest_updated = final_cutoff

            con.execute(
                "INSERT INTO seasons(year, label, is_ranked, is_final, updated_at, latest_checkpoint, "
                "home_advantage, conference_note, has_excitement, date_only, model_version) "
                "VALUES (?, ?, 1, ?, ?, ?, 3.6, '', ?, ?, ?)",
                (year, label, is_final, final_cutoff, latest_cp_code, has_excitement, date_only, CBB_MODEL_VERSION),
            )

            for cp in cp_entries:
                cur = con.execute(
                    "INSERT INTO checkpoints(year, code, label, sort_order, cutoff_utc, updated_at, "
                    "source_sha256, model_version) VALUES (?, ?, ?, ?, ?, ?, '', ?)",
                    (year, cp["code"], cp["label"], cp["sort_order"], cp["cutoff_utc"], cp["cutoff_utc"], CBB_MODEL_VERSION),
                )
                cp_id = int(cur.lastrowid)
                r_batch = []
                for r in cp["rows"]:
                    sid = _ensure_school(r["school"], r["team_id"])
                    cid = _ensure_conf(r["conference"])
                    r_batch.append((
                        cp_id, sid, r["rank"], _scaled(r["rating"], 100), r["record"], cid, _scaled(r["mov"], 100), _scaled(r["sos"], 100),
                    ))
                con.executemany(
                    "INSERT INTO rankings(checkpoint_id, school_id, rank, rating, record_text, conf_id, mov, sos) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    r_batch,
                )
                total_rankings += len(r_batch)

            # Performance summary & games for this season (full report.json/CSV reconstructed dynamically!)
            perf_path = cbb_dir / f"performance/{year}/report.json"
            if perf_path.is_file():
                perf_raw = perf_path.read_bytes()
                pdata = json.loads(perf_raw)
                con.execute(
                    "INSERT OR REPLACE INTO performance_seasons(year, summary_json, report_json_zlib) VALUES (?, ?, NULL)",
                    (year, json.dumps(pdata.get("summary", {}), separators=(",", ":"))),
                )
                for is_upcoming, glist in ((False, pdata.get("games", [])), (True, pdata.get("upcoming", []))):
                    for g in glist:
                        wk = int(g["week"])
                        h_name, a_name = g["home"], g["away"]
                        h_id = _ensure_school(h_name)
                        a_id = _ensure_school(a_name)
                        h_tid = name_to_tid.get(h_name)
                        a_tid = name_to_tid.get(a_name)
                        start_utc = g.get("start_utc", "")
                        dt_et = datetime.fromisoformat(start_utc).astimezone(eastern) if start_utc else None
                        day_iso = dt_et.date().isoformat() if dt_et else ""
                        hs = g.get("home_score") if not is_upcoming else None
                        as_ = g.get("away_score") if not is_upcoming else None
                        hc = g.get("home_handicap")
                        hc_value = _scaled(hc, 100)
                        neutral = 1 if g.get("neutral_site") else 0
                        ncaa_round = tourn_games_lookup.get((year, h_name, a_name, hs, as_), "")
                        postseason = 1 if ncaa_round else 0

                        exc = None
                        if not is_upcoming and hs is not None and as_ is not None:
                            candidates = exc_by_matchup.get((day_iso, h_name, a_name, int(hs), int(as_)))
                            exc = candidates.popleft() if candidates else None
                        else:
                            exc = exc_pending.get((day_iso, frozenset((h_name, a_name))))
                        if exc is not None:
                            exc["matched"] = True

                        pick_path = ""
                        if day_iso:
                            pslug = _matchup_pick_slug(a_name, h_name, bool(neutral))
                            if (cbb_dir / f"picks/{day_iso}/{pslug}.html").is_file():
                                pick_path = f"/cbb/picks/{day_iso}/{pslug}"

                        src_gid = exc["source_game"] if exc else ""
                        anchor = ""
                        if exc and exc["anchor"] and exc["anchor"] != f"game-{src_gid}":
                            anchor = exc["anchor"]

                        cur = con.execute(
                            "INSERT INTO games(year, week, home_school_id, away_school_id, home_score, away_score, "
                            "home_handicap, neutral_site, start_utc, tipoff_label, date_only, home_division, "
                            "away_division, conference_game, postseason, provider_game_id, game_date, home_cors_delta, "
                            "away_cors_delta, bev, bev_basis, aev, aev_tier, aev_estimated, aev_evidence, "
                            "excitement_anchor, excitement_source_game, pick_path, ncaa_round) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, '', '', NULL, ?, ?, ?, NULL, NULL, "
                            "?, ?, ?, '', ?, ?, ?, '', ?, ?)",
                            (
                                year,
                                wk,
                                h_id,
                                a_id,
                                hs,
                                as_,
                                hc_value,
                                neutral,
                                _pack_start(start_utc),
                                date_only,
                                postseason,
                                src_gid,
                                "" if start_utc else day_iso,
                                _scaled(exc["bev"], 10) if exc else None,
                                _BASIS_TO_CODE.get(exc["bev_basis"], exc["bev_basis"]) if exc else "",
                                _scaled(exc["aev"], 10000) if exc else None,
                                exc["aev_estimated"] if exc else 0,
                                _EVIDENCE_TO_CODE.get(exc["aev_evidence"], exc["aev_evidence"]) if exc else "",
                                anchor,
                                pick_path,
                                ncaa_round,
                            ),
                        )
                        gid_db = int(cur.lastrowid)
                        total_games += 1
                        game_keys[year, h_tid, a_tid, start_utc, hs, as_].append((src_gid, gid_db))

            # Insert unmatched supplemental (non-D-I / future) excitement rows so excitement guides & team logs stay complete
            supp_batch = []
            for exc in exc_all_rows:
                if exc["matched"]:
                    continue
                h_id = _ensure_school(exc["home"])
                a_id = _ensure_school(exc["away"])
                h_div = "" if exc["home"] in name_to_tid else "non-d1"
                a_div = "" if exc["away"] in name_to_tid else "non-d1"
                src_gid = exc["source_game"]
                anchor = "" if exc["anchor"] == f"game-{src_gid}" else exc["anchor"]
                supp_batch.append((
                    year,
                    exc["week"],
                    h_id,
                    a_id,
                    exc["home_score"],
                    exc["away_score"],
                    None,
                    0,
                    "",
                    "",
                    1,
                    h_div,
                    a_div,
                    0,
                    0,
                    src_gid,
                    exc["date"],
                    _scaled(exc["bev"], 10),
                    _BASIS_TO_CODE.get(exc["bev_basis"], exc["bev_basis"]),
                    _scaled(exc["aev"], 10000),
                    exc["aev_estimated"],
                    _EVIDENCE_TO_CODE.get(exc["aev_evidence"], exc["aev_evidence"]),
                    anchor,
                ))
            if supp_batch:
                con.executemany(
                    "INSERT INTO games(year, week, home_school_id, away_school_id, home_score, away_score, "
                    "home_handicap, neutral_site, start_utc, tipoff_label, date_only, home_division, "
                    "away_division, conference_game, postseason, provider_game_id, game_date, bev, bev_basis, "
                    "aev, aev_estimated, aev_evidence, excitement_anchor) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    supp_batch,
                )
                total_games += len(supp_batch)

            # For active season (2027), also extract remaining future scheduled games from team season HTML
            if not is_final:
                existing_sched = {}
                for row in con.execute(
                    "SELECT start_utc, game_date, home_school_id, away_school_id, game_id, home_score FROM games WHERE year = ?",
                    (year,),
                ).fetchall():
                    d_iso = row[1]
                    if not d_iso and row[0]:
                        d_iso = datetime.fromisoformat(expand_start(row[0])).astimezone(eastern).date().isoformat()
                    existing_sched[d_iso, frozenset((row[2], row[3]))] = row
                future_games: dict[tuple, tuple] = {}
                max_wk = max((c["week"] for c in cp_entries if c["week"] is not None), default=0)
                for tid, school in sorted(d1_teams.items()):
                    tpath = cbb_dir / f"teams/{tid}/{year}.html"
                    if not tpath.is_file():
                        continue
                    tdoc = lxml_html.parse(str(tpath), parser=parser)
                    anc = tdoc.xpath("//*[@id='remaining-schedule']")
                    if not anc:
                        continue
                    tr_nodes = [anc[0], *anc[0].xpath("following-sibling::tr | ../following-sibling::tbody/tr")]
                    for tr in tr_nodes:
                        cells = tr.xpath("./td|./th")
                        if len(cells) < 9:
                            continue
                        day_txt = cells[0].text_content().strip()
                        clock = cells[0].findtext("small") or ""
                        day_only = day_txt.removesuffix(clock).strip()
                        try:
                            md = datetime.strptime(f"{day_only.split(', ', 1)[1]} {year}", "%b %d %Y").date()
                            d_obj = md.replace(year=year - (1 if md.month >= 7 else 0))
                            gdate = d_obj.isoformat()
                        except (ValueError, IndexError):
                            continue
                        opp_cell = cells[4]
                        opp_name = (opp_cell.find("a") if opp_cell.find("a") is not None else opp_cell).text_content().strip()
                        side = cells[5].text_content().strip()
                        spread_txt = cells[6].text_content().strip()
                        bev_txt = cells[9].text_content().strip() if len(cells) >= 11 else ""
                        if side == "Away":
                            h_name, a_name, neut = opp_name, school, 0
                            sign = -1
                        elif side == "Neutral":
                            h_name, a_name, neut = (school, opp_name, 1) if school <= opp_name else (opp_name, school, 1)
                            sign = 1 if h_name == school else -1
                        else:
                            h_name, a_name, neut = school, opp_name, 0
                            sign = 1
                        hc_s = None
                        if spread_txt and spread_txt != "—":
                            val = Decimal("0.00") if spread_txt == "Pick’em" else Decimal(spread_txt)
                            hc_s = f"{(val * sign):.2f}"
                        bev_v = None
                        bev_b = ""
                        if bev_txt and bev_txt != "—":
                            bp, _, bb = bev_txt.partition("·")
                            try:
                                bev_v = float(bp.strip().split()[0])
                                bev_b = bb.strip()
                            except ValueError:
                                pass
                        h_sid = _ensure_school(h_name)
                        a_sid = _ensure_school(a_name)
                        key = (gdate, frozenset((h_sid, a_sid)))
                        existing = existing_sched.get(key)
                        if existing is not None:
                            # Preserve the forecast-table orientation and week for issued picks.
                            # An unmatched excitement row carries the last rating checkpoint,
                            # including games scheduled well after that checkpoint's slate.
                            if not existing[0] and existing[5] is None:
                                con.execute(
                                    "UPDATE games SET neutral_site=?, week=?, tipoff_label=?, home_handicap=? WHERE game_id=?",
                                    (neut, max_wk + 1, day_only + " · " + clock,
                                     _scaled(hc_s, 100 if h_sid == existing[2] else -100), existing[4]),
                                )
                            continue
                        if key in future_games:
                            continue
                        tip_l = f"{d_obj:%b %d}" + (f" · {clock.strip()}" if clock.strip() else "")
                        future_games[key] = (
                            year,
                            max_wk + 1,
                            h_sid,
                            a_sid,
                            _scaled(hc_s, 100),
                            neut,
                            tip_l,
                            "" if h_name in name_to_tid else "non-d1",
                            "" if a_name in name_to_tid else "non-d1",
                            gdate,
                            _scaled(bev_v, 10),
                            _BASIS_TO_CODE.get(bev_b, bev_b),
                        )
                if future_games:
                    con.executemany(
                        "INSERT INTO games(year, week, home_school_id, away_school_id, home_score, away_score, "
                        "home_handicap, neutral_site, start_utc, tipoff_label, date_only, home_division, "
                        "away_division, game_date, bev, bev_basis) "
                        "VALUES (?, ?, ?, ?, NULL, NULL, ?, ?, '', ?, 0, ?, ?, ?, ?, ?)",
                        list(future_games.values()),
                    )
                    total_games += len(future_games)

            # Public CSV excitement ledgers (progression.json is generated dynamically from rankings!)
            for rel_sub, ctype in (
                (f"cbb/seasons/{year}/excitement/bev-v1.csv", "text/csv; charset=utf-8"),
                (f"cbb/seasons/{year}/excitement/baselines-v1.csv", "text/csv; charset=utf-8"),
            ):
                p = site_dir / rel_sub
                if p.is_file():
                    raw = p.read_bytes()
                    con.execute(
                        "INSERT OR REPLACE INTO provenance_blobs(path, sha256, is_public, content_type, data_zlib) "
                        "VALUES (?, ?, 1, ?, ?)",
                        ("/" + rel_sub, _sha256(raw), ctype, _compress(raw)),
                    )

            # Authoritative conference standings & OOC meta (zlib-compressed per season!)
            if is_final:
                year_cm: list[list] = []
                year_ooc: list[list] = []
                for cpage in sorted((cbb_dir / "conferences").glob(f"*/{year}.html")):
                    cslug = cpage.parent.name
                    cdoc = lxml_html.parse(str(cpage), parser=parser)
                    st_tbls = cdoc.xpath('//table[@aria-label="Conference standings"]')
                    if st_tbls:
                        st_headers = [th.text_content().strip() for th in st_tbls[0].xpath("./thead/tr/th")]
                        has_proj = "Proj conf" in st_headers
                        for tr in st_tbls[0].xpath("./tbody/tr"):
                            cells = tr.xpath("./td|./th")
                            if len(cells) < 8:
                                continue
                            school = cells[1].text_content().strip()
                            sid = _ensure_school(school)
                            conf_rec = cells[3].text_content().strip()
                            bw_html = rewrite_html_links(
                                re.sub(r"^<td[^>]*>|</td>$", "", lxml_html.tostring(cells[6], encoding="unicode")),
                                f"/cbb/conferences/{cslug}/{year}.html",
                            )
                            bw_delta = _float_or_none(cells[6].get("data-sort-value"))
                            wl_html = rewrite_html_links(
                                re.sub(r"^<td[^>]*>|</td>$", "", lxml_html.tostring(cells[7], encoding="unicode")),
                                f"/cbb/conferences/{cslug}/{year}.html",
                            )
                            wl_delta = _float_or_none(cells[7].get("data-sort-value"))
                            p_conf = cells[8].text_content().strip() if (has_proj and len(cells) >= 10) else ""
                            p_ov = cells[9].text_content().strip() if (has_proj and len(cells) >= 10) else ""
                            year_cm.append([cslug, sid, conf_rec, bw_html, bw_delta, wl_html, wl_delta, p_conf, p_ov])
                        conf_meta_count += len(st_tbls[0].xpath("./tbody/tr"))

                    ooc_tbls = cdoc.xpath('//table[@aria-label="Out-of-conference record"]')
                    if ooc_tbls:
                        for tr in ooc_tbls[0].xpath("./tbody/tr"):
                            cells = tr.xpath("./td|./th")
                            if len(cells) < 4:
                                continue
                            opp_conf = cells[0].text_content().strip()
                            rec_txt = cells[1].text_content().strip()
                            href = cells[1].xpath(".//a/@href")
                            mslug = href[0].rsplit("/", 1)[-1].removesuffix(".html") if href else ""
                            win_pct = cells[2].text_content().strip()
                            avg_m = cells[3].text_content().strip()
                            year_ooc.append([cslug, opp_conf, rec_txt, win_pct, avg_m, mslug])
                        ooc_meta_count += len(ooc_tbls[0].xpath("./tbody/tr"))

                if year_cm or year_ooc:
                    payload = json.dumps({"cm": year_cm, "ooc": year_ooc}, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
                    con.execute(
                        "INSERT OR REPLACE INTO conference_year_meta(year, data_zlib) VALUES (?, ?)",
                        (year, _compress(payload)),
                    )

        # The exact Kalman update includes non-D-I observations and home-court
        # effects. The published D-I spreads alone cannot reconstruct those.
        baseline = replay_seasons(model_db, latest_year, first_season=season_dirs[0][0])
        models = cors_v1_seasons(model_db, baseline, api_only=True, model=CBB_MODEL_VERSION)
        deltas_attached = 0
        for model in models:
            year = model["season"]
            season = con.execute("SELECT latest_checkpoint FROM seasons WHERE year=?", (year,)).fetchone()
            checkpoint = season[0]
            if checkpoint == "FINAL":
                courts = model["home_advantages"]
            else:
                courts = next(c["home_advantages"] for c in model["rankings"] if c["week"] == int(checkpoint[1:]))
            court_rows = [(year, school_ids[d1_teams[tid]], points) for tid, points in courts.items()]
            con.executemany("INSERT INTO home_courts VALUES (?, ?, ?)", court_rows)
            con.execute("UPDATE seasons SET home_advantage=? WHERE year=?",
                        (sum(courts.values()) / len(courts), year))
            updates = []
            for game in model["forecasts"]:
                key = (year, game["home_team_id"], game["away_team_id"], game["start_utc"],
                       game["home_points"], game["away_points"])
                available = game_keys.get(key)
                if not available:
                    continue
                provider_id = str(game["game_id"])
                match = next((entry for entry in available if entry[0] == provider_id), None)
                if match is None:
                    match = next((entry for entry in available if not entry[0]), None)
                if match is None:
                    continue
                available.remove(match)
                gid = match[1]
                hd = _scaled(game.get("home_cors_delta"), 10000)
                ad = _scaled(game.get("away_cors_delta"), 10000)
                updates.append((hd, ad, game.get("conference_game"), game["date_only"], gid))
                deltas_attached += hd is not None or ad is not None
            con.executemany("UPDATE games SET home_cors_delta=?, away_cors_delta=?, "
                            "conference_game=?, date_only=? WHERE game_id=?", updates)

        con.execute("CREATE INDEX tmp_provider ON games(year, provider_game_id)")
        with sqlite3.connect(model_db.resolve().as_uri() + "?mode=ro", uri=True) as model_source:
            fixtures = model_source.execute("SELECT id, raw_json FROM games WHERE season=?", (latest_year,))
            for provider_id, raw in fixtures:
                source = json.loads(raw)
                con.execute("UPDATE games SET conference_game=?, postseason=?, neutral_site=? "
                            "WHERE year=? AND provider_game_id=?", (
                                source.get("conferenceGame"), source.get("seasonType") == "postseason",
                                bool(source.get("neutralSite")), latest_year, str(provider_id),
                            ))

        con.execute("DROP INDEX tmp_provider")
        from .archive_basketball import repair_fixtures
        repair_fixtures(con, model_db)

        # 6. Performance seasons.csv
        perf_csv = cbb_dir / "performance/seasons.csv"
        if perf_csv.is_file():
            con.execute(
                "INSERT OR REPLACE INTO performance_blobs(name, content_type, data_zlib) VALUES (?, ?, ?)",
                ("seasons.csv", "text/csv; charset=utf-8", _compress(perf_csv.read_bytes())),
            )

        # 7. All-time excitement leaders
        leaders_path = cbb_dir / "excitement/leaders-v1.json"
        if leaders_path.is_file():
            raw = leaders_path.read_bytes()
            con.execute(
                "INSERT OR REPLACE INTO provenance_blobs(path, sha256, is_public, content_type, data_zlib) "
                "VALUES (?, ?, 1, 'application/json; charset=utf-8', ?)",
                ("/cbb/excitement/leaders-v1.json", _sha256(raw), _compress(raw)),
            )
            ldata = json.loads(raw)
            for metric in ("BEV", "AEV"):
                con.execute(
                    "INSERT OR REPLACE INTO excitement_leaders(metric, count, games_json) VALUES (?, ?, ?)",
                    (
                        metric,
                        int(ldata["counts"].get(metric, 0)),
                        json.dumps(ldata["games"].get(metric, []), separators=(",", ":"), ensure_ascii=False),
                    ),
                )

        # 8. Immutable dated editions (preserve exact SHA-256 & raw bytes)
        ed_count = 0
        ed_dir = cbb_dir / "editions"
        if ed_dir.is_dir():
            for ep in sorted(ed_dir.glob("*.html")):
                parsed = _parse_cbb_edition_full(ep)
                if parsed:
                    con.execute(
                        "INSERT OR REPLACE INTO editions("
                        "slug, season_year, cutoff_utc, prepared_at, title, sha256, "
                        "rankings_json_zlib, forecasts_json_zlib, raw_html_zlib) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            parsed["slug"],
                            parsed["season_year"],
                            parsed["cutoff_utc"],
                            parsed["prepared_at"],
                            parsed["title"],
                            parsed["sha256"],
                            _compress(json.dumps(parsed["rankings"], separators=(",", ":")).encode("utf-8")),
                            _compress(json.dumps(parsed["forecasts"], separators=(",", ":")).encode("utf-8")),
                            _compress(parsed["raw_bytes"]),
                        ),
                    )
                    ed_count += 1

        # 9. CBB pick share cards
        pick_count = 0
        picks_dir = cbb_dir / "picks"
        if picks_dir.is_dir():
            for pp in sorted(picks_dir.rglob("*.html")):
                rel = pp.relative_to(site_dir).as_posix()
                canonical = "/" + rel.removesuffix(".html")
                parsed = _parse_pick_html(pp, canonical, "cbb")
                if parsed:
                    con.execute(
                        "INSERT OR REPLACE INTO picks("
                        "canonical_path, edition, date_label, source_path, home_school, home_rank, "
                        "home_record, home_mark, away_school, away_rank, away_record, away_mark, "
                        "neutral_site, home_margin, win_chance, play_label, bev, aev, "
                        "share_icon_path, share_icon_size) "
                        "VALUES (:canonical_path, :edition, :date_label, :source_path, :home_school, :home_rank, "
                        ":home_record, :home_mark, :away_school, :away_rank, :away_record, :away_mark, "
                        ":neutral_site, :home_margin, :win_chance, :play_label, :bev, :aev, "
                        ":share_icon_path, :share_icon_size)",
                        parsed,
                    )
                    pick_count += 1

        # 10. Sealed CBBD artifact manifest (is_public=0)
        art_path = cbb_dir / "history/cbbd-artifacts-v1.json"
        if art_path.is_file():
            raw = art_path.read_bytes()
            con.execute(
                "INSERT OR REPLACE INTO provenance_blobs(path, sha256, is_public, content_type, data_zlib) "
                "VALUES (?, ?, 0, 'application/json; charset=utf-8', ?)",
                ("/cbb/history/cbbd-artifacts-v1.json", _sha256(raw), _compress(raw)),
            )

        meta = {
            "schema_version": ARCHIVE_SCHEMA_VERSION,
            "sport_slug": "cbb",
            "sport_name": "Men’s college basketball",
            "classification": "Division I",
            "current_season": str(latest_year),
            "updated_at": latest_updated,
            "model_version": CBB_MODEL_VERSION,
            "built_at_utc": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "seasons": str(len(season_dirs)),
            "schools": str(len(school_ids)),
            "rankings": str(total_rankings),
            "games": str(total_games),
            "games_with_deltas": str(deltas_attached),
            "tournaments": str(len(tourn_by_year)),
            "ncaa_champions": str(ncaa_count),
            "editions": str(ed_count),
            "picks": str(pick_count),
            "conference_meta": str(conf_meta_count),
            "conference_ooc_meta": str(ooc_meta_count),
        }
        con.executemany("INSERT INTO meta(key, value) VALUES (?, ?)", list(meta.items()))
        con.commit()
        con.execute("PRAGMA journal_mode = DELETE")
        con.execute("VACUUM")
        con.close()

        tmp_path.chmod(0o644)
        tmp_path.replace(output_db)
        meta["bytes"] = str(output_db.stat().st_size)
        return meta
    finally:
        tmp_path.unlink(missing_ok=True)


def load_cbb_season_inputs(db_path: Path):
    """Load chronological D-I seasons and non-D-I observations from one archive snapshot."""
    from .archive_basketball import season_inputs
    with closing(_open_archive(db_path, "cbb")) as con:
        con.execute("BEGIN")
        return tuple(season_inputs(con))


def repair_cbb_archive(db_path: Path, *, model_db: Path) -> dict:
    """Backfill v3 tipoff, precision and court facts from the matching offline source."""
    from .archive_basketball import repair_fixtures
    with _edit_archive(db_path, "cbb") as con:
        repaired = repair_fixtures(con, model_db)
    return {**repaired, "bytes": db_path.stat().st_size}


def reconstruct_cbb_archive(db_path: Path) -> dict:
    """Recalculate every stored basketball checkpoint and signed game impact offline."""
    from .archive_basketball import rankings_before_corrections, replay_inputs, season_inputs, store_replay
    seasons = rankings = deltas = 0
    with _edit_archive(db_path, "cbb") as con:
        active = int(con.execute("SELECT value FROM meta WHERE key='current_season'").fetchone()[0])
        live = con.execute("SELECT cutoff_utc FROM checkpoints WHERE year=? AND code='LIVE'", (active,)).fetchone()
        window = _live_window(con, active, datetime.fromisoformat(live[0])) if live else None
        through = datetime.fromisoformat(con.execute("""
            SELECT max(cutoff_utc) FROM checkpoints WHERE year=? AND code LIKE 'W%'
        """, (active,)).fetchone()[0])
        impact_limit = con.execute("SELECT value FROM meta WHERE key='latest_fit_cutoff'").fetchone()
        issued_rankings = rankings_before_corrections(con)
        inputs = season_inputs(con, active=active, live_window=window)
        for model in replay_inputs(inputs, active=active, live_window=window, through=through):
            cutoff = impact_limit[0] if model["season"] == active and impact_limit else None
            nr, nd = store_replay(con, model, impact_cutoff=cutoff, issued_rankings=issued_rankings)
            rankings += nr
            deltas += nd
            seasons += 1
    return {"seasons": seasons, "updated_rankings": rankings, "updated_deltas": deltas}


def backfill_cfb_sources(db_path: Path) -> dict[str, int]:
    """Add inherited points for every stored football checkpoint without changing a ranking."""
    from .archive_football import backfill_cfb_rating_sources
    with _edit_archive(db_path, "cfb") as con:
        return backfill_cfb_rating_sources(con)


def update_cfb_archive(db_path: Path, *, snapshot_dir: Path | None = None,
                       games_json: Path | None = None, updated_at: str | None = None,
                       periods_by_game=None, full_replay=False) -> dict:
    """Grade new football results and advance fully played weeks in one offline transaction."""
    from .archive_carryover import Carryover
    from .archive_football import update_replay
    from .archive_football_appeal import refresh_appeal
    from .archive_weekly import active_season, archive_counts, finish_update, ingest_games, read_batch, snapshot_batch
    if (snapshot_dir is None) == (games_json is None):
        raise ValueError("Supply exactly one of snapshot_dir and games_json")
    with _edit_archive(db_path, "cfb") as con:
        year, as_of = active_season(con, updated_at)
        batch = snapshot_batch(con, snapshot_dir, year) if snapshot_dir is not None else read_batch(games_json, year)
        before = archive_counts(con)
        _, swaps = ingest_games(con, "cfb", year, batch, as_of)
        periods = {
            pid: tuple((away, home) for home, away in ends) if pid in swaps else ends
            for pid, ends in (periods_by_game or {}).items()
        }
        cache = Carryover(con, db_path, "cfb", year, full_replay)
        update_replay(con, year, as_of.isoformat(), cache)
        refresh_appeal(con, year, periods)
        result = finish_update(con, year, as_of, before)
    cache.save()
    return result


def _live_window(con, year, as_of):
    cutoff = con.execute("SELECT max(cutoff_utc) FROM checkpoints WHERE year=? AND code LIKE 'W%'", (year,)).fetchone()[0]
    official = datetime.fromisoformat(cutoff)
    if as_of <= official:
        raise ValueError("Daily edition must follow the last official Monday")
    return official, as_of


def update_cbb_archive(db_path: Path, *, games_json: Path, updated_at: str | None = None,
                       mode="monday", full_replay=False) -> dict:
    """Grade basketball results and publish a replaceable daily or a permanent weekly fit."""
    from .archive_basketball import replay_inputs, season_inputs, store_replay
    from .archive_carryover import Carryover
    from .archive_weekly import active_season, archive_counts, finish_update, ingest_games, read_batch
    from cbb.replay import _previous_monday
    from datetime import timedelta
    if mode not in ("monday", "daily"):
        raise ValueError("Unknown basketball update mode")
    with _edit_archive(db_path, "cbb") as con:
        year, as_of = active_season(con, updated_at)
        before = archive_counts(con)
        games = read_batch(games_json, year, basketball=True)
        resolutions, _ = ingest_games(con, "cbb", year, games, as_of)
        if any(g.get("source_game_id") for g in games):
            from .archive_net import record_game_sources
            record_game_sources(con, year, games)
        window = _live_window(con, year, as_of) if mode == "daily" else None
        through = _previous_monday(as_of + timedelta(microseconds=1))
        if mode == "monday":
            # Only numbered checkpoints and their rankings are permanent.
            old = con.execute("""SELECT c.checkpoint_id,count(r.school_id) FROM checkpoints c
                JOIN rankings r USING(checkpoint_id) WHERE year=? AND code='LIVE' GROUP BY c.checkpoint_id""",
                              (year,)).fetchone()
            if old:
                if through <= _live_window(con, year, as_of)[0]:
                    raise ValueError("No new Monday checkpoint is due to supersede LIVE")
                before["checkpoints"] -= 1
                before["rankings"] -= old[1]
        cache = Carryover(con, db_path, "cbb", year, full_replay)
        inputs = season_inputs(con, active=year, live_window=window, only_year=year if cache.state else None)
        for model in replay_inputs(inputs, active=year, live_window=window, through=through,
                                   seed=cache.state, seed_after=year - 1):
            if model["season"] == year - 1:
                cache.capture(model["seed"])
            if model["season"] == year:
                store_replay(con, model, as_of=as_of,
                             resolved_ids={r["provider_game_id"] for r in resolutions if "TBD" in r["previous"]})
                con.execute("DELETE FROM conference_year_meta WHERE year = ?", (year,))
                result = finish_update(con, year, as_of, before)
                if resolutions:
                    result["resolved_opponents"] = resolutions
                break
        else:
            raise ValueError(f"Missing active basketball season {year}")
    cache.save()
    return result


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    b_cfb = sub.add_parser("build-cfb", help="Build data/cfb-archive.sqlite3 from website/")
    b_cfb.add_argument("--site", type=Path, default=Path("website"))
    b_cfb.add_argument("--output", type=Path, default=Path("data/cfb-archive.sqlite3"))

    b_cbb = sub.add_parser("build-cbb", help="Build data/cbb-archive.sqlite3 from website/")
    b_cbb.add_argument("--site", type=Path, default=Path("website"))
    b_cbb.add_argument("--output", type=Path, default=Path("data/cbb-archive.sqlite3"))

    b_cbb.add_argument("--model-db", required=True, type=Path, help="Normalized offline CBBD games and teams used by the published model")

    r_cfb = sub.add_parser("reconstruct-cfb", help="Re-run CFB CORS v1.1.0 replay on data/cfb-archive.sqlite3")
    r_cfb.add_argument("--db", type=Path, default=Path("data/cfb-archive.sqlite3"))

    s_cfb = sub.add_parser("backfill-cfb-sources", help="Store inherited points beside every football ranking")
    s_cfb.add_argument("--db", required=True, type=Path)

    r_cbb = sub.add_parser("reconstruct-cbb", help="Replay all stored basketball checkpoints offline")
    r_cbb.add_argument("--db", required=True, type=Path)

    repair = sub.add_parser("repair-cbb", help="Restore missing v3 basketball fixture facts on a writable archive")
    repair.add_argument("--db", required=True, type=Path)
    repair.add_argument("--model-db", required=True, type=Path)

    football = sub.add_parser("update-cfb", help="Update the active football season from retained inputs")
    football.add_argument("--db", required=True, type=Path)
    football.add_argument("--updated-at", help="UTC-offset edition timestamp")
    source = football.add_mutually_exclusive_group(required=True)
    source.add_argument("--snapshot-dir", type=Path)
    source.add_argument("--games-json", type=Path)

    basketball = sub.add_parser("update-cbb", help="Update the active basketball season from a retained batch")
    basketball.add_argument("--db", required=True, type=Path)
    basketball.add_argument("--updated-at", help="UTC-offset edition timestamp")
    basketball.add_argument("--games-json", type=Path, required=True)
    basketball.add_argument("--mode", choices=("daily", "monday"), default="monday")
    for updater in (football, basketball):
        updater.add_argument("--full-replay", action="store_true", help="Ignore and rebuild saved season carryover")

    args = parser.parse_args()
    if args.command == "build-cfb":
        print(json.dumps(build_cfb_archive_from_site(args.site, args.output), indent=2))
    elif args.command == "build-cbb":
        print(json.dumps(build_cbb_archive_from_site(args.site, args.output, args.model_db), indent=2))
    elif args.command == "update-cfb":
        print(json.dumps(update_cfb_archive(args.db, snapshot_dir=args.snapshot_dir, games_json=args.games_json,
                                            updated_at=args.updated_at, full_replay=args.full_replay), indent=2))
    elif args.command == "update-cbb":
        print(json.dumps(update_cbb_archive(args.db, games_json=args.games_json, updated_at=args.updated_at,
                                            mode=args.mode, full_replay=args.full_replay), indent=2))
    elif args.command == "repair-cbb":
        print(json.dumps(repair_cbb_archive(args.db, model_db=args.model_db), indent=2))
    elif args.command == "reconstruct-cbb":
        print(json.dumps(reconstruct_cbb_archive(args.db), indent=2))
    elif args.command == "backfill-cfb-sources":
        print(json.dumps(backfill_cfb_sources(args.db), indent=2))
    elif args.command == "reconstruct-cfb":
        print(json.dumps(reconstruct_cfb_archive(args.db), indent=2))


if __name__ == "__main__":
    main()
