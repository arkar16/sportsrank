"""Rehearse an archive update or verify the published pair using read-only cloud access."""
import argparse
from dataclasses import dataclass
from datetime import date, datetime, time
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from time import monotonic
from typing import Callable

from scripts import hosted_archives, hosted_update
from scripts.hosted_state import DirectoryStore, GcsStore, StateError, Stored


@dataclass(frozen=True)
class ArchiveReader:
    read: Callable[[str], Stored]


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
    parser.add_argument("--state-dir", type=Path, help="Use a local archive object store for offline rehearsal")
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("verify-release", help="Export and verify the selected published archive pair")
    preview = modes.add_parser("preview", help="Dry-run one sport against its retained acquisition")
    preview.add_argument("--sport", required=True, choices=hosted_archives.SPORTS)
    preview.add_argument("--date", type=date.fromisoformat)
    args = parser.parse_args(argv)
    try:
        if any(os.environ.get(key) for key in ("CFBD_API", "CFBD_API_KEY", "CFBD_PRED_API")):
            raise StateError("Remove provider credentials from the read-only rehearsal environment")
        store = DirectoryStore(args.state_dir) if args.state_dir else GcsStore("gs://sportsrank-private-inputs")
        result = rehearse(ArchiveReader(store.read), Path.cwd(), os.environ.get("SPORTSRANK_CODE_SHA", ""),
                          getattr(args, "sport", None), getattr(args, "date", None))
    except Exception as exc:
        # Provider payloads are private. Print only safe operator messages or the exception type.
        reason = str(exc) if isinstance(exc, StateError) else type(exc).__name__
        print(json.dumps({"mode": args.mode, "error": reason}), file=sys.stderr)
        return 1
    print(json.dumps({"mode": args.mode, **result}, separators=(",", ":")), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
