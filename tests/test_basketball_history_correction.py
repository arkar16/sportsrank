"""Tests for historical basketball conference table, repair script, and readable tournament links."""
from __future__ import annotations

from contextlib import closing
import csv
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import zlib

from scripts import correct_basketball_history as repair_mod, hosted_archives
from scripts.hosted_state import DirectoryStore
from web.archive import ARCHIVE_DDL, ARCHIVE_SCHEMA_VERSION
from web.app import create_app
from web.render_cbb import render_cbb_tournament_year
from web.schema import init_database

ROOT = Path(__file__).resolve().parents[1]


def _make_cbb_archive(path: Path) -> None:
    """Create a minimal consecutive-season synthetic CBB archive exercising all repair paths."""
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(ARCHIVE_DDL)
        db.executemany(
            "INSERT INTO meta VALUES (?, ?)",
            [
                ("schema_version", ARCHIVE_SCHEMA_VERSION),
                ("sport_slug", "cbb"),
                ("current_season", "1952"),
                ("updated_at", "2026-12-24T11:00:00+00:00"),
                ("latest_fit_cutoff", "1951-12-21T11:00:00+00:00"),
            ],
        )
        db.executemany("INSERT INTO conferences VALUES (?, ?)", [(0, ""), (1, "Indep."), (2, "Big Seven")])
        # Schools: 1=Alpha (ranked), 2=Beta (ranked), 3=City College of New York (unbound in 1950), 4=Kansas (missing W0 in 1951)
        db.executemany(
            "INSERT INTO schools(school_id, canonical_name, slug, provider_id) VALUES (?, ?, ?, ?)",
            [
                (1, "Alpha", "10", 10),
                (2, "Beta", "20", 20),
                (3, "City College of New York", None, None),
                (4, "Kansas", "131", 131),
            ],
        )
        db.executemany(
            "INSERT INTO seasons(year, label, is_ranked, is_final, updated_at, latest_checkpoint) VALUES (?, ?, 1, ?, ?, ?)",
            [
                (1950, "1949–50", 1, "2025-01-01T00:00:00+00:00", "FINAL"),
                (1951, "1950–51", 1, "2025-01-01T00:00:00+00:00", "FINAL"),
                (1952, "1951–52", 0, "2026-12-24T11:00:00+00:00", "W1"),
            ],
        )
        db.execute(
            "INSERT INTO ncaa_champions(year, winner, record, runner_up, score) VALUES (1950, 'City College of New York', '', 'Alpha', '71–68')"
        )
        cps = [
            (1, 1950, "W0", "Preseason", 0, "1949-11-01T10:00:00+00:00"),
            (2, 1950, "FINAL", "Final", 9999, "1950-03-20T10:00:00+00:00"),
            (3, 1951, "W0", "Preseason", 0, "1950-11-01T10:00:00+00:00"),
            (4, 1951, "FINAL", "Final", 9999, "1951-03-20T10:00:00+00:00"),
            (5, 1952, "W0", "Preseason", 0, "1951-11-05T11:00:00+00:00"),
            (6, 1952, "W1", "Week 1", 1, "1951-11-12T11:00:00+00:00"),
        ]
        db.executemany(
            "INSERT INTO checkpoints(checkpoint_id, year, code, label, sort_order, cutoff_utc) VALUES (?, ?, ?, ?, ?, ?)",
            cps,
        )
        for cpid in (1, 2, 3, 4, 5, 6):
            db.executemany(
                "INSERT INTO rankings(checkpoint_id, school_id, rank, rating, record_text, conf_id) VALUES (?, ?, ?, 0, '0–0', 1)",
                [(cpid, 1, 1), (cpid, 2, 2)],
            )

        # 1950: 14 completed games for CCNY vs Alpha/Beta (marked non-d1 to mirror real archive) + baselines-v1.csv proving provider_id=393
        baseline_buf = io.StringIO()
        writer = csv.writer(baseline_buf)
        writer.writerow(("game", "home_id", "away_id"))
        for i in range(14):
            day = 10 + i
            pid = str(5000 + i)
            tip = f"1950-01-{day:02d}T19:00"
            db.execute(
                """
                INSERT INTO games(year, week, home_school_id, away_school_id, home_score, away_score,
                                  neutral_site, start_utc, provider_game_id, home_division, away_division)
                VALUES (1950, 1, 3, ?, 70, 60, 0, ?, ?, 'non-d1', 'd1')
                """,
                (1 if i % 2 == 0 else 2, tip, pid),
            )
            writer.writerow((pid, "393", "10" if i % 2 == 0 else "20"))
        raw_baseline = baseline_buf.getvalue().encode()
        db.execute(
            "INSERT INTO provenance_blobs(path, sha256, content_type, data_zlib) VALUES (?, ?, 'text/csv', ?)",
            (
                "/cbb/seasons/1950/excitement/baselines-v1.csv",
                hashlib.sha256(raw_baseline).hexdigest(),
                zlib.compress(raw_baseline),
            ),
        )

        # 1951: 14 completed games for Kansas vs Alpha/Beta + NCAA-round game + duplicate alias pair
        for i in range(14):
            day = 10 + i
            db.execute(
                """
                INSERT INTO games(year, week, home_school_id, away_school_id, home_score, away_score,
                                  neutral_site, start_utc, provider_game_id, home_division, away_division)
                VALUES (1951, 1, 4, ?, 80, 65, 0, ?, ?, 'd1', 'd1')
                """,
                (1 if i % 2 == 0 else 2, f"1951-01-{day:02d}T19:00", str(6000 + i)),
            )
        db.execute(
            """
            INSERT INTO games(year, week, home_school_id, away_school_id, home_score, away_score,
                              neutral_site, start_utc, provider_game_id, ncaa_round)
            VALUES (1951, 1, 1, 2, 75, 70, 0, '1951-03-18T19:00', '9001', 'First Round')
            """
        )
        db.execute(
            """
            INSERT INTO games(year, week, home_school_id, away_school_id, home_score, away_score,
                              neutral_site, start_utc, provider_game_id)
            VALUES (1951, 1, 1, 2, 68, 64, 0, '1950-12-22T05:30', '118538')
            """
        )
        db.execute(
            """
            INSERT INTO games(year, week, home_school_id, away_school_id, home_score, away_score,
                              neutral_site, start_utc, provider_game_id)
            VALUES (1951, 1, 1, 2, 81, 78, 0, '1950-12-22T05:30', '118539')
            """
        )
        # 1952 active season game with an issued spread that must remain unchanged
        db.execute(
            """
            INSERT INTO games(year, week, home_school_id, away_school_id, home_score, away_score,
                              home_handicap, neutral_site, start_utc, provider_game_id)
            VALUES (1952, 1, 1, 2, 77, 72, -425, 0, '1951-11-08T20:00', '77001')
            """
        )
        db.execute(
            "INSERT INTO conference_year_meta(year, data_zlib) VALUES (1951, ?)",
            (zlib.compress(b'{"cm":[],"ooc":[]}'),),
        )


