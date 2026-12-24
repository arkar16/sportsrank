"""The Chaos Index: weekly scores, pregame ranks, its pages and its notes on other pages."""

from contextlib import closing
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import unittest
from xml.etree import ElementTree

from lxml import html

from tests.archive_site import app as archive_app
from tests.test_archive_pipeline import ArchiveCase
from tests.test_records_and_eval import _fixture as graded_fixture
from tests.test_watch_guide import _Fixture
from tests.test_web_site import _build_fixture_site, _wsgi_call
from web.app import create_app
from web.chaos_index import build_chaos_index, chaos_score, game_surprise
from web.export_db import export_database, export_from_archives
from web.legacy import PUBLIC_ORIGIN
from web.render_chaos import MIN_GAMES, render_chaos, week_chaos_badge
from web.schema import SCHEMA_VERSION, connect_readonly, init_database


def add_season(con, sport, year, teams, *, closed=1, checkpoints=()):
    """One season; each checkpoint is (code, sort_order, cutoff_utc, {team: rank})."""
    sport_id = {"cfb": 1, "cbb": 2}[sport]
    con.execute("INSERT OR IGNORE INTO sports VALUES (?,?,?,'',?,'','')", (sport_id, sport, sport.upper(), year))
    for team in teams:
        con.execute("INSERT OR IGNORE INTO programs(sport_id,slug,canonical_name) VALUES (?,?,?)", (sport_id, team.lower(), team))
    season_id = con.execute("INSERT INTO seasons(sport_id,year,label,is_final) VALUES (?,?,?,?)",
                            (sport_id, year, str(year), closed)).lastrowid
    for code, order, cutoff, ranks in checkpoints:
        cp = con.execute("INSERT INTO checkpoints(season_id,code,label,sort_order,cutoff_utc) VALUES (?,?,?,?,?)",
                         (season_id, code, code, order, cutoff)).lastrowid
        con.executemany("INSERT INTO rankings SELECT ?,program_id,?,'0',0,'0–0','',NULL,NULL FROM programs "
                        "WHERE sport_id=? AND canonical_name=?", [(cp, rank, sport_id, team) for team, rank in ranks.items()])
    return season_id


def add_game(con, season_id, week, chance, favorite_won, *, favorite="Fave", underdog="Dog", home_favored=1, start=""):
    """A graded game. favorite_won None is a tie and home_favored None a pick'em."""
    sport_id, year = con.execute("SELECT sport_id,year FROM seasons WHERE season_id=?", (season_id,)).fetchone()
    home, away = (favorite, underdog) if home_favored in (1, None) else (underdog, favorite)
    points = {None: (14, 14), 1: (28, 7), 0: (7, 28)}[favorite_won]
    scores = points if home_favored in (1, None) else points[::-1]
    pid = "(SELECT program_id FROM programs WHERE sport_id=? AND canonical_name=?)"
    game_id = con.execute(
        "INSERT INTO games(season_id,week,home_school,away_school,home_program_id,away_program_id,home_score,away_score,"
        f"start_utc,status) VALUES (?,?,?,?,{pid},{pid},?,?,?,'final')",
        (season_id, week, home, away, sport_id, home, sport_id, away, *scores, start),
    ).lastrowid
    con.execute(
        "INSERT INTO eval_game_facts(game_id,sport_id,year,week,season_stage,neutral_site,home_favored,abs_spread,"
        "spread_bucket,pred_win_prob,fav_won,signed_err,abs_err,sq_err) VALUES (?,?,?,?,'mid',0,?,3,'3-6',?,?,0,0,0)",
        (game_id, sport_id, year, week, home_favored, chance, favorite_won),
    )
    return game_id


def weeks(con, scope="all"):
    return {(r["year"], r["week"]): r for r in con.execute("SELECT * FROM chaos_weeks WHERE scope=?", (scope,))}


