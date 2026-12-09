"""Offline tests for the fast data-only release verification gate."""

from contextlib import closing, redirect_stderr, redirect_stdout
import gzip
import hashlib
import io
import json
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest import mock
import zlib

from scripts import verify_data_release as vdr
from web.archive import ARCHIVE_DDL, ARCHIVE_SCHEMA_VERSION
from web.export_db import export_from_archives

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "website"


def _seed_cfb_archive(path: Path) -> None:
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(ARCHIVE_DDL)
        db.executemany(
            "INSERT INTO meta VALUES (?, ?)",
            (
                ("schema_version", ARCHIVE_SCHEMA_VERSION),
                ("sport_slug", "cfb"),
                ("current_season", "2026"),
                ("updated_at", "2026-11-22T17:00:00Z"),
                ("built_at_utc", "2026-11-22T17:00:00Z"),
            ),
        )
        db.executemany("INSERT INTO conferences VALUES (?, ?)", [(0, ""), (1, "SEC"), (2, "Big Ten")])
        db.executemany(
            "INSERT INTO schools VALUES (?, ?, ?, ?)",
            [(1, "Alabama", "alabama", None), (2, "Auburn", "auburn", None), (3, "Ohio State", "ohio-state", None)],
        )
        db.executemany(
            "INSERT INTO seasons(year, label, is_ranked, is_final, updated_at, latest_checkpoint, has_excitement) "
            "VALUES (?, ?, 1, ?, ?, ?, 1)",
            [
                (2025, "2025", 1, "2026-01-21T00:00:00Z", "FINAL"),
                (2026, "2026", 0, "2026-11-22T17:00:00Z", "W1"),
            ],
        )
        db.executemany(
            "INSERT INTO checkpoints(checkpoint_id, year, code, label, sort_order, cutoff_utc) VALUES (?, ?, ?, ?, ?, ?)",
            [
                (1, 2025, "PRESEASON", "Preseason", -1, ""),
                (2, 2025, "W1", "Week 1", 1, ""),
                (3, 2025, "FINAL", "Final", 9999, ""),
                (4, 2026, "PRESEASON", "Preseason", -1, ""),
                (5, 2026, "W1", "Week 1", 1, ""),
            ],
        )
        for cp_id in range(1, 6):
            db.executemany(
                "INSERT INTO rankings VALUES (?, ?, ?, ?, ?, ?, 0, 0)",
                [
                    (cp_id, 1, 1, 2150, "1-0", 1),
                    (cp_id, 3, 2, 2050, "1-0", 2),
                    (cp_id, 2, 3, 1800, "0-1", 1),
                ],
            )
        db.executemany(
            "INSERT INTO games(year, week, home_school_id, away_school_id, home_score, away_score, "
            "home_handicap, neutral_site, start_utc, home_division, away_division, provider_game_id, "
            "bev, bev_basis, aev, aev_tier, aev_estimated, aev_evidence, excitement_anchor, excitement_source_game) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, 'fbs', 'fbs', ?, ?, 'b', ?, ?, ?, ?, ?, ?)",
            [
                (2025, 1, 1, 2, 28, 14, -750, "2025-09-06T19:00", "202501", 650, 600000, "quarter", 1, "q", "game-202501", "202501"),
                (2026, 1, 1, 3, 24, 21, -350, "2026-09-05T19:00", "202601", 710, 680000, "quarter", 1, "q", "game-202601", "202601"),
                (2026, 2, 2, 1, None, None, 450, "2026-11-28T19:00", "202602", 620, None, "", 0, "", "game-202602", "202602"),
            ],
        )
        summary = {
            "game_count": 1,
            "straight_up_wins": 1,
            "straight_up_losses": 0,
            "straight_up_ties": 0,
            "covers": 1,
            "no_covers": 0,
            "pushes": 0,
            "mae": 3.5,
            "rmse": 3.5,
            "market_games": 0,
        }
        report = {
            "summary": summary,
            "weekly": [{
                "week": 1, "game_count": 1, "straight_up_wins": 1, "straight_up_losses": 0,
                "covers": 1, "no_covers": 0, "mae": 3.5, "rmse": 3.5,
                "market_wins": 0, "market_losses": 0, "market_ats_percentage": None,
            }],
            "games": [{
                "week": 1, "away": "Auburn", "home": "Alabama", "home_handicap": "-7.50",
                "away_score": 14, "home_score": 28, "straight_up": "Win",
            }],
            "upcoming": [],
        }
        for yr in (2025, 2026):
            db.execute(
                "INSERT INTO performance_seasons VALUES (?, ?, ?)",
                (yr, json.dumps(summary), zlib.compress(json.dumps(report).encode())),
            )
        leader = [{
            "sport": "cfb", "year": 2025, "away": "Auburn", "home": "Alabama", "when": "Week 1",
            "bev": "65.0", "bev_basis": "Pregame baseline", "aev": "60.0", "aev_basis": "Quarter scores",
            "final": "14–28", "anchor": "game-202501",
        }]
        for metric in ("BEV", "AEV"):
            db.execute("INSERT INTO excitement_leaders VALUES (?, ?, ?)", (metric, 1, json.dumps(leader)))
        sheet = b"CORS CFB historical source\n"
        db.execute(
            "INSERT INTO provenance_blobs VALUES (?, ?, 1, 'text/plain; charset=utf-8', ?)",
            ("/cfb/years/history/CORS_NC_FBS_CFB.source.txt", hashlib.sha256(sheet).hexdigest(), zlib.compress(sheet)),
        )


