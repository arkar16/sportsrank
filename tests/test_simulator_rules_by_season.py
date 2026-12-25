"""Conference race rules by season: confirmed sets, carry-forward and one-season exceptions."""

from dataclasses import replace
import io
from random import Random
import sqlite3
import unittest
from unittest import mock

from lxml import html

from scripts import verify_data_release as vdr
from web.conference_policies import (BASKETBALL, FOOTBALL, RULES, Step as S, policy_for, rules_for,
                                     rules_notes)
from web.conference_standings import MissingEvidence, Standings
from web.conference_tournament import tournament_for
from web.render_simulator import render_simulator
from web.schema import init_database
from web.season_clock import Game
from web import simulator_index
from web.simulator_index import Fixture, _trial_results, build_simulator_index, load_race, project
from tests.test_conference_race_rules import race_from_winners


def season_db(test, slug, year, teams, conference, games=()):
    """A one-conference serving database whose current season is `year`."""
    con = sqlite3.connect(":memory:")
    test.addCleanup(con.close)
    con.row_factory = sqlite3.Row
    init_database(con)
    name = "Football" if slug == "cfb" else "Men's Basketball"
    con.execute("INSERT INTO sports VALUES (1,?,?,'D1',?,'','')", (slug, name, year))
    con.execute("INSERT INTO seasons(season_id,sport_id,year,label,latest_checkpoint) VALUES(1,1,?,?,'W1')",
                (year, str(year)))
    for pid, team in enumerate(teams, 1):
        con.execute("INSERT INTO programs(program_id,sport_id,slug,canonical_name) VALUES(?,1,?,?)",
                    (pid, team.lower().replace(" ", "-"), team))
        con.execute("INSERT INTO season_members VALUES(1,?,?,?,'',?,0)", (pid, pid, 10 - pid, conference))
    for week, home, away, date in games:
        con.execute(
            "INSERT INTO games(season_id,week,game_date,home_program_id,away_program_id,home_school,away_school,"
            "home_handicap_num,conference_game,status) VALUES(1,?,?,?,?,?,?,-3,1,'scheduled')",
            (week, date, home, away, teams[home - 1], teams[away - 1]))
    con.execute("INSERT INTO impact_samples VALUES(1,0,10,1,-1)")
    return con


