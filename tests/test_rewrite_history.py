"""Tests for Rewrite History: exact single-season replays, and flips that really change results."""
from __future__ import annotations

import contextlib
import copy
import io
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from cfb.cors_v1 import CompletedGame, SeasonInput, replay_seasons
from scripts import rewrite_history as rh
from scripts import rewrite_history_page as page
from web.rewrite_history_facts import FACTS, POLL_DATA, REWRITE_DATA

ROOT = Path(__file__).resolve().parents[1]


def _game(week, home, home_score, away, away_score, *, neutral=False, away_division="fbs"):
    return CompletedGame(week, home, "fbs", home_score, away, away_division, away_score, neutral)


def _seasons() -> list[SeasonInput]:
    """Four small seasons with a tie, non-FBS opponents, a capped FCS blowout, an entrant and a returnee."""
    core = (("Alpha", "East"), ("Beta", "East"), ("Gamma", "West"), ("Delta", "West"))
    return [
        SeasonInput(2002, core + (("Kappa", "West"),), (
            _game(1, "Alpha", 24, "Beta", 23),
            _game(1, "Gamma", 17, "Delta", 17, neutral=True),
            _game(1, "Kappa", 30, "Minor College", 3, away_division="none"),
            _game(2, "Beta", 31, "Gamma", 17),
            _game(2, "Delta", 13, "Alpha", 34),
            _game(2, "Kappa", 20, "Lower State", 24, away_division="fcs"),
            _game(3, "Alpha", 31, "Gamma", 13, neutral=True),
            _game(3, "Beta", 28, "Delta", 10),
            _game(4, "Kappa", 14, "Beta", 27),
            _game(4, "Delta", 21, "Gamma", 28),
            _game(5, "Alpha", 38, "Kappa", 10),
        )),
        SeasonInput(2003, core + (("Kappa", "West"), ("Omega", "East")), (
            _game(1, "Alpha", 70, "Lower State", 0, away_division="fcs"),
            _game(1, "Beta", 27, "Omega", 24),
            _game(1, "Gamma", 20, "Kappa", 13),
            _game(2, "Beta", 17, "Alpha", 16),
            _game(2, "Omega", 35, "Delta", 14),
            _game(3, "Alpha", 42, "Omega", 21),
            _game(3, "Gamma", 23, "Beta", 30),
            _game(3, "Delta", 10, "Kappa", 9, neutral=True),
            _game(4, "Alpha", 28, "Gamma", 14),
            _game(4, "Beta", 24, "Delta", 3),
            _game(5, "Kappa", 21, "Omega", 28),
        )),
        SeasonInput(2004, core + (("Omega", "East"),), (
            _game(1, "Alpha", 20, "Beta", 21),
            _game(1, "Omega", 31, "Gamma", 30),
            _game(2, "Delta", 24, "Beta", 27),
            _game(2, "Alpha", 45, "Omega", 17),
            _game(3, "Gamma", 14, "Alpha", 35),
            _game(3, "Beta", 13, "Omega", 16),
            _game(4, "Delta", 6, "Alpha", 41),
            _game(4, "Beta", 44, "Gamma", 20),
        )),
        SeasonInput(2005, core + (("Kappa", "West"), ("Omega", "East")), (
            _game(1, "Kappa", 17, "Alpha", 20),
            _game(1, "Beta", 23, "Gamma", 20),
            _game(2, "Omega", 10, "Beta", 13),
            _game(2, "Alpha", 33, "Delta", 30),
            _game(3, "Alpha", 14, "Beta", 13, neutral=True),
            _game(3, "Kappa", 28, "Omega", 27),
            _game(4, "Gamma", 24, "Kappa", 21),
        )),
    ]


def _sweep(base, cache: Path, **options) -> None:
    """Run the sweep without its progress lines."""
    with contextlib.redirect_stdout(io.StringIO()):
        rh.sweep_seasons(base, cache, **options)


def _rows(replay):
    return {row["school"]: (row["rank"], row["cors"], row["record"]) for row in rh.final_rows(replay)}


