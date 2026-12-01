"""Publish verified public bytes through Google Build and an image-only Run update.

The durable submission claims intentionally strand ambiguous HTTP submissions.
An operator must reconcile these rather than risk submitting or deploying twice.
No provider credentials or local Docker/gcloud subprocesses cross this boundary.
"""
from __future__ import annotations

from contextlib import closing
import copy
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import tarfile
import time

from scripts import hosted_archives
from scripts.hosted_state import StateError

PROJECT = "sportsrank-837af"
REGION = "us-central1"
BUCKET = "sportsrank-private-inputs"
PREFIX = "state/native-web-builds/"
IMAGE = f"{REGION}-docker.pkg.dev/{PROJECT}/sportsrank/web"
WEB_BASE_IMAGE = f"{REGION}-docker.pkg.dev/{PROJECT}/sportsrank/web-base"
BUILDER = f"projects/{PROJECT}/serviceAccounts/sportsrank-web-builder@{PROJECT}.iam.gserviceaccount.com"
BUILD_PARENT = f"projects/{PROJECT}/locations/{REGION}"
SERVICE = f"projects/{PROJECT}/locations/{REGION}/services/sportsrank-web"
BUILD_API = "https://cloudbuild.googleapis.com/v1/"
RUN_API = "https://run.googleapis.com/v2/"
BASE = "https://sportsrank.top"
PUBLIC = (
    "/health", "/", "/cfb/2026", "/cfb/teams/alabama/2026", "/cfb/teams/alabama",
    "/cfb/conferences/sec/2026", "/excitement/grades", "/cbb", "/cbb/seasons/2026",
    "/cbb/tournaments/2025", "/cfb/performance/2026",
    "/cfb/years/history/CORS_NC_FBS_CFB.source.txt", "/cfb/assets/record-book.css",
)
BLOCKED = (
    "/cfb/years/2026/metadata.json", "/historical-correction.json",
    "/cfb/years/2026/forecasts/ledger.json", "/cfb/performance/2025/games.csv",
    "/cbb/seasons/2026/progression.json", "/cfb/assets/program-marks/manifest.json",
)
REDIRECTS = {
    "/cfb/years/2026/2026_CFB.html": "/cfb/2026",
    "/cfb/teams/alabama/2026.html": "/cfb/teams/alabama/2026",
    "/cfb/conferences/sec/2026.html": "/cfb/conferences/sec/2026",
    "/cbb/seasons/2026/index.html": "/cbb/seasons/2026",
    "/excitement/grades.html": "/excitement/grades",
}


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def _selection(store, revision, expected_pair):
    selected = store.read(hosted_archives.RELEASE)
    try:
        value = json.loads(selected.body)
        entries = value["archives"]
        if (set(value) != {"archives"} or set(entries) != {"cfb", "cbb"} or
                not re.fullmatch(r"[0-9a-f]{40}", revision)):
            raise ValueError
        for entry in entries.values():
            if (set(entry) != {"generation", "sha256"} or type(entry["generation"]) is not int or
                    entry["generation"] <= 0 or not re.fullmatch(r"[0-9a-f]{64}", entry["sha256"])):
                raise ValueError
        if hosted_archives._release_id(entries) != expected_pair:
            raise ValueError
    except (TypeError, ValueError, KeyError):
        raise StateError("Unavailable, pending or unexpected archive selection") from None
    return selected, entries


def _unchanged(store, selected):
    if store.read(hosted_archives.RELEASE) != selected:
        raise StateError("Archive selection changed during publication")


def _validate_base_image(base_image):
    if base_image not in (None, "") and (not isinstance(base_image, str) or
            not re.fullmatch(re.escape(WEB_BASE_IMAGE) + r"@sha256:[0-9a-f]{64}", base_image)):
        raise StateError("Publisher web base image must be pinned to an approved digest")


