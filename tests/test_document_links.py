"""Check local Markdown destinations in Git without contacting a host."""

from functools import cache
from pathlib import Path
import re
import subprocess
import unittest
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
LINK = re.compile(r'\]\((?:<([^>\n]+)>|([^()\s]+))(?:\s+"[^"]*")?\)')


def prose_lines(page):
    fence = None
    for number, line in enumerate(page.read_text(encoding="utf-8-sig").splitlines(), 1):
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
        if marker:
            if fence is None:
                fence = marker[1]
            elif marker[1].startswith(fence) and not line[marker.end():].strip():
                fence = None
        elif fence is None:
            yield number, line


@cache
def markdown_anchors(page):
    anchors = set()
    for _, line in prose_lines(page):
        anchors.update(re.findall(r'''<(?:a|span)\s+(?:id|name)=["']([^"']+)["']''', line, re.I))
        heading = re.match(r"^ {0,3}#{1,6}\s+(.+?)\s*#*\s*$", line)
        if heading:
            title = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", heading[1])
            slug = re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-")
            candidate = slug
            number = 0
            while candidate in anchors:
                number += 1
                candidate = f"{slug}-{number}"
            anchors.add(candidate)
    return anchors


class DocumentLinkTests(unittest.TestCase):
    def test_local_markdown_links_resolve(self):
        if not (ROOT / ".git").exists():
            self.skipTest("requires the tracked document inventory")
        names = subprocess.check_output(["git", "ls-files", "-z", "--", "*.md"], cwd=ROOT)
        missing = []
        for name in names.decode().split("\0"):
            page = ROOT / name
            if not name or not page.is_file():
                continue
            for number, line in prose_lines(page):
                for link in LINK.finditer(line):
                    href = link[1] or link[2]
                    url = urlsplit(href)
                    if url.scheme or url.netloc:
                        continue
                    path = unquote(url.path)
                    parent = ROOT if path.startswith("/") else page.parent
                    target = parent / path.lstrip("/") if path else page
                    if not target.exists() or (url.fragment and target.suffix == ".md"
                            and unquote(url.fragment) not in markdown_anchors(target)):
                        missing.append(f"{name}:{number} -> {href}")
        self.assertEqual(missing, [])
