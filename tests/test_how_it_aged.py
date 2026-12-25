"""How It Aged compares a beaten team before the game with where it ended up, never with the game included."""

from contextlib import closing
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest
from xml.etree import ElementTree

from lxml import html

from tests.archive_site import app as archive_app, skip_preview_cards
from tests.test_web_site import _build_fixture_site, _wsgi_call
from web.aging_index import build_aging_index
from web.app import create_app
from web.export_db import export_database
from web.impact_index import build_impact_index
from web.render_aging import aging_link, game_aging_line, render_aging, team_seasons
from web.schema import init_database

CFB, CBB = 1, 2
TEAMS = ("Alpha", "Bravo", "Charlie", "Delta <b>")


class Site:
    """A small two-sport release. Ratings are given per checkpoint in TEAMS order; None is unranked."""

    def __init__(self):
        self.con = c = sqlite3.connect(":memory:")
        c.row_factory = sqlite3.Row
        init_database(c)
        c.execute("INSERT INTO sports VALUES (1,'cfb','College football','FBS',2001,'','')")
        c.execute("INSERT INTO sports VALUES (2,'cbb','Men’s college basketball','Division I',2001,'','')")
        for sport in (CFB, CBB):
            for i, name in enumerate(TEAMS, 1):
                c.execute("INSERT INTO programs(program_id,sport_id,slug,canonical_name) VALUES(?,?,?,?)",
                          (sport * 10 + i, sport, name.split()[0].lower(), name))

    def season(self, sport, year, checkpoints, *, final=True):
        season = self.con.execute(
            "INSERT INTO seasons(sport_id,year,label,is_final,latest_checkpoint) VALUES(?,?,?,?,?)",
            (sport, year, str(year), final, checkpoints[-1][0])).lastrowid
        for code, cutoff, ratings in checkpoints:
            order = {"PRESEASON": -1, "LIVE": 9990, "FINAL": 9999}.get(code) or int(code[1:] if code[0] == "W" else code)
            cp = self.con.execute(
                "INSERT INTO checkpoints(season_id,code,label,sort_order,cutoff_utc) VALUES(?,?,?,?,?)",
                (season, code, code.title(), order, cutoff)).lastrowid
            ranked = sorted((-r, i) for i, r in enumerate(ratings, 1) if r is not None)
            for rank, (rating, i) in enumerate(ranked, 1):
                self.con.execute(
                    "INSERT INTO rankings(checkpoint_id,program_id,rank,rating,rating_num,record_text,conference) "
                    "VALUES(?,?,?,?,?,'2-1',?)", (cp, sport * 10 + i, rank, str(-rating), -rating, "Big X" if i < 3 else "Y"))
        return season

    def game(self, season, week, home, away, score, deltas=(1.0, -1.0), start="", day="", date_only=0):
        sport, = self.con.execute("SELECT sport_id FROM seasons WHERE season_id=?", (season,)).fetchone()
        ids = [sport * 10 + TEAMS.index(t) + 1 if t in TEAMS else None for t in (home, away)]
        return self.con.execute(
            "INSERT INTO games(season_id,week,home_school,away_school,home_program_id,away_program_id,home_score,away_score,"
            "home_cors_delta,away_cors_delta,start_utc,game_date,date_only,status,archive_game_id) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,'final',(SELECT COUNT(*)+1 FROM games))",
            (season, week, home, away, *ids, *score, *deltas, start, day, date_only)).lastrowid

    def build(self):
        build_impact_index(self.con)
        build_aging_index(self.con)
        return self

    def aged(self, game):
        return self.con.execute(
            "SELECT ga.*,cp.code FROM game_aging ga JOIN checkpoints cp ON cp.checkpoint_id=pre_checkpoint_id "
            "WHERE game_id=?", (game,)).fetchone()

    def code(self, game):
        row = self.aged(game)
        return row["code"] if row else None


