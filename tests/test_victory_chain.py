"""Offline victory-chain checks against a small, deliberately cyclic archive."""

from pathlib import Path
import sqlite3
import tempfile
import unittest
from urllib.parse import urlencode
from xml.etree import ElementTree

from lxml import html

from tests.test_web_site import _wsgi_call
from web.app import create_app
from web.schema import init_database
from web.victory_chain import load_graph


class VictoryChainTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "release.sqlite3"
        self.con = con = sqlite3.connect(self.path)
        self.addCleanup(con.close)
        con.row_factory = sqlite3.Row
        init_database(con)
        con.executescript("""
            BEGIN;
            INSERT INTO sports VALUES (1,'cfb','College football','FBS',2026,'',''),
                                      (2,'cbb','Men’s college basketball','Division I',2027,'','');
            INSERT INTO seasons(season_id,sport_id,year,label,is_final) VALUES
                (1,1,2026,'2026',0), (2,1,2025,'2025',1), (3,2,2027,'2026–27',0);
            INSERT INTO programs(program_id,sport_id,slug,canonical_name) VALUES
                (1,1,'alpha','Alpha'), (2,1,'bravo','Bravo'), (3,1,'cedar','Cedar'),
                (4,1,'delta','Delta'), (5,1,'echo','Echo'), (6,1,'foxtrot','Foxtrot'),
                (7,2,'17','Alpha'), (8,2,'42','A&M');
            INSERT INTO season_members(season_id,program_id,rank,record_text,rating,conference) VALUES
                (1,1,1,'1-2',20,'X'), (1,2,3,'2-2',16,'X'), (1,3,2,'1-1',18,'X'),
                (1,4,4,'3-2',14,'X'), (1,5,5,'0-0',12,'X'),
                (2,1,2,'0-1',10,'X'), (2,4,1,'1-0',15,'X'), (2,6,3,'0-0',8,'X'),
                (3,7,2,'0–1',10,'Y'), (3,8,1,'1–0',14,'Y');
        """)
        # Delta can reach Alpha through either Cedar or Bravo. Cedar won earlier
        # and ranks higher, but Bravo has the lower program ID.
        self.game(10, 4, 3, 24, 21)
        self.game(11, 1, 3, 14, 17, week=2)
        self.game(12, 2, 4, 17, 24, week=4, day="2026-09-26", line=-4.5)
        self.game(13, 2, 1, 21, 20, week=5, neutral=True, line=3)
        self.game(14, 4, 2, 42, 7, week=6)
        self.game(15, 2, 4, 17, 10, week=7, line=0)
        self.game(16, 1, 4, 27, 20, week=8, line=-3)
        self.game(20, 4, 1, 28, 14, season=2)
        self.game(30, 7, 8, 65, 81, season=3, day="2026-11-09")
        con.commit()
        self.app = create_app(self.path, self.path.parent)
        self.addCleanup(self.app.close)

    def game(self, key, home, away, home_score, away_score, *, season=1, week=1, day="", neutral=False,
             line=None, status="final"):
        self.con.execute("""
            INSERT INTO games(game_id,archive_game_id,season_id,week,game_date,neutral_site,status,
                              home_school,away_school,home_program_id,away_program_id,
                              home_score,away_score,home_handicap_num)
            SELECT ?,?,?,?,?,?,?,h.canonical_name,a.canonical_name,h.program_id,a.program_id,?,?,?
            FROM programs h, programs a WHERE h.program_id=? AND a.program_id=?
        """, (key, key + 100, season, week, day, neutral, status, home_score, away_score, line, home, away))

    def page(self, url):
        code, _, body = _wsgi_call(self.app, url)
        self.assertEqual(code, 200, url)
        return html.fromstring(body.decode())

    def test_shortest_paths_cycles_disconnected_and_season_isolation(self):
        graph = load_graph(self.con, 1)
        self.assertEqual(graph.shortest_chain(4, 1), [12, 13])
        self.assertEqual(graph.shortest_chain(1, 4), [16])
        self.assertEqual(graph.shortest_chain(1, 1), [])
        self.assertIsNone(graph.shortest_chain(4, 5))
        self.assertIsNone(graph.shortest_chain(5, 1))
        self.assertEqual(graph.distances_to(1), {1: 0, 2: 1, 3: 1, 4: 2})
        prior = load_graph(self.con, 2)
        self.assertEqual(prior.shortest_chain(4, 1), [20])
        self.assertIsNone(prior.shortest_chain(1, 4))

    def test_rematches_prefer_week_date_margin_then_id_in_each_direction(self):
        self.game(45, 4, 2, 42, 0, week=4, day="2026-09-27")
        self.game(44, 4, 2, 41, 0, week=4)
        self.game(43, 4, 2, 31, 7, week=4, day="2026-09-26")
        self.game(42, 2, 4, 14, 38, week=4, day="2026-09-26")
        graph = load_graph(self.con, 1)
        self.assertEqual(graph.shortest_chain(4, 2), [42])
        self.assertEqual(graph.shortest_chain(2, 4), [15])
        self.assertEqual(graph.shortest_chain(4, 1), [42, 13])

    def test_only_decided_member_finals_can_connect_teams(self):
        self.game(50, 5, 1, 10, 10)
        self.game(51, 5, 1, None, 0)
        self.game(52, 5, 1, 10, None)
        self.game(53, 5, 1, None, None, status="scheduled")
        self.game(54, 5, 1, 10, 0, status="cancelled")
        self.game(55, 1, 5, 10, 0, status="postponed")
        self.game(56, 5, 6, 10, 0)
        self.game(57, 6, 1, 10, 0)
        self.game(58, 5, 1, 10, 0, status="scheduled")
        graph = load_graph(self.con, 1)
        self.assertEqual(set(graph.teams), {1, 2, 3, 4, 5})
        self.assertEqual(graph.wins[5], {})
        self.assertNotIn(5, graph.distances_to(1))
        self.assertIsNone(graph.shortest_chain(1, 5))

    def test_tied_leaders_use_lowest_program_id_and_membership_can_be_empty(self):
        self.con.execute("UPDATE season_members SET rank=1 WHERE season_id=1 AND program_id=3")
        self.con.execute("DELETE FROM season_members WHERE season_id=2")
        self.con.commit()
        page = self.page("/cfb/victory-chain")
        self.assertIn("Alpha (1–2) is the 2026 CORS #1", page.text_content())
        self.assertIn("No ranked teams", self.page("/cfb/victory-chain?year=2025").text_content())

    def test_every_member_grouped_once_with_links_to_the_leader(self):
        page = self.page("/cfb/victory-chain")
        self.assertEqual(page.xpath("//main/form[@method='get']/@action"), ["/cfb/victory-chain"])
        self.assertEqual(page.xpath("//main/form//select[@name='year']/option[@selected]/@value"), ["2026"])
        self.assertEqual(page.xpath("//main/form//input[@list='programs']/@name"), ["a", "b"])
        self.assertIn("no predictive significance", page.text_content())
        rows = page.xpath("//main//tbody/tr")
        self.assertEqual([(r[0].text_content(), r[1].text, r[2].xpath(".//*[@data-school or @href]/text()"))
                          for r in rows], [
            ("0 wins", "1", ["Alpha"]), ("1 win", "2", ["Cedar", "Bravo"]),
            ("2 wins", "1", ["Delta"]), ("No chain", "1", ["Echo"]),
        ])
        for team, wins in (("cedar", 1), ("bravo", 1), ("delta", 2), ("echo", 0)):
            href = f"/cfb/victory-chain?year=2026&a={team}&b=alpha"
            self.assertIn(href, page.xpath("//main//tbody//a/@href"))
            self.assertEqual(len(self.page(href).xpath("//main//section[1]//li")), wins)

    def test_undefeated_leader_and_one_way_basketball_result(self):
        page = self.page("/cbb/victory-chain")
        self.assertIn("A&M is undefeated.", page.text_content())
        self.assertEqual(page.xpath("//main//tbody/tr/th/strong/text()"), ["0 wins", "No chain"])
        href, = page.xpath("//main//tbody//a/@href")
        self.assertEqual(href, "/cbb/victory-chain?year=2027&a=17&b=42")
        pair = self.page(href)
        self.assertIn("No chain", pair.xpath("string(//main//section[1])"))
        self.assertEqual(pair.xpath("//main//section[2]/h2/text()"), ["A&M → Alpha · 1 win"])
        self.assertIn("Nov 9, 2026 · Away · No CORS line", pair.text_content())

    def test_both_directions_show_archived_games_and_winner_lines(self):
        page = self.page("/cfb/victory-chain?year=2026&a=Delta&b=alpha")
        self.assertEqual(page.xpath("//main//section/h2/text()"), ["Delta → Alpha · 2 wins", "Alpha → Delta · 1 win"])
        self.assertEqual([el.text_content() for el in page.xpath("//main//li/small")], [
            "Week 4 · Sep 26, 2026 · Away · Upset (+4.5)",
            "Week 5 · Neutral site · Upset (+3)",
            "Week 8 · Home · Favorite (−3)",
        ])
        pair = self.page("/cfb/victory-chain?a=bravo&b=delta")
        self.assertIn("Week 7 · Home · Pick’em", pair.text_content())
        self.assertEqual(pair.xpath("//main//li/a/text()"), ["17–10", "24–17"])

    def test_each_score_links_to_the_same_final_with_the_right_teams_in_chain_order(self):
        for sport, year, a, b, chains in (
            ("cfb", 2026, "delta", "alpha", ([12, 13], [16])),
            ("cfb", 2026, "cedar", "bravo", ([11, 16, 12], [15, 10])),
            ("cfb", 2025, "alpha", "delta", ([], [20])),
            ("cbb", 2027, "17", "42", ([], [30])),
        ):
            page = self.page(f"/{sport}/victory-chain?year={year}&a={a}&b={b}")
            for panel, chain in zip(page.xpath("//main//section"), chains, strict=True):
                for card, key in zip(panel.xpath(".//li"), chain, strict=True):
                    game = self.con.execute("SELECT * FROM games WHERE game_id=?", (key,)).fetchone()
                    home, away = game["home_school"], game["away_school"]
                    hs, vs = game["home_score"], game["away_score"]
                    self.assertEqual(card.xpath(".//*[@data-school]/text()"), [home, away] if hs > vs else [away, home])
                    link, = card.xpath("a")
                    self.assertEqual(link.text, f"{max(hs, vs)}–{min(hs, vs)}")
                    self.assertEqual(link.get("href"), f'/{sport}/picks/{year}/game-{game["archive_game_id"]}')
                    recap = self.page(link.get("href"))
                    self.assertIn(f"Final · {away} {vs}, {home} {hs}", recap.xpath("string(//meta[@property='og:title']/@content)"))

    def test_fallback_to_game_anchor_without_a_recap(self):
        self.con.execute("UPDATE games SET archive_game_id=NULL, excitement_anchor='fixture-12' WHERE game_id=12")
        self.con.commit()
        pair = self.page("/cfb/victory-chain?a=delta&b=alpha")
        self.assertEqual(pair.xpath("//main//li/a[text()='24–17']/@href"), ["/cfb/2026/excitement#fixture-12"])

    def test_unknown_same_team_nonmembers_and_unsafe_input(self):
        attack = '"><script>alert(1)</script>'
        for query, message in (
            ({"a": "Delta", "b": "delta"}, "same team"),
            ({"a": "echo"}, "Choose both teams"),
            ({"a": "alpha", "b": "foxtrot"}, "outside the 2026 rankings"),
            ({"year": "2027"}, "Unknown season"),
            ({"year": "9" * 5000}, "Unknown season"),
            ({"a": attack, "b": "alpha"}, "No team matches"),
            ({"year": attack, "a": attack, "b": attack}, "Unknown season"),
        ):
            with self.subTest(message=message):
                page = self.page("/cfb/victory-chain?" + urlencode(query))
                self.assertIn(message, page.text_content())
                self.assertFalse(page.xpath("//main//script | //main//li | //main//tbody"))
                self.assertEqual(page.xpath("//main/form//input/@value"), [query.get("a", ""), query.get("b", "")])

    def test_compare_prefers_selected_then_latest_shared_ranked_season(self):
        for params, expected in (
            ("a=delta&b=alpha", "year=2026&a=delta&b=alpha"),
            ("a=delta&b=alpha&year=2025", "year=2025&a=delta&b=alpha"),
            ("a=foxtrot&b=alpha&year=2026", "year=2025&a=foxtrot&b=alpha"),
            ("a=foxtrot&b=echo", None),
        ):
            page = self.page("/cfb/compare?" + params)
            links = page.xpath("//main//a[starts-with(@href, '/cfb/victory-chain?')]/@href")
            self.assertEqual(links, ["/cfb/victory-chain?" + expected] if expected else [])

    def test_navigation_changelog_and_sitemap_for_both_sports(self):
        code, _, xml = _wsgi_call(self.app, "/sitemap.xml")
        self.assertEqual(code, 200)
        locations = [el.text for el in ElementTree.fromstring(xml).iterfind(".//{*}loc")]
        changelog = self.page("/changelog")
        for sport in ("cfb", "cbb"):
            path = f"/{sport}/victory-chain"
            page = self.page(path)
            self.assertEqual(page.xpath("//header//a[@aria-current='page']/@href"), [path])
            self.assertEqual(page.xpath("//main/h1/text()"), ["Six Degrees of Victory"])
            self.assertIn(path, changelog.xpath("//main/article[div/h2='Six Degrees of Victory']//a/@href"))
            self.assertIn("https://sportsrank.top" + path, locations)
            self.assertEqual(page.xpath("//link[@rel='canonical']/@href"), ["https://sportsrank.top" + path])
            self.assertTrue(page.xpath("string(//meta[@name='description']/@content)"))
