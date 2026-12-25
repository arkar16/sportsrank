"""Fluke or For Real, Cliché Court and Thank-You Cards, on small fixtures and on a real release when one is present."""

from html.parser import HTMLParser
from html import escape
import json
import os
from pathlib import Path
import sqlite3
import unittest
from unittest import mock

from web import cliche_index, fluke_index
from web.cliche_index import PreweekRanks, court, hold_court, idle_edges, read_games, trap_games, watch_cliche_badges
from web.export_db import _store_courts
from web.fluke_index import fluke_file_panel, season_board
from web.legacy import PUBLIC_ORIGIN
from web.render_cliche import render_cliche
from web.render_fluke import render_fluke
from web.render_thank_you import render_thank_you
from web.schema import connect_readonly, init_database
from web.thank_you_index import gifts_by_season, leaderboard, round_tiers

XSS = '"><script>alert(1)</script>'
SERVING_DB = Path(os.environ.get(
    "SPORTSRANK_TEST_SERVING_DB",
    "/home/aryak/.t3/worktrees/sportsrank/t3-4451fc92-cd8fdf2f26d5c079/.scratch/committee/serving.sqlite3",
))


class Fixture:
    """A tiny release. Programs are created on first use."""

    def __init__(self):
        self.con = sqlite3.connect(":memory:")
        self.con.row_factory = sqlite3.Row
        init_database(self.con)
        self.con.execute("PRAGMA foreign_keys=OFF")
        self.con.executemany(
            "INSERT INTO sports(sport_id,slug,name,classification,current_season) VALUES(?,?,?,?,?)",
            [(1, "cfb", "College football", "FBS", 2020), (2, "cbb", "Men’s college basketball", "Division I", 2020)])
        self.con.execute("INSERT INTO meta VALUES('release_id','fixture')")

    def season(self, sport, year, *, final=True):
        found = self.con.execute("SELECT season_id FROM seasons WHERE sport_id=? AND year=?", (sport, year)).fetchone()
        if found:
            return found[0]
        return self.con.execute("INSERT INTO seasons(sport_id,year,label,is_final) VALUES(?,?,?,?)",
                                (sport, year, str(year), int(final))).lastrowid

    def program(self, sport, name):
        found = self.con.execute("SELECT program_id FROM programs WHERE sport_id=? AND canonical_name=?", (sport, name)).fetchone()
        if found:
            return found[0]
        slug = "".join(c if c.isalnum() else "-" for c in name.lower()).strip("-")
        return self.con.execute("INSERT INTO programs(sport_id,slug,canonical_name) VALUES(?,?,?)", (sport, slug, name)).lastrowid

    def checkpoint(self, sport, year, order, ratings, *, cutoff="", code=None):
        checkpoint_id = self.con.execute(
            "INSERT INTO checkpoints(season_id,code,label,sort_order,cutoff_utc) VALUES(?,?,?,?,?)",
            (self.season(sport, year), code or f"W{order}", f"Week {order}", order, cutoff)).lastrowid
        ranked = sorted(ratings.items(), key=lambda item: -item[1])
        self.con.executemany(
            "INSERT INTO rankings(checkpoint_id,program_id,rank,rating,rating_num,record_text) VALUES(?,?,?,?,?,'')",
            [(checkpoint_id, self.program(sport, name), rank, str(value), value) for rank, (name, value) in enumerate(ranked, 1)])
        return checkpoint_id

    def game(self, sport, year, week, home, away, score=None, *, favored_by=None, start="", neutral=0, postseason=0, ncaa=""):
        """favored_by is the home team's expected margin. The stored handicap has the opposite sign."""
        home_score, away_score = score or (None, None)
        game_id = self.con.execute(
            "INSERT INTO games(season_id,week,home_school,away_school,home_program_id,away_program_id,home_score,away_score,"
            "home_handicap_num,neutral_site,start_utc,status,postseason,ncaa_round) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (self.season(sport, year), week, home, away, self.program(sport, home), self.program(sport, away), home_score, away_score,
             None if favored_by is None else -favored_by, neutral, start, "final" if score else "scheduled", postseason, ncaa)).lastrowid
        if score and favored_by is not None:
            margin, favorite = home_score - away_score, favored_by > 0
            self.con.execute(
                "INSERT INTO eval_game_facts(game_id,sport_id,year,week,season_stage,neutral_site,home_favored,abs_spread,spread_bucket,"
                "pred_win_prob,fav_won,signed_err,abs_err,sq_err) VALUES(?,?,?,?,'early',?,?,?,'',?,?,0,0,0)",
                (game_id, sport, year, week, neutral, None if favored_by == 0 else int(favorite), abs(favored_by),
                 0.5 if favored_by == 0 else 0.75, None if margin == 0 or favored_by == 0 else int((margin > 0) == favorite)))
        return game_id

    def summary(self, sport, name, year, rating, *, rank=1, previous=None, record="8-4"):
        final = self.con.execute("SELECT is_final FROM seasons WHERE season_id=?", (self.season(sport, year),)).fetchone()[0]
        self.con.execute(
            "INSERT INTO season_records_summary(sport_id,year,program_id,is_final,closing_rank,closing_cors,record_text,conference,"
            "played_games,rated_opponents,prev_cors) VALUES(?,?,?,?,?,?,?,'',12,12,?)",
            (sport, year, self.program(sport, name), final, rank, rating, record, previous))


