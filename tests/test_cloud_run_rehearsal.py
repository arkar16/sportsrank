from contextlib import closing
from datetime import date
import gzip
import json
import sqlite3
from unittest.mock import patch

from scripts import cloud_run_rehearsal as worker
from scripts import hosted_archives, hosted_update
from scripts.hosted_state import StateError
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
