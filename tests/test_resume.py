"""Offline résumé, schedule swap and discovery checks against tiny serving databases."""

from pathlib import Path
import sqlite3
import tempfile
import unittest
from urllib.parse import urlencode
from xml.etree import ElementTree

from lxml import html

from tests.test_bubble_watch import _Season
from tests.test_web_site import _wsgi_call
from web.app import create_app
from web.impact_index import build_impact_index
from web.legacy import PUBLIC_ORIGIN
from web.render import _win_probability
from web.render_matchup import matchup_team
from web.render_resume import resume_link
from web.resume_index import build_resume_index, sor_probability, swap_schedule
from web.schema import init_database
from web.team_sheets import team_sheets


class ProbabilityTests(unittest.TestCase):
    def test_exact_upper_tail_and_half_win_interpolation(self):
        # Two unequal games give P(0, 1, 2) = (.16, .68, .16).
        probabilities = [.2, .8]
        self.assertEqual(sor_probability([], 0), 1)
        self.assertEqual(sor_probability(probabilities, 0), 1)
        self.assertAlmostEqual(sor_probability(probabilities, 1), .84)
        self.assertAlmostEqual(sor_probability(probabilities, 2), .16)
        self.assertAlmostEqual(sor_probability(probabilities, 0, 1), .92)
        self.assertAlmostEqual(sor_probability(probabilities, 1, 1), .50)
        self.assertAlmostEqual(sor_probability(probabilities, 0, 2), .84)
        self.assertEqual(sor_probability([1, 0, 1], 3), 0)

    def test_cbb_bubble_venue_and_counted_games_match_team_sheets(self):
        with tempfile.TemporaryDirectory() as tmp:
            fx = _Season(Path(tmp))
            self.addCleanup(fx.con.close)
            fx.court("t1", 5)
            fx.court("t45", 4)
            fx.game("t1", "t45", 70, 61)
            fx.game("t45", "t1", 70, 61)
            fx.game("t1", "t44", 63, 59, neutral=1)
            fx.game("t1", "out", 81, 40)
            fx.game("t1", "t2", 70, 61, status="cancelled")
            fx.game("t1", "t2", 70, 61, date_only=1)
            fx.game("t1", "t2", 70, 61, start="2027-01-21T00:00:00+00:00")
            fx.game("t1", "t2", 51, 51)
            build_impact_index(fx.con)
            build_resume_index(fx.con)
            self.assertIsNone(fx.con.row_factory)
            c = fx.commit()
            self.addCleanup(c.close)
            sheets = team_sheets(c, fx.year)
            rows = c.execute("SELECT * FROM team_resume_seasons JOIN programs USING(program_id)").fetchall()
            self.assertEqual(len(rows), 3)
            for r in rows:
                sheet = sheets.teams[r["slug"]]
                self.assertAlmostEqual(r["cutline_wab"], sheet.wab, places=12)
                self.assertEqual((r["wins"], r["losses"]), (sheet.wins, sheet.losses))
            one = next(r for r in rows if r["slug"] == "t1")
            self.assertEqual((one["games"], one["skipped"]), (3, 1))
            seed = sum(_win_probability(97.5 - opponent + venue, sport_slug="cbb")
                       for opponent, venue in [(55, 5), (55, -4), (56, 0)])
            self.assertAlmostEqual(one["avg_waa"], 2 - seed)
            team = matchup_team(c, 2, "t1", fx.year)
            sport = c.execute("SELECT * FROM sports").fetchone()
            own = swap_schedule(c, sport, team, team)
            self.assertEqual([g.venue for g in own.games], [5, -4, 0])
            self.assertAlmostEqual(own.expected_wins, one["expected_wins"])
            swap = swap_schedule(c, sport, matchup_team(c, 2, "t45", fx.year), team)
            self.assertEqual([g.venue for g in swap.games], [4, -5, 0])

    def test_closed_date_only_basketball_archive_has_a_played_slate(self):
        with tempfile.TemporaryDirectory() as tmp:
            fx = _Season(Path(tmp), is_final=True, count=3)
            self.addCleanup(fx.con.close)
            fx.con.execute("UPDATE seasons SET date_only=1,latest_checkpoint='FINAL'")
            fx.con.execute("UPDATE checkpoints SET code='FINAL'")
            fx.game("t1", "t2", 70, 61, date_only=1)
            build_impact_index(fx.con)
            build_resume_index(fx.con)
            self.assertEqual(fx.con.execute("SELECT SUM(games) FROM team_resume_seasons").fetchone()[0], 2)


