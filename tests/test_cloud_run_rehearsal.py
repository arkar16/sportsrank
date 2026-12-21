from contextlib import closing
from datetime import date
import gzip
import json
import sqlite3
from unittest.mock import patch

from scripts import cloud_run_rehearsal as worker
from scripts import hosted_archives, hosted_update
from scripts.hosted_state import DirectoryStore, StateError
from tests.test_hosted_updates import HostedCase, when


class CloudRunRehearsalTests(HostedCase):
    revision = "1234567890" * 4

    def setUp(self):
        super().setUp()
        self.archive("cfb", "2026-08-01T00:00:00Z")
        self.archive("cbb", "2026-10-26T10:00:00Z")
        hosted_archives.seed_archives(self.store, self.data)
        self.reader = worker.ArchiveReader(self.store.read)
        self.scratch = self.work / "job"

    def contents(self):
        with closing(sqlite3.connect(self.store.path)) as db:
            return list(db.execute("SELECT * FROM objects ORDER BY name"))

    def test_cached_basketball_preview_and_missing_cycle_are_read_only(self):
        stamp = "2026-11-09T12:00:00+00:00"
        row = dict(id=1, season=2027, homeTeam="Home", awayTeam="Away", homeTeamId=11, awayTeamId=12,
                   status="final", homePoints=71, awayPoints=68, startDate="2026-11-01T20:00:00Z",
                   startTimeTbd=False, neutralSite=False)
        doc = dict(as_of=stamp, pending=None, windows=[{}], responses={"games-0": {
            "url": f"https://{hosted_update.BASKETBALL_HOST}/games", "params": {"season": 2027},
            "retrieved_at": stamp, "body": json.dumps([row])}})
        self.store.write("state/snapshots/cbb/2027/2026-11-09.json.gz", gzip.compress(json.dumps(doc).encode()), 0)
        before = self.contents()
        with patch.object(hosted_update, "utcnow", return_value=when("2026-11-10T12:00:00Z")), \
                patch.object(hosted_update, "http_transport", side_effect=AssertionError("Unexpected source request")):
            report = worker.rehearse(self.reader, self.scratch, self.revision, "cbb", date(2026, 11, 9))
            missing = worker.rehearse(self.reader, self.scratch, self.revision, "cbb", date(2026, 11, 10))
        self.assertEqual((report["source_commit"], report["archive_pair"]), (self.revision, "1-1"))
        self.assertEqual((report["preview"]["checkpoint"], report["preview"]["source_calls"]), ("W2", 0))
        self.assertTrue(report["preview"]["would_change"])
        self.assertEqual(missing["preview"]["status"], "would acquire")
        self.assertNotIn("verified_release", report)
        self.assertEqual((self.scratch/"data/cbb-archive.sqlite3").read_bytes(),
                         (self.data/"cbb-archive.sqlite3").read_bytes())
        self.assertEqual(self.contents(), before)

    def test_deployed_entrypoint_uses_the_private_gcs_bucket(self):
        with patch.dict("os.environ", {"CFBD_API": "", "CFBD_API_KEY": "", "CFBD_PRED_API": ""}), \
                patch.object(worker, "rehearse", return_value={}) as run:
            self.assertEqual(worker.main(["verify-release"]), 0)
        self.assertEqual(run.call_args.args[0].read.__self__.bucket, "sportsrank-private-inputs")

    def test_verify_refuses_damaged_release_before_export(self):
        key = hosted_archives.archive_key("cfb")
        self.store.write(key, b"damaged", self.store.read(key).generation)
        with self.assertRaisesRegex(StateError, "differs from its published release"):
            worker.rehearse(self.reader, self.scratch, self.revision)
        self.assertFalse((self.scratch/".sportsrank/web/sportsrank.sqlite3").exists())

    def test_recovery_verifies_each_local_candidate_and_never_writes_the_object_store(self):
        before = self.contents()
        dates = [date(2026, 11, 30), date(2026, 12, 1)]
        verified = []

        def update(sport, *, data, store, replay_date, **kwargs):
            self.assertEqual((sport, store), ("cbb", self.reader))
            self.assertIsNone(kwargs.get("timer_date"))
            checkpoint = "W5" if replay_date == dates[0] else "LIVE"
            with sqlite3.connect(data / hosted_archives.name(sport)) as db:
                db.execute("UPDATE seasons SET latest_checkpoint=? WHERE year=2027", (checkpoint,))
            return {"source_calls": 0, "changed": True, "checkpoint": checkpoint}

        def full_gate(root, candidate, *, mode):
            self.assertEqual(mode, "full")
            output = root / worker.verified_web_release.PUBLIC_DB
            output.parent.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(output) as db:
                db.execute("CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value TEXT)")
                db.execute("INSERT OR REPLACE INTO meta VALUES ('release_id',?)", (candidate,))
            verified.append(candidate)

        with patch.object(hosted_update, "run_update", side_effect=update), \
                patch.object(worker.verified_web_release, "build_and_check", side_effect=full_gate):
            report = worker.verify_cbb_recovery(self.reader, self.scratch, self.revision, dates)
        self.assertEqual([day["checkpoint"] for day in report["cycles"]], ["W5", "LIVE"])
        self.assertEqual([day["verified_candidate"] for day in report["cycles"]], verified)
        self.assertEqual(len(set(verified)), 2)
        self.assertEqual(self.contents(), before)

    def test_recovery_rejects_unordered_dates_and_failed_full_gate(self):
        before = self.contents()
        with patch.object(hosted_update, "run_update") as updater, \
                self.assertRaisesRegex(StateError, "chronological"):
            worker.verify_cbb_recovery(self.reader, self.scratch, self.revision,
                                       [date(2026, 12, 1), date(2026, 11, 30)])
        updater.assert_not_called()
        with patch.object(hosted_update, "run_update", return_value={"checkpoint": "W5", "source_calls": 0}), \
                patch.object(worker.verified_web_release, "build_and_check", side_effect=StateError("full gate failed")), \
                self.assertRaisesRegex(StateError, "full gate failed"):
            with sqlite3.connect(self.data / hosted_archives.name("cbb")) as db:
                db.execute("UPDATE seasons SET latest_checkpoint='W5' WHERE year=2027")
            # Use a separate pinned store for the candidate with a Week 5 checkpoint.
            source = DirectoryStore(self.work / "week-five-store")
            hosted_archives.seed_archives(source, self.data)
            worker.verify_cbb_recovery(worker.ArchiveReader(source.read), self.scratch, self.revision,
                                       [date(2026, 11, 30)])
        self.assertEqual(self.contents(), before)

    def test_recovery_rejects_changed_final_line_without_pick_url(self):
        with sqlite3.connect(self.data / hosted_archives.name("cbb")) as db:
            db.execute("""INSERT INTO games(year,week,home_school_id,away_school_id,home_score,away_score,
                provider_game_id,home_handicap) VALUES (2027,2,1,2,46,71,'374956',-158)""")
        source = DirectoryStore(self.work / "week-eight-store")
        hosted_archives.seed_archives(source, self.data)

        def reprice(sport, *, data, **kwargs):
            with sqlite3.connect(data / hosted_archives.name(sport)) as db:
                db.execute("UPDATE games SET home_handicap=0 WHERE provider_game_id='374956'")
                db.execute("UPDATE seasons SET latest_checkpoint='W8' WHERE year=2027")
            return {"source_calls": 0}

        with patch.object(hosted_update, "run_update", side_effect=reprice), self.assertRaisesRegex(
                StateError, "issued spread"):
            worker.verify_cbb_recovery(worker.ArchiveReader(source.read), self.scratch, self.revision,
                                       [date(2026, 12, 21)])

    def test_week_six_verification_detects_a_changed_week_five_ranking(self):
        # Seed a previously issued W5 in the pair the rehearsal downloads.
        with sqlite3.connect(self.data / hosted_archives.name("cbb")) as db:
            db.execute("INSERT INTO checkpoints(checkpoint_id,year,code,label,sort_order,cutoff_utc) "
                       "VALUES (2,2027,'W5','Week 5',5,'2026-11-30T11:00:00Z')")
            db.execute("INSERT INTO rankings VALUES (2,1,1,500,'1–0',0,0,0)")
        source = DirectoryStore(self.work / "week-six-store")
        hosted_archives.seed_archives(source, self.data)

        def change_issued_row(sport, *, data, **kwargs):
            with sqlite3.connect(data / hosted_archives.name(sport)) as db:
                db.execute("UPDATE rankings SET rating=501 WHERE checkpoint_id=2")
                db.execute("UPDATE seasons SET latest_checkpoint='W6' WHERE year=2027")
            return {"source_calls": 0}

        with patch.object(hosted_update, "run_update", side_effect=change_issued_row), \
                self.assertRaisesRegex(StateError, "earlier official ranking"):
            worker.verify_cbb_recovery(worker.ArchiveReader(source.read), self.scratch, self.revision,
                                       [date(2026, 12, 7)])