FOOTBALL = [
    ("PRESEASON", "", (20.0, 15.0, 10.0, 5.0)),
    ("W1", "", (21.0, 12.0, 11.0, 6.0)),
    ("W2", "", (22.0, 9.0, 13.0, 7.0)),
    ("FINAL", "", (25.0, 2.5, 18.25, 7.0)),
]
WEEKS = [  # Issued Mondays at 11:00 UTC, before that week's games.
    ("W0", "2000-11-06T11:00:00+00:00", (20.0, 15.0, 10.0, 5.0)),
    ("W1", "2000-11-13T11:00:00+00:00", (21.0, 12.0, 11.0, 6.0)),
    ("W2", "2000-11-20T11:00:00+00:00", (22.0, 9.0, 13.0, 7.0)),
]


class AgingIndexTests(unittest.TestCase):
    def setUp(self):
        self.site = Site()
        self.addCleanup(self.site.con.close)

    def test_aged_is_the_later_move_without_the_games_own_effect(self):
        season = self.site.season(CFB, 2000, FOOTBALL)
        away_lost = self.site.game(season, 2, "Alpha", "Bravo", (30, 3), (0.5, -1.25))
        home_lost = self.site.game(season, 2, "Charlie", "Alpha", (7, 10), (-0.75, 0.25))
        moral = self.site.game(season, 2, "Alpha", "Delta <b>", (21, 20), (-0.5, 1.5))
        self.site.build()
        row = self.site.aged(away_lost)
        # Bravo went from 12.0 before the game to 2.5. The loss itself explains 1.25 of that.
        self.assertEqual((row["pre_rating"], row["close_rating"], row["own_effect"], row["aged"]), (12.0, 2.5, -1.25, -8.25))
        self.assertEqual((row["pre_rank"], row["close_rank"], row["winner_id"], row["loser_id"]), (2, 4, 11, 12))
        self.assertEqual((row["winner_conf"], row["loser_conf"], row["closed"], row["year"]), ("Big X", "Big X", 1, 2000))
        self.assertEqual(self.site.aged(home_lost)["aged"], 18.25 - 11.0 + 0.75)
        self.assertEqual(self.site.aged(moral)["aged"], 7.0 - 6.0 - 1.5)
        for r in self.site.con.execute("SELECT * FROM game_aging"):
            self.assertAlmostEqual(r["aged"], r["close_rating"] - r["pre_rating"] - r["own_effect"], places=9)

    def test_football_uses_the_ranking_before_the_games_week(self):
        season = self.site.season(CFB, 2000, [FOOTBALL[0], ("W0", "", (20.0, 14.0, 10.0, 5.0)), *FOOTBALL[1:]])
        games = {week: self.site.game(season, week, "Alpha", "Bravo", (30, 3)) for week in (0, 1, 2, 3, 6)}
        older = self.site.season(CFB, 1999, FOOTBALL)
        opener = self.site.game(older, 1, "Alpha", "Bravo", (30, 3))
        self.site.build()
        self.assertEqual({week: self.site.code(g) for week, g in games.items()},
                         {0: "PRESEASON", 1: "W0", 2: "W1", 3: "W2", 6: "W2"})
        self.assertEqual(self.site.code(opener), "PRESEASON")
        self.assertEqual(self.site.con.execute(
            "SELECT COUNT(*) FROM game_aging JOIN games g USING(game_id) JOIN checkpoints ON checkpoint_id=pre_checkpoint_id "
            "WHERE sort_order>=g.week").fetchone()[0], 0)

    def test_basketball_uses_the_last_cutoff_strictly_before_tipoff(self):
        season = self.site.season(CBB, 2000, [*WEEKS, ("FINAL", WEEKS[-1][1], (25.0, 2.5, 18.25, 7.0))])

        def played(start, week, **extra):
            return self.site.game(season, week, "Alpha", "Bravo", (80, 60), start=start, **extra)
        before, exact, offset, after, preseason, too_early = (
            played("2000-11-13T10:59:00+00:00", 0), played("2000-11-13T11:00:00+00:00", 1),
            played("2000-11-13T06:00:00-05:00", 1), played("2000-11-13T11:01:00+00:00", 1), played("2000-11-06T18:00:00+00:00", 0),
            played("2000-11-06T10:00:00+00:00", 0))
        self.site.build()
        # A cutoff at the moment of tipoff is not before it, whichever offset the tipoff is written in.
        self.assertEqual([self.site.code(g) for g in (before, exact, offset, after, preseason, too_early)],
                         ["W0", "W0", "W0", "W1", "W0", None])

    def test_basketball_date_only_games_start_with_their_day(self):
        season = self.site.season(CBB, 2000, [*WEEKS, ("FINAL", WEEKS[-1][1], (25.0, 2.5, 18.25, 7.0))])

        def played(day, week, start):
            return self.site.game(season, week, "Alpha", "Bravo", (80, 60), start=start, day=day, date_only=1)
        monday = played("2000-11-13", 0, "2000-11-13T05:00:00+00:00")  # The ranking came out later that day.
        tuesday = played("2000-11-14", 1, "2000-11-14T05:00:00+00:00")
        no_start = played("2000-11-14", 1, "")
        disagrees = played("2000-11-21", 1, "2000-11-21T05:00:00+00:00")  # The archived week caps the choice.
        undated = played("", 1, "")
        self.site.build()
        self.assertEqual([self.site.code(g) for g in (monday, tuesday, no_start, disagrees, undated)],
                         ["W0", "W1", "W1", "W1", None])

    def test_live_seasons_leave_out_games_the_latest_ranking_has_not_counted(self):
        football = self.site.season(CFB, 2001, FOOTBALL[:3], final=False)
        counted = self.site.game(football, 2, "Alpha", "Bravo", (30, 3))
        partial = self.site.game(football, 3, "Alpha", "Bravo", (30, 3))  # Its change is stored before the week closes.
        basketball = self.site.season(CBB, 2001, [*WEEKS, ("LIVE", "2000-11-23T11:00:00+00:00", (24.0, 5.0, 14.0, 8.0))], final=False)
        live = self.site.game(basketball, 2, "Alpha", "Bravo", (80, 60), start="2000-11-22T00:00:00+00:00")
        early = self.site.game(basketball, 2, "Alpha", "Bravo", (80, 60), start="2000-11-23T08:00:00+00:00")
        pending = self.site.game(basketball, 2, "Alpha", "Bravo", (80, 60), (None, None), "2000-11-23T08:00:00+00:00")
        later = self.site.game(basketball, 2, "Alpha", "Bravo", (80, 60), start="2000-11-24T00:00:00+00:00")
        self.site.build()
        self.assertEqual((self.site.aged(counted)["aged"], self.site.aged(counted)["closed"]), (9.0 - 12.0 + 1.0, 0))
        self.assertIsNone(self.site.aged(partial))
        # LIVE closes the season so far and never stands in for a pregame ranking.
        self.assertEqual((self.site.code(live), self.site.aged(live)["close_rating"]), ("W2", 5.0))
        self.assertEqual(self.site.code(early), "W2")
        self.assertIsNone(self.site.aged(pending))
        self.assertIsNone(self.site.aged(later))

    def test_ties_unranked_opponents_and_missing_changes(self):
        season = self.site.season(CFB, 2000, [("PRESEASON", "", (20.0, 15.0, 10.0, None)), *FOOTBALL[1:]])
        tie = self.site.game(season, 2, "Alpha", "Bravo", (7, 7))
        unscored = self.site.game(season, 2, "Alpha", "Bravo", (None, None))
        outsider = self.site.game(season, 2, "Alpha", "Outsider", (40, 0), (0.5, None))
        newcomer = self.site.game(season, 1, "Alpha", "Delta <b>", (40, 0))
        upset = self.site.game(season, 2, "Outsider", "Bravo", (10, 7), (None, -3.0))
        missing = self.site.game(season, 2, "Alpha", "Bravo", (14, 7), (0.5, None))
        self.site.build()
        for game in (tie, unscored, outsider, newcomer):
            self.assertIsNone(self.site.aged(game))
        row = self.site.aged(upset)
        self.assertEqual((row["winner_id"], row["winner_conf"], row["aged"]), (None, None, 2.5 - 12.0 + 3.0))
        # The ranks are still known, but without the game's own change the loss would be counted as aging.
        row = self.site.aged(missing)
        self.assertEqual((row["pre_rank"], row["close_rank"], row["own_effect"], row["aged"]), (2, 4, None, None))
        self.assertEqual(team_seasons(self.site.con, CFB), [])
        line = game_aging_line(self.site.con, missing)
        self.assertIn("Bravo was #2 (+12.00) before this game and finished #4 (+2.50).", line)
        self.assertNotIn("Apart from this loss", line)


