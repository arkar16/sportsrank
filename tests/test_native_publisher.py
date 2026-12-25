"""Offline publication lifecycle proof using real sealed SQLite and GCS-style state."""
from contextlib import closing
import copy
import io
import json
import os
from pathlib import Path
import sqlite3
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit
import zlib

from scripts import hosted_archives, native_publisher as publisher, verified_web_release
from scripts.hosted_state import DirectoryStore, StateError
from web.schema import init_database


REVISION = "ab" * 20
DIGEST = "sha256:" + "f" * 64
BASE_IMAGE = publisher.WEB_BASE_IMAGE + "@sha256:" + "b" * 64
ALABAMA = b'<html><body><main data-program="Alabama">Synthetic 2026 schedule</main></body></html>'


class Response:
    def __init__(self, status=200, value=None, body=b"", headers=None):
        self.status_code, self.value, self.content = status, value, body
        self.headers = headers or {}

    def json(self):
        return self.value


class PublicSession:
    def __init__(self, release):
        self.release, self.overrides, self.paths = release, {}, []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def get(self, url, **kwargs):
        self.assert_public_request(kwargs)
        parsed = urlsplit(url)
        self.paths.append(parsed.path)
        if parsed.path in self.overrides:
            return self.overrides[parsed.path]
        if parsed.hostname == "www.sportsrank.top":
            return Response(301, headers={"Location": "https://sportsrank.top/"})
        if parsed.query != "release=" + self.release:
            raise AssertionError("Missing cache-busting release binding")
        if parsed.path == "/health":
            return Response(value={"release_id": self.release, "status": "ok"})
        if parsed.path == "/cfb/teams/alabama/2026":
            return Response(body=ALABAMA)
        if parsed.path.endswith((".json", ".csv")):
            return Response(404)
        redirects = {
            "/cfb/years/2026/2026_CFB.html": "/cfb/2026",
            "/cfb/teams/alabama/2026.html": "/cfb/teams/alabama/2026",
            "/cfb/conferences/sec/2026.html": "/cfb/conferences/sec/2026",
            "/cbb/seasons/2026/index.html": "/cbb/seasons/2026",
            "/excitement/grades.html": "/excitement/grades",
        }
        if parsed.path in redirects:
            return Response(301, headers={"Location": redirects[parsed.path]})
        return Response(body=b"<html>Public page</html>")

    @staticmethod
    def assert_public_request(kwargs):
        if kwargs.get("allow_redirects") is not False or "headers" in kwargs:
            raise AssertionError("Public smoke must not send credentials or follow redirects")


