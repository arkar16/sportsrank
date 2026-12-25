"""Offline unit tests for The Double (cross-sport CFB + CBB academic-year ledger)."""

from __future__ import annotations

from contextlib import closing
import io
import math
from pathlib import Path
import sqlite3
import tempfile
import unittest
from urllib.parse import urlsplit
from xml.etree import ElementTree

from lxml import html

from web.app import create_app
from web.double_index import (
    academic_year_label,
    build_double_index,
    double_school_link,
    load_school_sport_aliases,
    match_cross_sport_programs,
    sister_program_link,
)
from web.render_double import render_double
from web.schema import init_database
from web.seo import sitemap_xml


def _wsgi_call(app, path: str, *, method: str = "GET"):
    captured: dict[str, object] = {}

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
    body = b"".join(app(environ, start_response))
    code = int(str(captured["status"]).split()[0])
    return code, captured["headers"], body


def _add_sport(con: sqlite3.Connection, slug: str, current_season: int) -> int:
    name = "College football" if slug == "cfb" else "Men’s college basketball"
    cls = "FBS" if slug == "cfb" else "Division I"
    cur = con.execute(
        "INSERT INTO sports(slug, name, classification, current_season, updated_at) VALUES (?, ?, ?, ?, ?)",
        (slug, name, cls, current_season, "2026-12-24T12:00:00+00:00"),
    )
    return int(cur.lastrowid)


def _add_program(con: sqlite3.Connection, sport_id: int, slug: str, name: str) -> int:
    cur = con.execute(
        "INSERT INTO programs(sport_id, slug, canonical_name) VALUES (?, ?, ?)",
        (sport_id, slug, name),
    )
    return int(cur.lastrowid)


def _add_season(
    con: sqlite3.Connection,
    sport_id: int,
    year: int,
    *,
    is_final: int = 1,
    is_ranked: int = 1,
    members: list[tuple[int, int, float, str, str]],
) -> int:
    sport_slug = con.execute("SELECT slug FROM sports WHERE sport_id=?", (sport_id,)).fetchone()[0]
    label = str(year) if sport_slug == "cfb" else academic_year_label(year - 1)
    cp_code = "FINAL" if is_final else "W10"
    cp_label = "Final" if is_final else "Week 10"
    cur = con.execute(
        """
        INSERT INTO seasons(sport_id, year, label, is_ranked, is_final, updated_at, latest_checkpoint)
        VALUES (?, ?, ?, ?, ?, '2026-12-24T12:00:00+00:00', ?)
        """,
        (sport_id, year, label, is_ranked, is_final, cp_code),
    )
    season_id = int(cur.lastrowid)
    cp_id = int(
        con.execute(
            "INSERT INTO checkpoints(season_id, code, label, sort_order) VALUES (?, ?, ?, 10)",
            (season_id, cp_code, cp_label),
        ).lastrowid
    )
    for pid, rank, rating, record_text, conf in members:
        con.execute(
            "INSERT INTO rankings(checkpoint_id, program_id, rank, rating, rating_num, record_text, conference) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (cp_id, pid, rank, f"{rating:.2f}", rating, record_text, conf),
        )
        con.execute(
            "INSERT INTO season_members(season_id, program_id, rank, rating, record_text, conference) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (season_id, pid, rank, rating, record_text, conf),
        )
    return season_id


