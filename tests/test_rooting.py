"""Rooting choices use the same field, scheduled games, and odds as the linked tools."""

import json
import sqlite3
import unittest
from urllib.parse import parse_qsl, urlsplit

from lxml import html

from tests.test_bubble_watch import _Case
from tests.test_season_clock_and_postseason import _game, _season
from tests.test_simulator_rules_by_season import season_db
from tests.test_team_file import add
from web.render_brackets import calculate, load_bracket, render_bracket
from web.render_bubble import render_bubble
from web.rooting_index import rooting_file_panel, team_rooting_interest
from web.team_file import render_season_file


class PlayoffTests(unittest.TestCase):
    def field(self):
        con = _season(self, "cfb", 12)
        for home in range(5, 9):
            _game(con, home, 17 - home, name="CFP First Round", score=(17, 10))
        # Neither adjacent pair feeds the same semifinal.
        for home, away, bowl in [(1, 8, "Peach"), (2, 7, "Fiesta"), (4, 5, "Rose"), (3, 6, "COTTON")]:
            _game(con, home, away, name=f"CFP Quarterfinal at the {bowl} Bowl", week=18)
        return con

    def test_verified_paths_ignore_game_order_and_keep_pick_keys(self):
        con = self.field()
        field = load_bracket(con, "cfb", 2026)
        self.assertTrue(field.semifinals_verified)
        self.assertNotIn("schedule order", field.basis)
        games = {i: m.key for i, m in enumerate(field.matches, len(field.teams))}
        self.assertEqual([(m.label, games[m.left], games[m.right]) for m in field.matches if m.stage == 2],
                         [("Sugar Bowl · Semifinal 1", "r2g2", "r2g4"),
                          ("Orange Bowl · Semifinal 2", "r2g1", "r2g3")])

    def test_unknown_season_duplicate_missing_and_ambiguous_tokens_do_not_verify(self):
        for year, bowl in [(2027, "Rose"), (2026, "Peach"), (2026, "Rosewood"), (2026, "Rose Peach")]:
            with self.subTest(year=year, bowl=bowl):
                con = self.field()
                con.execute("UPDATE seasons SET year=?", (year,))
                con.execute("UPDATE sports SET current_season=?", (year,))
                con.execute("UPDATE games SET game_name=replace(game_name,'Rose',?)", (bowl,))
                field = load_bracket(con, "cfb", year)
                self.assertFalse(field.semifinals_verified)
                self.assertIn("schedule order (Semifinal). These pairings may change.", field.basis)
                self.assertIsNone(team_rooting_interest(con, "cfb", 1, year))

    def test_explicit_semifinals_take_precedence_and_completed_games_retire(self):
        con = self.field()
        con.execute("UPDATE games SET home_score=28,away_score=14,status='final' WHERE week=18")
        _game(con, 1, 2, name="CFP Semifinal", week=19)
        _game(con, 3, 4, name="CFP Semifinal", week=19)
        field = load_bracket(con, "cfb", 2026)
        self.assertTrue(field.semifinals_verified)
        choice = team_rooting_interest(con, "cfb", 1, 2026)
        self.assertEqual({choice.preferred_team, choice.opponent_team}, {"Team 3", "Team 4"})
        con.execute("UPDATE games SET home_score=14,away_score=10,status='final' WHERE week=19")
        self.assertIsNone(team_rooting_interest(con, "cfb", 1, 2026))

    def test_largest_exact_swing_links_to_same_winner_and_probability(self):
        con = self.field()
        choice = team_rooting_interest(con, "cfb", 1, 2026)
        self.assertEqual((choice.kind, choice.game_label, choice.headline), ("playoff", "Fiesta Bowl", "Root for Team 7"))
        field = load_bracket(con, "cfb", 2026)
        self.assertEqual(choice.win_prob, field.probability[6][1])
        self.assertEqual(choice.href, "/cfb/playoff?sim_mode=independent&pick_r2g2=team-7#advancement")
        doc = html.fromstring(render_bracket(con, "cfb", dict(parse_qsl(urlsplit(choice.href).query))))
        self.assertEqual(doc.xpath('//input[@checked]/@value'), ["team-7"])
        other = calculate(field, {"pick_r2g2": "team-2"}).odds[0][-1]
        preferred = doc.xpath('string(//table[@id="advancement"]//tr[th/a="Team 1"]/td[last()])')
        self.assertIn(f"{preferred} versus {other:.1%} if Team 2 wins", choice.verdict)
        for loser in range(9, 13):
            self.assertIsNone(rooting_file_panel(con, "cfb", loser, 2026))
        con.execute("UPDATE games SET home_score=3,away_score=10,status='final' WHERE home_program_id=1")
        self.assertIsNone(team_rooting_interest(con, "cfb", 1, 2026))

    def test_projected_is_explicit_and_tiny_or_unpriced_swings_are_omitted(self):
        con = _season(self, "cfb", 12)
        choice = team_rooting_interest(con, "cfb", 1, 2026)
        self.assertIn("projected bracket", choice.verdict)
        self.assertNotIn("Team 1", (choice.preferred_team, choice.opponent_team))
        con = self.field()
        con.execute("UPDATE rankings SET rating_num=10+program_id*.001")
        self.assertIsNone(team_rooting_interest(con, "cfb", 1, 2026))
        con.execute("UPDATE rankings SET rating_num=program_id*2")
        con.execute("DELETE FROM rankings WHERE program_id=2")
        self.assertIsNone(team_rooting_interest(con, "cfb", 1, 2026))


