"""Title swing: conditional title chances for each remaining conference game."""

import json
import re
import unittest
from unittest import mock
from urllib.parse import urlencode

from lxml import html

from cfb.win_probability import win_probability
from web import simulator_index
from web.render_simulator import prepare_schedules, render_simulator
from web.simulator_index import (SWING_MIN_TRIALS, Fixture, Race, _title_swings, build_simulator_index,
                                 project)
from tests.test_simulator_rules_by_season import season_db


def fixture(key, league=True):
    return Fixture(key, 1, 0, 1, league, 0, .5, "", "")


def three_team_race(probability):
    # A and B have both beaten C. Their remaining game decides the top seed and its bye.
    return Race([{"rating": r, "canonical_name": n} for r, n in ((10, "A"), (10, "B"), (-10, "C"))],
                [1, 1, 0], [1, 1, 2], [1, 1, 0], [1, 1, 2], [[0, 0, 1], [0, 0, 1], [0, 0, 0]],
                [[0, 0, 1], [0, 0, 1], [1, 1, 0]],
                [Fixture("ab", 42, 0, 1, True, 10, probability, "B at A", "")], {})


class TitleSwing(unittest.TestCase):
    def test_exact_conditional_counts(self):
        # 1,000 trials. The home side wins the first 600. Team 0 takes 500 of
        # those titles and 50 of the 400 away wins; team 1 takes every other title.
        column = bytes([1] * 600 + [0] * 400)
        champions = bytearray([1] * 500 + [2] * 100 + [1] * 50 + [2] * 350)
        swings = _title_swings([fixture("g")], [column], champions, 3)
        team, home, away = swings["g"]
        self.assertEqual((team, home, away), (0, 500 / 600, 50 / 400))
        # Team 1's swing has the same size. The earlier team is reported.
        self.assertAlmostEqual(abs(home - away), abs(100 / 600 - 350 / 400))
        # Trials without a sole champion count in neither team's title chance.
        # Team 0's swing shrinks below team 1's, which is then reported.
        champions[0] = 0
        self.assertEqual(_title_swings([fixture("g")], [column], champions, 3)["g"], (1, 100 / 600, 350 / 400))
        # Nonconference games and titleless races have no swing.
        self.assertEqual(_title_swings([fixture("g", league=False)], [column], champions, 3), {})
        self.assertEqual(_title_swings([fixture("g")], [column], bytearray(1000), 3), {})

    def test_both_results_need_one_hundred_trials(self):
        champions = bytearray([1, 2] * 500)
        for home_wins, reported in ((SWING_MIN_TRIALS - 1, False), (SWING_MIN_TRIALS, True),
                                    (1000 - SWING_MIN_TRIALS, True), (1001 - SWING_MIN_TRIALS, False)):
            column = bytes([1] * home_wins + [0] * (1000 - home_wins))
            self.assertEqual("g" in _title_swings([fixture("g")], [column], champions, 2), reported, home_wins)

    def test_swing_matches_the_bracket_after_a_top_seed_game(self):
        p = win_probability(20, sport="basketball")
        sim = project(three_team_race(.8), "cbb", {}, 2027, "acc", 10000, correlated=False)
        team, home, away = sim.swings["ab"]
        # As top seed, a finalist plays the semifinal winner; otherwise it must beat C first.
        top, second = p * .5 + (1 - p) * p, p * .5
        self.assertIn(team, (0, 1))
        self.assertAlmostEqual(home, top if team == 0 else second, delta=.03)
        self.assertAlmostEqual(away, second if team == 0 else top, delta=.03)
        self.assertAlmostEqual(abs(home - away), (1 - p) * p, delta=.04)
        # With One Season, One Team enabled (default), an upset carries strength into the final.
        corr = project(three_team_race(.8), "cbb", {}, 2027, "acc", 10000)
        c_team, c_home, c_away = corr.swings["ab"]
        self.assertIn(c_team, (0, 1))
        if c_team == 1:
            self.assertGreater(c_away, top)
        else:
            self.assertLess(c_away, second)
        # A picked game, and one with too few upsets, report nothing.
        self.assertEqual(project(three_team_race(.8), "cbb", {"ab": "home"}, 2027, "acc", 1000).swings, {})
        self.assertEqual(project(three_team_race(.995), "cbb", {}, 2027, "acc", 10000).swings, {})

    def test_accumulation_leaves_every_probability_unchanged(self):
        sim = project(three_team_race(.8), "cbb", {}, 2027, "acc", 2000)
        with mock.patch.object(simulator_index, "_title_swings", return_value={}):
            plain = project(three_team_race(.8), "cbb", {}, 2027, "acc", 2000)
        self.assertTrue(sim.swings)
        sim.swings = {}
        self.assertEqual(sim, plain)


