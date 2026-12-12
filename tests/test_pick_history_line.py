"""Game cards state how often CORS favorites with a similar spread have won, as the explorer counts it."""
from contextlib import closing
from decimal import Decimal
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest

from lxml import html

from tests.test_web_site import _build_fixture_site, _wsgi_call
from web.app import create_app
from web.export_db import export_database
from web.render_eval import render_eval
from web.render_excitement import pick_history_html
from web.schema import init_database

ROOT = Path(__file__).resolve().parents[1]

# (slug, year, bucket, stage, venue, band, games, pick_ems, decisions, correct)
TOTALS = [
    ("cfb", 2025, "0-3", "early", "home", 3, 10, 0, 9, 5),
    ("cfb", 2026, "0-3", "late", "neutral", -1, 3, 2, 0, 0),
    # Two tied games: counted in games but not decisions, so not in the sentence.
    ("cfb", 2025, "3-7", "mid", "away", 4, 22, 0, 20, 13),
    ("cfb", 2026, "3-7", "postseason", "home", 5, 7, 0, 7, 4),
    ("cfb", 2025, "7-14", "early", "home", 6, 1200, 0, 1200, 901),
    ("cfb", 2026, "14-21", "late", "home", 9, 40, 0, 40, 38),
    ("cfb", 2025, "21-28", "mid", "neutral", 9, 24, 0, 24, 21),
    ("cfb", 2026, "28-35", "mid", "away", 9, 16, 0, 16, 15),
    ("cfb", 2025, "35+", "late", "home", 9, 17, 0, 17, 17),
    ("cbb", 2027, "0-2", "early", "pick_em", -1, 4, 4, 0, 0),
    ("cbb", 2027, "0-2", "early", "away", 0, 10, 0, 10, 6),
    ("cbb", 2027, "2-5", "mid", "home", 3, 11, 0, 11, 7),
    ("cbb", 2027, "5-10", "mid", "away", 5, 16, 0, 16, 12),
    ("cbb", 2027, "10-15", "early", "neutral", 7, 8, 0, 8, 7),
    ("cbb", 2027, "15-20", "mid", "home", 8, 10, 0, 10, 9),
    ("cbb", 2027, "20-25", "late", "away", 9, 20, 0, 20, 19),
    ("cbb", 2027, "25+", "early", "neutral", 9, 2, 0, 2, 2),
]

# Expected (percentage, correct, decisions) per sport and bucket, from TOTALS by hand.
EXPECTED = {
    ("cfb", "0-3"): ("55.6%", "5", "9"),
    ("cfb", "3-7"): ("63.0%", "17", "27"),
    ("cfb", "7-14"): ("75.1%", "901", "1,200"),
    ("cfb", "14-21"): ("95.0%", "38", "40"),
    ("cfb", "21-28"): ("87.5%", "21", "24"),
    ("cfb", "28-35"): ("93.8%", "15", "16"),
    ("cfb", "35+"): ("100.0%", "17", "17"),
    ("cbb", "0-2"): ("60.0%", "6", "10"),
    ("cbb", "2-5"): ("63.6%", "7", "11"),
    ("cbb", "5-10"): ("75.0%", "12", "16"),
    ("cbb", "10-15"): ("87.5%", "7", "8"),
    ("cbb", "15-20"): ("90.0%", "9", "10"),
    ("cbb", "20-25"): ("95.0%", "19", "20"),
    ("cbb", "25+"): ("100.0%", "2", "2"),
}
PHRASES = {
    "0-3": "by under 3 points", "3-7": "by 3 to under 7 points",
    "7-14": "by 7 to under 14 points", "14-21": "by 14 to under 21 points",
    "21-28": "by 21 to under 28 points", "28-35": "by 28 to under 35 points",
    "35+": "by 35 points or more", "0-2": "by under 2 points", "2-5": "by 2 to under 5 points",
    "5-10": "by 5 to under 10 points", "10-15": "by 10 to under 15 points",
    "15-20": "by 15 to under 20 points", "20-25": "by 20 to under 25 points",
    "25+": "by 25 points or more",
}
SPORTS = {"cfb": "college football", "cbb": "men’s basketball"}

# Home margins and the bucket each falls in (None: no line).
CFB_MARGINS = {"0": None, "0.01": "0-3", "-2.99": "0-3", "3": "3-7", "-3.00": "3-7", "6.99": "3-7",
               "7": "7-14", "-7.00": "7-14", "13.99": "7-14", "14": "14-21", "-14.00": "14-21",
               "20.99": "14-21", "-21": "21-28", "27.99": "21-28", "28": "28-35", "-34.99": "28-35",
               "35": "35+", "-55.5": "35+"}