class RulesBySeason(unittest.TestCase):
    def test_confirmed_seasons_use_their_own_rules_without_a_label(self):
        for sport, year, policies in (("cfb", 2026, FOOTBALL), ("cbb", 2027, BASKETBALL)):
            rules = rules_for(sport, year)
            self.assertEqual((rules.season, rules.carried, rules.label), (year, False, ""))
            self.assertIs(rules.exceptions, RULES[sport, year].exceptions)
            for conference, policy in policies.items():
                self.assertIs(policy_for(sport, year, conference), policy)

    def test_next_season_falls_back_to_the_latest_confirmed_season(self):
        for sport, year, confirmed, policies in (("cfb", 2027, 2026, FOOTBALL), ("cbb", 2028, 2027, BASKETBALL),
                                                 ("cbb", 2030, 2027, BASKETBALL)):
            rules = rules_for(sport, year)
            self.assertEqual((rules.season, rules.carried, rules.label), (confirmed, True, f"{confirmed} rules"))
            # Season-specific exceptions stay behind.
            self.assertEqual((rules.exceptions.nonleague, rules.exceptions.ineligible), ((), {}))
            for conference, policy in policies.items():
                self.assertEqual(policy_for(sport, year, conference), replace(policy, carried=True))
        # Divisions, minimum games and tournament ladders persist.
        self.assertEqual(rules_for("cfb", 2027).rules.divisions, RULES["cfb", 2026].divisions)
        self.assertEqual(rules_for("cfb", 2027).rules.min_games, {"american-athletic": 7})
        horizon = tournament_for("cbb", 2028, "horizon", 12)
        self.assertEqual((horizon.rounds, horizon.reseed, horizon.provisional), ((11, 10, 5, 4, 2), True, False))
        self.assertFalse(tournament_for("cbb", 2028, "acc", 18).provisional)

    def test_seasons_before_any_confirmed_set_and_unlisted_conferences_stay_unverified(self):
        for sport, year, conference in (("cfb", 2025, "sec"), ("cbb", 2026, "acc"), ("cbb", 2028, "uac")):
            self.assertFalse(policy_for(sport, year, conference).seeding_verified)
        self.assertEqual(rules_for("cfb", 2025).label, "")
        self.assertTrue(tournament_for("cbb", 2026, "acc", 15).provisional)

    def test_carried_rules_do_not_assume_the_confirmed_seasons_poll(self):
        results = _trial_results(race_from_winners({"A": "", "B": ""}), "")
        current = Standings(policy_for("cfb", 2026, "pac-12"), results, Random(1))
        self.assertEqual(current._compare(S.CFP, [0, 1], 0), [])
        later = Standings(policy_for("cfb", 2027, "pac-12"), results, Random(1))
        with self.assertRaises(MissingEvidence):
            later._compare(S.CFP, [0, 1], 0)

    def test_week_thirteen_exceptions_stay_in_2026(self):
        for year, league in ((2026, False), (2027, True)):
            con = season_db(self, "cfb", year, ("Boise State", "Fresno State"), "Pac-12", [(13, 1, 2, "")])
            con.execute("UPDATE seasons SET latest_checkpoint='W12'")
            game, = load_race(con, "cfb", 1, year, "Pac-12").pending
            self.assertEqual(game.league, league)

    def test_horizon_ineligibility_stays_in_2027(self):
        race = race_from_winners({"Detroit Mercy": "Oakland|Wright State", "Oakland": "Wright State", "Wright State": ""})
        self.assertEqual(project(race, "cbb", {}, 2027, "horizon", 10).titles[0], 0)
        self.assertEqual(project(race, "cbb", {}, 2028, "horizon", 10).first, [1., 0., 0.])

    def test_american_minimum_games_and_sun_belt_divisions_carry_forward(self):
        race = race_from_winners({"Navy": "Army|Tulane", "Army": "", "Tulane": "Army"})
        # Navy is unbeaten but short of the seven-game minimum.
        race.league_wins, race.league_games = [6, 3, 5], [6, 7, 7]
        for year in (2026, 2027):
            sim = project(race, "cfb", {}, year, "american-athletic", 10)
            self.assertEqual(sim.first, [0., 0., 1.])
        race = race_from_winners({"Old Dominion": "Marshall|Troy", "Marshall": "Troy|Southern Miss",
                                  "Troy": "Southern Miss", "Southern Miss": ""})
        for year in (2026, 2027):
            sim = project(race, "cfb", {}, year, "sun-belt", 4)
            self.assertEqual(sim.finalists, [1, 0, 1, 0])
        # A new member: the confirmed season still fails loudly, a later season keeps its records.
        race = race_from_winners({"Old Dominion": "Marshall", "Marshall": "", "Troy": "", "New Member": ""})
        with self.assertRaises(ValueError):
            project(race, "cfb", {}, 2026, "sun-belt", 4)
        sim = project(race, "cfb", {}, 2027, "sun-belt", 4)
        self.assertEqual(sim.reasons, {"confirmation of the conference divisions"})
        self.assertEqual(sim.first_high, [1.] * 4)

    def test_pages_name_an_earlier_rules_season_and_nothing_otherwise(self):
        teams = ("Alabama", "Auburn", "Georgia", "LSU")
        for slug, year, conference, conf, label in (
            ("cfb", 2026, "SEC", "sec", None), ("cfb", 2027, "SEC", "sec", "2026 rules"),
            ("cbb", 2027, "ACC", "acc", None), ("cbb", 2028, "ACC", "acc", "2027 rules"),
        ):
            with self.subTest(slug=slug, year=year):
                con = season_db(self, slug, year, teams, conference, [(2, 1, 2, f"{year}-01-10")])
                build_simulator_index(con)
                sport = "Football" if slug == "cfb" else "Men's Basketball"
                for query in ({}, {"conf": conf}):
                    page = html.fromstring(render_simulator(con, slug, query))
                    meta = page.xpath("//h1/following-sibling::p[1]")[0].text_content()
                    expected = f"{sport} · {label} · Choose" if label else f"{sport} · Choose"
                    self.assertTrue(meta.startswith(expected), meta)
                    text = page.text_content()
                    self.assertEqual(text.count(label), 1) if label else self.assertNotIn(f"{year - 1} rules", text)
                odds = page.xpath('//table[@id="race"]/tbody/tr[1]/td[5]')[0].text
                self.assertTrue(odds.endswith("%"), odds)


    def test_unverified_seeding_skips_trial_draws_while_keeping_expected_wins_and_finals(self):
        race = race_from_winners({"Alpha": "Beta", "Beta": ""})
        race.pending.append(Fixture("ab", 10, 0, 1, True, 4.0, 0.7, "Beta at Alpha", "2027-02-01"))
        race.pending.append(Fixture("nc", 11, 1, -1, False, 6.0, 0.8, "Ext at Beta", "2027-02-02",
                                    away_division="d1"))
        with mock.patch.object(simulator_index, "Random", side_effect=AssertionError("should not draw")), \
             mock.patch.object(simulator_index, "_factor", side_effect=AssertionError("should not factor")):
            for correlated in (True, False):
                base = project(race, "cbb", {}, 2027, "uac", 1000, correlated=correlated)
                self.assertEqual(base.conf_games, [2, 2])
                self.assertEqual(base.overall_games, [2, 3])
                self.assertAlmostEqual(base.conf_wins[0], 1.7)
                self.assertAlmostEqual(base.conf_wins[1], 0.3)
                self.assertAlmostEqual(base.overall_wins[0], 1.7)
                self.assertAlmostEqual(base.overall_wins[1], 1.1)
                self.assertEqual(base.order, [0, 1])
                self.assertEqual(base.reasons, {S.UNVERIFIED.value})
                self.assertEqual((base.first, base.first_high), ([0.0, 0.0], [1.0, 1.0]))
                self.assertEqual((base.titles, base.titles_high), ([0.0, 0.0], [1.0, 1.0]))

                picked = project(race, "cbb", {"ab": "away"}, 2027, "uac", 1000, correlated=correlated)
                self.assertEqual(picked.conf_wins, [1.0, 1.0])
                self.assertEqual(picked.conf_games, [2, 2])

            finished = replace(race, pending=[], championship=Game("Alpha", "Beta", 72, 65, None, "Final", game_id=99))
            done = project(finished, "cbb", {}, 2027, "uac", 1000)
            self.assertEqual(done.finalists, [1.0, 1.0])
            self.assertEqual(done.titles, [1.0, 0.0])
            self.assertEqual(done.titles_high, [1.0, 0.0])


