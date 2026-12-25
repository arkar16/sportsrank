"""Verify the offline release once, then deliver its exact bytes to the data publisher."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import gzip
import hashlib
import io
import json
import os
import re
import shutil
from pathlib import Path
import sqlite3
import subprocess
import sys
from contextlib import closing
from tempfile import NamedTemporaryFile, TemporaryDirectory

from scripts import hosted_archives
from scripts.hosted_state import DirectoryStore, GcsStore, StateError
from web.release_binding import candidate_id, published_id

PUBLIC_DB = Path(".sportsrank/web/sportsrank.sqlite3")
BINDING = Path("web/_release_binding.json")
PREFIX = "state/verified-web/"
SPORTS = hosted_archives.SPORTS


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _require_contained(root: Path, relative: Path) -> Path:
    if root.is_symlink():
        raise StateError(f"Symlink workspace root is forbidden: {root}")
    if relative.is_absolute():
        raise StateError(f"Absolute workspace path is forbidden: {relative}")
    resolved_root = root.resolve()
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise StateError(f"Symlink release path is forbidden: {current}")
        if not current.resolve().is_relative_to(resolved_root):
            raise StateError(f"Release path escapes workspace: {current}")
    return root / relative


def embedded_id(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        return db.execute("SELECT value FROM meta WHERE key='release_id'").fetchone()[0]


def hashes(data):
    return {sport: file_hash(data / hosted_archives.name(sport)) for sport in SPORTS}


def verified_object(store, key, body):
    existing = store.read(key)
    if existing.body is None:
        try:
            return store.write(key, body, 0)
        except StateError:
            existing = store.read(key)
    if existing.body != body:
        raise StateError("Conflicting verified publication artifact")
    return existing.generation


def _verify_current_ratings(data, baseline):
    """Independently fit each changed sport from genesis before sealing a data-only release."""
    from web.archive import _live_window, _open_archive, _read_cfb_inputs, _scaled

    for sport in SPORTS:
        path = data / hosted_archives.name(sport)
        previous = baseline / path.name
        if not previous.exists() or file_hash(previous) == file_hash(path):
            continue
        with closing(_open_archive(path, sport)) as db:
            year = int(db.execute("SELECT value FROM meta WHERE key='current_season'").fetchone()[0])
            cpid, code, stamp = db.execute("""
                SELECT checkpoint_id,code,cutoff_utc FROM checkpoints JOIN seasons USING(year)
                WHERE year=? AND code=latest_checkpoint
            """, (year,)).fetchone()
            actual = [tuple(r) for r in db.execute("""
                SELECT rank,canonical_name,rating FROM rankings JOIN schools USING(school_id)
                WHERE checkpoint_id=? ORDER BY rank,canonical_name
            """, (cpid,))]
            if sport == "cfb":
                from cfb.cors_v1 import replay_seasons
                models, _ = replay_seasons(_read_cfb_inputs(db))
                model = models[-1]
                if code == "PRESEASON":
                    rows = model.preseason
                elif code == "FINAL":
                    rows = (
                        model.final_ranking
                        if model.final_ranking is not None
                        else model.weekly_rankings[model.max_completed_week]
                    )
                else:
                    rows = model.weekly_rankings[int(code[1:])]
                expected = [(int(r["rank"]), r["school"], _scaled(r["cors"], 100)) for r in rows]
            else:
                from web.archive_basketball import _hundredths, replay_inputs, season_inputs
                cutoff = datetime.fromisoformat(stamp)
                window = _live_window(db, year, cutoff) if code == "LIVE" else None
                inputs = season_inputs(db, active=year, live_window=window)
                models = replay_inputs(inputs, active=year, live_window=window, through=cutoff)
                model = next(m for m in models if m["season"] == year)
                rows = next(c["rows"] for c in model["rankings"] if datetime.fromisoformat(c["cutoff_utc"]) == cutoff)
                expected = [(r["rank"], r["school"], _hundredths(r["cors"])) for r in rows]
            if not actual or actual != sorted(expected):
                raise StateError(f"{sport} {year} {code} ratings differ from full replay")


def build_and_check(root, candidate, *, mode=None, baseline_data=None):
    output = root / PUBLIC_DB
    env = {key: value for key, value in os.environ.items() if key not in ("CFBD_API", "CFBD_API_KEY", "CFBD_PRED_API")}
    mode = mode if mode is not None else (env.get("SPORTSRANK_VERIFY_MODE", "full").strip() or "full")
    env["SPORTSRANK_VERIFY_MODE"] = mode
    if mode == "full":
        gate = ["bash", "scripts/verify_private_release.sh"]
    elif mode == "data":
        gate = ["bash", "scripts/verify_data_release.sh"]
        env["SPORTSRANK_EXPECTED_RELEASE_ID"] = candidate
        if baseline_data is not None:
            env["SPORTSRANK_BASELINE_DATA"] = str(baseline_data.resolve())
    else:
        raise StateError(f"Unsupported verification mode: {mode}")
    # The full private suite already replays both archives. The scheduled data
    # gate can run its independent fit alongside export on the worker's second CPU.
    with ThreadPoolExecutor(max_workers=1) as pool:
        replay = None
        if mode == "data" and baseline_data is not None:
            replay = pool.submit(_verify_current_ratings, root / "data", baseline_data)
        subprocess.run([sys.executable, "-m", "web", "export", "--data", "data", "--site", "website",
                        "--output", str(output), "--release-id", candidate], cwd=root, env=env, check=True)
        subprocess.run(gate, cwd=root, env=env, check=True)
        if replay is not None:
            replay.result()


def seal(store, root, revision, expected, *, verify=build_and_check):
    """Only publish a receipt after every gate accepts this exact input and serving database."""
    root = Path(root)
    data = _require_contained(root, Path("data"))
    output = _require_contained(root, PUBLIC_DB)
    candidate = candidate_id(revision, expected)
    if hashes(data) != expected:
        raise StateError("Private inputs differ from the staged candidates")
    if os.environ.get("SPORTSRANK_VERIFY_MODE", "").strip() == "data":
        with TemporaryDirectory(dir=data.parent) as directory:
            baseline = Path(directory)
            hosted_archives.download_verification_baseline(store, baseline, expected)
            verify(root, candidate, baseline_data=baseline)
    else:
        verify(root, candidate)
    _require_contained(root, PUBLIC_DB)
    if embedded_id(output) != candidate or hashes(data) != expected:
        raise StateError("Release changed during verification")
    receipt_key = PREFIX + candidate + ".json"
    if store.read(receipt_key).body is not None:
        return candidate
    with NamedTemporaryFile(dir=output.parent) as tmp:
        with output.open("rb") as src, gzip.GzipFile(fileobj=tmp, mode="wb", filename="", compresslevel=1, mtime=0) as dst:
            shutil.copyfileobj(src, dst, 1024 * 1024)
        tmp.seek(0)
        packed = tmp.read()
    digest = file_hash(output)
    blob = PREFIX + "objects/" + digest + ".sqlite3.gz"
    generation = verified_object(store, blob, packed)
    receipt = dict(candidate=candidate, database_sha256=digest, generation=generation)
    old = store.read(receipt_key)
    # Two valid exports have different built_at timestamps. Keep the first verified artifact.
    if old.body is None:
        try:
            store.write(receipt_key, json.dumps(receipt, sort_keys=True).encode(), 0)
        except StateError:
            old = store.read(receipt_key)
            if old.body is None:
                raise
    return candidate


def restore(store, root, revision, entries, expected_pair):
    """Bind the verified bytes to their final generations without modifying the database."""
    binding = dict(revision=revision, archives=entries)
    candidate = candidate_id(revision, {sport: entries[sport]["sha256"] for sport in SPORTS})
    release = published_id(binding, candidate)
    if release != f"{revision}-{expected_pair}":
        raise StateError("Requested archive generations differ from this release")
    record = store.read(PREFIX + candidate + ".json")
    if record.body is None:
        raise StateError("No verified serving release for this source and archive pair")
    receipt = json.loads(record.body)
    digest = receipt["database_sha256"]
    if receipt["candidate"] != candidate or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise StateError("Invalid verified release receipt")
    packed = store.read(PREFIX + "objects/" + digest + ".sqlite3.gz")
    if packed.body is None or packed.generation != receipt["generation"]:
        raise StateError("Verified release object changed")
    root = Path(root)
    output = _require_contained(root, PUBLIC_DB)
    binding_file = _require_contained(root, BINDING)
    output.parent.mkdir(exist_ok=True, parents=True)
    binding_file.parent.mkdir(exist_ok=True, parents=True)
    with NamedTemporaryFile(dir=output.parent, delete=False) as temp:
        path = Path(temp.name)
    binding_temp = None
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(packed.body)) as src, path.open("wb") as dst:
            shutil.copyfileobj(src, dst, 1024 * 1024)
        if file_hash(path) != digest or published_id(binding, embedded_id(path)) != release:
            raise StateError("Serving bytes differ from the verified release")
        with NamedTemporaryFile(dir=binding_file.parent, mode="w", encoding="utf-8", delete=False) as handle:
            binding_temp = Path(handle.name)
            handle.write(json.dumps(binding, sort_keys=True))
        _require_contained(root, PUBLIC_DB)
        _require_contained(root, BINDING)
        os.replace(path, output)
        os.replace(binding_temp, binding_file)
    finally:
        path.unlink(missing_ok=True)
        if binding_temp is not None:
            binding_temp.unlink(missing_ok=True)
    return release


def acknowledge(store, revision, entries, expected_pair):
    """Keep the latest handoff available for retries and discard the previous published handoff."""
    candidate = candidate_id(revision, {s: entries[s]["sha256"] for s in SPORTS})
    if published_id(dict(revision=revision, archives=entries), candidate) != f"{revision}-{expected_pair}":
        raise StateError("Refusing to acknowledge a different archive pair")
    latest_key = PREFIX + "published.json"
    previous = store.read(latest_key)
    current = json.dumps(candidate).encode()
    if previous.body == current:
        return
    store.write(latest_key, current, previous.generation)
    if previous.body is None:
        return
    old = json.loads(previous.body)
    if not re.fullmatch(r"candidate-[0-9a-f]{64}", old):
        raise StateError("Invalid previous publication record")
    receipt_key = PREFIX + old + ".json"
    record = store.read(receipt_key)
    if record.body:
        receipt = json.loads(record.body)
        digest = receipt["database_sha256"]
        if receipt["candidate"] != old or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise StateError("Invalid previous publication receipt")
        store.discard(PREFIX + "objects/" + digest + ".sqlite3.gz", receipt["generation"])
        store.discard(receipt_key, record.generation)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path)
    parser.add_argument("--revision", required=True)
    modes = parser.add_subparsers(dest="mode", required=True)
    save = modes.add_parser("seal")
    save.add_argument("--manifest", type=Path, default=Path(".sportsrank/hosted/archives.json"))
    for name in ("restore", "acknowledge"):
        modes.add_parser(name).add_argument("--archive-pair", required=True)
    args = parser.parse_args()
    store = DirectoryStore(args.state_dir) if args.state_dir else GcsStore("gs://sportsrank-private-inputs")
    root = Path.cwd()
    if args.mode == "seal":
        print(seal(store, root, args.revision, json.loads(args.manifest.read_bytes())["candidates"]))
    else:
        obj = store.read(hosted_archives.RELEASE)
        if obj.body is None:
            raise StateError("Published archives are unavailable")
        published = json.loads(obj.body)
        if "pending" in published:
            raise StateError("Archive promotion is pending")
        if args.mode == "restore":
            print(restore(store, root, args.revision, published["archives"], args.archive_pair))
        else:
            acknowledge(store, args.revision, published["archives"], args.archive_pair)


if __name__ == "__main__":
    main()
