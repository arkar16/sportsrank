"""Tests for the two-sport front page at / and stylesheet integrity."""

from __future__ import annotations

from pathlib import Path
import re
import sqlite3
import unittest

from lxml import html

from web.render import render_home
from web.schema import init_database

ROOT = Path(__file__).resolve().parents[1]


def _make_db() -> sqlite3.Connection:
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    init_database(con)
    return con


def _add_sport(con: sqlite3.Connection, slug: str, year: int, updated_at: str) -> tuple[int, int]:
    if slug == "cfb":
        name, classification, label = "College football", "FBS", str(year)
    else:
        name, classification, label = "Men’s college basketball", "Division I", f"{year - 1}–{str(year)[-2:]}"
    sport_id = con.execute(
        "INSERT INTO sports(slug, name, classification, current_season, updated_at, model_version) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (slug, name, classification, year, updated_at, "cors-v1"),
    ).lastrowid
    season_id = _add_season(con, int(sport_id), year, label, updated_at)
    return int(sport_id), season_id


def _add_season(
    con: sqlite3.Connection,
    sport_id: int,
    year: int,
    label: str,
    updated_at: str,
    *,
    is_final: int = 0,
) -> int:
    return int(con.execute(
        "INSERT INTO seasons(sport_id, year, label, is_ranked, is_final, updated_at, latest_checkpoint, model_version) "
        "VALUES (?, ?, ?, 1, ?, ?, '', 'cors-v1')",
        (sport_id, year, label, is_final, updated_at),
    ).lastrowid)


def _add_checkpoint(
    con: sqlite3.Connection,
    sport_id: int,
    season_id: int,
    code: str,
    label: str,
    sort_order: int,
    rows: list[tuple[str, int, str, str]],
    *,
    cutoff_utc: str = "",
    updated_at: str = "",
) -> int:
    cp_id = con.execute(
        "INSERT INTO checkpoints(season_id, code, label, sort_order, cutoff_utc, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (season_id, code, label, sort_order, cutoff_utc, updated_at),
    ).lastrowid
    con.execute("UPDATE seasons SET latest_checkpoint = ? WHERE season_id = ?", (code, season_id))
    for school, rank, rating, record in rows:
        slug = re.sub(r"[^a-z0-9]+", "-", school.lower()).strip("-") or "team"
        con.execute(
            "INSERT OR IGNORE INTO programs(sport_id, slug, canonical_name) VALUES (?, ?, ?)",
            (sport_id, slug, school),
        )
        (program_id,) = con.execute(
            "SELECT program_id FROM programs WHERE sport_id = ? AND canonical_name = ?",
            (sport_id, school),
        ).fetchone()
        # Plant a bogus rating_num to verify movement and display use exact Decimal text.
        con.execute(
            "INSERT INTO rankings(checkpoint_id, program_id, rank, rating, rating_num, record_text, conference) "
            "VALUES (?, ?, ?, ?, 999.0, ?, 'Conf')",
            (cp_id, program_id, rank, rating, record),
        )
    return int(cp_id)


class StylesheetIntegrityTests(unittest.TestCase):
    def test_shipped_css_braces_are_balanced_mirrored_and_brackets_not_trapped(self):
        css_files = sorted((ROOT / "website").rglob("*.css")) + sorted((ROOT / "cfb" / "assets").rglob("*.css"))
        self.assertTrue(css_files)
        for css_path in css_files:
            with self.subTest(path=css_path.relative_to(ROOT).as_posix()):
                stripped = re.sub(r"/\*.*?\*/", "", css_path.read_text(encoding="utf-8"), flags=re.S)
                depth = 0
                for line in stripped.splitlines():
                    depth += line.count("{") - line.count("}")
                    self.assertGreaterEqual(depth, 0, f"Extra closing brace in {css_path}")
                self.assertEqual(depth, 0, f"Unclosed brace in {css_path}")

        website_css = (ROOT / "website" / "cfb" / "assets" / "record-book.css").read_text(encoding="utf-8")
        mirror_css = (ROOT / "cfb" / "assets" / "record-book.css").read_text(encoding="utf-8")
        self.assertEqual(website_css, mirror_css)
        self.assertIn(".bracket-field", website_css)
        # Confirm .bracket-field starts at top-level depth 0, not inside @media (max-width: 650px).
        prefix = re.sub(r"/\*.*?\*/", "", website_css.split(".bracket-field", 1)[0], flags=re.S)
        self.assertEqual(prefix.count("{") - prefix.count("}"), 0)