class RulesNotes(unittest.TestCase):
    def test_notes_report_carried_and_unverified_rules(self):
        self.assertEqual(rules_notes("cfb", 2026, {"sec", "big-ten"}), [])
        self.assertEqual(rules_notes("cbb", 2027, {"acc", "uac"}), ["cbb 2027 seeding unverified: uac"])
        self.assertEqual(rules_notes("cfb", 2027, {"sec"}), ["cfb 2027 simulators use 2026 rules"])
        self.assertEqual(rules_notes("cbb", 2028, {"uac", "acc"}),
                         ["cbb 2028 simulators use 2027 rules", "cbb 2028 seeding unverified: uac"])

    def test_release_verifier_reports_the_open_season(self):
        for year, notes in ((2026, []), (2027, ["cfb 2027 simulators use 2026 rules"])):
            con = season_db(self, "cfb", year, ("Alabama", "Auburn"), "SEC")
            con.execute("INSERT INTO programs(program_id,sport_id,slug,canonical_name) VALUES(9,1,'army','Army')")
            con.execute("INSERT INTO season_members VALUES(1,9,9,0,'','FBS Independents',0)")
            self.assertEqual(vdr._rules_notes(con), notes)
            con.execute("UPDATE seasons SET is_final=1")
            self.assertEqual(vdr._rules_notes(con), [])


if __name__ == "__main__":
    unittest.main()