def _build_rich_fixture(db_path: Path) -> dict[str, int]:
    """Create a rich synthetic multi-year CFB + CBB database covering all edge cases."""
    with closing(sqlite3.connect(db_path)) as con, con:
        init_database(con)
        cfb = _add_sport(con, "cfb", 2026)
        cbb = _add_sport(con, "cbb", 2027)

        # Matched schools (exact canonical_name)
        florida_cfb = _add_program(con, cfb, "florida", "Florida")
        florida_cbb = _add_program(con, cbb, "87", "Florida")
        ohio_st_cfb = _add_program(con, cfb, "ohio-state", "Ohio State")
        ohio_st_cbb = _add_program(con, cbb, "215", "Ohio State")
        duke_cfb = _add_program(con, cfb, "duke", "Duke")
        duke_cbb = _add_program(con, cbb, "72", "Duke")
        alabama_cfb = _add_program(con, cfb, "alabama", "Alabama")
        alabama_cbb = _add_program(con, cbb, "5", "Alabama")

        # Alias-matched schools from config/school_sport_aliases.json
        ucsb_cfb = _add_program(con, cfb, "california-santa-barbara", "California-Santa Barbara")
        ucsb_cbb = _add_program(con, cbb, "311", "UC Santa Barbara")
        uta_cfb = _add_program(con, cfb, "texas-arlington", "Texas-Arlington")
        uta_cbb = _add_program(con, cbb, "324", "UT Arlington")
        smc_cfb = _add_program(con, cfb, "saint-marys-ca", "Saint Mary's (CA)")
        smc_cbb = _add_program(con, cbb, "253", "Saint Mary's")
        wlu_cfb = _add_program(con, cfb, "washington-and-lee", "Washington and Lee")
        wlu_cbb = _add_program(con, cbb, "386", "Washington & Lee")

        # Non-overlapping matched school (CFB only in 1940, CBB only in 2007)
        gonzaga_cfb = _add_program(con, cfb, "gonzaga", "Gonzaga")
        gonzaga_cbb = _add_program(con, cbb, "103", "Gonzaga")

        # Unmatched look-alike schools that must NEVER merge
        chicago_cfb = _add_program(con, cfb, "chicago", "Chicago")
        chicago_st_cbb = _add_program(con, cbb, "50", "Chicago State")
        trinity_ct_cfb = _add_program(con, cfb, "trinity-ct", "Trinity (CT)")
        trinity_tx_cbb = _add_program(con, cbb, "551", "Trinity (TX)")
        cfb_only = _add_program(con, cfb, "carlisle", "Carlisle")
        cbb_only = _add_program(con, cbb, "333", "VCU")

        # 1940 CFB (Gonzaga non-overlap)
        _add_season(con, cfb, 1940, is_final=1, members=[(gonzaga_cfb, 1, 10.0, "6-3", "Ind")])

        # 1971–72 (CFB 1971 + CBB 1972) — tests all 4 alias matches in closed seasons
        _add_season(
            con, cfb, 1971, is_final=1,
            members=[
                (ucsb_cfb, 1, 12.0, "8-3", "PCAA"),
                (uta_cfb, 2, 4.0, "5-6", "Southland"),
                (smc_cfb, 3, 0.0, "4-6", "Ind"),
                (wlu_cfb, 4, -8.0, "1-9", "Ind"),
                (chicago_cfb, 5, -12.0, "0-9", "Ind"),
                (trinity_ct_cfb, 6, -14.0, "0-8", "Ind"),
            ],
        )
        _add_season(
            con, cbb, 1972, is_final=1,
            members=[
                (ucsb_cbb, 1, 15.0, "20-6", "PCAA"),
                (uta_cbb, 2, 5.0, "14-12", "Southland"),
                (smc_cbb, 3, -5.0, "10-16", "WCAC"),
                (wlu_cbb, 4, -15.0, "4-20", "Ind"),
                (chicago_st_cbb, 5, -18.0, "2-22", "Ind"),
                (trinity_tx_cbb, 6, -20.0, "1-23", "Ind"),
            ],
        )

        # 2006–07 (CFB 2006 + CBB 2007): Florida wins the Double; Alabama is football-leaning;
        # Duke is basketball-leaning; Carlisle (CFB-only) and VCU (CBB-only) excluded.
        _add_season(
            con, cfb, 2006, is_final=1,
            members=[
                (florida_cfb, 1, 28.0, "13-1", "SEC"),
                (ohio_st_cfb, 2, 24.0, "12-1", "Big Ten"),
                (alabama_cfb, 3, 18.0, "10-3", "SEC"),
                (duke_cfb, 4, -10.0, "0-12", "ACC"),
                (cfb_only, 5, 0.0, "5-7", "Ind"),
            ],
        )
        # CBB 2006 exists too — must NOT pair with CFB 2006!
        _add_season(
            con, cbb, 2006, is_final=1,
            members=[
                (duke_cbb, 1, 25.0, "32-4", "ACC"),
                (florida_cbb, 2, 20.0, "33-6", "SEC"),
            ],
        )
        _add_season(
            con, cbb, 2007, is_final=1,
            members=[
                (florida_cbb, 1, 26.0, "35-5", "SEC"),
                (ohio_st_cbb, 2, 22.0, "35-4", "Big Ten"),
                (duke_cbb, 3, 18.0, "22-11", "ACC"),
                (alabama_cbb, 4, -6.0, "12-19", "SEC"),
                (gonzaga_cbb, 5, 10.0, "23-11", "WCC"),
                (cbb_only, 6, 4.0, "28-7", "CAA"),
            ],
        )

        # 2025–26 (CFB 2025 final + CBB 2026 final): closed modern season
        _add_season(
            con, cfb, 2025, is_final=1,
            members=[
                (alabama_cfb, 1, 25.0, "12-2", "SEC"),
                (ohio_st_cfb, 2, 23.0, "11-2", "Big Ten"),
                (florida_cfb, 3, 12.0, "8-5", "SEC"),
                (duke_cfb, 4, 4.0, "6-7", "ACC"),
            ],
        )
        _add_season(
            con, cbb, 2026, is_final=1,
            members=[
                (duke_cbb, 1, 28.0, "31-5", "ACC"),
                (florida_cbb, 2, 22.0, "28-8", "SEC"),
                (ohio_st_cbb, 3, 10.0, "19-14", "Big Ten"),
                (alabama_cbb, 4, -2.0, "12-20", "SEC"),
            ],
        )

        # 2026–27 (CFB 2026 final=1, CBB 2027 final=0): provisional!
        _add_season(
            con, cfb, 2026, is_final=1,
            members=[
                (ohio_st_cfb, 1, 30.0, "14-0", "Big Ten"),
                (florida_cfb, 2, 16.0, "9-4", "SEC"),
                (alabama_cfb, 3, 14.0, "9-4", "SEC"),
                (duke_cfb, 4, 0.0, "5-7", "ACC"),
            ],
        )
        _add_season(
            con, cbb, 2027, is_final=0,
            members=[
                (ohio_st_cbb, 1, 30.0, "15-0", "Big Ten"),
                (duke_cbb, 2, 20.0, "13-2", "ACC"),
                (florida_cbb, 3, 10.0, "10-5", "SEC"),
                (alabama_cbb, 4, -10.0, "4-11", "SEC"),
            ],
        )

        inserted = build_double_index(con)
        assert inserted > 0
        return {
            "florida_cfb": florida_cfb,
            "florida_cbb": florida_cbb,
            "ucsb_cfb": ucsb_cfb,
            "ucsb_cbb": ucsb_cbb,
            "gonzaga_cfb": gonzaga_cfb,
            "gonzaga_cbb": gonzaga_cbb,
            "cfb_only": cfb_only,
            "cbb_only": cbb_only,
            "chicago_cfb": chicago_cfb,
            "chicago_st_cbb": chicago_st_cbb,
        }


class DoubleIndexTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db_path = self.root / "sportsrank.sqlite3"
        self.ids = _build_rich_fixture(self.db_path)
        self.con = sqlite3.connect(self.db_path)
        self.con.row_factory = sqlite3.Row

    def tearDown(self) -> None:
        self.con.close()
        self._tmp.cleanup()

    def test_academic_year_label_and_y_plus_1_pairing(self) -> None:
        self.assertEqual(academic_year_label(1999), "1999–00")
        self.assertEqual(academic_year_label(2006), "2006–07")
        self.assertEqual(academic_year_label(2026), "2026–27")

        # Florida 2006 CFB pairs with Florida 2007 CBB (rank 1, rating 26.0), NOT 2006 CBB (rank 2, rating 20.0).
        row = self.con.execute(
            "SELECT * FROM double_years WHERE school_slug='florida' AND academic_year=2006"
        ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["cfb_year"], 2006)
        self.assertEqual(row["cbb_year"], 2007)
        self.assertEqual(row["cfb_rank"], 1)
        self.assertEqual(row["cbb_rank"], 1)
        self.assertAlmostEqual(row["cbb_rating"], 26.0)
        # No row exists for academic_year=2005 (CFB 2005 is missing; CBB 2006 alone cannot pair).
        self.assertIsNone(
            self.con.execute("SELECT 1 FROM double_years WHERE academic_year=2005").fetchone()
        )

    def test_excludes_rows_when_either_sport_missing(self) -> None:
        slugs = {r[0] for r in self.con.execute("SELECT DISTINCT school_slug FROM double_years")}
        self.assertNotIn("carlisle", slugs)
        self.assertNotIn("vcu", slugs)
        self.assertNotIn("gonzaga", slugs)  # CFB 1940 + CBB 2007 do not overlap on Y/Y+1
        self.assertNotIn("chicago", slugs)
        self.assertNotIn("trinity-ct", slugs)

    def test_aliases_resolve_cleanly_without_false_merges(self) -> None:
        aliases = load_school_sport_aliases()
        self.assertEqual(len(aliases), 4)
        matches = match_cross_sport_programs(self.con)
        by_cfb_id = {m["cfb_program_id"]: m for m in matches}
        self.assertIn(self.ids["ucsb_cfb"], by_cfb_id)
        self.assertEqual(by_cfb_id[self.ids["ucsb_cfb"]]["cbb_program_id"], self.ids["ucsb_cbb"])
        self.assertEqual(by_cfb_id[self.ids["ucsb_cfb"]]["name"], "UC Santa Barbara")

        # All 4 aliases produce paired rows in 1971–72
        rows_1971 = {
            r["school_slug"]: r["name"]
            for r in self.con.execute("SELECT school_slug, name FROM double_years WHERE academic_year=1971")
        }
        self.assertEqual(
            rows_1971,
            {
                "uc-santa-barbara": "UC Santa Barbara",
                "ut-arlington": "UT Arlington",
                "saint-marys": "Saint Mary's",
                "washington-and-lee": "Washington & Lee",
            },
        )
        # Look-alike pairs must never merge
        self.assertNotIn(self.ids["chicago_cfb"], by_cfb_id)
        self.assertEqual(len({m["cbb_program_id"] for m in matches}), len(matches))

    def test_exact_z_score_recomputation_and_zero_std_handling(self) -> None:
        # Recompute CFB 2006 and CBB 2007 population z-scores from season_members directly.
        cfb_ratings = [
            float(r[0])
            for r in self.con.execute(
                "SELECT m.rating FROM season_members m JOIN seasons s USING(season_id) "
                "JOIN sports sp USING(sport_id) WHERE sp.slug='cfb' AND s.year=2006"
            )
        ]
        cbb_ratings = [
            float(r[0])
            for r in self.con.execute(
                "SELECT m.rating FROM season_members m JOIN seasons s USING(season_id) "
                "JOIN sports sp USING(sport_id) WHERE sp.slug='cbb' AND s.year=2007"
            )
        ]
        cfb_mean = sum(cfb_ratings) / len(cfb_ratings)
        cfb_std = math.sqrt(sum((x - cfb_mean) ** 2 for x in cfb_ratings) / len(cfb_ratings))
        cbb_mean = sum(cbb_ratings) / len(cbb_ratings)
        cbb_std = math.sqrt(sum((x - cbb_mean) ** 2 for x in cbb_ratings) / len(cbb_ratings))

        row = self.con.execute(
            "SELECT * FROM double_years WHERE school_slug='florida' AND academic_year=2006"
        ).fetchone()
        expected_cfb_z = (28.0 - cfb_mean) / cfb_std
        expected_cbb_z = (26.0 - cbb_mean) / cbb_std
        self.assertAlmostEqual(row["cfb_z"], expected_cfb_z, places=9)
        self.assertAlmostEqual(row["cbb_z"], expected_cbb_z, places=9)
        self.assertAlmostEqual(row["score"], (expected_cfb_z + expected_cbb_z) / 2.0, places=9)

        # Edge case: std == 0 (all ratings equal) and N == 1 must produce z = 0.0 cleanly.
        with closing(sqlite3.connect(":memory:")) as tiny:
            init_database(tiny)
            s_cfb = _add_sport(tiny, "cfb", 2020)
            s_cbb = _add_sport(tiny, "cbb", 2021)
            p_a1 = _add_program(tiny, s_cfb, "alpha", "Alpha")
            p_a2 = _add_program(tiny, s_cbb, "1", "Alpha")
            p_b1 = _add_program(tiny, s_cfb, "beta", "Beta")
            _add_season(tiny, s_cfb, 2020, is_final=1, members=[(p_a1, 1, 10.0, "5-5", "X"), (p_b1, 2, 10.0, "5-5", "X")])
            _add_season(tiny, s_cbb, 2021, is_final=1, members=[(p_a2, 1, 15.0, "20-10", "X")])
            self.assertEqual(build_double_index(tiny), 1)
            z_row = tiny.execute("SELECT cfb_z, cbb_z, score FROM double_years").fetchone()
            self.assertEqual(z_row, (0.0, 0.0, 0.0))

    def test_provisional_closed_flag_when_either_sport_is_open(self) -> None:
        # 2006–07 & 2025–26 are closed; 2026–27 has CBB is_final=0 -> closed=0
        self.assertEqual(
            {r[0] for r in self.con.execute("SELECT closed FROM double_years WHERE academic_year=2006")},
            {1},
        )
        self.assertEqual(
            {r[0] for r in self.con.execute("SELECT closed FROM double_years WHERE academic_year=2026")},
            {0},
        )
        # Flip CFB 2025 to open (0) while CBB 2026 stays final (1) -> also provisional (closed=0)
        self.con.execute(
            "UPDATE seasons SET is_final=0 WHERE year=2025 AND sport_id=(SELECT sport_id FROM sports WHERE slug='cfb')"
        )
        build_double_index(self.con)
        self.assertEqual(
            {r[0] for r in self.con.execute("SELECT closed FROM double_years WHERE academic_year=2025")},
            {0},
        )

    def test_sister_program_and_double_school_links(self) -> None:
        # Exact match with double_years
        self.assertEqual(
            sister_program_link(self.con, "cfb", self.ids["florida_cfb"]),
            ("/cbb/teams/87", "Florida basketball"),
        )
        self.assertEqual(
            sister_program_link(self.con, "cbb", self.ids["florida_cbb"]),
            ("/cfb/teams/florida", "Florida football"),
        )
        self.assertEqual(
            double_school_link(self.con, "cfb", self.ids["florida_cfb"]),
            ("/double?school=florida", "Florida in The Double"),
        )
        # Alias match
        self.assertEqual(
            sister_program_link(self.con, "cfb", self.ids["ucsb_cfb"]),
            ("/cbb/teams/311", "UC Santa Barbara basketball"),
        )
        self.assertEqual(
            sister_program_link(self.con, "cbb", self.ids["ucsb_cbb"]),
            ("/cfb/teams/california-santa-barbara", "UC Santa Barbara football"),
        )
        # Matched school with NO overlapping academic years still links to sister program, but not /double?school=
        self.assertEqual(
            sister_program_link(self.con, "cfb", self.ids["gonzaga_cfb"]),
            ("/cbb/teams/103", "Gonzaga basketball"),
        )
        self.assertIsNone(double_school_link(self.con, "cfb", self.ids["gonzaga_cfb"]))
        # Unmatched school returns None
        self.assertIsNone(sister_program_link(self.con, "cfb", self.ids["cfb_only"]))
        self.assertIsNone(sister_program_link(self.con, "cbb", self.ids["cbb_only"]))


class DoubleWebTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.assets = self.root / "assets"
        (self.assets / "cfb/assets").mkdir(parents=True)
        (self.assets / "cfb/assets/record-book.css").write_text("body{}", encoding="utf-8")
        self.db_path = self.root / "sportsrank.sqlite3"
        self.ids = _build_rich_fixture(self.db_path)
        self.app = create_app(self.db_path, self.assets)

    def tearDown(self) -> None:
        self.app.close()
        self._tmp.cleanup()

    def test_overview_views_filters_and_provisional_badge(self) -> None:
        code, _, body = _wsgi_call(self.app, "/double")
        self.assertEqual(code, 200)
        doc = html.fromstring(body.decode("utf-8"))
        self.assertEqual(doc.xpath("//h1/text()"), ["The Double"])
        self.assertEqual(doc.xpath("//head/link[@rel='canonical']/@href"), ["https://sportsrank.top/double"])
        self.assertTrue(doc.xpath("string(//head/meta[@name='description']/@content)"))
        self.assertEqual(doc.xpath("//header//a[@aria-current='page']/@href"), ["/double"])

        # Current year 2026–27 is marked provisional on overview
        current_text = doc.xpath("string(//section[@id='current-year'])")
        self.assertIn("2026–27", current_text)
        self.assertIn("Provisional", current_text)

        # Best doubles (closed=1) excludes provisional 2026–27 (Ohio State's provisional #1/#1 cannot appear there)
        best_text = doc.xpath("string(//section[@id='best-doubles'])")
        self.assertIn("Florida", best_text)
        self.assertIn("2006–07", best_text)
        self.assertNotIn("2026–27", best_text)

        # Dedicated views: best, worst, lean, year, era, school
        for query, expected_id, expected_text in (
            ("?view=best", "best-doubles", "Florida"),
            ("?view=worst", "worst-doubles", "Washington & Lee"),
            ("?view=lean", "career-football-schools", "Alabama"),
            ("?view=lean", "career-basketball-schools", "Duke"),
            ("?year=2026", "year-standings", "Provisional"),
            ("?year=2006", "year-standings", "Final"),
            ("?era=1970s", "best-doubles", "UC Santa Barbara"),
            ("?school=florida", "school-history", "Florida: career Double history"),
        ):
            with self.subTest(query=query):
                c, _, b = _wsgi_call(self.app, "/double" + query)
                self.assertEqual(c, 200)
                page = html.fromstring(b.decode("utf-8"))
                self.assertIn(expected_text, page.xpath(f"string(//section[@id='{expected_id}'])"))

        # Single-school career page includes inline SVG trend chart, minus signs, cross-sport links,
        # and explicit numeric data-sort-value attributes for Academic year and Status columns.
        _, _, school_body = _wsgi_call(self.app, "/double?school=alabama")
        school_text = school_body.decode("utf-8")
        school_doc = html.fromstring(school_text)
        self.assertTrue(school_doc.xpath("//figure[@class='rank-trend']//svg"))
        self.assertIn("/cfb/teams/alabama", school_doc.xpath("//section[@id='school-history']//a/@href"))
        self.assertIn("/cbb/teams/5", school_doc.xpath("//section[@id='school-history']//a/@href"))
        self.assertIn("−", school_text)  # typographic minus for negative CBB z-score
        self.assertEqual(
            school_doc.xpath("//section[@id='school-history']//tbody/tr/th/@data-sort-value"),
            ["2026", "2025", "2006"],
        )
        self.assertEqual(
            school_doc.xpath("//section[@id='school-history']//tbody/tr/td[1]/@data-sort-value"),
            ["0", "1", "1"],
        )

        # Best doubles table also exposes numeric data-sort-value on Academic year cells.
        _, _, best_body = _wsgi_call(self.app, "/double?view=best")
        best_doc = html.fromstring(best_body.decode("utf-8"))
        best_years = best_doc.xpath("//section[@id='best-doubles']//tbody/tr/td[2]/@data-sort-value")
        self.assertTrue(best_years)
        self.assertTrue(all(v.isascii() and v.isdigit() for v in best_years))

    def test_non_decimal_unicode_digit_year_does_not_raise(self) -> None:
        for raw_year in ("²", "⁴", "٢٠٠٦", "2006²"):
            with self.subTest(raw_year=raw_year):
                with closing(sqlite3.connect(self.db_path)) as con:
                    con.row_factory = sqlite3.Row
                    rendered = render_double(con, {"year": raw_year})
                self.assertIn("<h1>The Double</h1>", rendered)
        code, _, _ = _wsgi_call(self.app, "/double?year=%C2%B2")
        self.assertEqual(code, 200)

    def test_sister_links_render_on_cfb_and_cbb_team_and_season_pages(self) -> None:
        for path, expected_links in (
            ("/cfb/teams/florida", ["/cbb/teams/87", "/double?school=florida"]),
            ("/cfb/teams/florida/2006", ["/cbb/teams/87", "/double?school=florida"]),
            ("/cbb/teams/87", ["/cfb/teams/florida", "/double?school=florida"]),
            ("/cbb/teams/87/2007", ["/cfb/teams/florida", "/double?school=florida"]),
            ("/cfb/teams/california-santa-barbara", ["/cbb/teams/311", "/double?school=uc-santa-barbara"]),
            ("/cbb/teams/311", ["/cfb/teams/california-santa-barbara", "/double?school=uc-santa-barbara"]),
        ):
            with self.subTest(path=path):
                code, _, body = _wsgi_call(self.app, path)
                self.assertEqual(code, 200)
                doc = html.fromstring(body.decode("utf-8"))
                hrefs = set(doc.xpath("//nav[@aria-label='Related records']//a/@href"))
                for link in expected_links:
                    self.assertIn(link, hrefs)

    def test_xss_and_invalid_query_parameters(self) -> None:
        payload = '<script>alert("xss")</script>'
        code, _, body = _wsgi_call(
            self.app,
            "/double?school=%3Cscript%3Ealert(%22xss%22)%3C/script%3E&year=bad&era=%3Csvg%3E&view=%3Cimg%3E",
        )
        self.assertEqual(code, 200)
        text = body.decode("utf-8")
        self.assertNotIn(payload, text)
        self.assertNotIn("<svg>", text)
        self.assertNotIn("<img>", text)
        self.assertIn("&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;", text)

    def test_route_redirects_head_sitemap_and_changelog(self) -> None:
        code, headers, _ = _wsgi_call(self.app, "/double/")
        self.assertEqual(code, 301)
        self.assertEqual(headers["Location"], "/double")

        code, _, body = _wsgi_call(self.app, "/double", method="HEAD")
        self.assertEqual((code, body), (200, b""))

        code, _, xml_bytes = _wsgi_call(self.app, "/sitemap.xml")
        self.assertEqual(code, 200)
        ns = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
        locs = {el.text for el in ElementTree.fromstring(xml_bytes).findall(f"{ns}url/{ns}loc")}
        self.assertIn("https://sportsrank.top/double", locs)

        code, _, cl_body = _wsgi_call(self.app, "/changelog")
        self.assertEqual(code, 200)
        self.assertIn('href="/double"', cl_body.decode("utf-8"))

    def test_graceful_empty_state_and_missing_table(self) -> None:
        # Empty double_years table -> HTTP 200 friendly empty state
        with closing(sqlite3.connect(self.db_path)) as con, con:
            con.execute("DELETE FROM double_years")
        code, _, body = _wsgi_call(self.app, "/double")
        self.assertEqual(code, 200)
        doc = html.fromstring(body.decode("utf-8"))
        self.assertIn("No paired football and basketball seasons", doc.text_content())
        self.assertEqual(doc.xpath("//head/link[@rel='canonical']/@href"), ["https://sportsrank.top/double"])
        self.assertTrue(doc.xpath("string(//head/meta[@name='description']/@content)"))

        # Missing double_years table altogether (legacy v16 database) -> HTTP 200 + graceful sister_program_link
        with closing(sqlite3.connect(":memory:")) as legacy:
            legacy.row_factory = sqlite3.Row
            init_database(legacy)
            legacy.execute("DROP TABLE double_years")
            cfb = _add_sport(legacy, "cfb", 2026)
            cbb = _add_sport(legacy, "cbb", 2027)
            p_cfb = _add_program(legacy, cfb, "florida", "Florida")
            _add_program(legacy, cbb, "87", "Florida")
            html_out = render_double(legacy, {})
            self.assertIn("No paired football and basketball seasons", html_out)
            self.assertEqual(sister_program_link(legacy, "cfb", p_cfb), ("/cbb/teams/87", "Florida basketball"))
            self.assertIsNone(double_school_link(legacy, "cfb", p_cfb))

        # Single-sport database omits /double from sitemap
        with closing(sqlite3.connect(":memory:")) as single:
            single.row_factory = sqlite3.Row
            init_database(single)
            _add_sport(single, "cfb", 2026)
            xml_bytes = sitemap_xml(single)
            self.assertNotIn(b"/double", xml_bytes)


if __name__ == "__main__":
    unittest.main()
