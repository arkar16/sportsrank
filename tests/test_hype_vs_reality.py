"""Tests for Hype vs. Reality (/excitement/hype-vs-reality)."""

from __future__ import annotations

from contextlib import closing
from io import BytesIO
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import threading
import unittest
from wsgiref.simple_server import make_server

from web.app import create_app
from web.render_hype_vs_reality import render_hype_vs_reality
from web.schema import init_database

ROOT = Path(__file__).resolve().parent.parent
SERVING_DB = os.environ.get("SPORTSRANK_TEST_SERVING_DB", "")


def _call_wsgi(app, path: str, query: str = "") -> tuple[str, dict[str, str], str]:
    status_box: list[str] = []
    headers_box: list[tuple[str, str]] = []

    def start_response(status, headers):
        status_box.append(status)
        headers_box.extend(headers)

    env = {
        "REQUEST_METHOD": "GET",
        "PATH_INFO": path,
        "QUERY_STRING": query,
        "SERVER_NAME": "localhost",
        "SERVER_PORT": "80",
        "wsgi.url_scheme": "http",
        "wsgi.input": BytesIO(),
        "wsgi.errors": BytesIO(),
    }
    body = b"".join(app(env, start_response)).decode("utf-8", errors="replace")
    return status_box[0], {k.lower(): v for k, v in headers_box}, body