def _seed_cbb_archive(path: Path) -> None:
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(ARCHIVE_DDL)
        db.executemany(
            "INSERT INTO meta VALUES (?, ?)",
            (
                ("schema_version", ARCHIVE_SCHEMA_VERSION),
                ("sport_slug", "cbb"),
                ("current_season", "2027"),
                ("updated_at", "2026-11-25T11:00:00Z"),
                ("built_at_utc", "2026-11-25T11:00:00Z"),
            ),
        )
        db.executemany("INSERT INTO conferences VALUES (?, ?)", [(0, ""), (1, "ACC")])
        db.executemany(
            "INSERT INTO schools VALUES (?, ?, ?, ?)",
            [(1, "Duke", "72", 72), (2, "North Carolina", "200", 200)],
        )
        db.executemany(
            "INSERT INTO seasons(year, label, is_ranked, is_final, updated_at, latest_checkpoint, has_excitement) "
            "VALUES (?, ?, 1, ?, ?, ?, 1)",
            [
                (2025, "2024–25", 1, "2025-04-08T00:00:00Z", "FINAL"),
                (2027, "2026–27", 0, "2026-11-25T11:00:00Z", "W1"),
            ],
        )
        db.executemany(
            "INSERT INTO checkpoints(checkpoint_id, year, code, label, sort_order, cutoff_utc) VALUES (?, ?, ?, ?, ?, ?)",
            [
                (1, 2025, "W0", "Week 0", 0, "2024-11-04T11:00:00Z"),
                (2, 2025, "FINAL", "Final", 9999, "2025-04-08T00:00:00Z"),
                (3, 2027, "W0", "Week 0", 0, "2026-11-02T11:00:00Z"),
                (4, 2027, "W1", "Week 1", 1, "2026-11-09T11:00:00Z"),
            ],
        )
        for cp_id in range(1, 5):
            db.executemany(
                "INSERT INTO rankings VALUES (?, ?, ?, ?, ?, 1, 0, 0)",
                [
                    (cp_id, 1, 1, 1850, "1–0"),
                    (cp_id, 2, 2, 1720, "0–1"),
                ],
            )
        db.executemany(
            "INSERT INTO games(year, week, home_school_id, away_school_id, home_score, away_score, "
            "home_handicap, neutral_site, start_utc, home_division, away_division, provider_game_id, "
            "bev, bev_basis, aev, aev_tier, aev_estimated, aev_evidence, excitement_anchor, excitement_source_game) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, 'd1', 'd1', ?, ?, 'b', ?, ?, ?, ?, ?, ?)",
            [
                (2025, 1, 1, 2, 78, 72, -450, "2025-02-01T23:00", "202599", 750, 720000, "quarter", 1, "q", "game-202599", "202599"),
                (2027, 1, 1, 2, 80, 70, -550, "2026-11-10T23:00", "202701", 680, 640000, "quarter", 1, "q", "game-202701", "202701"),
                (2027, 1, 2, 1, None, None, 250, "2026-11-28T23:00", "202702", 720, None, "", 0, "", "game-202702", "202702"),
            ],
        )
        summary = {"games": 1, "wins": 1, "losses": 0, "pick_ems": 0, "covers": 1, "no_covers": 0, "pushes": 0, "mae": 4.0, "rmse": 4.0}
        for yr in (2025, 2027):
            db.execute("INSERT INTO performance_seasons VALUES (?, ?, ?)", (yr, json.dumps(summary), b""))
        leader = [{
            "sport": "cbb", "year": 2025, "away": "North Carolina", "home": "Duke", "when": "Feb 01",
            "bev": "75.0", "bev_basis": "Pregame baseline", "aev": "72.0", "aev_basis": "Quarter scores",
            "final": "72–78", "anchor": "game-202599",
        }]
        for metric in ("BEV", "AEV"):
            db.execute("INSERT INTO excitement_leaders VALUES (?, ?, ?)", (metric, 1, json.dumps(leader)))