class ChaosScoreTests(unittest.TestCase):
    def setUp(self):
        self.con = sqlite3.connect(":memory:")
        self.addCleanup(self.con.close)
        self.con.row_factory = sqlite3.Row
        init_database(self.con)

    def test_a_week_worked_out_by_hand(self):
        """Favorites at 3/4 and 4/5 win and one at 7/8 loses.

        surprise = log2(4/3) + log2(5/4) + log2(8) = 0.4150375 + 0.3219281 + 3
        expected = H(3/4) + H(4/5) + H(7/8) = 0.8112781 + 0.7219281 + 0.5435644
        variance = 3/16 * log2(3)^2 + 4/25 * log2(4)^2 + 7/64 * log2(7)^2 = 0.4710199 + 0.64 + 0.8620108
        """
        season = add_season(self.con, "cfb", 2007, ["Fave", "Dog"])
        for chance, won, home in ((3 / 4, 1, 1), (4 / 5, 1, 0), (7 / 8, 0, 1)):
            add_game(self.con, season, 6, chance, won, home_favored=home)
        build_chaos_index(self.con)
        row, = weeks(self.con).values()
        self.assertEqual((row["sport_id"], row["year"], row["week"], row["games"], row["upsets"], row["closed"]), (1, 2007, 6, 3, 1, 1))
        for name, value in (("surprise", 3.7369656), ("expected", 2.0767706), ("variance", 1.9730307), ("score", 1.1819306)):
            self.assertAlmostEqual(row[name], value, places=5, msg=name)

    def test_a_week_of_favorites_scores_below_zero(self):
        season = add_season(self.con, "cfb", 2007, ["Fave", "Dog"], closed=0)
        for chance in (.6, .75, .9, .99):
            add_game(self.con, season, 1, chance, 1)
        build_chaos_index(self.con)
        row, = weeks(self.con).values()
        self.assertLess(row["score"], 0)
        self.assertEqual((row["upsets"], row["closed"]), (0, 0))

    def test_pickems_and_ties_are_left_out(self):
        season = add_season(self.con, "cfb", 2007, ["Fave", "Dog"])
        add_game(self.con, season, 1, .8, 1)
        add_game(self.con, season, 1, .8, None)
        add_game(self.con, season, 1, .5, None, home_favored=None)
        add_game(self.con, season, 2, .8, None)
        build_chaos_index(self.con)
        self.assertEqual({key: row["games"] for key, row in weeks(self.con).items()}, {(2007, 1): 1})

    def test_the_release_builders_feed_it_the_same_games_the_evaluator_decides(self):
        con = graded_fixture()
        self.addCleanup(con.close)
        build_chaos_index(con)
        found = [tuple(r) for r in con.execute("SELECT sport_id,year,week,games,upsets FROM chaos_weeks WHERE scope='all'")]
        decided = [tuple(r) for r in con.execute(
            "SELECT sport_id,year,week,COUNT(*),SUM(fav_won=0) FROM eval_game_facts WHERE fav_won IS NOT NULL GROUP BY 1,2,3")]
        self.assertCountEqual(found, decided)
        # Week 3 of that season holds only a tie and a pick'em.
        self.assertNotIn(3, {row[2] for row in found})
        self.assertTrue(found)

    def test_certain_and_even_games_stay_finite(self):
        self.assertIsNone(chaos_score(*game_surprise(.5, True)))
        surprise, expected, variance = game_surprise(1.0, False)
        self.assertGreater(surprise, 30)
        self.assertLess(surprise, 60)
        self.assertGreater(variance, 0)
        self.assertAlmostEqual(expected, 0, places=9)
        season = add_season(self.con, "cfb", 2007, ["Fave", "Dog"])
        add_game(self.con, season, 1, .5, 1)
        build_chaos_index(self.con)
        row, = weeks(self.con).values()
        self.assertEqual((row["games"], row["score"]), (1, None))
        self.assertIsNone(week_chaos_badge(self.con, "cfb", 2007, 1))
        self.assertIn("Every favorite won.", render_chaos(self.con, "cfb", {"season": "2007"}))


