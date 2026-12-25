"""Move the same serving DB across selection, elimination, and the final."""

import json
import sqlite3
import unittest
import zlib

from lxml import html

from tests.test_bracket_layout import standings
from tests.test_simulator_rules_by_season import season_db
from web.home_rankings import home_rankings_table, next_game_cell_html, postseason_next_games
from web.render_brackets import _football, calculate, field_selection, load_bracket, render_bracket
from web.render_simulator import render_simulator
from web.season_clock import season_clock
from web.simulator_index import build_simulator_index, load_race, project


def _season(test, sport, count):
    con = season_db(test, sport, 2026, [f"Team {i}" for i in range(1, count + 1)], "SEC")
    con.execute("UPDATE programs SET provider_id=program_id+100")
    first = 15 if sport == "cfb" else 19
    for week, date in ((first, "2026-03-16"), (first + 1, "2026-03-23")):
        con.execute("INSERT INTO checkpoints(checkpoint_id,season_id,code,label,sort_order,cutoff_utc) "
                    "VALUES(?,1,?,'Week',?,?)", (week, f"W{week}", week, date if sport == "cbb" else ""))
        con.execute("INSERT INTO rankings(checkpoint_id,program_id,rank,rating,rating_num,record_text,conference) "
                    "SELECT ?,program_id,rank,'',rating+?,'','C'||(rank%10) FROM season_members",
                    (week, 0 if week == first else 30))
    con.execute("UPDATE seasons SET latest_checkpoint=?", (f"W{first + 1}",))
    return con


def _game(con, home, away, *, name="", ncaa="", week=16, score=(None, None), day="", postseason=1):
    return con.execute(
        "INSERT INTO games(season_id,week,home_program_id,away_program_id,home_school,away_school,"
        "home_score,away_score,game_date,start_utc,postseason,game_name,ncaa_round,status) "
        "VALUES(1,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (week, home, away, f"Team {home}", f"Team {away}", *score, day, day, postseason, name, ncaa,
         "final" if None not in score else "scheduled"),
    ).lastrowid


def _odds(field, **query):
    scenario = calculate(field, query)
    return {team.name: chances for team, chances in zip(field.teams, scenario.odds, strict=True)}