class Google:
    def __init__(self, store):
        self.store = store
        self.service = {
            "name": publisher.SERVICE, "etag": "etag-1", "reconciling": False,
            "terminalCondition": {"state": "CONDITION_SUCCEEDED"},
            "traffic": [{"type": "TRAFFIC_TARGET_ALLOCATION_TYPE_LATEST", "percent": 100}],
            "trafficStatuses": [{"percent": 100, "revision": "sportsrank-web-ready-1"}],
            "latestReadyRevision": "sportsrank-web-ready-1", "latestCreatedRevision": "sportsrank-web-ready-1",
            "template": {"containers": [{"image": "old@sha256:old", "name": "web", "env": [{"name": "PORT", "value": "8080"}],
                                          "resources": {"limits": {"cpu": "1", "memory": "2Gi"}},
                                          "ports": [{"containerPort": 8080}]}], "timeout": "30s"},
        }
        self.builds, self.deploys, self.source = [], [], None
        self.build_status, self.provenance_generation = "SUCCESS", None
        self.build_digest, self.build_account = DIGEST, publisher.BUILDER
        self.fail_submit, self.fail_patch, self.fail_operation = False, False, False
        self.after_build, self.after_deploy = lambda: None, lambda: None
        self.closed = False

    def close(self):
        self.closed = True

    def request(self, method, url, **kwargs):
        if kwargs.get("allow_redirects") is not False:
            raise AssertionError("Google redirects must be disabled")
        if method == "GET" and url == publisher.RUN_API + publisher.SERVICE:
            return Response(value=copy.deepcopy(self.service))
        if method == "POST" and url.endswith("/builds"):
            build = kwargs["json"]
            self.builds.append(build)
            if self.fail_submit:
                return Response(503)
            source = build["source"]["storageSource"]
            obj = self.store.read(source["object"])
            if source["bucket"] != "sportsrank-private-inputs" or str(obj.generation) != source["generation"]:
                return Response(412)
            self.source = obj.body
            return Response(value={"name": publisher.BUILD_PARENT + "/operations/build-op",
                                   "metadata": {"build": {"id": "build-1"}}})
        if method == "GET" and "/builds/" in url:
            self.after_build()
            source = dict(self.builds[0]["source"]["storageSource"])
            if self.provenance_generation is not None:
                source["generation"] = self.provenance_generation
            return Response(value={"id": "build-1", "status": self.build_status, "serviceAccount": self.build_account,
                                   "sourceProvenance": {"resolvedStorageSource": source},
                                   "results": {"images": [{"name": self.builds[0]["images"][0], "digest": self.build_digest}]}})
        if method == "PATCH" and url == publisher.RUN_API + publisher.SERVICE:
            self.deploys.append(copy.deepcopy(kwargs))
            if self.fail_patch:
                return Response(503)
            if kwargs["json"]["etag"] != self.service["etag"]:
                return Response(412)
            if kwargs["params"] != {"updateMask": "template.containers"}:
                raise AssertionError("Only the existing containers may be updated")
            self.service["template"]["containers"] = copy.deepcopy(kwargs["json"]["template"]["containers"])
            self.service["latestReadyRevision"] = self.service["latestCreatedRevision"] = "sportsrank-web-ready-2"
            self.service["trafficStatuses"][0]["revision"] = "sportsrank-web-ready-2"
            self.service["etag"] = "etag-2"
            self.after_deploy()
            return Response(value={"name": publisher.BUILD_PARENT + "/operations/deploy-1"})
        if method == "GET" and url.endswith("/operations/deploy-1"):
            return Response(value={"done": True, **({"error": {"code": 13}} if self.fail_operation else
                                                    {"response": {"name": publisher.SERVICE}})})
        raise AssertionError((method, url))


class NativePublisherTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # The publisher rejects a symlink anywhere above its sources, and production passes Path.cwd().
        # macOS keeps temporary files under /var, which is a symlink to /private/var.
        self.tmp = Path(tmp.name).resolve()
        self.root = self.tmp / "source"
        self.root.mkdir()
        self.store = DirectoryStore(self.tmp / "store")
        for name, body in {
            "Dockerfile": b"FROM python:3.12-slim\nCOPY web/ /app/web/\n",
            ".dockerignore": b"*\n!web/**\n",
            "web/__init__.py": b"# public runtime\n",
            "web/.env": b"private fixture - must never ship",
            "web/__pycache__/ignored.py": b"cache fixture",
            "web/notes.txt": b"unlisted fixture",
            "website/cfb/assets/record-book.css": b"body{}",
            "website/cfb/assets/replay/2002-example.js": b"[{}]",
            "website/cfb/assets/program-marks/manifest.json": b'{"private":"fixture"}',
            "website/cbb/assets/test.png": b"synthetic image bytes",
            "data/private.txt": b"private fixture",
            ".sportsrank/cache/private.json": b"private fixture",
            "website/cfb/secret.html": b"unlisted fixture",
        }.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)
        for sport in ("cfb", "cbb"):
            path = self.root / "data" / hosted_archives.name(sport)
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("CREATE TABLE meta(key TEXT,value TEXT)")
                db.execute("INSERT INTO meta VALUES('sport_slug',?)", (sport,))
        self.pair = hosted_archives.seed_archives(self.store, self.root / "data")

        def export(root, candidate):
            path = root / verified_web_release.PUBLIC_DB
            path.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(path)) as db, db:
                init_database(db)
                db.execute("INSERT INTO meta VALUES('release_id',?)", (candidate,))
                db.execute("INSERT INTO pages(canonical_path,html_zlib) VALUES(?,?)",
                           ("/cfb/teams/alabama/2026", zlib.compress(ALABAMA)))
        verified_web_release.seal(self.store, self.root, REVISION, verified_web_release.hashes(self.root / "data"), verify=export)
        self.release = REVISION + "-" + self.pair
        self.google = Google(self.store)
        self.public = PublicSession(self.release)
        for manager in (patch.dict(os.environ, {"SPORTSRANK_CODE_SHA": REVISION, "SPORTSRANK_WEB_BASE_IMAGE": ""}),
                        patch.object(publisher, "_session", return_value=self.google),
                        patch("requests.Session", return_value=self.public)):
            manager.start()
            self.addCleanup(manager.stop)

    def publish(self):
        return publisher.publish(self.store, self.root, REVISION, self.pair)

    def record(self):
        return json.loads(self.store.read(publisher.PREFIX + self.release + ".json").body)

    def test_only_approved_bytes_are_built_and_digest_deployed_then_smoked_and_cleaned(self):
        before = copy.deepcopy(self.google.service)
        self.assertEqual(self.publish(), self.release)
        with tarfile.open(fileobj=io.BytesIO(self.google.source), mode="r:gz") as archive:
            names = archive.getnames()
            self.assertEqual(set(names), {"Dockerfile", ".dockerignore", "web/__init__.py", "web/_release_binding.json",
                                          "website/cfb/assets/record-book.css", "website/cbb/assets/test.png",
                                          "website/cfb/assets/replay/2002-example.js",
                                          ".sportsrank/web/sportsrank.sqlite3"})
            for member in archive.getmembers():
                self.assertTrue(member.isfile())
            self.assertEqual(archive.extractfile(".sportsrank/web/sportsrank.sqlite3").read(),
                             (self.root / verified_web_release.PUBLIC_DB).read_bytes())
            binding = json.load(archive.extractfile("web/_release_binding.json"))
            self.assertEqual(binding["revision"], REVISION)
            self.assertEqual(binding["archives"], json.loads(self.store.read(hosted_archives.RELEASE).body)["archives"])
        self.assertEqual(self.google.builds[0]["serviceAccount"], publisher.BUILDER)
        self.assertNotIn("env", self.google.builds[0]["steps"][0])
        before["template"]["containers"][0]["image"] = publisher.IMAGE + "@" + DIGEST
        for field in ("template", "traffic"):
            self.assertEqual(self.google.service[field], before[field])
        self.assertIn("/cbb/tournaments/2025", self.public.paths)
        self.assertIn("/cfb/performance/2025/games.csv", self.public.paths)
        record = self.record()
        self.assertEqual(record["phase"], "published")
        self.assertNotIn("base_image", record)
        self.assertIsNone(self.store.read(record["bundle"]).body)
        # A retry must repeat live acceptance but cannot submit another build/deploy.
        self.public.paths.clear()
        self.assertEqual(self.publish(), self.release)
        self.assertIn("/health", self.public.paths)
        self.assertEqual((len(self.google.builds), len(self.google.deploys)), (1, 1))

    def test_pinned_web_base_build_includes_only_the_verified_data_and_binding(self):
        site = self.root / "website"
        readonly_site = self.root / "bundled-website"
        site.rename(readonly_site)
        site.symlink_to(readonly_site, target_is_directory=True)
        with patch.dict(os.environ, {"SPORTSRANK_WEB_BASE_IMAGE": f" {BASE_IMAGE} "}):
            self.assertEqual(self.publish(), self.release)
            self.assertEqual(self.publish(), self.release)
        with tarfile.open(fileobj=io.BytesIO(self.google.source), mode="r:gz") as archive:
            database = verified_web_release.PUBLIC_DB.as_posix()
            self.assertEqual(set(archive.getnames()), {"Dockerfile", "web/_release_binding.json", database})
            self.assertTrue(all(member.isfile() and member.mode == 0o644 for member in archive.getmembers()))
            self.assertEqual(archive.extractfile("Dockerfile").read().decode(), f"FROM {BASE_IMAGE}\n"
                             "COPY web/_release_binding.json /app/web/_release_binding.json\n"
                             "COPY .sportsrank/web/sportsrank.sqlite3 /app/data/sportsrank.sqlite3\n")
            self.assertEqual(archive.extractfile(database).read(), (self.root / database).read_bytes())
            binding = json.load(archive.extractfile("web/_release_binding.json"))
            self.assertEqual(binding, {"revision": REVISION, "archives":
                                      json.loads(self.store.read(hosted_archives.RELEASE).body)["archives"]})
        self.assertEqual(self.record()["base_image"], BASE_IMAGE)
        self.assertEqual((len(self.google.builds), len(self.google.deploys)), (1, 1))
        with patch.dict(os.environ, {"SPORTSRANK_WEB_BASE_IMAGE": publisher.WEB_BASE_IMAGE + "@" + DIGEST}):
            with self.assertRaisesRegex(StateError, "retry differs"):
                self.publish()
        self.assertEqual((len(self.google.builds), len(self.google.deploys)), (1, 1))

    def test_unapproved_web_bases_fail_before_verified_restore(self):
        for image in (publisher.WEB_BASE_IMAGE + ":latest", publisher.IMAGE + "@" + DIGEST,
                      publisher.WEB_BASE_IMAGE + "@sha256:" + "A" * 64, BASE_IMAGE + "\nCOPY injected /"):
            with self.subTest(image=image), patch.dict(os.environ, {"SPORTSRANK_WEB_BASE_IMAGE": image}):
                with patch.object(verified_web_release, "restore") as restore:
                    with self.assertRaisesRegex(StateError, "pinned to an approved digest"):
                        self.publish()
                    restore.assert_not_called()
                with self.assertRaisesRegex(StateError, "pinned to an approved digest"):
                    publisher._bundle(self.root, base_image=image)
        self.assertEqual(self.google.builds, [])

    def test_both_bundle_modes_stream_sources_and_reject_symlinked_data_ancestors(self):
        self.publish()
        for base in (None, BASE_IMAGE):
            with self.subTest(base=base), patch.object(Path, "read_bytes", side_effect=AssertionError("eager file read")):
                bundle = publisher._bundle(self.root, base_image=base)
                self.assertEqual(bundle, publisher._bundle(self.root, base_image=base))
        state = self.root / ".sportsrank"
        state.rename(self.root / "retained-state")
        state.symlink_to(self.root / "retained-state", target_is_directory=True)
        for base in (None, BASE_IMAGE):
            with self.subTest(base=base), self.assertRaisesRegex(StateError, "unsafe"):
                publisher._bundle(self.root, base_image=base)
        with patch.dict(os.environ, {"SPORTSRANK_WEB_BASE_IMAGE": BASE_IMAGE}):
            with patch.object(verified_web_release, "restore") as restore:
                with self.assertRaisesRegex(StateError, "restore destinations"):
                    self.publish()
                restore.assert_not_called()

    def test_ambiguous_build_submission_cannot_retry_or_claim_success(self):
        self.google.fail_submit = True
        for _ in range(2):
            with self.assertRaises(StateError):
                self.publish()
        self.assertEqual(self.record()["phase"], "submitting")
        self.assertEqual(len(self.google.builds), 1)
        self.assertEqual(self.google.deploys, [])
        self.assertIsNotNone(self.store.read(self.record()["bundle"]).body)

    def test_ambiguous_deploy_submission_cannot_retry_or_claim_success(self):
        self.google.fail_patch = True
        for _ in range(2):
            with self.assertRaises(StateError):
                self.publish()
        self.assertEqual(self.record()["phase"], "deploying")
        self.assertEqual((len(self.google.builds), len(self.google.deploys)), (1, 1))

    def test_failed_build_and_wrong_provenance_never_deploy(self):
        for field, value in (("build_status", "FAILURE"), ("provenance_generation", "999"),
                             ("build_digest", "tag-not-digest"), ("build_account", "unexpected-builder")):
            with self.subTest(field=field):
                original = getattr(self.google, field)
                setattr(self.google, field, value)
                with self.assertRaisesRegex(StateError, "provenance"):
                    self.publish()
                self.assertEqual(self.google.deploys, [])
                setattr(self.google, field, original)
        self.assertEqual(self.publish(), self.release)
        self.assertEqual(len(self.google.builds), 1)

    def test_failed_deploy_operation_never_runs_smoke(self):
        self.google.fail_operation = True
        with self.assertRaises(StateError):
            self.publish()
        self.assertEqual(self.public.paths, [])
        self.assertEqual(self.record()["phase"], "checking")

    def test_public_failures_cannot_succeed_and_retry_rechecks_without_redeploying(self):
        failures = {
            "/health": Response(value={"release_id": "stale"}),
            "/cfb/teams/alabama/2026": Response(body=ALABAMA + b"changed"),
            "/cfb/2026": Response(500),
            "/cbb": Response(body=b'<a href="old.html">old</a>'),
            "/historical-correction.json": Response(200),
            "/excitement/grades.html": Response(302, headers={"Location": "/excitement/grades"}),
            "/": Response(302, headers={"Location": "https://sportsrank.top/"}),
        }
        for path, response in failures.items():
            with self.subTest(path=path):
                self.public.overrides = {path: response}
                with self.assertRaises(StateError):
                    self.publish()
                self.assertEqual(self.record()["phase"], "checking")
        self.public.overrides = {}
        self.assertEqual(self.publish(), self.release)
        self.assertEqual((len(self.google.builds), len(self.google.deploys)), (1, 1))

    def test_checkout_below_a_symlinked_directory_is_rejected(self):
        self.publish()
        (self.tmp / "alias").symlink_to(self.tmp, target_is_directory=True)
        aliased = self.tmp / "alias" / "source"
        for base in (None, BASE_IMAGE):
            with self.subTest(base=base), self.assertRaisesRegex(StateError, "unsafe"):
                publisher._bundle(aliased, base_image=base)
        with patch.object(verified_web_release, "restore") as restore:
            with self.assertRaisesRegex(StateError, "restore destinations"):
                publisher.publish(self.store, aliased, REVISION, self.pair)
            restore.assert_not_called()
        self.assertEqual((len(self.google.builds), len(self.google.deploys)), (1, 1))

    def test_pending_wrong_pair_revision_and_symlinks_fail_before_build(self):
        with patch.dict(os.environ, {"SPORTSRANK_CODE_SHA": "cd" * 20}):
            with self.assertRaises(StateError):
                self.publish()
        with self.assertRaises(StateError):
            publisher.publish(self.store, self.root, REVISION, "999-999")
        release = self.store.read(hosted_archives.RELEASE)
        self.store.write(hosted_archives.RELEASE, b'{"pending":{},"archives":{}}', release.generation)
        with self.assertRaises(StateError):
            self.publish()
        self.store.write(hosted_archives.RELEASE, release.body, release.generation + 1)
        (self.root / "web" / "linked.py").symlink_to(self.root / "data/private.txt")
        with self.assertRaisesRegex(StateError, "Symlinks"):
            self.publish()
        self.assertEqual(self.google.builds, [])

    def test_archive_selection_or_service_changes_during_build_prevent_deploy(self):
        def change_archives():
            release = self.store.read(hosted_archives.RELEASE)
            self.store.write(hosted_archives.RELEASE, release.body, release.generation)
        self.google.after_build = change_archives
        with self.assertRaisesRegex(StateError, "selection changed"):
            self.publish()
        with self.assertRaisesRegex(StateError, "retry differs"):
            self.publish()
        self.assertEqual(self.google.deploys, [])

    def test_etag_change_or_split_traffic_prevents_image_update(self):
        self.google.after_build = lambda: self.google.service.update(etag="unexpected")
        with self.assertRaisesRegex(StateError, "service changed"):
            self.publish()
        self.assertEqual(self.google.deploys, [])
        self.google.service["traffic"] = [{"type": "TRAFFIC_TARGET_ALLOCATION_TYPE_REVISION", "percent": 100, "revision": "sportsrank-web-ready-1"}]
        with self.assertRaisesRegex(StateError, "traffic"):
            self.publish()

    def test_selection_change_after_deploy_cannot_publish_receipt(self):
        def change_archives():
            release = self.store.read(hosted_archives.RELEASE)
            self.store.write(hosted_archives.RELEASE, release.body, release.generation)
        self.google.after_deploy = change_archives
        with self.assertRaisesRegex(StateError, "selection changed"):
            self.publish()
        self.assertEqual(self.record()["phase"], "checking")
        self.assertEqual(self.public.paths, [])

    def test_provider_credentials_in_existing_service_are_never_forwarded(self):
        self.google.service["template"]["containers"][0]["env"].append({"name": "CFBD_PRED_API", "value": "synthetic"})
        with self.assertRaisesRegex(StateError, "credentials"):
            self.publish()
        self.assertEqual(self.google.builds, [])
        self.assertEqual(self.google.deploys, [])

    def test_binding_symlink_is_rejected_before_restore_can_overwrite_its_target(self):
        private = self.root / "data/private.txt"
        original = private.read_bytes()
        (self.root / "web/_release_binding.json").symlink_to(private)
        with self.assertRaisesRegex(StateError, "restore destinations"):
            self.publish()
        self.assertEqual(private.read_bytes(), original)
        self.assertEqual(self.google.builds, [])

    def test_service_change_during_smoke_cannot_claim_published(self):
        original_get = self.public.get
        def change(url, **kwargs):
            response = original_get(url, **kwargs)
            self.google.service["etag"] = "changed-during-smoke"
            return response
        self.public.get = change
        with self.assertRaisesRegex(StateError, "during live"):
            self.publish()
        self.assertEqual(self.record()["phase"], "checking")

    def test_short_and_full_revision_names_match_only_within_the_expected_service(self):
        self.google.service["latestReadyRevision"] = publisher.SERVICE + "/revisions/sportsrank-web-ready-1"
        self.google.service["latestCreatedRevision"] = publisher.SERVICE + "/revisions/sportsrank-web-ready-1"
        def use_full_ready_name():
            self.google.service["latestReadyRevision"] = publisher.SERVICE + "/revisions/sportsrank-web-ready-2"
        self.google.after_deploy = use_full_ready_name
        self.assertEqual(self.publish(), self.release)
        # Both directions are equivalent, but the same short ID on another service is not.
        self.google.service["trafficStatuses"][0]["revision"] = publisher.SERVICE + "/revisions/sportsrank-web-ready-2"
        self.google.service["latestReadyRevision"] = "sportsrank-web-ready-2"
        self.assertEqual(self.publish(), self.release)
        self.google.service["trafficStatuses"][0]["revision"] = publisher.SERVICE.replace("sportsrank-web", "other-service") + "/revisions/sportsrank-web-ready-2"
        with self.assertRaisesRegex(StateError, "service binding"):
            self.publish()


if __name__ == "__main__":
    unittest.main()
