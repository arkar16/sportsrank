"""A previous season is reusable only while its complete replay inputs still match."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from unittest import mock
import zlib

from scripts.hosted_state import DirectoryStore, StateError
from scripts.hosted_update import _carryover
from scripts.verified_web_release import build_and_check
from tests.test_archive_pipeline import ArchiveCase, connect
from web.archive import update_cbb_archive, update_cfb_archive
from web.archive_carryover import Carryover, cache_path, fingerprint


def preseason(year):
    start = datetime(year - 1, 11, 8, 11, tzinfo=timezone.utc)
    return start + timedelta(days=-start.weekday())


def rollover(path, sport, year):
    """Close the previous week as FINAL and open a fresh roster."""
    with connect(path) as db, db:
        old = db.execute("SELECT checkpoint_id FROM checkpoints WHERE year=? AND code='W1'", (year - 1,)).fetchone()[0]
        db.execute("UPDATE seasons SET is_final=1,latest_checkpoint='FINAL' WHERE year=?", (year - 1,))
        db.execute("UPDATE meta SET value=? WHERE key='current_season'", (str(year),))
        code = "W0" if sport == "cbb" else "PRESEASON"
        db.execute("INSERT INTO seasons(year,label,latest_checkpoint) VALUES (?,?,?)", (year, str(year), code))
        for y, checkpoint, order, cutoff in (
            (year - 1, "FINAL", 9999, preseason(year - 1) + timedelta(weeks=1)),
            (year, code, 0 if sport == "cbb" else -1, preseason(year)),
        ):
            cpid = db.execute("""INSERT INTO checkpoints(year,code,label,sort_order,cutoff_utc)
                                 VALUES (?,?,?,?,?)""", (y, checkpoint, checkpoint, order, cutoff.isoformat())).lastrowid
            db.execute("""INSERT INTO rankings SELECT ?,school_id,rank,rating,record_text,conf_id,mov,sos
                          FROM rankings WHERE checkpoint_id=?""", (cpid, old))
        if sport == "cfb":
            db.execute("INSERT INTO replay_inputs VALUES (?,'[]',0,?,NULL)", (year, zlib.compress(b"[]")))


class CarryoverTests(ArchiveCase):
    def update(self, path, sport, year, *, daily=False, full=False):
        game = dict(provider_game_id=year, home_team="Home", away_team="Away", neutral_site=False,
                    home_score=81, away_score=72, start_utc=(preseason(year) + timedelta(days=1)).isoformat())
        if sport == "cfb":
            game["week"] = 1
        stamp = preseason(year) + timedelta(days=3 if daily else 7, hours=1)
        args = dict(games_json=self.batch(year, [game]), updated_at=stamp.isoformat(), full_replay=full)
        if sport == "cbb":
            return update_cbb_archive(path, **args, mode="daily" if daily else "monday")
        return update_cfb_archive(path, **args)

    def history(self, sport):
        path = self.small_archive(sport, 2025, "W0" if sport == "cbb" else "PRESEASON", preseason(2025).isoformat())
        self.update(path, sport, 2025)
        rollover(path, sport, 2026)
        return path

    def check_update(self, path, sport, year, *, miss, daily=False):
        reference = Path(shutil.copyfile(path, self.work / "full.sqlite3"))
        with mock.patch.object(Carryover, "capture", autospec=True, side_effect=Carryover.capture) as capture:
            result = self.update(path, sport, year, daily=daily)
        self.assertEqual(capture.call_count, int(miss))
        self.assertEqual(result, self.update(reference, sport, year, full=True, daily=daily))
        # Include every row, blob, table and SQLite header without dumping private rows.
        self.assertEqual(sha256(path.read_bytes()).digest(), sha256(reference.read_bytes()).digest())
        self.assertEqual(cache_path(path).read_bytes(), cache_path(reference).read_bytes())

    def test_missing_then_warm_daily_monday_week_and_rollover(self):
        for sport in ("cbb", "cfb"):
            with self.subTest(sport=sport):
                path = self.history(sport)
                self.check_update(path, sport, 2026, miss=True, daily=sport == "cbb")
                self.check_update(path, sport, 2026, miss=False, daily=sport == "cbb")
                self.check_update(path, sport, 2026, miss=False)
                rollover(path, sport, 2027)
                self.check_update(path, sport, 2027, miss=True)
                self.check_update(path, sport, 2027, miss=False)

    def test_damaged_state_and_same_size_historical_repairs_are_rebuilt(self):
        for sport in ("cbb", "cfb"):
            path = self.history(sport)
            self.update(path, sport, 2026)
            cache = cache_path(path)
            saved = json.loads(cache.read_bytes())
            saved["state"] = {}
            for bad in (b"truncated", json.dumps(saved).encode()):
                cache.write_bytes(bad)
                self.check_update(path, sport, 2026, miss=True)
            for change in ("home_score=83", "neutral_site=1",
                           "home_school_id=away_school_id,away_school_id=home_school_id"):
                with self.subTest(sport=sport, change=change):
                    with connect(path) as db, db:
                        db.execute(f"UPDATE games SET {change} WHERE year=2025")
                    self.check_update(path, sport, 2026, miss=True)
                    self.check_update(path, sport, 2026, miss=False)

    def test_raw_ledger_overrides_parameters_and_runtime_are_bound(self):
        from cbb import cors_v1
        for sport in ("cbb", "cfb"):
            with connect(self.history(sport)) as db:
                original = fingerprint(db, sport, 2026)
                with mock.patch("numpy.__version__", "different"):
                    self.assertNotEqual(fingerprint(db, sport, 2026), original)
                if sport == "cfb":
                    db.execute("UPDATE replay_inputs SET completed_override_zlib=? WHERE year=2025",
                               (zlib.compress(b"[]"),))
                else:
                    with mock.patch.object(cors_v1, "CARRY_TOTAL", 0.5):
                        self.assertNotEqual(fingerprint(db, sport, 2026), original)
                    db.execute("""INSERT INTO provenance_blobs VALUES
                                  ('/cbb/seasons/2025/excitement/baselines-v1.csv','same receipt',0,'text/csv',?)""",
                               (zlib.compress(b"game,home_id,away_id\n2025,11,12"),))
                    original = fingerprint(db, sport, 2026)
                    db.execute("UPDATE provenance_blobs SET data_zlib=?", (zlib.compress(b"game,home_id,away_id\n2025,12,11"),))
                self.assertNotEqual(fingerprint(db, sport, 2026), original)

    def test_historical_basketball_dispositions_and_result_times_are_bound(self):
        with connect(self.history("cbb")) as db:
            for table, key, extra in (
                ("postponed_games", "game_id", ""), ("cancelled_games", "game_id", ""),
                ("late_finals", "provider_game_id", ",observed_after TEXT"),
                ("verified_finals", "provider_game_id", ",verified_at TEXT"),
            ):
                with self.subTest(table=table):
                    db.execute(f"CREATE TABLE {table}({key} PRIMARY KEY{extra})")
                    original = fingerprint(db, "cbb", 2026)
                    fields = key + (",'2024-11-18T11:00:00Z'" if extra else "")
                    db.execute(f"INSERT INTO {table} SELECT {fields} FROM games WHERE year=2025")
                    self.assertNotEqual(fingerprint(db, "cbb", 2026), original)

    def test_failed_update_cannot_replace_the_cache(self):
        path = self.history("cbb")
        before = path.read_bytes()
        with mock.patch("web.archive_weekly.finish_update", side_effect=ValueError("failed")):
            with self.assertRaisesRegex(ValueError, "failed"):
                self.update(path, "cbb", 2026)
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse(cache_path(path).exists())

    def test_data_gate_replays_changed_sport_and_blocks_a_wrong_current_rating(self):
        for sport in ("cbb", "cfb"):
            with self.subTest(sport=sport), mock.patch("scripts.verified_web_release.subprocess.run"):
                root = self.work / sport
                data, baseline = root / "data", root / "baseline"
                data.mkdir(parents=True)
                baseline.mkdir()
                path = self.history(sport).rename(data / f"{sport}-archive.sqlite3")
                shutil.copy(path, baseline)
                self.update(path, sport, 2026)
                self.update(path, sport, 2026)
                build_and_check(root, "test", mode="data", baseline_data=baseline)
                with connect(path) as db, db:
                    db.execute("""UPDATE rankings SET rating=rating+1 WHERE checkpoint_id=(
                                  SELECT checkpoint_id FROM checkpoints WHERE year=2026 AND code='W1')""")
                with self.assertRaisesRegex(StateError, "differ from full replay"):
                    build_and_check(root, "test", mode="data", baseline_data=baseline)

    def test_data_gate_verifies_cfb_final_checkpoint_without_crash(self):
        with mock.patch("scripts.verified_web_release.subprocess.run"):
            root = self.work / "cfb-final"
            data, baseline = root / "data", root / "baseline"
            data.mkdir(parents=True)
            baseline.mkdir()
            path = self.history("cfb").rename(data / "cfb-archive.sqlite3")
            shutil.copy(path, baseline)
            self.update(path, "cfb", 2026)
            with connect(path) as db, db:
                db.execute("UPDATE checkpoints SET code='FINAL' WHERE year=2026 AND code='W1'")
                db.execute("UPDATE seasons SET latest_checkpoint='FINAL', is_final=1 WHERE year=2026")
            build_and_check(root, "test", mode="data", baseline_data=baseline)

    def test_hosted_state_survives_a_new_staging_directory_and_lost_storage(self):
        original = self.history("cbb")
        store = DirectoryStore(self.work / "state")
        for miss in (True, False):
            with TemporaryDirectory() as stage:
                path = Path(shutil.copy(original, stage))
                with _carryover(store, path, "cbb", False):
                    self.check_update(path, "cbb", 2026, miss=miss)
        with mock.patch.object(store, "read", side_effect=StateError("unavailable")), self.assertLogs(level="WARNING"):
            with _carryover(store, original, "cbb", False):
                self.check_update(original, "cbb", 2026, miss=True)
        with mock.patch.object(store, "write", side_effect=StateError("unavailable")) as write:
            with _carryover(store, original, "cbb", True):
                pass
            write.assert_not_called()
            with self.assertLogs(level="WARNING"), _carryover(store, original, "cbb", False):
                cache_path(original).write_bytes(b"replacement")
            write.assert_called_once()