class FrontPageTests(unittest.TestCase):
    def setUp(self):
        self.con = _make_db()
        self.addCleanup(self.con.close)

    def test_two_column_top_25_plus_next_5_and_record_normalization(self):
        cfb_id, cfb_season = _add_sport(self.con, "cfb", 2026, "2026-11-30T13:00:00Z")
        cbb_id, cbb_season = _add_sport(self.con, "cbb", 2027, "2026-11-29T18:00:00Z")

        cfb_rows = [(f"Football {i:02d}", i, f"{30 - i * 0.5:.2f}", f"{12 - (i % 5)}-{i % 5}") for i in range(1, 36)]
        # Duplicate rank 30 to test alphabetical tie-break inside LIMIT 30.
        cfb_rows[29] = ("Zebra U", 30, "15.00", "7-5")
        cfb_rows[30] = ("Aardvark U", 30, "15.00", "7-5")
        cbb_rows = [(f"Hoops {i:02d}", i, f"{25 - i * 0.4:.2f}", f"{8 - (i % 4)}–{i % 4}") for i in range(1, 36)]

        _add_checkpoint(self.con, cfb_id, cfb_season, "W13", "Week 13", 13, cfb_rows)
        _add_checkpoint(self.con, cbb_id, cbb_season, "W4", "Week 4", 4, cbb_rows, cutoff_utc="2026-11-29T18:00:00Z")

        doc = html.fromstring(render_home(self.con))
        sections = doc.xpath("//div[@class='front-columns']/section")
        self.assertEqual([s.get("id") for s in sections], ["front-cfb", "front-cbb"])

        for section, slug in zip(sections, ("cfb", "cbb")):
            tbody_rows = section.xpath(".//table[@class='front-rankings']/tbody/tr")
            self.assertEqual(len(tbody_rows), 31)  # 25 + Next 5 cut row + 5
            self.assertEqual(tbody_rows[25].get("class"), "front-cut")
            self.assertEqual(tbody_rows[25].text_content().strip(), "Next 5")
            team_rows = [r for r in tbody_rows if r.get("class") != "front-cut"]
            self.assertEqual(len(team_rows), 30)
            if slug == "cfb":
                # Football records normalized to en-dash and rank-30 tie broken alphabetically.
                self.assertIn("–", team_rows[0].xpath("string(td[4])"))
                self.assertNotIn("-", team_rows[0].xpath("string(td[4])"))
                self.assertEqual(team_rows[29].xpath("string(th[1])").strip(), "Aardvark U")
                self.assertIn("Full FBS rankings (35 teams)", section.xpath("string(p[@class='front-links'])"))
            else:
                self.assertIn("Full Division I rankings (35 teams)", section.xpath("string(p[@class='front-links'])"))
                self.assertIn("/cbb/bubble", section.xpath("p[@class='front-links']/a/@href"))

        # Search box and jump links match column order.
        form, = doc.xpath("//form[@action='/search' and @method='get']")
        self.assertTrue(form.xpath(".//input[@name='q']"))
        self.assertEqual(doc.xpath("//nav[@class='front-jump']/a/@href"), ["#front-cfb", "#front-cbb"])

    def test_movers_use_top_50_pool_decimal_deltas_and_tie_breakers(self):
        cfb_id, cfb_season = _add_sport(self.con, "cfb", 2026, "2026-11-30T13:00:00Z")
        cbb_id, cbb_season = _add_sport(self.con, "cbb", 2027, "2026-11-29T18:00:00Z")

        cfb_w12 = [
            ("Georgia", 1, "28.00", "11-0"),
            ("Ohio State", 2, "25.00", "10-1"),
            ("Texas", 3, "24.00", "10-1"),
            ("TCU", 10, "18.00", "9-2"),
            ("Boston College", 24, "12.00", "7-4"),
            ("California", 25, "11.50", "7-4"),
            ("Dropped Out", 48, "8.00", "6-5"),
            ("Louisville", 49, "7.00", "6-5"),
            ("Deep Noise", 120, "-10.00", "2-9"),
            ("Deep Faller", 121, "-11.00", "2-9"),
        ]
        cfb_w13 = [
            ("Georgia", 1, "25.30", "11-1"),
            ("Ohio State", 2, "25.00", "11-1"),
            ("Texas", 3, "22.50", "10-2"),
            ("TCU", 7, "21.00", "10-2"),
            ("Boston College", 20, "14.26", "8-4"),
            ("Louisville", 22, "11.44", "7-5"),
            ("California", 23, "13.76", "8-4"),
            ("Dropped Out", 60, "4.90", "6-6"),
            ("Deep Noise", 80, "-1.00", "3-9"),
            ("Deep Faller", 130, "-20.00", "2-10"),
        ]
        _add_checkpoint(self.con, cfb_id, cfb_season, "W12", "Week 12", 12, cfb_w12)
        _add_checkpoint(self.con, cfb_id, cfb_season, "W13", "Week 13", 13, cfb_w13)

        # Basketball W4 -> LIVE: baseline note should include Week 4 date.
        _add_checkpoint(
            self.con, cbb_id, cbb_season, "W4", "Week 4", 4,
            [("Duke", 1, "20.00", "5–0"), ("Kansas", 2, "19.00", "4–1")],
            cutoff_utc="2026-11-23T12:00:00Z",
        )
        _add_checkpoint(
            self.con, cbb_id, cbb_season, "LIVE", "Live", 9990,
            [("Duke", 1, "21.25", "6–0"), ("Kansas", 2, "18.10", "4–2")],
            cutoff_utc="2026-11-29T18:00:00Z",
        )

        doc = html.fromstring(render_home(self.con))
        cfb_section, = doc.xpath("//section[@id='front-cfb']")
        riser_items = cfb_section.xpath(".//div[@class='front-mover-group'][1]//li")
        faller_items = cfb_section.xpath(".//div[@class='front-mover-group'][2]//li")

        self.assertEqual(
            [(li.xpath("string(.//span[@class='front-mover-rank num'])").strip(),
              li.xpath("string(.//span[@class='front-mover-team'])").strip(),
              li.xpath("string(.//span[contains(@class,'front-mover-delta')])").strip())
             for li in riser_items],
            [("#22 (+27)", "Louisville", "+4.44"), ("#7 (+3)", "TCU", "+3.00"), ("#20 (+4)", "Boston College", "+2.26")],
        )
        self.assertEqual(
            [(li.xpath("string(.//span[@class='front-mover-rank num'])").strip(),
              li.xpath("string(.//span[@class='front-mover-team'])").strip(),
              li.xpath("string(.//span[contains(@class,'front-mover-delta')])").strip())
             for li in faller_items],
            [("#60 (-12)", "Dropped Out", "-3.10"), ("#1", "Georgia", "-2.70"), ("#3", "Texas", "-1.50")],
        )
        # Biggest movers appears above the Top 25 + Next 5 rankings table.
        children = [el.get("class") for el in cfb_section if el.tag == "div"]
        self.assertEqual(children[:2], ["front-movers", "table-scroll"])
        movers_box, = cfb_section.xpath(".//div[@class='front-movers']")
        self.assertNotIn("Deep Noise", movers_box.text_content())
        self.assertNotIn("Deep Faller", movers_box.text_content())

        cbb_section, = doc.xpath("//section[@id='front-cbb']")
        self.assertIn("vs Week 4 (Nov 23, 2026)", cbb_section.xpath("string(.//p[@class='front-movers-note'])"))

    def test_sport_order_follows_active_season_across_final_preseason_w0_and_live(self):
        cases = [
            ("FINAL", "W10", ["front-cbb", "front-cfb"]),
            ("FINAL", "LIVE", ["front-cbb", "front-cfb"]),
            ("PRESEASON", "LIVE", ["front-cbb", "front-cfb"]),
            ("FINAL", "W0", ["front-cfb", "front-cbb"]),
            ("PRESEASON", "W0", ["front-cfb", "front-cbb"]),
            ("W13", "LIVE", ["front-cfb", "front-cbb"]),
        ]
        for cfb_code, cbb_code, expected in cases:
            with self.subTest(cfb=cfb_code, cbb=cbb_code):
                con = _make_db()
                try:
                    cfb_id, cfb_season = _add_sport(con, "cfb", 2026, "2027-01-25T13:00:00Z")
                    cbb_id, cbb_season = _add_sport(con, "cbb", 2027, "2027-02-01T18:00:00Z")
                    if cfb_code == "FINAL":
                        _add_checkpoint(con, cfb_id, cfb_season, "PRESEASON", "Preseason", 0, [("Alabama", 1, "20.00", "0-0")])
                    _add_checkpoint(con, cfb_id, cfb_season, cfb_code, cfb_code.title(), 9999 if cfb_code == "FINAL" else 13,
                                    [("Alabama", 1, "24.50", "14-1")])
                    _add_checkpoint(con, cbb_id, cbb_season, cbb_code, cbb_code.title(), 9990 if cbb_code == "LIVE" else 10,
                                    [("Duke", 1, "22.00", "18–2")], cutoff_utc="2027-02-01T18:00:00Z")
                    doc = html.fromstring(render_home(con))
                    self.assertEqual(doc.xpath("//div[@class='front-columns']/section/@id"), expected)
                    self.assertEqual(doc.xpath("//nav[@class='front-jump']/a/@href"), [f"#{sid}" for sid in expected])
                    if cfb_code == "FINAL":
                        cfb_note = doc.xpath("string(//section[@id='front-cfb']//p[@class='front-movers-note'])")
                        self.assertIn("Since Preseason", cfb_note)
                finally:
                    con.close()

    def test_preseason_movers_compare_exact_text_ratings_against_prior_final_season(self):
        cfb_id, cfb_2026 = _add_sport(self.con, "cfb", 2026, "2026-08-20T13:00:00Z")
        cfb_2025 = _add_season(self.con, cfb_id, 2025, "2025", "2026-01-25T13:00:00Z", is_final=1)
        _add_checkpoint(self.con, cfb_id, cfb_2025, "FINAL", "Final", 9999,
                        [("Texas", 3, "18.755", "12-2"), ("Oregon", 1, "21.755", "13-1")])
        _add_checkpoint(self.con, cfb_id, cfb_2026, "PRESEASON", "Preseason", 0,
                        [("Texas", 1, "22.005", "0-0"), ("Oregon", 2, "20.005", "0-0")])

        cbb_id, cbb_season = _add_sport(self.con, "cbb", 2027, "2026-10-20T18:00:00Z")
        _add_checkpoint(self.con, cbb_id, cbb_season, "W0", "Preseason", 0, [("Duke", 1, "21.00", "0–0")])

        doc = html.fromstring(render_home(self.con))
        cfb_section, = doc.xpath("//section[@id='front-cfb']")
        self.assertIn("vs 2025 Final", cfb_section.xpath("string(.//p[@class='front-movers-note'])"))
        riser = cfb_section.xpath(".//div[@class='front-mover-group'][1]//li")[0]
        faller = cfb_section.xpath(".//div[@class='front-mover-group'][2]//li")[0]
        self.assertEqual(riser.xpath("string(.//span[contains(@class,'front-mover-delta')])").strip(), "+3.25")
        self.assertEqual(riser.xpath("string(.//span[@class='front-mover-rank num'])").strip(), "#1 (+2)")
        self.assertEqual(faller.xpath("string(.//span[contains(@class,'front-mover-delta')])").strip(), "-1.75")
        self.assertEqual(faller.xpath("string(.//span[@class='front-mover-rank num'])").strip(), "#2 (-1)")
        # CBB has no prior final season -> movers section omitted cleanly.
        self.assertFalse(doc.xpath("//section[@id='front-cbb']//div[@class='front-movers']"))

    def test_hostile_team_and_season_labels_are_escaped(self):
        cfb_id, cfb_season = _add_sport(self.con, "cfb", 2026, "2026-11-30T13:00:00Z")
        cbb_id, cbb_season = _add_sport(self.con, "cbb", 2027, "2026-11-29T18:00:00Z")
        self.con.execute("UPDATE seasons SET label = ? WHERE season_id = ?", ('2026 <script>alert(1)</script>', cfb_season))
        _add_checkpoint(self.con, cfb_id, cfb_season, "W1", "Week 1", 1, [("Texas A&M <b>State</b>", 1, "20.00", "1-0")])
        _add_checkpoint(self.con, cbb_id, cbb_season, "W1", "Week 1", 1, [("St. John's", 1, "19.00", "1–0")])

        markup = render_home(self.con)
        self.assertNotIn("<script>alert(1)</script>", markup)
        self.assertNotIn("<b>State</b>", markup)
        self.assertIn("Texas A&amp;M &lt;b&gt;State&lt;/b&gt;", markup)

    def test_masthead_uses_per_sport_dropdowns_with_active_highlighting(self):
        cfb_id, cfb_season = _add_sport(self.con, "cfb", 2026, "2026-11-30T13:00:00Z")
        cbb_id, cbb_season = _add_sport(self.con, "cbb", 2027, "2026-11-29T18:00:00Z")
        _add_checkpoint(self.con, cfb_id, cfb_season, "W13", "Week 13", 13, [("Georgia", 1, "29.00", "11-1")])
        _add_checkpoint(self.con, cbb_id, cbb_season, "W4", "Week 4", 4, [("Duke", 1, "24.00", "7–1")])

        from web.render import render_masthead
        # The two sport menus stay inactive on shared pages.
        root_nav = html.fromstring(render_masthead(self.con, sport_slug="cfb", active=""))
        menus = root_nav.xpath("//nav/details[@class='nav-menu']")
        self.assertEqual([m.xpath("string(summary)") for m in menus], ["College football", "College basketball"])
        self.assertTrue(all(m.get("name") == "site-nav" for m in menus))
        self.assertEqual(root_nav.xpath("//nav/a/@href"), ["/double", "/watch", "/search", "/changelog", "/about", "/methodology"])
        self.assertFalse(root_nav.xpath("//summary[contains(@class,'is-active')]"))
        self.assertIn("/cfb/movers", menus[0].xpath(".//a/@href"))
        self.assertIn("/cfb/remaining", menus[0].xpath(".//a/@href"))
        self.assertIn("/cbb/bubble", menus[1].xpath(".//a/@href"))
        self.assertIn("/cbb/movers", menus[1].xpath(".//a/@href"))
        self.assertIn("/cbb/remaining", menus[1].xpath(".//a/@href"))

        # Active CBB movers page highlights College basketball trigger + /cbb/movers link.
        cbb_nav = html.fromstring(render_masthead(self.con, sport_slug="cbb", active="movers"))
        self.assertEqual(cbb_nav.xpath("//summary[contains(@class,'is-active')]/text()"), ["College basketball"])
        self.assertEqual(cbb_nav.xpath("//a[@aria-current='page']/@href"), ["/cbb/movers"])

    def test_single_sport_cbb_only_falls_back_to_sport_home(self):
        cbb_id, cbb_season = _add_sport(self.con, "cbb", 2027, "2026-11-29T18:00:00Z")
        _add_checkpoint(self.con, cbb_id, cbb_season, "W4", "Week 4", 4, [("Duke", 1, "22.00", "6–0")])
        doc = html.fromstring(render_home(self.con))
        self.assertFalse(doc.xpath("//div[@class='front-columns']"))
        self.assertTrue(doc.xpath("//table[@class='home-rankings']"))


if __name__ == "__main__":
    unittest.main()
