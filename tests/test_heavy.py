import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from scripts import heavy

SCRIPT = Path(heavy.__file__)


class HeavyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("SPORTSRANK_HEAVY")}

    def start(self, *command, options=(), env=None):
        process = subprocess.Popen(
            [sys.executable, SCRIPT, "--slots", "1", "--min-free-gib", "0", "--directory", self.root / "slots",
             *options, "--", *command],
            env=env or self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(process.communicate)
        self.addCleanup(process.kill)
        return process

    def hold(self):
        """Start a command that keeps the only slot until the returned file exists."""
        ready, release = self.root / "ready", self.root / "release"
        holder = self.start(sys.executable, "-c",
                            "import pathlib,sys,time\npathlib.Path(sys.argv[1]).touch()\n"
                            "while not pathlib.Path(sys.argv[2]).exists(): time.sleep(.02)", str(ready), str(release))
        deadline = time.monotonic() + 30
        while not ready.exists():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)
        return holder, release

    def test_exit_code_and_output_pass_through(self):
        process = self.start(sys.executable, "-c", "print('ran'); raise SystemExit(7)")
        out, _ = process.communicate(timeout=30)
        self.assertEqual((process.returncode, out), (7, "ran\n"))

    def test_second_command_waits_for_the_slot(self):
        holder, release = self.hold()
        waiting = self.start(sys.executable, "-c", "print('second')")
        self.assertIn("all 1 slots are busy", waiting.stderr.readline())
        self.assertIsNone(waiting.poll())
        release.touch()
        self.assertEqual(waiting.communicate(timeout=30)[0], "second\n")
        self.assertEqual((holder.wait(30), waiting.returncode), (0, 0))

    def test_slot_stays_taken_when_only_the_wrapper_dies(self):
        holder, release = self.hold()
        holder.kill()
        holder.wait(30)
        (self.root / "slots").mkdir(exist_ok=True)
        self.assertIsNone(heavy.take_slot(self.root / "slots", 1))
        release.touch()

    def test_waiting_ends_by_running_the_command(self):
        _, release = self.hold()
        late = self.start(sys.executable, "-c", "print('late')", options=("--max-wait", "0.1"))
        out, err = late.communicate(timeout=30)
        self.assertEqual((late.returncode, out), (0, "late\n"))
        self.assertIn("running anyway", err)
        release.touch()

    def test_nested_use_does_not_wait_for_its_own_slot(self):
        _, release = self.hold()
        nested = self.start(sys.executable, "-c", "print('nested')", env=self.env | {heavy.INSIDE: "1"})
        self.assertEqual(nested.communicate(timeout=30), ("nested\n", ""))
        release.touch()

    def test_default_slots_follow_cpus_and_memory(self):
        for cpus, gib, expected in ((16, 24, 2), (16, 64, 2), (32, 24, 3), (2, 7, 1), (16, 8, 1)):
            self.assertEqual(heavy.default_slots(cpus, gib * heavy.GIB), expected)


if __name__ == "__main__":
    unittest.main()
