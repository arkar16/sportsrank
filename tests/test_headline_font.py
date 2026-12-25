"""Tests for the subsetted headline WOFF2 font, coverage, licensing, headers, and packaging."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import shutil
import struct
import tempfile
import unittest

from lxml import html

from scripts.build_headline_font import FAMILY_NAME, RESERVED_NAMES, TARGET_CODEPOINTS
from scripts.native_publisher import _full_context_paths
from tests.test_web_site import _build_fixture_site
from web.app import create_app
from web.export_db import export_database
from web.og_image import FEATURE_SPECS, _BUNDLED_SERIF_FONT

ROOT = Path(__file__).resolve().parents[1]
WEB_ASSETS = ROOT / "website" / "cfb" / "assets"
MIRROR_ASSETS = ROOT / "cfb" / "assets"
WOFF2_PATH = WEB_ASSETS / "sportsrank-serif-bold.woff2"
MIRROR_WOFF2_PATH = MIRROR_ASSETS / "sportsrank-serif-bold.woff2"
TTF_PATH = WEB_ASSETS / "pt-serif-bold.ttf"
LICENSE_PATH = WEB_ASSETS / "pt-serif-license.txt"
CSS_PATH = WEB_ASSETS / "record-book.css"


def _parse_ttf_cmap_codepoints(ttf_bytes: bytes) -> set[int]:
    """Parse BMP codepoints from an SFNT format-4 cmap table using stdlib only."""
    _, num_tables = struct.unpack(">IH", ttf_bytes[:6])
    cmap = None
    for i in range(num_tables):
        off = 12 + i * 16
        tag = ttf_bytes[off : off + 4].decode("ascii")
        _, toff, tlen = struct.unpack(">III", ttf_bytes[off + 4 : off + 16])
        if tag == "cmap":
            cmap = ttf_bytes[toff : toff + tlen]
            break
    assert cmap is not None, "TTF missing cmap table"
    n_sub = struct.unpack(">H", cmap[2:4])[0]
    for i in range(n_sub):
        p_id, e_id, sub_off = struct.unpack(">HHI", cmap[4 + i * 8 : 12 + i * 8])
        fmt = struct.unpack(">H", cmap[sub_off : sub_off + 2])[0]
        if fmt == 4 and ((p_id == 3 and e_id == 1) or p_id == 0):
            seg_cnt = struct.unpack(">H", cmap[sub_off + 6 : sub_off + 8])[0] // 2
            end_codes = struct.unpack(f">{seg_cnt}H", cmap[sub_off + 14 : sub_off + 14 + 2 * seg_cnt])
            start_off = sub_off + 16 + 2 * seg_cnt
            start_codes = struct.unpack(f">{seg_cnt}H", cmap[start_off : start_off + 2 * seg_cnt])
            delta_off = start_off + 2 * seg_cnt
            id_deltas = struct.unpack(f">{seg_cnt}h", cmap[delta_off : delta_off + 2 * seg_cnt])
            range_off = delta_off + 2 * seg_cnt
            id_ranges = struct.unpack(f">{seg_cnt}H", cmap[range_off : range_off + 2 * seg_cnt])
            codepoints: set[int] = set()
            for s in range(seg_cnt):
                sc, ec, delta, ro = start_codes[s], end_codes[s], id_deltas[s], id_ranges[s]
                if sc == 0xFFFF:
                    continue
                for cp in range(sc, ec + 1):
                    if ro == 0:
                        gid = (cp + delta) & 0xFFFF
                    else:
                        idx_pos = range_off + 2 * s + ro + 2 * (cp - sc)
                        gid = struct.unpack(">H", cmap[idx_pos : idx_pos + 2])[0]
                        if gid != 0:
                            gid = (gid + delta) & 0xFFFF
                    if gid != 0:
                        codepoints.add(cp)
            return codepoints
    raise AssertionError("No format-4 BMP cmap subtable found")


def _parse_css_unicode_range(expr: str) -> set[int]:
    codepoints: set[int] = set()
    for part in expr.split(","):
        token = part.strip()
        if not token:
            continue
        assert token.startswith("U+"), f"Unexpected unicode-range token: {token!r}"
        body = token[2:]
        if "-" in body:
            lo, hi = body.split("-", 1)
            codepoints.update(range(int(lo, 16), int(hi, 16) + 1))
        else:
            codepoints.add(int(body, 16))
    return codepoints


def _extract_font_faces(css_text: str) -> list[str]:
    return re.findall(r"@font-face\s*\{[^}]*\}", css_text, flags=re.S)


def _wsgi_get(app, path: str, *, query: str = "", headers: dict[str, str] | None = None):
    result: dict[str, object] = {}

    def start_response(status, resp_headers):
        result["code"] = int(status.split()[0])
        result["headers"] = dict(resp_headers)

    environ = {"REQUEST_METHOD": "GET", "PATH_INFO": path, "QUERY_STRING": query}
    for key, val in (headers or {}).items():
        environ["HTTP_" + key.upper().replace("-", "_")] = val
    result["body"] = b"".join(app(environ, start_response))
    return result


class HeadlineFontTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        root = Path(cls._tmp.name)
        cls.site_dir = root / "site"
        _build_fixture_site(cls.site_dir)
        for name in ("sportsrank-serif-bold.woff2", "pt-serif-bold.ttf", "pt-serif-license.txt", "record-book.css"):
            shutil.copy(WEB_ASSETS / name, cls.site_dir / "cfb" / "assets" / name)
        cls.db_path = root / "release.sqlite3"
        export_database(cls.site_dir, cls.db_path)
        cls.app = create_app(cls.db_path, cls.site_dir)

    @classmethod
    def tearDownClass(cls):
        cls.app.close()
        cls._tmp.cleanup()

    def test_woff2_asset_exists_is_mirrored_and_smaller_than_ttf(self):
        self.assertTrue(WOFF2_PATH.is_file())
        self.assertTrue(MIRROR_WOFF2_PATH.is_file())
        self.assertTrue(TTF_PATH.is_file())
        self.assertTrue(LICENSE_PATH.is_file())
        self.assertEqual(WOFF2_PATH.read_bytes(), MIRROR_WOFF2_PATH.read_bytes())

        woff2 = WOFF2_PATH.read_bytes()
        ttf = TTF_PATH.read_bytes()
        self.assertEqual(woff2[:4], b"wOF2")
        self.assertLess(len(woff2), 45_000)
        self.assertLess(len(woff2) * 8, len(ttf))
        # Pillow OpenGraph rendering still points at the full unmodified .ttf.
        self.assertEqual(_BUNDLED_SERIF_FONT.resolve(), TTF_PATH.resolve())

    def test_css_declares_renamed_subset_woff2_with_disjoint_ttf_fallback(self):
        css = CSS_PATH.read_text(encoding="utf-8")
        self.assertEqual(css, (MIRROR_ASSETS / "record-book.css").read_text(encoding="utf-8"))
        faces = _extract_font_faces(css)
        self.assertEqual(len(faces), 2, "Expected WOFF2 subset @font-face and TTF fallback @font-face")

        woff2_face, ttf_face = faces
        digest = hashlib.sha256(WOFF2_PATH.read_bytes()).hexdigest()[:8]
        self.assertIn(f'font-family: "{FAMILY_NAME}";', woff2_face)
        self.assertIn(f'url("sportsrank-serif-bold.woff2?v={digest}") format("woff2")', woff2_face)
        self.assertIn("font-weight: 700;", woff2_face)
        self.assertIn("font-display: swap;", woff2_face)

        self.assertIn(f'font-family: "{FAMILY_NAME}";', ttf_face)
        self.assertIn('url("pt-serif-bold.ttf") format("truetype")', ttf_face)
        self.assertIn("font-weight: 700;", ttf_face)
        self.assertIn("font-display: swap;", ttf_face)

        # OFL 1.1: browser CSS/JS must not advertise the modified font under a Reserved Font Name.
        for reserved in RESERVED_NAMES:
            self.assertNotIn(f'"{reserved}"', woff2_face)
        for js_name in ("spread-card.js", "feature-card.js", "poll-mixer.js"):
            js_text = (WEB_ASSETS / js_name).read_text(encoding="utf-8")
            self.assertNotIn('"PT Serif"', js_text, js_name)
            self.assertIn(f'"{FAMILY_NAME}"', js_text, js_name)

        # Verify unicode-range splits pt-serif-bold.ttf's cmap completely and cleanly.
        subset_ur = re.search(r"unicode-range:\s*([^;]+);", woff2_face)
        fallback_ur = re.search(r"unicode-range:\s*([^;]+);", ttf_face)
        self.assertIsNotNone(subset_ur)
        self.assertIsNotNone(fallback_ur)
        subset_cps = _parse_css_unicode_range(subset_ur.group(1))
        fallback_cps = _parse_css_unicode_range(fallback_ur.group(1))
        orig_cps = _parse_ttf_cmap_codepoints(TTF_PATH.read_bytes())

        self.assertEqual(subset_cps & fallback_cps, set(), "Subset and fallback unicode-ranges must not overlap")
        self.assertEqual(subset_cps | fallback_cps, orig_cps, "Subset + fallback must cover every glyph in original TTF")
        self.assertEqual(subset_cps, TARGET_CODEPOINTS & orig_cps)

        # Future-proofing ranges: full Basic Latin, Latin-1, Latin Extended-A, General Punctuation, Arrows (if in TTF).
        required_blocks = (
            set(range(0x0020, 0x007F))
            | set(range(0x00A0, 0x0100))
            | set(range(0x0100, 0x0180))
            | set(range(0x2000, 0x2070))
            | set(range(0x2190, 0x2200))
        ) & orig_cps
        self.assertTrue(required_blocks <= subset_cps)

    def test_headline_text_in_fixtures_and_templates_is_covered_by_subset(self):
        """Fail if any headline or template character present in pt-serif-bold.ttf is missing from the WOFF2 subset."""
        orig_cps = _parse_ttf_cmap_codepoints(TTF_PATH.read_bytes())
        css = CSS_PATH.read_text(encoding="utf-8")
        woff2_face = _extract_font_faces(css)[0]
        subset_ur = re.search(r"unicode-range:\s*([^;]+);", woff2_face)
        self.assertIsNotNone(subset_ur)
        subset_cps = _parse_css_unicode_range(subset_ur.group(1))

        headline_chars: set[str] = set()
        # 1. Rendered headlines/masthead/titles across test-fixture pages.
        fixture_routes = (
            "/",
            "/cfb",
            "/cbb",
            "/cfb/2025",
            "/cfb/teams/alabama",
            "/cfb/history/champions",
            "/cfb/history/last-place",
            "/cfb/cliche-court",
            "/cfb/fluke-or-real",
            "/cfb/couch-wins",
            "/cfb/poll-mixer",
            "/cfb/rewrite-history",
            "/about",
            "/methodology",
        )
        for route in fixture_routes:
            res = _wsgi_get(self.app, route)
            self.assertEqual(res["code"], 200, route)
            doc = html.fromstring(res["body"])
            for node in doc.xpath("//h1 | //h2 | //h3 | //*[@class='brand'] | //title"):
                headline_chars.update(node.text_content())

        # 2. All database team/conference/season/bowl names in the test fixture.
        con = self.app._db()
        for query in (
            "SELECT canonical_name FROM programs",
            "SELECT DISTINCT conference FROM rankings WHERE conference IS NOT NULL",
            "SELECT DISTINCT label FROM seasons WHERE label IS NOT NULL",
            "SELECT DISTINCT home_school FROM games WHERE home_school IS NOT NULL",
            "SELECT DISTINCT away_school FROM games WHERE away_school IS NOT NULL",
            "SELECT DISTINCT game_name FROM games WHERE game_name IS NOT NULL",
        ):
            for (val,) in con.execute(query):
                headline_chars.update(val)

        # 3. Feature specs & template/JS literals across web/ and browser assets.
        for spec in FEATURE_SPECS.values():
            headline_chars.update(spec.title)
            headline_chars.update(spec.subtitle)
            headline_chars.update(spec.tag)
        for path in (*sorted((ROOT / "web").glob("render*.py")), WEB_ASSETS / "spread-card.js",
                     WEB_ASSETS / "feature-card.js", WEB_ASSETS / "poll-mixer.js"):
            headline_chars.update(path.read_text(encoding="utf-8"))

        needed_from_orig = {ord(ch) for ch in headline_chars if ord(ch) in orig_cps}
        missing = sorted(needed_from_orig - subset_cps)
        self.assertEqual(
            missing,
            [],
            f"Characters present in pt-serif-bold.ttf but missing from WOFF2 subset: "
            f"{[(hex(cp), chr(cp)) for cp in missing]}",
        )
        # Negative control: a glyph present in pt-serif-bold.ttf outside the subset (U+2116 '№')
        # would be flagged by the same check.
        self.assertIn(0x2116, orig_cps)
        self.assertNotIn(0x2116, subset_cps)

    def test_woff2_headers_mime_type_hosting_and_container_packaging(self):
        # 1. firebase.json headers & ignore rules
        fb = json.loads((ROOT / "firebase.json").read_text(encoding="utf-8"))
        ignore = fb["hosting"].get("ignore", [])
        self.assertFalse(any(".woff2" in pat for pat in ignore))
        woff2_rules = [h for h in fb["hosting"]["headers"] if h["source"] == "**/*.woff2"]
        self.assertEqual(len(woff2_rules), 1)
        self.assertIn(
            {"key": "Cache-Control", "value": "public, max-age=31536000, immutable"},
            woff2_rules[0]["headers"],
        )

        # 2. web/app.py MIME type, immutable Cache-Control, ETag/304, no double compression
        digest = hashlib.sha256(WOFF2_PATH.read_bytes()).hexdigest()[:8]
        for query in ("", f"v={digest}"):
            with self.subTest(query=query):
                res = _wsgi_get(
                    self.app,
                    "/cfb/assets/sportsrank-serif-bold.woff2",
                    query=query,
                    headers={"Accept-Encoding": "gzip, br"},
                )
                self.assertEqual(res["code"], 200)
                self.assertEqual(res["headers"]["Content-Type"], "font/woff2")
                self.assertEqual(res["headers"]["Cache-Control"], "public, max-age=31536000, immutable")
                self.assertNotIn("Content-Encoding", res["headers"])
                self.assertEqual(res["body"], WOFF2_PATH.read_bytes())

                cached = _wsgi_get(
                    self.app,
                    "/cfb/assets/sportsrank-serif-bold.woff2",
                    query=query,
                    headers={"If-None-Match": res["headers"]["ETag"]},
                )
                self.assertEqual((cached["code"], cached["body"]), (304, b""))

        # 3. Container bundle includes WOFF2, fallback TTF, and OFL license
        # The release check links website/ into its checkout and the publisher refuses linked
        # sources, so read a real copy. Links inside the sources stay links and are still refused.
        with tempfile.TemporaryDirectory() as staging:
            staging = Path(staging).resolve()
            for source in ("web", "website/cfb/assets", "website/cbb/assets"):
                shutil.copytree(ROOT / source, staging / source, symlinks=True,
                                ignore=shutil.ignore_patterns("__pycache__"))
            bundle_paths = _full_context_paths(staging)
        for rel in (
            Path("website/cfb/assets/sportsrank-serif-bold.woff2"),
            Path("website/cfb/assets/pt-serif-bold.ttf"),
            Path("website/cfb/assets/pt-serif-license.txt"),
        ):
            self.assertTrue((ROOT / rel).is_file(), rel)
            self.assertIn(rel, bundle_paths)


if __name__ == "__main__":
    unittest.main()