def spec(html):
    """The page's card spec, read the way a browser reads it."""
    found = []

    class Reader(HTMLParser):
        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            if "share-card-bar" in (attrs.get("class") or "").split():
                found.append(json.loads(attrs["data-card-spec"]))

    Reader().feed(html)
    return found


def dots(html):
    return html.partition('fluke-plot">')[2].partition("</figure>")[0].count("<circle")


def flagged(fixture, sport="cfb"):
    sport_id = {"cfb": 1, "cbb": 2}[sport]
    ranks = PreweekRanks(fixture.con, sport_id, sport)
    return {(game.game_id, team): trap for game, team, trap in trap_games(sport, list(read_games(fixture.con, sport_id)), ranks)}


class TrapGameLookaheadTest(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        others = {f"Team {i:02}": 50 - i for i in range(14)}
        # Power sits inside the top 15 before week 2 and drops out of it afterward. Riser does the reverse.
        self.f.checkpoint(1, 2020, 1, {**others, "Power": 30, "Riser": -5, "Favorite": -6, "Contender": -7, "Minnow": -30})
        self.f.checkpoint(1, 2020, 2, {**others, "Riser": 30, "Power": -9, "Favorite": -6, "Contender": -7, "Minnow": -30})
        self.trap = self.f.game(1, 2020, 2, "Favorite", "Minnow", (35, 10), favored_by=20)
        self.after = self.f.game(1, 2020, 3, "Power", "Favorite", (20, 17), favored_by=4)
        self.plain = self.f.game(1, 2020, 2, "Contender", "Minnow B", (35, 10), favored_by=20)
        self.f.game(1, 2020, 3, "Riser", "Contender", (20, 17), favored_by=4)

    def test_uses_the_rank_from_before_this_weeks_game(self):
        self.assertEqual(flagged(self.f), {(self.trap, "Favorite"): True, (self.plain, "Contender"): False})

    def test_nothing_that_happens_from_kickoff_on_changes_the_verdicts_inputs(self):
        before = flagged(self.f)
        changes = [
            ("this week's result", "UPDATE games SET home_score=0,away_score=63 WHERE week=2"),
            ("next week's line", "UPDATE games SET home_handicap_num=-home_handicap_num*5 WHERE week=3"),
            ("a missing line next week", "UPDATE games SET home_handicap_num=NULL WHERE week=3"),
            ("next week's result", "UPDATE games SET home_score=NULL,away_score=NULL WHERE week=3"),
            ("this week's new ranking", "UPDATE rankings SET rank=1000-rank WHERE checkpoint_id=(SELECT checkpoint_id FROM checkpoints WHERE code='W2')"),
        ]
        for name, statement in changes:
            with self.subTest(name):
                self.f.con.execute(statement)
                self.assertEqual(flagged(self.f), before)

    def test_the_preweek_rank_is_what_does_change_it(self):
        self.f.con.execute("UPDATE rankings SET rank=100 WHERE program_id=? AND checkpoint_id=(SELECT checkpoint_id FROM checkpoints WHERE code='W1')",
                           (self.f.program(1, "Power"),))
        self.assertFalse(flagged(self.f)[self.trap, "Favorite"])

    def test_next_opponents_chosen_by_this_weeks_result_are_left_out(self):
        for change in ("neutral_site=1", "postseason=1", "week=14"):
            with self.subTest(change):
                self.f.con.execute("SAVEPOINT s")
                if change == "week=14":
                    self.f.con.execute("UPDATE games SET week=13 WHERE game_id=?", (self.trap,))
                self.f.con.execute(f"UPDATE games SET {change} WHERE game_id=?", (self.after,))
                self.assertNotIn((self.trap, "Favorite"), flagged(self.f))
                self.f.con.execute("ROLLBACK TO s")

    def test_basketball_waits_for_the_checkpoint_cutoff(self):
        f = Fixture()
        filler = {f"Team {i:02}": 50 - i for i in range(15)}
        f.checkpoint(2, 2020, 1, {**filler, "Rival": 0}, cutoff="2019-11-11T11:00:00+00:00")
        f.checkpoint(2, 2020, 2, {"Rival": 90, **filler}, cutoff="2019-11-18T11:00:00+00:00")
        early = f.game(2, 2020, 2, "Big", "Small", (80, 60), favored_by=15, start="2019-11-17T20:00:00+00:00")
        f.game(2, 2020, 2, "Rival", "Big", (80, 60), favored_by=5, start="2019-11-21T20:00:00+00:00")
        self.assertEqual(flagged(f, "cbb"), {(early, "Big"): False})
        f.con.execute("UPDATE games SET start_utc='2019-11-18T20:00:00+00:00' WHERE game_id=?", (early,))
        self.assertEqual(flagged(f, "cbb"), {(early, "Big"): True})

    def test_postponed_and_blank_start_basketball_fixtures_do_not_hide_next_trap_opponent(self):
        f = Fixture()
        filler = {f"Team {i:02}": 50 - i for i in range(14)}
        f.checkpoint(2, 2020, 2, {"Rival": 90, **filler}, cutoff="2019-11-18T11:00:00+00:00")
        early = f.game(2, 2020, 2, "Big", "Small", (80, 60), favored_by=15, start="2019-11-18T20:00:00+00:00")
        # Exported postponed game has status='postponed' and blank start_utc, sorting ahead of week 3's timed game.
        postponed = f.game(2, 2020, 3, "Big", "Postponed Opp", None, favored_by=None, start="")
        f.con.execute("UPDATE games SET status='postponed' WHERE game_id=?", (postponed,))
        # Even a non-postponed undated basketball row with blank start_utc must not mask the timed next opponent.
        f.game(2, 2020, 3, "Big", "Undated Opp", None, favored_by=None, start="")
        f.game(2, 2020, 3, "Rival", "Big", (80, 60), favored_by=5, start="2019-11-21T20:00:00+00:00")
        self.assertEqual(flagged(f, "cbb"), {(early, "Big"): True})


class ClicheCourtTest(unittest.TestCase):
    def bye_season(self, extra):
        """120 pairs of games. Rested teams beat an even line by extra points, and everyone else splits evenly."""
        f = Fixture()
        for i in range(120):
            a, b, c, d = (f"{letter}{i}" for letter in "ABCD")
            swing = 3 if i % 2 else -3
            f.game(1, 2020, 1, a, c, (20 + swing, 20), favored_by=0)
            f.game(1, 2020, 1, b, d, (20 + swing, 20), favored_by=0)
            f.game(1, 2020, 2, b, c, (20 + swing, 20), favored_by=0)
            f.game(1, 2020, 3, a, b, (20 + swing + extra, 20), favored_by=0)
        return f

    def test_bye_verdict_follows_the_evidence(self):
        self.assertEqual(court(self.bye_season(10).con, "cfb").trial("bye").verdict, "True")
        trial = court(self.bye_season(0).con, "cfb").trial("bye")
        self.assertEqual((trial.verdict, trial.games), ("Myth", 120))
        self.assertAlmostEqual(trial.effect, 0)

    def test_idle_edge_needs_an_earlier_game_and_a_busy_opponent(self):
        f = Fixture()
        f.game(1, 2020, 1, "Rested", "X", (1, 0))
        f.game(1, 2020, 2, "Busy", "Y", (1, 0))
        edge = f.game(1, 2020, 3, "Busy", "Rested", (1, 0))
        f.game(1, 2020, 3, "Opener", "Y", (1, 0))
        self.assertEqual([(g.game_id, team) for g, team in idle_edges(list(read_games(f.con, 1)))], [(edge, "Rested")])

    def test_series_halves_correlate_only_when_the_edge_lasts(self):
        steady = [(1, 1), (-1, -1), (.5, .5)]
        self.assertAlmostEqual(cliche_index._correlation(steady)[0], 1)
        # Listing a series from the other side must not change the answer.
        self.assertAlmostEqual(cliche_index._correlation([(-1, -1), (-1, -1), (.5, .5)])[0], 1)
        self.assertAlmostEqual(cliche_index._correlation([(1, 1), (1, -1), (0, 0)])[0], 0)

    def test_kryptonite_lists_the_team_ahead_of_expectations(self):
        f = Fixture()
        for i in range(12):
            f.game(1, 2001 + i, 5, "Giant", "Slayer", (10, 20), favored_by=14)
        row, = court(f.con, "cfb").kryptonite
        self.assertEqual((row["team"], row["opponent"], row["wins"], row["games"], row["underdog"]), ("Slayer", "Giant", 12, 12, 12))
        self.assertGreater(row["excess"], 8)

    def test_third_meeting_needs_a_two_nothing_series(self):
        f = Fixture()
        for week, score in ((1, (70, 60)), (3, (70, 60)), (5, (60, 70))):
            f.game(2, 2020, week, "Sweeper", "Swept", score, favored_by=5)
            f.game(2, 2020, week, "Even", "Steven", (70, 60) if week != 3 else (60, 70), favored_by=5)
        trial = court(f.con, "cbb").trial("three")
        self.assertEqual((trial.games, trial.win_rate, trial.verdict), (1, 0, None))

    def test_badges_flag_only_unplayed_bye_edges_once_proven(self):
        f = self.bye_season(10)
        season = f.season(1, 2021, final=False)
        f.game(1, 2021, 1, "Fresh", "P", (1, 0))
        f.game(1, 2021, 2, "Tired", "P", (1, 0))
        ahead, other = f.game(1, 2021, 3, "Tired", "Fresh"), f.game(1, 2021, 3, "P", "Q")
        played = f.con.execute("SELECT game_id FROM games WHERE season_id!=? AND week=3 LIMIT 1", (season,)).fetchone()[0]
        badges = watch_cliche_badges(f.con, "cfb", [ahead, other, played])
        self.assertEqual(list(badges), [ahead])
        self.assertEqual(badges[ahead][0]["team"], "Fresh")
        self.assertEqual(set(badges[ahead][0]), {"key", "label", "title", "href", "team"})
        self.assertEqual(watch_cliche_badges(f.con, "cbb", [ahead]), {})
        self.assertEqual(watch_cliche_badges(f.con, "cfb", []), {})
        f.con.execute("UPDATE games SET home_score=20,away_score=20 WHERE season_id!=?", (season,))
        self.assertEqual(watch_cliche_badges(f.con, "cfb", [ahead]), {})

    def test_rivalry_counts_only_prior_meetings(self):
        f = Fixture()
        f.game(1, 2010, 1, "Alpha", "Beta", (21, 14), favored_by=7)
        self.assertEqual(court(f.con, "cfb").trial("rivalry").games, 0)
        for i in range(1, 85):
            year = 2011 + (i - 1) // 10
            week = 1 + (i - 1) % 10
            f.game(1, year, week, "Alpha", "Beta", (21, 14), favored_by=7)
        found = court(f.con, "cfb")
        self.assertEqual(found.trial("rivalry").games, 5)
        self.assertEqual(found.rivalries[0]["meetings"], 85)
        self.assertEqual(found.rivalries[0]["favorites"], 5)

    def test_verdicts_are_computed_once_per_release(self):
        f = Fixture()
        with mock.patch.object(cliche_index, "hold_court", wraps=cliche_index.hold_court) as hold:
            first = court(f.con, "cfb")
            self.assertIs(court(f.con, "cfb"), first)
            self.assertEqual(hold.call_count, 1)
            f.con.execute("UPDATE meta SET value='next' WHERE key='release_id'")
            self.assertIsNot(court(f.con, "cfb"), first)
            self.assertIsNot(court(Fixture().con, "cfb"), first)

    @staticmethod
    def tried():
        """A release with exhibits, a famous rivalry and a Kryptonite series in both sports."""
        f = Fixture()
        for sport in (1, 2):
            for i in range(140):
                score = (14, 21) if i % 3 else (21, 14)
                f.game(sport, 2004 + i // 10, 1 + i % 10, "Alpha", "Beta’s", score, favored_by=7.3)
        return f

    @staticmethod
    def pages(con):
        return [render_cliche(con, sport) for sport in ("", "cfb", "cbb")]

    def test_the_court_stored_at_export_is_the_court_it_computed(self):
        f = self.tried()
        held, pages = {sport: hold_court(f.con, sport) for sport in ("cfb", "cbb")}, self.pages(f.con)
        for found in held.values():
            self.assertTrue(found.rivalries and found.kryptonite and any(t.examples for t in found.trials))
        _store_courts(f.con)
        with mock.patch.object(cliche_index, "hold_court", side_effect=AssertionError("computed again")):
            for sport, found in held.items():
                self.assertEqual(repr(court(f.con, sport)), repr(found))
            self.assertEqual(self.pages(f.con), pages)

    def test_a_missing_damaged_or_outdated_stored_court_is_computed(self):
        f = self.tried()
        held, pages = repr(hold_court(f.con, "cfb")), self.pages(f.con)
        _store_courts(f.con)
        key = cliche_index.court_key("cfb")
        good = f.con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()[0]
        code = json.loads(good)["code"]
        for bad in ("", "[]", "null", good[:-9], json.dumps({"code": code}), json.dumps({"code": code, "court": {"sport": "cfb"}}),
                    good.replace(code, "0" * 64)):
            with self.subTest(bad[:60]):
                f.con.execute("UPDATE meta SET value=? WHERE key=?", (bad, key))
                with self.assertLogs("web.cliche_index", "WARNING"):
                    self.assertEqual(repr(court(f.con, "cfb")), held)
        f.con.execute("DELETE FROM meta WHERE key LIKE 'cliche_court:%'")
        with mock.patch.object(cliche_index, "hold_court", wraps=hold_court) as hold:
            self.assertEqual(self.pages(f.con), pages)
            self.assertEqual(hold.call_count, 2)


class FlukeIndexTest(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.f.season(1, 2020, final=False)
        for name, history, now in (("Riser", 0, 20), ("Fallen", 20, 0), ("Giant", 25, 25), ("Small", -10, -10),
                                   ("Little", -12, -12), ("Tiny", -14, -14), ("Mini", -16, -16), ("Micro", -18, -18)):
            for year in range(2015, 2020):
                self.f.summary(1, name, year, history, previous=None if year == 2015 else history)
            self.f.summary(1, name, 2020, now, previous=history)
        for week in range(1, 4):
            self.f.game(1, 2020, week, "Riser", "Small", (21, 20), favored_by=-3)

    def board(self):
        return season_board(self.f.con, "cfb", 2020)

    def team(self, name):
        return next(t for t in self.board().teams if t.name == name)

    def test_quadrants_and_verdicts(self):
        board = self.board()
        self.assertEqual({t.name: board.quadrant(t) for t in board.teams if t.name in ("Riser", "Fallen", "Giant", "Small")},
                         {"Riser": "Breakouts", "Fallen": "Paper Dynasties", "Giant": "Powerhouses", "Small": "Rebuilding"})
        self.assertEqual([t.name for t in board.breakouts()], ["Riser"])
        self.assertEqual([t.name for t in board.paper_dynasties()], ["Fallen"])
        self.assertEqual([self.team(n).verdict for n in ("Riser", "Fallen", "Giant", "Small")], ["fluke", "slide", "steady", "unlucky"])

    def test_luck_is_wins_above_the_pregame_chances(self):
        riser = self.team("Riser")
        self.assertEqual((riser.games, riser.wins, riser.expected, riser.close_wins, riser.close_losses), (3, 3, 0.75, 3, 0))
        self.assertAlmostEqual(riser.luck, 2.25)
        self.assertEqual(board_names(self.board().by_luck()), ["Riser", "Small"])

    def test_baseline_never_includes_the_season_itself(self):
        self.f.con.execute("UPDATE season_records_summary SET closing_cors=99 WHERE year=2020")
        self.assertEqual(self.team("Riser").baseline, 0)

    def test_baseline_leans_on_recent_seasons(self):
        self.f.con.execute("UPDATE season_records_summary SET closing_cors=10 WHERE year=2019 AND program_id=?",
                           (self.f.program(1, "Riser"),))
        self.assertAlmostEqual(self.team("Riser").baseline, 2.8)

    def test_short_history_falls_back_to_last_season(self):
        self.f.summary(1, "Newcomer", 2019, 4)
        self.f.summary(1, "Newcomer", 2020, 5, previous=4)
        self.f.summary(1, "Debut", 2020, 5)
        newcomer = self.team("Newcomer")
        self.assertEqual((newcomer.baseline, newcomer.history), (4, 1))
        self.assertNotIn("Debut", board_names(self.board().teams))

    def test_file_panel(self):
        panel = fluke_file_panel(self.f.con, "cfb", self.f.program(1, "Riser"), 2020)
        self.assertEqual(set(panel), {"key", "category", "label", "headline", "verdict", "href", "accent", "card_text"})
        self.assertTrue(all(isinstance(value, str) and value for value in panel.values()))
        self.assertEqual((panel["href"], panel["accent"]), ("/cfb/fluke-or-real?season=2020&team=riser", "rise"))
        self.assertIn("Fluke alert", panel["verdict"])
        for sport, program, year in (("cfb", 999, 2020), ("cfb", 1, 1900), ("nba", 1, 2020), ("cbb", 1, 2020)):
            self.assertIsNone(fluke_file_panel(self.f.con, sport, program, year))

    def test_file_panel_computes_single_team_without_building_season_board(self):
        with cliche_index._LOCK:
            cliche_index._CACHE.clear()
        with (
            mock.patch.object(fluke_index, "_season_board", side_effect=AssertionError("must not build full board")),
            mock.patch.object(fluke_index, "_baselines", side_effect=AssertionError("must not scan all programs")),
        ):
            panel = fluke_file_panel(self.f.con, "cfb", self.f.program(1, "Riser"), 2020)
        with cliche_index._LOCK:
            self.assertEqual(len(cliche_index._CACHE), 0)
        board = self.board()
        riser = next(t for t in board.teams if t.name == "Riser")
        self.assertEqual(panel["headline"], f"{fluke_index.signed(riser.gap)} vs. baseline")
        self.assertEqual(panel["verdict"], f"{fluke_index.VERDICTS[riser.verdict]}: {fluke_index.explain(riser, 'cfb')}")

    def test_file_panel_reuses_cached_board_and_invalidates_on_release_change(self):
        with cliche_index._LOCK:
            cliche_index._CACHE.clear()
        pid = self.f.program(1, "Riser")
        self.board()  # warm full board in cliche_index._CACHE
        with (
            mock.patch.object(fluke_index, "_program_baseline", side_effect=AssertionError("should reuse cached board")),
            mock.patch.object(fluke_index, "_program_results", side_effect=AssertionError("should reuse cached board")),
        ):
            cached_panel = fluke_file_panel(self.f.con, "cfb", pid, 2020)
            self.assertIsNone(fluke_file_panel(self.f.con, "cfb", 999, 2020))
        self.assertIn("Fluke alert", cached_panel["verdict"])
        # Mutating the data / release_id must bypass the stale cached board.
        self.f.con.execute("UPDATE season_records_summary SET closing_cors=-20 WHERE year=2020 AND program_id=?", (pid,))
        self.f.con.execute("UPDATE meta SET value='fixture-v2' WHERE key='release_id'")
        fresh_panel = fluke_file_panel(self.f.con, "cfb", pid, 2020)
        self.assertIn("Real slide", fresh_panel["verdict"])

    def test_file_panel_matches_season_board_for_edge_cases(self):
        # Ties, pick-em lines, no games, short history, debut (no prev), and a hiatus after >=3 seasons.
        self.f.summary(1, "NoGames", 2019, 2.0)
        self.f.summary(1, "NoGames", 2020, 12.0, previous=2.0)
        self.f.summary(1, "Debut", 2020, 5.0)
        for year in (2015, 2016, 2017):
            self.f.summary(1, "Hiatus", year, 1.0, previous=None if year == 2015 else 1.0)
        self.f.summary(1, "Hiatus", 2020, 10.0, previous=None)
        self.f.game(1, 2020, 4, "Fallen", "Giant", (14, 14), favored_by=0)
        self.f.game(1, 2020, 5, "Giant", "Fallen", (21, 17), favored_by=4)

        board = self.board()
        by_pid = {t.program_id: t for t in board.teams}
        names = ("Riser", "Fallen", "Giant", "Small", "NoGames", "Debut", "Hiatus")
        for name in names:
            pid = self.f.program(1, name)
            with cliche_index._LOCK:
                cliche_index._CACHE.clear()
            panel = fluke_file_panel(self.f.con, "cfb", pid, 2020)
            team = by_pid.get(pid)
            if team is None:
                self.assertIsNone(panel, name)
            else:
                self.assertIsNotNone(panel, name)
                self.assertEqual(panel["verdict"], f"{fluke_index.VERDICTS[team.verdict]}: {fluke_index.explain(team, 'cfb')}", name)
                self.assertEqual(panel["headline"], f"{fluke_index.signed(team.gap)} vs. baseline", name)

    def test_releases_without_the_summary_table(self):
        self.f.con.execute("DROP TABLE season_records_summary")
        self.assertIsNone(season_board(self.f.con, "cfb", 2020))
        self.assertIsNone(fluke_file_panel(self.f.con, "cfb", self.f.program(1, "Riser"), 2020))
        self.assertIn("no earlier ratings", render_fluke(self.f.con, "cfb", {}))


def board_names(teams):
    return [t.name for t in teams]


class ThankYouTest(unittest.TestCase):
    RATINGS = {"Favorite": 25, "Cinderella": -5, "Waiting": 10, "Other": 5, "Next": 15}

    def tournament(self, labels=("1st Round", "1st Round", "2nd Round"), year=2020):
        f = Fixture()
        f.checkpoint(2, year, 18, self.RATINGS, cutoff=f"{year}-03-16T11:00:00+00:00")
        # Issued during the tournament, so it already knows about the upset.
        f.checkpoint(2, year, 19, {**self.RATINGS, "Cinderella": 40}, cutoff=f"{year}-03-20T11:00:00+00:00")
        f.checkpoint(2, year, 9999, {**self.RATINGS, "Cinderella": 40}, cutoff=f"{year}-04-06T11:00:00+00:00", code="FINAL")
        f.upset = f.game(2, year, 18, "Favorite", "Cinderella", (60, 70), start=f"{year}-03-19T18:00:00+00:00", ncaa=labels[0])
        f.game(2, year, 18, "Waiting", "Other", (70, 60), start=f"{year}-03-19T20:00:00+00:00", ncaa=labels[1])
        f.next = f.game(2, year, 18, "Waiting", "Cinderella", (70, 60), start=f"{year}-03-21T18:00:00+00:00", ncaa=labels[2])
        return f

    def test_gift_uses_ratings_frozen_before_the_tournament(self):
        f = self.tournament()
        gift, = gifts_by_season(f.con)[2020]
        self.assertEqual((gift.beneficiary, gift.favorite, gift.spoiler),
                         tuple(f.program(2, n) for n in ("Waiting", "Favorite", "Cinderella")))
        self.assertEqual((gift.upset_id, gift.next_id, gift.beneficiary_won), (f.upset, f.next, True))
        # Both sides of 15 points, from the ratings before the bracket began.
        self.assertAlmostEqual(gift.before + gift.after, 1)
        self.assertGreater(gift.gain, 0.7)

    def test_no_gift_without_an_upset_or_a_next_game(self):
        f = self.tournament()
        f.con.execute("UPDATE rankings SET rating_num=30 WHERE program_id=?", (f.program(2, "Cinderella"),))
        self.assertEqual(gifts_by_season(f.con)[2020], [])
        f = self.tournament()
        f.con.execute("DELETE FROM games WHERE game_id=?", (f.next,))
        self.assertEqual(gifts_by_season(f.con)[2020], [])

    def test_a_skipped_round_is_not_a_path(self):
        f = self.tournament(("1st Round", "1st Round", "Sweet 16"))
        f.game(2, 2020, 18, "Next", "Other", (70, 60), start="2020-03-21T20:00:00+00:00", ncaa="2nd Round")
        self.assertEqual(gifts_by_season(f.con)[2020], [])

    def test_third_place_games_and_unknown_labels_never_count(self):
        self.assertEqual(gifts_by_season(self.tournament(("1st Round", "1st Round", "Regional Third Place")).con)[2020], [])
        self.assertEqual(gifts_by_season(self.tournament(("East Region",) * 3).con), {})

    def test_unplayed_next_game_already_counts(self):
        f = self.tournament()
        f.con.execute("UPDATE games SET home_score=NULL,away_score=NULL WHERE game_id=?", (f.next,))
        gift, = gifts_by_season(f.con)[2020]
        self.assertIsNone(gift.beneficiary_won)
        self.assertIn("Not played yet", spec(render_thank_you(f.con, {}))[0]["rows"][2]["value"])

    @staticmethod
    def bracket(label="EAST REGION AT DALLAS"):
        teams, games = list(range(64)), []
        while len(teams) > 1:
            for a, b in zip(teams[::2], teams[1::2]):
                games.append({"game_id": len(games), "home_program_id": a, "away_program_id": b,
                              "home_score": 1, "away_score": 0, "ncaa_round": label})
            teams = teams[::2]
        return games

    def test_region_labels_need_the_whole_bracket(self):
        games = self.bracket()
        tiers = round_tiers(games)
        self.assertEqual([sum(t == n for t in tiers.values()) for n in range(1, 7)], [32, 16, 8, 4, 2, 1])
        self.assertEqual(round_tiers(games[:-1]), {})
        self.assertEqual(round_tiers(games[1:]), {})

    def test_shifted_round_names_from_2011_to_2015(self):
        def tiers(*labels):
            return list(round_tiers([{"game_id": i, "ncaa_round": label} for i, label in enumerate(labels)]).values())
        self.assertEqual(tiers("1st ROUND AT DAYTON OH", "2nd ROUND", "3rd ROUND", "Sweet 16"), [0, 1, 2, 3])
        self.assertEqual(tiers("First Four", "1st Round", "2nd Round", "Sweet 16"), [0, 1, 2, 3])


class RenderTest(unittest.TestCase):
    def pages(self, con, query):
        for sport in ("cfb", "cbb"):
            yield f"/{sport}/fluke-or-real", render_fluke(con, sport, query)
            yield f"/{sport}/cliche-court", render_cliche(con, sport, query)
        yield "/cliche-court", render_cliche(con, "", query)
        yield "/cbb/thank-you-cards", render_thank_you(con, query)

    def check(self, con, query):
        for path, html in self.pages(con, query):
            with self.subTest(path, query=query):
                self.assertIn(f'<link rel="canonical" href="{PUBLIC_ORIGIN}{path}">', html)
                self.assertNotIn("<script>alert", html)
                self.assertNotIn("None", html.partition("<main>")[2])

    def populated(self, name="Evil"):
        f = ThankYouTest().tournament()
        for sport in (1, 2):
            for i, team in enumerate((name, "Waiting", "Other", "Next")):
                for year in range(2016, 2021):
                    f.summary(sport, team, year, 10 * i if year < 2020 else 30 - 10 * i, rank=i + 1)
            f.game(sport, 2020, 1, name, "Other", (70, 69), favored_by=-12)
            for i in range(12):
                f.game(sport, 2004 + i, 1, name, "Next", (70, 60), favored_by=-9)
        return f

    def test_empty_release(self):
        con = Fixture().con
        self.check(con, {})
        self.check(con, {"season": XSS, "team": XSS})
        con.execute("DELETE FROM sports")
        self.assertIsNone(render_fluke(con, "cfb", {}))
        self.assertIsNone(render_cliche(con, "cfb"))
        self.assertIsNone(render_cliche(con, "nba"))
        self.assertIsNone(render_thank_you(con, {}))

    def test_populated_pages_escape_queries_and_names(self):
        f = self.populated(XSS)
        for query in ({}, {"season": "2020", "team": XSS}, {"season": XSS, "team": "' onload=x " + XSS}, {"season": "2019"}):
            self.check(f.con, query)
        html = render_fluke(f.con, "cfb", {"season": "2020", "team": XSS})
        self.assertIn(escape(XSS), html)
        self.assertEqual(spec(html)[0]["title"], XSS)

    def test_every_page_carries_one_card(self):
        for path, html in self.pages(self.populated().con, {}):
            with self.subTest(path):
                card, = spec(html)
                self.assertTrue(card["url"].startswith(PUBLIC_ORIGIN + path))
                self.assertTrue(card["title"] and card["headline"])

    def test_chart_dots_link_to_teams(self):
        html = render_fluke(self.populated().con, "cfb", {"season": "2020", "team": "waiting"})
        self.assertEqual(dots(html), 4)
        self.assertIn('href="/cfb/fluke-or-real?season=2020&amp;team=evil"', html)
        for name in ("Breakouts", "Powerhouses / Sustaining", "Paper Dynasties / Slumping", "Rebuilding"):
            self.assertIn(f">{name}</text>", html)
        self.assertEqual(html.count(' picked" href='), 1)
        self.assertIn('data-sortable="rankings"', html)

    def test_hung_jury_on_a_small_docket(self):
        html = render_cliche(self.populated().con, "cfb")
        self.assertIn("Hung jury", html)
        self.assertIn("Not enough games", html)
        self.assertIn('id="kryptonite"', html)


@unittest.skipUnless(SERVING_DB.is_file(), "needs a serving database")
class RealDataTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.con = connect_readonly(SERVING_DB, immutable=True)
        cls.names = dict(cls.con.execute("SELECT program_id,canonical_name FROM programs"))

    @classmethod
    def tearDownClass(cls):
        cls.con.close()

    def test_cliche_court(self):
        verdicts = {}
        for sport in ("cfb", "cbb"):
            for t in court(self.con, sport).trials:
                verdicts[sport, t.key] = t.verdict
                rate = f"won {t.win_rate:.1%} vs {t.expected_rate:.1%} expected, " if t.win_rate is not None else ""
                print(f"{sport} {t.key:8} {t.verdict:5} n={t.games:>7,} {rate}effect {t.effect:+.2f} ± {1.96 * t.error:.2f} {t.unit}")
        self.assertEqual(verdicts["cfb", "bye"], "True")
        for sport in ("cfb", "cbb"):
            for key in ("trap", "number", "letdown", "revenge"):
                self.assertEqual(verdicts[sport, key], "Myth", (sport, key))
        for sport in ("", "cfb", "cbb"):
            self.assertNotIn("Hung jury", render_cliche(self.con, sport).partition("</table>")[0])

    def test_flukes(self):
        for sport in ("cfb", "cbb"):
            year = self.con.execute("SELECT current_season FROM sports WHERE slug=?", (sport,)).fetchone()[0]
            board = season_board(self.con, sport, year)
            self.assertGreater(len(board.teams), 100)
            for label, teams in (("breakouts", board.breakouts()), ("paper dynasties", board.paper_dynasties()),
                                 ("luckiest", board.by_luck()), ("unluckiest", board.by_luck()[::-1])):
                print(f"{sport} {year} {label}: " + "; ".join(
                    f"{t.name} {t.rating:+.1f} vs {t.baseline:+.1f}, luck {t.luck:+.1f}, {fluke_index.VERDICTS[t.verdict]}" for t in teams[:5]))
            kept, count = fluke_index.carryover(self.con, sport)
            print(f"{sport} gap carried to next season: {kept:.1%} over {count:,}")
            html = render_fluke(self.con, sport, {})
            self.assertEqual(dots(html), len(board.teams))
            self.assertEqual(len(spec(html)), 1)

    def test_thank_you_cards(self):
        for g in leaderboard(self.con, 10):
            print(f"{g.year} {self.names[g.spoiler]} over {self.names[g.favorite]} -> {self.names[g.beneficiary]}: "
                  f"{g.before:.1%} -> {g.after:.1%} ({100 * g.gain:+.1f})")
        gifts = {(g.year, self.names[g.spoiler], self.names[g.favorite], self.names[g.beneficiary]): (round(100 * g.before, 1), round(100 * g.after, 1))
                 for season in gifts_by_season(self.con).values() for g in season}
        for path, chances in {
            (2018, "UMBC", "Virginia", "Kansas State"): (15.5, 86.0),
            (2023, "Fairleigh Dickinson", "Purdue", "Florida Atlantic"): (26.6, 94.7),
            (2022, "Saint Peter's", "Purdue", "North Carolina"): (38.5, 85.1),
        }.items():
            for found, expected in zip(gifts[path], chances):
                self.assertAlmostEqual(found, expected, delta=2)
        self.assertNotIn(2021, gifts_by_season(self.con))
        self.assertIn("Dear UMBC,", render_thank_you(self.con, {"season": "2018"}))


if __name__ == "__main__":
    unittest.main()
