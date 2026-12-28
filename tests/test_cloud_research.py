from contextlib import closing
import json
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from scripts.cloud_research import IDENTITY, job_config, reserve
from scripts.hosted_state import DirectoryStore, StateError
from scripts.research_worker import ROOT, SLOTS, claim, study


class ResearchTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = DirectoryStore(temp.name)
        self.month = "2026-12"
        self.key = f"{ROOT}/{self.month}/ledger.json"

    def test_disabled_exhausted_and_invalid_never_allocate(self):
        with self.assertRaises(ValueError):
            reserve(self.store, self.month, "cfb", 2025)
        self.store.write(self.key, b"[]", 0)
        with self.assertRaises(ValueError):
            reserve(self.store, self.month, "other", 2025)
        self.assertEqual(self.store.read(self.key).body, b"[]")
        self.store.write(self.key, json.dumps([{}] * SLOTS).encode(), 1)
        with self.assertRaises(ValueError):
            reserve(self.store, self.month, "cfb", 2025)

    def test_stale_writes_and_duplicate_executions_fail_closed(self):
        self.store.write(self.key, b"[]", 0)
        slot = reserve(self.store, self.month, "cfb", 2025)
        for generation in (0, 1):
            with self.assertRaises(StateError):
                self.store.write(self.key, b"[]", generation)
        for invalid in (0, 2, SLOTS + 1):
            with self.assertRaises(ValueError):
                claim(self.store, self.month, invalid, "bad")
        self.assertEqual(claim(self.store, self.month, slot, "a"), dict(sport="cfb", year=2025))
        with self.assertRaises(StateError):
            claim(self.store, self.month, slot, "b")

    def test_home_sign_scaling_and_exclusions(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE games(game_id INTEGER PRIMARY KEY,year,home_handicap,home_score,away_score)")
            db.executemany("INSERT INTO games VALUES(NULL,?,?,?,?)", [
                (2025, -1500, 21, 7), (2025, 1500, 7, 21), (2025, 0, 7, 7),
                (2025, None, 7, 21), (2025, 0, None, None), (2024, 0, 1, 2)])
            report = study(db, "cfb", 2025)
            self.assertEqual(report["games"], 2)
            self.assertEqual(report["home_probability_bins"][80]["home_wins"], 1)
            self.assertEqual(report["home_probability_bins"][10]["home_wins"], 0)
            self.assertLess(report["brier"], 0.03)
            with self.assertRaises(ValueError):
                study(db, "cbb", 2000)

    def test_single_bounded_task(self):
        spec = job_config("revision", "source")["spec"]["template"]["spec"]
        self.assertEqual((spec["taskCount"], spec["parallelism"]), (1, 1))
        task = spec["template"]["spec"]
        self.assertEqual(task["serviceAccountName"], IDENTITY)
        self.assertEqual((task["maxRetries"], task["timeoutSeconds"]), (0, "900"))
        container, = task["containers"]
        self.assertIn("@sha256:", container["image"])
        self.assertEqual(container["resources"]["limits"], {"cpu": "1", "memory": "2Gi"})

    def test_drift_blocks_submission(self):
        from pathlib import Path
        from scripts.cloud_research import verify_job
        from scripts import research_worker
        job = job_config("revision", Path(research_worker.__file__).read_text())
        verify_job(job)
        job["spec"]["template"]["spec"]["taskCount"] = 2
        with self.assertRaises(ValueError):
            verify_job(job)
