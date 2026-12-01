from contextlib import closing
import gzip
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
import unittest

from scripts import hosted_archives
from scripts import verified_web_release as web_release
from scripts.hosted_state import DirectoryStore, StateError
from web.release_binding import bind_if_packaged, published_id
from unittest.mock import Mock


class VerifiedWebReleaseTests(unittest.TestCase):
    revision = "ab" * 20

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = DirectoryStore(self.root / "store")
        self.data = self.root / "data"
        self.data.mkdir()
        (self.root / "web").mkdir()
        for sport in hosted_archives.SPORTS:
            (self.data / hosted_archives.name(sport)).write_bytes(sport.encode())
        self.hashes = web_release.hashes(self.data)
        self.entries = {s: {"generation": 9007199254740993 + i, "sha256": self.hashes[s]}
                        for i, s in enumerate(hosted_archives.SPORTS)}
        self.pair = "-".join(str(e["generation"]) for e in self.entries.values())

    def export(self, root, candidate):
        path = root / web_release.PUBLIC_DB
        path.parent.mkdir(exist_ok=True, parents=True)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE meta(key TEXT,value TEXT)")
            db.execute("INSERT INTO meta VALUES ('release_id',?)", (candidate,))

    def seal(self, verify=None):
        return web_release.seal(self.store, self.root, self.revision, self.hashes,
                                verify=verify or self.export)

    def restore(self):
        return web_release.restore(self.store, self.root, self.revision, self.entries, self.pair)

    def test_publisher_receives_identical_bytes_and_binds_final_generations(self):
        candidate = self.seal()
        out = self.root / web_release.PUBLIC_DB
        original = out.read_bytes()
        out.unlink()
        self.assertEqual(self.restore(), self.revision + "-" + self.pair)
        self.assertEqual(out.read_bytes(), original)
        binding = json.loads((self.root / web_release.BINDING).read_bytes())
        self.assertEqual(published_id(binding, candidate), self.revision + "-" + self.pair)
        with self.assertRaises(ValueError):
            published_id(binding, "mismatched-database")

    def test_public_runtime_rejects_missing_or_mismatched_binding_for_sealed_data(self):
        candidate = self.seal()
        app = Mock(release_id=candidate)
        with self.assertRaisesRegex(ValueError, "missing"):
            bind_if_packaged(app, self.root / web_release.BINDING)
        app.close.assert_called_once()
        self.restore()
        self.assertEqual(bind_if_packaged(app, self.root / web_release.BINDING).release_id,
                         self.revision + "-" + self.pair)
        app.release_id = "candidate-invalid"
        with self.assertRaisesRegex(ValueError, "match"):
            bind_if_packaged(app, self.root / web_release.BINDING)

    def test_failed_checks_and_changed_inputs_create_no_receipt(self):
        def fail(root, candidate):
            raise subprocess.CalledProcessError(1, ["offline-checks"])
        with self.assertRaises(subprocess.CalledProcessError):
            self.seal(fail)
        with self.assertRaisesRegex(StateError, "No verified"):
            self.restore()
        (self.data / hosted_archives.name("cfb")).write_text("unexpected")
        with self.assertRaisesRegex(StateError, "staged candidates"):
            self.seal()

    def test_acknowledgment_keeps_latest_handoff_and_removes_only_its_predecessor(self):
        old = self.seal()
        web_release.acknowledge(self.store, self.revision, self.entries, self.pair)
        self.restore()
        (self.root / web_release.PUBLIC_DB).unlink()
        (self.data / hosted_archives.name("cbb")).write_bytes(b"new basketball input")
        self.hashes = web_release.hashes(self.data)
        self.entries["cbb"] = dict(sha256=self.hashes["cbb"], generation=9007199254740999)
        self.pair = "9007199254740993-9007199254740999"
        current = self.seal()
        self.assertNotEqual(current, old)
        self.restore()
        web_release.acknowledge(self.store, self.revision, self.entries, self.pair)
        web_release.acknowledge(self.store, self.revision, self.entries, self.pair)
        self.assertIsNone(self.store.read(web_release.PREFIX + old + ".json").body)
        self.assertIsNotNone(self.store.read(web_release.PREFIX + current + ".json").body)
        self.assertEqual(self.restore(), self.revision + "-" + self.pair)

    def test_wrong_pair_revision_or_changed_payload_cannot_replace_the_candidate(self):
        candidate = self.seal()
        with self.assertRaisesRegex(StateError, "generations differ"):
            web_release.restore(self.store, self.root, self.revision, self.entries, "2-3")
        with self.assertRaisesRegex(StateError, "No verified"):
            web_release.restore(self.store, self.root, "cd" * 20, self.entries, self.pair)
        out = self.root / web_release.PUBLIC_DB
        original = out.read_bytes()
        digest = hashlib.sha256(original).hexdigest()
        key = web_release.PREFIX + "objects/" + digest + ".sqlite3.gz"
        new_generation = self.store.write(key, gzip.compress(b"wrong bytes"), self.store.read(key).generation)
        with self.assertRaisesRegex(StateError, "object changed"):
            self.restore()
        key = web_release.PREFIX + candidate + ".json"
        obj = self.store.read(key)
        self.store.write(key, json.dumps(dict(json.loads(obj.body), generation=new_generation)).encode(), obj.generation)
        with self.assertRaisesRegex(StateError, "bytes differ"):
            self.restore()
        self.assertEqual(out.read_bytes(), original)
        self.assertFalse((self.root / web_release.BINDING).exists())
