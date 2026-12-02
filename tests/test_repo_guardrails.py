"""Offline repository guardrails for the Cloud Run SQLite serving tree."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]


def _git_index_accessible(root: Path) -> bool:
    """Return True when root's .git metadata points to an accessible git dir."""
    git_entry = root / ".git"
    if git_entry.is_dir():
        return True
    if not git_entry.is_file():
        return False
    lines = git_entry.read_text(encoding="utf-8").splitlines()
    if not lines:
        return False
    first_line = lines[0].strip()
    if not first_line.startswith("gitdir:"):
        return False
    gitdir = Path(first_line.removeprefix("gitdir:").strip())
    if not gitdir.is_absolute():
        gitdir = root / gitdir
    return gitdir.exists()


class RepoGuardrailTests(unittest.TestCase):
    def test_website_contains_no_html_files(self):
        website = ROOT / "website"
        self.assertTrue(website.is_dir(), f"Missing website directory: {website}")
        disk_html = sorted(
            str(path.relative_to(ROOT))
            for path in website.rglob("*")
            if path.is_file() and path.suffix.lower() == ".html"
        )
        self.assertEqual(disk_html, [], f"Unexpected HTML files in website/: {disk_html[:10]}")

        # Fixture HTML under tests/fixtures/ remains allowed and must not spill into website/.
        self.assertTrue((ROOT / "tests" / "fixtures").is_dir())

        if shutil.which("git") and _git_index_accessible(ROOT):
            result = subprocess.run(
                ["git", "-C", str(ROOT), "ls-files", "website/*.html", "website/**/*.html"],
                check=True,
                capture_output=True,
                text=True,
            )
            tracked_html = [line for line in result.stdout.splitlines() if line.strip()]
            self.assertEqual(
                tracked_html,
                [],
                f"Tracked HTML files in website/ violate post-cutover repo layout: {tracked_html[:10]}",
            )

    def test_shared_frontend_assets_are_mirrored(self):
        for rel_path in ("cfb/assets/sort-history.js", "cfb/assets/record-book.css"):
            with self.subTest(asset=rel_path):
                source = ROOT / rel_path
                mirrored = ROOT / "website" / rel_path
                self.assertTrue(source.is_file(), f"Missing source asset: {source}")
                self.assertTrue(mirrored.is_file(), f"Missing mirrored asset: {mirrored}")
                self.assertEqual(
                    source.read_bytes(),
                    mirrored.read_bytes(),
                    f"{rel_path} must stay byte-for-byte identical to website/{rel_path}",
                )

    def test_agents_md_documents_cloud_run_serving_and_preflight(self):
        agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        self.assertNotIn("permanent static statistical-reference site", agents.lower())
        self.assertIn("Cloud Run", agents)
        self.assertRegex(agents, r"(?is)dynamic\s+html[^.]{0,80}sqlite|sqlite[^.]{0,80}dynamic\s+html")
        self.assertRegex(agents, r"(?is)zero\b[^.]{0,80}\.html[^.]{0,80}website/|website/[^.]{0,80}zero\b[^.]{0,80}\.html")
        self.assertIn("## Session pre-flight (mandatory)", agents)
        self.assertIn("origin/main", agents)
        self.assertIn("git fetch origin main", agents)
        self.assertIn("git ls-remote origin refs/heads/main", agents)
        self.assertIn("git rev-parse origin/main", agents)
        self.assertRegex(
            agents,
            r"(?s)compare\s+`git ls-remote origin refs/heads/main`\s+against\s+`git rev-parse origin/main`\s+and confirm they match",
        )
        self.assertIn("git rev-parse --abbrev-ref HEAD", agents)
        self.assertIn("git rev-list --left-right --count HEAD...origin/main", agents)
        self.assertIn("git ls-files 'website/*.html' 'website/**/*.html'", agents)
        self.assertIn("find website -name '*.html' -print -quit", agents)
        self.assertIn("sort-history.js", agents)
        self.assertIn("record-book.css", agents)

    def test_verify_hosting_enforces_zero_html_under_website(self):
        package = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
        verify_hosting = package["scripts"]["verify:hosting"]
        self.assertIn("website", verify_hosting)
        self.assertIn("*.html", verify_hosting)
        self.assertIn("website/cfb/assets/record-book.css", verify_hosting)
        self.assertIn("website/cbb/assets/team-logos", verify_hosting)
        if shutil.which("sh"):
            subprocess.run(
                ["sh", "-c", verify_hosting],
                cwd=ROOT,
                check=True,
                capture_output=True,
                text=True,
            )