class PregameRankTests(unittest.TestCase):
    """ADR 0020: the game's own week can never decide who was ranked."""

    def setUp(self):
        self.con = sqlite3.connect(":memory:")
        self.addCleanup(self.con.close)
        self.con.row_factory = sqlite3.Row
        init_database(self.con)

    def ranked(self):
        build_chaos_index(self.con)
        return {week: row["games"] for (_, week), row in weeks(self.con, "ranked").items()}

    def test_football_uses_the_newest_ranking_numbered_below_the_week(self):
        season = add_season(self.con, "cfb", 2007, ["Riser", "Faller", "Dog"], checkpoints=[
            ("PRESEASON", -1, "", {"Riser": 60, "Faller": 25}),
            ("W1", 1, "", {"Riser": 26, "Faller": 3}),
            ("W2", 2, "", {"Riser": 5, "Faller": 70}),
            ("FINAL", 9999, "", {"Riser": 1, "Faller": 90}),
        ])
        # Week 2 lifts Riser into the top 25 and drops Faller out of it. Neither counts until week 3.
        for week in (0, 1, 2, 3):
            add_game(self.con, season, week, .9, 0, favorite="Riser", underdog="Dog", home_favored=0)
        self.assertEqual(self.ranked(), {3: 1})
        self.con.execute("DELETE FROM chaos_weeks")
        for week in (0, 1, 2, 3):
            add_game(self.con, season, week, .9, 0, favorite="Faller", underdog="Dog")
        self.assertEqual(self.ranked(), {0: 1, 1: 1, 2: 1, 3: 1})
        page = html.fromstring(render_chaos(self.con, "cfb", {"season": "2007", "week": "2", "scope": "ranked"}))
        self.assertEqual(page.xpath("//section[@id='week']//tbody/tr/th")[0].text_content(), "Dog beat #3 Faller")

    def test_a_season_with_only_later_rankings_has_no_ranked_favorites(self):
        season = add_season(self.con, "cfb", 2007, ["Fave", "Dog"], checkpoints=[
            ("W4", 4, "", {"Fave": 1}), ("LIVE", 9990, "", {"Fave": 1}), ("FINAL", 9999, "", {"Fave": 1}),
        ])
        for week in (3, 4):
            add_game(self.con, season, week, .9, 1)
        self.assertEqual(self.ranked(), {})

    def test_basketball_also_needs_the_cutoff_to_come_before_tipoff(self):
        season = add_season(self.con, "cbb", 2024, ["Fave", "Pre", "Dog"], checkpoints=[
            ("W0", 0, "2023-11-06T11:00:00+00:00", {"Fave": 40, "Pre": 10}),
            ("W1", 1, "2023-11-13T11:00:00+00:00", {"Fave": 4, "Pre": 40}),
            ("W2", 2, "2023-11-20T11:00:00+00:00", {"Fave": 1, "Pre": 40}),
            ("LIVE", 9990, "2023-11-20T12:00:00+00:00", {"Fave": 90, "Pre": 1}),
            ("FINAL", 9999, "2024-04-09T11:00:00+00:00", {"Fave": 90, "Pre": 1}),
        ])
        add_game(self.con, season, 0, .9, 1, favorite="Fave", underdog="Dog", start="2023-11-07T00:00:00+00:00")  # W0 rank #40: excluded.
        add_game(self.con, season, 0, .9, 1, favorite="Pre", underdog="Dog", start="2023-11-07T00:00:00+00:00")   # W0 rank #10: included.
        add_game(self.con, season, 1, .9, 1, favorite="Fave", underdog="Dog", start="2023-11-14T00:00:00+00:00")  # W1 cutoff passed: #4.
        add_game(self.con, season, 1, .9, 1, favorite="Fave", underdog="Dog", start="2023-11-13T10:00:00+00:00")  # Before W1 cutoff: W0 #40.
        add_game(self.con, season, 2, .9, 0, favorite="Fave", underdog="Dog", start="2023-11-21T00:00:00+00:00")  # W2 cutoff passed: #1 (not LIVE/FINAL).
        add_game(self.con, season, 2, .9, 1, favorite="Fave", underdog="Dog", start="2023-11-13T06:00:00-05:00")  # Exactly at W1 cutoff: #4.
        add_game(self.con, season, 2, .9, 1, favorite="Fave", underdog="Dog", start="2023-11-13T10:00:00+00:00")  # Before W1 cutoff: W0 #40.
        self.assertEqual(self.ranked(), {0: 1, 1: 1, 2: 2})
        page = html.fromstring(render_chaos(self.con, "cbb", {"season": "2024", "week": "2", "scope": "ranked"}))
        self.assertEqual(page.xpath("//section[@id='week']//tbody/tr/th")[0].text_content(), "Dog beat #1 Fave")


