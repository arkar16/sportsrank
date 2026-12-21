"""Rehearse an archive update or verify the published pair using read-only cloud access."""
import argparse
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, time
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from time import monotonic
from typing import Callable

from scripts import hosted_archives, hosted_update, verified_web_release
from scripts.hosted_state import DirectoryStore, GcsStore, StateError, Stored
from web.release_binding import candidate_id


@dataclass(frozen=True)
class ArchiveReader:
    read: Callable[[str], Stored]


def saved_reader(directory):
    """Read generation-pinned downloads without a Google credential during verification."""
    def read(key):
        path = directory / key
        if not path.is_file():
            return Stored()
        generation = int(path.with_name(path.name + ".generation").read_text().strip())
        if generation <= 0:
            raise StateError("Invalid saved object generation")
        return Stored(generation, path.read_bytes())

    return ArchiveReader(read)


def issued_basketball(path):
    """Read the lines, dated editions and official standings issued before the repair."""
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        picks = set(db.execute("""SELECT g.game_id, g.provider_game_id, g.home_school_id, g.away_school_id,
            g.home_handicap, g.pick_path, p.* FROM games g LEFT JOIN picks p ON p.canonical_path=g.pick_path
            WHERE g.year=2027 AND g.pick_path != ''"""))
        # Many graded and weekly lines have no individual pick URL.
        lines = set(db.execute("""SELECT game_id,home_handicap FROM games WHERE year=2027
            AND home_handicap IS NOT NULL AND (home_score IS NOT NULL OR pick_path!='' OR week<=(
                SELECT max(sort_order) FROM checkpoints WHERE year=2027 AND code LIKE 'W%'))"""))
        editions = set(db.execute("SELECT * FROM editions WHERE season_year=2027"))
        rankings = set(db.execute("""SELECT c.code, r.school_id, r.rank, r.rating, r.record_text,
            r.conf_id, r.mov, r.sos FROM checkpoints c JOIN rankings r USING(checkpoint_id)
            WHERE c.year=2027 AND c.code LIKE 'W%'"""))
        checkpoint = db.execute("SELECT latest_checkpoint FROM seasons WHERE year=2027").fetchone()[0]
    return picks, editions, rankings, checkpoint, lines


def verify_cbb_recovery(reader, root, revision, dates):
    """Rebuild the retained days on local copies and identify each fully verified archive pair."""
    expected = hosted_update.CBB_REPLAY_CHECKPOINTS
    if not dates or list(dates) != sorted(set(dates)) or not set(dates) <= expected.keys():
        raise StateError("Select approved basketball recovery dates in chronological order")
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise StateError("Expected a full source commit for this execution")
    data = root / "data"
    receipt = hosted_archives.download_archives(reader, data, resume=False)
    archive = data / hosted_archives.name("cbb")
    source = receipt["archives"]
    cycles = []
    for day in dates:
        previous_picks, previous_editions, previous_rankings, _, previous_lines = issued_basketball(archive)
        report = hosted_update.run_update("cbb", data=data, store=reader, replay_date=day)
        picks, editions, rankings, checkpoint, lines = issued_basketball(archive)
        if report.get("source_calls", 0) or checkpoint != expected[day]:
            raise StateError(f"Retained basketball update did not produce the expected {expected[day]} checkpoint")
        prior_weeks = {row[0] for row in previous_rankings}
        frozen = {row for row in rankings if row[0] in prior_weeks}
        if not previous_lines <= lines:
            raise StateError("Basketball recovery changed an issued spread")
        if not (previous_picks <= picks and previous_editions <= editions and previous_rankings == frozen):
            raise StateError("Basketball recovery changed an issued pick, dated edition or earlier official ranking")
        hashes = verified_web_release.hashes(data)
        if hashes["cfb"] != source["cfb"]["sha256"]:
            raise StateError("Basketball recovery changed the football archive")
        candidate = candidate_id(revision, hashes)
        verified_web_release.build_and_check(root, candidate, mode="full")
        if verified_web_release.embedded_id(root / verified_web_release.PUBLIC_DB) != candidate or \
                verified_web_release.hashes(data) != hashes:
            raise StateError("Release changed during full recovery verification")
        cycles.append(dict(date=day.isoformat(), checkpoint=checkpoint, verified_candidate=candidate,
                           source_calls=0, preserved_picks=len(previous_picks), preserved_lines=len(previous_lines),
                           preserved_editions=len(previous_editions), frozen_ranking_rows=len(frozen)))
    return dict(source_commit=revision, base_generations={s: e["generation"] for s, e in source.items()},
                cycles=cycles)


