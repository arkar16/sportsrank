import multiprocessing
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from scripts.parallel_release_tests import split


@unittest.skipUnless("fork" in multiprocessing.get_all_start_methods(), "Cloud Run verification uses POSIX fork")
class PrivateReleaseReaders(unittest.TestCase):
    def test_discovered_tests_and_module_fixtures_execute_once_and_failures_propagate(self):
        with TemporaryDirectory() as scratch:
            directory = Path(scratch)
            for label in ("cfb", "cbb", "public"):
                (directory / f"test_{label}.py").write_text(f"""
import unittest
from pathlib import Path
log = Path(__file__).with_suffix('.events')
def record(value):
    with log.open('a') as stream:
        print(value, file=stream)
def setUpModule():
    record('setup')
def tearDownModule():
    record('teardown')
class Release(unittest.TestCase):
    def test_one(self):
        record('one')
    def test_two(self):
        record('two')
        if {label!r} == 'public' and (log.parent / 'damaged').exists():
            self.fail('rejected candidate')
""")
            command = [sys.executable, "-m", "scripts.parallel_release_tests", "--start-directory", str(directory)]
            for damaged in (False, True):
                if damaged:
                    (directory / "damaged").touch()
                result = subprocess.run(command, cwd=Path(__file__).resolve().parents[1],
                                        capture_output=True, text=True, check=False)
                self.assertEqual(result.returncode, int(damaged), result.stderr)
                self.assertIn("6 discovered, 6 ran", result.stdout)
                if damaged:
                    self.assertIn("rejected candidate", result.stderr)
                for label in ("cfb", "cbb", "public"):
                    events = directory / f"test_{label}.events"
                    self.assertEqual(events.read_text().splitlines(), ["setup", "one", "two", "teardown"])
                    events.unlink()

    def test_split_tests_run_every_test_once_and_failures_propagate(self):
        with TemporaryDirectory() as scratch:
            directory = Path(scratch)
            (directory / "test_loose.py").write_text("""
import unittest
class Loose(unittest.TestCase):
    def test_one(self): pass
    def test_two(self): pass
    @unittest.skip('later')
    def test_three(self): pass
    def test_four(self): self.fail('rejected candidate')
""")
            result = subprocess.run([sys.executable, "-m", "scripts.parallel_release_tests", "--split-tests",
                                     "--workers", "2", "--start-directory", str(directory)],
                                    cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("4 discovered, 4 ran, 1 skipped, FAILED", result.stdout)
        self.assertIn("rejected candidate", result.stderr)


class SplitTests(unittest.TestCase):
    def test_classes_with_shared_fixtures_stay_whole(self):
        class Loose(unittest.TestCase):
            def test_one(self): pass
            def test_two(self): pass

        class Shared(Loose):
            @classmethod
            def setUpClass(cls): pass

        load = unittest.defaultTestLoader.loadTestsFromTestCase
        parts = split(unittest.TestSuite([load(Loose), load(Shared)]))
        self.assertEqual([part.countTestCases() for part in parts], [1, 1, 2])

    def test_modules_with_shared_fixtures_stay_whole(self):
        class Loose(unittest.TestCase):
            def test_one(self): pass
            def test_two(self): pass

        group = unittest.defaultTestLoader.loadTestsFromTestCase(Loose)
        module = sys.modules[__name__]
        module.setUpModule = lambda: None
        self.addCleanup(delattr, module, "setUpModule")
        self.assertEqual(split(group), [group])
