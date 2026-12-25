"""Tests for parallelized legacy/canonical sweep in scripts/verify_web_parity.py."""

from contextlib import closing, redirect_stdout
import gzip
import io
import multiprocessing
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest import mock
import zlib

from scripts import verify_web_parity
from web.schema import SCHEMA_VERSION, init_database

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "website"

_TEST_HOT_ROUTES = ("/", "/cfb", "/cfb/teams", "/cbb", "/excitement/grades")
_LEGACY_PATHS = (
    "/index.html",
    "/cfb/index.html",
    "/cfb/teams/index.html",
    "/cbb/index.html",
    "/excitement/grades.html",
    "/cfb/conferences/index.html",
    "/cfb/performance/index.html",
    "/cbb/teams/index.html",
)


def _normalize_output(text: str) -> str:
    body = re.sub(r"in \d+\.\d+s", "in <TIME>s", text)
    # Padding shrinks when a slow render gains a digit, so it is part of the timing.
    return re.sub(r" +\d+\.\d+ ms\s+\d+\.\d+ KB", " <MS> ms <KB> KB", body)


def _build_fixture_db(db_path: Path, *, inject_retired: str | None = None) -> None:
    pages = {
        "/": ("cfb", "", "<html><body><h1>SportsRank</h1><a href='/cfb'>CFB</a></body></html>"),
        "/cfb": ("cfb", "cfb", "<html><body><h1>CFB</h1><a href='/cfb/teams'>Teams</a></body></html>"),
        "/cfb/teams": ("cfb", "teams", "<html><body><h1>CFB Teams</h1></body></html>"),
        "/cbb": ("cbb", "cbb", "<html><body><h1>CBB</h1></body></html>"),
        "/excitement/grades": ("", "excitement", "<html><body><h1>Grades</h1></body></html>"),
        "/cfb/conferences": ("cfb", "conferences", "<html><body><h1>Conferences</h1></body></html>"),
        "/cfb/performance": ("cfb", "performance", "<html><body><h1>Performance</h1></body></html>"),
        "/cbb/teams": ("cbb", "teams", "<html><body><h1>CBB Teams</h1></body></html>"),
    }
    if inject_retired is not None:
        sport, nav, _ = pages[inject_retired]
        pages[inject_retired] = (
            sport,
            nav,
            '<html><body><a href="/cfb/2025.html">Retired</a><a href="/api/v1/test">API</a></body></html>',
        )

    with closing(sqlite3.connect(db_path)) as db, db:
        init_database(db)
        db.executemany(
            "INSERT INTO meta VALUES (?, ?)",
            [("schema_version", SCHEMA_VERSION), ("release_id", "test-parity")],
        )
        db.executemany(
            "INSERT INTO sports(sport_id, slug, name, classification, current_season) VALUES (?, ?, ?, ?, ?)",
            [
                (1, "cfb", "College football", "FBS", 2026),
                (2, "cbb", "Men’s college basketball", "Division I", 2027),
            ],
        )
        db.executemany(
            "INSERT INTO seasons(season_id, sport_id, year, label, is_ranked, is_final, latest_checkpoint) "
            "VALUES (?, ?, ?, ?, 1, 0, ?)",
            [
                (1, 1, 2026, "2026", "PRESEASON"),
                (2, 2, 2027, "2026–27", "W0"),
            ],
        )
        for path, (sport, nav, body) in pages.items():
            db.execute(
                "INSERT INTO pages(canonical_path, sport_slug, active_nav, is_final, html_zlib) VALUES (?, ?, ?, 0, ?)",
                (path, sport, nav, zlib.compress(body.encode("utf-8"))),
            )


def _write_manifest(path: Path, entries: tuple[str, ...] | list[str]) -> None:
    with gzip.open(path, "wt", encoding="utf-8") as stream:
        stream.write("\n".join(entries) + "\n")