def recount(con):
    """Every team season from the stored rows in Python, apart from the SQL that serves the page."""
    found = {}
    for r in con.execute("SELECT * FROM game_aging"):
        if r["aged"] is not None and r["winner_id"] is not None:
            found.setdefault((r["sport_id"], r["year"], r["winner_id"]), []).append(r["aged"])
    return found


class TeamSeasonTests(unittest.TestCase):
    def check(self, con):
        expected = recount(con)
        members = {tuple(r) for r in con.execute(
            "SELECT sport_id,year,program_id FROM season_members JOIN seasons USING(season_id)")}
        stored = {(r["sport_id"], r["year"], r["winner_id"]): r for sport in (CFB, CBB) for r in team_seasons(con, sport)}
        self.assertEqual(set(stored), set(expected) & members)
        for key, row in stored.items():
            values = expected[key]
            self.assertEqual((row["counted"], row["rose"], row["fell"]),
                             (len(values), sum(v > 0 for v in values), sum(v < 0 for v in values)))
            self.assertAlmostEqual(row["average"], sum(values) / len(values), places=9)
        return stored

    def test_averages_agree_with_a_python_recount(self):
        con = _sample().con
        self.addCleanup(con.close)
        self.assertGreater(len(self.check(con)), 4)

    def test_archive_averages_agree_with_a_python_recount(self):
        con = archive_app()._db()
        self.assertGreater(len(self.check(con)), 20_000)
        self.assertEqual(con.execute(
            "SELECT COUNT(*) FROM game_aging ga JOIN games g USING(game_id) JOIN checkpoints cp ON checkpoint_id=pre_checkpoint_id "
            "WHERE CASE sport_id WHEN 1 THEN sort_order>=g.week ELSE julianday(cutoff_utc)>=julianday(start_utc) END"
        ).fetchone()[0], 0)


