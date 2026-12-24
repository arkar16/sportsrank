"""Tests for Pillar 2B: expanded/sharded sitemaps, dynamic 1200x630 OG PNG cards, Atom feeds, and About/Methodology."""

from __future__ import annotations

from contextlib import closing
from io import BytesIO
import json
from pathlib import Path
import re
import sqlite3
import struct
import tempfile
import unittest
from urllib.parse import urlsplit
from xml.etree import ElementTree

from lxml import html
from PIL import Image

from tests.test_web_site import _build_fixture_site, _wsgi_call
from web.app import create_app
from web.export_db import export_database
from web.feeds import ATOM_NS, combined_feed_xml, sport_weekly_feed_xml
from web.legacy import PUBLIC_ORIGIN
from web.og_image import (
    FEATURE_SPECS,
    OG_HEIGHT,
    OG_WIDTH,
    clear_og_cache,
    export_og_images,
    og_image_url,
    og_image_url_for_db,
    render_og_feature,
    render_og_program,
    render_og_team_season,
    stored_og_image,
)
from web.render import DESCRIPTION_LIMIT
from web.render_about import render_about, render_methodology
from web.schema import connect_readonly
from web.seo import (
    BLOCKED_CRAWLERS,
    ROBOTS_ONLY_CRAWLERS,
    ROBOTS_TXT,
    SITEMAP_MAX_URLS,
    SITEMAP_SHARDS,
    is_blocked_crawler,
    sitemap_index_xml,
    sitemap_shard_xml,
    sitemap_xml,
)

SITEMAP_NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
ATOM_Q = f"{{{ATOM_NS}}}"
RFC3339_UTC = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
REAL_SERVING_DB = Path(
    "/home/aryak/.t3/worktrees/sportsrank/t3-4451fc92-cd8fdf2f26d5c079/.scratch/committee/serving.sqlite3"
)
PRIVATE_LEAK_TOKENS = (
    "www.sportsrank.top",
    "/home/",
    "gmail.com",
    "sportsrank-837af",
    "CFBD_API_KEY",
    "arya",
)


def _assert_valid_og_png(test: unittest.TestCase, data: bytes | None, label: str = "") -> None:
    test.assertIsInstance(data, bytes, label)
    assert data is not None
    test.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"), f"{label}: missing PNG signature")
    # Parse IHDR chunk directly (bytes 8..33)
    ihdr_len = struct.unpack(">I", data[8:12])[0]
    ihdr_type = data[12:16]
    test.assertEqual(ihdr_type, b"IHDR", label)
    test.assertEqual(ihdr_len, 13, label)
    width, height = struct.unpack(">II", data[16:24])
    test.assertEqual((width, height), (OG_WIDTH, OG_HEIGHT), label)
    with Image.open(BytesIO(data)) as img:
        img.verify()
    with Image.open(BytesIO(data)) as img:
        test.assertEqual(img.size, (OG_WIDTH, OG_HEIGHT), label)
        test.assertEqual(img.format, "PNG", label)