def _find(season: SeasonInput, home: str, away: str) -> int:
    (index,) = [i for i, g in enumerate(season.completed_games) if (g.home_team, g.away_team) == (home, away)]
    return index


class SingleSeasonReplayTests(unittest.TestCase):
    def setUp(self):
        self.seasons = _seasons()

    def test_the_new_option_leaves_a_full_replay_unchanged(self):
        plain, plain_state = replay_seasons(self.seasons)
        pinned, pinned_state = replay_seasons(self.seasons, genesis_year=2002)
        self.assertEqual(plain, pinned)
        self.assertEqual(plain_state, pinned_state)

    def test_one_season_at_a_time_matches_the_full_replay_exactly(self):
        full, full_state = replay_seasons(self.seasons)
        base, replays = rh.build_baseline(self.seasons, keep_replays=True)
        for expected in full:
            self.assertEqual(expected, replays[expected.year], expected.year)
        self.assertEqual(full_state, base.final_state)

    def test_a_resumed_season_needs_the_archive_genesis(self):
        base, replays = rh.build_baseline(self.seasons, keep_replays=True)
        # 2003 adds Omega. Without the pinned genesis a new team is seeded as if history began there.
        (unpinned,), _ = replay_seasons([base.inputs[2003]], state=copy.deepcopy(base.carried[2003]))
        self.assertNotEqual(_rows(unpinned), _rows(replays[2003]))
        pinned, _ = rh.replay_one(base.inputs[2003], base.carried[2003], base.genesis)
        self.assertEqual(pinned, replays[2003])

    def test_replaying_from_a_carried_state_leaves_it_untouched(self):
        base = rh.build_baseline(self.seasons)
        before = copy.deepcopy(base.carried[2004])
        rh.replay_one(rh.flip_game(base.inputs[2004], 0), base.carried[2004], base.genesis)
        self.assertEqual(before, base.carried[2004])


