"""Shared SQLite fixture builders and stdlib-only import guard for front-page and shell tests."""

from __future__ import annotations

from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from web.schema import init_database

ROOT = Path(__file__).resolve().parents[1]


def make_db() -> sqlite3.Connection:
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    init_database(con)
    return con


def seed_season(
    con: sqlite3.Connection,
    sport_id: int,
    year: int,
    label: str,
    updated_at: str,
    *,
    is_final: int = 0,
    has_excitement: int = 1,
) -> int:
    return int(con.execute(
        "INSERT INTO seasons(sport_id, year, label, is_ranked, is_final, updated_at, "
        "latest_checkpoint, has_excitement, model_version) "
        "VALUES (?, ?, ?, 1, ?, ?, '', ?, 'cors-v1')",
        (sport_id, year, label, is_final, updated_at, has_excitement),
    ).lastrowid)


def seed_sport(
    con: sqlite3.Connection,
    slug: str,
    year: int,
    updated_at: str,
    *,
    is_final: int = 0,
    has_excitement: int = 1,
) -> tuple[int, int]:
    if slug == "cfb":
        name, classification, label = "College football", "FBS", str(year)
    else:
        name, classification, label = "Men’s college basketball", "Division I", f"{year - 1}–{str(year)[-2:]}"
    sport_id = int(con.execute(
        "INSERT INTO sports(slug, name, classification, current_season, updated_at, model_version) "
        "VALUES (?, ?, ?, ?, ?, 'cors-v1')",
        (slug, name, classification, year, updated_at),
    ).lastrowid)
    season_id = seed_season(
        con, sport_id, year, label, updated_at, is_final=is_final, has_excitement=has_excitement,
    )
    return sport_id, season_id


def seed_checkpoint(
    con: sqlite3.Connection,
    sport_id: int,
    season_id: int,
    code: str,
    label: str,
    sort_order: int,
    teams: list[tuple[str, int, str]] | list[tuple[str, int, str, str]],
    *,
    cutoff_utc: str = "",
    updated_at: str | None = None,
    rating_num: float | None = None,
    default_record: str = "8–2",
) -> tuple[int, dict[str, int]]:
    cp_updated = cutoff_utc if updated_at is None else updated_at
    cp_id = int(con.execute(
        "INSERT INTO checkpoints(season_id, code, label, sort_order, cutoff_utc, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (season_id, code, label, sort_order, cutoff_utc, cp_updated),
    ).lastrowid)
    con.execute("UPDATE seasons SET latest_checkpoint = ? WHERE season_id = ?", (code, season_id))
    pids: dict[str, int] = {}
    for entry in teams:
        if len(entry) == 4:
            school, rank, rating, record = entry
        else:
            school, rank, rating = entry
            record = default_record
        slug = re.sub(r"[^a-z0-9]+", "-", school.lower()).strip("-") or "team"
        con.execute(
            "INSERT OR IGNORE INTO programs(sport_id, slug, canonical_name) VALUES (?, ?, ?)",
            (sport_id, slug, school),
        )
        (pid,) = con.execute(
            "SELECT program_id FROM programs WHERE sport_id = ? AND canonical_name = ?",
            (sport_id, school),
        ).fetchone()
        pids[school] = int(pid)
        stored_num = float(rating) if rating_num is None else rating_num
        con.execute(
            "INSERT INTO rankings(checkpoint_id, program_id, rank, rating, rating_num, record_text, conference) "
            "VALUES (?, ?, ?, ?, ?, ?, 'Conf')",
            (cp_id, pid, rank, rating, stored_num, record),
        )
    return cp_id, pids


def seed_game(
    con: sqlite3.Connection,
    season_id: int,
    week: int,
    home_school: str,
    away_school: str,
    **fields: object,
) -> int:
    columns = ["season_id", "week", "home_school", "away_school", *fields.keys()]
    values = [season_id, week, home_school, away_school, *fields.values()]
    placeholders = ", ".join("?" for _ in columns)
    return int(con.execute(
        f"INSERT INTO games({', '.join(columns)}) VALUES ({placeholders})",
        values,
    ).lastrowid)


def assert_web_stdlib_imports(test: unittest.TestCase, code: str) -> None:
    """Verify web/ imports under stdlib-only Python (-I -S) with site-packages genuinely blocked."""
    repo_web = ROOT / "web"
    with tempfile.TemporaryDirectory() as tmp:
        shutil.copytree(repo_web, Path(tmp) / "web", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        preamble = (
            "import importlib.util, sys\n"
            "assert importlib.util.find_spec('lxml') is None, f'site-packages leaked: {sys.path}'\n"
            "try:\n"
            "    import lxml\n"
            "except ModuleNotFoundError:\n"
            "    pass\n"
            "else:\n"
            "    raise AssertionError('lxml imported despite -I -S')\n"
            "sys.path.insert(0, sys.argv[1])\n"
        )
        result = subprocess.run(
            [sys.executable, "-I", "-S", "-c", preamble + code, tmp],
            cwd=tmp,
            capture_output=True,
            text=True,
            check=False,
        )
        test.assertEqual(result.returncode, 0, result.stderr)