class ExportTests(ArchiveCase):
    def test_both_exporters_build_the_table(self):
        self.assertEqual(SCHEMA_VERSION, "sportsrank-web-db/v17")
        site, database = self.work / "website", self.work / "site.sqlite3"
        _build_fixture_site(site)
        with closing(sqlite3.connect(self.small_archive("cfb", 2026, "PRESEASON", "2026-08-01T00:00:00Z"))) as db, db:
            db.execute("INSERT INTO meta VALUES ('built_at_utc','2026-09-08T00:00:00Z')")
            db.execute("INSERT INTO games(game_id,year,week,home_school_id,away_school_id,home_score,away_score,home_handicap) "
                       "VALUES (1,2026,1,1,2,10,20,-700)")
        with closing(sqlite3.connect(self.small_archive("cbb", 2027, "W0", "2026-11-02T11:00:00Z"))) as db, db:
            db.execute("INSERT INTO meta VALUES ('built_at_utc','2026-11-08T00:00:00Z')")
        for sport in ("cfb", "cbb"):
            (self.work / f"{sport}.sqlite3").rename(self.work / f"{sport}-archive.sqlite3")
        archived = self.work / "archives.sqlite3"
        export_from_archives(self.work, site, archived)
        export_database(site, database)
        for path in (archived, database):
            with self.subTest(path=path.name), closing(sqlite3.connect(path)) as con:
                graded = con.execute("SELECT COUNT(*) FROM eval_game_facts WHERE fav_won IS NOT NULL").fetchone()[0]
                self.assertEqual(con.execute("SELECT COALESCE(SUM(games),0) FROM chaos_weeks WHERE scope='all'").fetchone()[0], graded)
        with closing(sqlite3.connect(archived)) as con:
            self.assertEqual(con.execute("SELECT year,week,scope,games,upsets FROM chaos_weeks").fetchall(),
                             [(2026, 1, "all", 1, 1), (2026, 1, "ranked", 1, 1)])


class ChaosPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """Write the release once. Each test opens its own copy."""
        work = tempfile.TemporaryDirectory()
        cls.addClassCleanup(work.cleanup)
        fx = _Fixture(Path(work.name))
        cls.release, cls.assets, con = fx.db_path, fx.assets, fx.con
        full = MIN_GAMES["all"]
        teams = ["Fave", "Dog", "<b>Bold</b>"]
        ranks = [("PRESEASON", -1, "", {"Fave": 7})]
        # 2005 is calm, 2006 ends with one wild week, and 2026 is under way.
        for year, upsets in ((2005, 0), (2006, 15)):
            season = add_season(con, "cfb", year, teams, checkpoints=ranks)
            for week in range(1, 7):
                for i in range(full):
                    won = int(not (week == 6 and i < upsets))
                    add_game(con, season, week, .9 if i else .97, won, underdog="Dog" if i else "<b>Bold</b>")
        season = add_season(con, "cfb", 2026, teams, closed=0, checkpoints=ranks)
        for i in range(full):
            add_game(con, season, 1, .8, int(i > 5))
        con.execute("INSERT INTO games(season_id,week,home_school,away_school) VALUES (?,1,'Fave','Dog')", (season,))
        con.execute("UPDATE sports SET current_season=2026")
        add_season(con, "cbb", 2027, ["Kilo", "Lima"], closed=0)
        build_chaos_index(con)
        con.commit()
        con.close()

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.db_path = Path(shutil.copy(self.release, work.name))
        self.app = None

    def get(self, path, expected=200):
        if self.app is None:
            self.app = create_app(self.db_path, self.assets)
            self.addCleanup(self.app.close)
        code, _, body = _wsgi_call(self.app, path)
        self.assertEqual(code, expected, path)
        return body.decode()

    def page(self, path):
        return html.fromstring(self.get(path))

    @staticmethod
    def rows(page, section):
        return [[re.sub(r"\s+", " ", cell.text_content()).strip() for cell in row]
                for row in page.xpath(f"//section[@id='{section}']//tbody/tr")]

    def test_front_page_ranks_finished_weeks_and_seasons(self):
        page = self.page("/cfb/chaos")
        self.assertEqual(page.xpath("//header//a[@aria-current='page']/@href"), ["/cfb/chaos"])
        self.assertEqual(page.xpath("//head/link[@rel='canonical']/@href"), [PUBLIC_ORIGIN + "/cfb/chaos"])
        self.assertTrue(page.xpath("string(//head/meta[@name='description']/@content)"))
        wildest = self.rows(page, "weeks")
        self.assertEqual(len(wildest), 12)
        self.assertEqual(wildest[0][:4], ["1", "2006 week 6", "20", "15"])
        self.assertEqual(wildest[0][5], "<b>Bold</b> beat #7 Fave (97.0%)")
        self.assertTrue(all(row[4].startswith("−") for row in wildest[1:]))
        self.assertFalse([row for row in wildest if row[1].startswith("2026")])
        self.assertEqual([row[1] for row in self.rows(page, "seasons")], ["2006", "2005"])
        text = page.xpath("string(//main)")
        self.assertIn("2026 week by week", text)
        self.assertIn("so far", text)
        self.assertIn("It is not a hidden trait of the teams", text)
        self.assertFalse(page.xpath("//section[@id='week']"))

    def test_a_season_shows_a_bar_for_each_week_and_the_upsets_of_one(self):
        page = self.page("/cfb/chaos?season=2006")
        bars = page.xpath("//section[@id='season']//figure//a")
        self.assertEqual([a.get("href") for a in bars], [f"/cfb/chaos?season=2006&week={week}#week" for week in range(1, 7)])
        self.assertEqual([a.get("class") for a in bars], ["series-3"] * 5 + ["series-2"])
        self.assertEqual(bars[-1].get("aria-current"), "true")
        self.assertRegex(bars[-1].get("aria-label"), r"^Week 6: \+\d+\.\d\d, 15 upsets in 20 games$")
        self.assertNotRegex(self.get("/cfb/chaos?season=2006"), r'(?:stroke|fill)="#|style="color')
        self.assertEqual(len(self.rows(page, "season")), 6)
        # No week was named, so the wildest one opens.
        upsets = self.rows(page, "week")
        self.assertEqual(len(upsets), 15)
        self.assertEqual(upsets[0], ["<b>Bold</b> beat #7 Fave", "28–7", "97.0%", "5.1", "at Fave"])
        calm = self.page("/cfb/chaos?season=2006&week=2")
        self.assertIn("2006 week 2 upsets", calm.xpath("string(//section[@id='week']/h2)"))
        self.assertIn("Every favorite won.", calm.xpath("string(//section[@id='week'])"))

    def test_scope_and_era_narrow_the_lists_and_stay_in_the_links(self):
        page = self.page("/cfb/chaos?scope=ranked&era=2000s&season=2006")
        self.assertEqual(page.xpath("//form//option[@selected]/@value"), ["2006", "ranked", "2000s"])
        self.assertIn("Wildest weeks for ranked favorites, 2000s", page.xpath("string(//section[@id='weeks']/h2)"))
        self.assertEqual(page.xpath("//section[@id='weeks']//tbody/tr[1]/th/a/@href"),
                         ["/cfb/chaos?season=2006&week=6&scope=ranked&era=2000s#week"])
        self.assertEqual(self.rows(self.page("/cfb/chaos?era=1990s"), "weeks"), [])
        only = self.rows(self.page("/cfb/chaos?era=2005–2005"), "seasons")
        self.assertEqual([row[1] for row in only], ["2005"])

    def test_unknown_and_hostile_values_fall_back_safely(self):
        plain = self.get("/cfb/chaos")
        attack = "%22%3E%3Cscript%3Ealert(1)%3C/script%3E"
        for name in ("season", "scope", "era"):
            self.assertEqual(self.get(f"/cfb/chaos?{name}={attack}"), plain, name)
        for query in (f"week={attack}", f"season=2006&week={attack}", "season=2006&week=99", "season=2006&week=-1",
                      "season=9999&era=2010-1990", "season=%C2%B2&week=%C2%B2", "scope=ranked&season=2026"):
            with self.subTest(query=query):
                body = self.get(f"/cfb/chaos?{query}")
                self.assertNotIn("<script>alert", body)
                self.assertNotIn("alert(1)", body)
        self.assertNotIn("<b>Bold", self.get("/cfb/chaos?season=2006&week=6"))

    def test_an_empty_or_missing_table_leaves_a_page_and_no_notes(self):
        self.assertIn("No weeks have been scored yet.", self.get("/cbb/chaos"))
        with closing(sqlite3.connect(self.db_path)) as con, con:
            con.execute("DROP TABLE chaos_weeks")
        for path in ("/cfb/chaos", "/cfb/chaos?season=2006&week=6&scope=ranked"):
            self.assertIn("No weeks have been scored yet.", self.get(path))
        for path in ("/watch", "/cfb/2006/w6/results", "/sitemap.xml"):
            self.assertNotIn("Chaos Index +", self.get(path))
        self.assertIsNone(week_chaos_badge(self.app._db(), "cfb", 2006, 6))

    def test_an_unknown_sport_has_no_page(self):
        con = sqlite3.connect(":memory:")
        self.addCleanup(con.close)
        init_database(con)
        self.assertIsNone(render_chaos(con, "cfb", {}))
        self.get("/nfl/chaos", 404)

    def test_sitemap_and_navigation_list_both_pages(self):
        root = ElementTree.fromstring(self.get("/sitemap.xml").encode())
        paths = {loc.text for loc in root.iter("{http://www.sitemaps.org/schemas/sitemap/0.9}loc")}
        nav = self.page("/changelog").xpath("//header//a/@href")
        for path in ("/cfb/chaos", "/cbb/chaos"):
            self.assertIn(PUBLIC_ORIGIN + path, paths)
            self.assertIn(path, nav)
            self.get(path)

    def test_weekly_results_carry_a_note(self):
        note, = self.page("/cfb/2006/w6/results").xpath("//main//p[a[contains(@href, '/cfb/chaos')]]")
        self.assertRegex(note.text_content(), r"^Week 6 Chaos Index \+\d+\.\d\d · 15 upsets in 20 games$")
        self.assertEqual(note.xpath("a/@href"), ["/cfb/chaos?season=2006&week=6#week"])
        for path in ("/cfb/2006/w6/schedule", "/cfb/2006/w6/spreads", "/cfb/2006/results", "/cfb/2006/w9/results"):
            self.assertFalse(self.page(path).xpath("//main//a[contains(@href, '/cfb/chaos')]"), path)

    def test_the_watch_guide_note_gives_no_result_away(self):
        note, = self.page("/watch").xpath("//main//p[a[contains(@href, '/cfb/chaos')]]")
        self.assertRegex(note.text_content(), r"^Week 1 Chaos Index [+−]\d\.\d\d so far · See the upsets \(shows results\)$")

    def test_a_small_week_stays_off_the_watch_guide_and_the_all_time_list(self):
        with closing(sqlite3.connect(self.db_path)) as con, con:
            add_game(con, add_season(con, "cfb", 2004, ["Fave", "Dog"]), 15, .98, 0)
            con.execute("DELETE FROM chaos_weeks")
            build_chaos_index(con)
        page = self.page("/cfb/chaos")
        self.assertNotIn("2004 week 15", [row[1] for row in self.rows(page, "weeks")])
        con = self.app._db()
        self.assertIn("1 upset in 1 game", week_chaos_badge(con, "cfb", 2004, 15))
        self.assertIsNone(week_chaos_badge(con, "cfb", 2004, 15, hide_results=True))
        self.assertIn('fill="none" stroke="currentColor" stroke-width', self.get("/cfb/chaos?season=2004"))

    def test_the_all_time_list_reads_the_score_index(self):
        con, statements = connect_readonly(self.db_path), []
        self.addCleanup(con.close)
        con.set_trace_callback(statements.append)
        render_chaos(con, "cfb", {"era": "2000s"})
        con.set_trace_callback(None)
        query, = (q for q in statements if "ORDER BY score DESC" in q)
        plan = " ".join(row[-1] for row in con.execute("EXPLAIN QUERY PLAN " + query))
        self.assertIn("COVERING INDEX chaos_score", plan)


