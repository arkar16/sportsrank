from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from bs4 import BeautifulSoup

from cfb.reference_archive import Game as RefGame, Season as RefSeason, Standing as RefStanding
from cfb.reference_markup import PagePresentation
from cbb.home import landing_page
from cbb.issued import grade_edition
from cbb.record_book import build
from cbb.replay import _replay
from cbb.source import Game, Season, Team


def instant(stamp):
    return datetime.fromisoformat(stamp)


class BasketballBookTests(unittest.TestCase):
    def test_standings_and_home_compare_to_an_available_archived_week(self):
        def checkpoint(year, week, schools):
            return {
                "week": week, "cutoff_utc": f"{year - 1}-12-{week:02d}T12:00:00+00:00",
                "rows": [dict(team_id=team_id, school=school, rank=rank, cors=rating, wins=3, losses=1,
                              conference="ACC", mov=2.0, sos=1.0)
                         for rank, (team_id, school, rating) in enumerate(schools, 1)],
            }

        seasons = []
        for year in (2020, 2021):
            first = checkpoint(year, 2, [(1, "A & M", 10.00), (2, "B", 8.00)])
            latest = checkpoint(year, 5, [(2, "B", 12.50), (1, "A & M", 9.50)])
            seasons.append(dict(season=year, rankings=[first, latest], final_cutoff_utc=latest["cutoff_utc"],
                                final_rankings=latest["rows"], forecasts=[]))
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            archives, routes, presentation = build(root, seasons, instant("2020-12-07T12:00:00+00:00"), set())
            sorter = 'script[src="/cfb/assets/sort-history.js"][defer]'
            for path, note in (
                ("seasons/2020/index.html", "Change since Week 2, the first archived ranking."),
                ("seasons/2020/weeks/final.html", "Change since Week 2, the first archived ranking."),
                ("seasons/2021/index.html", "Change since Week 2."),
                ("seasons/2021/weeks/5.html", "Change since Week 2."),
            ):
                with self.subTest(path=path):
                    page = BeautifulSoup((root / path).read_bytes(), "html.parser")
                    self.assertIn(note, page.get_text())
                    table = page.select_one('table[data-sortable="rankings"]')
                    self.assertIsNotNone(table)
                    self.assertEqual([td.text for td in table.select("tbody tr:first-child td[data-sort-value]")],
                                     ["+1", "+4.50"])
                    self.assertEqual([th.text for th in table.select("thead th")][-2:],
                                     ["Average margin", "Schedule strength"])
                    self.assertEqual(len(page.select(sorter)), 1)

            page = BeautifulSoup(landing_page(archives, routes, presentation, latest,
                                              root / "editions/2020-12-05T120000Z.html", []), "html.parser")
            table = page.select_one('table.home-rankings[data-sortable="rankings"]')
            self.assertIsNotNone(table)
            self.assertEqual([th.small.text for th in table.select("th[data-sort-field]")], ["vs Week 2", "vs Week 2"])
            self.assertEqual([(td.text, td["data-sort-value"]) for td in table.select("tbody tr:first-child td[data-sort-value]")],
                             [("+1", "1"), ("+4.50", "4.50")])
            self.assertEqual(len(page.select(sorter)), 1)

    def test_delta_cors_preserves_replay_precision_and_home_handles_final_and_gaps(self):
        from decimal import Decimal

        def checkpoint(year, week, schools, *, cut=None):
            return {
                "week": week,
                "cutoff_utc": cut or f"{year - 1}-12-{week + 1:02d}T12:00:00+00:00",
                "rows": [dict(team_id=row[0], school=row[1], rank=rank, cors=row[2], wins=3, losses=1,
                              conference=row[3] if len(row) > 3 else "ACC", mov=2.0, sos=1.0)
                         for rank, row in enumerate(schools, 1)],
            }

        prior = checkpoint(2027, 2, [
            (1, "Alabama", 12.750), (2, "Oregon", 2.010), (3, "Georgia Tech", 1.990),
            (4, "Duke", 2.675, "Conf A"), (5, "Kansas", 2.675, "Conf A"),
            (6, "Texas", 2.676, "Conf Z"), (7, "UCLA", 2.676, "Conf Z"), (8, "Beta", 0.10),
        ])
        current = checkpoint(2027, 5, [
            (3, "Georgia Tech", 2.005), (1, "Alabama", 2.005), (2, "Oregon", 2.005),
            (4, "Duke", 2.675, "Conf A"), (5, "Kansas", 2.675, "Conf A"),
            (6, "Texas", 2.676, "Conf Z"), (7, "UCLA", 2.676, "Conf Z"), (8, "Beta", 0.10),
        ])
        season = dict(
            season=2027,
            rankings=[prior, current],
            final_cutoff_utc=current["cutoff_utc"],
            final_rankings=current["rows"],
            forecasts=[{
                "game_id": 101,
                "cutoff_utc": f"2026-12-03T12:00:00+00:00",
                "start_utc": "2026-12-20T20:00:00+00:00",
                "home_team_id": 1, "away_team_id": 8,
                "home_team": "Alabama", "away_team": "Beta",
                "home_points": 72, "away_points": 63,
                "home_margin": 5.0, "actual_home_margin": 9, "neutral_site": False, "status": "final",
            }],
        )
        # Ensure Week 4 game is ingested even though checkpoint 4 is skipped.
        season["forecasts"][0]["cutoff_utc"] = prior["cutoff_utc"]
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            archives, routes, presentation = build(root, [season], instant("2027-01-15T12:00:00+00:00"), set())
            for rel in ("seasons/2027/index.html", "seasons/2027/weeks/5.html"):
                page = BeautifulSoup((root / rel).read_bytes(), "html.parser")
                got = [
                    (tr.th.get_text(strip=True), tr.select("td")[2].text, " ".join(tr.select("td")[2]["class"]))
                    for tr in page.select('table[data-sortable="rankings"] tbody tr')[:3]
                ]
                self.assertEqual(got, [
                    ("Georgia Tech", "+0.02", "num rise"),
                    ("Alabama", "-10.74", "num fall"),
                    ("Oregon", "0.00", "num"),
                ], rel)

            # Program page ratings match main's two-decimal formatting (including 2.675 -> 2.67).
            prog = BeautifulSoup((root / "teams/3/2027.html").read_bytes(), "html.parser")
            self.assertIn("2.00", [td.text for td in prog.select("table tbody td")])
            duke_prog = BeautifulSoup((root / "teams/4/2027.html").read_bytes(), "html.parser")
            self.assertIn("2.67", [td.text for td in duke_prog.select("table tbody td")])

            # Conference comparisons keep main's two-decimal rounding (Conf Z at 2.68 beats Conf A at 2.67).
            conf_page = BeautifulSoup((root / "conferences/2027.html").read_bytes(), "html.parser")
            conf_means = [(tr.th.get_text(strip=True), tr.select("td")[2].text)
                          for tr in conf_page.select("table tbody tr")]
            self.assertEqual(conf_means[:2], [("Conf Z", "2.68"), ("Conf A", "2.67")])

            # Inject a Week 4 game matching web/render.py's gap scenario (W2, W5 + W4 game),
            # and request missing Week 9 dated later -> heading uses selected Week 5 cutoff (Dec 06, 2026).
            archives[-1].games.append(RefGame(4, "Alabama", "Beta", 72, 63, Decimal("-5.00")))
            home_soup = BeautifulSoup(
                landing_page(archives, routes, presentation, {"week": 9, "cutoff_utc": "2026-12-29T12:00:00+00:00"},
                             root / "editions/2027-01-15T120000Z.html", []),
                "html.parser",
            )
            self.assertIn("Rankings for December 06, 2026", home_soup.select_one("p.edition").text)
            home_got = [
                (tr.th.get_text(strip=True), tr.select("td")[3].text, " ".join(tr.select("td")[3]["class"]))
                for tr in home_soup.select('table.home-rankings tbody tr')[:3]
            ]
            self.assertEqual(home_got, [
                ("Georgia Tech", "+0.02", "num rise"),
                ("Alabama", "-10.74", "num fall"),
                ("Oregon", "0.00", "num"),
            ])
            alabama_row = home_soup.select('table.home-rankings tbody tr')[1]
            self.assertIn("#8 Beta", alabama_row.select(".home-result")[0].get_text(" ", strip=True))

            # Completed FINAL archive on homepage compares vs Preseason (not Week 1).
            final_season = RefSeason(2026, {
                "W0": [RefStanding("Alpha", 1, Decimal("10"), "0-0", "ACC")],
                "W1": [RefStanding("Alpha", 1, Decimal("15"), "1-0", "ACC")],
                "W2": [RefStanding("Alpha", 1, Decimal("18"), "2-0", "ACC")],
                "FINAL": [RefStanding("Alpha", 1, Decimal("18"), "2-0", "ACC")],
            }, [])
            pres = PagePresentation({"Alpha": "/cbb/teams/1/index.html"}, {})
            final_home = BeautifulSoup(
                landing_page([final_season], {"Alpha": "/cbb/teams/1/index.html"}, pres,
                             {"week": 2, "cutoff_utc": "2026-04-07T12:00:00+00:00"},
                             root / "editions/2026-04-07T120000Z.html", []),
                "html.parser",
            )
            self.assertEqual([th.small.text for th in final_home.select("th[data-sort-field]")],
                             ["vs Preseason", "vs Preseason"])
            self.assertEqual(final_home.select_one("tbody tr").select("td")[3].text, "+8.00")

            # FINAL-only archive with a scored Week 20 game renders Last Week score and Season complete.
            final_only = RefSeason(
                2026,
                {"FINAL": [RefStanding("Alpha", 1, Decimal("18"), "2-0", "ACC")]},
                [RefGame(20, "Alpha", "Beta", 77, 70, Decimal("-3.00"))],
            )
            only_home = BeautifulSoup(
                landing_page([final_only], {"Alpha": "/cbb/teams/1/index.html"}, pres,
                             {"cutoff_utc": "2026-04-07T12:00:00+00:00"},
                             root / "editions/2026-04-07T120000Z.html", []),
                "html.parser",
            )
            only_row = only_home.select_one("tbody tr")
            self.assertEqual(only_row.select("td")[3].text, "—")
            self.assertIn("W vs Beta 77–70", only_row.select(".home-result")[0].get_text(" ", strip=True))
            self.assertEqual(only_row.select(".home-result")[1].get_text(" ", strip=True), "Season complete")
            only_text = only_home.get_text()
            self.assertNotIn("No games yet", only_text)
            self.assertNotIn("Week 0 forecasts", only_text)

    def test_best_rank_links_open_weekly_and_final_only_standings(self):
        schools = {90001: Team(90001, "A & M"), 90002: Team(90002, "B")}
        completed = _replay(Season(1982, schools, (
            Game(10, instant("1981-11-05T22:00Z"), 90001, 90002, False, "final", (60, 74)),
        )), (), 2., 1., 4.)
        future = _replay(Season(1983, schools, (
            Game(11, instant("1982-11-16T22:00Z"), 90001, 90002, False, "final", (71, 65)),
        )), (), 2., 1., 4.)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, routes, _ = build(root, [completed, future], instant("1982-11-10T23:00Z"), set())
            self.assertNotIn("Indiana", routes)
            for school, rank, href, title, aria_label, destination_heading in (
                ("A & M", "1", "/cbb/seasons/1982/weeks/0.html", "Preseason",
                 "1981–82 best rank 1, Preseason", "1981–82 basketball · Preseason"),
                ("B", "1", "/cbb/seasons/1982/weeks/1.html", "Week 1",
                 "1981–82 best rank 1, Week 1", "1981–82 basketball · Week 1"),
            ):
                with self.subTest(school=school):
                    history = BeautifulSoup((root / routes[school].removeprefix("/cbb/")).read_bytes(), "html.parser")
                    links = history.select("table tbody td:nth-of-type(4) a")
                    self.assertEqual(len(links), 1)
                    link = links[0]
                    self.assertEqual((link.text, link["href"], link["title"], link["aria-label"]),
                                     (rank, href, title, aria_label))
                    destination = root / link["href"].removeprefix("/cbb/")
                    page = BeautifulSoup(destination.read_bytes(), "html.parser")
                    self.assertEqual(page.h1.text, destination_heading)
            final = BeautifulSoup((root / "seasons/1982/weeks/final.html").read_bytes(), "html.parser")
            self.assertEqual(final.select_one('a[aria-current="page"]')["href"], "/cbb/seasons/1982/weeks/final.html")
            self.assertFalse((root / "seasons/1981/weeks").exists())
            self.assertFalse((root / "seasons/1983/weeks").exists())

    def test_navigation_and_results_follow_the_visible_checkpoint(self):
        schools = {1: Team(1, "A & M"), 2: Team(2, "B")}
        season = Season(2020, schools, (
            Game(10, instant("2019-11-05T22:00Z"), 1, 2, False, "final", (74, 60)),
            Game(11, instant("2019-11-12T22:00Z"), 2, 1, True, "final", (71, 65)),
        ))
        replay = _replay(season, (), 2., 1., 4.)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            build(root, [replay], instant("2019-11-12T23:00Z"), {1})
            def read(path):
                return BeautifulSoup((root / path).read_bytes(), "html.parser")
            page = read("teams/1/2020.html")
            scores = [row.find_all("td")[-1].text for row in page.select("table")[0].select("tbody tr")]
            self.assertIn("A & M first", page.select_one("thead").text)
            self.assertEqual(scores, ["74–60", "—"])
            self.assertIn("1–0", page.get_text())
            directory = read("teams/index.html")
            history = read("teams/1/index.html")
            self.assertIn("A & M", directory.select_one(".program-list").text)
            self.assertTrue(history.select_one('a[href="/cbb/teams/1/2020.html"]'))
            sorter = 'script[src="/cfb/assets/sort-history.js"][defer]'
            self.assertIsNotNone(history.select_one(sorter))
            self.assertIsNone(directory.select_one(sorter))
            self.assertIsNone(page.select_one(sorter))
            self.assertTrue(page.select_one('a[href="/cbb/teams/2/2020.html"]'))
            week1 = read("seasons/2020/weeks/1.html")
            self.assertEqual(len(week1.select("table")[0].select("tbody tr")), 2)
            self.assertEqual(week1.select_one('a[aria-current="page"]')["href"], "/cbb/seasons/2020/weeks/1.html")
            self.assertTrue(week1.select_one('a[href="/cbb/teams/1/2020.html"]'))
            self.assertFalse((root / "seasons/2020/weeks/2.html").exists())
            self.assertTrue((root / "seasons/2020/progression.html").is_file())
            self.assertTrue((root / "seasons/2020/progression.json").is_file())
            perf = read("performance/index.html")
            self.assertEqual(
                [c.text for c in perf.select("tbody tr")[0].select("td")][1:],
                ["1", "1", "0", "0", "100.0%", "1", "0", "0", "100.0%", "12.00", "12.00"],
            )
            self.assertEqual(perf.select("tbody tr")[0].td.a["href"], "/cbb/performance/2020/index.html")
            for artifact in ("performance/seasons.csv", "performance/2020/index.html",
                             "performance/2020/weekly.csv", "performance/2020/games.csv",
                             "performance/2020/report.json"):
                self.assertTrue((root / artifact).is_file(), artifact)

    def test_issued_grade_uses_printed_margin_and_verified_public_time(self):
        with TemporaryDirectory() as tmp:
            page = Path(tmp) / "edition.html"
            page.write_text('<h2>Game forecasts</h2><table><tbody><tr><td>tip</td><td>A</td>'
                            '<td>B</td><td>A</td><td>3.25</td></tr></tbody></table>')
            game = dict(start_utc="2026-11-19T20:00Z", actual_home_margin=-7, home_margin=8)
            fixtures = {("tip", "A", "B"): [(game, True)]}
            self.assertEqual(grade_edition(page, instant("2026-11-19T19:59Z"), fixtures),
                             ([(-3.25, -7)], 0, 0))
            self.assertEqual(grade_edition(page, instant(game["start_utc"]), fixtures), ([], 0, 1))
            fixtures[("tip", "A", "B")].append((game, True))
            self.assertEqual(grade_edition(page, instant("2026-11-19T19:59Z"), fixtures), ([], 1, 0))
