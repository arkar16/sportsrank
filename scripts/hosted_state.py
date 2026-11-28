"""Generation-checked private state and pre-transport request accounting."""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from datetime import timezone
from functools import cached_property
import json
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory
from urllib.parse import quote

from cfb.request_meter import RequestBudgets, RequestBudgetExhausted, RequestMeter


MONTH_LIMIT = 3000
RUN_LIMIT = 3
LEDGERS = {"cfb": "state/cfbd_requests.sqlite3", "cbb": "state/cbbd_requests.sqlite3"}


class StateError(RuntimeError):
    """Operational messages safe to include in the job summary."""


@dataclass(frozen=True)
class Stored:
    generation: int = 0
    body: bytes | None = None


class DirectoryStore:
    """Local object namespace with atomic reads and compare-and-swap, including create-only."""
    def __init__(self, directory):
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / "objects.sqlite3"
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS objects(name TEXT PRIMARY KEY,generation INTEGER,body BLOB)")

    def read(self, name):
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT generation,body FROM objects WHERE name=?", (name,)).fetchone()
        return Stored(*row) if row else Stored()

    def write(self, name, body, generation):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT generation FROM objects WHERE name=?", (name,)).fetchone()
            if (row[0] if row else 0) != generation:
                raise StateError("Private object generation changed")
            db.execute("INSERT OR REPLACE INTO objects VALUES (?,?,?)", (name, generation + 1, body))
        return generation + 1

    def discard(self, name, generation):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM objects WHERE name=? AND generation=?", (name, generation))


class GcsStore:
    def __init__(self, bucket, session=None):
        if not re.fullmatch(r"gs://[a-z0-9][a-z0-9.-]+", bucket):
            raise ValueError("A gs:// bucket is required")
        self.bucket = bucket.removeprefix("gs://")
        if session is not None:
            self.session = session

    @cached_property
    def session(self):
        import google.auth
        from google.auth.transport.requests import AuthorizedSession
        credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/devstorage.read_write"])
        return AuthorizedSession(credentials)

    def read(self, name):
        url = f"https://storage.googleapis.com/storage/v1/b/{self.bucket}/o/{quote(name, safe='')}"
        response = self.session.get(url, params={"alt": "media"}, timeout=60, allow_redirects=False)
        if response.status_code == 404:
            return Stored()
        if response.status_code != 200 or not response.headers.get("x-goog-generation", "").isdigit():
            raise StateError("Private object read failed")
        return Stored(int(response.headers["x-goog-generation"]), response.content)

    def write(self, name, body, generation):
        url = f"https://storage.googleapis.com/upload/storage/v1/b/{self.bucket}/o"
        response = self.session.post(url, params={"uploadType": "media", "name": name, "ifGenerationMatch": generation},
                                     headers={"Content-Type": "application/octet-stream"}, data=body,
                                     timeout=60, allow_redirects=False)
        if response.status_code in (409, 412):
            raise StateError("Private object generation changed")
        if response.status_code not in (200, 201):
            raise StateError("Private object write failed")
        return int(response.json()["generation"])

    def discard(self, name, generation):
        url = f"https://storage.googleapis.com/storage/v1/b/{self.bucket}/o/{quote(name, safe='')}"
        response = self.session.delete(url, params={"ifGenerationMatch": generation}, timeout=60, allow_redirects=False)
        if response.status_code not in (204, 404, 412):
            raise StateError("Private staging cleanup failed")


def ledger_usage(body, month):
    if body is None:
        return 0
    with closing(sqlite3.connect(":memory:")) as db:
        db.deserialize(body)
        return db.execute("SELECT coalesce(sum(budget_impact),0) FROM request_audit WHERE month=?", (month,)).fetchone()[0]


def seed_ledger(store, path, sport, force=False):
    dest = store.read(LEDGERS[sport])
    if dest.generation and not force:
        raise StateError("Request ledger already exists")
    # Use SQLite backup so a live WAL is included without modifying the owner's ledger.
    with TemporaryDirectory() as tmp:
        copy = Path(tmp) / "seed.sqlite3"
        with (closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)) as src,
              closing(sqlite3.connect(copy)) as db):
            if (src.execute("PRAGMA quick_check").fetchone()[0] != "ok" or
                    not src.execute("SELECT 1 FROM sqlite_master WHERE name='request_audit'").fetchone()):
                raise StateError("Invalid request audit seed")
            src.backup(db)
            db.execute("PRAGMA journal_mode=DELETE")
        RequestMeter(copy)  # Includes compatibility migrations for earlier audit files.
        with closing(sqlite3.connect(copy)) as db:
            if db.execute("""SELECT 1 FROM request_audit WHERE budget_impact NOT IN (0,1)
                         OR budget_impact IS NULL OR length(month)!=7 LIMIT 1""").fetchone():
                raise StateError("Invalid request audit charges")
        store.write(LEDGERS[sport], copy.read_bytes(), dest.generation)


class HostedMeter:
    """The account reservation and sport ledger both reach durable storage before HTTP."""
    def __init__(self, store, directory, sport, clock):
        self.store, self.sport, self.clock = store, sport, clock
        self.calls = 0
        self.path = Path(directory) / (sport + "-meter.sqlite3")
        self.object = store.read(LEDGERS[sport])
        if self.object.body is not None:
            self.path.write_bytes(self.object.body)
        elif sport == "cfb":
            raise StateError("Seed the authoritative football request ledger before acquisition")
        self.generation = self.object.generation
        self.local = RequestMeter(self.path, RequestBudgets(MONTH_LIMIT, MONTH_LIMIT, MONTH_LIMIT),
                                  lambda: self.reserved_at)

    def _persist(self):
        self.generation = self.store.write(LEDGERS[self.sport], self.path.read_bytes(), self.generation)

    def execute(self, endpoint, year, transport):
        if self.calls >= RUN_LIMIT:
            raise RequestBudgetExhausted("Per-sport run limit reached")
        self.reserved_at = self.clock().astimezone(timezone.utc)
        month = self.reserved_at.strftime("%Y-%m")
        key = f"state/quota/{month}.json"
        slot = self.store.read(key)
        # Old seeds and charged interruptions also count toward the shared token's limit.
        charges = json.loads(slot.body) if slot.body is not None else {"cfb": 0, "cbb": 0}
        for sport, name in LEDGERS.items():
            ledger = self.store.read(name)
            if sport == "cfb" and ledger.body is None:
                raise StateError("Seed the authoritative football request ledger before acquisition")
            charges[sport] = max(charges[sport], ledger_usage(ledger.body, month))
        if sum(charges.values()) >= MONTH_LIMIT:
            raise RequestBudgetExhausted("Shared monthly request limit reached")
        charges[self.sport] += 1
        self.store.write(key, json.dumps(charges).encode(), slot.generation)
        self.calls += 1

        def reserved_transport():
            self._persist()
            return transport()

        try:
            return self.local.execute(endpoint=endpoint, season=year, purpose="scheduled",
                                      cache_decision="refresh", transport=reserved_transport)
        finally:
            self._persist()
