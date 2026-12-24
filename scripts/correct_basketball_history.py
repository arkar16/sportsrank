"""Repair finished men's basketball seasons and replay what depends on them.

Applies the manifest-pinned duplicate game aliases in ``scripts/cbb_repair_manifest.json``,
marks the 315 NCAA-round-tagged 2003–2007 tournament games as neutral-site, binds the
1950 champion City College of New York to ``provider_id=393`` (with slug ``393``),
restores the 1,342 missing pre-1997 D-I team-seasons with verified conference
affiliations from ``cbb/historical_conferences.csv``, clears stale finished-season
cached conference metadata, and replays all seasons with frozen ``CORS v1.1.0``.

Active-season issued spreads, picks, editions, NET snapshots, and update timestamps
keep their values. ``--db`` repairs one local basketball archive in place. Without it,
the current private pair is downloaded to ``--data``, basketball is repaired there,
and a manifest is written for ``scripts/hosted_update.py --upload-archives``. This
script never writes to the private store.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import csv
from datetime import datetime
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import zlib

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cbb import cors_v1
from scripts import hosted_archives
from scripts.archive_doctor import describe, diagnose
from scripts.hosted_cbb_repair import MANIFEST, apply_aliases
from scripts.hosted_state import DirectoryStore, GcsStore
from web.archive import _live_window, _scaled
from web.archive_basketball import rankings_before_corrections, replay_inputs, season_inputs, store_replay

ROOT = Path(__file__).resolve().parents[1]
HISTORICAL_CONFERENCES = ROOT / "cbb/historical_conferences.csv"


def load_historical_conferences(path: Path = HISTORICAL_CONFERENCES) -> dict[tuple[int, str], str]:
    """Load verified (ending_year, canonical_school) -> conference affiliations."""
    mapping: dict[tuple[int, str], str] = {}
    with path.open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            year = int(row["season"])
            school = row["school"].strip()
            conference = row["conference"].strip()
            if not school or not conference or conference in ("—", "Unassigned"):
                raise ValueError(f"Invalid historical conference row: {row!r}")
            key = (year, school)
            if key in mapping:
                raise ValueError(f"Duplicate historical conference entry for {key}")
            mapping[key] = conference
    return mapping


def _bind_1950_ccny(db: sqlite3.Connection) -> int:
    """Bind the unbound 1950 champion City College of New York to verified provider_id=393."""
    champion = db.execute(
        """
        SELECT school_id FROM schools JOIN ncaa_champions ON canonical_name=winner
        WHERE year=1950 AND provider_id IS NULL
        """
    ).fetchone()
    if not champion:
        raise ValueError("Expected an unbound 1950 champion")
    (school_id,) = champion
    sides = dict(
        db.execute(
            """
            SELECT provider_game_id, home_school_id=? FROM games
            WHERE year=1950 AND ? IN (home_school_id, away_school_id) AND home_score IS NOT NULL
            """,
            (school_id, school_id),
        )
    )
    blob_row = db.execute(
        """
        SELECT data_zlib FROM provenance_blobs
        WHERE path='/cbb/seasons/1950/excitement/baselines-v1.csv'
        """
    ).fetchone()
    if blob_row is None:
        raise ValueError("Missing 1950 baseline ledger for champion verification")
    ids = [
        (r["game"], r["home_id" if sides[r["game"]] else "away_id"])
        for r in csv.DictReader(io.StringIO(zlib.decompress(blob_row[0]).decode()))
        if r["game"] in sides
    ]
    if (
        not sides
        or len(ids) != len(sides)
        or dict(ids) != dict.fromkeys(sides, "393")
        or db.execute("SELECT 1 FROM schools WHERE provider_id=393").fetchone()
    ):
        raise ValueError("Ambiguous identity for the 1950 champion")
    db.execute("UPDATE schools SET provider_id=393, slug='393' WHERE school_id=?", (school_id,))
    return int(school_id)


def _restore_rosters(
    db: sqlite3.Connection,
    conferences: dict[tuple[int, str], str],
    ccny_school_id: int | None,
) -> list[tuple[int, str, str]]:
    """Admit missing pre-1997 D-I teams with >=14 completed appearances (plus 1950 CCNY)."""
    candidates = db.execute(
        """
        WITH appearances AS (
            SELECT year, home_school_id AS school_id, home_division AS division FROM games
            WHERE year < 1997 AND home_score IS NOT NULL
            UNION ALL
            SELECT year, away_school_id, away_division FROM games
            WHERE year < 1997 AND away_score IS NOT NULL
        )
        SELECT year, c.checkpoint_id, s.school_id, s.canonical_name FROM appearances a
        JOIN schools s USING(school_id) JOIN checkpoints c USING(year)
        LEFT JOIN rankings r ON r.checkpoint_id=c.checkpoint_id AND r.school_id=s.school_id
        WHERE c.code='W0' AND r.school_id IS NULL AND s.provider_id IS NOT NULL
          AND (division!='non-d1' OR (year=1950 AND s.school_id=?))
        GROUP BY year, s.school_id HAVING count(*) >= 14
        ORDER BY year, s.school_id
        """,
        (ccny_school_id if ccny_school_id is not None else -1,),
    ).fetchall()

    conf_ids = {
        name: int(conf_id)
        for conf_id, name in db.execute("SELECT conf_id, name FROM conferences")
    }
    restored: list[tuple[int, str, str]] = []
    inserts: list[tuple[int, int, int]] = []
    for year, cp_id, school_id, school_name in candidates:
        conf_name = conferences.get((int(year), str(school_name)))
        if not conf_name or conf_name in ("—", "Unassigned"):
            raise ValueError(f"Missing verified conference affiliation for {year} {school_name}")
        conf_id = conf_ids.get(conf_name)
        if conf_id is None:
            db.execute("INSERT OR IGNORE INTO conferences(name) VALUES (?)", (conf_name,))
            conf_id = int(db.execute("SELECT conf_id FROM conferences WHERE name=?", (conf_name,)).fetchone()[0])
            conf_ids[conf_name] = conf_id
        inserts.append((int(cp_id), int(school_id), conf_id))
        restored.append((int(year), str(school_name), conf_name))

    db.executemany(
        """
        INSERT INTO rankings(checkpoint_id, school_id, rank, rating, record_text, conf_id)
        VALUES (?, ?, 0, 0, '0–0', ?)
        """,
        inserts,
    )
    return restored


def _reconcile_checkpoints(db: sqlite3.Connection, model: dict, *, is_active: bool) -> int:
    """Align finished-season checkpoint boundaries when restored games extend the final week."""
    year = int(model["season"])
    cps = {r["code"]: r for r in db.execute("SELECT * FROM checkpoints WHERE year=?", (year,))}
    live = model.get("live_window")
    by_code = {
        ("LIVE" if live and cp["cutoff_utc"] == live[1].isoformat() else f"W{cp['week']}"): cp
        for cp in model["rankings"]
    }
    if "FINAL" in cps:
        by_code["FINAL"] = next(c for c in model["rankings"] if c["cutoff_utc"] == model["final_cutoff_utc"])
    dropped = cps.keys() - by_code.keys()
    if dropped:
        raise ValueError(f"Missing replay checkpoint(s) for {year}: {sorted(dropped)}")

    changes = 0
    if is_active:
        for code in sorted(cps):
            if datetime.fromisoformat(cps[code]["cutoff_utc"]) != datetime.fromisoformat(by_code[code]["cutoff_utc"]):
                raise ValueError(f"Active basketball checkpoint boundary shifted for {year}/{code}")
        return 0

    for code in sorted(by_code.keys() - cps.keys()):
        if not code.startswith("W"):
            raise ValueError(f"Unexpected new non-weekly checkpoint {year}/{code}")
        cp = by_code[code]
        db.execute(
            """
            INSERT INTO checkpoints(year, code, label, sort_order, cutoff_utc, updated_at, model_version)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (year, code, f"Week {cp['week']}", int(cp["week"]), cp["cutoff_utc"], cp["cutoff_utc"], cors_v1.VERSION),
        )
        changes += 1

    for code in sorted(cps.keys() & by_code.keys()):
        old_cutoff = cps[code]["cutoff_utc"]
        new_cutoff = by_code[code]["cutoff_utc"]
        if datetime.fromisoformat(old_cutoff) != datetime.fromisoformat(new_cutoff):
            db.execute(
                "UPDATE checkpoints SET cutoff_utc=? WHERE checkpoint_id=?",
                (new_cutoff, cps[code]["checkpoint_id"]),
            )
            changes += 1
    return changes


