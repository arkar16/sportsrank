"""Offline tests for the SQLite exporter and dynamic WSGI web application."""

from __future__ import annotations

from contextlib import closing
import gzip
import io
import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from unittest import mock
from urllib.parse import urlsplit
from xml.etree import ElementTree
import zlib

from lxml import html

from cfb.win_probability import win_probability
from web.app import create_app
from web.cliche_index import court_key, dump_court, hold_court
from web.export_db import export_database
from web.legacy import resolve_legacy_redirect, rewrite_html_links
from web.render import THEME_TOGGLE
from web.render_cbb import count_season_finals
from web.render_simulator import prepare_schedules
from web.rewrite_history_facts import POLL_DATA, REWRITE_DATA
from web.schema import connect_readonly

CHROME = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chrome-headless-shell")
HOME_RANKING_COLUMNS = ("Rank", "Team", "Conference", "Rank change", "Δ CORS", "Record", "CORS rating")
SEASON_RANKING_COLUMNS = ("Rank", "Team", "Rank change", "Δ CORS", "CORS rating", "Record", "Conference")


def _measure_local_page(page, profile, window_size, *flags):
    # These fixtures use file: assets. A clean profile needs no proxy discovery,
    # background updates or DNS while the test namespace has only loopback.
    result = subprocess.run(
        [CHROME, "--headless", "--no-sandbox", "--no-first-run", "--no-default-browser-check",
         "--disable-background-networking", "--disable-component-update", "--no-proxy-server",
         "--host-resolver-rules=MAP * ~NOTFOUND", f"--window-size={window_size}",
         f"--user-data-dir={profile}", *flags, "--dump-dom", page.as_uri()],
        capture_output=True, text=True, check=True, timeout=60,
    )
    return json.loads(html.fromstring(result.stdout).find("body").text)


def _wsgi_call(app, path: str, *, method: str = "GET", headers: dict[str, str] | None = None):
    captured = {}

    def start_response(status, response_headers):
        captured["status"] = status
        captured["headers"] = dict(response_headers)

    parts = urlsplit(path)
    environ = {
        "REQUEST_METHOD": method,
        "PATH_INFO": parts.path,
        "QUERY_STRING": parts.query,
        "SERVER_NAME": "localhost",
        "SERVER_PORT": "8080",
        "wsgi.url_scheme": "http",
        "wsgi.input": io.BytesIO(),
        "wsgi.errors": io.StringIO(),
    }
    for k, v in (headers or {}).items():
        environ["HTTP_" + k.upper().replace("-", "_")] = v
    body = b"".join(app(environ, start_response))
    code = int(captured["status"].split()[0])
    return code, captured["headers"], body


def _write_table_html(path: Path, headers: list[str], rows: list[list[str]], updated: str = "2026-10-20 12:00:00"):
    path.parent.mkdir(parents=True, exist_ok=True)
    ths = "".join(f"<th>{h}</th>" for h in headers)
    trs = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>" for row in rows)
    path.write_text(
        f"<!doctype html><html><body><p>Last updated: {updated}</p>"
        f'<table class="dataframe"><thead><tr>{ths}</tr></thead><tbody>{trs}</tbody></table></body></html>',
        encoding="utf-8",
    )


