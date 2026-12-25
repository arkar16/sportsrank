"""Disposable, private pre-season state. Only archive updates may resume a fit."""

from hashlib import sha256
import json
import logging
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import NamedTemporaryFile
import zoneinfo

import numpy as np


def cache_path(archive):
    return archive.with_name(archive.name + "-carryover.json")


def _model(sport):
    from . import archive
    if sport == "cbb":
        from cbb import cors_v1, replay, source
        from . import archive_basketball
        modules = (archive, archive_basketball, cors_v1, replay, source)
    else:
        from cfb import cors_v1
        from . import archive_football
        modules = (archive, archive_football, cors_v1)

    # Include the input adapters, frozen parameters and the BLAS/LAPACK build
    # and instruction set. A model version label alone can outlive a code edit.
    yield Path(__file__).read_bytes()
    for module in modules:
        yield Path(module.__file__).read_bytes()
        yield repr([(k, v) for k, v in vars(module).items() if k.isupper() and type(v) in (int, float)]).encode()
    yield repr((sys.version, sqlite3.sqlite_version, np.__version__, np.show_config(mode="dicts"))).encode()
    yield repr([os.getenv(k) for k in ("OPENBLAS_NUM_THREADS", "OPENBLAS_CORETYPE", "OMP_NUM_THREADS",
                                      "MKL_NUM_THREADS", "MKL_CBWR", "NPY_DISABLE_CPU_FEATURES")]).encode()
    if sport == "cbb":
        # Monday cutoffs and date-only fixtures use the Eastern zone rules.
        for root in zoneinfo.TZPATH:
            zone = Path(root) / "America/New_York"
            if zone.is_file():
                yield zone.read_bytes()
                break
        else:
            from importlib.resources import files
            yield files("tzdata.zoneinfo.America").joinpath("New_York").read_bytes()


def fingerprint(db, sport, year):
    """Hash the actual inputs of season_inputs / _read_cfb_inputs in the writer's snapshot."""
    digest = sha256(f"{sport}/{year}".encode())
    for data in _model(sport):
        digest.update(sha256(data).digest())

    def rows(sql):
        digest.update(sql.encode())
        for row in db.execute(sql, {"year": year}):
            # Typed tuples distinguish NULL, empty text, numbers and raw blobs.
            digest.update(repr(tuple(row)).encode())

    rows("SELECT school_id,canonical_name,provider_id FROM schools ORDER BY school_id")
    rows("SELECT * FROM conferences ORDER BY conf_id")
    rows("SELECT year,is_ranked,is_final,model_version FROM seasons WHERE year<:year ORDER BY year")
    rows("SELECT checkpoint_id,year,code,sort_order FROM checkpoints WHERE year<:year ORDER BY checkpoint_id")
    # Football can fall back to the first checkpoint when PRESEASON and W0 are absent.
    rows("""SELECT r.checkpoint_id,r.school_id,r.conf_id FROM checkpoints c JOIN rankings r USING(checkpoint_id)
            WHERE c.year<:year """ + ("AND c.code='W0' " if sport == "cbb" else "") +
         "ORDER BY r.checkpoint_id,r.school_id")
    rows("""SELECT game_id,year,week,provider_game_id,home_school_id,away_school_id,home_division,away_division,
                   home_score,away_score,neutral_site,game_date,start_utc,date_only,home_handicap
            FROM games WHERE year<:year ORDER BY game_id""")
    if sport == "cfb":
        rows("SELECT * FROM replay_inputs WHERE year<:year ORDER BY year")
        rows("SELECT year,week FROM spread_digests WHERE year<:year ORDER BY year,week")
    else:
        # The per-game identity ledger can override either school's provider ID.
        rows("""SELECT path,data_zlib FROM provenance_blobs JOIN seasons s
                ON path='/cbb/seasons/' || s.year || '/excitement/baselines-v1.csv'
                WHERE s.year<:year ORDER BY s.year""")
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table, key in (("cancelled_games", "game_id"), ("postponed_games", "game_id"),
                           ("late_finals", "provider_game_id"), ("verified_finals", "provider_game_id")):
            if table in tables:
                rows(f"SELECT t.* FROM {table} t JOIN games g USING({key}) WHERE g.year<:year ORDER BY g.game_id")
    return digest.hexdigest()


def _encode(state):
    return json.dumps(state, separators=(",", ":"), allow_nan=False).encode()


class Carryover:
    """Capture before fitting the open season and install only after the archive commits."""

    def __init__(self, db, path, sport, year, full_replay):
        self.path = cache_path(path)
        self.pending = self.state = None
        self.key = fingerprint(db, sport, year)
        if full_replay:
            return
        try:
            saved = json.loads(self.path.read_bytes())
            state = saved["state"]
            if saved["inputs"] == self.key and saved["sha256"] == self._checksum(state):
                self.state = state
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            pass  # Absent, truncated or obsolete. The archive remains authoritative.

    def _checksum(self, state):
        return sha256(self.key.encode() + _encode(state)).hexdigest()

    def capture(self, state):
        self.pending = _encode(dict(inputs=self.key, sha256=self._checksum(state), state=state))

    def save(self):
        if self.pending is None:
            return
        try:
            with NamedTemporaryFile(dir=self.path.parent, delete_on_close=False) as tmp:
                tmp.write(self.pending)
                tmp.close()
                Path(tmp.name).replace(self.path)
        except OSError:
            logging.getLogger(__name__).warning("Could not save season carryover, next update may replay history")