class SeasonClockTests(unittest.TestCase):
    def test_minimal_release_without_optional_columns_or_tournaments(self):
        con = sqlite3.connect(":memory:")
        self.addCleanup(con.close)
        self.assertEqual(season_clock(con, "cfb", 2026).phase, "regular")
        con.executescript("""
            CREATE TABLE sports(sport_id,slug);
            INSERT INTO sports VALUES(1,'cbb');
            CREATE TABLE seasons(season_id,sport_id,year);
            INSERT INTO seasons VALUES(1,1,2026);
            CREATE TABLE games(season_id,ncaa_round,home_school,away_school);
            INSERT INTO games VALUES(1,'First Four','A','B');
        """)
        self.assertEqual(season_clock(con, "cbb", 2026).phase, "postseason_set")

    def test_cfp_from_regular_season_to_final(self):
        con = _season(self, "cfb", 14)

        def clock():
            return season_clock(con, "cfb", 2026)

        _game(con, 1, 2, week=12, score=(21, 10), day="2026-11-21", postseason=0)
        self.assertEqual(clock().phase, "regular")
        _game(con, 2, 1, week=14, score=(34, 17), day="2026-12-05", postseason=0)
        _game(con, 13, 14, name="Rose Bowl", week=18)
        self.assertEqual(clock().phase, "conf_champs")
        self.assertEqual(clock().championships["SEC"].winner, "Team 2")
        for home in range(5, 9):
            _game(con, home, 17 - home, name="College Football Playoff First Round Game")
        self.assertEqual(clock().phase, "postseason_set")
        partial = html.fromstring(render_bracket(con, "cfb", {}))
        self.assertIn("Team 5 vs. Team 12", partial.text_content())
        self.assertNotIn("Projected field", partial.text_content())
        self.assertNotIn("Team 13", partial.text_content())

        con.execute("UPDATE games SET home_score=7,away_score=21,status='final' WHERE game_name LIKE '%Playoff%'")
        for home, away in [(1, 9), (4, 12), (2, 10), (3, 11)]:
            _game(con, home, away, name="CFP Quarterfinal at the Rose Bowl", week=18)
        self.assertEqual(clock().phase, "postseason_active")
        field = load_bracket(con, "cfb", 2026)
        self.assertIn("W15 CORS", field.basis)
        self.assertEqual({t.name: t.rating for t in field.teams}["Team 1"], 9.)
        base = _odds(field)
        stale = _odds(field, pick_r1g1="team-5", pick_r4g1="team-5")
        self.assertEqual(stale, base)
        for team in range(5, 9):
            self.assertEqual(base[f"Team {team}"], [0.] * 4)
        for total, expected in zip(map(sum, zip(*base.values())), (8, 4, 2, 1), strict=True):
            self.assertAlmostEqual(total, expected)
        picked = _odds(field, pick_r4g1="team-12")
        self.assertEqual(picked["Team 12"], [1.] * 4)
        self.assertEqual(picked["Team 4"][1:], [0.] * 3)
        doc = html.fromstring(render_bracket(con, "cfb", {"pick_r1g1": "team-5"}))
        self.assertFalse(doc.xpath('//fieldset[starts-with(@id,"r1")]//input'))
        self.assertEqual(doc.xpath('string(//fieldset[@id="r2g2"]/p)'), "Team 4 vs. Team 12")
        self.assertFalse(doc.xpath('//input[@value="team-5"]'))

        con.execute("UPDATE games SET home_score=14,away_score=7,status='final' WHERE week=18 AND game_name LIKE 'CFP%'")
        # Real semifinals supersede the provisional pairings in the previous release.
        _game(con, 1, 3, name="CFP Semifinal", week=19, score=(10, 12))
        _game(con, 2, 4, name="CFP Semifinal", week=19, score=(24, 3))
        _game(con, 2, 3, name="CFP National Championship", week=21, score=(10, 17))
        self.assertEqual(clock().phase, "final")
        # A later result still proves who advanced when the earlier score is missing.
        con.execute("UPDATE games SET home_score=NULL,away_score=NULL WHERE week=18 AND home_program_id=3")
        field = load_bracket(con, "cfb", 2026)
        self.assertEqual(len(field.results), 11)
        self.assertEqual(_odds(field, pick_r4g1="team-2")["Team 3"], [1.] * 4)
        final = html.fromstring(render_bracket(con, "cfb", {}))
        self.assertIn("National champion · Team 3", final.text_content())
        self.assertFalse(final.xpath("//fieldset//input | //button[.='Recalculate odds']"))

    def test_top_four_byes_follow_season_format(self):
        for year in (2024, 2025, 2026):
            field = _football(standings(), year, True, 3, "W10")
            self.assertEqual([t.slug for t in field.teams[:4]],
                             ["t1", "t5", "t9", "t13"] if year == 2024 else ["t1", "t2", "t3", "t4"])
            self.assertEqual(sum(t.bid == "Projected champion" for t in field.teams), 5)
            self.assertEqual([_odds(field)[t.name][0] for t in field.teams[:4]], [1.] * 4)

    def test_selection_sunday_and_first_four_result(self):
        con = _season(self, "cbb", 70)
        projected = load_bracket(con, "cbb", 2026)
        self.assertIsNotNone(projected.selection)
        self.assertEqual(season_clock(con, "cbb", 2026).phase, "regular")
        for home in (1, 3, 5, 7):
            _game(con, home, home + 1, ncaa="First Four", week=19, day="2026-03-17")
        self.assertEqual(season_clock(con, "cbb", 2026).phase, "postseason_set")
        self.assertIsNone(field_selection(con, 2026))
        partial = html.fromstring(render_bracket(con, "cbb", {}))
        self.assertIn("Team 1 vs. Team 2", partial.text_content())
        self.assertNotIn("Projected 68-team", partial.text_content())
        # The actual field excludes Team 68 and adds Team 70.
        slots = [1, 9, 3, 10, 5, 11, 7, 12, *range(13, 68), 70]
        for a, b in zip(slots[::2], slots[1::2], strict=True):
            _game(con, a, b, ncaa="1st Round", week=19, day="2026-03-19")
        con.execute("DELETE FROM rankings WHERE program_id=70 AND checkpoint_id=19")
        field = load_bracket(con, "cbb", 2026)
        self.assertIsNone(field.selection)
        self.assertIn("W19 CORS", field.basis)
        self.assertIn("even odds", field.basis)
        self.assertEqual(len(field.teams), 68)
        self.assertNotIn("Team 68", _odds(field))
        self.assertEqual(_odds(field)["Team 70"][1], .5)
        doc = html.fromstring(render_bracket(con, "cbb", {}))
        self.assertIn("Confirmed 68-team field", doc.text_content())
        self.assertEqual(len(doc.xpath("//fieldset")), 67)
        con.execute("UPDATE games SET home_score=87,away_score=64,status='final' WHERE home_program_id=1 AND ncaa_round='First Four'")
        self.assertEqual(season_clock(con, "cbb", 2026).phase, "postseason_active")
        field = load_bracket(con, "cbb", 2026)
        odds = _odds(field, pick_r1g1="team-2", pick_r7g1="team-2")
        self.assertEqual(odds["Team 2"], [0.] * 7)
        self.assertEqual(odds["Team 1"][0], 1.)
        self.assertAlmostEqual(sum(o[-1] for o in odds.values()), 1.)

    def test_tournament_payload_alone_retires_projection(self):
        con = _season(self, "cbb", 68)
        rounds = [{"name": "First Four", "games": [{"home": {"team_id": 101}, "away": {"team_id": 102}}]}]
        con.execute("INSERT INTO tournaments VALUES(1,2026,'','',?)", (zlib.compress(json.dumps(rounds).encode()),))
        self.assertEqual(season_clock(con, "cbb", 2026).phase, "postseason_set")
        doc = html.fromstring(render_bracket(con, "cbb", {}))
        self.assertIn("Team 1 vs. Team 2", doc.text_content())
        self.assertNotIn("Projected 68-team", doc.text_content())