class FlipTests(unittest.TestCase):
    def setUp(self):
        self.seasons = _seasons()
        self.base, self.replays = rh.build_baseline(self.seasons, keep_replays=True)

    def test_a_flip_swaps_exactly_one_score_by_position(self):
        season = self.base.inputs[2002]
        index = _find(season, "Alpha", "Beta")
        flipped = rh.flip_game(season, index)
        game = flipped.completed_games[index]
        self.assertEqual((game.home_score, game.away_score), (23, 24))
        for i, (before, after) in enumerate(zip(season.completed_games, flipped.completed_games)):
            if i != index:
                self.assertIs(before, after)

    def test_ties_and_non_fbs_games_are_not_flippable(self):
        season = self.base.inputs[2002]
        flippable = self.base.seasons[2002].flippable
        self.assertNotIn(_find(season, "Gamma", "Delta"), flippable)
        self.assertNotIn(_find(season, "Kappa", "Minor College"), flippable)
        self.assertNotIn(_find(season, "Kappa", "Lower State"), flippable)
        self.assertEqual(len(flippable), 8)
        with self.assertRaises(ValueError):
            rh.flip_game(season, _find(season, "Gamma", "Delta"))

    def test_flipping_a_win_by_number_one_hands_the_top_spot_to_a_team_that_was_idle(self):
        season = self.base.inputs[2002]
        info = self.base.seasons[2002]
        self.assertEqual(info.top, "Alpha")
        before = _rows(self.replays[2002])
        index = _find(season, "Delta", "Alpha")
        replay, _ = rh.replay_one(rh.flip_game(season, index), self.base.carried[2002], 2002)
        after = _rows(replay)
        self.assertEqual(rh.final_rows(replay)[0]["school"], "Beta")
        self.assertEqual((before["Alpha"][2], after["Alpha"][2]), ("4-0", "3-1"))
        self.assertEqual((before["Delta"][2], after["Delta"][2]), ("0-3-1", "1-2-1"))
        self.assertLess(float(after["Alpha"][1]), float(before["Alpha"][1]))
        self.assertGreater(float(after["Delta"][1]), float(before["Delta"][1]))
        # Beta did not play in the game. Its rating still moves because its opponents' ratings did.
        self.assertEqual(before["Beta"][2], after["Beta"][2])
        self.assertNotEqual(before["Beta"][1], after["Beta"][1])

    def test_a_one_point_game_need_not_decide_anything(self):
        season = self.base.inputs[2002]
        replay, _ = rh.replay_one(rh.flip_game(season, _find(season, "Alpha", "Beta")), self.base.carried[2002], 2002)
        self.assertEqual(rh.final_rows(replay)[0]["school"], "Alpha")
        self.assertNotEqual(_rows(replay), _rows(self.replays[2002]))

    def test_every_flip_changes_the_season_and_worker_processes_agree(self):
        with TemporaryDirectory() as folder:
            cache = Path(folder)
            _sweep(self.base, cache, workers=2, chunk=3)
            sweep = page.load_sweep(cache, self.base)
        for year in self.base.years:
            info = self.base.seasons[year]
            season = self.base.inputs[year]
            self.assertEqual(len(sweep[year]["rank"]), len(info.flippable))
            for number, index in enumerate(info.flippable):
                replay, _ = rh.replay_one(rh.flip_game(season, index), self.base.carried[year], self.base.genesis)
                rows = _rows(replay)
                for position, school in enumerate(info.teams):
                    self.assertEqual(int(sweep[year]["rank"][number][position]), rows[school][0])
                    self.assertEqual(int(sweep[year]["cors"][number][position]), rh.cents(rows[school][1]))
                # A flip that silently did nothing would return the published ratings.
                self.assertFalse(np.array_equal(sweep[year]["cors"][number], info.cors), (year, index))

    def test_a_flip_carried_forward_matches_a_full_replay_with_that_flip(self):
        year = 2003
        info = self.base.seasons[year]
        for number, index in enumerate(info.flippable):
            result = rh.flip_result(self.base, year, number)
            rewritten = [rh.flip_game(s, index) if s.year == year else s for s in self.seasons]
            full, _ = replay_seasons(rewritten)
            later = {replay.year: rh.final_rows(replay) for replay in full}
            following = self.base.seasons[year + 1]
            self.assertEqual(following.teams[result["next_top"]], later[year + 1][0]["school"])
            self.assertGreaterEqual(result["depth"], 1)
            for later_year, top, _ in result["later"]:
                self.assertEqual(self.base.seasons[later_year].teams[top], later[later_year][0]["school"])
                self.assertNotEqual(later[later_year][0]["school"], self.base.seasons[later_year].top)

    def test_the_tipping_point_is_the_first_change_that_moves_number_one(self):
        year = 2002
        season = self.base.inputs[year]
        info = self.base.seasons[year]
        index = _find(season, "Delta", "Alpha")  # Alpha won 34-13 on the road.
        change = rh.tipping_point(self.base, year, info.flippable.index(index))
        self.assertGreater(change, 1)
        self.assertLess(change, 42)

        def top(extra: int) -> str:
            replay, _ = rh.replay_one(rh.with_score(season, index, 13 + extra, 34), self.base.carried[year], 2002)
            return rh.final_rows(replay)[0]["school"]

        self.assertNotEqual(top(change), "Alpha")
        self.assertEqual(top(change - 1), "Alpha")
        self.assertNotEqual(top(42), "Alpha")  # The full swap is a 42-point change.

    def test_the_tipping_scan_ends_on_the_team_the_swap_puts_first(self):
        year = 2002
        season = self.base.inputs[year]
        info = self.base.seasons[year]
        index = _find(season, "Delta", "Alpha")
        number = info.flippable.index(index)
        steps = rh.tipping_profile(self.base, year, number)
        self.assertEqual(steps[0][0], rh.tipping_point(self.base, year, number))
        changes = [change for change, _ in steps]
        self.assertEqual(changes, sorted(set(changes)))
        self.assertLessEqual(changes[-1], 42)
        swapped, _ = rh.replay_one(rh.flip_game(season, index), self.base.carried[year], 2002)
        self.assertEqual(info.teams[steps[-1][1]], rh.final_rows(swapped)[0]["school"])
        # A game whose swap leaves #1 alone has no tipping point short of the swap either.
        quiet = info.flippable.index(_find(season, "Alpha", "Beta"))
        self.assertIsNone(rh.tipping_point(self.base, year, quiet))


