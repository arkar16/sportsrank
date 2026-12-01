import multiprocessing
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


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