def _sample():
    """One finished and one live season for each sport, long enough to pass the all-time minimums."""
    site = Site()
    for year, final in ((2000, True), (2001, False)):
        season = site.season(CFB, year, FOOTBALL if final else FOOTBALL[:3], final=final)
        for n in range(9):
            site.game(season, 1 + n % 2, "Alpha", ("Bravo", "Charlie", "Delta <b>")[n % 3], (30 + n, 3))
        site.game(season, 1, "Bravo", "Charlie", (3, 10), (-0.5, 0.5))
        site.game(season, 2, "Outsider", "Bravo", (10, 7), (None, -3.0))
        close = ("FINAL", WEEKS[-1][1], (25.0, 2.5, 18.25, 7.0)) if final else ("LIVE", "2000-11-23T11:00:00+00:00", (24.0, 5.0, 14.0, 8.0))
        season = site.season(CBB, year, [*WEEKS, close], final=final)
        for n in range(21):
            site.game(season, 1, "Charlie", ("Bravo", "Alpha")[n % 2], (80 + n, 60), start="2000-11-14T00:00:00+00:00")
    return site.build()


def rows(page, section):
    return [[re.sub(r"\s+", " ", cell.text_content()).strip() for cell in row]
            for row in page.xpath(f"//section[@id='{section}']//tbody/tr")]


class AgingPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="sportsrank-aging-")
        cls.addClassCleanup(cls.temp.cleanup)
        path = Path(cls.temp.name) / "site.sqlite3"
        site = _sample()
        with closing(site.con), closing(sqlite3.connect(path)) as target:
            site.con.commit()
            site.con.backup(target)
        cls.app = create_app(path, Path(cls.temp.name))
        cls.addClassCleanup(cls.app.close)
        cls.con = cls.app._db()

    def page(self, url):
        code, _, body = _wsgi_call(self.app, url)
        self.assertEqual(code, 200, url)
        return html.document_fromstring(body.decode())

    def test_front_page_separates_the_live_season_from_all_time(self):
        for sport, best in (("cfb", "Alpha"), ("cbb", "Charlie")):
            with self.subTest(sport=sport):
                page = self.page(f"/{sport}/how-it-aged")
                self.assertEqual(page.xpath("//header//a[@aria-current='page']/@href"), [f"/{sport}/how-it-aged"])
                self.assertEqual(page.xpath("//link[@rel='canonical']/@href"), [f"https://sportsrank.top/{sport}/how-it-aged"])
                self.assertTrue(page.xpath("string(//meta[@name='description']/@content)"))
                self.assertIn("2001 so far", page.xpath("string(//section[@id='best-now']/h2)"))
                for section in ("fools-gold", "better-than-we-knew", "best", "worst"):
                    self.assertTrue(all(r[0] == "2000" for r in rows(page, section)), section)
                self.assertEqual(rows(page, "best")[0][1], best)
                method = page.xpath("string(//section[@id='how'])")
                self.assertIn("Aging = closing rating − pregame rating − the change this game made", method)
                self.assertIn("approximation", method)

    def test_games_show_the_score_both_ranks_and_the_aging(self):
        page = self.page("/cfb/how-it-aged?season=2000")
        # Bravo was 15.0 in the preseason and closed at 2.5. The loss itself was 0.5 of that for Charlie and 1.0 for Alpha.
        self.assertEqual(rows(page, "fools-gold")[:2], [["Charlie beat Bravo", "10–3", "#2", "#4", "−12.00"],
                                                        ["Alpha beat Bravo", "30–3", "#2", "#4", "−11.50"]])
        self.assertEqual(rows(page, "better-than-we-knew")[0][2:], ["#3", "#2", "+9.25"])
        self.assertEqual(page.xpath("//section[@id='fools-gold']//tbody/tr[2]/td/a/@href"), ["/cfb/picks/2000/game-1"])
        teams = {r[0]: r[1:] for r in rows(page, "teams")}
        self.assertEqual(teams["Charlie"], ["2–1", "−12.00", "1", "0–1", "2"])
        self.assertEqual(set(teams), {"Alpha", "Charlie"})

    def test_filters_narrow_to_a_team_and_a_conference(self):
        page = self.page("/cfb/how-it-aged?team=charlie")
        self.assertEqual([r[0] for r in rows(page, "team")], ["2001 so far", "2000"])
        self.assertTrue(all(r[1].startswith("Charlie beat ") for r in rows(page, "fools-gold")))
        live = self.page("/cfb/how-it-aged?season=2001&team=charlie")
        self.assertEqual(live.xpath("string(//section[@id='team']/h2)"), "2001 Charlie so far")
        self.assertIn("Rank now", live.xpath("string(//section[@id='fools-gold']//thead)"))
        self.assertEqual({r[0] for r in rows(self.page("/cfb/how-it-aged?season=2000&conference=big-x"), "teams")}, {"Alpha"})
        page = self.page("/cfb/how-it-aged?conference=y")
        self.assertEqual(page.xpath("//select[@name='conference']/option[@selected]/@value"), ["y"])
        self.assertTrue(all(r[1].startswith("Charlie beat ") for r in rows(page, "fools-gold")))
        self.assertFalse(page.xpath("//section[@id='best-now']"))

    def test_hostile_and_unknown_filters_are_safe(self):
        _, _, body = _wsgi_call(self.app, "/cfb/how-it-aged?season=%27%22%3E%3Cscript%3E&conference=%3Cscript%3E&team=%3Cscript%3Ex")
        text = body.decode()
        self.assertIn("No team matches “&lt;script&gt;x”.", text)
        self.assertNotIn("<script>x", text)
        for query in ("season=1700", "season=２０００", "season=abc&conference=none", "season=2001&team=delta"):
            with self.subTest(query=query):
                self.assertNotIn(b"<b>", _wsgi_call(self.app, "/cfb/how-it-aged?" + query)[2])
        self.assertEqual(_wsgi_call(self.app, "/nfl/how-it-aged")[0], 404)

    def test_team_season_and_recap_link_here(self):
        page = self.page("/cfb/teams/charlie/2000")
        link, = page.xpath("//nav[@aria-label='Related records']/a[starts-with(., 'How its wins aged')]")
        self.assertEqual((link.text, link.get("href")),
                         ("How its wins aged −12.00", "/cfb/how-it-aged?season=2000&team=charlie"))
        self.assertIsNone(aging_link(self.con, "cfb", "bravo", 12, 2000))
        recap = self.page("/cfb/picks/2000/game-1")
        line, = recap.xpath("//p[contains(@class,'aging-line')]")
        self.assertEqual(line.text_content(),
                         "Then → now Bravo was #2 (+15.00) before this game and finished #4 (+2.50). "
                         "Apart from this loss, its CORS rating fell 11.50. How it aged")
        self.assertEqual(line.xpath("a/@href"), ["/cfb/how-it-aged?season=2000&team=alpha"])
        live, = self.con.execute("SELECT game_id FROM game_aging WHERE year=2001 AND loser_id=14 LIMIT 1").fetchone()
        text = game_aging_line(self.con, live)
        self.assertIn("Delta &lt;b&gt; was #4", text)
        self.assertIn("is now #4", text)
        self.assertEqual(game_aging_line(self.con, 999_999), "")
        self.assertEqual(game_aging_line(self.con, None), "")


