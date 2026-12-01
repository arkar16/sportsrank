from contextlib import closing
import gzip
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
import unittest

from scripts import hosted_archives
from scripts import verified_web_release as web_release
from scripts.hosted_state import DirectoryStore, StateError
from web.release_binding import bind_if_packaged, published_id
from unittest.mock import Mock, patch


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

    def test_daily_verification_uses_the_unchanged_published_generation_as_its_comparison(self):
        base = {}
        for sport in hosted_archives.SPORTS:
            original = (self.data / hosted_archives.name(sport)).read_bytes()
            generation = self.store.write(hosted_archives.archive_key(sport), original, 0)
            base[sport] = dict(generation=generation, sha256=hosted_archives.digest(original))
        self.store.write(hosted_archives.RELEASE, json.dumps({"archives": base}).encode(), 0)
        (self.data / hosted_archives.name("cbb")).write_bytes(b"new basketball")
        self.hashes = web_release.hashes(self.data)

        def verify(root, candidate, *, baseline_data):
            self.assertEqual([p.name for p in baseline_data.iterdir()], [hosted_archives.name("cbb")])
            self.assertEqual((baseline_data / hosted_archives.name("cbb")).read_bytes(), b"cbb")
            self.export(root, candidate)

        with patch.dict(os.environ, SPORTSRANK_VERIFY_MODE="data"):
            self.seal(verify)
            self.store.write(hosted_archives.archive_key("cbb"), b"raced", base["cbb"]["generation"])
            with self.assertRaisesRegex(StateError, "differs from its published release"):
                self.seal(verify)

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

    def test_build_and_check_verify_modes_and_invalid_mode_fails_closed(self):
        candidate = "candidate-" + ("c" * 64)
        base_env = {k: v for k, v in os.environ.items()
                    if k not in ("SPORTSRANK_VERIFY_MODE", "SPORTSRANK_EXPECTED_RELEASE_ID")}
        base_env.update({"CFBD_API": "secret1", "CFBD_API_KEY": "secret2", "CFBD_PRED_API": "secret3"})

        for mode, expected_script in (
            (None, "scripts/verify_private_release.sh"),
            ("full", "scripts/verify_private_release.sh"),
            ("data", "scripts/verify_data_release.sh"),
        ):
            env_patch = dict(base_env)
            if mode is not None:
                env_patch["SPORTSRANK_VERIFY_MODE"] = mode
            with patch.dict(os.environ, env_patch, clear=True), patch.object(subprocess, "run") as run_mock:
                web_release.build_and_check(self.root, candidate)
            self.assertEqual(run_mock.call_count, 2)
            export_call, gate_call = run_mock.call_args_list
            self.assertEqual(export_call.args[0][1:3], ["-m", "web"])
            self.assertEqual(gate_call.args[0], ["bash", expected_script])
            for call in (export_call, gate_call):
                cmd_env = call.kwargs["env"]
                for secret_key in ("CFBD_API", "CFBD_API_KEY", "CFBD_PRED_API"):
                    self.assertNotIn(secret_key, cmd_env)
            if mode == "data":
                self.assertEqual(gate_call.kwargs["env"]["SPORTSRANK_EXPECTED_RELEASE_ID"], candidate)
            else:
                self.assertNotIn("SPORTSRANK_EXPECTED_RELEASE_ID", gate_call.kwargs["env"])

        with patch.dict("os.environ", {**base_env, "SPORTSRANK_VERIFY_MODE": "bogus"}, clear=True):
            with patch.object(subprocess, "run") as run_mock:
                with self.assertRaisesRegex(StateError, "Unsupported verification mode"):
                    web_release.build_and_check(self.root, candidate)
            run_mock.assert_not_called()

    def test_seal_and_restore_reject_symlink_leaf_and_parent_without_touching_external_targets(self):
        external = Path(self.enterContext(TemporaryDirectory()))
        sentinel_file = external / "untouched.sqlite3"
        sentinel_file.write_bytes(b"keep-file")
        sentinel_dir = external / "outside_dir"
        sentinel_dir.mkdir()
        (sentinel_dir / "keep").write_bytes(b"keep-dir")

        # 1. Symlink parent (.sportsrank) before seal() cannot redirect export/write.
        (self.root / ".sportsrank").symlink_to(sentinel_dir)
        verify_mock = Mock()
        with self.assertRaisesRegex(StateError, "Symlink"):
            web_release.seal(self.store, self.root, self.revision, self.hashes, verify=verify_mock)
        verify_mock.assert_not_called()
        self.assertFalse((sentinel_dir / "web").exists())

        # 2. Symlink leaf (.sportsrank/web/sportsrank.sqlite3) before seal().
        (self.root / ".sportsrank").unlink()
        (self.root / ".sportsrank/web").mkdir(parents=True)
        (self.root / web_release.PUBLIC_DB).symlink_to(sentinel_file)
        with self.assertRaisesRegex(StateError, "Symlink"):
            web_release.seal(self.store, self.root, self.revision, self.hashes, verify=verify_mock)
        verify_mock.assert_not_called()
        self.assertEqual(sentinel_file.read_bytes(), b"keep-file")

        # 3. Valid seal, then symlink tests on restore().
        (self.root / web_release.PUBLIC_DB).unlink()
        self.seal()
        sealed_db = (self.root / web_release.PUBLIC_DB).read_bytes()

        # 3a. Symlinked leaf binding file leaves external target & existing DB untouched.
        binding_path = self.root / web_release.BINDING
        outside_binding = external / "outside-binding.json"
        outside_binding.write_text("keep-binding")
        binding_path.symlink_to(outside_binding)
        with self.assertRaisesRegex(StateError, "Symlink"):
            self.restore()
        self.assertEqual(outside_binding.read_text(), "keep-binding")
        self.assertEqual((self.root / web_release.PUBLIC_DB).read_bytes(), sealed_db)

        # 3b. Symlinked parent directory (web/) leaves external dir & existing DB untouched.
        binding_path.unlink()
        (self.root / "web").rmdir()
        (self.root / "web").symlink_to(sentinel_dir)
        with self.assertRaisesRegex(StateError, "Symlink"):
            self.restore()
        self.assertFalse((sentinel_dir / "_release_binding.json").exists())
        self.assertEqual((sentinel_dir / "keep").read_bytes(), b"keep-dir")
        self.assertEqual((self.root / web_release.PUBLIC_DB).read_bytes(), sealed_db)

        # 3c. Symlinked DB leaf before restore() leaves external target untouched.
        (self.root / "web").unlink()
        (self.root / "web").mkdir()
        (self.root / web_release.PUBLIC_DB).unlink()
        (self.root / web_release.PUBLIC_DB).symlink_to(sentinel_file)
        with self.assertRaisesRegex(StateError, "Symlink"):
            self.restore()
        self.assertEqual(sentinel_file.read_bytes(), b"keep-file")
        self.assertFalse(binding_path.exists())