def _update_finished_spreads(db: sqlite3.Connection, model: dict) -> int:
    year = int(model["season"])
    ids = dict(db.execute("SELECT provider_game_id, game_id FROM games WHERE year=?", (year,)))
    updates = [
        (-_scaled(g["home_margin"], 100), ids[str(g["game_id"])])
        for g in model["forecasts"]
        if g.get("home_margin") is not None and str(g["game_id"]) in ids
    ]
    if not updates:
        return 0
    db.executemany(
        "UPDATE games SET home_handicap=? WHERE game_id=?",
        updates,
    )
    return len(updates)


def _refresh_meta_counts(db: sqlite3.Connection) -> None:
    counts = {
        "schools": db.execute("SELECT COUNT(*) FROM schools").fetchone()[0],
        "games": db.execute("SELECT COUNT(*) FROM games").fetchone()[0],
        "checkpoints": db.execute("SELECT COUNT(*) FROM checkpoints").fetchone()[0],
        "rankings": db.execute("SELECT COUNT(*) FROM rankings").fetchone()[0],
        "games_with_deltas": db.execute(
            "SELECT COUNT(*) FROM games WHERE home_cors_delta IS NOT NULL"
        ).fetchone()[0],
    }
    db.executemany(
        "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
        [(k, str(v)) for k, v in counts.items()],
    )


