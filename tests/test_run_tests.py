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


if __name__ == "__main__":
    unittest.main()
