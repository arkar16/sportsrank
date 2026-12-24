"""Canonical URLs, descriptions, link-preview tags, structured data and sitemap hubs on rendered pages."""

from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import urlsplit
from xml.etree import ElementTree

from lxml import html

from scripts.verify_data_release import _CORE_HTML_ROUTES
from tests.test_web_site import _build_fixture_site, _wsgi_call
from web.app import create_app
from web.export_db import export_database
from web.legacy import PUBLIC_ORIGIN
from web.og_image import og_image_url_for_db
from web.render import DESCRIPTION_LIMIT, clip_description, json_ld_script

ROOT = Path(__file__).resolve().parents[1]
WWW_ORIGIN = "https://www.sportsrank.top"
HOSTILE = 'Evil</script><script>alert("x")</script> & "Co" <b>'

# One route of each parameterized page type the fixture can serve, beside the release gate's core routes.
PARAMETERIZED = (
    "/cfb/teams/alabama", "/cfb/teams/alabama/2025", "/cbb/teams/texas/2027",
    "/cfb/2025", "/cfb/2025/final", "/cfb/2025/w1", "/cbb/seasons/2027", "/cbb/seasons/2027/weeks/1",
    "/cfb/2025/w1/results", "/cfb/2025/w1/spreads", "/cfb/2025/w1/schedule", "/cfb/2025/results",
    "/cfb/history/champions", "/cfb/history/last-place", "/cfb/history/conference-honors",
    "/cfb/performance/2025", "/cbb/performance/2027", "/cbb/seasons/2027/progression",
    "/cfb/conferences/sec", "/cfb/conferences/2025", "/cfb/conferences/sec/2025",
    "/cbb/editions/2026-11-19T185800Z",
    "/cfb/compare?a=alabama&b=oregon", "/cfb/matchup?a=alabama&b=oregon", "/search?q=alabama",
    "/cfb/simulator", "/cbb/simulator",
)
# Routes the fixture has no data for. Each returns the 404 page.
FIXTURE_MISSING = {"/cbb/conferences", "/cbb/performance", "/excitement/bev", "/excitement/aev"}

# Same page, different view state: each pair must share one canonical URL.
VIEW_STATE = (
    ("/cfb/2025", "/cfb/2025?conference=sec"),
    ("/cbb/seasons/2027", "/cbb/seasons/2027?conference=big-12"),
    ("/cfb/teams", "/cfb/teams?q=ala"),
    ("/cfb/games", "/cfb/games?scope=current&metric=best&limit=50&team=alabama"),
    ("/cbb/games", "/cbb/games?scope=current"),
    ("/cfb/records", "/cfb/records?table=peak&era=2020s&limit=100"),
    ("/cfb/performance/explore", "/cfb/performance/explore?season=2025&venue=home&bucket=0-3"),
    ("/cfb/playoff", "/cfb/playoff?pick_r1=oregon"),
    ("/cfb/simulator?conf=sec", "/cfb/simulator?conf=sec&predict=cors"),
    ("/cfb/compare?a=alabama&b=oregon", "/cfb/compare?b=oregon&a=alabama&order=asc&span=overlap"),
    ("/cfb/compare?a=alabama&b=oregon", "/cfb/compare?a=Alabama&b=oregon"),
    ("/search", "/search?q=alabama&sport=cfb"),
    ("/", "/?utm_source=x&ref=%3Cscript%3E"),
    ("/cfb/teams/alabama/2025", "/cfb/teams/alabama/2025?utm_campaign=share&x=%22%3E"),
)
SCORE = re.compile(r"(?<![\d.])\d{1,3}\s?[-–]\s?\d{1,3}(?![\d.])")


def _strings(value):
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in _strings(v)]
    return [value] if isinstance(value, str) else []


def _head(page):
    head = page.find("head")
    return {
        "title": head.findtext("title"),
        "canonical": head.xpath("link[@rel='canonical']/@href"),
        "description": head.xpath("meta[@name='description']/@content"),
        "og": {m.get("property"): m.get("content") for m in head.xpath("meta[starts-with(@property,'og:')]")},
        "twitter": {m.get("name"): m.get("content") for m in head.xpath("meta[starts-with(@name,'twitter:')]")},
        "robots": head.xpath("meta[@name='robots']/@content"),
        "ld": [json.loads(s.text) for s in head.xpath("script[@type='application/ld+json']")],
    }


class SocialTagTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        root = Path(tmp.name)
        cls.assets_dir = root / "website"
        _build_fixture_site(cls.assets_dir)
        cls.db_path = root / "sportsrank.sqlite3"
        export_database(cls.assets_dir, cls.db_path, release_id="social-tags")
        with closing(sqlite3.connect(cls.db_path)) as db, db:
            # Imported compatibility pages carry their own markup; every route here renders dynamically.
            db.execute("DELETE FROM pages")
        cls.app = create_app(cls.db_path, cls.assets_dir)
        cls.addClassCleanup(cls.app.close)

    def get(self, path, status=200):
        code, headers, body = _wsgi_call(self.app, path)
        self.assertEqual(code, status, path)
        return body.decode("utf-8")

    def meta(self, path, status=200):
        return _head(html.document_fromstring(self.get(path, status)))

    def assert_social(self, path, info):
        self.assertEqual(len(info["canonical"]), 1, path)
        canonical = info["canonical"][0]
        self.assertTrue(canonical.startswith(PUBLIC_ORIGIN + "/"), canonical)
        self.assertEqual(len(info["description"]), 1, path)
        description = info["description"][0]
        self.assertTrue(description.strip(), path)
        self.assertLessEqual(len(description), DESCRIPTION_LIMIT, path)
        self.assertEqual(description, " ".join(description.split()), path)
        og, twitter = info["og"], info["twitter"]
        self.assertEqual(og["og:title"], info["title"], path)
        self.assertEqual(og["og:description"], description, path)
        self.assertEqual(og["og:url"], canonical, path)
        self.assertEqual(og["og:type"], "website", path)
        self.assertEqual(og["og:site_name"], "SportsRank", path)
        expected_og = og_image_url_for_db(self.app._db(), canonical.removeprefix(PUBLIC_ORIGIN))
        if expected_og is not None:
            self.assertEqual(twitter["twitter:card"], "summary_large_image", path)
            self.assertEqual(og["og:image"], PUBLIC_ORIGIN + expected_og, path)
            self.assertEqual(twitter["twitter:image"], PUBLIC_ORIGIN + expected_og, path)
        else:
            self.assertEqual(twitter["twitter:card"], "summary", path)
            self.assertEqual(og["og:image"], PUBLIC_ORIGIN + "/apple-touch-icon.png", path)
        self.assertEqual(twitter["twitter:title"], info["title"], path)
        self.assertEqual(twitter["twitter:description"], description, path)
        self.assertFalse(info["robots"], path)
        return canonical

    def test_core_and_parameterized_routes_have_one_canonical_and_matching_social_tags(self):
        for path in (*_CORE_HTML_ROUTES, *PARAMETERIZED):
            with self.subTest(path=path):
                if path in FIXTURE_MISSING:
                    self.assertFalse(self.meta(path, 404)["canonical"])
                    continue
                canonical = self.assert_social(path, self.meta(path))
                # The canonical URL names a page the router serves.
                code, _, _ = _wsgi_call(self.app, canonical.removeprefix(PUBLIC_ORIGIN))
                self.assertEqual(code, 200, canonical)

    def test_canonical_is_the_page_path_or_its_normalized_document_selector(self):
        expected = {
            "/cfb/teams/alabama/2025": "/cfb/teams/alabama/2025",
            "/cbb/seasons/2027/weeks/1": "/cbb/seasons/2027/weeks/1",
            "/cbb/2027": "/cbb/seasons/2027",
            "/cfb/2025/w1/results": "/cfb/2025/w1/results",
            "/cfb/simulator?conf=sec": "/cfb/simulator?conf=sec",
            "/cfb/simulator?conf=nope": "/cfb/simulator",
            "/cfb/compare?a=Alabama&b=Oregon": "/cfb/compare?a=alabama&b=oregon",
            "/cfb/compare?a=alabama": "/cfb/compare",
            "/cfb/matchup?b=oregon&a=alabama&year_b=2026&site=neutral": "/cfb/matchup?a=alabama&year_a=2026&b=oregon&year_b=2026",
            "/cfb/matchup?a=alabama&b=oregon&site=home": "/cfb/matchup?a=alabama&year_a=2026&b=oregon&year_b=2026&site=home",
        }
        for path, canonical in expected.items():
            with self.subTest(path=path):
                self.assertEqual(self.meta(path)["canonical"], [PUBLIC_ORIGIN + canonical])

    def test_view_state_and_unknown_query_parameters_do_not_change_the_canonical_url(self):
        for plain, with_state in VIEW_STATE:
            with self.subTest(path=with_state):
                base, varied = self.meta(plain), self.meta(with_state)
                self.assertEqual(varied["canonical"], base["canonical"])
                self.assertEqual(varied["og"]["og:url"], base["canonical"][0])
                self.assertEqual(varied["description"], base["description"])
                self.assertNotIn("utm", varied["canonical"][0])
                self.assertNotIn("<", varied["canonical"][0])

    def test_bracket_season_is_part_of_the_canonical_but_picks_are_not(self):
        for path in ("/cfb/playoff", "/cfb/playoff?year=2026", "/cfb/playoff?year=2026&pick_x=oregon"):
            with self.subTest(path=path):
                self.assertEqual(self.meta(path)["canonical"], [PUBLIC_ORIGIN + "/cfb/playoff"])

    def test_error_pages_have_noindex_and_no_canonical(self):
        for path in ("/no-such-page", "/cfb/teams/no-such-team", "/cfb/1700"):
            with self.subTest(path=path):
                info = self.meta(path, 404)
                self.assertEqual(info["robots"], ["noindex"])
                self.assertFalse(info["canonical"])
                self.assertNotIn("og:url", info["og"])

    def test_no_page_or_web_module_names_the_www_origin(self):
        for path in (*_CORE_HTML_ROUTES, *PARAMETERIZED, "/no-such-page"):
            with self.subTest(path=path):
                code, _, body = _wsgi_call(self.app, path)
                self.assertNotIn(WWW_ORIGIN.encode(), body)
        for source in sorted((ROOT / "web").glob("*.py")):
            with self.subTest(source=source.name):
                self.assertNotIn(WWW_ORIGIN, source.read_text(encoding="utf-8"))

    def test_spoiler_free_pages_describe_counts_not_scores(self):
        with closing(sqlite3.connect(self.db_path)) as db:
            finals = {f"{a}–{h}" for a, h in db.execute(
                "SELECT away_score, home_score FROM games WHERE home_score IS NOT NULL AND away_score IS NOT NULL")}
        self.assertTrue(finals)
        for path in ("/watch", "/excitement/grades"):
            with self.subTest(path=path):
                description = self.meta(path)["description"][0]
                self.assertIsNone(SCORE.search(description), description)
                for score in finals:
                    self.assertNotIn(score, description)
                    self.assertNotIn(score.replace("–", "-"), description)

    def test_home_page_declares_the_website_and_its_search(self):
        (website,) = self.meta("/")["ld"]
        self.assertEqual(website["@type"], "WebSite")
        self.assertEqual(website["url"], PUBLIC_ORIGIN + "/")
        target = website["potentialAction"]["target"]
        code, _, _ = _wsgi_call(self.app, urlsplit(target.replace("{search_term_string}", "alabama")).path + "?q=alabama")
        self.assertEqual(code, 200)

    def test_breadcrumbs_follow_the_page_hierarchy_and_end_at_the_canonical_url(self):
        for path in ("/cfb/teams/alabama/2025", "/cfb/2025/final", "/cfb/conferences/sec/2025",
                     "/cbb/seasons/2027/progression", "/cfb/performance/2025"):
            with self.subTest(path=path):
                info = self.meta(path)
                (crumbs,) = [d for d in info["ld"] if d["@type"] == "BreadcrumbList"]
                items = crumbs["itemListElement"]
                self.assertEqual([i["position"] for i in items], list(range(1, len(items) + 1)))
                self.assertEqual(items[-1]["item"], info["canonical"][0])
                for item in items:
                    code, _, _ = _wsgi_call(self.app, item["item"].removeprefix(PUBLIC_ORIGIN))
                    self.assertEqual(code, 200, item["item"])

    def test_json_ld_escaping_survives_a_closing_script_tag_and_quotes(self):
        block = json_ld_script({"name": HOSTILE, "line": "a b"})
        self.assertEqual(block.count("</script>"), 1)
        self.assertTrue(block.endswith("</script>"))
        self.assertNotIn("<b>", block)
        inner = block.removeprefix('<script type="application/ld+json">').removesuffix("</script>")
        self.assertEqual(json.loads(inner), {"name": HOSTILE, "line": "a b"})

    def test_hostile_team_names_stay_inside_their_json_ld_and_meta_tags(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db_path = Path(tmp.name) / "hostile.sqlite3"
        with closing(sqlite3.connect(self.db_path)) as src, closing(sqlite3.connect(db_path)) as dst:
            src.backup(dst)
        with closing(sqlite3.connect(db_path)) as db, db:
            db.execute("UPDATE programs SET canonical_name=? WHERE slug='alabama'", (HOSTILE,))
            sport_id, season_id = db.execute(
                "SELECT s.sport_id, sn.season_id FROM seasons sn JOIN sports s USING(sport_id) "
                "WHERE s.slug='cfb' AND sn.year=2026").fetchone()
            db.execute("INSERT INTO games(archive_game_id,season_id,week,home_school,away_school,home_handicap,"
                       "home_handicap_num,start_utc,date_only,status) VALUES (?,?,?,?,?,?,?,?,0,'scheduled')",
                       (987654, season_id, 3, HOSTILE, 'Other "U"', "-3.5", -3.5, "2026-09-19T23:30:00+00:00"))
        app = create_app(db_path, ROOT / "website")
        self.addCleanup(app.close)
        for path, kind in (("/cfb/teams/alabama", "BreadcrumbList"), ("/cfb/picks/2026/game-987654", "SportsEvent")):
            with self.subTest(path=path):
                code, _, body = _wsgi_call(app, path)
                self.assertEqual(code, 200)
                text = body.decode()
                head = text.split("</head>")[0]
                self.assertNotIn("<script>alert", head)
                page = html.document_fromstring(text)
                info = _head(page)
                (data,) = [d for d in info["ld"] if d["@type"] == kind]
                self.assertIn(HOSTILE, _strings(data))
                self.assertIn(HOSTILE[:20], info["description"][0])
                self.assertEqual(info["og"]["og:description"], info["description"][0])
                self.assertEqual(info["twitter"]["twitter:description"], info["description"][0])
                self.assertEqual(info["og"]["og:url"], info["canonical"][0])
                self.assertEqual(info["canonical"], [PUBLIC_ORIGIN + path])
        event = next(d for d in _head(html.document_fromstring(
            _wsgi_call(app, "/cfb/picks/2026/game-987654")[2].decode()))["ld"] if d["@type"] == "SportsEvent")
        self.assertEqual(event["homeTeam"]["name"], HOSTILE)
        self.assertEqual(event["awayTeam"]["name"], 'Other "U"')
        self.assertEqual(event["startDate"], "2026-09-19T23:30:00+00:00")

    def test_game_cards_without_a_start_time_have_no_sports_event(self):
        with closing(sqlite3.connect(self.db_path)) as db:
            row = db.execute(
                "SELECT sn.year, g.archive_game_id FROM games g JOIN seasons sn USING(season_id) JOIN sports s "
                "USING(sport_id) WHERE s.slug='cfb' AND g.archive_game_id IS NOT NULL AND g.home_handicap IS NOT NULL "
                "AND COALESCE(g.start_utc,'')=''").fetchone()
        if row is None:
            self.skipTest("fixture has no undated priced game")
        info = self.meta(f"/cfb/picks/{row[0]}/game-{row[1]}")
        self.assertFalse([d for d in info["ld"] if d["@type"] == "SportsEvent"])

    def test_release_gate_flags_missing_or_foreign_head_metadata(self):
        from scripts.verify_data_release import head_metadata_problem
        good = self.get("/cfb/2025").encode()
        self.assertIsNone(head_metadata_problem(good))
        canonical = f'<link rel="canonical" href="{PUBLIC_ORIGIN}/cfb/2025">'.encode()
        self.assertEqual(head_metadata_problem(good.replace(canonical, b"")), "0 canonical links")
        self.assertIn("is off", head_metadata_problem(good.replace(PUBLIC_ORIGIN.encode() + b"/cfb/2025\"",
                                                                   WWW_ORIGIN.encode() + b"/cfb/2025\"", 1)))
        self.assertEqual(head_metadata_problem(re.sub(rb'<meta name="description"[^>]*>', b"", good)), "no description")

    def test_descriptions_are_clipped_at_a_word_boundary(self):
        text = "word " * 60
        clipped = clip_description(text)
        self.assertLessEqual(len(clipped), DESCRIPTION_LIMIT)
        self.assertTrue(clipped.endswith("word…"))
        self.assertEqual(clip_description("  short\n text "), "short text")

    def test_related_links_on_the_conference_index_point_at_site_paths(self):
        doc = html.document_fromstring(self.get("/cfb/conferences"))
        links = {a.get("href"): a.text_content() for a in doc.xpath("//nav[@class='archive-nav']/a")}
        self.assertEqual(links.get("/cfb/history/conference-honors"), "Best and worst conferences by year")
        for href in links:
            self.assertTrue(href.startswith("/"), href)

    def test_sitemap_lists_routable_hub_pages(self):
        code, _, data = _wsgi_call(self.app, "/sitemap.xml")
        self.assertEqual(code, 200)
        ns = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
        paths = {urlsplit(loc.text).path for loc in ElementTree.fromstring(data).iter(ns + "loc")}
        hubs = {
            "/cfb/conferences", "/cfb/records", "/cbb/records", "/cfb/games", "/cbb/games",
            "/cfb/simulator", "/cbb/simulator", "/cfb/playoff", "/cbb/bracket",
            "/cfb/history/champions", "/cfb/history/last-place", "/cfb/history/conference-honors",
            "/cbb/history/champions", "/cbb/history/last-place",
            "/cfb/performance/explore", "/cbb/performance/explore", "/excitement/grades",
        }
        self.assertLessEqual(hubs, paths)
        for path in paths:
            with self.subTest(path=path):
                code, _, body = _wsgi_call(self.app, path)
                self.assertEqual(code, 200)
                canonical = html.document_fromstring(body.decode()).xpath("//head/link[@rel='canonical']/@href")
                self.assertEqual(canonical, [PUBLIC_ORIGIN + path])
        # Hubs without data stay out rather than listing a 404.
        for path in FIXTURE_MISSING | {"/cbb/tournaments", "/cbb/history/ncaa-champions", "/cbb/conferences"}:
            self.assertNotIn(path, paths)

    def test_rendered_pages_are_byte_identical_with_and_without_pillow(self):
        routes = ("/cfb/teams/alabama/2026", "/cfb/teams/alabama", "/cfb/chaos")
        script = (
            "import hashlib, importlib.abc, io, json, sys\n"
            "from pathlib import Path\n"
            "block = sys.argv[1] == 'block'\n"
            "if block:\n"
            "    class _BlockPIL(importlib.abc.MetaPathFinder):\n"
            "        def find_spec(self, fullname, path, target=None):\n"
            "            if fullname == 'PIL' or fullname.startswith('PIL.'):\n"
            "                raise ModuleNotFoundError('No module named PIL')\n"
            "            return None\n"
            "    sys.meta_path.insert(0, _BlockPIL())\n"
            "    sys.modules['PIL'] = None\n"
            "from web.app import create_app\n"
            "def wsgi_get(app, route):\n"
            "    status = {}\n"
            "    def start(code, headers, exc_info=None):\n"
            "        status['code'] = int(code.split()[0])\n"
            "    env = {'REQUEST_METHOD': 'GET', 'PATH_INFO': route, 'QUERY_STRING': '', 'wsgi.input': io.BytesIO()}\n"
            "    body = b''.join(app(env, start))\n"
            "    return status['code'], body\n"
            "app = create_app(Path(sys.argv[2]), Path(sys.argv[3]))\n"
            "try:\n"
            "    out = {}\n"
            "    for route in sys.argv[4:]:\n"
            "        code, body = wsgi_get(app, route)\n"
            "        out[route] = {\n"
            "            'code': code,\n"
            "            'len': len(body),\n"
            "            'sha256': hashlib.sha256(body).hexdigest(),\n"
            "            'has_large_card': b'name=\"twitter:card\" content=\"summary_large_image\"' in body,\n"
            "            'has_og_route': b'/og/' in body,\n"
            "        }\n"
            "    img_code, img_body = wsgi_get(app, '/og/team/cfb/alabama/2026.png')\n"
            "    out['__og_png__'] = {\n"
            "        'code': img_code,\n"
            "        'is_png': img_body.startswith(b'\\x89PNG\\r\\n\\x1a\\n'),\n"
            "        'len': len(img_body),\n"
            "    }\n"
            "finally:\n"
            "    app.close()\n"
            "print(json.dumps(out))\n"
        )
        results = {}
        for mode in ("allow", "block"):
            proc = subprocess.run(
                [sys.executable, "-c", script, mode, str(self.db_path), str(self.assets_dir), *routes],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, f"mode={mode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
            results[mode] = json.loads(proc.stdout)
        for route in routes:
            with self.subTest(route=route):
                self.assertEqual(results["allow"][route]["code"], 200)
                self.assertEqual(results["allow"][route], results["block"][route])
                self.assertTrue(results["allow"][route]["has_large_card"])
                self.assertTrue(results["allow"][route]["has_og_route"])
        self.assertEqual(results["allow"]["__og_png__"]["code"], 200)
        self.assertTrue(results["allow"]["__og_png__"]["is_png"])
        self.assertEqual(results["allow"]["__og_png__"], results["block"]["__og_png__"])


if __name__ == "__main__":
    unittest.main()
