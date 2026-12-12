"""Offline negative controls for the checkout entry point used locally and in CI."""

import json
from pathlib import Path
import shutil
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
            for name in ("sort-history.js", "record-book.css", "spread-card.js", "spread-card.css"):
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
        for name in ("sort-history.js", "record-book.css", "spread-card.js", "spread-card.css"):
            with self.subTest(asset=name):
                copy = self.root / "website/cfb/assets" / name
                copy.write_text("changed")
                self.check("--tree-only", error="mirrored assets differ")
                copy.unlink()
                self.check("--tree-only", error=name)
                copy.write_text(name)
        self.check("--tree-only")

    def test_local_runtime_products_cannot_enter_the_index(self):
        for name in (
            "cfb/cache.pyc", "cfb/cache.pyo", "cfb/__pycache__/state",
            ".firebase/hosting.cache", "logs/firebase-debug.log",
        ):
            with self.subTest(name=name):
                path = self.root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("fixture")
                self.check("--tree-only")
                self.git("add", "-f", "--", name)
                self.check("--tree-only", error=name)
                self.git("rm", "-q", "--cached", "--", name)

    @unittest.skipUnless(shutil.which("sh"), "hosting package script uses sh")
    def test_hosting_package_rejects_missing_assets_and_generated_pages(self):
        package = json.loads((CHECK.parents[1] / "package.json").read_text())
        script = package["scripts"]["verify:hosting"]
        logos = self.root / "website/cbb/assets/team-logos"
        logos.mkdir(parents=True)

        def accepts():
            return subprocess.run(["sh", "-c", script], cwd=self.root).returncode == 0

        self.assertTrue(accepts())
        page = self.root / "website/cfb/game.html"
        page.touch()
        self.assertFalse(accepts())
        page.unlink()
        logos.rmdir()
        self.assertFalse(accepts())
        logos.mkdir()
        (self.root / "website/cfb/assets/record-book.css").write_bytes(b"")
        self.assertFalse(accepts())

    def test_stale_tracking_ref_and_branch_with_local_commits(self):
        remote = self.root.parent / "origin"
        self.git("clone", "-q", "--bare", ".", str(remote))
        self.git("remote", "add", "origin", str(remote))
        self.check()
        self.check("--read-only")
        self.git("switch", "-qc", "topic")
        self.git("commit", "--allow-empty", "-qm", "topic")
        self.check("--read-only")
        publisher = self.root.parent / "publisher"
        self.git("clone", "-q", str(remote), str(publisher))
        self.git("-C", str(publisher), "-c", "user.name=Fixture", "-c", "user.email=tester@example.invalid",
                 "commit", "--allow-empty", "-qm", "advance main from another checkout")
        self.git("-C", str(publisher), "push", "-q", "origin", "main")
        self.check("--read-only", error="origin/main is stale")
        self.check(error="behind origin/main")
        self.check("--read-only", error="behind origin/main")
