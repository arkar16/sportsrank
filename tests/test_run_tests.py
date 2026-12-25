"""The local runner reports results faithfully and leaves nothing behind."""
import multiprocessing
import os
from pathlib import Path
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import unittest

from scripts.parallel_release_tests import split

ROOT = Path(__file__).resolve().parents[1]
MODULE = """
import os, tempfile, time, unittest
from pathlib import Path
class Sample(unittest.TestCase):
    def test_environment(self):
        self.assertNotIn('CFBD_API_KEY', os.environ)
        Path(tempfile.gettempdir(), 'scratch').write_text('x')
        Path(__file__).with_suffix('.where').write_text(tempfile.gettempdir())
        if os.environ.get('SAMPLE') == 'hang':
            time.sleep(60)
        self.assertNotEqual(os.environ.get('SAMPLE'), 'fail')
"""


@unittest.skipUnless("fork" in multiprocessing.get_all_start_methods(), "The runner uses POSIX fork")
class RunTestsTests(unittest.TestCase):
    def start(self, directory, sample):
        (directory / "sample_case.py").write_text(MODULE)
        env = dict(os.environ, SAMPLE=sample, CFBD_API_KEY="secret", PYTHONPATH=str(directory))
        return subprocess.Popen([sys.executable, "-m", "scripts.run_tests", "sample_case"], cwd=ROOT, env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    def test_result_and_scratch_cleanup(self):
        for sample, code in (("pass", 0), ("fail", 1)):
            with self.subTest(sample), TemporaryDirectory() as scratch:
                process = self.start(Path(scratch), sample)
                output, _ = process.communicate(timeout=60)
                self.assertEqual(process.returncode, code, output)
                self.assertIn("1 discovered, 1 ran", output)
                self.assertFalse(Path(Path(scratch, "sample_case.where").read_text()).exists())

    def test_a_terminated_run_removes_its_scratch(self):
        with TemporaryDirectory() as scratch:
            process = self.start(Path(scratch), "hang")
            where, deadline = Path(scratch, "sample_case.where"), monotonic() + 40
            while not (where.exists() and where.read_text()) and monotonic() < deadline:
                sleep(0.05)
            used = Path(where.read_text())
            self.assertTrue(used.is_dir())
            process.send_signal(signal.SIGTERM)
            process.communicate(timeout=20)
            self.assertEqual(process.returncode, 128 + signal.SIGTERM)
            self.assertFalse(used.exists())

    def test_shards_together_run_every_test_once(self):
        with TemporaryDirectory() as scratch:
            directory = Path(scratch)
            names = ("sample_first", "sample_second")
            for name in names:
                (directory / f"{name}.py").write_text("""
import unittest
from pathlib import Path
class Loose(unittest.TestCase):
    def record(self):
        with (Path(__file__).parent / 'ran').open('a') as stream:
            print(self.id(), file=stream)
    test_one = test_two = test_three = record
class Shared(Loose):
    @classmethod
    def setUpClass(cls): pass
""")
            for shard in ("1/3", "2/3", "3/3"):
                subprocess.run([sys.executable, "-m", "scripts.run_tests", "--shard", shard, *names], cwd=ROOT,
                               env=dict(os.environ, PYTHONPATH=scratch), capture_output=True, check=True)
            ran = (directory / "ran").read_text().split()
        self.assertEqual(len(ran), 12)
        self.assertEqual(len(set(ran)), 12)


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


if __name__ == "__main__":
    unittest.main()