class RealArchiveTests(unittest.TestCase):
    """Runs against SPORTSRANK_TEST_SERVING_DB or the private archives, and skips without either."""

    def setUp(self):
        candidate = os.environ.get("SPORTSRANK_TEST_SERVING_DB")
        if candidate and Path(candidate).is_file():
            self.con = connect_readonly(Path(candidate))
            self.addCleanup(self.con.close)
        else:
            self.con = archive_app()._db()

    def top(self, slug, limit):
        return [tuple(r) for r in self.con.execute(
            "SELECT cw.year,cw.week FROM chaos_weeks cw JOIN sports USING(sport_id) WHERE slug=? AND scope='all' AND closed=1 "
            "AND games>=? ORDER BY score DESC LIMIT ?", (slug, MIN_GAMES["all"], limit))]

    def test_2007_week_6_is_one_of_footballs_five_wildest(self):
        self.assertIn((2007, 6), self.top("cfb", 5))
        page = html.fromstring(render_chaos(self.con, "cfb", {"season": "2007", "week": "6"}))
        self.assertRegex(page.xpath("string(//section[@id='week']//tbody/tr[1]/th)"), r"^Stanford beat #\d+ USC$")

    def test_nine_full_weeks_in_ten_land_within_two(self):
        for sport_id, share in self.con.execute(
            "SELECT sport_id,AVG(ABS(score)<=2) FROM chaos_weeks WHERE scope='all' AND closed=1 AND games>=? GROUP BY sport_id",
            (MIN_GAMES["all"],),
        ):
            self.assertGreater(share, .88, sport_id)
            self.assertLess(share, .97, sport_id)

    def test_every_decided_game_is_counted_once(self):
        stored = self.con.execute("SELECT sport_id,SUM(games),SUM(upsets) FROM chaos_weeks WHERE scope='all' GROUP BY 1").fetchall()
        facts = self.con.execute("SELECT sport_id,COUNT(*),SUM(fav_won=0) FROM eval_game_facts "
                                 "WHERE fav_won IS NOT NULL AND home_favored IS NOT NULL GROUP BY 1").fetchall()
        self.assertEqual([tuple(r) for r in stored], [tuple(r) for r in facts])


if __name__ == "__main__":
    unittest.main()
