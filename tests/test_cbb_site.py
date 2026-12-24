from datetime import datetime, timezone
import unittest

from bs4 import BeautifulSoup

from cbb.site import render_rankings


class BasketballPageTest(unittest.TestCase):
    def test_rankings_and_home_margin_are_visible_in_static_html(self):
        ranking = [{"rank": 1, "team_id": 19, "team": "A & M", "wins": 3, "losses": 1, "rating": 20.5}]
        game = {"tipoff": "Nov 20, 07:00 PM", "away": "A & M", "away_id": 19, "home_id": 20, "home": "B",
                "predicted_home_margin": -3.25}
        page = BeautifulSoup(render_rankings(2027, "2026-11-16T11:00:00Z", ranking, [game],
                                             datetime(2026, 11, 19, tzinfo=timezone.utc), logo_ids={19}), "html.parser")
        self.assertIn("2026–27", page.select_one(".edition").get_text())
        self.assertEqual([link["href"] for link in page.select(".masthead nav a")][:2],
                         ["/cfb/cfb.html", "/cbb/index.html"])
        tables = page.select("tbody tr")
        self.assertEqual(list(tables[0].stripped_strings), ["1", "A & M", "3–1", "20.50"])
        self.assertEqual(list(tables[1].stripped_strings)[-2:], ["A & M", "3.25"])
        images = page.select("img")
        self.assertEqual([image.parent.get_text() for image in images], ["A & M", "A & M"])
        for image in images:
            self.assertEqual(image["src"], "/cbb/assets/team-logos/19.png")
            self.assertEqual(image["alt"], "")


class PublishedLayoutTest(unittest.TestCase):
    def test_basketball_uses_football_record_book_layouts(self):
        from tests.archive_site import ASSETS, app, get, published_routes
        def read(path):
            return BeautifulSoup(get(path), "lxml")
        football = read("/cfb")
        basketball = read("/cbb")
        for selector in (".home-columns > section", ".year-archive"):
            self.assertEqual(len(basketball.select(selector)), len(football.select(selector)), selector)
        basketball_table, = basketball.select(".home-columns table")
        football_table, = football.select(".home-columns table")
        basketball_columns = [next(th.stripped_strings) for th in basketball_table.select("thead th")]
        football_columns = [next(th.stripped_strings) for th in football_table.select("thead th")]
        checkpoint, team_count = app()._db().execute("""
            SELECT cp.code, count(*) FROM sports sp
            JOIN seasons sn ON sn.sport_id = sp.sport_id AND sn.year = sp.current_season
            JOIN checkpoints cp ON cp.season_id = sn.season_id AND cp.code = sn.latest_checkpoint
            JOIN rankings r ON r.checkpoint_id = cp.checkpoint_id
            WHERE sp.slug = 'cbb' GROUP BY cp.checkpoint_id
        """).fetchone()
        expected = football_columns
        if checkpoint == "LIVE":
            expected = [*football_columns[:-2], "This week’s results", "Upcoming games"]
        self.assertEqual(basketball_columns, expected)
        rows = basketball_table.select("tbody tr")
        self.assertEqual([int(row.td.text) for row in rows], list(range(1, team_count + 1)))
        self.assertIsNone(basketball_table.find_parent("details"))
        self.assertTrue(basketball.select_one('a[href="/cbb/current#forecasts"]'))
        for row in rows:
            self.assertRegex(row.th.a["href"], r"^/cbb/teams/[a-z0-9-]+/\d{4}$")
            self.assertTrue(row.th.a["href"] in published_routes())
            program = app()._db().execute(
                "SELECT p.provider_id FROM programs p JOIN sports s USING(sport_id) WHERE s.slug='cbb' AND p.slug=?",
                (row.th.a["href"].split("/")[3],),
            ).fetchone()[0]
            if (ASSETS / f"cbb/assets/team-logos/{program}.png").is_file():
                self.assertEqual(row.th.img["src"], f"/cbb/assets/team-logos/{program}.png")
        self.assertTrue(basketball_table.select_one(".home-result:last-child .home-game-score"))
        self.assertTrue(basketball.select_one(".year-archive a"))
        for path, selector in (("/cbb/teams", ".program-list li"),
                               ("/cbb/teams/texas", ".rank-trend svg a"),
                               ("/cbb/teams/texas/2027", ".archive-nav + main table"),
                               ("/cbb/seasons/2027", ".season-standings #cors-upsets"),
                               ("/cbb/seasons/2027/weeks/1", ".week-links li"),
                               ("/cbb/current", ".sr-report #forecasts"),
                               ("/cbb/performance", ".sr-report-nav")):
            self.assertIsNotNone(read(path).select_one(selector), path)