def _make_cfb_archive(path: Path) -> None:
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(ARCHIVE_DDL)
        db.executemany(
            "INSERT INTO meta VALUES (?, ?)",
            [("schema_version", ARCHIVE_SCHEMA_VERSION), ("sport_slug", "cfb"), ("current_season", "2026")],
        )


class HistoricalConferenceTableTests(unittest.TestCase):
    def test_csv_has_exact_1342_unique_verified_rows(self) -> None:
        csv_path = ROOT / "cbb/historical_conferences.csv"
        self.assertTrue(csv_path.is_file())
        with csv_path.open(encoding="utf-8", newline="") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(len(rows), 1342)
        mapping = repair_mod.load_historical_conferences(csv_path)
        self.assertEqual(len(mapping), 1342)
        for (year, school), conf in mapping.items():
            self.assertTrue(1950 <= year <= 1996, (year, school))
            self.assertTrue(school)
            self.assertTrue(conf and conf not in ("—", "Unassigned"), (year, school, conf))
        self.assertEqual(mapping[(1950, "City College of New York")], "Indep.")
        self.assertEqual(mapping[(1988, "Kansas")], "Big Eight")
        self.assertEqual(mapping[(1980, "Louisville")], "Metro Conference")
        self.assertEqual(mapping[(1983, "Houston")], "SWC")
        self.assertEqual(mapping[(1994, "Northeastern Illinois")], "ECC")


