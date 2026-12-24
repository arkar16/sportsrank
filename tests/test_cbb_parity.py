"""Verify complete CBB website feature parity with CFB."""
from contextlib import closing
import sqlite3
import unittest

from bs4 import BeautifulSoup

from cbb.grade import grade_game, grade_performance

from tests.archive_site import app, asset_url, document, get, private_archive, published_routes, routes


class PerformanceGradingTests(unittest.TestCase):
    def test_grade_game_and_performance_metrics(self):
        # Home favored by 5, wins by 8 -> correct, cover, abs err 3
        self.assertEqual(grade_game(5.0, 8), ("correct", "cover", 3.0))
        # Home favored by 5, wins by 5 -> correct, push, abs err 0
        self.assertEqual(grade_game(5.0, 5), ("correct", "push", 0.0))
        # Away favored by 4 (-4), away wins by 2 (-2) -> correct, no_cover, abs err 2
        self.assertEqual(grade_game(-4.0, -2), ("correct", "no_cover", 2.0))
        # Away favored by 4 (-4), home wins by 3 (+3) -> incorrect, no_cover, abs err 7
        self.assertEqual(grade_game(-4.0, 3), ("incorrect", "no_cover", 7.0))
        # Pick'em -> pick_em, no_pick, abs err 6
        self.assertEqual(grade_game(0.0, 6), ("pick_em", "no_pick", 6.0))

        summary = grade_performance([(5.0, 8), (5.0, 5), (-4.0, -2), (-4.0, 3), (0.0, 6)])
        self.assertEqual(summary.games, 5)
        self.assertEqual((summary.wins, summary.losses, summary.pick_ems), (3, 1, 1))
        self.assertEqual((summary.covers, summary.no_covers, summary.pushes), (1, 2, 1))
        self.assertAlmostEqual(summary.winner_accuracy, 0.75)
        self.assertAlmostEqual(summary.line_coverage, 1 / 3)
        self.assertAlmostEqual(summary.mae, (3 + 0 + 2 + 7 + 6) / 5)


class TeamHistoryLinksTests(unittest.TestCase):
    def test_every_best_rank_links_to_a_published_checkpoint(self):
        for sport, route in (
            ("cfb", r"/cfb/\d{4}/(?:preseason|w\d+|final)"),
            ("cbb", r"/cbb/seasons/\d{4}(?:/weeks/(?:\d+|final))?"),
        ):
            directory = f"/{sport}/teams"
            directory_page = document(directory)
            paths = set(directory_page.xpath('//ul[@class="program-list"]/li/a/@href'))
            self.assertTrue(set(routes(rf"{directory}/[a-z0-9-]+")).issubset(paths))
            best_ranks = {}
            for path in sorted(paths):
                tables = document(path).xpath('//table[caption="Season history"]')
                self.assertEqual(len(tables), 1, path)
                table = tables[0]
                headings = table.xpath("thead/tr/th/text()")
                self.assertIn("Best rank", headings, path)
                column = headings.index("Best rank")
                rows = table.xpath("tbody/tr")
                self.assertTrue(rows, path)
                for row in rows:
                    cell = row[column]
                    links = cell.xpath("a")
                    self.assertEqual(len(links), 1, path)
                    link = links[0]
                    href = link.get("href")
                    rank = link.text_content().strip()
                    self.assertEqual(cell.text_content().strip(), rank, path)
                    self.assertRegex(rank, r"^[1-9]\d*$", path)
                    self.assertTrue(href, path)
                    self.assertRegex(href, f"^{route}$", path)
                    team_season, = row[0].xpath("a/@href")
                    best_ranks.setdefault(href, {})[team_season] = rank
            for href, expected in best_ranks.items():
                standings = document(href).xpath('//table[@aria-labelledby="cors-ranking"]/tbody/tr')
                ranks = {link: row[0].text for row in standings for link in row.xpath("th/a/@href")}
                for team, rank in expected.items():
                    self.assertEqual(ranks.get(team), rank, f"{team} best rank at {href}")