class ReleaseTests(unittest.TestCase):
    def test_a_release_without_aging_results_still_serves(self):
        site = _sample()
        self.addCleanup(site.con.close)
        con = site.con
        for sql, message in (("DELETE FROM game_aging", "No qualifying games."),
                             ("DROP TABLE game_aging", "No aging results are available yet.")):
            with self.subTest(sql=sql):
                con.execute(sql)
                for query in ({}, {"season": "2000"}, {"team": "alpha"}, {"conference": "y"}):
                    self.assertIn(message, render_aging(con, "cfb", query))
                self.assertIsNone(aging_link(con, "cfb", "alpha", 11, 2000))
                self.assertEqual(game_aging_line(con, 1), "")

    def test_the_export_builds_the_table_and_lists_the_pages(self):
        skip_preview_cards(self)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "site"
            _build_fixture_site(root)
            database = Path(directory) / "release.sqlite3"
            export_database(root, database)
            app = create_app(database, root)
            try:
                self.assertGreater(app._db().execute("SELECT COUNT(*) FROM game_aging").fetchone()[0], 0)
                sitemap = ElementTree.fromstring(_wsgi_call(app, "/sitemap.xml")[2])
                urls = {element.text for element in sitemap.iter() if element.tag.endswith("loc")}
                for sport in ("cfb", "cbb"):
                    self.assertIn(f"https://sportsrank.top/{sport}/how-it-aged", urls)
                    self.assertEqual(_wsgi_call(app, f"/{sport}/how-it-aged")[0], 200)
                self.assertIn(b'href="/cfb/how-it-aged"', _wsgi_call(app, "/changelog")[2])
            finally:
                app.close()


if __name__ == "__main__":
    unittest.main()
