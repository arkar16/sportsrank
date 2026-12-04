"""Offline negative controls for the checkout entry point used locally and in CI."""

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CHECK = Path(__file__).resolve().parents[1] / "scripts" / "check_checkout.py"


class RepoGuardrailTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "work"
        self.root.mkdir()
        self.git("init", "-qb", "main")
        self.git("config", "user.email", "tester@example.invalid")
        self.git("config", "user.name", "Fixture")
        for folder in ("cfb/assets", "website/cfb/assets"):
            assets = self.root / folder
            assets.mkdir(parents=True)
            for name in ("sort-history.js", "record-book.css"):
                (assets / name).write_text(name)
        self.git("add", ".")
        self.git("commit", "-qm", "initial")

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True)

    def check(self, *options, error=None):
        result = subprocess.run(
            [sys.executable, str(CHECK), *options], cwd=self.root / "cfb", capture_output=True, text=True
        )
        if error is None:
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, result.stderr)

    def test_untracked_and_index_only_html(self):
        path = self.root / "website/cfb/assets/game.HTML"
        self.check("--tree-only")
        path.write_text("game")
        self.check("--tree-only", error="HTML in checkout")
        self.git("add", str(path))
        path.unlink()
        self.check("--tree-only", error="HTML in Git index")

    def test_mirror_drift_and_missing_copy(self):
        for name in ("sort-history.js", "record-book.css"):
            with self.subTest(asset=name):
                copy = self.root / "website/cfb/assets" / name
                copy.write_text("changed")
                self.check("--tree-only", error="mirrored assets differ")
                copy.unlink()
                self.check("--tree-only", error=name)
                copy.write_text(name)
        self.check("--tree-only")

    def test_stale_tracking_ref_and_branch_with_local_commits(self):
        remote = self.root.parent / "origin"
        self.git("clone", "-q", "--bare", ".", str(remote))
        self.git("remote", "add", "origin", str(remote))
        self.check()
        self.check("--read-only")
        self.git("switch", "-qc", "topic")
        self.git("commit", "--allow-empty", "-qm", "topic")
        self.check("--read-only")
        self.git("switch", "-q", "main")
        self.git("commit", "--allow-empty", "-qm", "advance main")
        # Push by path so the local origin/main deliberately stays behind.
        self.git("push", "-q", str(remote), "main")
        self.git("switch", "-q", "topic")
        self.check("--read-only", error="origin/main is stale")
        self.check(error="behind origin/main")
        self.check("--read-only", error="behind origin/main")
