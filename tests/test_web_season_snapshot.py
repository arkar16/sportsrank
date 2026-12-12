"""Team snapshots use the active ranking and the same games as the regular-season projection."""

from itertools import product
from math import prod
import unittest

from lxml import html

from tests.test_movers_and_remaining import _make_db, _seed_cp, _seed_sport
from web.render import _win_probability, render_program_season
from web.render_remaining import render_remaining
from web.season_snapshot import win_distribution


class SeasonSnapshotTests(unittest.TestCase):
    def test_exact_distribution_matches_every_outcome_and_expected_wins(self):
        for games in ([], [0., 1.], [.12, .55, .83, .94], [.5] * 8):
            expected = [0.] * (len(games) + 1)
            for outcomes in product([0, 1], repeat=len(games)):
                expected[sum(outcomes)] += prod(p if won else 1 - p for p, won in zip(games, outcomes))
            actual = win_distribution(games)
            self.assertEqual(len(actual), len(expected))
            for p, q in zip(actual, expected):
                self.assertAlmostEqual(p, q)
            self.assertAlmostEqual(sum(actual), 1.)
            self.assertAlmostEqual(sum(i * p for i, p in enumerate(actual)), sum(games))

    def setUp(self):
        self.db = _make_db()
        self.addCleanup(self.db.close)
        sid, self.season = _seed_sport(self.db, "cbb", 2027)
        _seed_cp(self.db, sid, self.season, "W0", "Preseason", 0, [("Alpha", 25, "1.00", "0–0", "East")])
        self.ids = _seed_cp(self.db, sid, self.season, "LIVE", "Live", 9990, [
            ("Alpha", 5, "7.00", "19–5", "East"), ("Bravo", 8, "7.00", "17–7", "East"),
        ])
        self.db.execute("INSERT INTO home_courts VALUES (?,?,?)", (self.season, self.ids["Bravo"], 5.0))

    def game(self, home="Alpha", away="Bravo", *, neutral=False, line=None, postseason=False, status="scheduled"):
        self.db.execute(
            "INSERT INTO games(season_id,week,home_school,away_school,home_program_id,away_program_id,"
            "neutral_site,home_handicap,postseason,status) VALUES (?,9,?,?,?,?,?,?,?,?)",
            (self.season, home, away, self.ids.get(home), self.ids.get(away), neutral, line, postseason, status),
        )

    def page(self):
        return html.fromstring(render_program_season(self.db, "cbb", "alpha", 2027))

    def test_trends_venue_milestone_and_issued_priority(self):
        self.game("Bravo", "Alpha")  # Road at Bravo's own court.
        self.game(neutral=True)
        self.game()  # Season's default home court.
        self.game(line="1.5")  # Issued line takes precedence.
        self.game(line="-99", postseason=True)
        self.game(line="-99", status="cancelled")
        page = self.page()
        snapshot, = page.xpath('//section[@class="season-snapshot"]')
        self.assertEqual(html.tostring(snapshot), html.tostring(self.page().xpath('//section[@class="season-snapshot"]')[0]))
        self.assertEqual(snapshot.xpath('.//svg/@aria-label'), [
            "Rank by update: Preseason #25, Live #5", "CORS by update: Preseason 1.00, Live 7.00",
        ])
        self.assertEqual(snapshot.xpath('.//polyline/@points'), ["4.0,39.0 156.0,5.0"] * 2)
        probs = [_win_probability(p, sport_slug="cbb") for p in (-5, 0, 3, -1.5)]
        self.assertEqual(snapshot.xpath("string(.//summary/strong)"), f"20+ wins · {1 - prod(1 - p for p in probs):.1%}")
        self.assertEqual(snapshot.xpath(".//li/span[1]/text()"), ["19", "20", "21", "22", "23"])
        self.assertEqual(snapshot.xpath(".//li/span[3]/text()"), [f"{p:.1%}" for p in win_distribution(probs)])
        expected = f"{19 + sum(probs):.1f}–{9 - sum(probs):.1f}"
        self.assertEqual(page.xpath('//*[@id="projected-season-record"]/strong/text()'), [expected])
        remaining = html.fromstring(render_remaining(self.db, "cbb", {}))
        self.assertEqual(remaining.xpath('string(//tr[th/a="Alpha"]/td[last()-1])'), expected)
        self.assertIn("/cbb/games?team=Alpha&season=2027", snapshot.xpath(".//a/@href"))

    def test_extreme_tails_are_grouped_and_all_central_totals_remain_visible(self):
        for _ in range(20):
            self.game(line="0")
        page = self.page()
        bars = page.xpath('//details[@class="win-totals"]//li')
        self.assertEqual([row[0].text for row in bars], ["≤ 21", *map(str, range(22, 37)), "≥ 37"])
        self.assertEqual([bars[i][2].text for i in (0, -1)], ["<0.1%", "<0.1%"])
        self.assertEqual(bars[8][2].text, "17.6%")

    def test_no_partial_or_postseason_totals_and_no_final_snapshot(self):
        self.game(postseason=True, line="-3")
        self.assertFalse(self.page().xpath('//details[@class="win-totals"]'))
        self.game(line="0")
        self.game(away="Unknown")
        page = self.page()
        self.assertFalse(page.xpath('//details[@class="win-totals"]'))
        self.assertEqual(page.xpath('string(//*[@id="projected-season-record"]/strong)'), "—")
        remaining = html.fromstring(render_remaining(self.db, "cbb", {}))
        self.assertEqual(remaining.xpath('string(//tr[th/a="Alpha"]/td[last()-1])'), "—")
        self.db.execute("UPDATE seasons SET is_final=1")
        self.assertFalse(self.page().xpath('//section[@class="season-snapshot"]'))

    def test_football_provisional_chance_and_six_win_milestone(self):
        sid, season = _seed_sport(self.db, "cfb", 2026)
        ids = _seed_cp(self.db, sid, season, "W11", "Week 11", 11, [
            ("Army", 64, "0.00", "5-6", "East"), ("Navy", 65, "0.00", "4-7", "East"),
        ])
        self.db.execute("INSERT INTO games(season_id,week,home_school,away_school,home_program_id,away_program_id,"
                        "neutral_site) VALUES (?,12,'Army','Navy',?,?,1)", (season, ids["Army"], ids["Navy"]))
        page = html.fromstring(render_program_season(self.db, "cfb", "army", 2026))
        self.assertEqual(page.xpath('string(//details[@class="win-totals"]/summary/strong)'), "6+ wins · 50.0%")
        self.assertEqual(page.xpath('//*[@id="projected-season-record"]/strong/text()'), ["5.5–6.5"])
        self.assertFalse(page.xpath('//section[@class="season-snapshot"]//svg'))