CBB_MARGINS = {"0.00": None, "-0.01": "0-2", "1.99": "0-2", "-2": "2-5", "4.99": "2-5",
               "5": "5-10", "-9.99": "5-10", "10": "10-15", "-14": "10-15", "14.99": "10-15",
               "-15": "15-20", "19.99": "15-20", "-20": "20-25", "24.99": "20-25", "25": "25+",
               "-36.3": "25+"}


def _slug(margin):
    return "m" + margin.replace("-", "n").replace(".", "-")


class PickHistoryLineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        root = Path(tmp.name)
        _build_fixture_site(root / "website")
        db_path = root / "sportsrank.sqlite3"
        export_database(root / "website", db_path, release_id="pick-history")
        cls.dynamic, cls.archived = {}, {}
        with closing(sqlite3.connect(db_path)) as db, db:
            sports = dict(db.execute("SELECT slug,sport_id FROM sports"))
            seasons = {(slug, year): sid for slug, year, sid in db.execute(
                "SELECT s.slug,sn.year,sn.season_id FROM seasons sn JOIN sports s USING(sport_id)")}
            db.execute("DELETE FROM eval_group_totals")
            for slug, year, bucket, stage, venue, band, games, pick_ems, decisions, correct in TOTALS:
                db.execute("INSERT INTO eval_group_totals VALUES (?,?,?,?,?,?,?,?,?,?,?,0,0,0,0,0,0,0,0,0)",
                           (sports[slug], year, bucket, stage, venue, band, games, pick_ems, decisions, correct,
                            0.6 * decisions))
            archive_id = 900
            for slug, year, week, margins in (("cfb", 2026, 3, CFB_MARGINS), ("cbb", 2027, 4, CBB_MARGINS)):
                for margin in margins:
                    archive_id += 1
                    db.execute("INSERT INTO games(archive_game_id,season_id,week,home_school,away_school,"
                               "home_handicap,home_handicap_num) VALUES (?,?,?,?,?,?,?)",
                               (archive_id, seasons[slug, year], week, "Home U", "Away U",
                                str(-Decimal(margin)), -float(margin)))
                    cls.dynamic[slug, margin] = f"/{slug}/picks/{year}/game-{archive_id}"
                    path = (f"/cfb/picks/2026/week-{week}/{_slug(margin)}" if slug == "cfb"
                            else f"/cbb/picks/2026-11-29/{_slug(margin)}")
                    db.execute("INSERT INTO picks(canonical_path,sport_id,edition,date_label,source_path,"
                               "home_school,home_rank,home_record,home_mark,away_school,away_rank,away_record,"
                               "away_mark,neutral_site,home_margin,win_chance,play_label) "
                               "VALUES (?,?,'e','Week 3','/cfb/2026/w3/spreads','Home U','','1-0','',"
                               "'Away U','','0-1','',0,?,'60%','')", (path, sports[slug], margin))
                    cls.archived[slug, margin] = path
        cls.app = create_app(db_path, root / "website")
        cls.addClassCleanup(cls.app.close)

    def get(self, path):
        code, _, body = _wsgi_call(self.app, path)
        self.assertEqual(code, 200, path)
        return html.fromstring(body.decode("utf-8"))

    def history(self, path):
        page = self.get(path)
        return page, page.xpath('//p[@class="pick-history"]')

    def explorer_accuracy(self, href):
        page = self.get(href)
        scorecard = {d.findtext("dt"): d.findtext("dd") for d in page.xpath('//section[@id="scorecard"]//dl/div')}
        return scorecard["Straight-up accuracy"]

    def cards(self):
        for kind, paths in (("dynamic", self.dynamic), ("archived", self.archived)):
            for (slug, margin), path in paths.items():
                bucket = (CFB_MARGINS if slug == "cfb" else CBB_MARGINS)[margin]
                yield kind, slug, margin, bucket, path

    def test_counts_wording_and_buckets_on_both_card_kinds(self):
        for kind, slug, margin, bucket, path in self.cards():
            with self.subTest(kind=kind, sport=slug, margin=margin):
                _, lines = self.history(path)
                if bucket is None:
                    self.assertEqual(lines, [])
                    continue
                pct, correct, decisions = EXPECTED[slug, bucket]
                line, = lines
                self.assertEqual(line.text_content(),
                                 f"Across the full archive, CORS favorites {PHRASES[bucket]} have won {pct} "
                                 f"of decided games in {SPORTS[slug]} ({correct} of {decisions}).")
                self.assertEqual(line.find("a").get("href"),
                                 f"/{slug}/performance/explore?bucket={bucket.replace('+', '%2B')}")

    def test_figures_equal_the_unfiltered_explorer_for_the_linked_bucket(self):
        seen = set()
        for kind, slug, margin, bucket, path in self.cards():
            if bucket is None:
                continue
            with self.subTest(kind=kind, sport=slug, margin=margin):
                line, = self.history(path)[1]
                href = line.find("a").get("href")
                pct, decisions = re.search(r"([0-9.]+%) .*\([0-9,]+ of ([0-9,]+)\)", line.text_content()).groups()
                self.assertEqual(self.explorer_accuracy(href), f"{pct} ({decisions} decisions)")
                seen.add((slug, bucket))
        self.assertEqual(seen, set(EXPECTED))

    def test_card_capture_elements_and_metadata_are_unchanged(self):
        for kind, slug, margin, bucket, path in self.cards():
            if bucket is None:
                continue
            with self.subTest(kind=kind, sport=slug, margin=margin):
                page, (line,) = self.history(path)
                # spread-card.js reads the first .edition, .pick strong and .game-details.
                def having(name):
                    return f'//*[contains(concat(" ",@class," ")," {name} ")]'
                self.assertEqual(len(page.xpath(having("edition"))), 1)
                self.assertEqual(len(page.xpath(having("pick") + "//strong")), 1)
                self.assertEqual(len(page.xpath(having("game-details"))), 1)
                self.assertEqual(line.getprevious().get("class"), "pick")
                self.assertFalse(line.xpath(".//strong"))
                head = html.tostring(page.find("head"), encoding="unicode")
                self.assertNotIn("CORS favorites", head)

    def test_helper_omits_pick_ems_missing_lines_and_empty_buckets(self):
        with closing(sqlite3.connect(":memory:")) as con:
            init_database(con)
            con.execute("INSERT INTO sports VALUES (7,'cfb','CFB','',2024,'','')")
            for margin in (Decimal("0"), Decimal("-0.00"), Decimal("NaN"), Decimal("Infinity"), Decimal("5")):
                self.assertEqual(pick_history_html(con, "cfb", margin), "", margin)
            con.execute("INSERT INTO seasons(sport_id,year,label,is_final,latest_checkpoint) "
                        "VALUES (7,2024,'2024',1,'FINAL')")
            con.execute("INSERT INTO eval_group_totals VALUES "
                        "(7,2024,'0-3','early','pick_em',-1,4,4,0,0,0,0,0,0,0,0,0,0,0,0)")
            self.assertEqual(pick_history_html(con, "cfb", Decimal("1.5")), "")

    def test_each_database_reports_its_own_totals(self):
        lines = []
        for correct in (3, 8):
            with closing(sqlite3.connect(":memory:")) as con:
                init_database(con)
                con.execute("INSERT INTO sports VALUES (7,'cfb','CFB','',2024,'','')")
                con.execute("INSERT INTO seasons(sport_id,year,label,is_final,latest_checkpoint) "
                            "VALUES (7,2024,'2024',1,'FINAL')")
                con.execute("INSERT INTO eval_group_totals VALUES "
                            "(7,2024,'3-7','early','home',4,10,0,10,?,6,0,0,0,0,0,0,0,0,0)", (correct,))
                lines.append(html.fromstring(pick_history_html(con, "cfb", Decimal("-4"))).text_content())
        self.assertIn("30.0% of decided games in college football (3 of 10)", lines[0])
        self.assertIn("80.0% of decided games in college football (8 of 10)", lines[1])

    def test_older_release_never_labels_a_pooled_figure_as_a_finer_range(self):
        with closing(sqlite3.connect(":memory:")) as con:
            con.row_factory = sqlite3.Row
            init_database(con)
            con.execute("INSERT INTO meta VALUES ('schema_version','sportsrank-web-db/v9')")
            con.execute("INSERT INTO sports VALUES (7,'cbb','CBB','',2024,'','')")
            con.execute("INSERT INTO seasons(sport_id,year,label,is_final,latest_checkpoint) "
                        "VALUES (7,2024,'2024',1,'FINAL')")
            con.execute("INSERT INTO eval_group_totals VALUES "
                        "(7,2024,'14+','early','home',8,10,0,10,9,9,0,0,0,0,0,0,0,0,0)")
            card = pick_history_html(con, "cbb", Decimal("-21.5"))
            self.assertIn("by 14 points or more have won 90.0%", card)
            self.assertIn("bucket=14%2B", card)
            doc = html.fromstring(render_eval(con, "cbb", {"bucket": "14+"}))
            self.assertEqual(doc.xpath('//select[@name="bucket"]/option/@value'),
                             ["all", "0-3", "3-7", "7-14", "14+"])
            self.assertIn("90.0% (10 decisions)", doc.text_content())

    def test_mirrored_stylesheets_add_the_rule(self):
        mirrored = (ROOT / "website/cfb/assets/spread-card.css").read_bytes()
        self.assertEqual(mirrored, (ROOT / "cfb/assets/spread-card.css").read_bytes())
        self.assertIn(b".spread-page .pick-history {", mirrored)


if __name__ == "__main__":
    unittest.main()