def correct(
    path: Path,
    conferences: dict[tuple[int, str], str] | None = None,
    *,
    aliases: list[dict] | None = None,
    ncaa_years: tuple[int, ...] = tuple(range(2003, 2008)),
    expected_ncaa_per_year: int | None = 63,
    bind_ccny: bool = True,
) -> dict:
    """Repair one basketball archive atomically. Replaces ``path`` only after all checks pass."""
    conf_map = load_historical_conferences() if conferences is None else conferences
    alias_list = MANIFEST["aliases"] if aliases is None else aliases
    staged = path.with_name(path.name + ".correcting")
    shutil.copyfile(path, staged)
    try:
        with closing(sqlite3.connect(staged)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            meta = dict(db.execute("SELECT key, value FROM meta").fetchall())
            if meta.get("sport_slug") != "cbb":
                raise ValueError(f"Expected a basketball archive, got sport_slug={meta.get('sport_slug')!r}")
            active = int(meta["current_season"])
            preserved_updated_at = meta.get("updated_at", "")
            preserved_seasons = db.execute("SELECT updated_at, year FROM seasons").fetchall()
            preserved_latest = {
                int(r["year"]): r["latest_checkpoint"]
                for r in db.execute("SELECT year, latest_checkpoint FROM seasons")
            }

            removed_aliases = apply_aliases(db, alias_list)

            courts: dict[int, int] = {}
            if ncaa_years:
                placeholders = ",".join("?" for _ in ncaa_years)
                courts = dict(
                    db.execute(
                        f"""
                        SELECT year, count(*) FROM games
                        WHERE year IN ({placeholders})
                          AND ncaa_round != '' AND neutral_site = 0 AND home_score IS NOT NULL
                        GROUP BY year
                        """,
                        ncaa_years,
                    )
                )
                if expected_ncaa_per_year is not None:
                    expected = dict.fromkeys(ncaa_years, expected_ncaa_per_year)
                    if courts != expected:
                        raise ValueError(f"Unexpected NCAA site coverage {courts}, expected {expected}")
                db.execute(
                    f"""
                    UPDATE games SET neutral_site = 1
                    WHERE year IN ({placeholders})
                      AND ncaa_round != '' AND home_score IS NOT NULL
                    """,
                    ncaa_years,
                )

            ccny_school_id = _bind_1950_ccny(db) if bind_ccny else None
            restored = _restore_rosters(db, conf_map, ccny_school_id)

            db.execute(
                "UPDATE games SET home_cors_delta=NULL, away_cors_delta=NULL WHERE year < ?",
                (active,),
            )
            db.execute("DELETE FROM conference_year_meta WHERE year < ?", (active,))

            live = db.execute(
                "SELECT cutoff_utc FROM checkpoints WHERE year=? AND code='LIVE'", (active,)
            ).fetchone()
            window = _live_window(db, active, datetime.fromisoformat(live[0])) if live else None
            through = datetime.fromisoformat(
                db.execute(
                    "SELECT max(cutoff_utc) FROM checkpoints WHERE year=? AND code LIKE 'W%'",
                    (active,),
                ).fetchone()[0]
            )
            impact_limit = db.execute("SELECT value FROM meta WHERE key='latest_fit_cutoff'").fetchone()
            issued_rankings = rankings_before_corrections(db)
            inputs = season_inputs(db, active=active, live_window=window)

            seasons_replayed = 0
            updated_rankings = 0
            updated_deltas = 0
            checkpoint_changes = 0
            spreads_updated = 0
            for model in replay_inputs(inputs, active=active, live_window=window, through=through):
                year = int(model["season"])
                is_active = year == active
                checkpoint_changes += _reconcile_checkpoints(db, model, is_active=is_active)
                cutoff = impact_limit[0] if is_active and impact_limit else None
                nr, nd = store_replay(
                    db,
                    model,
                    impact_cutoff=cutoff,
                    issued_rankings=issued_rankings,
                )
                if not is_active:
                    spreads_updated += _update_finished_spreads(db, model)
                    db.execute(
                        "UPDATE seasons SET latest_checkpoint=? WHERE year=?",
                        (preserved_latest[year], year),
                    )
                updated_rankings += nr
                updated_deltas += nd
                seasons_replayed += 1

            db.executemany("UPDATE seasons SET updated_at=? WHERE year=?", preserved_seasons)
            db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('updated_at', ?)", (preserved_updated_at,))
            _refresh_meta_counts(db)

            fk_errors = db.execute("PRAGMA foreign_key_check").fetchall()
            if fk_errors:
                raise ValueError(f"Repaired archive failed foreign_key_check: {fk_errors[:5]}")
            qc = db.execute("PRAGMA quick_check").fetchall()
            if [tuple(r) for r in qc] != [("ok",)]:
                raise ValueError(f"Repaired archive failed quick_check: {qc}")
            unassigned = db.execute(
                """
                SELECT COUNT(*) FROM rankings r
                JOIN checkpoints c USING(checkpoint_id)
                WHERE c.code='W0' AND c.year < 1997 AND r.conf_id=0
                """
            ).fetchone()[0]
            if unassigned:
                raise ValueError(f"Found {unassigned} pre-1997 W0 rows with unassigned conference")
            doctor = diagnose(db)
            if not doctor["ok"]:
                raise ValueError(
                    "Archive doctor failed: " + ", ".join(map(describe, doctor["errors"]))
                )

        os.replace(staged, path)
        return {
            "aliases_removed": len(removed_aliases),
            "ncaa_neutral_updated": sum(courts.values()),
            "rosters_restored": len(restored),
            "seasons_replayed": seasons_replayed,
            "checkpoint_changes": checkpoint_changes,
            "updated_rankings": updated_rankings,
            "updated_deltas": updated_deltas,
            "spreads_updated": spreads_updated,
            "archive_doctor_errors": 0,
        }
    finally:
        staged.unlink(missing_ok=True)


def prepare(store, data: Path, manifest_path: Path) -> dict:
    """Download the published pair, repair basketball, and write a promotion manifest."""
    manifest = hosted_archives.download_archives(store, data)
    result = correct(data / hosted_archives.name("cbb"))
    manifest["candidates"] = {
        sport: hosted_archives.digest((data / hosted_archives.name(sport)).read_bytes())
        for sport in hosted_archives.SPORTS
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest))
    return dict(result, basketball=manifest["candidates"]["cbb"])


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--db", type=Path, help="repair this local basketball archive in place")
    source.add_argument("--bucket", default="gs://sportsrank-private-inputs")
    source.add_argument("--state-dir", type=Path, help="use a local object store instead of the bucket")
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--archive-manifest", type=Path, default=Path(".sportsrank/hosted/archives.json"))
    args = parser.parse_args(argv)
    if args.db:
        result = correct(args.db)
    else:
        store = DirectoryStore(args.state_dir) if args.state_dir else GcsStore(args.bucket)
        result = prepare(store, args.data, args.archive_manifest)
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