class StoredSwing(unittest.TestCase):
    TEAMS = ("Duke", "North Carolina", "Virginia", "Wake Forest")
    GAMES = [(2, 1, 2, "2027-01-10"), (2, 3, 4, "2027-01-10"), (3, 2, 3, "2027-01-17"), (3, 4, 1, "2027-01-17")]

    def schedules(self):
        con = season_db(self, "cbb", 2027, self.TEAMS, "ACC", self.GAMES)
        build_simulator_index(con)
        return con, con.execute("SELECT fixtures_json FROM conference_sim_schedules").fetchone()[0]

    def test_export_is_deterministic_and_keeps_the_original_five_items(self):
        con, first = self.schedules()
        _, second = self.schedules()
        self.assertEqual(first, second)
        rows = json.loads(first)
        self.assertEqual(len(rows), 4)
        for row in rows:
            self.assertEqual([type(v) for v in row[:5]], [str, int, float, str, str])
            swing = row[5]["title_swing"]
            self.assertIn(swing["team"], self.TEAMS)
            self.assertTrue(0 <= swing["home"] <= 1 and 0 <= swing["away"] <= 1)

    def test_sharing_the_work_between_cpus_changes_no_projection(self):
        con = season_db(self, "cbb", 2027, self.TEAMS, "ACC", self.GAMES)
        sid = con.execute("SELECT sport_id FROM sports WHERE slug='cbb'").fetchone()[0]
        race = simulator_index.load_race(con, "cbb", sid, 2027, "ACC")
        leagues = [(race, "cbb", 2027, name) for name in ("ACC", "Big 12", "SEC")]
        results = []
        for cpus in (1, 2):
            with mock.patch.object(simulator_index.os, "cpu_count", return_value=cpus):
                results.append(simulator_index._baseline_projections(leagues))
        self.assertEqual(*results)
        self.assertNotEqual(results[0][0], results[0][1])

    def page(self, con, **query):
        return html.fromstring(render_simulator(con, "cbb", {"conf": "acc", **query}))

    def swing_cells(self, page):
        return [row.xpath("td[3]")[0].text_content() for row in page.xpath('//tr[td/div[@role="group"]]')]

    def test_page_shows_the_swing_and_old_rows_still_render(self):
        con, stored = self.schedules()
        page = self.page(con)
        self.assertEqual(page.xpath("//table[not(@id)]//th/text()")[:4],
                         ["Date or week", "Game", "Home win chance", "Title swing"])
        cells = self.swing_cells(page)
        self.assertEqual(len(cells), 4)
        for cell, row in zip(cells, json.loads(stored)):
            swing = row[5]["title_swing"]
            points = round(abs(swing["home"] - swing["away"]) * 100)
            expected = f"{swing['team']} {points} {'pt' if points == 1 else 'pts'}" if points else "0 pts"
            self.assertEqual(cell, expected)

        # A release from before the title swing stored five items per game.
        old = json.dumps([row[:5] for row in json.loads(stored)], separators=(",", ":"))
        con.execute("UPDATE conference_sim_schedules SET fixtures_json=?", (old,))
        prepare_schedules.cache_clear()
        page = self.page(con)
        self.assertEqual(self.swing_cells(page), [""] * 4)
        self.assertEqual(len(page.xpath('//table[@id="race"]/tbody/tr')), 4)

        # Picks recalculate the swing for open games and clear it for picked ones.
        key = page.xpath('//input[@type="radio"]/@name')[0]
        picked = self.page(con, **{key: "home"})
        cells = self.swing_cells(picked)
        self.assertEqual(cells[0], "")
        self.assertTrue(all(re.fullmatch(r"(\D+ )?\d+ pts?|", c) for c in cells[1:]), cells)
        self.assertTrue(any(cells[1:]), cells)
        prepare_schedules.cache_clear()

    def test_unpicked_independent_mode_omits_correlated_swings(self):
        con, _ = self.schedules()
        correlated = self.page(con)
        self.assertTrue(any(self.swing_cells(correlated)))

        # Unpicked independent view must not display correlated title swings from default_rows.
        ind_stored = self.page(con, sim_mode="independent")
        self.assertEqual(self.swing_cells(ind_stored), [""] * 4)

        # Fallback live computation without stored independent baselines must also omit correlated swings.
        con.execute("DELETE FROM conference_sim_independent_baselines")
        prepare_schedules.cache_clear()
        ind_fallback = self.page(con, sim_mode="independent")
        self.assertEqual(self.swing_cells(ind_fallback), [""] * 4)

        # Picking an outcome in independent mode computes live independent swings for open games.
        key = ind_stored.xpath('//input[@type="radio"]/@name')[0]
        ind_picked = self.page(con, sim_mode="independent", **{key: "home"})
        cells = self.swing_cells(ind_picked)
        self.assertEqual(cells[0], "")
        self.assertTrue(any(cells[1:]), cells)
        prepare_schedules.cache_clear()


if __name__ == "__main__":
    unittest.main()
