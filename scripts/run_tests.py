"""Run the offline test suite across CPU cores with scratch files in memory.

python -m scripts.run_tests                      every test file
python -m scripts.run_tests tests.test_web_site  named test files only
python -m scripts.run_tests --shard 1/3          one of three equal parts, for separate machines
"""
from __future__ import annotations

import argparse
import multiprocessing
import os
from pathlib import Path
import shutil
import signal
import sys
import tempfile

from scripts.parallel_release_tests import run

MEMORY = Path("/dev/shm")
MEMORY_NEEDED = 4 * 1024**3
PROVIDER_KEYS = ("CFBD_API", "CFBD_API_KEY", "CFBD_PRED_API", "CBBD_API", "CBBD_API_KEY")


def scratch_parent():
    """Most tests wait on SQLite flushing small databases, which memory makes free."""
    if os.environ.get("TMPDIR"):
        return None
    if MEMORY.is_dir() and os.access(MEMORY, os.W_OK) and shutil.disk_usage(MEMORY).free >= MEMORY_NEEDED:
        return MEMORY
    return None


def stop(signum, _frame):
    """A timed-out run must not leave workers or scratch databases in memory."""
    for worker in multiprocessing.active_children():
        worker.terminate()
    sys.exit(128 + signum)


def shard(value):
    index, _, total = value.partition("/")
    if not (index.isdecimal() and total.isdecimal() and 1 <= int(index) <= int(total)):
        raise argparse.ArgumentTypeError("expected K/N with 1 <= K <= N")
    return int(index), int(total)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("names", nargs="*", metavar="tests.test_name")
    parser.add_argument("--workers", type=int, default=min(8, os.cpu_count() or 1))
    parser.add_argument("--shard", type=shard, default=(1, 1), metavar="K/N")
    args = parser.parse_args()
    if args.workers < 1:
        parser.error("--workers must be at least 1")
    for key in PROVIDER_KEYS:
        os.environ.pop(key, None)
    # One process per core already; numpy threads on top only add contention.
    os.environ.update(OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
    signal.signal(signal.SIGTERM, stop)
    with tempfile.TemporaryDirectory(prefix="sportsrank-tests-", dir=scratch_parent()) as scratch:
        os.environ["TMPDIR"] = tempfile.tempdir = scratch
        # Splitting by test keeps one slow file from holding a core while the others sit idle.
        return 0 if run("tests", workers=args.workers, names=args.names, split_tests=True,
                        shard=args.shard) else 1


if __name__ == "__main__":
    raise SystemExit(main())