class CorrectBasketballHistoryTests(unittest.TestCase):
    def test_correct_and_prepare_on_synthetic_archive(self) -> None:
        aliases = [
            {
                "year": 1951,
                "tip": "1950-12-22T05:30",
                "teams": ["Beta", "Alpha"],
                "keep": 118538,
                "drop": 118539,
                "score": [64, 68],
                "other": [78, 81],
                "evidence": "https://example.org/recap",
            }
        ]
        confs = {
            (1950, "City College of New York"): "Indep.",
            (1951, "Kansas"): "Big Seven",
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cbb_path = root / "cbb-archive.sqlite3"
            _make_cbb_archive(cbb_path)
            result = repair_mod.correct(
                cbb_path,
                confs,
                aliases=aliases,
                ncaa_years=(1951,),
                expected_ncaa_per_year=1,
            )
            self.assertEqual(result["aliases_removed"], 1)
            self.assertEqual(result["ncaa_neutral_updated"], 1)
            self.assertEqual(result["rosters_restored"], 2)
            self.assertEqual(result["archive_doctor_errors"], 0)

            with closing(sqlite3.connect(cbb_path)) as db:
                db.row_factory = sqlite3.Row
                ccny = db.execute(
                    "SELECT provider_id, slug FROM schools WHERE canonical_name='City College of New York'"
                ).fetchone()
                self.assertEqual((ccny["provider_id"], ccny["slug"]), (393, "393"))
                kansas_conf = db.execute(
                    """
                    SELECT f.name, r.record_text FROM rankings r
                    JOIN checkpoints c USING(checkpoint_id)
                    JOIN schools s USING(school_id)
                    JOIN conferences f USING(conf_id)
                    WHERE c.year=1951 AND c.code='FINAL' AND s.canonical_name='Kansas'
                    """
                ).fetchone()
                self.assertEqual((kansas_conf["name"], kansas_conf["record_text"]), ("Big Seven", "14–0"))
                self.assertIsNone(db.execute("SELECT 1 FROM games WHERE provider_game_id='118539'").fetchone())
                self.assertEqual(
                    db.execute("SELECT neutral_site FROM games WHERE provider_game_id='9001'").fetchone()[0],
                    1,
                )
                self.assertIsNone(db.execute("SELECT 1 FROM conference_year_meta WHERE year=1951").fetchone())
                self.assertEqual(
                    db.execute("SELECT home_handicap FROM games WHERE provider_game_id='77001'").fetchone()[0],
                    -425,
                )

    def test_prepare_writes_manifest_without_modifying_store(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            seed_dir = root / "seed"
            seed_dir.mkdir()
            _make_cfb_archive(seed_dir / "cfb-archive.sqlite3")
            _make_cbb_archive(seed_dir / "cbb-archive.sqlite3")
            store = DirectoryStore(root / "store")
            hosted_archives.seed_archives(store, seed_dir)
            orig_cbb_hash = hosted_archives.digest((seed_dir / "cbb-archive.sqlite3").read_bytes())

            work_data = root / "work"
            manifest_path = root / "manifest.json"
            orig_aliases = repair_mod.MANIFEST["aliases"]
            orig_confs = repair_mod.load_historical_conferences
            orig_correct = repair_mod.correct
            try:
                repair_mod.correct = lambda p: orig_correct(
                    p,
                    {(1950, "City College of New York"): "Indep.", (1951, "Kansas"): "Big Seven"},
                    aliases=[
                        {
                            "year": 1951,
                            "tip": "1950-12-22T05:30",
                            "teams": ["Beta", "Alpha"],
                            "keep": 118538,
                            "drop": 118539,
                            "score": [64, 68],
                            "other": [78, 81],
                            "evidence": "https://example.org/recap",
                        }
                    ],
                    ncaa_years=(1951,),
                    expected_ncaa_per_year=1,
                )
                summary = repair_mod.prepare(store, work_data, manifest_path)
            finally:
                repair_mod.correct = orig_correct
                repair_mod.load_historical_conferences = orig_confs
                repair_mod.MANIFEST["aliases"] = orig_aliases

            self.assertNotEqual(summary["basketball"], orig_cbb_hash)
            self.assertTrue(manifest_path.is_file())
            # Store still holds original unrepaired bytes
            stored_cbb = store.read("archives/cbb-archive.sqlite3").body
            self.assertEqual(hosted_archives.digest(stored_cbb), orig_cbb_hash)


class TournamentCanonicalSlugTests(unittest.TestCase):
    def test_tournament_page_links_readable_slugs_not_numeric_ids(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "serving.sqlite3"
            assets = Path(tmp) / "website"
            (assets / "cfb/assets").mkdir(parents=True)
            (assets / "cfb/assets/record-book.css").write_text("body{}", encoding="utf-8")
            with closing(sqlite3.connect(db_path)) as con, con:
                con.row_factory = sqlite3.Row
                init_database(con)
                sport_id = con.execute(
                    "INSERT INTO sports(slug, name, classification, current_season) VALUES ('cbb', 'Men’s college basketball', 'Division I', 2027)"
                ).lastrowid
                con.executemany(
                    "INSERT INTO programs(sport_id, slug, canonical_name, provider_id) VALUES (?, ?, ?, ?)",
                    [(sport_id, "howard", "Howard", 114), (sport_id, "wagner", "Wagner", 341)],
                )
                con.execute(
                    "INSERT INTO seasons(sport_id, year, label, is_ranked, is_final, latest_checkpoint) VALUES (?, 2024, '2023–24', 1, 1, 'FINAL')",
                    (sport_id,),
                )
                rounds = [
                    {
                        "name": "First Four",
                        "games": [
                            {
                                "tipoff": "Mar 19 · 06:40 PM",
                                "away": {"team": "Wagner", "team_id": 341, "points": 71},
                                "home": {"team": "Howard", "team_id": 114, "points": 68},
                                "picks": ["Howard by 3.50"],
                            }
                        ],
                    }
                ]
                models = {"models": ["CORS v1.1.0 · Monday"], "grades": []}
                con.execute(
                    "INSERT INTO tournaments(sport_id, year, method_html, models_json, games_json_zlib) VALUES (?, 2024, '', ?, ?)",
                    (sport_id, json.dumps(models), zlib.compress(json.dumps(rounds).encode())),
                )
                html_out, is_final = render_cbb_tournament_year(con, 2024)
            self.assertTrue(is_final)
            assert html_out is not None
            self.assertIn('href="/cbb/teams/howard/2024"', html_out)
            self.assertIn('href="/cbb/teams/wagner/2024"', html_out)
            self.assertNotIn('href="/cbb/teams/114/2024"', html_out)
            self.assertNotIn('href="/cbb/teams/341/2024"', html_out)


if __name__ == "__main__":
    unittest.main()