class BubbleTests(_Case):
    def schedule(self, *games):
        # Tied on WAB, 1–32 are automatic, 76 is last in, and 77 is first out.
        fx = self.season(count=100)
        self.addCleanup(fx.con.close)
        for day, home, away, handicap in games:
            fx.game(f"t{home}", f"t{away}", None, None, status="scheduled", start=f"2027-01-{day}T18:00:00Z")
            fx.con.execute("UPDATE games SET home_handicap=? WHERE game_id=last_insert_rowid()", (str(handicap),))
        return self.reader(fx)

    def test_default_window_prefers_a_realistic_cut_line_swap_over_a_longshot_and_a_rank_change(self):
        con = self.schedule((21, 45, 1, -38.27), (21, 48, 5, -21.93), (21, 78, 4, 0),
                            (22, 46, 2, -14.93), (23, 47, 3, -.91))
        choice = team_rooting_interest(con, "cbb", 77, 2027)
        self.assertEqual(choice.href, "/cbb/bubble?team=t77#who-gets-bumped")
        self.assertEqual((choice.kind, choice.game_label, choice.headline), ("bubble", "Team 2 at Team 46", "Root for Team 2"))
        self.assertEqual(f"{choice.win_prob:.1%}", "8.2%")
        self.assertIn("If Team 2 beats Team 46 on Jan 22 (8.2% chance)", choice.verdict)
        self.assertIn("Team 77 moves into the projected field, holding other games fixed", choice.verdict)
        panel = rooting_file_panel(con, "cbb", 77, 2027)
        self.assertEqual((panel.key, panel.category, panel.label), ("rooting", "stakes", "Who to Root For"))
        doc = html.fromstring(render_season_file(con, "cbb", 77, 2027))
        link, = doc.xpath('//article[@data-panel="rooting"]/a')
        self.assertEqual((link.text, link.get("href")), ("Bubble Watch", choice.href))
        self.assertIn(choice.headline, html.fromstring(render_bubble(con, team="t77")).text_content())

    def test_only_third_date_has_an_actionable_non_self_game(self):
        con = self.schedule((21, 77, 1, 0), (22, 45, 2, -38.27), (23, 46, 3, 0), (24, 47, 4, 6))
        choice = team_rooting_interest(con, "cbb", 77, 2027)
        self.assertEqual(choice.href, "/cbb/bubble?team=t77&day=2027-01-23#who-gets-bumped")
        self.assertEqual(choice.headline, "Root for Team 3")
        self.assertIn(choice.headline, html.fromstring(render_bubble(con, day="2027-01-23", team="t77")).text_content())

    def test_defending_last_bid_and_no_advice_for_self_or_distant_teams(self):
        con = self.schedule((21, 78, 2, 0))
        choice = team_rooting_interest(con, "cbb", 76, 2027)
        self.assertIn("Team 76 stays in the projected field", choice.verdict)
        self.assertEqual(choice.preferred_team, "Team 2")
        for team in (1, 78, 100):
            self.assertIsNone(team_rooting_interest(con, "cbb", team, 2027))

    def test_fourth_date_is_out_of_scope(self):
        con = self.schedule((21, 77, 1, 0), (22, 45, 2, -38.27), (23, 3, 4, 0), (24, 47, 5, 0))
        self.assertIsNone(team_rooting_interest(con, "cbb", 77, 2027))

    def test_tournament_retires_bubble(self):
        fx = self.season(count=100)
        self.addCleanup(fx.con.close)
        fx.game("t45", "t1", None, None, status="scheduled", start="2027-01-22T18:00:00Z", ncaa_round="First Four")
        con = self.reader(fx)
        self.assertIsNone(team_rooting_interest(con, "cbb", 77, 2027))