def rehearse(reader, root, revision, sport=None, day=None):
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise StateError("Expected a full source commit for this execution")
    now = hosted_update.utcnow()
    if day and day > now.astimezone(hosted_update.EASTERN).date():
        raise StateError("Choose a retained date on or before today")
    started = monotonic()
    data = root / "data"
    receipt = hosted_archives.download_archives(reader, data, resume=False)
    pair = "-".join(str(receipt["archives"][s]["generation"]) for s in hosted_archives.SPORTS)
    release = f"{revision}-{pair}"
    result = {"source_commit": revision, "archive_pair": pair}
    if sport:
        as_of = datetime.combine(day, time(12), tzinfo=hosted_update.EASTERN) if day else now
        result["preview"] = hosted_update.run_update(sport, data=data, store=reader,
                                                      dry_run=True, clock=lambda: as_of)
    else:
        output = root / ".sportsrank/web/sportsrank.sqlite3"
        output.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([sys.executable, "-m", "web", "export", "--data", str(data), "--site", "website",
                        "--output", str(output), "--release-id", release], cwd=root, check=True)
        subprocess.run(["bash", "scripts/verify_private_release.sh"], cwd=root, check=True)
        result.update(verified_release=release, serving_bytes=output.stat().st_size)
    result["elapsed_seconds"] = round(monotonic() - started, 2)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--state-dir", type=Path, help="Use a local archive object store for offline rehearsal")
    inputs.add_argument("--saved-objects", type=Path, help="Read downloaded objects and their .generation files")
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("verify-release", help="Export and verify the selected published archive pair")
    preview = modes.add_parser("preview", help="Dry-run one sport against its retained acquisition")
    preview.add_argument("--sport", required=True, choices=hosted_archives.SPORTS)
    preview.add_argument("--date", type=date.fromisoformat)
    recovery = modes.add_parser("verify-cbb-recovery", help="Fully verify the retained basketball repair on local copies")
    recovery.add_argument("--date", type=date.fromisoformat, required=True, action="append",
                          help="Retained date in processing order; repeat to check both days")
    args = parser.parse_args(argv)
    try:
        if any(os.environ.get(key) for key in ("CFBD_API", "CFBD_API_KEY", "CFBD_PRED_API")):
            raise StateError("Remove provider credentials from the read-only rehearsal environment")
        if args.saved_objects:
            reader = saved_reader(args.saved_objects)
        else:
            store = DirectoryStore(args.state_dir) if args.state_dir else GcsStore("gs://sportsrank-private-inputs")
            reader = ArchiveReader(store.read)
        revision = os.environ.get("SPORTSRANK_CODE_SHA", "")
        if args.mode == "verify-cbb-recovery":
            result = verify_cbb_recovery(reader, Path.cwd(), revision, args.date)
        else:
            result = rehearse(reader, Path.cwd(), revision, getattr(args, "sport", None), getattr(args, "date", None))
    except Exception as exc:
        # Provider payloads are private. Print only safe operator messages or the exception type.
        reason = str(exc) if isinstance(exc, StateError) else type(exc).__name__
        print(json.dumps({"mode": args.mode, "error": reason}), file=sys.stderr)
        return 1
    print(json.dumps({"mode": args.mode, **result}, separators=(",", ":")), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