def _build_fixture_site(root: Path) -> None:
    # Minimal 2025 completed season + 2026 active season + CBB edition + assets
    assets = root / "cfb/assets"
    (assets / "program-marks").mkdir(parents=True, exist_ok=True)
    (assets / "record-book.css").write_text("body { color: #222; }", encoding="utf-8")
    (assets / "report-pages.css").write_text(".sr-report { margin: 0; }", encoding="utf-8")

    # 2025 (completed with PRESEASON, W1, FINAL)
    y25 = root / "cfb/years/2025"
    _write_table_html(
        y25 / "rankings/2025_PRESEASON_FBS_cors.html",
        ["rank", "school", "cors", "record", "conference"],
        [["1", "Alabama", "24.00", "0-0", "SEC"], ["2", "Oregon", "22.50", "0-0", "Big Ten"]],
    )
    _write_table_html(
        y25 / "rankings/2025_W1_FBS_cors.html",
        ["rank", "school", "cors", "record", "conference"],
        [["1", "Oregon", "25.10", "1-0", "Big Ten"], ["2", "Alabama", "21.00", "0-1", "SEC"]],
    )
    _write_table_html(
        y25 / "rankings/2025_FINAL_FBS_cors.html",
        ["rank", "school", "cors", "record", "conference"],
        [["1", "Oregon", "26.40", "13-1", "Big Ten"], ["2", "Alabama", "22.10", "11-3", "SEC"]],
    )
    _write_table_html(
        y25 / "data/results/2025_FBS_results.html",
        ["week", "home_team", "away_team", "home_score", "away_score", "neutral_site"],
        [["1", "Alabama", "Oregon", "17", "24", "False"]],
    )
    perf25 = root / "cfb/performance/2025"
    perf25.mkdir(parents=True, exist_ok=True)
    (perf25 / "report.json").write_text(
        json.dumps({
            "season": 2025,
            "summary": {
                "game_count": 1, "straight_up_wins": 0, "straight_up_losses": 1, "straight_up_ties": 0,
                "straight_up_percentage": "0.0", "covers": 0, "no_covers": 1, "pushes": 0,
                "mae": "15.5", "rmse": "15.5", "market_games": 1, "market_wins": 0, "market_losses": 1,
                "market_pushes": 0, "market_no_picks": 0, "market_ats_percentage": "0.0",
                "paired_cors_mae": "15.5", "market_mae": "10.0", "missing_market_lines": 0,
            },
            "weekly": [{"week": 1, "game_count": 1, "straight_up_wins": 0, "straight_up_losses": 1,
                        "covers": 0, "no_covers": 1, "mae": "15.5", "rmse": "15.5",
                        "market_wins": 0, "market_losses": 1, "market_ats_percentage": "0.0"}],
            "games": [{"week": 1, "home": "Alabama", "away": "Oregon", "home_score": 17, "away_score": 24,
                       "home_handicap": "-8.5", "market_home_handicap": "-3.0",
                       "neutral_site": False, "straight_up": "incorrect", "market_ats": "Loss"}],
            "upcoming": [{"week": 2, "home": "Alabama", "away": "Oregon", "home_handicap": "-17.76",
                          "neutral_site": False, "provider": "Bovada", "market_home_handicap": "-16",
                          "market_pick": "Alabama", "status": "Pending result"}],
        }),
        encoding="utf-8",
    )
    (root / "cfb/performance/seasons.csv").write_text("season,game_count\n2025,1\n", encoding="utf-8")

    # 2026 (active with PRESEASON + W1)
    y26 = root / "cfb/years/2026"
    _write_table_html(
        y26 / "rankings/2026_PRESEASON_FBS_cors.html",
        ["rank", "school", "cors", "record", "conference"],
        [["1", "Oregon", "25.00", "0-0", "Big Ten"], ["2", "Alabama", "23.00", "0-0", "SEC"]],
    )
    _write_table_html(
        y26 / "rankings/2026_W1_FBS_cors.html",
        ["rank", "school", "cors", "record", "conference"],
        [["1", "Alabama", "25.50", "1-0", "SEC"], ["2", "Oregon", "24.20", "1-0", "Big Ten"]],
    )
    _write_table_html(
        y26 / "data/results/2026_FBS_results.html",
        ["week", "home_team", "away_team", "home_score", "away_score", "neutral_site"],
        [["1", "Alabama", "Oregon", "31", "20", "False"]],
    )
    _write_table_html(
        y26 / "data/slate/weekly_slate/2026_W2_FBS_slate.html",
        ["week", "home_team", "away_team", "neutral_site"],
        [["2", "Alabama", "Oregon", "False"]],
    )
    _write_table_html(
        y26 / "spread/2026_W2_FBS_spread.html",
        ["week", "home_team", "away_team", "neutral_site", "spread", "home_margin", "home_handicap"],
        [["2", "Alabama", "Oregon", "False", "Alabama -17.76", "17.76", "-17.76"]],
    )
    (root / "cfb/picks/2026/week-2").mkdir(parents=True, exist_ok=True)
    (root / "cfb/picks/2026/week-2/oregon-at-alabama.html").write_text(
        '<!doctype html><html><body><header class="masthead"></header><main><h1>Oregon @ Alabama</h1></main></body></html>',
        encoding="utf-8",
    )

    # CBB dated edition
    ed_dir = root / "cbb/editions"
    ed_dir.mkdir(parents=True, exist_ok=True)
    (ed_dir / "2026-11-19T185800Z.html").write_text(
        "<!doctype html><html><head><title>2026–27 men's college basketball rankings | SportsRank</title></head>"
        '<body><main><h1>Men’s college basketball</h1><p class="edition">2026–27 Division I · Nov 16, 2026</p>'
        "<section><h2>CORS rankings</h2><table><thead><tr><th>Rank</th><th>Team</th><th>Record</th><th>CORS rating</th></tr></thead>"
        "<tbody><tr><td>1</td><th>Texas</th><td>4–0</td><td>29.58</td></tr></tbody></table></section>"
        "<section><h2>Game forecasts</h2><p>Prepared Nov 19, 2026</p><table><thead><tr><th>Tipoff</th><th>Away</th><th>Home</th><th>Pick</th><th>Margin</th></tr></thead>"
        "<tbody><tr><td>Nov 19, 8:00 PM</td><td>Duke</td><td>Texas</td><td>Texas</td><td>3.20</td></tr></tbody></table></section>"
        "</main></body></html>",
        encoding="utf-8",
    )


    # Conference, excitement, pick card, and CBB assets + tournament fixtures
    (root / "cbb/assets/team-logos").mkdir(parents=True, exist_ok=True)
    (root / "cbb/assets/team-logos/72.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (root / "cfb/conferences/sec").mkdir(parents=True, exist_ok=True)
    (root / "cfb/conferences/sec/2025.html").write_text(
        '<!doctype html><html><head><title>2025 SEC</title></head><body>'
        '<header class="masthead"><a href="/cfb/cfb.html">Old</a></header>'
        '<main><h1>2025 SEC</h1><a href="/cfb/teams/alabama/2025.html">Alabama</a>'
        '<a href="/cfb/conferences/matchups/2025/acc--sec.html">ACC vs SEC</a></main></body></html>',
        encoding="utf-8",
    )
    (root / "cfb/conferences/matchups/2025").mkdir(parents=True, exist_ok=True)
    (root / "cfb/conferences/matchups/2025/acc--sec.html").write_text(
        '<!doctype html><html><body><header class="masthead"></header><main><h1>ACC vs SEC</h1></main></body></html>',
        encoding="utf-8",
    )
    (root / "excitement").mkdir(parents=True, exist_ok=True)
    (root / "excitement/grades.html").write_text(
        '<!doctype html><html><body><header class="masthead"></header>'
        '<main><h1>Excitement letter grades</h1><a href="/excitement/bev.html">BEV</a></main></body></html>',
        encoding="utf-8",
    )
    (root / "cfb/picks/2026/week-13").mkdir(parents=True, exist_ok=True)
    (root / "cfb/picks/2026/week-13/auburn-at-alabama.html").write_text(
        '<!doctype html><html><head>'
        '<link rel="canonical" href="https://www.sportsrank.top/cfb/picks/2026/week-13/auburn-at-alabama.html">'
        '<meta property="og:url" content="https://www.sportsrank.top/cfb/picks/2026/week-13/auburn-at-alabama.html">'
        '</head><body><header class="masthead"></header><main><h1>Auburn @ Alabama</h1>'
        '<a href="/cfb/years/2026/spread/2026_W13_FBS_spread.html">Spreads</a></main></body></html>',
        encoding="utf-8",
    )
    (root / "cbb/tournaments").mkdir(parents=True, exist_ok=True)
    (root / "cbb/tournaments/2025.html").write_text(
        '<!doctype html><html><body><header class="masthead"></header>'
        '<main><h1>2025 March Madness</h1><a href="/cbb/seasons/2025/index.html">Season</a>'
        '<a href="#downloads">Downloads</a><div id="downloads"><a href="games.CSV">Games</a></div>'
        '<a href="../performance/2025/report.json?full=1">Report</a></main></body></html>',
        encoding="utf-8",
    )
    # Sealed metadata receipt (must stay excluded from public serving) & public historical source download
    (y26 / "metadata.json").write_text('{"sealed": true}', encoding="utf-8")
    (root / "historical-correction.json").write_text('{"sealed": true}', encoding="utf-8")
    (root / "cbb/tournaments/games.CSV").write_text("home,away\n", encoding="utf-8")
    (root / "cbb/tournaments/teams.json").write_text("[]", encoding="utf-8")
    (root / "cfb/assets/manifest.json").write_text("{}", encoding="utf-8")
    (root / "cfb/years/history").mkdir(parents=True, exist_ok=True)
    (root / "cfb/years/history/CORS_NC_FBS_CFB.source.txt").write_text("<table><tr><td>1900</td></tr></table>", encoding="utf-8")


class WebSiteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls._built = Path(tmp.name)
        _build_fixture_site(cls._built / "website")
        cls._built_stats = export_database(
            cls._built / "website", cls._built / "sportsrank.sqlite3", release_id="test-rel-1")

    def setUp(self):
        # Tests edit both the site and the database, so each one gets its own copy of the single export.
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "site"
        shutil.copytree(self._built, self.root)
        self.site_dir = self.root / "website"
        self.db_path = self.root / "sportsrank.sqlite3"
        self.stats = dict(self._built_stats)
        self.app = create_app(self.db_path, self.site_dir)

    def tearDown(self):
        self.app.close()
        self._tmp.cleanup()

    def test_preloaded_app_releases_startup_connection_before_first_request(self):
        startup = self.enterContext(closing(connect_readonly(self.db_path, immutable=True)))
        cache_before = prepare_schedules.cache_info()
        with mock.patch("web.app.connect_readonly", return_value=startup):
            app = self.enterContext(closing(create_app(self.db_path, self.site_dir, immutable=True)))

        with self.assertRaises(sqlite3.ProgrammingError):
            startup.execute("SELECT 1")
        self.assertEqual(prepare_schedules.cache_info(), cache_before)
        self.assertEqual(_wsgi_call(app, "/")[0], 200)
        self.assertIsNot(app._db(), startup)

    def _add_ranking_season(self, sport, year, checkpoints, *, games=()):
        with closing(sqlite3.connect(self.db_path)) as db, db:
            sport_id, = db.execute("SELECT sport_id FROM sports WHERE slug=?", (sport,)).fetchone()
            latest = next(reversed(checkpoints))
            label = str(year) if sport == "cfb" else f"{year - 1}–{str(year)[-2:]}"
            season_id = db.execute(
                "INSERT INTO seasons(sport_id,year,label,is_final,latest_checkpoint) VALUES(?,?,?,?,?)",
                (sport_id, year, label, latest == "FINAL", latest),
            ).lastrowid
            db.execute("UPDATE sports SET current_season=? WHERE sport_id=?", (year, sport_id))
            db.execute("DELETE FROM pages")
            # Insert newest first so checkpoint IDs cannot substitute for season order.
            for code, rows in reversed(checkpoints.items()):
                if code.startswith("W"):
                    order = int(code[1:])
                    name = f"Week {order}"
                else:
                    order = {"PRESEASON": -1, "LIVE": 9990, "FINAL": 9999}[code]
                    name = code.title()
                checkpoint_id = db.execute(
                    "INSERT INTO checkpoints(season_id,code,label,sort_order,cutoff_utc) VALUES(?,?,?,?,?)",
                    (season_id, code, name, order, f"{year}-01-31T12:00:00+00:00"),
                ).lastrowid
                for school, rank, rating, conference in rows:
                    db.execute("INSERT OR IGNORE INTO programs(sport_id,slug,canonical_name) VALUES(?,?,?)",
                               (sport_id, school.lower().replace(" ", "-"), school))
                    program_id, = db.execute("SELECT program_id FROM programs WHERE sport_id=? AND canonical_name=?",
                                             (sport_id, school)).fetchone()
                    # The stale REAL value would show a rating of 999.0 and zero movement everywhere.
                    db.execute(
                        "INSERT INTO rankings(checkpoint_id,program_id,rank,rating,rating_num,record_text,conference,mov,sos) "
                        "VALUES(?,?,?,?,999.0,'1–0',?,?,?)",
                        (checkpoint_id, program_id, rank, rating, conference, 2.25, 1.50),
                    )
            db.executemany(
                "INSERT INTO games(season_id,week,home_school,away_school,home_score,away_score) VALUES(?,?,?,?,?,?)",
                ((season_id, *game) for game in games),
            )

    def _ranking_table(self, route, *, home=False):
        status, _, body = _wsgi_call(self.app, route)
        self.assertEqual(status, 200, route)
        page = html.fromstring(body.decode())
        selector = '//table[@class="home-rankings"]' if home else '//table[@aria-labelledby="cors-ranking"]'
        table, = page.xpath(selector)
        return page, table

    def _assert_rankings_sorter(self, page, table, columns, *, unsortable=()):
        self.assertEqual(table.get("data-sortable"), "rankings")
        script, = page.xpath("//script[@src]")
        self.assertEqual(script.get("src"), "/cfb/assets/sort-history.js")
        self.assertIn("defer", script.attrib)
        headers = table.xpath("thead/tr/th")
        names = [th.xpath("string(text() | abbr/text())") for th in headers]
        self.assertEqual(names, list(columns))
        self.assertEqual([name for name, th in zip(names, headers) if "data-unsortable" in th.attrib], list(unsortable))
        self.assertEqual(table.xpath("thead/tr/th[@aria-sort]/@aria-sort"),
                         ["ascending"] if table.xpath("tbody/tr") else [])
        self.assertEqual(headers[0].get("aria-sort"), "ascending" if table.xpath("tbody/tr") else None)
        self.assertEqual(table.xpath("thead/tr/th/@data-sort-field"), ["rank change", "delta cors"])
        self.assertEqual(table.xpath("thead/tr/th/abbr/@title"), ["Change in CORS rating"])

    def test_football_weekly_rating_movement_uses_text_and_the_previous_archived_week(self):
        self._add_ranking_season("cfb", 2028, {
            "PRESEASON": [("Alabama", 1, "10.00", "SEC")],
            "W0": [("Alabama", 1, "11.00", "SEC")],
            "W2": [("Alabama", 1, "12.750", "SEC"), ("Oregon", 2, "2.010", "Big Ten"),
                   ("Georgia Tech", 3, "1.990", "ACC")],
            "W5": [("Georgia Tech", 1, "2.005", "ACC"), ("Alabama", 2, "2.005", "SEC"),
                   ("Oregon", 3, "2.005", "Big Ten"), ("Texas", 4, "-0.005", "SEC")],
        })
        self.assertEqual(self.app._db().execute("SELECT count(*) FROM pages").fetchone()[0], 0)
        expected = [
            ("Georgia Tech", "2.00", ("+2", "2", "num rise"), ("+0.02", "0.02", "num rise")),
            ("Alabama", "2.00", ("-1", "-1", "num fall"), ("-10.74", "-10.74", "num fall")),
            ("Oregon", "2.00", ("-1", "-1", "num fall"), ("0.00", "0.00", "num")),
            ("Texas", "0.00", ("—", "", "num"), ("—", "", "num")),
        ]
        for route, home, indices in (
            ("/cfb/2028/w5", False, (0, 1, 2, 3)), ("/cfb/2028", False, (0, 1, 2, 3)),
            ("/cfb/2028?conference=sec", False, (1, 3)), ("/cfb/2028?conference=unknown", False, ()),
            ("/cfb", True, (0, 1, 2, 3)),
        ):
            with self.subTest(route=route):
                page, table = self._ranking_table(route, home=home)
                offset = 3 if home else 2
                rating = 6 if home else 4
                rows = table.xpath("tbody/tr")
                actual = []
                for row in rows:
                    cells = [
                        (cell.text_content(), cell.get("data-sort-value"), cell.get("class"))
                        for cell in row[offset:offset + 2]
                    ]
                    actual.append((row[1].text_content(), row[rating].text_content(), *cells))
                self.assertEqual(actual, [expected[i] for i in indices])
                self.assertEqual([int(row[0].text_content()) for row in rows], [i + 1 for i in indices])
                if home:
                    games = ("Last Week", "Next Week")
                    self._assert_rankings_sorter(page, table, (*HOME_RANKING_COLUMNS, *games), unsortable=games)
                    self.assertEqual(table.xpath("thead/tr/th/small/text()")[:2], ["vs Week 2", "vs Week 2"])
                    self.assertEqual(table.xpath('string(thead/tr/th[abbr]/@aria-label)'),
                                     "Δ CORS, change in CORS rating vs Week 2")
                else:
                    self._assert_rankings_sorter(page, table, SEASON_RANKING_COLUMNS)
                    self.assertIn("Change since Week 2.", page.text_content())
                    self.assertEqual(table.xpath('string(thead/tr/th[abbr]/@aria-label)'),
                                     "Δ CORS, change in CORS rating")

        for route, note, delta in (("preseason", None, "—"), ("w0", "Change since Preseason.", "+1.00"),
                                   ("w2", "Change since Week 0.", "+1.75")):
            with self.subTest(checkpoint=route):
                _, table = self._ranking_table(f"/cfb/2028/{route}")
                self.assertEqual(table.getparent().xpath("preceding-sibling::p/text()"), [note] if note else [])
                self.assertEqual(table.find("tbody/tr")[3].text_content(), delta)
        self._add_ranking_season("cfb", 2027, {"W0": [("Alabama", 1, "11.00", "SEC")]})
        page, table = self._ranking_table("/cfb/2027/w0")
        self.assertIn("Earlier rankings are unavailable.", page.text_content())
        self.assertEqual(table.find("tbody/tr")[3].get("data-sort-value"), "")

    def test_basketball_live_movement_uses_the_latest_official_week(self):
        self._add_ranking_season("cbb", 2028, {
            "W0": [("Texas", 1, "20.00", "SEC"), ("Duke", 2, "18.00", "ACC")],
            "W2": [("Texas", 1, "23.00", "SEC"), ("Duke", 2, "21.00", "ACC")],
            "W5": [("Duke", 1, "24.00", "ACC"), ("Texas", 2, "23.00", "SEC")],
            "LIVE": [("Duke", 1, "24.50", "ACC"), ("Texas", 2, "22.00", "SEC")],
        })
        page, table = self._ranking_table("/cbb", home=True)
        self.assertEqual(table.xpath("thead/tr/th/small/text()")[:2], ["vs Week 5", "vs Week 5"])
        games = ("This week’s results", "Upcoming games")
        self._assert_rankings_sorter(page, table, (*HOME_RANKING_COLUMNS, *games), unsortable=games)
        self.assertEqual(table.xpath("tbody/tr/td[4]/text()"), ["+0.50", "-1.00"])
        self.assertEqual(table.xpath("tbody/tr/td[3]/@data-sort-value"), ["0", "0"])

        # Across a skipped week gap, CBB homepage uses the latest earlier official week for W4 opponent ranks.
        self._add_ranking_season("cbb", 2029, {
            "W2": [("Alabama", 1, "20.00", "SEC"), ("Beta", 8, "12.00", "ACC")],
            "W5": [("Alabama", 1, "21.00", "SEC"), ("Beta", 4, "15.00", "ACC")],
        }, games=[(4, "Alabama", "Beta", 72, 63)])
        _, gap_home = self._ranking_table("/cbb", home=True)
        self.assertIn("#8 Beta", gap_home.find("tbody/tr")[7].text_content())

        # Restore 2028 as the latest CBB season for checkpoint checks below.
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute(
                "DELETE FROM rankings WHERE checkpoint_id IN "
                "(SELECT checkpoint_id FROM checkpoints cp JOIN seasons sn USING(season_id) JOIN sports sp USING(sport_id) "
                "WHERE sp.slug='cbb' AND sn.year=2029)"
            )
            db.execute(
                "DELETE FROM games WHERE season_id IN "
                "(SELECT season_id FROM seasons sn JOIN sports sp USING(sport_id) WHERE sp.slug='cbb' AND sn.year=2029)"
            )
            db.execute(
                "DELETE FROM checkpoints WHERE season_id IN "
                "(SELECT season_id FROM seasons sn JOIN sports sp USING(sport_id) WHERE sp.slug='cbb' AND sn.year=2029)"
            )
            db.execute(
                "DELETE FROM seasons WHERE year=2029 AND sport_id=(SELECT sport_id FROM sports WHERE slug='cbb')"
            )

        for route, note, deltas in (
            ("/cbb/seasons/2028", "Change since Week 5.", ["+0.50", "-1.00"]),
            ("/cbb/2028", "Change since Week 5.", ["+0.50", "-1.00"]),
            ("/cbb/seasons/2028?conference=sec", "Change since Week 5.", ["-1.00"]),
            ("/cbb/seasons/2028/weeks/5", "Change since Week 2.", ["+3.00", "0.00"]),
            ("/cbb/2028/w5", "Change since Week 2.", ["+3.00", "0.00"]),
            ("/cbb/seasons/2028/weeks/2", "Change since Preseason.", ["+3.00", "+3.00"]),
            ("/cbb/seasons/2028/weeks/0", None, ["—", "—"]),
            ("/cbb/2028/w0", None, ["—", "—"]),
        ):
            with self.subTest(route=route):
                page, table = self._ranking_table(route)
                notes = table.getparent().xpath("preceding-sibling::p/text()")
                self.assertEqual(notes, [note] if note else [])
                self.assertEqual(table.xpath("tbody/tr/td[3]/text()"), deltas)
                self._assert_rankings_sorter(page, table, (*SEASON_RANKING_COLUMNS, "Average margin", "Schedule strength"))
                if note is None:
                    self.assertEqual(page.xpath('//nav[@aria-label="Ranking checkpoints"]//a[@aria-current="page"]/text()'),
                                     ["Preseason"])

        status, _, body = _wsgi_call(self.app, "/cbb/editions/2026-11-19T185800Z")
        self.assertEqual(status, 200)
        dated = html.fromstring(body.decode())
        self.assertEqual(dated.xpath("(//table)[1]/thead/tr/th/text()"), ["Rank", "Team", "Record", "CORS rating"])
        self.assertEqual(dated.xpath("(//table)[1]/tbody/tr/*/text()"), ["1", "Texas", "4–0", "29.58"])
        self.assertFalse(dated.xpath("//script[@src] | //table[@data-sortable]"))

    def test_final_home_and_season_rankings_compare_from_the_start_of_the_archive(self):
        cases = []
        for sport, preseason in (("cfb", "PRESEASON"), ("cbb", "W0")):
            cases.extend([
                (sport, preseason, 2028, preseason, "Preseason", "Change since Preseason.", ("+2", "+6.00")),
                (sport, preseason, 2029, "W2", "Week 2", "Change since Week 2, the first archived ranking.", ("+1", "+4.00")),
                (sport, preseason, 2030, "FINAL", None, "Earlier rankings are unavailable.", ("—", "—")),
            ])
        cases.append(("cfb", "PRESEASON", 2031, "W0", "Week 0", "Change since Week 0, the first archived ranking.", ("+1", "+4.00")))
        for sport, preseason, year, first, label, note, expected in cases:
            with self.subTest(sport=sport, first=first):
                checkpoints = {}
                if first == preseason:
                    checkpoints[preseason] = [("Alabama", 3, "10.00", "SEC"), ("Oregon", 7, "5.00", "Big Ten")]
                    checkpoints["W2"] = [("Alabama", 2, "12.00", "SEC"), ("Oregon", 6, "6.00", "Big Ten")]
                    checkpoints["W5"] = [("Oregon", 3, "15.00", "Big Ten"), ("Alabama", 4, "14.00", "SEC")]
                elif first != "FINAL":
                    checkpoints[first] = [("Alabama", 2, "12.00", "SEC"), ("Oregon", 6, "6.00", "Big Ten")]
                    checkpoints["W5"] = [("Oregon", 3, "15.00", "Big Ten"), ("Alabama", 4, "14.00", "SEC")]
                checkpoints["FINAL"] = [("Alabama", 1, "16.00", "SEC"), ("Oregon", 5, "11.00", "Big Ten")]
                self._add_ranking_season(sport, year, checkpoints, games=[(6, "Alabama", "Oregon", 31, 18)])
                season = f"/cfb/{year}" if sport == "cfb" else f"/cbb/seasons/{year}"
                final = season + ("/final" if sport == "cfb" else "/weeks/final")
                for route in (season, final):
                    page, table = self._ranking_table(route)
                    self.assertIn(note, page.text_content())
                    self.assertEqual(tuple(cell.text_content() for cell in table.find("tbody/tr")[2:4]), expected)
                home_page, home = self._ranking_table(f"/{sport}", home=True)
                self.assertEqual(home.xpath("thead/tr/th[@data-sort-field]/small/text()"), [f"vs {label}"] * 2 if label else [])
                self.assertEqual(tuple(cell.text_content() for cell in home.find("tbody/tr")[3:5]), expected)
                if sport == "cbb":
                    home_text = home_page.text_content()
                    self.assertIn("Season complete", home_text)
                    self.assertNotIn("No games yet", home_text)
                    self.assertNotIn("Week 0 forecasts", home_text)
                if label:
                    self.assertIn("#3 Oregon", home.find("tbody/tr")[7].text_content())

    def test_export_counts(self):
        self.assertEqual(self.stats["cfb_seasons"], 2)
        self.assertEqual(self.stats["cfb_programs"], 2)
        self.assertEqual(self.stats["cfb_performance_seasons"], 1)
        self.assertEqual(self.stats["cbb_editions"], 1)
        self.assertEqual([r[0] for r in self.app._db().execute("SELECT path FROM blobs")],
                         ["/cfb/years/history/CORS_NC_FBS_CFB.source.txt"])

    def test_ai_crawlers_are_refused_but_can_read_robots(self):
        claudebot = "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko; compatible; ClaudeBot/1.0; +claudebot@anthropic.com)"
        for ua in (claudebot, "Mozilla/5.0 (compatible; GPTBot/1.2; +https://openai.com/gptbot)",
                   "Mozilla/5.0 (compatible; Bytespider; spider-feedback@bytedance.com)",
                   "meta-externalagent/1.1", "meta-webindexer/1.1", "Mozilla/5.0 (compatible; Reflectionbot/1.0)",
                   "Mozilla/5.0 (compatible; SemrushBot-SA/0.97)", "ccbot/2.0",
                   "SERankingBacklinksBot/1.0"):
            for path in ("/cfb/2025", "/cfb/teams/oregon/2025", "/no-such-page", "/data.json"):
                code, headers, body = _wsgi_call(self.app, path, headers={"User-Agent": ua})
                self.assertEqual((code, headers["Cache-Control"]), (403, "private, no-store"), (ua, path))
                self.assertEqual(headers["Content-Type"], "text/plain; charset=utf-8")
                self.assertIn(b"robots.txt", body)
        code, headers, _ = _wsgi_call(self.app, "/robots.txt", headers={"User-Agent": claudebot})
        self.assertEqual(code, 200)
        self.assertNotIn("no-store", headers["Cache-Control"])
        code, _, body = _wsgi_call(self.app, "/health", headers={"User-Agent": claudebot})
        self.assertEqual((code, json.loads(body)["status"]), (200, "ok"))

        _, public_headers, _ = _wsgi_call(self.app, "/cfb/2025")
        for ua in (
            "",
            "curl/8.5.0",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
            "Mozilla/5.0 (compatible; bingbot/2.0; +http://www.bing.com/bingbot.htm)",
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_5) AppleWebKit/605.1.15 (KHTML, like Gecko) "
            "Version/13.1.1 Safari/605.1.15 (Applebot/0.1; +http://www.apple.com/go/applebot)",
            "DuckDuckBot/1.1; (+http://duckduckgo.com/duckduckbot.html)",
            "Claude-User/1.0; +Claude-User@anthropic.com",
            "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko; compatible; ChatGPT-User/1.0; +https://openai.com/bot)",
            "Mozilla/5.0 (compatible; OAI-SearchBot/1.0; +https://openai.com/searchbot)",
            "Mozilla/5.0 (compatible; PerplexityBot/1.0; +https://perplexity.ai/perplexitybot)",
            "Mozilla/5.0 (compatible; Claude-SearchBot/1.0; +https://anthropic.com/claudesearchbot)",
        ):
            code, headers, _ = _wsgi_call(self.app, "/cfb/2025", headers={"User-Agent": ua})
            self.assertEqual(code, 200, ua)
            self.assertEqual(headers["Cache-Control"], public_headers["Cache-Control"], ua)

    def test_robots_disallows_ai_crawlers_and_allows_everyone_else(self):
        _, _, robots = _wsgi_call(self.app, "/robots.txt")
        groups = [block.splitlines() for block in robots.decode().strip().split("\n\n")]
        blocked, default, sitemap = groups
        self.assertEqual(blocked[-1], "Disallow: /")
        agents = {line.removeprefix("User-agent: ") for line in blocked[:-1]}
        for name in ("ClaudeBot", "anthropic-ai", "GPTBot", "CCBot",
                     "Bytespider", "Amazonbot", "meta-externalagent", "meta-webindexer", "FacebookBot",
                     "Reflectionbot", "Google-Extended", "Applebot-Extended", "Diffbot", "ImagesiftBot", "Omgilibot",
                     "cohere-ai", "AhrefsBot", "SemrushBot", "MJ12bot", "DotBot", "DataForSeoBot", "PetalBot",
                     "SERankingBacklinksBot"):
            self.assertIn(name, agents)
        for name in ("Claude-User", "ChatGPT-User", "Claude-SearchBot", "OAI-SearchBot", "PerplexityBot",
                     "Googlebot", "Bingbot", "DuckDuckBot", "Applebot", "*"):
            self.assertNotIn(name, agents)
        self.assertEqual(default, ["User-agent: *", "Allow: /"])
        self.assertEqual(sitemap, ["Sitemap: https://sportsrank.top/sitemap.xml"])

    def test_changelog_has_dated_updates_and_an_active_navigation_link(self):
        code, headers, body = _wsgi_call(self.app, "/changelog")
        self.assertEqual(code, 200)
        self.assertIn("s-maxage=3600", headers["Cache-Control"])
        doc = html.fromstring(body.decode())
        self.assertEqual(doc.xpath("//main/h1/text()"), ["Changelog"])
        self.assertEqual(doc.xpath('//nav//a[@aria-current="page"]/@href'), ["/changelog"])
        self.assertFalse(doc.xpath('//summary[contains(@class,"is-active")]'))
        self.assertEqual(doc.xpath('//meta[@property="og:url"]/@content'), ["https://sportsrank.top/changelog"])
        entries = doc.xpath("//main/article")
        self.assertTrue(entries)
        days = []
        for entry in entries:
            day, = entry.xpath("time/@datetime")
            days.append(day)
            self.assertTrue(entry.xpath(".//h2/text()"))
            self.assertTrue(entry.xpath(".//ul/li"))
        self.assertEqual(days, sorted(days, reverse=True))
        self.assertTrue(doc.xpath('//main//a[@href="/cfb/games"]'))
        self.assertTrue(doc.xpath('//main//a[@href="/cbb/games"]'))
        self.assertEqual(_wsgi_call(self.app, "/changelog", method="HEAD")[2], b"")
        self.assertEqual(_wsgi_call(self.app, "/changelog/")[1]["Location"], "/changelog")

    def test_crawl_files_list_public_canonical_pages(self):
        origin = "https://sportsrank.top"
        code, headers, robots = _wsgi_call(self.app, "/robots.txt")
        self.assertEqual(code, 200)
        self.assertEqual(headers["Content-Type"], "text/plain; charset=utf-8")
        self.assertIn(f"Sitemap: {origin}/sitemap.xml", robots.decode().splitlines())

        code, headers, data = _wsgi_call(self.app, "/sitemap.xml", headers={"Host": "localhost:8080"})
        self.assertEqual(code, 200)
        self.assertEqual(headers["Content-Type"], "application/xml; charset=utf-8")
        namespace = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
        sitemap = ElementTree.fromstring(data)
        self.assertEqual(sitemap.tag, namespace + "urlset")
        urls = [loc.text for loc in sitemap.findall(f"{namespace}url/{namespace}loc")]
        self.assertEqual(len(urls), len(set(urls)))
        self.assertEqual(set(urls), {origin + path for path in (
            "/", "/changelog", "/wire", "/my-teams", "/wrapped", "/about", "/methodology", "/double", "/cliche-court",
            "/cfb", "/cfb/teams", "/cfb/teams/alabama", "/cfb/teams/alabama/2025", "/cfb/teams/alabama/2026",
            "/cfb/teams/oregon", "/cfb/teams/oregon/2025", "/cfb/teams/oregon/2026",
            "/cfb/2025", "/cfb/2025/final", "/cfb/2026", "/cfb/performance", "/cfb/performance/2025",
            "/cbb", "/cbb/bubble", "/cbb/teams", "/cbb/teams/texas", "/cbb/teams/texas/2027",
            "/cbb/seasons", "/cbb/seasons/2027", "/watch",
            # Hub pages whose data the fixture has; stored compatibility pages stay out.
            "/cfb/conferences", "/cfb/conferences/big-ten/2025", "/cfb/conferences/big-ten/2026",
            "/cfb/conferences/sec/2026",
            "/cfb/records", "/cbb/records", "/cfb/games", "/cbb/games",
            "/cfb/simulator", "/cbb/simulator", "/cfb/slate", "/cbb/slate", "/cfb/movers", "/cbb/movers",
            "/cfb/remaining", "/cbb/remaining", "/cfb/playoff", "/cbb/bracket",
            "/cfb/history/champions", "/cfb/history/last-place", "/cfb/history/conference-honors",
            "/cbb/history/champions", "/cbb/history/last-place",
            "/cfb/performance/explore", "/cbb/performance/explore",
            "/cfb/moral-victories", "/cbb/moral-victories",
            "/cfb/how-it-aged", "/cbb/how-it-aged",
            "/cfb/chaos", "/cbb/chaos",
            "/cfb/home-advantage", "/cbb/home-advantage",
            "/cfb/resume", "/cbb/resume", "/cfb/schedule-swap", "/cbb/schedule-swap",
            "/cfb/victory-chain", "/cbb/victory-chain",
            "/cfb/couch-wins", "/cbb/couch-wins",
            "/cfb/fluke-or-real", "/cbb/fluke-or-real",
            "/cfb/cliche-court", "/cbb/cliche-court",
            "/cfb/cross-era-bracket", "/cbb/cross-era-bracket",
            "/cfb/poll-mixer", "/cfb/why-above", "/cfb/title-audit", "/cfb/dead-heat",
            "/cbb/thank-you-cards",
            "/cfb/rewrite-history", "/cfb/rewrite-history/method",
            "/excitement/hype-vs-reality", "/cfb/excitement/hype-vs-reality", "/cbb/excitement/hype-vs-reality",
        )})
        for url in urls:
            with self.subTest(url=url):
                code, headers, body = _wsgi_call(self.app, urlsplit(url).path)
                self.assertEqual(code, 200)
                self.assertTrue(headers["Content-Type"].startswith("text/html"))
                page = html.document_fromstring(body.decode())
                self.assertEqual(page.xpath("//head/link[@rel='canonical']/@href"), [url])
                self.assertTrue(page.xpath("string(//head/meta[@name='description']/@content)"))

        code, headers, body = _wsgi_call(self.app, "/sitemap.xml", method="HEAD")
        self.assertEqual((code, body), (200, b""))
        self.assertEqual(int(headers["Content-Length"]), len(data))
        code, _, body = _wsgi_call(self.app, "/sitemap.xml", headers={"If-None-Match": headers["ETag"]})
        self.assertEqual((code, body), (304, b""))

    def test_rewrite_history_loads_its_data_before_the_script_that_reads_it(self):
        code, _, body = _wsgi_call(self.app, "/cfb/rewrite-history")
        self.assertEqual(code, 200)
        page = html.document_fromstring(body.decode())
        self.assertEqual(page.xpath("//header//a[@aria-current='page']/@href"), ["/cfb/rewrite-history"])
        self.assertIn("not the official or AP national champion", page.text_content())
        self.assertTrue(page.xpath("//main//a[@href='/cfb/rewrite-history/method']"))
        scripts = [urlsplit(src).path for src in page.xpath("//head/script[@defer]/@src")]
        self.assertEqual(scripts, [
            f"/cfb/assets/{REWRITE_DATA}",
            "/cfb/assets/rewrite-history-engine.js",
            "/cfb/assets/replay-seasons.js",
            "/cfb/assets/shortest-path.js",
            "/cfb/assets/rewrite-history.js",
            "/cfb/assets/spread-card.js",
            "/cfb/assets/feature-card.js",
        ])
        assets = Path(__file__).resolve().parents[1] / "website"
        for path in (*scripts, "/cfb/assets/rewrite-history.css"):
            self.assertTrue((assets / path.lstrip("/")).is_file(), path)
        # Every element the script looks up is on the page or made by the script itself.
        script = (assets / "cfb/assets/rewrite-history.js").read_text(encoding="utf-8")
        wanted = set(re.findall(r'\$\("([a-z-]+)"\)', script))
        made = set(re.findall(r'\.id = "([a-z-]+)"', script))
        self.assertGreater(len(wanted), 30)
        self.assertEqual(wanted - made - set(page.xpath("//@id")), set())

    @unittest.skipUnless(CHROME, "Chromium is required for the replay pages")
    def test_shared_replay_retries_restore_the_linked_season_and_edits(self):
        assets = Path(__file__).resolve().parents[1] / "website"
        index = (assets / "cfb/assets" / POLL_DATA).read_text(encoding="utf-8")
        seasons = json.loads(index.removeprefix("window.RH_DATA=").removesuffix(";\n"))["seasons"]
        digest = next(s["hash"] for s in seasons if s["y"] == 2025)
        packed = (assets / f"cfb/assets/replay/2025-{digest}.js").read_text(encoding="utf-8")
        page = self.root / "replay.html"
        for route, fragment, edit in (
            ("poll-mixer", "#year=2025&pre=75&cap=14", "75"),
            ("rewrite-history", "#lab=2025.0_24_27.933", "24"),
        ):
            with self.subTest(route=route):
                code, _, body = _wsgi_call(self.app, "/cfb/" + route)
                self.assertEqual(code, 200)
                markup = body.decode().replace('="/', f'="{assets.as_uri()}/')
                # Fail the shared link's first fetch, then let Retry read the packed season.
                # The next season remains offline, so the lab must retain the edited result.
                probe = """<script>
                  history.replaceState(null, "", "FRAGMENT");
                  window.fetch = async () => { throw Error("offline"); };
                  window.addEventListener("load", () => {
                    const q = selector => document.querySelector(selector);
                    const season = () => q("#pm-season,#rh-season").selectedOptions[0].textContent.slice(0,4);
                    const error = q(".pm-warning,.rh-warning");
                    const result = [season(), error.textContent, q("#pm-season-note,#rh-season-note").textContent];
                    window.fetch = async url => {
                      if (!url.includes("/2025-")) throw Error("offline");
                      return {ok: true, json: () => PACKED};
                    };
                    error.querySelector("button").click();
                    setTimeout(() => {
                      result.push(season(), q('#pm-preseason,[data-key="0:0"]').value, location.hash,
                                  q('#rh-forward .rh-warning')?.textContent);
                      document.body.textContent = JSON.stringify(result);
                    }, 100);
                  });
                </script>"""
                probe = probe.replace("FRAGMENT", fragment).replace("PACKED", packed)
                page.write_text(markup.replace("</body>", probe + "</body>"), encoding="utf-8")
                shown, error, note, year, value, link, later = _measure_local_page(
                    page, self.root / "browser", "1200,900", "--virtual-time-budget=1000")
                self.assertIn("Could not load 2025", error)
                self.assertTrue(note.startswith(shown))
                self.assertEqual((year, value, link), ("2025", edit, fragment))
                if route == "rewrite-history":
                    self.assertIn("Could not load 2026", later)

    def test_descriptive_search_metadata_on_archive_pages(self):
        for path, canonical_path, words in (
            ("/", "/", ("college football", "basketball", "rankings")),
            ("/cfb/2025?conference=sec", "/cfb/2025", ("2025", "college football", "rankings")),
            ("/cfb/2025/final", "/cfb/2025/final", ("2025", "final", "college football", "rankings")),
            ("/cbb/2027", "/cbb/seasons/2027", ("2026–27", "basketball", "rankings")),
            ("/cfb/teams/alabama", "/cfb/teams/alabama", ("alabama football", "record by year")),
            ("/cfb/teams/alabama/2025", "/cfb/teams/alabama/2025", ("2025 alabama football", "schedule")),
        ):
            with self.subTest(path=path):
                code, _, body = _wsgi_call(self.app, path)
                self.assertEqual(code, 200)
                page = html.document_fromstring(body.decode())
                title = page.xpath("string(//head/title)").casefold()
                for word in words:
                    self.assertIn(word, title)
                self.assertEqual(
                    page.xpath("//head/link[@rel='canonical']/@href"),
                    ["https://sportsrank.top" + canonical_path],
                )

    def test_search_keeps_legacy_fallback_markup(self):
        path = "/cbb/seasons/2027"
        stored = b"<!doctype html><html><head><title>Imported season</title></head><body>Archive</body></html>"
        with closing(sqlite3.connect(self.db_path)) as con, con:
            con.execute("INSERT INTO pages(canonical_path, html_zlib) VALUES (?, ?)", (path, zlib.compress(stored)))
        self.assertEqual(_wsgi_call(self.app, path)[2], stored)
        self.assertNotIn(path.encode(), _wsgi_call(self.app, "/sitemap.xml")[2])

    def test_football_accuracy_snippet_uses_decided_winner_picks(self):
        summary = {
            "game_count": 6, "straight_up_wins": 3, "straight_up_losses": 1,
            "straight_up_ties": 1, "straight_up_percentage": "0.75",
        }
        with closing(sqlite3.connect(self.db_path)) as con, con:
            report = zlib.compress(json.dumps({"summary": summary}).encode())
            con.execute("UPDATE performance_seasons SET report_json_zlib = ? WHERE year = 2025", (report,))
        code, _, body = _wsgi_call(self.app, "/cfb/performance/2025")
        self.assertEqual(code, 200)
        page = html.document_fromstring(body.decode())
        finding = "CORS got 3 of 4 graded winner picks right in 2025 (75.0%)."
        self.assertIn(finding, page.xpath("string(//p[@class='metrics'])"))
        self.assertIn(finding, page.xpath("string(//head/meta[@name='description']/@content)"))

    @unittest.skipUnless(CHROME, "Chromium is required to measure rendered page widths")
    def test_rankings_and_forecasts_use_the_same_wide_band(self):
        # Use the shipped styles with the portable site's HTML. Measure the edges a reader sees.
        assets = (Path(__file__).resolve().parents[1] / "website").as_uri()
        measure = """<script>
          const edges = Array.from(document.querySelectorAll("header.masthead, main"), element => {
            const box = element.getBoundingClientRect();
            return [box.left, box.right];
          });
          document.body.textContent = JSON.stringify(edges);
        </script>"""
        page = self.root / "page.html"
        for route in ("/cfb", "/cbb", "/cbb/current"):
            with self.subTest(route=route):
                status, _, body = _wsgi_call(self.app, route)
                self.assertEqual(status, 200)
                markup = body.decode().replace('="/', f'="{assets}/')
                page.write_text(markup.replace("</body>", measure + "</body>"), encoding="utf-8")
                # At 1920px, the 96rem page is centered and its content has 48px side gutters.
                edges = _measure_local_page(page, self.root / "browser", "1920,960", "--hide-scrollbars")
                self.assertEqual(edges, [[240, 1680], [240, 1680]])

    def test_canonical_pages_render_clean_html_with_only_record_book_enhancements(self):
        routes = [
            "/",
            "/cfb",
            "/cfb/teams",
            "/cfb/teams/alabama",
            "/cfb/teams/alabama/2025",
            "/cfb/2025",
            "/cfb/2025/final",
            "/cfb/2025/w1",
            "/cfb/2025/w1/results",
            "/cfb/2025/w1/schedule",
            "/cfb/2025/w1/spreads",
            "/cfb/2025/results",
            "/cfb/2026",
            "/cfb/history/champions",
            "/cfb/history/last-place",
            "/cfb/performance",
            "/cfb/performance/2025",
            "/cfb/conferences/sec/2025",
            "/cfb/conferences/matchups/2025/acc--sec",
            "/cfb/picks/2026/week-13/auburn-at-alabama",
            "/excitement/grades",
            "/cbb",
            "/cbb/teams",
            "/cbb/teams/texas",
            "/cbb/tournaments/2025",
            "/cbb/editions/2026-11-19T185800Z",
        ]
        for route in routes:
            code, headers, body = _wsgi_call(self.app, route)
            self.assertEqual(code, 200, f"Expected 200 for {route}, got {code}")
            html = body.decode("utf-8")
            self.assertIn("<!doctype html>", html.lower())
            sorter_routes = {"/cfb", "/cbb", "/cfb/2025", "/cfb/2025/final", "/cfb/2025/w1", "/cfb/2026",
                             "/cfb/teams/alabama", "/cbb/teams/texas", "/cfb/history/champions",
                             "/cfb/history/last-place", "/cfb/conferences/sec/2025"}
            allowed = '<script src="/cfb/assets/sort-history.js" defer></script>'
            checked = html.replace(allowed, "", 1) if route in sorter_routes else html
            if route in ("/cfb/teams/alabama", "/cfb/teams/alabama/2025"):
                for card_script in (
                    '<script src="/cfb/assets/spread-card.js" defer></script>',
                    '<script src="/cfb/assets/feature-card.js" defer></script>',
                ):
                    checked = checked.replace(card_script, "", 1)
            if route == "/" or re.match(r"/(?:cfb|cbb)/teams/", route):
                checked = checked.replace('<script src="/cfb/assets/my-teams.js" defer></script>', "", 1)
            # The edition switch is the one inline script, and it comes with the masthead.
            self.assertEqual(checked.count(THEME_TOGGLE), checked.count('<header class="masthead">'), route)
            checked = checked.replace(THEME_TOGGLE, "", 1)
            # Structured data is inert JSON, not script the browser runs.
            checked = re.sub(r'<script type="application/ld\+json">[^<]*</script>', "", checked)
            self.assertNotIn("<script", checked.lower(), f"Unexpected script on {route}")
            # No internal .html links should appear anywhere on dynamic pages
            html_hrefs = re.findall(r'href="([^"]+\.html)"', html)
            self.assertEqual(html_hrefs, [], f"Found legacy .html links on {route}: {html_hrefs}")
            self.assertNotRegex(html, r'(?i)href="[^"]*\.(?:csv|json)(?:[?#][^"]*)?"')
            if route == "/cbb/tournaments/2025":
                self.assertNotIn("#downloads", html)
            self.assertIn("ETag", headers)

    def test_upsets_and_honors_data_accuracy(self):
        # 2025 Alabama (-8.5) lost to Oregon 17-24 -> qualifying 7+ point upset
        code, _, body = _wsgi_call(self.app, "/cfb/2025/final")
        self.assertEqual(code, 200)
        text = body.decode("utf-8")
        self.assertIn("Biggest CORS upsets", text)
        self.assertIn("8.50", text)
        self.assertIn("24–17", text)

        # Champions should list Oregon for 2025; last place should list Alabama
        code, _, body = _wsgi_call(self.app, "/cfb/history/champions")
        self.assertEqual(code, 200)
        self.assertIn("Oregon", body.decode("utf-8"))

        code, _, body = _wsgi_call(self.app, "/cfb/history/last-place")
        self.assertEqual(code, 200)
        self.assertIn("Alabama", body.decode("utf-8"))

    def test_team_schedule_keeps_opponent_marks_and_separates_play_dates_on_rematches(self):
        mark = "/cfb/assets/program-marks/oregon.png"
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute("INSERT INTO school_marks SELECT sport_id, canonical_name, ? FROM programs WHERE slug='oregon'",
                       (mark,))
            db.executemany("UPDATE games SET tipoff_label=? WHERE week=?", [("Sep 5", 1), ("Sep 12 · 8:00 PM ET", 2)])

        status, _, body = _wsgi_call(self.app, "/cfb/teams/alabama/2026")
        self.assertEqual(status, 200)
        table, = html.fromstring(body.decode()).xpath('//table[@aria-label="Rankings and games"]')
        cells = table.xpath('.//td[a[@href="/cfb/teams/oregon/2026"]]')
        self.assertEqual(len(cells), 2)
        for cell, date in zip(cells, ("Sep 5", "Sep 12 · 8:00 PM ET")):
            with self.subTest(date=date):
                self.assertEqual(cell.find("a").text_content(), "Oregon")
                self.assertEqual(cell.xpath("a/img/@src"), [mark])
                self.assertEqual(" ".join(cell.text_content().split()), f"Oregon {date}")

    def test_team_schedule_orders_calendar_dates_with_mixed_tipoff_precision(self):
        with closing(sqlite3.connect(self.db_path)) as db, db:
            season, team, slug = db.execute("""
                SELECT sn.season_id,p.program_id,p.slug FROM programs p
                JOIN sports s USING(sport_id) JOIN seasons sn USING(sport_id)
                WHERE s.slug='cbb' AND p.canonical_name='Texas' AND sn.year=2027
            """).fetchone()
            fixtures = [
                ("Jan 2", "2027-01-02", "", 1, None, None),
                ("Dec 30", "2026-12-30", "2026-12-30T05:00:00Z", 1, None, None),
                ("Dec 30 · 9:00 PM ET", "", "2026-12-31T02:00:00Z", 0, 75, 64),
                ("Dec 30 · 6:00 PM ET", "2026-12-30", "2026-12-30T23:00:00Z", 0, None, None),
                ("Dec 29", "2026-12-29", "", 1, None, None),
                ("", "", "", 1, None, None),
            ]
            db.executemany("""
                INSERT INTO games(season_id,week,home_school,home_program_id,away_school,
                                  tipoff_label,game_date,start_utc,date_only,home_score,away_score)
                VALUES (?,9,'Texas',?,'Visitor',?,?,?,?,?,?)
            """, [(season, team, *fixture) for fixture in fixtures])

        code, _, body = _wsgi_call(self.app, f"/cbb/teams/{slug}/2027")
        self.assertEqual(code, 200)
        group, = html.fromstring(body.decode()).xpath('//tbody[tr/th[.="Week 9"]]')
        labels = [r.xpath('string(td/small)') for r in group.xpath("tr")]
        self.assertEqual(labels, ["Dec 29", "Dec 30 · 6:00 PM ET", "Dec 30 · 9:00 PM ET",
                                  "Dec 30", "Jan 2", ""])

    @unittest.skipUnless(CHROME, "Chromium is required to measure schedule columns")
    def test_schedule_headers_values_and_empty_cells_align(self):
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute("""INSERT INTO games(season_id,week,home_school,away_school,home_program_id,away_program_id)
                          SELECT g.season_id,week,away_school,home_school,away_program_id,home_program_id
                          FROM games g JOIN seasons USING(season_id) WHERE year=2026 AND week=1""")
            db.execute("UPDATE games SET tipoff_label='Sep 5 · 8:00 PM ET'")
            db.execute("UPDATE seasons SET has_excitement=1 WHERE year=2026")

        measure = """<script>
          const table = document.querySelector('table[aria-label="Rankings and games"]');
          const labels = Array.from(table.tHead.rows[0].cells, th => th.firstChild.textContent.trim());
          const descriptive = ["Week", "Opponent", "Site"];
          const errors = new Set();
          for (const row of table.rows) {
            // Later games in a week share the first four cells with its first game.
            const firstColumn = labels.length - row.cells.length;
            const tops = [];
            Array.from(row.cells).forEach((cell, i) => {
              const text = document.createTreeWalker(cell, NodeFilter.SHOW_TEXT).nextNode();
              const range = document.createRange();
              range.setStart(text, 0);
              range.setEnd(text, text.textContent.trimEnd().length);
              const ink = range.getBoundingClientRect();
              tops.push(ink.top);
              const label = labels[firstColumn + i];
              const left = descriptive.includes(label);
              const box = cell.getBoundingClientRect();
              const css = getComputedStyle(cell);
              const edge = left ? box.left + parseFloat(css.paddingLeft)
                                : box.right - parseFloat(css.paddingRight);
              const content = left ? (cell.querySelector("img")?.getBoundingClientRect().left ?? ink.left) : ink.right;
              if (Math.abs(edge - content) > 1) errors.add(label + " horizontal alignment");
            });
            if (Math.max(...tops) - Math.min(...tops) > 1) errors.add(row.cells[0].textContent + " first line");
          }
          document.body.textContent = JSON.stringify([...errors]);
        </script>"""
        assets = (Path(__file__).resolve().parents[1] / "website").as_uri()
        page = self.root / "schedule.html"
        for year in (2025, 2026):
            # The completed fixture has just spread and score after Site. The current one adds chance, BEV and AEV.
            status, _, body = _wsgi_call(self.app, f"/cfb/teams/alabama/{year}")
            self.assertEqual(status, 200)
            markup = body.decode().replace('="/', f'="{assets}/')
            page.write_text(markup.replace("</body>", measure + "</body>"), encoding="utf-8")
            for width in (390, 1492):
                with self.subTest(year=year, width=width):
                    errors = _measure_local_page(page, self.root / "browser", f"{width},900")
                    self.assertEqual(errors, [])

    def test_live_football_lines_drive_schedules_and_projected_wins(self):
        with closing(sqlite3.connect(self.db_path)) as db, db:
            sid, = db.execute("SELECT season_id FROM seasons JOIN sports USING(sport_id) "
                              "WHERE slug='cfb' AND year=2026").fetchone()
            db.execute("UPDATE seasons SET home_advantage=3 WHERE season_id=?", (sid,))
            home, away = db.execute("SELECT home_program_id,away_program_id FROM games "
                                    "WHERE season_id=? AND week=2", (sid,)).fetchone()
            def add(week, *, neutral=False, status="scheduled", postseason=False):
                return db.execute(
                    "INSERT INTO games(season_id,week,home_school,away_school,home_program_id,away_program_id,"
                    "neutral_site,status,postseason) VALUES(?,?,'Alabama','Oregon',?,?,?,?,?)",
                    (sid, week, home, away, neutral, status, postseason),
                ).lastrowid
            add(3, neutral=True)
            later = add(4)
            # A retained projection can differ from a spread reconstructed using rounded ratings.
            db.execute("INSERT INTO provisional_spreads VALUES(?, '20.00')", (later,))
            add(5, status="cancelled")
            add(6, postseason=True)
            add(0)

        def page(route):
            status, _, body = _wsgi_call(self.app, route)
            self.assertEqual(status, 200, route)
            return html.fromstring(body.decode())

        spreads = page("/cfb/2026/spreads")
        self.assertEqual(spreads.xpath('//tr[td[1]="3"]/td[5]/text()'), ["1.30"])
        self.assertEqual(spreads.xpath('//tr[td[1]="6"]/td[5]/text()'), ["4.30"])
        self.assertNotIn("provisional", spreads.text_content().lower())
        for wk in (0, 1, 5):
            self.assertFalse(spreads.xpath(f'//tr[td[1]="{wk}"]//a[@class="share-spread"]'))
        self.assertFalse(page("/cfb/2026/w3/spreads").xpath('//main//a[contains(@href,"/picks/")]'))
        team = page("/cfb/teams/alabama/2026")
        other = page("/cfb/teams/oregon/2026")
        self.assertEqual(team.xpath('//div[@class="football-projection"]/p[4]/strong/text()'), ["89%"])
        for doc, signs in ((team, ("-1.30", "+20.00")), (other, ("+1.30", "-20.00"))):
            for wk, sign in zip((3, 4), signs):
                row, = doc.xpath(f'//tr[th="Week {wk}"]')
                self.assertEqual(row.xpath('string(td[6])'), sign)
                self.assertRegex(row.xpath('string(td[7])'), r"^\d+%$")
        self.assertEqual(team.xpath('string(//tr[th="Week 2"]/td[6]/a)'), "-17.76")
        # The issued game, neutral projection and stored projection all count. The bowl does not.
        wins = 1 + sum(win_probability(m, sport="football") for m in (17.76, 1.30, -20.0))
        record = f"{wins:.1f}–{4-wins:.1f}"
        self.assertEqual(team.xpath('string(//*[@id="projected-season-record"]/strong)'), record)
        self.assertEqual(page("/cfb/remaining").xpath('string(//tr[th/a="Alabama"]/td[last()-1])'), record)
        conf = page("/cfb/conferences/sec/2026")
        table, = conf.xpath('//table[.//th="Proj overall"]')
        index = table.xpath("thead/tr/th/text()").index("Proj overall")
        self.assertEqual(table.xpath('.//tr[th/a="Alabama"]')[0][index].text_content(), record)

    def test_football_estimate_refreshes_and_lower_division_games_count(self):
        with closing(sqlite3.connect(self.db_path)) as db, db:
            sid, = db.execute("SELECT season_id FROM seasons JOIN sports USING(sport_id) "
                              "WHERE slug='cfb' AND year=2026").fetchone()
            db.execute("UPDATE games SET home_handicap=NULL,home_handicap_num=NULL,pick_path='',neutral_site=1 "
                       "WHERE season_id=? AND week=2", (sid,))
            db.execute("UPDATE seasons SET home_advantage=3 WHERE season_id=?", (sid,))
        def page(route):
            status, _, body = _wsgi_call(self.app, route)
            self.assertEqual(status, 200)
            return html.fromstring(body.decode())
        self.assertEqual(page("/cfb/2026/w2/spreads").xpath("//tbody/tr/td[5]/text()"), ["1.30"])
        home = page("/cfb")
        self.assertIn("-1.3", home.xpath('string(//tr[th/a="Alabama"]/td[last()])'))
        self.assertNotIn("provisional", html.tostring(home, encoding="unicode").lower())
        self.assertTrue(home.xpath('//a[@href="/cfb/2026/w2/spreads"]'))
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute("UPDATE rankings SET rating='24.20',rating_num=24.2 WHERE checkpoint_id IN "
                       "(SELECT checkpoint_id FROM checkpoints WHERE season_id=? AND code='W1')", (sid,))
        refreshed = page("/cfb/2026/w2/spreads")
        self.assertEqual(refreshed.xpath("string(//tbody/tr/td[4])"), "Pick’em")
        self.assertEqual(refreshed.xpath("string(//tbody/tr/td[6])"), "50%")
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute("UPDATE games SET away_school='Visitor',away_division='fcs',away_program_id=NULL,"
                       "neutral_site=0 WHERE season_id=? AND week=2", (sid,))
        team = page("/cfb/teams/alabama/2026")
        self.assertEqual(team.xpath('string(//tr[th="Week 2"]/td[6])'), "-53.20")
        self.assertIn("Lower-division opponents use a group estimate.", team.text_content())
        self.assertEqual(team.xpath('string(//*[@id="projected-season-record"]/strong)'), "2.0–0.0")
        remaining = page("/cfb/remaining")
        self.assertIn("excluded from SOS", remaining.text_content())
        self.assertNotIn("provisional", remaining.text_content().lower())
        self.assertTrue(remaining.xpath('//a[@href="/cfb/2026/spreads"]'))
        row, = remaining.xpath('//tr[th/a="Alabama"]')
        self.assertEqual(row.xpath('string(td[last()-1])'), "2.0–0.0")
        self.assertEqual(row.xpath('string(td[1])'), "—")
        self.assertEqual(row.xpath('string(td[5])'), "—")

    def test_football_preseason_projects_week_zero_and_never_reprices_history(self):
        with closing(sqlite3.connect(self.db_path)) as db, db:
            sid, = db.execute("SELECT season_id FROM seasons JOIN sports USING(sport_id) "
                              "WHERE slug='cfb' AND year=2026").fetchone()
            db.execute("DELETE FROM rankings WHERE checkpoint_id IN "
                       "(SELECT checkpoint_id FROM checkpoints WHERE season_id=? AND code='W1')", (sid,))
            db.execute("DELETE FROM checkpoints WHERE season_id=? AND code='W1'", (sid,))
            db.execute("UPDATE seasons SET latest_checkpoint='PRESEASON',home_advantage=2.125 WHERE season_id=?", (sid,))
            db.execute("UPDATE games SET week=0,home_handicap=NULL,home_handicap_num=NULL,pick_path='' "
                       "WHERE season_id=? AND week=2", (sid,))
            db.execute("UPDATE games SET home_score=NULL,away_score=NULL,status='scheduled',home_handicap=NULL "
                       "WHERE season_id IN (SELECT season_id FROM seasons WHERE year=2025)")
        code, _, body = _wsgi_call(self.app, "/cfb/2026/w0/spreads")
        self.assertEqual(code, 200)
        page = html.fromstring(body.decode())
        self.assertEqual(page.xpath('string(//tbody/tr/td[4])'), "Alabama")
        self.assertEqual(page.xpath('string(//tbody/tr/td[5])'), "0.13")
        _, _, old = _wsgi_call(self.app, "/cfb/2025/spreads")
        self.assertNotIn(b"provisional", old)

    def test_team_schedule_win_chance_projected_record_and_links(self):
        # Active 2026 Alabama (1-0) with upcoming Week 2 home game favored by 17.76 -> 89% win chance, 1.9-0.1 projected
        code, _, body = _wsgi_call(self.app, "/cfb/teams/alabama/2026")
        self.assertEqual(code, 200)
        html = body.decode("utf-8")
        self.assertIn("Win chance", html)
        self.assertIn("89%", html)
        self.assertIn('id="remaining-schedule"', html)
        self.assertIn('id="projected-season-record">Projected season record <strong>1.9–0.1</strong>', html)

        # Opponent Oregon (1-0) has 11% win chance -> 1.1-0.9 projected
        code, _, body = _wsgi_call(self.app, "/cfb/teams/oregon/2026")
        self.assertEqual(code, 200)
        html = body.decode("utf-8")
        self.assertIn("11%", html)
        self.assertIn('id="projected-season-record">Projected season record <strong>1.1–0.9</strong>', html)

        # Program history links best rank to checkpoint and conference to clean conference page
        code, _, body = _wsgi_call(self.app, "/cfb/teams/alabama")
        self.assertEqual(code, 200)
        hist = body.decode("utf-8")
        self.assertIn('href="/cfb/2025/preseason"', hist)
        self.assertIn('href="/cfb/conferences/sec/2025"', hist)

        # Weekly spreads include win chance and shareable pick card link
        code, _, body = _wsgi_call(self.app, "/cfb/2026/w2/spreads")
        self.assertEqual(code, 200)
        sp = body.decode("utf-8")
        self.assertIn("Win chance", sp)
        self.assertIn("89%", sp)
        self.assertIn('href="/cfb/picks/2026/week-2/oregon-at-alabama"', sp)

        # Performance page shows ungraded forecasts with actual provider name
        code, _, body = _wsgi_call(self.app, "/cfb/performance/2025")
        self.assertEqual(code, 200)
        perf = body.decode("utf-8")
        self.assertIn("Ungraded forecasts", perf)
        self.assertIn("Bovada", perf)

    def test_team_with_finished_schedule_keeps_scores_and_only_projects_during_active_season(self):
        with closing(sqlite3.connect(self.db_path)) as db, db:
            # Week 1 is the last game on the active team's schedule.
            db.execute("""
                DELETE FROM games WHERE week = 2 AND season_id = (
                    SELECT season_id FROM seasons JOIN sports USING (sport_id)
                    WHERE sports.slug = 'cfb' AND year = 2026
                )
            """)

        for year, last_score, projection in ((2026, "31–20", "1.0–0.0"), (2025, "17–24", None)):
            with self.subTest(year=year):
                status, _, body = _wsgi_call(self.app, f"/cfb/teams/alabama/{year}")
                self.assertEqual(status, 200)
                doc = html.fromstring(body.decode("utf-8"))
                table, = doc.xpath('//table[@aria-label="Rankings and games"]')
                self.assertIn(last_score, table.xpath(".//td/text()"))
                self.assertNotIn("Win chance", table.xpath(".//thead//th/text()"))
                self.assertFalse(doc.xpath('//*[@id="remaining-schedule"]'))
                self.assertEqual(
                    doc.xpath('//*[@id="projected-season-record"]/strong/text()'), [projection] if projection else []
                )

    def test_legacy_redirects_resolve_to_live_canonical_pages(self):
        legacy_paths = [
            "/index.html",
            "/cfb/cfb.html",
            "/cfb/teams/index.html",
            "/cfb/teams/alabama/index.html",
            "/cfb/teams/alabama/2025.html",
            "/cfb/years/2025/2025_CFB.html",
            "/cfb/years/2025/checkpoints/FINAL.html",
            "/cfb/years/2025/checkpoints/W1.html",
            "/cfb/years/2025/rankings/2025_W1_FBS_cors.html",
            "/cfb/years/2025/rankings/2025_W0_FBS_cors.html",
            "/cfb/years/2025/data/results/weekly_results/2025_W1_FBS_results.html",
            "/cfb/years/2025/data/results/2025_FBS_results.html",
            "/cfb/years/2025/data/slate/weekly_slate/2025_W1_FBS_slate.html",
            "/cfb/years/2025/data/records/2025_W1_FBS_records.html",
            "/cfb/years/2025/spread/2025_W1_FBS_spread.html",
            "/cfb/years/2025/spread/2025_W1_FBS_spread_results.html",
            "/cfb/years/2025/reconstructed/2025_W1_FBS_spread.html",
            "/cfb/years/2025/history/reconstruction.html",
            "/cfb/performance/index.html",
            "/cfb/performance/2025/index.html",
            "/cfb/history/nc_FBS_CFB_output.html",
            "/cfb/years/history/wt_FBS_CFB_output.html",
            "/cbb/index.html",
            "/cbb/editions/2026-11-19T185800Z.html",
        ]
        for legacy in legacy_paths:
            code, headers, _ = _wsgi_call(self.app, legacy)
            self.assertEqual(code, 301, f"Expected 301 for {legacy}, got {code}")
            dest = headers["Location"]
            self.assertFalse(dest.endswith(".html"), f"Redirect target still ends in .html: {dest}")
            # Follow up to 2 hops (e.g. legacy W0 -> /cfb/2025/w0 -> /cfb/2025/preseason)
            for _ in range(2):
                dcode, dheaders, _ = _wsgi_call(self.app, dest)
                if dcode == 301:
                    dest = dheaders["Location"]
                else:
                    break
            self.assertEqual(dcode, 200, f"Redirect chain from {legacy} ended at {dest} with {dcode}")

    def test_basketball_season_index_reads_the_game_counts_stored_at_export(self):
        key = "cbb_season_finals"
        with closing(sqlite3.connect(self.db_path)) as db, db:
            sport_id, = db.execute("SELECT sport_id FROM sports WHERE slug='cbb'").fetchone()
            season_id, year = db.execute(
                "SELECT season_id,year FROM seasons WHERE sport_id=? AND is_ranked=1 ORDER BY year DESC", (sport_id,)
            ).fetchone()
            exported = json.loads(db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()[0])
            self.assertEqual({int(y): n for y, n in exported.items()}, count_season_finals(db, sport_id))
            # A final between Division I teams that arrives after the export is not in the stored count.
            db.execute(
                "INSERT INTO games(season_id,week,home_school,away_school,home_score,away_score,home_division,"
                "away_division) VALUES(?,1,'Home','Away',70,68,'d1','d1')", (season_id,))
            live = count_season_finals(db, sport_id)[year]
        self.assertEqual(live, exported.get(str(year), 0) + 1)

        def shown():
            status, _, body = _wsgi_call(self.app, "/cbb/seasons")
            self.assertEqual(status, 200)
            row, = html.fromstring(body.decode()).xpath(f'//tr[td/a/@href="/cbb/seasons/{year}"]')
            return row.xpath("string(td[4])")

        self.assertEqual(shown(), f"{live - 1:,}")
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute("UPDATE meta SET value=? WHERE key=?", (json.dumps({year: 1234}), key))
        self.assertEqual(shown(), "1,234")
        # A database exported before the count was stored still lists its games.
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute("DELETE FROM meta WHERE key=?", (key,))
        self.assertEqual(shown(), f"{live:,}")

    def test_the_export_stores_both_cliche_courts(self):
        with closing(sqlite3.connect(self.db_path)) as db:
            for sport in ("cfb", "cbb"):
                stored = db.execute("SELECT value FROM meta WHERE key=?", (court_key(sport),)).fetchone()
                self.assertEqual(stored, (dump_court(hold_court(db, sport)),))

    def test_assets_etag_head_downloads_and_security(self):
        # Asset serving + caching
        code, headers, body = _wsgi_call(self.app, "/cfb/assets/record-book.css")
        self.assertEqual(code, 200)
        self.assertIn("text/css", headers["Content-Type"])
        self.assertIn(b"color: #222", body)

        # Hosting and the container agree on the lifetime of content-addressed season files.
        replay = self.site_dir / "cfb/assets/replay"
        replay.mkdir()
        name = "2002-" + "a" * 43 + ".js"
        (replay / name).write_bytes(b"[{}]")
        code, season_headers, _ = _wsgi_call(self.app, "/cfb/assets/replay/" + name)
        self.assertEqual(code, 200)
        self.assertEqual(season_headers["Cache-Control"], "public, max-age=31536000, immutable")

        # If-None-Match -> 304
        code304, _, body304 = _wsgi_call(self.app, "/cfb/assets/record-book.css", headers={"If-None-Match": headers["ETag"]})
        self.assertEqual(code304, 304)
        self.assertEqual(body304, b"")

        # Path traversal blocked
        code, _, _ = _wsgi_call(self.app, "/cfb/assets/../../sportsrank.sqlite3")
        self.assertEqual(code, 404)

        # HEAD returns headers with empty body
        code, headers, body = _wsgi_call(self.app, "/cfb/2025", method="HEAD")
        self.assertEqual(code, 200)
        self.assertEqual(body, b"")
        self.assertGreater(int(headers["Content-Length"]), 0)

        # POST rejected
        code, _, _ = _wsgi_call(self.app, "/", method="POST")
        self.assertEqual(code, 405)

        for path in ("/cfb/performance/seasons.csv", "/cfb/performance/2025/report.json",
                     "/cfb/performance/2025/games.csv", "/cfb/performance/2025/weekly.csv",
                     "/cbb/tournaments/games.CSV", "/cbb/tournaments/teams.json", "/cfb/assets/manifest.json",
                     "/healthz"):
            self.assertEqual(_wsgi_call(self.app, path)[0], 404, path)
        code, headers, body = _wsgi_call(self.app, "/health")
        self.assertEqual(code, 200)
        self.assertIn("application/json", headers["Content-Type"])
        health = json.loads(body)
        self.assertEqual((health["status"], health["release_id"]), ("ok", "test-rel-1"))
        self.assertEqual(set(health["sports"]), {"cfb", "cbb"})

        # Trailing post-season week in a completed season falls back to FINAL; bogus week 99 stays 404
        code, headers, _ = _wsgi_call(self.app, "/cfb/2025/w16")
        self.assertEqual(code, 301)
        self.assertEqual(headers["Location"], "/cfb/2025/final")
        code, _, _ = _wsgi_call(self.app, "/cfb/2025/w99")
        self.assertEqual(code, 404)

        # Sealed metadata receipts must stay 404 while historical .source.txt downloads remain 200
        for secret_path in ("/cfb/years/2026/metadata.json", "/historical-correction.json"):
            code, _, _ = _wsgi_call(self.app, secret_path)
            self.assertEqual(code, 404, f"Sealed receipt should not be publicly served: {secret_path}")
        code, headers, body = _wsgi_call(self.app, "/cfb/years/history/CORS_NC_FBS_CFB.source.txt")
        self.assertEqual(code, 200)
        self.assertIn("text/plain", headers["Content-Type"])
        self.assertIn(b"1900", body)

        # 404 page
        code, _, body = _wsgi_call(self.app, "/cfb/does-not-exist")
        self.assertEqual(code, 404)
        self.assertIn(b"Page not found", body)

    def test_unchanged_page_stays_valid_after_a_new_release(self):
        with mock.patch.object(self.app, "release_id", "first"):
            _, headers, _ = _wsgi_call(self.app, "/cfb/2025")
        with mock.patch.object(self.app, "release_id", "second"):
            code, _, body = _wsgi_call(self.app, "/cfb/2025", headers={"If-None-Match": headers["ETag"]})
        self.assertEqual((code, body), (304, b""))
        _, other, _ = _wsgi_call(self.app, "/changelog")
        self.assertNotEqual(headers["ETag"], other["ETag"])

    def test_text_is_compressed_only_for_clients_that_accept_gzip(self):
        code, plain_headers, plain = _wsgi_call(self.app, "/cfb/2025")
        self.assertEqual((code, plain_headers["Vary"]), (200, "Accept-Encoding"))
        self.assertNotIn("Content-Encoding", plain_headers)

        code, headers, packed = _wsgi_call(self.app, "/cfb/2025", headers={"Accept-Encoding": "br, GZip;q=0.8"})
        self.assertEqual((code, headers["Content-Encoding"], headers["Vary"]), (200, "gzip", "Accept-Encoding"))
        self.assertEqual(int(headers["Content-Length"]), len(packed))
        self.assertLess(len(packed), len(plain))
        self.assertEqual(gzip.decompress(packed), plain)
        self.assertEqual(headers["ETag"], plain_headers["ETag"])

        code, head, body = _wsgi_call(self.app, "/cfb/2025", method="HEAD", headers={"Accept-Encoding": "gzip"})
        self.assertEqual((code, body, head["Content-Length"]), (200, b"", headers["Content-Length"]))
        code, cached, body = _wsgi_call(
            self.app, "/cfb/2025", headers={"Accept-Encoding": "gzip", "If-None-Match": headers["ETag"]})
        self.assertEqual((code, body, cached["Vary"]), (304, b"", "Accept-Encoding"))
        self.assertNotIn("Content-Encoding", cached)

        for refused in ("gzip;q=0", "gzip;q=none", "identity", "br", "x-gzip"):
            with self.subTest(accept_encoding=refused):
                _, headers, body = _wsgi_call(self.app, "/cfb/2025", headers={"Accept-Encoding": refused})
                self.assertNotIn("Content-Encoding", headers)
                self.assertEqual(body, plain)

        # A strong validator names exact bytes, so the compressed stylesheet carries a weak one.
        sheet = self.site_dir / "cfb/assets/record-book.css"
        sheet.write_text("body { color: #222; }\n" * 80, encoding="utf-8")
        _, plain_headers, plain = _wsgi_call(self.app, "/cfb/assets/record-book.css")
        _, headers, packed = _wsgi_call(self.app, "/cfb/assets/record-book.css", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(gzip.decompress(packed), plain)
        self.assertEqual(headers["ETag"], "W/" + plain_headers["ETag"])
        for validator in (headers["ETag"], plain_headers["ETag"]):
            code, _, _ = _wsgi_call(self.app, "/cfb/assets/record-book.css",
                                    headers={"Accept-Encoding": "gzip", "If-None-Match": validator})
            self.assertEqual(code, 304)

        # Short bodies and images are left alone, so caches hold one copy of each.
        for path in ("/health", "/cbb/assets/team-logos/72.png"):
            with self.subTest(path=path):
                code, headers, _ = _wsgi_call(self.app, path, headers={"Accept-Encoding": "gzip"})
                self.assertEqual(code, 200)
                self.assertNotIn("Content-Encoding", headers)
                self.assertNotIn("Vary", headers)

    def test_site_icons_and_missing_pages_are_cached_at_the_edge(self):
        for path in ("/favicon.ico", "/apple-touch-icon.png", "/apple-touch-icon-precomposed.png"):
            self.assertEqual(_wsgi_call(self.app, path)[0], 404, path)
        published = Path(__file__).resolve().parents[1] / "website/cfb/assets"
        for name in ("favicon.ico", "apple-touch-icon.png"):
            shutil.copy(published / name, self.site_dir / "cfb/assets" / name)
        for path, name, content_type in (
            ("/favicon.ico", "favicon.ico", "image/vnd.microsoft.icon"),
            ("/apple-touch-icon.png", "apple-touch-icon.png", "image/png"),
            ("/apple-touch-icon-precomposed.png", "apple-touch-icon.png", "image/png"),
        ):
            with self.subTest(path=path):
                code, headers, body = _wsgi_call(self.app, path)
                self.assertEqual(code, 200)
                self.assertEqual(body, (published / name).read_bytes())
                self.assertEqual(headers["Content-Type"], content_type)
                self.assertEqual(headers["Cache-Control"], "public, max-age=86400, s-maxage=604800")

        code, headers, _ = _wsgi_call(self.app, "/cfb/does-not-exist")
        self.assertEqual((code, headers["Cache-Control"]), (404, "public, max-age=60, s-maxage=3600"))

    def test_legacy_resolver_edge_cases(self):
        self.assertIsNone(resolve_legacy_redirect("/cfb/2026"))
        self.assertEqual(resolve_legacy_redirect("/cfb/years/1897/1897_CFB.html"), "/cfb/1897")
        self.assertEqual(
            resolve_legacy_redirect("/cfb/years/2026/spread/2026_FBS_forecast_results.html"),
            "/cfb/performance/2026",
        )
        self.assertEqual(
            resolve_legacy_redirect("/cbb/editions/2026-11-27T034800Z-cbbd.html"),
            "/cbb/editions/2026-11-27T034800Z-cbbd",
        )
        self.assertEqual(
            resolve_legacy_redirect("/cbb/conferences/matchups/1994/horizon--sun-belt.html"),
            "/cbb/conferences/matchups/1994/horizon--sun-belt",
        )
        rewritten = rewrite_html_links(
            '<a href="../2026_CFB.html">Season</a>'
            '<a href="/cbb/current.html#forecasts">Forecasts</a>'
            '<meta property="og:url" content="https://www.sportsrank.top/cfb/picks/2026/week-13/auburn-at-alabama.html">',
            "/cfb/years/2026/excitement/index.html",
        )
        self.assertIn('href="/cfb/2026"', rewritten)
        self.assertIn('href="/cbb/current#forecasts"', rewritten)
        self.assertIn('content="https://www.sportsrank.top/cfb/picks/2026/week-13/auburn-at-alabama"', rewritten)
        # CBB asset serving
        code, headers, _ = _wsgi_call(self.app, "/cbb/assets/team-logos/72.png")
        self.assertEqual(code, 200)
        self.assertEqual(headers["Content-Type"], "image/png")

    def test_football_marks_link_their_thumbnails(self):
        from web.render import mark_src

        name = "ab" * 32 + ".png"
        original = f"/cfb/assets/program-marks/{name}"
        small, large = (f"/cfb/assets/program-marks/{size}/{name}" for size in (48, 128))
        self.assertEqual([mark_src(original, size) for size in (20, 54, 60)], [small, large, large])
        for other in ("/cfb/assets/program-marks/oregon.png", "/cbb/assets/team-logos/72.png", original + "?v=1"):
            self.assertEqual(mark_src(other, 20), other)

        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute("UPDATE programs SET mark_path=?", (original,))
        sources = set()
        for path in ("/cfb/teams", "/cfb/teams/oregon"):
            status, _, body = _wsgi_call(self.app, path)
            self.assertEqual(status, 200, path)
            sources.update(html.fromstring(body.decode()).xpath("//img[@class]/@src"))
        self.assertEqual(sources, {small, large})

        folder = self.site_dir / "cfb/assets/program-marks/48"
        folder.mkdir(parents=True)
        (folder / name).write_bytes(b"\x89PNG\r\n\x1a\n")
        code, headers, _ = _wsgi_call(self.app, small)
        self.assertEqual((code, headers["Cache-Control"]), (200, "public, max-age=31536000, immutable"))

    def test_frozen_legacy_manifest_resolves_every_historical_html_path(self):
        manifest = Path(__file__).resolve().parent / "fixtures/legacy_html_paths.txt.gz"
        self.assertTrue(manifest.is_file(), "Frozen legacy HTML path manifest is missing")
        with gzip.open(manifest, "rt", encoding="utf-8") as stream:
            paths = [line.strip() for line in stream if line.strip()]
        self.assertEqual(len(paths), 84341)
        self.assertEqual(len(set(paths)), len(paths))
        failures = []
        for legacy in paths:
            dest = resolve_legacy_redirect(legacy)
            if not dest or dest.endswith(".html"):
                failures.append((legacy, dest))
        self.assertEqual(failures, [], f"Unresolved legacy paths: {failures[:10]}")


if __name__ == "__main__":
    unittest.main()