class CbbWebsiteParityTests(unittest.TestCase):
    def read(self, path):
        return BeautifulSoup(get(path), "lxml")

    def test_public_team_history_pages_are_the_only_team_pages_with_the_sorter(self):
        script_path = b"/cfb/assets/sort-history.js"
        sorter = f'<script src="{asset_url(script_path.decode())}" defer></script>'.encode()
        for sport in ("cfb", "cbb"):
            teams = f"/{sport}/teams"
            self.assertNotIn(script_path, get(teams))
            for path in routes(rf"{teams}/[a-z0-9-]+"):
                self.assertIn(sorter, get(path), path)
            for path in routes(rf"{teams}/[a-z0-9-]+/\d{{4}}"):
                self.assertNotIn(script_path, get(path), path)

    def test_cached_api_cors_seasons_have_weekly_progression_and_performance(self):
        for year in range(1949, 2028):
            base = f"/cbb/seasons/{year}"
            for suffix in ("", "/weeks/0", "/weeks/1", "/progression"):
                get(base + suffix)
            if year < 2027:
                get(base + "/weeks/final")
            get(f"/cbb/performance/{year}")
            get(base + "/progression.json", expected=404)
            for suffix in ("/weekly.csv", "/games.csv", "/report.json"):
                get(f"/cbb/performance/{year}{suffix}", expected=404)

    def test_api_seasons_have_weekly_changes_upsets_and_timed_games(self):
        for year in (2020, 2022, 2024, 2026):
            season = self.read(f"/cbb/seasons/{year}")
            self.assertIn("Change since Preseason.", season.get_text())
            self.assertIsNotNone(season.select_one("#cors-upsets"))
            self.assertIsNotNone(season.select_one(f'a[href="/cbb/seasons/{year}/progression"]'))
            self.assertIsNotNone(season.select_one(f'a[href="/cbb/performance/{year}"]'))
            first_team_link = season.select_one('table[aria-labelledby="cors-ranking"] tbody tr th a')
            self.assertRegex(first_team_link["href"], rf"^/cbb/teams/[^/]+/{year}$")

            week5 = self.read(f"/cbb/seasons/{year}/weeks/5")
            self.assertEqual(week5.select_one('a[aria-current="page"]')["href"], f"/cbb/seasons/{year}/weeks/5")
            self.assertIn("Tipoff (Eastern)", [th.text for th in week5.select("table")[-1].select("thead th")])
            self.assertRegex(week5.select("table")[-1].tbody.get_text(), r"\d{1,2}:\d{2} [AP]M")

            progression = document(f"/cbb/seasons/{year}/progression")
            self.assertIn(str(year - 1), progression.findtext(".//h1"))
            self.assertTrue(progression.xpath('//div[@aria-label="Ranking progression"]//tbody/tr'))
            self.assertFalse(progression.xpath('//a[contains(@href,"progression.json")]'))

    def test_historical_game_log_links_opponents_to_team_seasons_and_spreads_to_matchups(self):
        page = self.read("/cbb/teams/colorado-state/2020")
        table = page.select_one('table[aria-label="Rankings and games"]')
        headings = [th.find(string=True).strip() for th in table.select("thead th")]
        rows = table.select("tbody tr")
        self.assertGreater(len(rows), 20)
        card_opponents = set()
        for row in rows:
            cells = row.find_all(["th", "td"], recursive=False)
            # Later games in a week share the leading cells of its first row.
            columns = dict(zip(headings[-len(cells):], cells, strict=True))
            opponent = columns["Opponent"].find("a")
            if opponent is None:
                continue
            name = opponent.get_text(strip=True)
            href = opponent["href"]
            self.assertRegex(href, r"^/cbb/teams/[^/]+/2020$")
            self.assertTrue(href in published_routes(), href)

            spread = columns["CORS spread"]
            if spread.get_text(strip=True) != "—":
                link = spread.find("a")
                self.assertIsNotNone(link, name)
                card = document(link["href"])
                self.assertCountEqual(card.xpath('//span[@class="school"]/text()'), ["Colorado State", name])
                card_opponents.add(name)
        self.assertIn("Denver", card_opponents)
        self.assertRegex(page.get_text(), r"\d{1,2}:\d{2} [AP]M")

        history = self.read("/cbb/teams/colorado-state")
        self.assertTrue(history.find("a", string="2019–20"))

    def test_modern_seasons_and_current_forecasts_use_season_specific_team_links(self):
        season2027 = self.read("/cbb/seasons/2027")
        first_link = season2027.select_one('table[aria-labelledby="cors-ranking"] tbody tr th a')
        self.assertRegex(first_link["href"], r"^/cbb/teams/[a-z0-9-]+/2027$")
        self.assertIsNotNone(season2027.select_one('nav[aria-label="Games and forecasts"]'))

        # A former D-I opponent has a program history but no review for this season.
        expected = {
            name: f"/cbb/teams/{slug}/2027" if ranked_now else f"/cbb/teams/{slug}"
            for name, slug, ranked_now in app()._db().execute("""
                SELECT p.canonical_name, p.slug, MAX(sn.year = 2027)
                FROM programs p
                JOIN sports s ON s.sport_id = p.sport_id
                JOIN rankings r ON r.program_id = p.program_id
                JOIN checkpoints cp ON cp.checkpoint_id = r.checkpoint_id
                JOIN seasons sn ON sn.season_id = cp.season_id
                WHERE s.slug = 'cbb'
                GROUP BY p.program_id
            """)
        }
        current = self.read("/cbb/current")
        for row in current.select("#forecasts tbody tr"):
            for cell in row.find_all("td")[1:3]:  # Away and home
                name = cell.get_text(strip=True)
                links = [a["href"] for a in cell.select("a[href]")]
                self.assertEqual(links, [expected[name]] if name in expected else [], name)

    def test_performance_index_and_season_reports_match_cfb_structure(self):
        index = self.read("/cbb/performance")
        self.assertIsNotNone(index.select_one(".metrics"))
        self.assertIsNone(index.select_one('a[href$=".csv"], a[href$=".json"]'))
        seasons = [int(a["href"].split("/")[-1]) for a in index.select('tbody a[href^="/cbb/performance/"]')]
        self.assertCountEqual(seasons, range(1949, 2028))

        report_2026 = self.read("/cbb/performance/2026")
        self.assertIsNotNone(report_2026.select_one(".metrics"))
        self.assertIsNone(report_2026.select_one('a[href$=".csv"], a[href$=".json"]'))
        self.assertIsNotNone(report_2026.select_one("#weekly-performance"))
        self.assertIsNotNone(report_2026.select_one("#game-results"))

    def test_honors_pages_are_sortable_and_link_conferences(self):
        for name in ("champions", "last-place", "ncaa-champions"):
            page = self.read(f"/cbb/history/{name}")
            self.assertIsNotNone(page.select_one(f'script[src="{asset_url("/cfb/assets/sort-history.js")}"][defer]'), name)
        for name in ("champions", "last-place"):
            page = self.read(f"/cbb/history/{name}")
            conf_links = page.select('tbody a[href^="/cbb/conferences/"]')
            self.assertEqual(len(conf_links), len(range(1949, 2027)), name)
            for link in conf_links:
                self.assertTrue(link["href"] in published_routes(), link["href"])

    def test_big_sky_conference_is_unified_and_404_covers_both_sports(self):
        get("/cbb/conferences/big-sky-conference", expected=404)
        get("/cbb/conferences/big-sky/2020")
        get("/cbb/conferences/big-sky/2021")
        get("/cbb/conferences/big-sky/2027")

        missing = BeautifulSoup(get("/missing", expected=404), "lxml")
        hrefs = {a["href"] for a in missing.select("main a[href]")}
        self.assertIn("/cbb", hrefs)
        self.assertIn("/cbb/teams", hrefs)
        self.assertIn("/cbb/seasons", hrefs)
        for href in hrefs:
            self.assertTrue(href in published_routes(), href)

        home = self.read("/cbb")
        self.assertIsNotNone(home.select_one('a[href="/cbb/history/ncaa-champions"]'))


if __name__ == "__main__":
    unittest.main()