@unittest.skipUnless("fork" in multiprocessing.get_all_start_methods(), "Parallel parity sweep uses POSIX fork")
class VerifyWebParityParallelTests(unittest.TestCase):
    def _compare(self, db_path: Path, manifest_path: Path):
        outputs = {}
        codes = {}
        with mock.patch.object(verify_web_parity, "HOT_ROUTES", _TEST_HOT_ROUTES):
            for workers in (1, 2):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    codes[workers] = verify_web_parity.verify(
                        None, db_path, ASSETS, manifest=manifest_path, workers=workers
                    )
                outputs[workers] = buf.getvalue()
        self.assertEqual(codes[1], codes[2])
        self.assertEqual(_normalize_output(outputs[1]), _normalize_output(outputs[2]))
        return codes[1], outputs[1]

    def test_sweep_visits_every_destination_one_season_at_a_time(self):
        paths = ["/", "/cfb", "/cfb/teams/alabama/2024", "/cfb/teams/alabama/2025", "/cfb/teams/auburn/2024",
                 "/cfb/teams/auburn/2025", "/cfb/conferences/matchups/2024/acc--sec", "/cbb/teams/duke/2024"]
        ordered = verify_web_parity._by_season(paths)
        self.assertCountEqual(ordered, paths)
        self.assertEqual(ordered, [
            "/", "/cbb/teams/duke/2024", "/cfb",
            "/cfb/conferences/matchups/2024/acc--sec", "/cfb/teams/alabama/2024", "/cfb/teams/auburn/2024",
            "/cfb/teams/alabama/2025", "/cfb/teams/auburn/2025"])

    def test_parallel_matches_single_process_on_passing_fixture(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "web.sqlite3"
            manifest = root / "manifest.txt.gz"
            _build_fixture_db(db_path)
            _write_manifest(manifest, _LEGACY_PATHS)
            code, output = self._compare(db_path, manifest)
            self.assertEqual(code, 0)
            self.assertIn("Redirect failures: 0 | Destination failures: 0 | Retired HTML/API/download links: 0", output)

    def test_parallel_matches_single_process_on_redirect_destination_and_retired_failures(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "web.sqlite3"
            manifest = root / "manifest.txt.gz"
            _build_fixture_db(db_path, inject_retired="/cbb/teams")
            _write_manifest(
                manifest,
                list(_LEGACY_PATHS) + [
                    "/missing-legacy-redirect.html",
                    "/cfb/teams/missing-program/index.html",
                ],
            )
            code, output = self._compare(db_path, manifest)
            self.assertEqual(code, 1)
            self.assertIn("Redirect failures: 1 | Destination failures: 1 | Retired HTML/API/download links: 1", output)
            self.assertIn("/missing-legacy-redirect.html -> expected 301, got 404", output)
            self.assertIn("/cfb/teams/missing-program -> final status 404", output)
            self.assertIn("Pages linking to retired URLs: ['/cbb/teams']", output)

    def test_workers_zero_and_no_fork_fallback_and_cli(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "web.sqlite3"
            manifest = root / "manifest.txt.gz"
            _build_fixture_db(db_path)
            _write_manifest(manifest, _LEGACY_PATHS)

            with mock.patch.object(verify_web_parity, "HOT_ROUTES", _TEST_HOT_ROUTES):
                with mock.patch.object(multiprocessing, "get_all_start_methods", return_value=["spawn"]):
                    buf = io.StringIO()
                    with redirect_stdout(buf):
                        code = verify_web_parity.verify(None, db_path, ASSETS, manifest=manifest, workers=2)
                    self.assertEqual(code, 0)

                for flag, cpu_count in (("2", None), ("0", 64)):
                    buf = io.StringIO()
                    argv = [
                        "verify_web_parity.py",
                        "--db", str(db_path),
                        "--assets", str(ASSETS),
                        "--manifest", str(manifest),
                        "--workers", flag,
                    ]
                    if cpu_count is None:
                        with mock.patch("sys.argv", argv), redirect_stdout(buf):
                            with self.assertRaises(SystemExit) as cm:
                                verify_web_parity.main()
                    else:
                        real_executor = verify_web_parity.ProcessPoolExecutor
                        with (
                            mock.patch.object(verify_web_parity.os, "cpu_count", return_value=cpu_count),
                            mock.patch.object(
                                verify_web_parity, "ProcessPoolExecutor", wraps=real_executor
                            ) as exec_spy,
                            mock.patch("sys.argv", argv),
                            redirect_stdout(buf),
                        ):
                            with self.assertRaises(SystemExit) as cm:
                                verify_web_parity.main()
                        self.assertEqual(exec_spy.call_args.kwargs["max_workers"], len(_LEGACY_PATHS))
                    self.assertEqual(cm.exception.code, 0, buf.getvalue())
