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
    started = monotonic()
    with redirect_stdout(output), redirect_stderr(output):
        result = unittest.TextTestRunner(stream=output).run(_discovered_groups[index])
    passed = result.wasSuccessful()
    skips = [f"{test.id()} ({reason})" for test, reason in result.skipped]
    return result.testsRun, skips, passed, "" if passed else output.getvalue(), monotonic() - started


def _tests(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from _tests(item)
        else:
            yield item


def _overrides(cls, *names):
    return any(getattr(cls, name).__func__ is not getattr(unittest.TestCase, name).__func__ for name in names)


def split(group):
    """Break a module's suite into the smallest suites that run each shared fixture once."""
    tests = list(_tests(group))
    modules = {sys.modules.get(type(test).__module__) for test in tests}
    if any(hasattr(module, name) for module in modules
           for name in ("setUpModule", "tearDownModule", "load_tests")):
        return [group]
    suites, classes = [], {}
    for test in tests:
        if _overrides(type(test), "setUpClass", "tearDownClass"):
            if type(test) not in classes:
                classes[type(test)] = unittest.TestSuite()
                suites.append(classes[type(test)])
            classes[type(test)].addTest(test)
        else:
            suites.append(unittest.TestSuite([test]))
    return suites


def _label(group):
    tests = list(_tests(group))
    return tests[0].id() if len(tests) == 1 else f"{type(tests[0]).__module__} ({len(tests)} tests)"


def run(start_dir, workers=3, names=(), *, split_tests=False, shard=(1, 1)):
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
    if split_tests:
        # Start the largest indivisible suites first so none is left running alone at the end.
        groups = sorted((part for group in groups for part in split(group)),
                        key=lambda part: -part.countTestCases())
        if sum(group.countTestCases() for group in groups) != discovered_count:
            raise ValueError("Splitting the suite lost or repeated tests")
    index, total = shard
    if total > 1:
        # Discovery order is sorted, so every runner deals the same suites into the same shards.
        groups = groups[index - 1::total]
        discovered_count = sum(group.countTestCases() for group in groups)
        if not discovered_count:
            raise ValueError(f"No tests in shard {index}/{total}")
    label = "Named tests" if names else "Private suite"
    started = monotonic()
    ran = skipped = 0
    success = True
    durations = []
    with ProcessPoolExecutor(max_workers=workers, mp_context=multiprocessing.get_context("fork"),
                             initializer=_init_worker, initargs=(groups,)) as readers:
        submitted = {readers.submit(_run_group, index): index for index in range(len(groups))}
        for completed in as_completed(submitted):
            count, skips, passed, message, seconds = completed.result()
            durations.append((seconds, submitted[completed]))
            ran += count
            skipped += len(skips)
            for skip in skips:
                print(f"Skipped {skip}", flush=True)
            if not passed:
                success = False
                print(message, file=sys.stderr, flush=True)
    if split_tests:
        for seconds, index in sorted(durations, reverse=True)[:10]:
            print(f"{seconds:7.2f}s {_label(groups[index])}")
    print(f"{label}: {discovered_count} discovered, {ran} ran, {skipped} skipped, "
          f"{'passed' if success else 'FAILED'} in {monotonic() - started:.2f}s", flush=True)
    return success


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-directory", type=Path, default=Path("tests"))
    args = parser.parse_args()
    raise SystemExit(0 if run(args.start_directory) else 1)
