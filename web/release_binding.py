"""Bind an immutable data release to the archive generations assigned at promotion."""
import hashlib
import json
from pathlib import Path
import re


def candidate_id(revision, hashes):
    values = [hashes[sport] for sport in ("cfb", "cbb")]
    if not re.fullmatch(r"[0-9a-f]{40}", revision) or not all(
            re.fullmatch(r"[0-9a-f]{64}", value) for value in values):
        raise ValueError("Invalid release source or archive hashes")
    return "candidate-" + hashlib.sha256(" ".join([revision, *values]).encode("ascii")).hexdigest()


def published_id(binding, embedded):
    entries = binding["archives"]
    revision = binding["revision"]
    wanted = candidate_id(revision, {sport: entries[sport]["sha256"] for sport in ("cfb", "cbb")})
    generations = [str(entries[sport]["generation"]) for sport in ("cfb", "cbb")]
    if embedded != wanted or not all(re.fullmatch(r"[1-9][0-9]*", value) for value in generations):
        raise ValueError("Public database does not match its verified archive binding")
    return "-".join([revision, *generations])


def bind_if_packaged(app, path: Path):
    if path.is_file():
        try:
            app.release_id = published_id(json.loads(path.read_bytes()), app.release_id)
        except Exception:
            app.close()
            raise
    elif app.release_id.startswith("candidate-"):
        app.close()
        raise ValueError("Verified data release is missing its published archive binding")
    return app
