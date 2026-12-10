"""Independent conference procedures, including the November 2026 clinch scenarios."""

from random import Random
import sqlite3
import unittest

from web.conference_policies import policy_for
from web.conference_standings import Standings
from web.conference_tournament import tournament_for
from web.schema import init_database
from web.simulator_index import Fixture, Race, _trial_results, load_race, project


def race_from_winners(wins):
    names = list(wins)
    head = [[0] * len(names) for _ in names]
    for i, results in enumerate(wins.values()):
        for opponent in results.split("|") if results else []:
            head[i][names.index(opponent)] += 1
    played = [[w + head[j][i] for j, w in enumerate(row)] for i, row in enumerate(head)]
    records = list(map(sum, head))
    games = list(map(sum, played))
    teams = [{"canonical_name": name, "rating": 0} for name in names]
    return Race(teams, records.copy(), games.copy(), records, games, head, played, [], {})


class ConferenceProcedures(unittest.TestCase):
    def test_all_four_big_ten_clinch_scenarios(self):
        # Conference wins through Week 12. The other seven picks below include
        # the Friday Iowa and USC wins that the Nov. 27 league bulletin assumes.
        # https://bigten.org/news/2026/11/27/2026-discover-big-ten-football-championship-game-clinch-update.aspx
        wins = {
            "Illinois": "Maryland|Michigan State|Nebraska|Oregon",
            "Indiana": "Michigan|Minnesota|Nebraska|Northwestern|Rutgers|USC",
            "Iowa": "Illinois|Michigan|Northwestern|Purdue|Washington|Wisconsin",
            "Maryland": "Purdue|Wisconsin",
            "Michigan": "Penn State|Rutgers|UCLA",
            "Michigan State": "Michigan",
            "Minnesota": "Iowa|Michigan|Northwestern|Washington",
            "Nebraska": "Maryland|Michigan State|Ohio State|Rutgers",
            "Northwestern": "Michigan State|Penn State|Rutgers",
            "Ohio State": "Illinois|Indiana|Iowa|Maryland|Northwestern",
            "Oregon": "Michigan|Michigan State|Nebraska|Northwestern|Ohio State|USC",
            "Penn State": "Minnesota|Purdue|Washington",
            "Purdue": "Illinois|Minnesota",
            "Rutgers": "Maryland|Penn State",
            "UCLA": "Illinois|Maryland|Michigan State|Minnesota|Oregon|Purdue|Wisconsin",
            "USC": "Maryland|Ohio State|Penn State|Rutgers|Washington",
            "Washington": "Indiana|Michigan State|Nebraska|Purdue",
            "Wisconsin": "Michigan State|Penn State|Purdue|Rutgers|USC",
        }
        race, names = race_from_winners(wins), list(wins)
        week = [("Indiana", "Purdue"), ("Iowa", "Nebraska"), ("Maryland", "Penn State"),
                ("Northwestern", "Illinois"), ("Ohio State", "Michigan"), ("Oregon", "Washington"),
                ("Rutgers", "Michigan State"), ("UCLA", "USC"), ("Wisconsin", "Minnesota")]
        for game_id, (home, away) in enumerate(week):
            race.pending.append(Fixture(home, game_id, names.index(home), names.index(away), True, 0, .5, "", ""))
        picks = dict(zip((home for home, _ in week),
                         ("home", "home", "away", "home", "home", "away", "away", "away", "home")))
        for indiana, oregon, one, two in (
            ("home", "home", "Oregon", "Iowa"), ("home", "away", "Indiana", "UCLA"),
            ("away", "home", "UCLA", "Iowa"), ("away", "away", "UCLA", "Iowa"),
        ):
            with self.subTest(indiana=indiana, oregon=oregon):
                sim = project(race, "cfb", picks | {"Indiana": indiana, "Oregon": oregon}, 2026, "big-ten", 16)
                self.assertEqual([n for i, n in enumerate(names) if sim.first[i]], [one])
                self.assertEqual({n for i, n in enumerate(names) if sim.finalists[i]}, {one, two})
                self.assertEqual(sim.finalists, sim.finalists_high)

    def test_swac_uses_score_margin_where_mvc_needs_final_net(self):
        race = race_from_winners({"A": "B|C", "B": "A|C", "C": ""})
        race.head_points = [[0, -9, 2], [9, 0, 6], [-2, -6, 0]]
        def order(conf):
            st = Standings(policy_for("cbb", 2027, conf), _trial_results(race, conf), Random(1))
            return st.order(range(3)), st.reasons
        self.assertEqual(order("swac"), ([[1], [0], [2]], set()))
        self.assertEqual(order("mvc"), ([[0, 1], [2]], {"the conference-designated NCAA NET ranking"}))
        race.head_points[0][1] = race.head_points[1][0] = None
        self.assertEqual(order("swac"), ([[0, 1], [2]], {"head-to-head scoring margin"}))

    def test_acc_reidentifies_alternate_schedule_teams_after_each_possible_first_seed(self):
        # A at 8–1 and B at 7–1 share a loss count. B and C (7–2) also
        # share a win count. B beat C, but C beat A. A and B did not play.
        race = race_from_winners({"A": "", "B": "C", "C": "A"})
        race.league_wins, race.league_games = [8, 7, 7], [9, 8, 9]
        sim = project(race, "cfb", {}, 2026, "acc", 4)
        self.assertEqual(sim.first_high, [1, 1, 0])
        # If A is first, B can win the second berth. If B is first,
        # A has a better percentage than C and equal games, and gets the berth.
        self.assertEqual(sim.finalists, [1, 1, 0])
        race.head_wins[1][2], race.head_wins[2][1] = 0, 1
        sim = project(race, "cfb", {}, 2026, "acc", 4)
        self.assertEqual(sim.first_high, [1, 1, 0])
        self.assertEqual(sim.finalists, [1, 0, 0])
        self.assertEqual(sim.finalists_high, [1, 1, 1])

    def test_mountain_west_published_four_team_and_five_team_ties(self):
        # MW's Nov. 25 bulletin gives New Mexico and NDSU the berths when
        # Air Force and Nevada win. A UNLV win sends the five-way tie to computers.
        wins = {"Air Force": "Nevada|NIU|SJSU|UNLV|UTEP", "Hawaii": "NIU|UTEP",
                "Nevada": "Hawaii|NIU|SJSU|UTEP", "New Mexico": "Hawaii|Nevada|NDSU|SJSU|UTEP|Wyoming",
                "NDSU": "Air Force|Hawaii|Nevada|NIU|UTEP|Wyoming", "NIU": "", "SJSU": "Hawaii|NIU|UTEP",
                "UNLV": "Hawaii|New Mexico|NDSU|NIU|SJSU", "UTEP": "",
                "Wyoming": "Air Force|Hawaii|NIU|SJSU|UNLV|UTEP"}
        race = race_from_winners(wins)
        names = list(wins)
        for game_id, (home, away) in enumerate((("New Mexico", "Air Force"), ("UNLV", "Nevada"), ("NIU", "UTEP"))):
            race.pending.append(Fixture(home, game_id, names.index(home), names.index(away), True, 0, .5, "", ""))
        picks = {"New Mexico": "away", "NIU": "home", "UNLV": "away"}
        sim = project(race, "cfb", picks, 2026, "mountain-west", 8)
        self.assertEqual([n for n, odds in zip(names, sim.first) if odds], ["New Mexico"])
        self.assertEqual([n for n, odds in zip(names, sim.finalists) if odds], ["New Mexico", "NDSU"])
        sim = project(race, "cfb", picks | {"UNLV": "home"}, 2026, "mountain-west", 8)
        self.assertEqual(sum(sim.finalists), 0)
        self.assertEqual({n for n, odds in zip(names, sim.finalists_high) if odds},
                         {"Air Force", "New Mexico", "NDSU", "UNLV", "Wyoming"})

    def test_week_thirteen_nonconference_rematches_leave_league_record_fixed(self):
        con = sqlite3.connect(":memory:")
        self.addCleanup(con.close)
        con.row_factory = sqlite3.Row
        init_database(con)
        con.execute("INSERT INTO sports VALUES (1,'cfb','Football','FBS',2026,'','')")
        con.execute("INSERT INTO seasons (season_id,sport_id,year,label,latest_checkpoint) VALUES (1,1,2026,'2026','W12')")
        for conference, home, away, offset in (("Pac-12", "Boise State", "Fresno State", 1),
                                               ("Mountain West", "San José State", "North Dakota State", 3)):
            for i, name in enumerate((home, away), offset):
                con.execute("INSERT INTO programs(program_id,sport_id,slug,canonical_name) VALUES (?,1,?,?)",
                            (i, str(i), name))
                con.execute("INSERT INTO season_members(season_id,program_id,conference,rating,rank,record_text) "
                            "VALUES (1,?,?,0,?,'')", (i, conference, i))
            for week, h, a in ((8, 14, 21), (13, None, None)):
                con.execute("INSERT INTO games(game_id,season_id,week,home_school,away_school,home_program_id,"
                            "away_program_id,home_score,away_score,conference_game,home_handicap_num) "
                            "VALUES (?,1,?,?,?,?,?,?,?,NULL,2)", (week*10+offset, week, home, away, offset, offset+1, h, a))
            race = load_race(con, "cfb", 1, 2026, conference)
            self.assertEqual(race.league_games, [1, 1])
            game, = race.pending
            self.assertFalse(game.league)
            for side in ("home", "away"):
                sim = project(race, "cfb", {game.key: side}, 2026, conference.lower().replace(" ", "-"), 4)
                self.assertEqual(sim.conf_games, [1, 1])
                self.assertEqual(sim.conf_wins, race.league_wins)
                self.assertEqual(sim.overall_games, [2, 2])

    def test_incomplete_round_robin_compares_only_the_head_to_head_allowed_by_league(self):
        # A beat B and C, B and C never met. Equal percentages after other games.
        race = race_from_winners({"A": "B|C", "B": "", "C": ""})
        race.league_wins, race.league_games = [6]*3, [8]*3
        results = _trial_results(race, "")
        for sport, conf, year, expected in (
            ("cfb", "big-12", 2026, [[0], [1, 2]]),
            ("cbb", "mvc", 2027, [[0, 1, 2]]),  # MVC needs two wins over each.
        ):
            resolver = Standings(policy_for(sport, year, conf), results, Random(10))
            self.assertEqual(resolver.order(range(3)), expected)

    def test_big_ten_basketball_continues_where_other_conferences_restart(self):
        # A goes 3–1; B and C are both 1–2. C alone beat A, whereas B beat C.
        race = race_from_winners({"A": "B|B|C", "B": "C", "C": "A"})
        race.league_wins, race.league_games = [9] * 3, [18] * 3
        results = _trial_results(race, "")
        for conference, expected in (("big-ten", [[0], [2], [1]]), ("sec", [[0], [1], [2]])):
            resolver = Standings(policy_for("cbb", 2027, conference), results, Random(10))
            self.assertEqual(resolver.order(range(3)), expected)

    def test_cors_pick_uses_unrounded_margin_and_preserves_pickems(self):
        for margin, outcome in ((0., None), (.001, "home"), (-.001, "away")):
            fixture = Fixture("game", 1, 0, 1, True, margin, .5, "", "")
            self.assertEqual(fixture.cors_pick, outcome)

    def test_sun_belt_sends_one_winner_from_each_division(self):
        race = race_from_winners({"Old Dominion": "Marshall|Troy", "Marshall": "Troy|Southern Miss",
                                  "Troy": "Southern Miss", "Southern Miss": ""})
        sim = project(race, "cfb", {}, 2026, "sun-belt", 4)
        self.assertEqual(sim.finalists, [1, 0, 1, 0])
        self.assertEqual(sim.first, sim.finalists)

    def test_byes_and_league_specific_pairings(self):
        # Record each meeting when the higher seed wins every game.
        for conf, size, expected in [
            ("ivy", 8, [(1, 4), (2, 3), (1, 2)]),
            ("big-sky", 11, [(10, 11), (7, 8), (9, 10), (1, 9), (2, 7), (3, 6),
                              (4, 5), (1, 4), (2, 3), (1, 2)]),
        ]:
            meetings = []
            def win(a, b):
                meetings.append((a, b))
                return min(a, b)
            result = tournament_for("cbb", 2027, conf, size).outcomes([[i] for i in range(1, size+1)], win)
            self.assertEqual(meetings, expected)
            self.assertEqual(result, ({1, 2}, {1, 2}, {1}, {1}))

    def test_unknown_season_retains_records_without_assigning_official_seeds(self):
        race = race_from_winners({"A": "B", "B": ""})
        for year, conf in ((2027, "uac"), (2026, "acc")):
            sim = project(race, "cbb", {}, year, conf, 10)
            self.assertEqual(sim.conf_wins, [1, 0])
            self.assertEqual(sim.first, [0, 0])
            self.assertEqual(sim.first_high, [1, 1])
            self.assertEqual(sim.reasons, {"confirmation of the conference procedure"})

if __name__ == "__main__":
    unittest.main()