def _full_context_paths(root):
    paths = {Path("Dockerfile"), Path(".dockerignore")}
    for directory in ("web", "website/cfb/assets", "website/cbb/assets"):
        base = root / directory
        if not base.is_dir() or any(p.is_symlink() for p in (base, *base.parents)):
            raise StateError("Missing or unsafe public image source directory")
        for path in base.rglob("*"):
            relative = path.relative_to(root)
            if path.is_symlink():
                raise StateError("Symlinks are forbidden in public image source")
            if any(part.startswith(".") or part == "__pycache__" for part in relative.parts):
                continue
            if path.is_file() and (
                    (directory == "web" and path.suffix == ".py") or
                    (directory != "web" and path.suffix.lower() in
                     {".css", ".js", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico", ".woff", ".woff2", ".ttf", ".otf"}) or
                    (directory != "web" and path.name == "pt-serif-license.txt")):
                paths.add(relative)
    return paths


def _bundle(root, *, base_image=None):
    """Construct a deterministic positive-list Docker context, never a checkout tar."""
    _validate_base_image(base_image)
    paths = {Path("web/_release_binding.json"), Path(".sportsrank/web/sportsrank.sqlite3")}
    if not base_image:
        paths.update(_full_context_paths(root))
    packed = io.BytesIO()
    with gzip.GzipFile(fileobj=packed, mode="wb", filename="", mtime=0, compresslevel=1) as zipped:
        with tarfile.open(fileobj=zipped, mode="w") as archive:
            if base_image:
                dockerfile = (f"FROM {base_image}\n"
                              "COPY web/_release_binding.json /app/web/_release_binding.json\n"
                              "COPY .sportsrank/web/sportsrank.sqlite3 /app/data/sportsrank.sqlite3\n").encode()
                info = tarfile.TarInfo("Dockerfile")
                info.size, info.mode = len(dockerfile), 0o644
                archive.addfile(info, io.BytesIO(dockerfile))
            for relative in sorted(paths):
                path = root / relative
                # Check every ancestor too: a symlinked .sportsrank must not escape root.
                if any(p.is_symlink() for p in (path, *path.parents)) or not path.is_file():
                    raise StateError("Missing or unsafe public image source file")
                info = tarfile.TarInfo(relative.as_posix())
                info.size, info.mode = path.stat().st_size, 0o644
                with path.open("rb") as stream:
                    archive.addfile(info, stream)
    return packed.getvalue()


def _session():
    import google.auth
    from google.auth.transport.requests import AuthorizedSession
    credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    return AuthorizedSession(credentials)


def _request(session, method, url, **kwargs):
    try:
        response = session.request(method, url, timeout=60, allow_redirects=False, **kwargs)
        if response.status_code not in (200, 201):
            raise StateError("Google publication API rejected the request")
        value = response.json()
        if not isinstance(value, dict) or "error" in value:
            raise StateError("Google publication API returned an error")
        return value
    except StateError:
        raise
    except Exception:
        # Never echo response bodies, request headers, or credential exceptions.
        raise StateError("Google publication API request failed; reconcile any submission") from None


def _revision(value):
    """Canonicalize short revision IDs and resource names bound to this service."""
    if not isinstance(value, str):
        raise StateError("Unexpected web revision name")
    short = value.removeprefix(SERVICE + "/revisions/")
    if not re.fullmatch(r"sportsrank-web-[a-z0-9-]+", short):
        raise StateError("Unexpected web revision name or service binding")
    return SERVICE + "/revisions/" + short


def _traffic(service):
    containers = service.get("template", {}).get("containers", [])
    traffic = service.get("traffic", [])
    if (service.get("name") != SERVICE or not service.get("etag") or len(containers) != 1 or
            service.get("reconciling") or service.get("terminalCondition", {}).get("state") != "CONDITION_SUCCEEDED" or
            len(traffic) != 1 or traffic[0].get("type") != "TRAFFIC_TARGET_ALLOCATION_TYPE_LATEST" or
            traffic[0].get("percent") != 100 or traffic[0].get("revision") or traffic[0].get("tag")):
        raise StateError("Unexpected web service readiness, container or traffic configuration")
    if any(entry.get("name") in ("CFBD_API", "CFBD_API_KEY", "CFBD_PRED_API")
           for entry in containers[0].get("env", [])):
        raise StateError("Provider credentials are forbidden in the public web runtime")
    statuses = service.get("trafficStatuses", [])
    if (len(statuses) != 1 or statuses[0].get("percent") != 100 or statuses[0].get("tag") or
            _revision(statuses[0].get("revision")) != _revision(service.get("latestReadyRevision"))):
        raise StateError("Unexpected live web service traffic")


def _build_digest(session, record):
    deadline = time.monotonic() + 1800
    while time.monotonic() < deadline:
        build = _request(session, "GET", BUILD_API + record["build"])
        status = build.get("status")
        if status in ("QUEUED", "WORKING", "PENDING"):
            time.sleep(5)
            continue
        source = build.get("sourceProvenance", {}).get("resolvedStorageSource", {})
        images = build.get("results", {}).get("images", [])
        if (status != "SUCCESS" or build.get("id") != record["build"].rsplit("/", 1)[1] or
                build.get("serviceAccount") != BUILDER or source.get("bucket") != BUCKET or
                source.get("object") != record["bundle"] or
                str(source.get("generation")) != str(record["bundle_generation"]) or len(images) != 1 or
                images[0].get("name") != record["tag"] or
                not re.fullmatch(r"sha256:[0-9a-f]{64}", images[0].get("digest", ""))):
            raise StateError("Build failed or returned unexpected source, identity or image provenance")
        return images[0]["digest"]
    raise StateError("Google image build did not finish before timeout")


def _wait_deploy(session, operation):
    if not re.fullmatch(re.escape(BUILD_PARENT) + r"/operations/[A-Za-z0-9_-]+", operation):
        raise StateError("Unexpected deployment operation")
    deadline = time.monotonic() + 900
    while time.monotonic() < deadline:
        result = _request(session, "GET", RUN_API + operation)
        if result.get("done"):
            if result.get("response", {}).get("name") != SERVICE:
                raise StateError("Deployment did not return the expected service")
            return
        time.sleep(5)
    raise StateError("Web service deployment did not finish before timeout")


def _expected_page(root):
    from scripts.verify_web_parity import _call
    from web.app import create_app
    with closing(create_app(root / ".sportsrank/web/sportsrank.sqlite3", root / "website")) as app:
        status, _, body = _call(app, "/cfb/teams/alabama/2026")
    if status != 200 or b'data-program="Alabama"' not in body:
        raise StateError("Verified release is missing the Alabama team page")
    return body


def _smoke(release, expected):
    import requests
    # Deliberately separate from AuthorizedSession: public requests carry no ADC.
    with requests.Session() as session:
        session.trust_env = False
        def get(url):
            try:
                return session.get(url, timeout=30, allow_redirects=False)
            except requests.RequestException:
                raise StateError("Public release smoke transport failed") from None

        response = get("https://www.sportsrank.top/")
        if response.status_code != 301 or response.headers.get("Location") != BASE + "/":
            raise StateError("Unexpected www redirect")
        for path in PUBLIC:
            response = get(BASE + path + "?release=" + release)
            if response.status_code != 200:
                raise StateError("Public release page is unavailable: " + path)
            if path == "/health":
                try:
                    valid = response.json().get("release_id") == release
                except (ValueError, AttributeError):
                    valid = False
                if not valid:
                    raise StateError("Public health does not match the code and archive generations")
            elif not path.endswith((".css", ".txt")) and b'.html"' in response.content:
                raise StateError("Public page contains legacy links")
            if path == "/cfb/teams/alabama/2026" and response.content != expected:
                raise StateError("Live Alabama page differs from the verified release bytes")
        for path in BLOCKED:
            if get(BASE + path + "?release=" + release).status_code != 404:
                raise StateError("Private or retired public output is exposed: " + path)
        for path, target in REDIRECTS.items():
            response = get(BASE + path + "?release=" + release)
            if response.status_code != 301 or response.headers.get("Location") not in (target, BASE + target):
                raise StateError("Unexpected legacy redirect: " + path)


def publish(store, root: Path, revision: str, expected_pair: str) -> str:
    """Return the public release ID only after an exact, verified live publication."""
    from scripts.verified_web_release import restore

    root = Path(root)
    if getattr(store, "bucket", BUCKET) != BUCKET or os.environ.get("SPORTSRANK_CODE_SHA") != revision:
        raise StateError("Publisher source revision or private bucket is unexpected")
    base_image = os.environ.get("SPORTSRANK_WEB_BASE_IMAGE", "").strip() or None
    _validate_base_image(base_image)
    for relative in ("web/_release_binding.json", ".sportsrank/web/sportsrank.sqlite3"):
        target = root / relative
        if any(path.is_symlink() for path in (target, *target.parents)):
            raise StateError("Symlinks are forbidden in verified restore destinations")
    selected, entries = _selection(store, revision, expected_pair)
    release = restore(store, root, revision, entries, expected_pair)
    if release != revision + "-" + expected_pair:
        raise StateError("Verified restore returned an unexpected release")
    expected = _expected_page(root)
    bundle = _bundle(root, base_image=base_image)
    digest = hashlib.sha256(bundle).hexdigest()
    key = PREFIX + release + ".json"
    slot = store.read(key)
    record = json.loads(slot.body) if slot.body is not None else None
    session = _session()
    try:
        def save(phase, **values):
            nonlocal record, slot
            record = dict(record or {}, phase=phase, **values)
            generation = store.write(key, _json(record), slot.generation)
            from scripts.hosted_state import Stored
            slot = Stored(generation, _json(record))

        if record is None:
            _unchanged(store, selected)
            service = _request(session, "GET", RUN_API + SERVICE)
            _traffic(service)
            object_key = PREFIX + "sources/" + digest + ".tar.gz"
            obj = store.read(object_key)
            if obj.body is None:
                generation = store.write(object_key, bundle, 0)
            elif obj.body == bundle:
                generation = obj.generation
            else:
                raise StateError("Conflicting public build source")
            provenance = {"base_image": base_image} if base_image else {}
            save("submitting", release=release, source_sha256=digest, bundle=object_key,
                 bundle_generation=generation, tag=IMAGE + ":" + release, etag=service["etag"],
                 selection_generation=selected.generation, **provenance)
            _unchanged(store, selected)
            build = {
                "serviceAccount": BUILDER,
                "source": {"storageSource": {"bucket": BUCKET, "object": object_key, "generation": str(generation)}},
                "steps": [{"name": "gcr.io/cloud-builders/docker", "args": ["build", "--tag", record["tag"], "."]}],
                "images": [record["tag"]], "timeout": "1800s",
                "options": {"logging": "CLOUD_LOGGING_ONLY"},
            }
            operation = _request(session, "POST", BUILD_API + BUILD_PARENT + "/builds", json=build)
            build_id = operation.get("metadata", {}).get("build", {}).get("id", "")
            if not re.fullmatch(r"[A-Za-z0-9_-]+", build_id):
                raise StateError("Build submission has no resumable build ID; reconcile submission")
            save("building", build=BUILD_PARENT + "/builds/" + build_id)
        if (record.get("release") != release or record.get("source_sha256") != digest or
                record.get("selection_generation") != selected.generation or record.get("base_image") != base_image):
            raise StateError("Publication retry differs from its claimed public source")
        if record["phase"] == "building":
            save("built", digest=_build_digest(session, record))
        if record["phase"] == "built":
            _unchanged(store, selected)
            service = _request(session, "GET", RUN_API + SERVICE)
            _traffic(service)
            if service["etag"] != record["etag"]:
                raise StateError("Web service changed during the image build")
            containers = copy.deepcopy(service["template"]["containers"])
            containers[0]["image"] = IMAGE + "@" + record["digest"]
            save("deploying")
            operation = _request(session, "PATCH", RUN_API + SERVICE,
                                 params={"updateMask": "template.containers"},
                                 json={"name": SERVICE, "etag": service["etag"], "template": {"containers": containers}})
            save("checking", deployment=operation.get("name", ""))
        if record["phase"] not in ("checking", "published"):
            raise StateError("Ambiguous publication submission; operator reconciliation required")
        _wait_deploy(session, record["deployment"])
        service = _request(session, "GET", RUN_API + SERVICE)
        _traffic(service)
        if (service["template"]["containers"][0]["image"] != IMAGE + "@" + record["digest"] or
                _revision(service.get("latestCreatedRevision")) != _revision(service.get("latestReadyRevision"))):
            raise StateError("Live web service does not match the built digest")
        _unchanged(store, selected)
        _smoke(release, expected)
        _unchanged(store, selected)
        after = _request(session, "GET", RUN_API + SERVICE)
        _traffic(after)
        if after["etag"] != service["etag"]:
            raise StateError("Web service changed during live release verification")
        save("published")
        store.discard(record["bundle"], record["bundle_generation"])
        return release
    finally:
        session.close()