def _seed_db(path: Path) -> None:
    con = sqlite3.connect(path)
    init_database(con)
    con.execute("INSERT INTO meta(key, value) VALUES ('release_id', 'test-hvr')")
    con.execute(
        "INSERT INTO sports(sport_id, slug, name, classification, current_season, updated_at, model_version) "
        "VALUES (1, 'cfb', 'College football', 'FBS', 2026, '2026-12-26T00:00:00+00:00', 'v1.1.0')"
    )
    con.execute(
        "INSERT INTO sports(sport_id, slug, name, classification, current_season, updated_at, model_version) "
        "VALUES (2, 'cbb', 'Men’s college basketball', 'Division I', 2027, '2026-12-26T00:00:00+00:00', 'CORS v1.1.0')"
    )
    # Current CFB 2026 + historical CFB 1995 (estimated-only) + current CBB 2027
    con.executemany(
        "INSERT INTO seasons(season_id, sport_id, year, label, is_ranked, is_final, has_excitement, latest_checkpoint, updated_at) "
        "VALUES (?, ?, ?, ?, 1, ?, 1, 'W16', '2026-12-26T00:00:00+00:00')",
        [
            (1, 1, 2026, "2026", 0),
            (2, 1, 1995, "1995", 1),
            (3, 2, 2027, "2026–27", 0),
        ],
    )
    con.executemany(
        "INSERT INTO programs(program_id, sport_id, canonical_name, slug) VALUES (?, ?, ?, ?)",
        [
            (1, 1, "Georgia", "georgia"),
            (2, 1, "Ole Miss", "ole-miss"),
            (3, 1, "Charlotte", "charlotte"),
            (4, 1, "Temple", "temple"),
            (5, 1, "USC", "usc"),
            (6, 1, "UCLA", "ucla"),
            (7, 2, "Duke", "duke"),
            (8, 2, "North Carolina", "north-carolina"),
            (9, 2, "Marquette", "marquette"),
            (10, 2, "DePaul", "depaul"),
        ],
    )
    con.executemany(
        """
        INSERT INTO games(
            game_id, archive_game_id, season_id, week, home_school, away_school,
            home_program_id, away_program_id, home_score, away_score, home_handicap,
            neutral_site, start_utc, status, game_date,
            bev, bev_basis, aev, aev_tier, aev_estimated, aev_evidence,
            excitement_anchor, pick_path, game_name
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '')
        """,
        [
            # CFB 2026 verified disappointment: BEV 95.1 -> AEV 18.4 (-76.7)
            (101, 1001, 1, 10, "Ole Miss", "Georgia", 2, 1, 7, 42, "+3.5",
             "2026-11-07T19:00:00+00:00", "final", "2026-11-07",
             95.1, "", 18.36, "full", 0, "Play-by-play", "w10-uga-miss", ""),
            # CFB 2026 verified surprise classic: BEV 9.9 -> AEV 76.0 (+66.1)
            (102, 1002, 1, 7, "Temple", "Charlotte", 4, 3, 31, 38, "-1.0",
             "2026-10-17T18:00:00+00:00", "final", "2026-10-17",
             9.9, "", 76.01, "full", 0, "Play-by-play", "w7-clt-tem", ""),
            # CFB 2026 estimated AEV disappointment: BEV 98.0 -> AEV 5.0 (-93.0) — must stay out of verified default!
            (103, 1003, 1, 13, "UCLA", "USC", 6, 5, 3, 55, "+1.0",
             "2026-11-28T20:00:00+00:00", "final", "2026-11-28",
             98.0, "", 5.0, "quarter", 1, "Quarter scores", "w13-usc-ucla", ""),
            # CFB 2026 baseline BEV classic: BEV 5.0 -> AEV 95.0 (+90.0) — must stay out of verified default!
            (104, 1004, 1, 2, "Temple", "UCLA", 4, 6, 44, 43, "",
             "2026-09-12T18:00:00+00:00", "final", "2026-09-12",
             5.0, "Pregame baseline", 95.0, "full", 0, "Play-by-play", "w2-ucla-tem", ""),
            # CFB 2026 completed missing AEV (excluded + counted)
            (105, 1005, 1, 3, "Georgia", "Charlotte", 1, 3, 45, 0, "-35.0",
             "2026-09-19T18:00:00+00:00", "final", "2026-09-19",
             12.0, "", None, "", 0, "", "w3-clt-uga", ""),
            # CFB 2026 upcoming game (must NEVER appear — pregame boundary)
            (106, 1006, 1, 18, "Georgia", "Ole Miss", 1, 2, None, None, "-7.5",
             "2026-12-31T20:00:00+00:00", "scheduled", "2026-12-31",
             96.5, "", 1.0, "full", 0, "Play-by-play", "w18-miss-uga", ""),
            # CFB 2026 cancelled game (must NEVER appear)
            (107, 1007, 1, 4, "USC", "Charlotte", 5, 3, 0, 0, "-21.0",
             "2026-09-26T18:00:00+00:00", "cancelled", "2026-09-26",
             90.0, "", 2.0, "full", 0, "Play-by-play", "w4-clt-usc", ""),
            # CFB 1995 historical estimated-only season (tests graceful fallback)
            (108, 1008, 2, 6, "Ole Miss", "Georgia", 2, 1, 10, 41, "+2.0",
             "1995-10-14T18:00:00+00:00", "final", "1995-10-14",
             82.0, "", 24.0, "final", 1, "Final score only", "w6-1995", ""),
            (109, 1009, 2, 8, "Temple", "Charlotte", 4, 3, 28, 29, "-1.5",
             "1995-10-28T18:00:00+00:00", "final", "1995-10-28",
             18.0, "Pregame baseline", 74.0, "final", 1, "Final score only", "w8-1995", ""),
            # CBB 2027 verified disappointment & classic
            (201, 2001, 3, 5, "North Carolina", "Duke", 8, 7, 55, 92, "+2.5",
             "2026-12-10T01:00:00+00:00", "final", "2026-12-09",
             91.4, "", 19.2, "", 0, "Play-by-play", "cbb-duke-unc", ""),
            (202, 2002, 3, 5, "DePaul", "Marquette", 10, 9, 86, 87, "+14.0",
             "2026-12-12T00:00:00+00:00", "final", "2026-12-11",
             21.5, "", 84.3, "", 0, "Play-by-play", "cbb-marq-dep", ""),
        ],
    )
    con.execute(
        "INSERT INTO excitement_leaders(sport_id, metric, count, games_json) VALUES "
        "(1, 'BEV', 2, '[{\"sport\":\"cfb\",\"year\":2026,\"when\":\"Week 10\",\"away\":\"Georgia\",\"home\":\"Ole Miss\",\"final\":\"42–7\",\"bev\":\"95.1\",\"bev_basis\":\"Pregame CORS\",\"anchor\":\"w10-uga-miss\"}]'),"
        "(1, 'AEV', 2, '[{\"sport\":\"cfb\",\"year\":2026,\"when\":\"Week 7\",\"away\":\"Charlotte\",\"home\":\"Temple\",\"final\":\"38–31\",\"aev\":\"76.0\",\"aev_basis\":\"Play-by-play\",\"anchor\":\"w7-clt-tem\"}]')"
    )
    con.commit()
    con.close()


class HypeVsRealityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sr-hvr-"))
        self.db_path = self.tmp / "site.sqlite3"
        _seed_db(self.db_path)
        self.app = create_app(self.db_path, ROOT / "website")

    def tearDown(self):
        self.app.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_verified_default_respects_boundaries_and_excludes_estimates(self):
        status, headers, body = _call_wsgi(self.app, "/cfb/excitement/hype-vs-reality")
        self.assertEqual(status, "200 OK")
        self.assertIn("public, max-age=300", headers["cache-control"])
        self.assertIn("Georgia", body)
        self.assertIn("Ole Miss", body)
        self.assertIn("−76.7", body)
        self.assertIn("Charlotte", body)
        self.assertIn("Temple", body)
        self.assertIn("+66.1", body)
        # Estimated AEV (USC/UCLA -93.0), baseline BEV (+90.0), upcoming (96.5), cancelled must NOT be ranked!
        self.assertNotIn("−93.0", body)
        self.assertNotIn("+90.0", body)
        self.assertNotIn("96.5", body)
        self.assertNotIn("w18-miss-uga", body)
        self.assertNotIn("w4-clt-usc", body)
        # Coverage reports excluded games transparently
        self.assertIn("Scheduled games excluded (not final)", body)
        self.assertIn("Completed games missing BEV or AEV", body)
        self.assertIn("Cancelled games excluded", body)
        # Evidence links present
        self.assertIn("/cfb/2026/excitement#w10-uga-miss", body)
        self.assertIn("/cfb/picks/2026/game-1001", body)
        self.assertIn("share-card-bar", body)

    def test_include_all_evidence_shows_estimated_and_baseline_tags(self):
        status, _, body = _call_wsgi(self.app, "/cfb/excitement/hype-vs-reality", "evidence=all")
        self.assertEqual(status, "200 OK")
        self.assertIn("−93.0", body)
        self.assertIn("+90.0", body)
        self.assertIn("Quarter scores", body)
        self.assertIn("Pregame baseline", body)
        # Upcoming and cancelled still strictly excluded!
        self.assertNotIn("w18-miss-uga", body)
        self.assertNotIn("w4-clt-usc", body)

    def test_historical_estimated_only_season_falls_back_gracefully_and_caches_final(self):
        status, headers, body = _call_wsgi(self.app, "/cfb/excitement/hype-vs-reality", "season=1995")
        self.assertEqual(status, "200 OK")
        self.assertIn("max-age=3600", headers["cache-control"])
        self.assertIn("No games in this season have both play-by-play drama", body)
        self.assertIn("Final score only", body)
        self.assertIn("−58.0", body)
        self.assertIn("+56.0", body)

    def test_cbb_and_global_routes_and_malformed_queries(self):
        status, _, body = _call_wsgi(self.app, "/cbb/excitement/hype-vs-reality")
        self.assertEqual(status, "200 OK")
        self.assertIn("Duke", body)
        self.assertIn("−72.2", body)
        self.assertIn("Marquette", body)
        self.assertIn("+62.8", body)
        self.assertIn("/cbb/seasons/2027/excitement#cbb-duke-unc", body)

        status, _, body = _call_wsgi(self.app, "/excitement/hype-vs-reality", "season=bogus&evidence=<script>alert(1)</script>")
        self.assertEqual(status, "200 OK")
        self.assertNotIn("alert(1)", body)
        self.assertIn("Georgia", body)
        self.assertIn("Duke", body)

    def test_cross_links_and_sitemap_and_changelog(self):
        for route in ("/excitement/bev", "/excitement/aev", "/excitement/grades", "/watch", "/changelog"):
            status, _, body = _call_wsgi(self.app, route)
            self.assertEqual(status, "200 OK", route)
            self.assertIn("/excitement/hype-vs-reality", body, route)
        status, _, xml = _call_wsgi(self.app, "/sitemap.xml")
        self.assertEqual(status, "200 OK")
        self.assertIn("/excitement/hype-vs-reality", xml)
        self.assertIn("/cfb/excitement/hype-vs-reality", xml)
        self.assertIn("/cbb/excitement/hype-vs-reality", xml)