class ConferenceTests(unittest.TestCase):
    def race(self, sport, league="SEC", gap=.08):
        year = 2026 if sport == "cfb" else 2027
        con = season_db(self, sport, year, ["One", "Two", "Three"], league,
                        [(3, 1, 2, "2026-09-12"), (4, 2, 3, "2026-09-19")])
        add(con, "conference_sim_baselines", season_id=1, program_id=1, win_title_prob=.2, title_upper=.2, trials=10000)
        fixtures = [
            ["self", 1, .5, "Two at One", "Week 3", {"title_swing": {"team": "One", "home": .8, "away": .1}}],
            ["other", 2, .65, "Three at Two", "Week 4", {"title_swing": {"team": "One", "home": .1, "away": .1 + gap}}],
        ]
        con.execute("INSERT INTO conference_sim_schedules VALUES (1,?,?,'[]')", (league, json.dumps(fixtures)))
        return con, year

    def test_both_sports_use_only_pending_non_self_swings_for_this_team(self):
        for sport in ("cfb", "cbb"):
            with self.subTest(sport=sport):
                con, year = self.race(sport)
                choice = team_rooting_interest(con, sport, 1, year)
                self.assertEqual((choice.kind, choice.headline, choice.link_label),
                                 ("conference", "Root for Three", "Conference race"))
                self.assertEqual(choice.href, f"/{sport}/simulator?conf=sec")
                self.assertEqual(choice.win_prob, .35)
                self.assertIn("If Three beats Two in Week 4", choice.verdict)
                self.assertIn("18.0% versus 10.0%", choice.verdict)
                self.assertIsNone(team_rooting_interest(con, sport, 2, year))
                con.execute("UPDATE games SET status='final',home_score=7,away_score=14 WHERE game_id=2")
                self.assertIsNone(team_rooting_interest(con, sport, 1, year))

    def test_settled_unverified_tiny_and_finished_races_stay_empty(self):
        for league, gap in (("Unknown", .1), ("SEC", .0001)):
            con, year = self.race("cfb", league, gap)
            self.assertIsNone(team_rooting_interest(con, "cfb", 1, year))
        con, year = self.race("cfb")
        _game(con, 1, 3, name="SEC Championship", score=(20, 7))
        self.assertIsNone(team_rooting_interest(con, "cfb", 1, year))
        con, year = self.race("cbb")
        con.execute("UPDATE seasons SET is_final=1")
        self.assertIsNone(team_rooting_interest(con, "cbb", 1, year))
        con.execute("UPDATE seasons SET is_final=0,year=2026")
        self.assertIsNone(team_rooting_interest(con, "cbb", 1, 2026))

    def test_absent_and_incomplete_data(self):
        con = sqlite3.connect(":memory:")
        self.addCleanup(con.close)
        self.assertIsNone(team_rooting_interest(con, "cfb", 1, 2026))
        con, year = self.race("cfb")
        self.assertIsNone(team_rooting_interest(con, "cfb", 1000, year))
        self.assertIsNone(team_rooting_interest(con, "cbb", 1, year))
        con.execute("UPDATE conference_sim_schedules SET fixtures_json='[]'")
        self.assertIsNone(team_rooting_interest(con, "cfb", 1, year))
