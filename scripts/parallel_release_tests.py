"""Run the discovered private unittest suites using three independent Cloud Run readers."""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import redirect_stderr, redirect_stdout
import io
import multiprocessing
from pathlib import Path
import signal
import sys
from time import monotonic
import unittest


_discovered_groups = ()


def _init_worker(groups):
    # Fork preserves custom load_tests suites and their fixtures without rediscovery.
    global _discovered_groups
    _discovered_groups = groups
    signal.signal(signal.SIGTERM, signal.SIG_DFL)


def _run_group(index):
    output = io.StringIO()
    with redirect_stdout(output), redirect_stderr(output):
        result = unittest.TextTestRunner(stream=output).run(_discovered_groups[index])
    passed = result.wasSuccessful()
    skips = [f"{test.id()} ({reason})" for test, reason in result.skipped]
    return result.testsRun, skips, passed, "" if passed else output.getvalue()


def run(start_dir, workers=3, names=()):
    loader = unittest.TestLoader()
    discovered = [loader.loadTestsFromName(name) for name in names] or loader.discover(str(start_dir))
    if loader.errors:
        for error in loader.errors:
            print(error, file=sys.stderr)
        return False
    groups = [group for group in discovered if group.countTestCases()]
    discovered_count = sum(group.countTestCases() for group in groups)
    if not discovered_count:
        raise ValueError("No tests discovered in the private release suite")
    label = "Named tests" if names else "Private suite"
    started = monotonic()
    ran = skipped = 0
    success = True
    with ProcessPoolExecutor(max_workers=workers, mp_context=multiprocessing.get_context("fork"),
                             initializer=_init_worker, initargs=(groups,)) as readers:
        submitted = [readers.submit(_run_group, index) for index in range(len(groups))]
        for completed in as_completed(submitted):
            count, skips, passed, message = completed.result()
            ran += count
            skipped += len(skips)
            for skip in skips:
                print(f"Skipped {skip}", flush=True)
            if not passed:
                success = False
                print(message, file=sys.stderr, flush=True)
    print(f"{label}: {discovered_count} discovered, {ran} ran, {skipped} skipped, "
          f"{'passed' if success else 'FAILED'} in {monotonic() - started:.2f}s", flush=True)
    return success


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-directory", type=Path, default=Path("tests"))
    args = parser.parse_args()
    raise SystemExit(0 if run(args.start_directory) else 1)