def _assert_valid_atom(test: unittest.TestCase, data: bytes, *, min_entries: int = 1) -> ElementTree.Element:
    root = ElementTree.fromstring(data)
    test.assertEqual(root.tag, f"{ATOM_Q}feed")
    feed_id = root.findtext(f"{ATOM_Q}id") or ""
    test.assertTrue(feed_id.startswith(PUBLIC_ORIGIN + "/"), feed_id)
    test.assertTrue((root.findtext(f"{ATOM_Q}title") or "").strip())
    updated = root.findtext(f"{ATOM_Q}updated") or ""
    test.assertRegex(updated, RFC3339_UTC)

    links = root.findall(f"{ATOM_Q}link")
    self_links = [el.get("href", "") for el in links if el.get("rel") == "self"]
    alt_links = [el.get("href", "") for el in links if el.get("rel") == "alternate"]
    test.assertEqual(len(self_links), 1)
    test.assertEqual(len(alt_links), 1)
    test.assertTrue(self_links[0].startswith(PUBLIC_ORIGIN + "/"))
    test.assertTrue(alt_links[0].startswith(PUBLIC_ORIGIN + "/"))

    entries = root.findall(f"{ATOM_Q}entry")
    test.assertGreaterEqual(len(entries), min_entries)
    seen_ids: set[str] = set()
    for entry in entries:
        eid = entry.findtext(f"{ATOM_Q}id") or ""
        test.assertTrue(eid.startswith(PUBLIC_ORIGIN + "/"), eid)
        test.assertNotIn(eid, seen_ids, f"duplicate Atom entry id: {eid}")
        seen_ids.add(eid)
        test.assertTrue((entry.findtext(f"{ATOM_Q}title") or "").strip())
        e_updated = entry.findtext(f"{ATOM_Q}updated") or ""
        test.assertRegex(e_updated, RFC3339_UTC)
        e_link = entry.find(f"{ATOM_Q}link")
        test.assertIsNotNone(e_link)
        assert e_link is not None
        test.assertTrue((e_link.get("href") or "").startswith(PUBLIC_ORIGIN + "/"))
        test.assertTrue((entry.findtext(f"{ATOM_Q}summary") or "").strip())
    return root


class FixtureSeoOgFeedsAboutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        root = Path(tmp.name)
        _build_fixture_site(root / "website")
        cls.db_path = root / "sportsrank.sqlite3"
        export_database(root / "website", cls.db_path, release_id="pillar-2b-fixture")
        with closing(sqlite3.connect(cls.db_path)) as db, db:
            db.execute("DELETE FROM pages")
        cls.con = connect_readonly(cls.db_path)
        cls.addClassCleanup(cls.con.close)

    def tearDown(self):
        clear_og_cache()

    def test_crawler_blocklist_and_robots_untouched(self):
        self.assertIn("ClaudeBot", BLOCKED_CRAWLERS)
        self.assertIn("GPTBot", BLOCKED_CRAWLERS)
        self.assertEqual(ROBOTS_ONLY_CRAWLERS, ("Google-Extended", "Applebot-Extended"))
        self.assertTrue(is_blocked_crawler("Mozilla/5.0 ClaudeBot/1.0"))
        self.assertTrue(is_blocked_crawler("Mozilla/5.0 GPTBot/1.2"))
        for search_ua in ("OAI-SearchBot/1.0", "PerplexityBot/1.0", "Claude-SearchBot/1.0", "Googlebot/2.1"):
            self.assertFalse(is_blocked_crawler(search_ua), search_ua)
        self.assertIn(b"Sitemap: https://sportsrank.top/sitemap.xml\n", ROBOTS_TXT)

    def test_fixture_sitemap_stays_urlset_and_adds_team_and_conference_seasons(self):
        xml = sitemap_xml(self.con, include_info_pages=True)
        root = ElementTree.fromstring(xml)
        self.assertEqual(root.tag, f"{SITEMAP_NS}urlset")
        locs = [el.text for el in root.findall(f"{SITEMAP_NS}url/{SITEMAP_NS}loc")]
        self.assertEqual(len(locs), len(set(locs)))
        paths = {urlsplit(loc).path for loc in locs}
        for expected in (
            "/",
            "/changelog",
            "/about",
            "/methodology",
            "/cfb/teams/alabama/2025",
            "/cfb/teams/oregon/2025",
            "/cbb/teams/texas/2027",
            "/cfb/conferences/sec/2025",
        ):
            self.assertIn(expected, paths)

    def test_sitemap_respects_max_urls_guard_and_pages_exclusion(self):
        capped = ElementTree.fromstring(sitemap_xml(self.con, include_info_pages=True, max_urls=12))
        capped_locs = [el.text for el in capped.findall(f"{SITEMAP_NS}url/{SITEMAP_NS}loc")]
        self.assertEqual(len(capped_locs), 12)
        self.assertIn(PUBLIC_ORIGIN + "/", capped_locs)

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        copy_path = Path(tmp.name) / "copy.sqlite3"
        with closing(sqlite3.connect(self.db_path)) as src, closing(sqlite3.connect(copy_path)) as dst:
            src.backup(dst)
        with closing(sqlite3.connect(copy_path)) as db, db:
            db.execute(
                "INSERT INTO pages(canonical_path, html_zlib) VALUES (?, ?)",
                ("/cfb/teams/alabama/2025", b"x"),
            )
        with closing(connect_readonly(copy_path)) as rcon:
            xml = sitemap_xml(rcon, include_info_pages=True)
            self.assertNotIn(b"/cfb/teams/alabama/2025</loc>", xml)
            shard = sitemap_shard_xml(rcon, "cfb-seasons")
            assert shard is not None
            self.assertNotIn(b"/cfb/teams/alabama/2025</loc>", shard)

    def test_sitemap_index_and_shards_on_fixture(self):
        idx_root = ElementTree.fromstring(sitemap_index_xml(self.con))
        self.assertEqual(idx_root.tag, f"{SITEMAP_NS}sitemapindex")
        shard_locs = [el.text for el in idx_root.findall(f"{SITEMAP_NS}sitemap/{SITEMAP_NS}loc")]
        self.assertEqual(
            shard_locs,
            [f"{PUBLIC_ORIGIN}/sitemaps/{name}.xml" for name in SITEMAP_SHARDS],
        )

        union_paths: set[str] = set()
        for shard in SITEMAP_SHARDS:
            payload = sitemap_shard_xml(self.con, shard)
            self.assertIsNotNone(payload, shard)
            assert payload is not None
            root = ElementTree.fromstring(payload)
            self.assertEqual(root.tag, f"{SITEMAP_NS}urlset", shard)
            paths = {urlsplit(el.text).path for el in root.findall(f"{SITEMAP_NS}url/{SITEMAP_NS}loc")}
            union_paths |= paths
            if shard == "core":
                self.assertIn("/about", paths)
                self.assertIn("/methodology", paths)
            elif shard == "cfb-seasons":
                self.assertIn("/cfb/teams/alabama/2025", paths)
                self.assertTrue(all(p.startswith("/cfb/teams/") for p in paths))
            elif shard == "cbb-seasons":
                self.assertIn("/cbb/teams/texas/2027", paths)
                self.assertTrue(all(p.startswith("/cbb/teams/") for p in paths))
            elif shard == "conferences":
                self.assertIn("/cfb/conferences/sec/2025", paths)
                self.assertTrue(all("/conferences/" in p for p in paths))

        full_root = ElementTree.fromstring(sitemap_xml(self.con, include_info_pages=True))
        full_paths = {urlsplit(el.text).path for el in full_root.findall(f"{SITEMAP_NS}url/{SITEMAP_NS}loc")}
        self.assertEqual(union_paths, full_paths)

        for bad_shard in ("", "unknown", "../core", "CORE", "all", "cfb-seasons.xml"):
            self.assertIsNone(sitemap_shard_xml(self.con, bad_shard), bad_shard)

    def test_og_image_url_mapping_and_validation(self):
        self.assertEqual(og_image_url("/cfb/teams/georgia/2026"), "/og/team/cfb/georgia/2026.png")
        self.assertEqual(og_image_url("/cbb/teams/illinois/2027"), "/og/team/cbb/illinois/2027.png")
        self.assertEqual(og_image_url("/cbb/teams/118/2027"), "/og/team/cbb/118/2027.png")
        self.assertEqual(og_image_url("/cfb/teams/georgia"), "/og/program/cfb/georgia.png")
        self.assertEqual(og_image_url("/cfb/chaos"), "/og/feature/cfb/chaos.png")
        self.assertEqual(og_image_url("/cfb/rewrite-history"), "/og/feature/cfb/rewrite-history.png")
        self.assertEqual(og_image_url("/cfb/poll-mixer"), "/og/feature/cfb/poll-mixer.png")
        self.assertEqual(og_image_url("/double"), "/og/feature/all/double.png")
        # Reject unmapped, wrong-sport, query-bearing, or hostile paths
        for rejected in (
            "/",
            "/cfb",
            "/cfb/2026",
            "/cbb/rewrite-history",
            "/cbb/old-money",
            "/cfb/unknown-feature",
            "/cfb/teams/georgia/2026?x=1",
            "/cfb/teams/../etc/2026",
            "/cfb/teams/Georgia/2026",
            "/cfb/teams/georgia/1700",
            "",
        ):
            self.assertIsNone(og_image_url(rejected), rejected)

    def test_og_cards_reject_invalid_and_hostile_inputs(self):
        for bad_team in ("", "nonexistent-school", "../etc/passwd", "<script>alert(1)</script>", "ALABAMA", "a" * 90):
            self.assertIsNone(render_og_team_season(self.con, "cfb", bad_team, 2025), bad_team)
            self.assertIsNone(render_og_program(self.con, "cfb", bad_team), bad_team)
        for bad_sport in ("", "nfl", "all", "../cfb"):
            self.assertIsNone(render_og_team_season(self.con, bad_sport, "alabama", 2025), bad_sport)
            self.assertIsNone(render_og_program(self.con, bad_sport, "alabama"), bad_sport)
        for bad_year in (1700, 2200, True, False, "2025"):  # type: ignore[arg-type]
            self.assertIsNone(render_og_team_season(self.con, "cfb", "alabama", bad_year), repr(bad_year))
        for bad_feat in ("", "not-a-feature", "../chaos", "<svg>", "CHAOS"):
            self.assertIsNone(render_og_feature(self.con, "cfb", bad_feat), bad_feat)
        self.assertIsNone(render_og_feature(self.con, "cbb", "rewrite-history"))
        self.assertIsNone(render_og_feature(self.con, "cbb", "old-money"))

    def test_fixture_og_cards_and_lru_cache(self):
        clear_og_cache()
        card1 = render_og_team_season(self.con, "cfb", "alabama", 2025)
        _assert_valid_og_png(self, card1, "fixture alabama 2025")
        card2 = render_og_team_season(self.con, "cfb", "alabama", 2025)
        self.assertIs(card1, card2)  # exact cached bytes object on LRU hit
        prog = render_og_program(self.con, "cfb", "alabama")
        _assert_valid_og_png(self, prog, "fixture alabama program")
        feat = render_og_feature(self.con, "cfb", "chaos")
        _assert_valid_og_png(self, feat, "fixture cfb chaos")

    def test_prerendered_og_images_and_quantization(self):
        self.assertEqual(
            og_image_url_for_db(self.con, "/cfb/teams/alabama/2026"),
            "/og/team/cfb/alabama/2026.png",
        )
        self.assertEqual(
            og_image_url_for_db(self.con, "/cfb/teams/oregon/2025"),
            "/og/team/cfb/oregon/2025.png",
        )
        # Prior finished #2 is intentionally not pre-rendered in og_images.
        self.assertIsNone(og_image_url_for_db(self.con, "/cfb/teams/alabama/2025"))
        self.assertIsNone(og_image_url_for_db(self.con, "/cfb/teams/nonexistent/2025"))
        png = stored_og_image(self.con, "/og/team/cfb/alabama/2026.png")
        _assert_valid_og_png(self, png, "stored quantized alabama 2026")
        assert png is not None
        with Image.open(BytesIO(png)) as img:
            self.assertEqual(img.mode, "P")
        self.assertLess(len(png), 40_000)

        # Missing table degrades cleanly without raising.
        with closing(sqlite3.connect(":memory:")) as empty_con:
            empty_con.row_factory = sqlite3.Row
            self.assertIsNone(stored_og_image(empty_con, "/og/team/cfb/alabama/2025.png"))
            self.assertIsNone(og_image_url_for_db(empty_con, "/cfb/teams/alabama/2025"))
            self.assertEqual(export_og_images(empty_con), {"og_images": 0})

    def test_cbb_numeric_alias_single_hop_redirects(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        assets = root / "website"
        _build_fixture_site(assets)
        db_path = root / "alias.sqlite3"
        export_database(assets, db_path, release_id="alias-test")
        with closing(sqlite3.connect(db_path)) as db, db:
            db.execute("DELETE FROM pages")
            cbb_id, prog_id = db.execute(
                "SELECT s.sport_id, p.program_id FROM sports s JOIN programs p USING(sport_id) "
                "WHERE s.slug='cbb' AND p.slug='texas'"
            ).fetchone()
            db.execute("UPDATE programs SET slug='illinois', canonical_name='Illinois' WHERE program_id=?", (prog_id,))
            db.execute("INSERT INTO program_aliases(sport_id, alias_slug, program_id) VALUES (?, '118', ?)", (cbb_id, prog_id))
            db.execute("DELETE FROM og_images WHERE path='/og/team/cbb/texas/2027.png'")
            export_og_images(db, assets)

        app = create_app(db_path, assets)
        self.addCleanup(app.close)
        for src_path, dst_path in (
            ("/cbb/teams/118/2027.html", "/cbb/teams/illinois/2027"),
            ("/cbb/teams/118/2027/", "/cbb/teams/illinois/2027"),
            ("/cbb/teams/118/2027", "/cbb/teams/illinois/2027"),
            ("/cbb/teams/118/index.html", "/cbb/teams/illinois"),
            ("/cbb/teams/118/", "/cbb/teams/illinois"),
            ("/cbb/teams/118", "/cbb/teams/illinois"),
            ("/og/team/cbb/118/2027.png", "/og/team/cbb/illinois/2027.png"),
            ("/og/program/cbb/118.png", "/og/program/cbb/illinois.png"),
        ):
            with self.subTest(src_path=src_path):
                code, headers, _ = _wsgi_call(app, src_path)
                self.assertEqual(code, 301, src_path)
                self.assertEqual(headers["Location"], dst_path, src_path)
        code, _, body = _wsgi_call(app, "/og/team/cbb/illinois/2027.png")
        self.assertEqual(code, 200)
        _assert_valid_og_png(self, body, "served canonical CBB OG PNG")

    def test_fixture_feeds_are_valid_atom_and_escape_hostile_names(self):
        _assert_valid_atom(self, combined_feed_xml(self.con), min_entries=3)
        cfb_xml = sport_weekly_feed_xml(self.con, "cfb")
        cbb_xml = sport_weekly_feed_xml(self.con, "cbb")
        self.assertIsNotNone(cfb_xml)
        self.assertIsNotNone(cbb_xml)
        assert cfb_xml is not None and cbb_xml is not None
        _assert_valid_atom(self, cfb_xml, min_entries=1)
        _assert_valid_atom(self, cbb_xml, min_entries=1)
        self.assertIsNone(sport_weekly_feed_xml(self.con, "nfl"))
        self.assertIsNone(sport_weekly_feed_xml(self.con, ""))

        # Hostile team name must stay cleanly XML-escaped.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        hostile_db = Path(tmp.name) / "hostile.sqlite3"
        with closing(sqlite3.connect(self.db_path)) as src, closing(sqlite3.connect(hostile_db)) as dst:
            src.backup(dst)
        with closing(sqlite3.connect(hostile_db)) as db, db:
            db.execute("UPDATE programs SET canonical_name = ? WHERE slug = 'alabama'", ('Evil & <script>"U"',))
        with closing(connect_readonly(hostile_db)) as hcon:
            xml = sport_weekly_feed_xml(hcon, "cfb")
            assert xml is not None
            _assert_valid_atom(self, xml, min_entries=1)
            self.assertIn(b"Evil &amp; &lt;script&gt;", xml)

    def test_about_and_methodology_pages_on_fixture(self):
        for renderer, path, required_links in (
            (render_about, "/about", ("/methodology", "/changelog", "/cfb", "/cbb", "/feed.xml")),
            (
                render_methodology,
                "/methodology",
                ("/cfb/performance", "/cbb/performance", "/cfb/rewrite-history/method", "/about"),
            ),
        ):
            with self.subTest(path=path):
                page_html = renderer(self.con)
                doc = html.document_fromstring(page_html)
                head = doc.find("head")
                self.assertEqual(head.xpath("link[@rel='canonical']/@href"), [PUBLIC_ORIGIN + path])
                descs = head.xpath("meta[@name='description']/@content")
                self.assertEqual(len(descs), 1)
                self.assertTrue(descs[0].strip())
                self.assertLessEqual(len(descs[0]), DESCRIPTION_LIMIT)
                ld = [json.loads(s.text) for s in head.xpath("script[@type='application/ld+json']")]
                crumbs = [d for d in ld if d.get("@type") == "BreadcrumbList"]
                self.assertEqual(len(crumbs), 1)
                self.assertEqual(crumbs[0]["itemListElement"][-1]["item"], PUBLIC_ORIGIN + path)

                hrefs = set(doc.xpath("//main//a/@href"))
                for req in required_links:
                    self.assertIn(req, hrefs, f"{path} missing link {req}")

                lower = page_html.lower()
                for token in PRIVATE_LEAK_TOKENS:
                    self.assertNotIn(token.lower(), lower, f"{path} leaked private token {token!r}")


@unittest.skipUnless(REAL_SERVING_DB.is_file(), "Dec 24 serving.sqlite3 not present")
class RealServingDbSeoOgFeedsAboutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.con = connect_readonly(REAL_SERVING_DB, immutable=True)
        cls.addClassCleanup(cls.con.close)

    def tearDown(self):
        clear_og_cache()

    def test_real_db_sitemap_is_urlset_under_50000_with_team_and_conf_seasons(self):
        xml = sitemap_xml(self.con, include_info_pages=True)
        root = ElementTree.fromstring(xml)
        self.assertEqual(root.tag, f"{SITEMAP_NS}urlset")
        locs = [el.text for el in root.findall(f"{SITEMAP_NS}url/{SITEMAP_NS}loc")]
        self.assertEqual(len(locs), len(set(locs)))
        self.assertGreater(len(locs), 35_000)
        self.assertLess(len(locs), SITEMAP_MAX_URLS)
        paths = {urlsplit(loc).path for loc in locs}
        for expected in (
            "/",
            "/about",
            "/methodology",
            "/cfb/teams/georgia/2026",
            "/cfb/conferences/sec/2026",
            "/cbb/teams/118/2027",
            "/cbb/conferences/big-ten/2027",
        ):
            self.assertIn(expected, paths)

    def test_real_db_sitemap_index_and_shards_match_full_urlset(self):
        idx_root = ElementTree.fromstring(sitemap_index_xml(self.con))
        self.assertEqual(idx_root.tag, f"{SITEMAP_NS}sitemapindex")
        sitemaps = idx_root.findall(f"{SITEMAP_NS}sitemap")
        self.assertEqual(len(sitemaps), 4)
        for sm in sitemaps:
            lastmod = sm.findtext(f"{SITEMAP_NS}lastmod") or ""
            self.assertRegex(lastmod, RFC3339_UTC)

        union_paths: set[str] = set()
        for shard in SITEMAP_SHARDS:
            payload = sitemap_shard_xml(self.con, shard)
            self.assertIsNotNone(payload, shard)
            assert payload is not None
            root = ElementTree.fromstring(payload)
            self.assertEqual(root.tag, f"{SITEMAP_NS}urlset")
            locs = [el.text for el in root.findall(f"{SITEMAP_NS}url/{SITEMAP_NS}loc")]
            self.assertGreater(len(locs), 0, shard)
            self.assertLess(len(locs), SITEMAP_MAX_URLS, shard)
            union_paths |= {urlsplit(loc).path for loc in locs}

        full_root = ElementTree.fromstring(sitemap_xml(self.con, include_info_pages=True))
        full_paths = {urlsplit(el.text).path for el in full_root.findall(f"{SITEMAP_NS}url/{SITEMAP_NS}loc")}
        self.assertEqual(union_paths, full_paths)

    def test_real_db_og_cards_georgia_cbb_and_all_features(self):
        _assert_valid_og_png(self, render_og_team_season(self.con, "cfb", "georgia", 2026), "Georgia 2026")
        _assert_valid_og_png(self, render_og_program(self.con, "cfb", "georgia"), "Georgia program")
        _assert_valid_og_png(self, render_og_team_season(self.con, "cbb", "118", 2027), "Illinois CBB 2027")
        _assert_valid_og_png(self, render_og_program(self.con, "cbb", "118"), "Illinois CBB program")

        for slug, spec in FEATURE_SPECS.items():
            sport = "all" if "all" in spec.sports else ("cfb" if "cfb" in spec.sports else "cbb")
            _assert_valid_og_png(self, render_og_feature(self.con, sport, slug), f"feature {sport}/{slug}")

        # Hostile/nonexistent rejected even on real DB
        self.assertIsNone(render_og_team_season(self.con, "cfb", "georgia", 1850))
        self.assertIsNone(render_og_team_season(self.con, "cfb", "../georgia", 2026))
        self.assertIsNone(render_og_feature(self.con, "cfb", "injected-title"))

    def test_real_db_atom_feeds(self):
        combined = _assert_valid_atom(self, combined_feed_xml(self.con), min_entries=8)
        titles = [e.findtext(f"{ATOM_Q}title") or "" for e in combined.findall(f"{ATOM_Q}entry")]
        self.assertTrue(any("Georgia" in t for t in titles), titles)
        self.assertTrue(any("Site update:" in t for t in titles), titles)

        cfb_xml = sport_weekly_feed_xml(self.con, "cfb")
        cbb_xml = sport_weekly_feed_xml(self.con, "cbb")
        assert cfb_xml is not None and cbb_xml is not None
        cfb_root = _assert_valid_atom(self, cfb_xml, min_entries=5)
        cbb_root = _assert_valid_atom(self, cbb_xml, min_entries=5)
        cfb_titles = [e.findtext(f"{ATOM_Q}title") or "" for e in cfb_root.findall(f"{ATOM_Q}entry")]
        cbb_titles = [e.findtext(f"{ATOM_Q}title") or "" for e in cbb_root.findall(f"{ATOM_Q}entry")]
        self.assertTrue(any("Chaos Index" in t for t in cfb_titles), cfb_titles)
        self.assertTrue(any("biggest movers" in t.lower() for t in cfb_titles), cfb_titles)
        self.assertTrue(any("Chaos Index" in t for t in cbb_titles), cbb_titles)

    def test_real_db_about_and_methodology_archive_spans(self):
        about_html = render_about(self.con)
        self.assertIn("1897–2026", about_html)
        self.assertIn("1949–2027", about_html)
        self.assertIn("/methodology", about_html)
        self.assertIn("/feed.xml", about_html)
        method_html = render_methodology(self.con)
        self.assertIn("Student-t", method_html)
        self.assertIn("/cfb/performance", method_html)
        self.assertIn("/cbb/performance", method_html)
        self.assertIn("/cfb/rewrite-history/method", method_html)
        for text in (about_html.lower(), method_html.lower()):
            for token in PRIVATE_LEAK_TOKENS:
                self.assertNotIn(token.lower(), text)


if __name__ == "__main__":
    unittest.main()
