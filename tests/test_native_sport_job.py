from contextlib import closing
from datetime import date
import sqlite3
from unittest.mock import Mock, patch

from scripts import hosted_archives
from scripts import native_sport_job as native
from scripts.hosted_state import StateError
from tests.test_hosted_updates import HostedCase, when


class NativeCycleTests(HostedCase):
    revision = "12" * 20
    job_date = date(2026, 11, 30)
    dispatch = "f6cae242-7cb2-40f6-a3d2-777104a07039"

    def setUp(self):
        super().setUp()
        self.archive("cfb", "2026-08-01T00:00:00Z")
        self.archive("cbb", "2026-10-26T10:00:00Z")
        hosted_archives.seed_archives(self.store, self.data)
        self.root = self.work / "exec"
        self.root.mkdir()
        native.write(self.store, native.CONTROL, {"owner": "cloud-run", "revision": self.revision}, 0)
        clock = patch.object(native.hosted_update, "utcnow", return_value=when("2026-11-30T16:00:00Z"))
        clock.start()
        self.addCleanup(clock.stop)
        self.seal = Mock()
        self.publish = Mock(side_effect=lambda store, root, revision, pair: revision + "-" + pair)
        self.acquire = Mock(side_effect=self.changed)

    def changed(self, store, root, sport, day):
        manifest = hosted_archives.download_archives(store, root / "data")
        with closing(sqlite3.connect(root / "data" / hosted_archives.name(sport))) as db, db:
            db.execute("INSERT OR REPLACE INTO meta VALUES ('hosted_cycle',?)", (day.isoformat(),))
        manifest["candidates"] = native.verified_web_release.hashes(root / "data")
        return manifest

    def invoke(self, mode, sport="cbb", **kwargs):
        return native.run(self.store, self.root, mode, self.revision, sport, self.job_date,
                          self.dispatch, native.JOBS[mode] + "-abc12", acquire=self.acquire, seal=self.seal,
                          publish=self.publish, finished=lambda job, execution: False, **kwargs)

    def test_update_and_publisher_bind_pair_and_duplicate_does_no_work(self):
        result = self.invoke("update")
        self.assertEqual((result["phase"], result["archive_pair"]), ("ready", "1-2"))
        before = self.store.read(hosted_archives.RELEASE)
        with self.assertRaisesRegex(StateError, "still needs publication"):
            self.invoke("update", "cfb")
        self.assertEqual(self.invoke("update"), result)
        live = self.invoke("publish")
        self.assertEqual((live["phase"], live["release"]), ("done", self.revision + "-1-2"))
        self.assertEqual(self.invoke("publish"), live)
        self.assertEqual(self.store.read(hosted_archives.RELEASE), before)
        self.assertIsNone(self.store.read(native.LOCK).body)
        self.acquire.assert_called_once()
        self.seal.assert_called_once()
        self.publish.assert_called_once()

    def test_publisher_failure_resumes_the_accepted_pair_without_fetch_or_reverification(self):
        self.invoke("update")
        self.publish.side_effect = StateError("live origin failed")
        with self.assertRaisesRegex(StateError, "live origin failed"):
            self.invoke("publish")
        self.assertEqual(native.read(self.store, native.LOCK)[0]["phase"], "ready")
        self.publish.side_effect = lambda store, root, revision, pair: revision + "-" + pair
        self.invoke("publish")
        self.acquire.assert_called_once()
        self.seal.assert_called_once()

    def test_uncertain_promotion_resumes_even_if_named_archives_already_advanced(self):
        original = hosted_archives.promote_staged
        def crash_after(store, staged):
            original(store, staged)
            raise StateError("restart after publication receipt")
        with patch.object(hosted_archives, "promote_staged", side_effect=crash_after):
            with self.assertRaisesRegex(StateError, "restart"):
                self.invoke("update")
        self.assertEqual(self.invoke("update")["archive_pair"], "1-2")
        self.invoke("publish")
        self.acquire.assert_called_once()
        self.seal.assert_called_once()

    def test_failed_check_excludes_unsafe_data_and_releases_football(self):
        self.seal.side_effect = StateError("published edition conflict")
        before = self.store.read(hosted_archives.RELEASE)
        with self.assertRaisesRegex(StateError, "conflict"):
            self.invoke("update")
        self.assertEqual(self.store.read(hosted_archives.RELEASE), before)
        self.assertIsNone(self.store.read(native.LOCK).body)
        self.acquire.side_effect = lambda *args: None
        self.assertEqual(self.invoke("update", "cfb")["status"], "no change")
        self.assertEqual(self.invoke("publish", "cfb")["phase"], "done")
        self.publish.assert_not_called()

    def test_separate_current_pair_publication_leaves_daily_slot_and_archives_intact(self):
        before = self.store.read(hosted_archives.RELEASE)
        self.assertEqual(self.invoke("update", publish_current=True)["archive_pair"], "1-1")
        self.assertEqual(self.invoke("publish", publish_current=True)["release"], self.revision + "-1-1")
        self.acquire.assert_not_called()
        self.assertEqual(self.store.read(hosted_archives.RELEASE), before)
        self.assertIsNone(self.store.read("state/native/cycles/cbb/2026-11-30.json").body)
        self.invoke("update")
        self.acquire.assert_called_once()

    def test_inactive_owner_and_busy_execution_block_sources(self):
        cycle = dict(sport="cfb", date=self.job_date.isoformat(), revision=self.revision,
                     publish_current=False, phase="updating", job=native.JOBS["update"],
                     execution=native.JOBS["update"] + "-other")
        native.write(self.store, native.LOCK, cycle, 0)
        with self.assertRaisesRegex(StateError, "still active"):
            self.invoke("update")
        old = self.store.read(native.CONTROL)
        native.write(self.store, native.CONTROL, {"owner": "paused", "revision": self.revision}, old.generation)
        with self.assertRaisesRegex(StateError, "inactive"):
            self.invoke("update")
        self.acquire.assert_not_called()