class ConferenceAndBowlTests(unittest.TestCase):
    def test_decided_title_overrides_published_baseline_and_new_projections(self):
        con = _season(self, "cfb", 3)
        _game(con, 1, 2, week=11, score=(10, 3), postseason=0)
        _game(con, 1, 3, week=12, score=(10, 3), postseason=0)
        _game(con, 2, 3, week=13, score=(10, 3), postseason=0)
        _game(con, 1, 2, week=14, day="2026-12-05", postseason=0)
        build_simulator_index(con)
        before = html.fromstring(render_simulator(con, "cfb", {"conf": "sec"}))
        self.assertIn("10,000 repeatable trials", before.text_content())
        self.assertFalse(before.xpath('//table[@id="race"]//tr[td[last()]="100.0%"]'))
        con.execute("UPDATE games SET home_score=7,away_score=10,status='in_progress' WHERE week=14")
        self.assertIsNone(load_race(con, "cfb", 1, 2026, "SEC").championship)
        con.execute("UPDATE games SET home_score=17,away_score=34,status='final' WHERE week=14")
        race = load_race(con, "cfb", 1, 2026, "SEC")
        self.assertEqual(race.league_games, [2, 2, 2])
        sim = project(race, "cfb", {}, 2026, "sec", trials=10)
        self.assertEqual(sim.titles, [0., 1., 0.])
        self.assertEqual(sim.titles_high, sim.titles)
        self.assertEqual(sim.finalists, [1., 1., 0.])
        self.assertEqual(sim.finalists_high, sim.finalists)
        after = html.fromstring(render_simulator(con, "cfb", {"conf": "sec", "predict": "cors"}))
        self.assertIn("Team 2 won the SEC championship", after.text_content())
        self.assertNotIn("repeatable trials", after.text_content())
        self.assertEqual(after.xpath('//table[@id="race"]/tbody/tr/td[last()]/text()'), ["0.0%", "100.0%", "0.0%"])

    def test_postseason_opponents_and_lines_across_weeks(self):
        con = _season(self, "cfb", 10)
        _game(con, 1, 2, week=17, name="Bowl", score=(13, 10))
        cancelled = _game(con, 1, 3, week=17, name="Bowl")
        con.execute("UPDATE games SET status='cancelled' WHERE game_id=?", (cancelled,))
        _game(con, 5, 6, week=19, postseason=0)
        first = _game(con, 1, 4, week=18, name="CFP Quarterfinal")
        _game(con, 1, 7, week=19, name="CFP Semifinal")
        issued = _game(con, 9, 10, week=17, name="Bowl")
        con.execute("UPDATE games SET archive_game_id=42,neutral_site=1 WHERE game_id=?", (first,))
        con.execute("UPDATE games SET home_handicap='-3.00' WHERE game_id=?", (issued,))
        con.executemany("INSERT INTO provisional_spreads VALUES(?,?)", [(first, "-17.32"), (issued, "9.00")])
        games = postseason_next_games(con, 1, 17)
        self.assertEqual(set(games), {"Team 1", "Team 4", "Team 7", "Team 9", "Team 10"})
        self.assertEqual(games["Team 1"]["game_id"], first)
        self.assertEqual(postseason_next_games(con, 1, None), {})
        for team, opponent, spread in [(1, 4, "-17.32"), (4, 1, "+17.32"), (9, 10, "-3"), (10, 9, "+3")]:
            school = f"Team {team}"
            cell = html.fromstring(next_game_cell_html(games[school], school, 2026, {}, {}, {}))
            self.assertIn(f"Team {opponent}", cell.text_content())
            self.assertIn(spread, cell.text_content())
            if team in (1, 4):
                self.assertEqual(cell.xpath(".//a/@href"), ["/cfb/picks/2026/game-42"])
        table = home_rankings_table([], "", baseline_label=None, last_week=16, next_week=17, postseason=True)
        self.assertIn("Next Game", table)
        self.assertNotIn("Week 17", table)

    def test_five_thursday_novembers_use_fourth_thursday_thanksgiving_for_title_week_and_postseason(self):
        from datetime import date
        from cfb.reference_archive import _postseason
        from web.season_clock import title_week

        # Five-Thursday Novembers: 2017 (Nov 23), 2018 (Nov 22), 2023 (Nov 23), 2028 (Nov 23), 2029 (Nov 22).
        # Four-Thursday Novembers: 2024 (Nov 28), 2025 (Nov 27), 2026 (Nov 26).
        expected = {
            2017: date(2017, 11, 27),
            2018: date(2018, 11, 26),
            2023: date(2023, 11, 27),
            2024: date(2024, 12, 2),
            2025: date(2025, 12, 1),
            2026: date(2026, 11, 30),
            2028: date(2028, 11, 27),
            2029: date(2029, 11, 26),
        }
        for yr, monday in expected.items():
            with self.subTest(year=yr):
                self.assertEqual(title_week(yr), monday)

        # In 2023 (5-Thursday November), conference title games on Dec 2 fall in title_week (Nov 27–Dec 3).
        self.assertFalse(_postseason(2023, 13, "2023-11-25T20:00:00+00:00"))
        self.assertTrue(_postseason(2023, 14, "2023-12-02T20:00:00+00:00"))
        # In 2018 (5-Thursday November), conference title games on Dec 1 fall in title_week (Nov 26–Dec 2).
        self.assertFalse(_postseason(2018, 13, "2018-11-24T20:00:00+00:00"))
        self.assertTrue(_postseason(2018, 14, "2018-12-01T20:00:00+00:00"))

        con = season_db(self, "cfb", 2023, ["Team 1", "Team 2"], "SEC")
        _game(con, 2, 1, week=14, score=(27, 24), day="2023-12-02", postseason=0)
        clock = season_clock(con, "cfb", 2023)
        self.assertEqual(clock.phase, "conf_champs")
        self.assertEqual(clock.championships["SEC"].winner, "Team 2")