class ScoreEditTests(unittest.TestCase):
    @unittest.skipUnless(page.node_binary(), "needs node")
    def test_only_completed_single_game_searches_are_reused(self):
        result = subprocess.run(
            [page.node_binary(), str(Path(__file__).with_name("rewrite_history_edits.cjs"))],
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


class PageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.seasons = _seasons()
        cls.base = rh.build_baseline(cls.seasons)
        cls.folder = TemporaryDirectory()
        cls.addClassCleanup(cls.folder.cleanup)
        _sweep(cls.base, Path(cls.folder.name), workers=1)
        cls.sweep = page.load_sweep(Path(cls.folder.name), cls.base)

    def _brute_force(self):
        deciders = without = 0
        years = set()
        for year in self.base.years:
            season = self.base.inputs[year]
            info = self.base.seasons[year]
            for index in info.flippable:
                replay, _ = rh.replay_one(rh.flip_game(season, index), self.base.carried[year], self.base.genesis)
                if rh.final_rows(replay)[0]["school"] != info.top:
                    deciders += 1
                    years.add(year)
                    game = season.completed_games[index]
                    without += info.top not in (game.home_team, game.away_team)
        return deciders, len(years), without

    @unittest.skipUnless(page.node_binary(), "needs node")
    def test_the_counts_and_data_match_a_direct_count(self):
        data, facts, _ = page.build(self.base, self.sweep, {})
        deciders, seasons, without = self._brute_force()
        self.assertGreater(deciders, 0)
        self.assertEqual(facts["flips"], sum(len(s.flippable) for s in self.base.seasons.values()))
        self.assertEqual((facts["deciders"], facts["seasons_with"], facts["without"]), (deciders, seasons, without))
        self.assertEqual(set(facts), set(FACTS))
        # Read back the complete snapshot, split assets and page metadata as written.
        script = page.data_script(data)
        self.assertEqual(json.loads(script.removeprefix("window.RH_DATA=").removesuffix(";\n")), data)
        written = {}
        with TemporaryDirectory() as folder:
            scripts = page.write_replay_assets(Path(folder), data)
            exec(page.facts_module(facts, *scripts), written)
            for key, si in (("POLL_DATA", -1), ("REWRITE_DATA", data["dec"][0][0])):
                script = (Path(folder) / "website/cfb/assets" / written[key]).read_text()
                index = json.loads(script.removeprefix("window.RH_DATA=").removesuffix(";\n"))
                self.assertEqual(index["seasons"][si], data["seasons"][si])
                self.assertEqual(sum("seed" in s for s in index["seasons"]), 1)
        self.assertEqual(written["FACTS"], facts)
        self.assertEqual(len(data["dec"]), deciders)
        self.assertEqual([s["y"] for s in data["seasons"]], self.base.years)
        self.assertEqual(sum(len(s["f"]) for s in data["seasons"]) // 3, facts["flips"])

    def test_shipped_replay_assets_match_the_public_snapshot_and_reach_hosting(self):
        text = (ROOT / page.DATA_FILE).read_text(encoding="utf-8")
        data = json.loads(text.removeprefix("window.RH_DATA=").removesuffix(";\n"))
        hosting = json.loads((ROOT / "firebase.json").read_text())["hosting"]
        rules = {rule["source"]: rule["headers"] for rule in hosting["headers"]}
        self.assertIn({"key": "Cache-Control", "value": "public, max-age=31536000, immutable"},
                      rules["/cfb/assets/replay/**"])
        with TemporaryDirectory() as folder:
            self.assertEqual(page.write_replay_assets(Path(folder), data), (POLL_DATA, REWRITE_DATA))
            files = list((Path(folder) / page.REPLAY_DIR).glob("*.js"))
            self.assertEqual(len(files), len(data["seasons"]) + 2)
            for file in files:
                path = file.relative_to(Path(folder) / hosting["public"])
                self.assertFalse(any(path.match(pattern) for pattern in hosting["ignore"]), path)
                self.assertEqual((ROOT / hosting["public"] / path).read_bytes(), file.read_bytes(), path)

    @unittest.skipUnless(page.node_binary(), "needs node")
    def test_replay_loader_reconstructs_every_season_and_handles_retries_and_races(self):
        subprocess.run([page.node_binary(), str(ROOT / "tests/replay_seasons.cjs"), POLL_DATA, REWRITE_DATA],
                       check=True)

    def test_an_unfinished_season_is_flippable_but_never_counted(self):
        seasons = _seasons()
        seasons[-1] = SeasonInput(2005, seasons[-1].members, seasons[-1].completed_games, is_final=False)
        base = rh.build_baseline(seasons)
        with TemporaryDirectory() as folder:
            _sweep(base, Path(folder), workers=1)
            sweep = page.load_sweep(Path(folder), base)
        analysis = page.analyze(base, sweep, {})
        self.assertEqual(len(sweep[2005]["rank"]), len(base.seasons[2005].flippable))
        self.assertNotIn(2005, {d["year"] for d in analysis["deciders"]})
        self.assertEqual(analysis["flips_tested"], sum(len(base.seasons[y].flippable) for y in (2002, 2003, 2004)))
        self.assertEqual(page.page_data(base, analysis)["meta"]["live"], {"year": 2005, "week": 4})

    def test_close_games_lead_and_seasons_take_turns(self):
        def game(year, margin, *, by_one=True, kind=page.HEAD_TO_HEAD, level_with=-1, week=1):
            return {"year": year, "margin": margin, "by_one": by_one, "kind": kind, "level_with": level_with,
                    "week": week, "game_index": 0}

        order = [
            game(1990, 2, kind=page.NEITHER_PLAYED),        # Not even playing beats playing.
            game(2010, 2),
            game(2005, 3, by_one=False),                    # Needs more than a one-point win.
            game(1950, 1, level_with=4),                    # Only the tiebreak.
            game(2010, 3),                                  # A season's second turn waits for the rest.
            game(1985, 4),
            game(2020, 8),
            game(2021, 9),
            game(1985, 10),
        ]
        self.assertEqual(page.page_order(order[::-1]), order)

    @unittest.skipUnless(page.node_binary(), "needs node")
    def test_the_longest_reach_view_covers_every_season_an_aftershock_changes(self):
        # In the shipped data a 1941 flip changes 1942 and 1950, and other flips reach 1950 from further back.
        text = (ROOT / page.DATA_FILE).read_text(encoding="utf-8")
        data = json.loads(text.removeprefix("window.RH_DATA=").removesuffix(";\n"))
        years = [season["y"] for season in data["seasons"]]
        flips = [
            {"year": years[place], "g": {"margin": 0}, "events": [{"year": years[event[0]]} for event in events]}
            for place, _, _, events in data["aft"]
        ]
        script = (
            "const E = require(process.argv[1]), flips = JSON.parse(require('fs').readFileSync(0, 'utf8'));"
            "console.log(JSON.stringify([E.furthestPerSeason(flips, null), E.furthestPerSeason(flips, 1942)]));"
        )
        done = subprocess.run(
            [page.node_binary(), "-e", script, str(page.ENGINE)],
            input=json.dumps(flips), capture_output=True, text=True, check=True,
        )
        kept, only_1942 = json.loads(done.stdout)
        earliest = {}
        for flip in flips:
            for event in flip["events"]:
                earliest[event["year"]] = min(earliest.get(event["year"], flip["year"]), flip["year"])
        shown = {}
        for flip in kept:
            for event in flip["events"]:
                shown[event["year"]] = min(shown.get(event["year"], flip["year"]), flip["year"])
        self.assertIn(1942, earliest)
        self.assertEqual(shown, earliest)
        self.assertLessEqual(len(kept), len(earliest))
        self.assertEqual([flip["year"] for flip in only_1942], [earliest[1942]])

    def test_a_scan_says_who_leads_after_a_one_point_win_for_the_loser(self):
        steps = [[2, 7], [5, 0], [6, 3]]  # Team 0 is the real #1 and takes the spot back at five points.
        self.assertEqual([page.holder_after(steps, n, 0) for n in (1, 2, 4, 5, 6, 9)], [0, 7, 7, 0, 3, 3])
        analysis = page.analyze(self.base, self.sweep, {})
        for d in analysis["deciders"]:
            # Without a scan a game is judged on its full swap: twice the margin, and the swap's own new #1.
            self.assertEqual((d["tip"], d["tip_team"]), (2 * d["margin"], d["new"]))
            self.assertEqual(d["by_one"], d["margin"] == 1)

    def test_the_scan_sets_the_smallest_change_and_the_lead_it_erases(self):
        tipping = {}
        for year in self.base.years:
            for number in range(len(self.base.seasons[year].flippable)):
                steps = rh.tipping_profile(self.base, year, number)
                if steps:
                    tipping[f"{year}:{number}"] = steps
        analysis = page.analyze(self.base, self.sweep, tipping)
        self.assertEqual(len(tipping), len(analysis["deciders"]))
        self.assertTrue(any(d["tip"] < 2 * d["margin"] for d in analysis["deciders"]))
        for d in analysis["deciders"]:
            info = self.base.seasons[d["year"]]
            self.assertEqual(d["tip"], tipping[f"{d['year']}:{d['flip_number']}"][0][0])
            self.assertEqual(d["erased"], int(info.cors[d["old_position"]]) - int(info.cors[d["tip_position"]]))
            game = self.base.inputs[d["year"]].completed_games[d["game_index"]]
            winner_home = game.home_score > game.away_score
            high = max(game.home_score, game.away_score)
            by_one = rh.with_score(self.base.inputs[d["year"]], d["game_index"], high + (not winner_home), high + winner_home)
            replay, _ = rh.replay_one(by_one, self.base.carried[d["year"]], self.base.genesis)
            self.assertEqual(d["by_one"], rh.final_rows(replay)[0]["school"] != info.top)

    def test_a_new_number_one_level_on_rating_is_marked_as_a_dead_heat(self):
        analysis = page.analyze(self.base, self.sweep, {})
        for d in analysis["deciders"]:
            self.assertEqual(d["level_with"] >= 0, d["new_lead"] == 0)
        # Give one flip's new #1 the same published rating as the team ranked behind it.
        d = analysis["deciders"][0]
        saved = self.sweep[d["year"]]
        runner_up = int(np.nonzero(saved["rank"][d["flip_number"]] == 2)[0][0])
        level = {year: dict(arrays) for year, arrays in self.sweep.items()}
        level[d["year"]]["cors"] = saved["cors"].copy()
        level[d["year"]]["cors"][d["flip_number"]][d["new_position"]] = saved["cors"][d["flip_number"]][runner_up]
        again = page.analyze(self.base, level, {})
        (same,) = [x for x in again["deciders"] if (x["year"], x["flip_number"]) == (d["year"], d["flip_number"])]
        self.assertEqual((same["new_lead"], same["level_with"]), (0, runner_up))
        self.assertEqual(len(again["deciders"]), len(analysis["deciders"]))  # Still a change of #1.
        row = page.page_data(self.base, again)["dec"][same["place"] - 1]
        self.assertEqual(row[-1], runner_up)

    @unittest.skipUnless(page.node_binary(), "needs node")
    def test_the_page_engine_matches_the_model_on_every_season_and_flip(self):
        flips, expected = [], []
        for place, year in enumerate(self.base.years):
            season = self.base.inputs[year]
            for number, index in enumerate(self.base.seasons[year].flippable):
                game = season.completed_games[index]
                flips.append({"season": place, "scores": {str(index): [game.away_score, game.home_score]}, "full": True})
                expected.append((year, number))
        got = page.run_engine({"seasons": [page.engine_season(self.base, y) for y in self.base.years], "flips": flips})
        for year, result in zip(self.base.years, got["baseline"]):
            info = self.base.seasons[year]
            self.assertEqual(result["cors"], [int(v) for v in info.cors], year)
            self.assertEqual(result["rank"], [int(v) for v in info.rank], year)
            self.assertEqual(result["record"], info.record, year)
        for (year, number), result in zip(expected, got["flips"]):
            self.assertEqual(result["cors"], [int(v) for v in self.sweep[year]["cors"][number]], (year, number))
            self.assertEqual(result["rank"], [int(v) for v in self.sweep[year]["rank"][number]], (year, number))

    @unittest.skipUnless(page.node_binary(), "needs node")
    def test_the_page_engine_carries_a_flip_into_later_seasons_as_the_model_does(self):
        # 2004 drops Kappa and 2005 brings it back, so the chain covers a program returning after a gap.
        last = self.base.years[-1]
        flips, expected = [], []
        for place, year in enumerate(self.base.years[:-1]):
            season = self.base.inputs[year]
            for index in self.base.seasons[year].flippable:
                game = season.completed_games[index]
                flips.append({
                    "season": place, "scores": {str(index): [game.away_score, game.home_score]}, "chain": last - year,
                })
                rewritten = [rh.flip_game(s, index) if s.year == year else s for s in self.seasons]
                full, _ = replay_seasons(rewritten)
                want = []
                for replay in full:
                    if replay.year > year:
                        info = self.base.seasons[replay.year]
                        rows = _rows(replay)
                        after = [rh.cents(rows[team][1]) for team in info.teams]
                        champion = info.position[info.top]
                        want.append({
                            "top": info.position[rh.final_rows(replay)[0]["school"]],
                            "lead": after[champion] - max(v for i, v in enumerate(after) if i != champion),
                        })
                expected.append(want)
        got = page.run_engine({"seasons": [page.engine_season(self.base, y) for y in self.base.years], "flips": flips})
        self.assertGreater(len(expected), 20)
        for want, result in zip(expected, got["flips"]):
            self.assertEqual(result["later"], want)
        # The carried change is real: some flip leaves a later season's lead different from the archive's.
        real = {y: int(round(self.base.seasons[y].lead * 100)) for y in self.base.years}
        self.assertTrue(any(
            later["lead"] != real[self.base.years[flip["season"] + step]]
            for flip, result in zip(flips, got["flips"])
            for step, later in enumerate(result["later"], 1)
        ))


def _archive() -> Path | None:
    candidate = Path(os.environ.get("SPORTSRANK_TEST_ARCHIVES", ROOT / "data")) / "cfb-archive.sqlite3"
    return candidate if candidate.is_file() else None


@unittest.skipUnless(_archive(), "needs the football archive")
class ArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inputs = rh.load_inputs(_archive())
        cls.base, cls.replays = rh.build_baseline(cls.inputs, keep_replays=True)

    def test_every_archived_season_replays_exactly_on_its_own(self):
        full, full_state = replay_seasons(self.inputs)
        self.assertGreaterEqual(len(full), 130)
        for expected in full:
            got = self.replays[expected.year]
            self.assertEqual(expected.weekly_rankings, got.weekly_rankings, expected.year)
            self.assertEqual(expected.preseason, got.preseason, expected.year)
            self.assertEqual(expected.final_uncertainty, got.final_uncertainty, expected.year)
        self.assertEqual(full_state, self.base.final_state)

    @unittest.skipUnless(page.node_binary(), "needs node")
    def test_the_page_engine_matches_the_model_on_real_seasons(self):
        # Pairs of neighboring seasons, so each sampled flip is also carried into the next one.
        first, last = self.base.years[0], self.base.years[-1]
        years = [first, first + 1, 1950, 1951, 2007, 2008, last - 1, last]
        flips, expected = [], []
        for place in range(0, len(years), 2):
            year = years[place]
            season = self.base.inputs[year]
            info = self.base.seasons[year]
            for index in info.flippable[:: max(1, len(info.flippable) // 6)]:
                game = season.completed_games[index]
                flips.append({
                    "season": place, "scores": {str(index): [game.away_score, game.home_score]}, "full": True, "chain": 1,
                })
                result = rh.flip_result(self.base, year, info.flippable.index(index))
                expected.append((
                    list(zip((int(v) for v in result["rank"]), (int(v) for v in result["cors"]))),
                    {"top": result["next_top"], "lead": result["next_lead"]},
                ))
        got = page.run_engine({"seasons": [page.engine_season(self.base, y) for y in years], "flips": flips})
        for year, result in zip(years, got["baseline"]):
            info = self.base.seasons[year]
            self.assertEqual(result["cors"], [int(v) for v in info.cors], year)
            self.assertEqual(result["rank"], [int(v) for v in info.rank], year)
            self.assertEqual(result["record"], info.record, year)
        self.assertGreater(len(expected), 20)
        for (table, following), result in zip(expected, got["flips"]):
            self.assertEqual(list(zip(result["rank"], result["cors"])), table)
            self.assertEqual(result["later"], [following])

    def _committed(self):
        """The committed page data, if it was built from the archive on this machine."""
        if not rh.archive_digest(_archive()).startswith(FACTS["archive"]):
            self.skipTest("the committed page was built from a different archive")
        text = (ROOT / page.DATA_FILE).read_text(encoding="utf-8")
        return json.loads(text.removeprefix("window.RH_DATA=").removesuffix(";\n"))

    def _game(self, year, week, teams, scores):
        season = self.base.inputs[year]
        (index,) = [
            i for i in self.base.seasons[year].flippable
            if season.completed_games[i].week == week
            and {season.completed_games[i].home_team, season.completed_games[i].away_team} == set(teams)
            and {season.completed_games[i].home_score, season.completed_games[i].away_score} == set(scores)
        ]
        return index

    def test_the_first_games_on_the_page_really_change_number_one(self):
        data = self._committed()
        self.assertEqual(len(data["dec"]), FACTS["deciders"])
        for place, index, new_top, *_ in data["dec"][:10]:
            year = data["seasons"][place]["y"]
            replay, _ = rh.replay_one(
                rh.flip_game(self.base.inputs[year], index), self.base.carried[year], self.base.genesis
            )
            top = rh.final_rows(replay)[0]["school"]
            self.assertEqual(top, self.base.seasons[year].teams[new_top])
            self.assertNotEqual(top, self.base.seasons[year].top)

    @unittest.skipUnless(page.node_binary(), "needs node")
    def test_a_1918_flip_reaches_the_1950_number_one_in_the_model_and_on_the_page(self):
        self._committed()
        # Great Lakes Navy played in 1918 and not again until the 1940s, so the change waits decades.
        index = self._game(1918, 8, ("Great Lakes Navy", "Rutgers"), (54, 14))
        _, state = rh.replay_one(rh.flip_game(self.base.inputs[1918], index), self.base.carried[1918], self.base.genesis)
        tops = {}
        for year in range(1919, 1951):
            replay, state = rh.replay_one(self.base.inputs[year], state, self.base.genesis, keep=False)
            tops[year] = rh.final_rows(replay)[0]["school"]
        self.assertEqual(self.base.seasons[1950].top, "Ohio State")
        self.assertEqual(tops[1950], "Army")
        self.assertEqual({y for y, top in tops.items() if top != self.base.seasons[y].top}, {1950})
        # It is a dead heat: both show the same rating, and the ranking lists the team with more wins first.
        first, second = rh.final_rows(replay)[:2]
        self.assertEqual((first["school"], second["school"]), ("Army", "Ohio State"))
        self.assertEqual(first["cors"], second["cors"])
        self.assertGreater(int(first["record"].split("-")[0]), int(second["record"].split("-")[0]))
        years = list(range(1918, 1951))
        game = self.base.inputs[1918].completed_games[index]
        got = page.run_engine({
            "seasons": [page.engine_season(self.base, y) for y in years],
            "flips": [{"season": 0, "scores": {str(index): [game.away_score, game.home_score]}, "chain": 32}],
        })
        later = got["flips"][0]["later"]
        self.assertEqual([self.base.seasons[y].teams[step["top"]] for y, step in zip(years[1:], later)], list(tops.values()))
        self.assertEqual(later[-1]["lead"], 0)


if __name__ == "__main__":
    unittest.main()
