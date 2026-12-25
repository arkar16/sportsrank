#!/usr/bin/env python3
"""Run one heavy command at a time per slot, across every worktree on this computer.

    python3 scripts/heavy.py -- .venv/bin/python -m unittest discover -s tests

Several agents share one machine. When each starts a full suite, export or replay at once, they all
slow down and can exhaust memory. This waits for a free slot and for free memory, then runs the
command at low priority and returns its exit code. The command itself is unchanged.
"""
from __future__ import annotations

import argparse
import fcntl
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

GIB = 1024 ** 3
INSIDE = "SPORTSRANK_HEAVY_SLOT"


def total_memory() -> int:
    return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")


def available_memory() -> int | None:
    """Bytes that can be used without swapping, or None where the system does not say."""
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) * 1024
    except OSError:
        pass
    return None


def default_slots(cpus: int, memory: int) -> int:
    """One slot for each 8 CPUs and 8 GiB, and always at least one."""
    return max(1, min(cpus // 8, memory // (8 * GIB)))


def take_slot(directory: Path, slots: int):
    """Return an open, locked slot file, or None when every slot is busy."""
    for number in range(slots):
        slot = open(directory / f"slot-{number}", "a+")
        try:
            fcntl.flock(slot, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            slot.close()
            continue
        slot.truncate(0)
        slot.write(f"pid {os.getpid()} in {os.getcwd()}\n")
        slot.flush()
        return slot
    return None


def holders(directory: Path, slots: int) -> str:
    return "; ".join((directory / f"slot-{n}").read_text().strip() for n in range(slots))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--slots", type=int, default=int(os.environ.get("SPORTSRANK_HEAVY_SLOTS", 0)),
                        help="heavy commands allowed at once on this computer (default: from its CPUs and memory)")
    parser.add_argument("--min-free-gib", type=float, default=3.0, help="memory that must be free before starting")
    parser.add_argument("--max-wait", type=float, default=1800,
                        help="seconds to wait before running anyway, so nothing is ever skipped")
    parser.add_argument("--directory", type=Path,
                        default=Path(tempfile.gettempdir()) / f"sportsrank-heavy-{os.getuid()}", help=argparse.SUPPRESS)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("Give a command after --")
    if os.environ.get(INSIDE):  # The caller already holds a slot, so waiting for another could never end.
        return subprocess.run(command).returncode

    slots = args.slots if args.slots > 0 else default_slots(os.cpu_count() or 1, total_memory())
    args.directory.mkdir(mode=0o700, exist_ok=True)
    started, told, slot = time.monotonic(), "", None
    while True:
        slot = slot or take_slot(args.directory, slots)
        free = available_memory()
        if slot is None:
            reason = f"all {slots} slots are busy ({holders(args.directory, slots)})"
        elif free is not None and free < args.min_free_gib * GIB:
            reason = f"less than {args.min_free_gib:g} GiB of memory is free"
        else:
            break
        waited = time.monotonic() - started
        if waited >= args.max_wait:
            print(f"heavy: running anyway after {waited:.0f}s: {reason}", file=sys.stderr, flush=True)
            break
        if reason != told:
            print(f"heavy: waiting, {reason}", file=sys.stderr, flush=True)
            told = reason
        time.sleep(min(2.0, max(0.05, args.max_wait - waited)))

    # The command inherits the lock, so its slot stays taken even if this wrapper is killed first.
    inherited = (slot.fileno(),) if slot else ()
    try:
        return subprocess.run(command, env=os.environ | {INSIDE: "1"}, pass_fds=inherited,
                              preexec_fn=lambda: os.nice(10)).returncode
    finally:
        if slot:
            slot.close()


if __name__ == "__main__":
    code = main()
    raise SystemExit(128 - code if code < 0 else code)
