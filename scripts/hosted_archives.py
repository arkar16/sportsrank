"""Publish a verified pair of private SQLite archives with generation preconditions."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from .hosted_state import StateError

SPORTS = ("cfb", "cbb")
RELEASE = "archives/release.json"


def name(sport):
    return f"{sport}-archive.sqlite3"


def archive_key(sport):
    return "archives/" + name(sport)


def digest(body):
    return sha256(body).hexdigest()


def _json(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()


def _release_id(entries):
    return "-".join(str(entries[s]["generation"]) for s in SPORTS)


def seed_archives(store, data):
    """Create both named objects and their release receipt. An interrupted seed is resumable."""
    entries = {}
    release = store.read(RELEASE)
    for sport in SPORTS:
        path = data / name(sport)
        if Path(str(path) + "-wal").exists():
            raise StateError("Quiesce the source archive and checkpoint its WAL before seeding")
        body = path.read_bytes()
        with closing(sqlite3.connect(":memory:")) as db:
            db.deserialize(body)
            if (db.execute("PRAGMA quick_check").fetchone() != ("ok",) or
                    db.execute("SELECT value FROM meta WHERE key='sport_slug'").fetchone() != (sport,)):
                raise StateError("Invalid sport archive seed")
        key = archive_key(sport)
        old = store.read(key)
        if old.body is not None and old.body != body:
            raise StateError("Private archive already exists with different contents")
        gen = old.generation or store.write(key, body, 0)
        entries[sport] = dict(generation=gen, sha256=digest(body))
    payload = _json({"archives": entries})
    if release.body is None:
        store.write(RELEASE, payload, 0)
    elif release.body != payload:
        raise StateError("Private release already exists with a different archive pair")
    return _release_id(entries)


def _candidate(base, sport, hash_value):
    return f"state/archive-candidates/{base}/{sport}-{hash_value}.sqlite3"


def _finish(store, claim, generation):
    """Only a claim made after the offline gates can resume an interrupted two-object promotion."""
    entries = dict(claim["archives"])
    for sport, candidate in claim["pending"].items():
        wanted = candidate["sha256"]
        key = archive_key(sport)
        current = store.read(key)
        if current.body is not None and digest(current.body) == wanted:
            new_generation = current.generation
        else:
            if current.generation != entries[sport]["generation"]:
                raise StateError("Private archive generation changed during promotion")
            staged = store.read(candidate["key"])
            if staged.body is None or digest(staged.body) != wanted:
                raise StateError("Verified archive candidate is unavailable")
            new_generation = store.write(key, staged.body, current.generation)
        entries[sport] = dict(generation=new_generation, sha256=wanted)
    release = {"archives": entries}
    generation = store.write(RELEASE, _json(release), generation)
    # Cleanup is best effort after the release receipt is durable. A retry needs no staged bytes.
    for candidate in claim["pending"].values():
        try:
            store.discard(candidate["key"], candidate["generation"])
        except Exception:
            pass
    return release, generation


def _select_sports(sports):
    selected = tuple(dict.fromkeys(sports))
    if not selected or any(sport not in SPORTS for sport in selected):
        raise StateError("Select at least one valid sport archive")
    return selected


def _download_selected(store, data, entries, sports):
    data.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=data) as tmp:
        for sport in sports:
            obj = store.read(archive_key(sport))
            entry = entries[sport]
            if obj.generation != entry["generation"] or obj.body is None or digest(obj.body) != entry["sha256"]:
                raise StateError("Private archive differs from its published release")
            (Path(tmp) / name(sport)).write_bytes(obj.body)
        for sport in sports:
            (Path(tmp) / name(sport)).replace(data / name(sport))


def download_archives(store, data, *, resume=False, sports=SPORTS):
    selected = _select_sports(sports)
    obj = store.read(RELEASE)
    if obj.body is None:
        raise StateError("Seed both private sport archives before acquisition")
    release, generation = json.loads(obj.body), obj.generation
    recovered = "pending" in release
    if recovered:
        if not resume:
            raise StateError("A verified archive promotion is still pending")
        release, generation = _finish(store, release, generation)
        to_download = SPORTS
    else:
        to_download = selected
    entries = release["archives"]
    _download_selected(store, data, entries, to_download)
    return dict(generation=generation, archives=entries, recovered=recovered)


def ensure_archives(store, data, manifest, *, sports=SPORTS):
    selected = _select_sports(sports)
    entries = manifest["archives"]
    missing = []
    for sport in selected:
        path = data / name(sport)
        if not path.is_file() or digest(path.read_bytes()) != entries[sport]["sha256"]:
            missing.append(sport)
    if missing:
        _download_selected(store, data, entries, tuple(missing))


def download_verification_baseline(store, data, candidates):
    """Read the published predecessors for changed sports, or the pair for a bootstrap."""
    receipt = store.read(RELEASE)
    if not receipt.body:
        raise StateError("Published archives are unavailable for data verification")
    release = json.loads(receipt.body)
    if "pending" in release:
        raise StateError("Archive promotion is pending during data verification")
    entries = release["archives"]
    changed = tuple(sport for sport in SPORTS if candidates[sport] != entries[sport]["sha256"])
    _download_selected(store, data, entries, changed or SPORTS)


def stage_verified_archives(store, data, manifest):
    """Save exactly the tested bytes against the pair downloaded at the start of this run."""
    entries, candidates = manifest["archives"], manifest["candidates"]
    changed = {sport: candidates[sport] for sport in SPORTS if candidates[sport] != entries[sport]["sha256"]}
    pending = {}
    release = store.read(RELEASE)
    if release.generation != manifest["generation"] or json.loads(release.body) != {"archives": entries}:
        raise StateError("Archive release generation changed before promotion")
    for sport in SPORTS:
        base = store.read(archive_key(sport))
        if base.generation != entries[sport]["generation"]:
            raise StateError("Named archive generation changed before promotion")
        body = (data / name(sport)).read_bytes()
        if digest(body) != candidates[sport]:
            raise StateError("Local archive changed after staging")
        if sport in changed:
            key = _candidate(release.generation, sport, changed[sport])
            obj = store.read(key)
            generation = obj.generation
            if obj.body is None:
                generation = store.write(key, body, 0)
            elif obj.body != body:
                raise StateError("Private candidate digest mismatch")
            pending[sport] = dict(sha256=changed[sport], key=key, generation=generation)
    return dict(generation=release.generation, archives=entries, pending=pending)


def promote_staged(store, prepared):
    """Resume exactly this persisted promotion, including a crash after the final receipt write."""
    claim = {"archives": prepared["archives"], "pending": prepared["pending"]}
    obj = store.read(RELEASE)
    receipt = json.loads(obj.body)
    if receipt == {"archives": prepared["archives"]} and obj.generation == prepared["generation"]:
        if not claim["pending"]:
            return _release_id(receipt["archives"])
        generation = store.write(RELEASE, _json(claim), obj.generation)
    elif receipt == claim:
        generation = obj.generation
    else:
        for sport in SPORTS:
            entry = receipt.get("archives", {}).get(sport)
            expected = claim["pending"].get(sport, claim["archives"][sport])
            if ("pending" in receipt or not entry or entry["sha256"] != expected["sha256"]
                    or (sport not in claim["pending"] and entry != expected)):
                raise StateError("A different archive release superseded this promotion")
        return _release_id(receipt["archives"])
    finished, _ = _finish(store, claim, generation)
    return _release_id(finished["archives"])


def upload_archives(store, data, manifest):
    return promote_staged(store, stage_verified_archives(store, data, manifest))