class VerifyDataReleaseTests(unittest.TestCase):
    candidate = "candidate-" + ("a" * 64)

    def _build_fixture(self, *, release_id: str | None = None, with_manifest: bool = True):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        data = root / "data"
        data.mkdir()
        _seed_cfb_archive(data / "cfb-archive.sqlite3")
        _seed_cbb_archive(data / "cbb-archive.sqlite3")
        db_path = root / "sportsrank.sqlite3"
        export_from_archives(data, ASSETS, db_path, release_id=release_id)
        manifest = None
        if with_manifest:
            manifest = root / "legacy_html_paths.txt.gz"
            paths = [
                "/index.html",
                "/cfb/index.html",
                "/cfb/teams/alabama/index.html",
                "/cfb/years/2026/2026_CFB.html",
                "/cfb/conferences/sec/2026.html",
                "/excitement/grades.html",
                "/cbb/index.html",
                "/cbb/seasons/2027/index.html",
                "/cbb/teams/72/index.html",
                "/cbb/conferences/acc/2027.html",
            ]
            with gzip.open(manifest, "wt", encoding="utf-8") as stream:
                stream.write("\n".join(paths) + "\n")
        return root, data, db_path, manifest

    def _run_verify(self, db_path, data, manifest, expected_release_id=None, *, baseline_data=None):
        out = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = vdr.verify_data_release(
                db_path, data, ASSETS, manifest=manifest, expected_release_id=expected_release_id,
                baseline_data=baseline_data,
            )
        return code, out.getvalue() + err.getvalue()

    def test_valid_release_passes_with_candidate_and_dev_ids_and_shell_gate_excludes_browser_tools(self):
        _, data, db_path, manifest = self._build_fixture(release_id=self.candidate)
        code, output = self._run_verify(db_path, data, manifest, expected_release_id=self.candidate)
        self.assertEqual(code, 0, output)
        self.assertIn("0 failures", output)

        # Timestamp release ID works when --expected-release-id is omitted.
        _, data2, db2, manifest2 = self._build_fixture(release_id="20261201T120000Z")
        out = io.StringIO()
        with redirect_stdout(out):
            with self.assertRaises(SystemExit) as cm:
                vdr.main(["--db", str(db2), "--data", str(data2), "--assets", str(ASSETS),
                          "--manifest", str(manifest2)])
        self.assertEqual(cm.exception.code, 0, out.getvalue())

        gate = (ROOT / "scripts/verify_data_release.sh").read_text()
        self.assertIn("verify_data_release.py", gate)
        self.assertNotIn("npm", gate)
        self.assertNotIn("chromium", gate.lower())

    def test_missing_or_empty_manifest_fails_closed(self):
        root, data, db_path, manifest = self._build_fixture(release_id=self.candidate)
        code_none, out_none = self._run_verify(db_path, data, None, expected_release_id=self.candidate)
        self.assertEqual(code_none, 1)
        self.assertIn("legacy redirect manifest", out_none)

        missing = root / "missing.txt.gz"
        out_cli = io.StringIO()
        with redirect_stdout(out_cli):
            with self.assertRaises(SystemExit) as cm:
                vdr.main(["--db", str(db_path), "--data", str(data), "--assets", str(ASSETS),
                          "--manifest", str(missing), "--expected-release-id", self.candidate])
        self.assertEqual(cm.exception.code, 1)
        self.assertIn("legacy redirect manifest", out_cli.getvalue())

        empty_manifest = root / "empty.txt.gz"
        with gzip.open(empty_manifest, "wt", encoding="utf-8") as stream:
            stream.write("\n")
        code_empty, out_empty = self._run_verify(db_path, data, empty_manifest, expected_release_id=self.candidate)
        self.assertEqual(code_empty, 1)
        self.assertIn("legacy redirect manifest empty", out_empty)

        corrupt_manifest = root / "corrupt.txt.gz"
        corrupt_manifest.write_bytes(b"not-gzip")
        code_corrupt, out_corrupt = self._run_verify(db_path, data, corrupt_manifest, expected_release_id=self.candidate)
        self.assertEqual(code_corrupt, 1)
        self.assertIn("legacy redirect manifest unreadable", out_corrupt)

    def test_corrupt_sqlite_database_fails(self):
        _, data, db_path, manifest = self._build_fixture(release_id=self.candidate)
        db_path.write_bytes(b"not a valid sqlite database")
        code, _ = self._run_verify(db_path, data, manifest, expected_release_id=self.candidate)
        self.assertEqual(code, 1)

    def test_wrong_or_invalid_release_id_fails(self):
        _, data, db_path, manifest = self._build_fixture(release_id=self.candidate)
        code, output = self._run_verify(db_path, data, manifest, expected_release_id="candidate-" + ("b" * 64))
        self.assertEqual(code, 1)
        self.assertIn("release_id", output)

        _, data2, db2, manifest2 = self._build_fixture(release_id="not-a-valid-release")
        code2, output2 = self._run_verify(db2, data2, manifest2)
        self.assertEqual(code2, 1)
        self.assertIn("release_id", output2)

    def test_missing_or_500_active_route_fails(self):
        _, data, db_path, manifest = self._build_fixture(release_id=self.candidate)
        real_create = vdr.create_app

        def broken_app(db, assets, *, immutable=False):
            inner = real_create(db, assets, immutable=immutable)

            def wrapper(environ, start_response):
                if environ.get("PATH_INFO") == "/cfb/2026":
                    raise RuntimeError("boom")
                return inner(environ, start_response)

            wrapper.close = inner.close
            return wrapper

        with mock.patch.object(vdr, "create_app", side_effect=broken_app):
            code, output = self._run_verify(db_path, data, manifest, expected_release_id=self.candidate)
        self.assertEqual(code, 1)
        self.assertIn("/cfb/2026 returned 500", output)

    def test_retired_html_link_fails(self):
        _, data, db_path, manifest = self._build_fixture(release_id=self.candidate)
        real_create = vdr.create_app

        def leaky_app(db, assets, *, immutable=False):
            inner = real_create(db, assets, immutable=immutable)

            def wrapper(environ, start_response):
                if environ.get("PATH_INFO") == "/cfb":
                    start_response("200 OK", [("Content-Type", "text/html; charset=utf-8")])
                    return [b'<html><body><a href="/cfb/2025.html">Retired</a></body></html>']
                return inner(environ, start_response)

            wrapper.close = inner.close
            return wrapper

        with mock.patch.object(vdr, "create_app", side_effect=leaky_app):
            code, output = self._run_verify(db_path, data, manifest, expected_release_id=self.candidate)
        self.assertEqual(code, 1)
        self.assertIn("retired", output)

    def test_exposed_private_json_fails(self):
        _, data, db_path, manifest = self._build_fixture(release_id=self.candidate)
        real_create = vdr.create_app

        def exposed_app(db, assets, *, immutable=False):
            inner = real_create(db, assets, immutable=immutable)

            def wrapper(environ, start_response):
                if environ.get("PATH_INFO") == "/historical-correction.json":
                    start_response("200 OK", [("Content-Type", "application/json")])
                    return [b"{}"]
                return inner(environ, start_response)

            wrapper.close = inner.close
            return wrapper

        with mock.patch.object(vdr, "create_app", side_effect=exposed_app):
            code, output = self._run_verify(db_path, data, manifest, expected_release_id=self.candidate)
        self.assertEqual(code, 1)
        self.assertIn("blocked path /historical-correction.json returned 200", output)

    def test_broken_legacy_redirect_fails(self):
        _, data, db_path, manifest = self._build_fixture(release_id=self.candidate)
        with gzip.open(manifest, "wt", encoding="utf-8") as stream:
            stream.write("/index.html\n/cfb/does-not-exist.html\n")
        code, output = self._run_verify(db_path, data, manifest, expected_release_id=self.candidate)
        self.assertEqual(code, 1)
        self.assertIn("/cfb/does-not-exist.html returned 404", output)

    def test_archive_count_mismatch_and_card_preview_and_bad_scores_fail(self):
        _, data, db_path, manifest = self._build_fixture(release_id=self.candidate)
        with closing(sqlite3.connect(db_path)) as db, db:
            db.execute("DELETE FROM games WHERE archive_game_id = 2")
        code, output = self._run_verify(db_path, data, manifest, expected_release_id=self.candidate)
        self.assertEqual(code, 1)
        self.assertIn("games count mismatch", output)

        _, data2, db2, manifest2 = self._build_fixture(release_id=self.candidate)
        with closing(sqlite3.connect(db2)) as db, db:
            db.execute("DELETE FROM card_preview_scores")
        code2, output2 = self._run_verify(db2, data2, manifest2, expected_release_id=self.candidate)
        self.assertEqual(code2, 1)
        self.assertIn("card_preview_scores", output2)

        _, data3, db3, manifest3 = self._build_fixture(release_id=self.candidate)
        with closing(sqlite3.connect(data3 / "cfb-archive.sqlite3")) as db, db:
            db.execute("UPDATE games SET away_score = NULL WHERE game_id = 1")
        code3, output3 = self._run_verify(db3, data3, manifest3, expected_release_id=self.candidate)
        self.assertEqual(code3, 1)
        self.assertIn("half-null scores", output3)

    def test_serving_game_score_corruption_and_archive_mismatch_fail(self):
        cases = (
            (
                "UPDATE games SET home_score = -999 WHERE archive_game_id = 1",
                (
                    "serving DB has 1 games with invalid negative/non-integer scores",
                    "serving DB game scores differ from archive",
                ),
            ),
            (
                "UPDATE games SET home_score = home_score + 1 WHERE archive_game_id = 1",
                ("serving DB game scores differ from archive",),
            ),
            (
                "UPDATE games SET away_score = NULL WHERE archive_game_id = 1",
                (
                    "serving DB has 1 games with half-null scores",
                    "serving DB game scores differ from archive",
                ),
            ),
        )
        for statement, expected_messages in cases:
            with self.subTest(statement=statement):
                _, data, db_path, manifest = self._build_fixture(release_id=self.candidate)
                with closing(sqlite3.connect(db_path)) as db, db:
                    db.execute(statement)
                code, output = self._run_verify(db_path, data, manifest, expected_release_id=self.candidate)
                self.assertEqual(code, 1, output)
                for message in expected_messages:
                    self.assertIn(message, output)

    def test_early_excitement_game_score_mismatch_fails(self):
        _, data, db_path, manifest = self._build_fixture(release_id=self.candidate)
        with closing(sqlite3.connect(data / "cfb-archive.sqlite3")) as db, db:
            db.execute(
                "INSERT INTO seasons(year, label, is_ranked, is_final, updated_at, latest_checkpoint, has_excitement) "
                "VALUES (1999, '1999', 0, 1, '1999-12-01T00:00:00Z', '', 1)"
            )
            db.execute(
                "INSERT INTO early_excitement_games("
                "year, week, game_date, away_school, home_school, away_score, home_score, "
                "bev, bev_basis, aev, aev_evidence, anchor, source_game, neutral_site, home_handicap"
                ") VALUES (1999, 1, '1999-09-04', 'Auburn', 'Alabama', 17, 24, "
                "68.5, 'b', 64.0, 'q', 'game-199901', '199901', 0, -550)"
            )
        export_from_archives(data, ASSETS, db_path, release_id=self.candidate)
        code_ok, out_ok = self._run_verify(db_path, data, manifest, expected_release_id=self.candidate)
        self.assertEqual(code_ok, 0, out_ok)

        with closing(sqlite3.connect(db_path)) as db, db:
            db.execute("UPDATE games SET home_score = home_score + 1 WHERE archive_game_id IS NULL")
        code_bad, out_bad = self._run_verify(db_path, data, manifest, expected_release_id=self.candidate)
        self.assertEqual(code_bad, 1, out_bad)
        self.assertIn("cfb serving DB early excitement game scores differ from archive", out_bad)

    def test_reexported_history_changes_fail_against_pinned_baseline(self):
        root, data, db_path, manifest = self._build_fixture(release_id=self.candidate)
        archive = data / "cfb-archive.sqlite3"
        baseline = root / "baseline"
        baseline.mkdir()
        shutil.copyfile(archive, baseline / archive.name)

        with closing(sqlite3.connect(archive)) as db, db:
            db.execute("UPDATE games SET home_score = home_score + 1 WHERE year = 2026")
        export_from_archives(data, ASSETS, db_path, release_id=self.candidate)
        code, output = self._run_verify(db_path, data, manifest, self.candidate, baseline_data=baseline)
        self.assertEqual(code, 0, output)

        active_only = root / "active.sqlite3"
        shutil.copyfile(archive, active_only)
        for table, edit in (
            ("games", "UPDATE games SET home_score = home_score + 1 WHERE year = 2025"),
            ("rankings", "UPDATE rankings SET rating = rating + 37 WHERE checkpoint_id = 3 AND school_id = 1"),
        ):
            with self.subTest(table=table):
                shutil.copyfile(active_only, archive)
                with closing(sqlite3.connect(archive)) as db, db:
                    db.execute(edit)
                export_from_archives(data, ASSETS, db_path, release_id=self.candidate)
                code, output = self._run_verify(db_path, data, manifest, self.candidate, baseline_data=baseline)
                self.assertEqual(code, 1, output)
                self.assertIn(f"cfb historical {table} differ", output)

    def test_explicit_baseline_requires_a_separate_archive(self):
        root, data, db_path, manifest = self._build_fixture(release_id=self.candidate)
        empty = root / "baseline"
        empty.mkdir()
        for baseline, failure in ((empty, "at least one sport archive"), (data, "separate from the candidate")):
            with self.subTest(baseline=baseline):
                code, output = self._run_verify(db_path, data, manifest, self.candidate, baseline_data=baseline)
                self.assertEqual(code, 1, output)
                self.assertIn(failure, output)

    def test_stratified_manifest_sample_bounds_and_covers_all_buckets(self):
        sample = vdr._stratified_manifest_sample(
            ["/index.html"]
            + [f"/cfb/teams/team-{i}/index.html" for i in range(100)]
            + [f"/cbb/teams/{i}/index.html" for i in range(100)]
        )
        self.assertLessEqual(len(sample), 30)
        self.assertIn("/index.html", sample)
        self.assertTrue(any(p.startswith("/cfb/teams/") for p in sample))
        self.assertTrue(any(p.startswith("/cbb/teams/") for p in sample))

    def test_cbb_conference_year_meta_baseline_allows_open_deletion_and_blocks_historical_edit(self):
        root, data, db_path, manifest = self._build_fixture(release_id=self.candidate)
        archive = data / "cbb-archive.sqlite3"
        meta_2025 = zlib.compress(json.dumps({
            "cm": [["acc", 1, "1–0", "—", None, "—", None, "", ""]],
            "ooc": [],
        }).encode("utf-8"))
        meta_2027 = zlib.compress(json.dumps({
            "cm": [["acc", 1, "0–0", "—", None, "—", None, "9.0–9.0", "15.0–15.0"]],
            "ooc": [],
        }).encode("utf-8"))
        with closing(sqlite3.connect(archive)) as db, db:
            db.executemany(
                "INSERT INTO conference_year_meta(year, data_zlib) VALUES (?, ?)",
                [(2025, meta_2025), (2027, meta_2027)],
            )
        baseline = root / "baseline"
        baseline.mkdir()
        shutil.copyfile(archive, baseline / archive.name)

        with closing(sqlite3.connect(archive)) as db, db:
            db.execute("DELETE FROM conference_year_meta WHERE year = 2027")
        export_from_archives(data, ASSETS, db_path, release_id=self.candidate)
        code, output = self._run_verify(db_path, data, manifest, self.candidate, baseline_data=baseline)
        self.assertEqual(code, 0, output)

        altered_2025 = zlib.compress(json.dumps({
            "cm": [["acc", 1, "2–0", "—", None, "—", None, "", ""]],
            "ooc": [],
        }).encode("utf-8"))
        with closing(sqlite3.connect(archive)) as db, db:
            db.execute("UPDATE conference_year_meta SET data_zlib = ? WHERE year = 2025", (altered_2025,))
        export_from_archives(data, ASSETS, db_path, release_id=self.candidate)
        code_bad, output_bad = self._run_verify(db_path, data, manifest, self.candidate, baseline_data=baseline)
        self.assertEqual(code_bad, 1, output_bad)
        self.assertIn("cbb historical conference_year_meta differ", output_bad)