def football(con):
    init_database(con)
    con.execute("INSERT INTO sports VALUES (1,'cfb','College football','FBS',2026,'','')")
    for pid, name in enumerate(("Alpha", "Beta", "Gamma"), 1):
        con.execute("INSERT INTO programs(program_id,sport_id,slug,canonical_name) VALUES(?,1,?,?)",
                    (pid, name.lower(), name))
    for year, code, advantage in ((2024, "FINAL", 4), (2025, "FINAL", 3), (2026, "W1", 2)):
        con.execute("INSERT INTO seasons(season_id,sport_id,year,label,is_final,latest_checkpoint,home_advantage) "
                    "VALUES(?,1,?,?,?,?,?)", (year, year, str(year), int(code == "FINAL"), code, advantage))
        con.execute("INSERT INTO checkpoints(checkpoint_id,season_id,code,label,sort_order) VALUES(?,?,?,?,1)",
                    (year, year, code, code))
        for i, (rating, conference) in enumerate(((12, "East"), (0, "West"), (-12, "East")), 1):
            con.execute("INSERT INTO rankings VALUES(?,?,?,?,?,'0-0',?,NULL,NULL)",
                        (year, i, i, str(rating), rating, conference))
    con.executemany("""
        INSERT INTO games(season_id,week,home_school,away_school,home_program_id,away_program_id,
                          home_score,away_score,neutral_site,status)
        VALUES(?,?,?,?,?,?,?,?,?,?)
    """, [
        (2024, 1, "Alpha", "Beta", 1, 2, 21, 7, 0, "final"),
        (2024, 2, "Gamma", "Alpha", 3, 1, 0, 21, 1, "final"),
        (2025, 1, "Alpha", "Beta", 1, 2, 14, 21, 0, "final"),
        (2025, 2, "Gamma", "Alpha", 3, 1, 7, 7, 0, "final"),
        (2025, 3, "Beta", "Gamma", 2, 3, 0, 21, 1, "final"),
        (2025, 4, "Beta", "Unrated", 2, None, 42, 7, 0, "final"),
        (2025, 5, "Beta", "Alpha", 2, 1, 10, 7, 0, "cancelled"),
        (2025, 6, "Beta", "Gamma", 2, 3, None, None, 0, "scheduled"),
        (2026, 1, "Alpha", "Gamma", 1, 3, 9, 10, 0, "final"),
        (2026, 2, "Beta", "Alpha", 2, 1, 9, 10, 0, "final"),
    ])
    build_impact_index(con)


class FootballTests(unittest.TestCase):
    def setUp(self):
        self.con = sqlite3.connect(":memory:")
        self.addCleanup(self.con.close)
        self.con.row_factory = sqlite3.Row
        football(self.con)
        self.sport = self.con.execute("SELECT * FROM sports").fetchone()

    def test_ranked_records_half_wins_and_checkpoint(self):
        build_resume_index(self.con)
        rows = self.con.execute("SELECT * FROM team_resume_seasons WHERE year=2025 ORDER BY sor_rank").fetchall()
        self.assertEqual([r["program_id"] for r in rows], [3, 2, 1])
        self.assertEqual([r["sor_rank"] for r in rows], [1, 2, 3])
        alpha = rows[2]
        self.assertEqual((alpha["wins"], alpha["ties"], alpha["losses"], alpha["games"]), (0, 1, 1, 2))
        self.assertEqual(alpha["played_sos"], -6)
        self.assertAlmostEqual(alpha["wins_vs_expected"], .5 - alpha["expected_wins"])
        self.assertAlmostEqual(alpha["avg_waa"], .5 - alpha["avg_expected"])
        self.assertAlmostEqual(alpha["cutline_wab"], alpha["avg_waa"])
        self.assertEqual(self.con.execute("SELECT SUM(games) FROM team_resume_seasons WHERE closed=0").fetchone()[0], 2)

    def test_cfp_cutline_uses_ranks_ten_to_fourteen(self):
        for i in range(4, 16):
            self.con.execute("INSERT INTO programs VALUES(?,1,?,?,NULL,NULL)", (i, str(i), str(i)))
            self.con.execute("INSERT INTO season_members VALUES(2024,?,?,?,'0-0','East',0)", (i, i, -10 - i))
        build_resume_index(self.con)
        alpha = self.con.execute("SELECT * FROM team_resume_seasons WHERE year=2024 AND program_id=1").fetchone()
        probabilities = [_win_probability(-22 + diff, sport_slug="cfb") for diff in (4, 12)]
        self.assertAlmostEqual(alpha["cutline_expected"], sum(probabilities))
        self.assertAlmostEqual(alpha["sor_prob"], probabilities[0] * probabilities[1])

    def test_own_slate_reproduces_index_and_unbeaten_probability(self):
        build_resume_index(self.con)
        for row in self.con.execute("SELECT * FROM schedule_grades JOIN programs USING(program_id)"):
            team = matchup_team(self.con, 1, row["slug"], row["year"])
            result = swap_schedule(self.con, self.sport, team, team)
            self.assertAlmostEqual(result.expected_wins, row["own_wins"])
            self.assertAlmostEqual(sum(result.distribution), 1)
            self.assertAlmostEqual(result.distribution[-1], row["own_unbeaten"])
            self.assertEqual(len(result.games), row["rated_games"])

    def test_swap_substitutes_owner_and_skips_only_unrated_games(self):
        a, b = [matchup_team(self.con, 1, slug, 2025) for slug in ("alpha", "beta")]
        swap = swap_schedule(self.con, self.sport, a, b)
        self.assertEqual(swap.skipped, 1)
        self.assertEqual([(g.opponent["slug"], g.site, g.substituted) for g in swap.games],
                         [("beta", "away", True), ("gamma", "neutral", False)])
        self.assertAlmostEqual(swap.games[0].probability, _win_probability(12 - 3, sport_slug="cfb"))
        self.assertAlmostEqual(swap.games[1].probability, _win_probability(12 + 12, sport_slug="cfb"))


class PageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def app(self, state="ready"):
        db = self.root / f"{state}.sqlite3"
        c = sqlite3.connect(db)
        c.execute("PRAGMA synchronous=OFF")
        football(c)
        if state == "ready":
            build_resume_index(c)
        if state == "old":
            c.executescript("DROP TABLE schedule_grades; DROP TABLE team_resume_seasons;")
        c.commit()
        c.close()
        app = create_app(db, self.root)
        self.addCleanup(app.close)
        return app

    def page(self, app, url):
        code, _, data = _wsgi_call(app, url)
        self.assertEqual(code, 200, url)
        return html.fromstring(data.decode())

    def test_both_sports_are_canonical_and_discoverable(self):
        fx = _Season(self.root / "basketball")
        fx.game("t40", "t45", 70, 65)
        build_impact_index(fx.con)
        build_resume_index(fx.con)
        basketball = fx.app()
        self.addCleanup(basketball.close)
        for slug, app in (("cfb", self.app()), ("cbb", basketball)):
            sitemap = ElementTree.fromstring(_wsgi_call(app, "/sitemap.xml")[2])
            for route in ("resume", "schedule-swap"):
                path = f"/{slug}/{route}"
                self.assertIn(PUBLIC_ORIGIN + path, [loc.text for loc in sitemap.findall(".//{*}loc")])
                page = self.page(app, path)
                self.assertEqual(page.xpath("//header//a[@aria-current='page']/@href"), [path])
                self.assertEqual(page.xpath("//link[@rel='canonical']/@href"), [PUBLIC_ORIGIN + path])
                self.assertTrue(page.xpath("string(//meta[@name='description']/@content)"))
                self.assertEqual(page.xpath("//main/form[@method='get']/@action"), [path])
                self.assertEqual(_wsgi_call(app, path, method="HEAD")[2], b"")
        self.assertIn("#45 bubble", self.page(basketball, "/cbb/resume").text_content())
        swapped = self.page(basketball, "/cbb/schedule-swap?team=t40&schedule=t45")
        self.assertEqual(swapped.xpath("string(//section[@id='swap']//tbody/tr/td[last()])"),
                         f"{_win_probability(5 - 3, sport_slug='cbb'):.1%}")

    def test_national_ranks_survive_conference_filter_and_related_links(self):
        app = self.app()
        page = self.page(app, "/cfb/resume?season=2025&conference=east")
        standings = page.xpath("//section[@id='standings']//tbody/tr")
        self.assertEqual([r.get("id") for r in standings], ["team-gamma", "team-alpha"])
        self.assertEqual([r[0].text_content() for r in standings], ["1", "3"])
        self.assertEqual([r[5].text_content() for r in standings], ["+2", "−2"])
        self.assertEqual([r[6].text_content() for r in standings], ["1–0–1", "0–1–1"])
        self.assertEqual(page.xpath("//section[@id='grinders']//tbody//a/text()"), ["Gamma"])
        self.assertEqual(page.xpath("//section[@id='paper']//tbody//a/text()"), ["Alpha"])
        own_url, = standings[0].xpath("td/a/@href")
        own = self.page(app, own_url)
        self.assertIn(standings[0][7].text_content(), own.xpath("string(//section[@id='swap'])"))
        self.assertFalse(own.xpath("//section[@id='reverse']"))
        team = self.page(app, "/cfb/teams/alpha/2025")
        self.assertEqual(team.xpath("//nav/a[.='Strength of Record #3']/@href"),
                         ["/cfb/resume?season=2025#team-alpha"])
        live = self.page(app, "/cfb/teams/alpha/2026")
        self.assertIn("/cfb/schedule-swap?team=Alpha&year=2026", live.xpath("//main//a/@href"))
        self.assertIn("/cfb/resume?season=2026", self.page(app, "/cfb/playoff").xpath("//main//a/@href"))

    def test_record_books_filter_finished_seasons_and_grade_perfect_records(self):
        app = self.app()
        page = self.page(app, "/cfb/resume?view=all-time&era=2025-2026")
        self.assertEqual(page.xpath("//section[@id='strongest']//tbody/tr/td[1]/a/text()"), ["2025"] * 3)
        self.assertEqual(page.xpath("string(//section[@id='strongest']//tbody/tr[1]/th)"), "Gamma")
        self.assertEqual(page.xpath("//form/input[@name='view']/@value"), ["all-time"])
        swap = self.page(app, "/cfb/schedule-swap")
        self.assertEqual(swap.xpath("//section[@id='perfect']//tbody/tr/th/a/text()"), ["Alpha"])
        self.assertEqual(set(swap.xpath("//section[@id='roads']//tbody/tr/td[1]/a/text()")), {"2024", "2025"})

    def test_cross_era_two_way_swap_is_explicit_and_has_every_total(self):
        page = self.page(self.app(), "/cfb/schedule-swap?team=alpha&year=2024&schedule=beta&schedule_year=2025")
        self.assertIn("Cross-era hypothetical", page.text_content())
        self.assertIn("retrospective closing CORS", page.text_content())
        self.assertIn("2026 venue", page.text_content())
        self.assertIn("1 unrated opponent skipped", page.xpath("string(//section[@id='swap'])"))
        self.assertIn("Beta (substitute)", page.xpath("string(//section[@id='swap']//tbody/tr[1]/th)"))
        self.assertEqual(page.xpath("string(//section[@id='swap']//tbody/tr[1]/td[4])"), "−2.00")
        for key, title in (("swap", "2024 Alpha on 2025 Beta"), ("reverse", "2025 Beta on 2024 Alpha")):
            section, = page.xpath(f"//section[@id='{key}']")
            self.assertIn(title, section.xpath("string(h2)"))
            self.assertIn("Unbeaten", section.text_content())
            self.assertEqual(len(section.xpath(".//tbody/tr")), 2)
            self.assertEqual(section.xpath("details/ol/li/span[1]/text()"), ["0", "1", "2"])

    def test_empty_or_missing_tables_preserve_pages_and_allow_swaps(self):
        for state in ("empty", "old"):
            with self.subTest(state=state):
                app = self.app(state)
                self.assertIsNone(resume_link(app._db(), "cfb", "alpha", 1, 2025))
                self.assertFalse(self.page(app, "/cfb/teams/alpha/2025").xpath("//nav/a[starts-with(.,'Strength of Record')]"))
                for url in ("/cfb/resume", "/cfb/resume?view=all-time", "/cfb/schedule-swap"):
                    page = self.page(app, url)
                    self.assertFalse(page.xpath("//main//tbody/tr"))
                    self.assertTrue(page.xpath("//head/link[@rel='canonical']"))
                swap = self.page(app, "/cfb/schedule-swap?team=alpha&year=2025&schedule=beta")
                self.assertEqual(len(swap.xpath("//section[@id='swap']//tbody/tr")), 2)

    def test_invalid_filters_and_program_inputs_cannot_add_markup(self):
        app = self.app()
        payload = '"><script>alert(1)</script><input autofocus="'
        for path, params in (
            ("/cfb/resume", {"season": "9" * 5000, "conference": payload}),
            ("/cfb/resume", {"view": "all-time", "era": payload}),
            ("/cfb/schedule-swap", {"team": payload, "year": payload, "schedule": payload, "schedule_year": payload}),
        ):
            page = self.page(app, path + "?" + urlencode(params))
            self.assertFalse(page.xpath("//main//script|//main//*[@autofocus]"))
            self.assertFalse(page.xpath("//section[@id='swap']"))
        self.assertEqual(page.xpath("//form//input[@name='team']/@value"), [payload])
        self.assertIn("Choose two programs", page.text_content())


if __name__ == "__main__":
    unittest.main()