@unittest.skipUnless(SERVING_DB and Path(SERVING_DB).is_file(), "SPORTSRANK_TEST_SERVING_DB not set")
class RealServingDbHypeVsRealityTests(unittest.TestCase):
    def test_real_cfb_and_cbb_current_and_all_seasons(self):
        con = sqlite3.connect(f"file:{SERVING_DB}?mode=ro&immutable=1", uri=True)
        con.row_factory = sqlite3.Row
        try:
            html_cfb, is_final = render_hype_vs_reality(con, "cfb", {})
            self.assertIsNotNone(html_cfb)
            self.assertFalse(is_final)
            self.assertIn("Georgia", html_cfb)
            self.assertIn("Ole Miss", html_cfb)
            self.assertIn("−76.7", html_cfb)
            self.assertIn("Charlotte", html_cfb)
            self.assertIn("Temple", html_cfb)
            self.assertIn("+66.1", html_cfb)

            html_cbb, _ = render_hype_vs_reality(con, "cbb", {})
            self.assertIsNotNone(html_cbb)
            self.assertIn("Biggest disappointments", html_cbb)
            self.assertIn("Unexpected classics", html_cbb)

            html_all, _ = render_hype_vs_reality(con, "", {"season": "all"})
            self.assertIsNotNone(html_all)
            self.assertIn("All seasons", html_all)
        finally:
            con.close()


class HypeVsRealityBrowserTests(unittest.TestCase):
    def test_desktop_and_mobile_layout_no_overflow_or_console_errors(self):
        from tests.test_my_teams import BROWSER, Chromium

        if not BROWSER:
            self.skipTest("Headless Chromium not available")

        tmp = Path(tempfile.mkdtemp(prefix="sr-hvr-ui-"))
        db_path = tmp / "site.sqlite3"
        _seed_db(db_path)
        app = create_app(db_path, ROOT / "website")
        server = make_server("127.0.0.1", 0, app)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        browser = Chromium(tmp / "profile")
        try:
            for width, height in ((1280, 900), (390, 844)):
                browser.new_page((width, height))
                browser.goto(f"http://127.0.0.1:{port}/cfb/excitement/hype-vs-reality")
                metrics = browser.js(
                    """(() => ({
                        title: document.querySelector('h1')?.textContent?.trim() || '',
                        scrollWidth: document.documentElement.scrollWidth,
                        innerWidth: window.innerWidth,
                        disappointments: document.querySelectorAll('#disappointments tbody tr').length,
                        classics: document.querySelectorAll('#classics tbody tr').length,
                        shareBtns: document.querySelectorAll('.share-card-btn').length,
                    }))()"""
                )
                self.assertEqual(metrics["title"], "Hype vs. Reality")
                self.assertLessEqual(metrics["scrollWidth"], metrics["innerWidth"], f"Overflow at {width}px")
                self.assertGreaterEqual(metrics["disappointments"], 1)
                self.assertGreaterEqual(metrics["classics"], 1)
                self.assertGreaterEqual(metrics["shareBtns"], 1)
                self.assertEqual(browser.errors, [])
        finally:
            browser.close()
            server.shutdown()
            server.server_close()
            app.close()
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
