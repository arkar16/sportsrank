"""Offline contracts for the excitement and CORS research harnesses."""
from __future__ import annotations

from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import sqlite3
import unittest

import pandas as pd

from cfb.cors_v1 import CompletedGame, SeasonInput, UNCAPPED_VERSION, replay_seasons
from scripts import evaluate_cors_v12_challengers as cors
from scripts import evaluate_full_excitement_coverage as appeal


def football_seasons():
    members = (("A", "East"), ("B", "East"), ("C", "East"))
    games = (
        CompletedGame(0, "A", "fbs", 42, "B", "fbs", 17, False),
        CompletedGame(0, "C", "fbs", 70, "F", "fcs", 0, False),
        CompletedGame(1, "C", "fbs", 14, "A", "fbs", 35, False),
        CompletedGame(2, "B", "fbs", 24, "C", "fbs", 21, True),
        CompletedGame(3, "A", "fbs", 63, "F", "fcs", 3, False),
        CompletedGame(4, "A", "fbs", 10, "B", "fbs", 17, False),
    )
    return [SeasonInput(year, members, games) for year in (2023, 2024)]


def basketball_seasons():
    seasons = []
    for year, day in ((2023, 2), (2024, 1)):
        monday = datetime(year, 1, day, 11, tzinfo=timezone.utc)
        rows = [dict(team_id=i, school=name, wins=0, losses=0) for i, name in enumerate(("A", "B", "C"), 1)]
        ranks = [dict(week=w, rows=rows, cutoff_utc=(monday + timedelta(weeks=w)).isoformat())
                 for w in range(7)]
        # The W2 final's six-hour result buffer ends exactly at the W3
        # checkpoint. W3's forecast must still be independent of that score.
        schedule = [(0, 1, 2, 30), (0, 2, 3, 15), (1, 3, 1, 18),
                    (2, 1, 3, -12), (3, 2, 1, 7), (4, 1, 3, 10), (5, 3, 2, -8)]
        forecasts = []
        for i, (week, home, away, margin) in enumerate(schedule):
            start = monday + timedelta(weeks=week, hours=8 + i)
            if week == 2:
                start = monday + timedelta(weeks=3, hours=-6)
            forecasts.append(dict(game_id=year*100 + i, cutoff_utc=ranks[week]["cutoff_utc"],
                                  start_utc=start.isoformat(), neutral_site=False, home_team_id=home,
                                  away_team_id=away, actual_home_margin=margin, date_only=False))
        seasons.append(dict(season=year, rankings=ranks, forecasts=forecasts, final_cutoff_utc=ranks[-1]["cutoff_utc"]))
    return cors.BasketballInputs(seasons, {(s["season"], t): t for s in seasons for t in (1, 2, 3)}, {})


class PhaseTwoResearchTests(unittest.TestCase):
    def test_football_cutoff_and_reproducibility_for_every_challenger(self):
        seasons = football_seasons()
        season = seasons[-1]
        altered = tuple(replace(g, home_score=80) if g.week == 2 else g for g in season.completed_games)
        control = cors.replay_football(seasons, cors.CONTROL, 2024)
        for model in cors.CFB:
            with self.subTest(model=model):
                original = cors.replay_football(seasons, model, 2024)
                changed = cors.replay_football([seasons[0], replace(season, completed_games=altered)], model, 2024)
                self.assertEqual(original, cors.replay_football(seasons, model, 2024))
                self.assertEqual(original.margins.keys(), changed.margins.keys())
                for key, margin in original.margins.items():
                    if key[1] <= 2:
                        self.assertEqual(margin, changed.margins[key])
                self.assertNotEqual(original.margins[(2024, 4, "A", "B", False)],
                                    changed.margins[(2024, 4, "A", "B", False)])
                if model != cors.CONTROL:
                    self.assertNotEqual(original.margins, control.margins)

    def test_fcs_refinement_preserves_raw_shared_tier_and_limits_team_credit(self):
        season = football_seasons()[0]
        credits, tiers = [], []
        for score in (75, 95):
            game = CompletedGame(0, "A", "fbs", score, "F", "fcs", 0, False)
            season = replace(season, completed_games=(game,))
            raw, _ = replay_seasons([season], model_version=UNCAPPED_VERSION)
            candidate = cors.replay_football([season], "FCS +14", season.year)
            tiers.append(candidate.fcs_strength[season.year])
            credits.append(candidate.win_impacts[(season.year, 0, "A", "F", False)])
            self.assertAlmostEqual(tiers[-1], raw[0].fcs_rating_end)
        self.assertEqual(*credits)
        self.assertNotEqual(*tiers)

    def test_basketball_cutoff_includes_six_hour_buffer_for_every_challenger(self):
        inputs = basketball_seasons()
        prior, season = inputs.seasons
        changed = [{**g, "actual_home_margin": 48} if g["game_id"] == 202403 else g for g in season["forecasts"]]
        altered = replace(inputs, seasons=[prior, {**season, "forecasts": changed}])
        control = cors.replay_basketball(inputs, cors.CONTROL, 2024)
        for model in cors.CBB:
            with self.subTest(model=model):
                original = cors.replay_basketball(inputs, model, 2024)
                replay = cors.replay_basketball(altered, model, 2024)
                self.assertEqual(original, cors.replay_basketball(inputs, model, 2024))
                self.assertEqual(original.margins.keys(), replay.margins.keys())
                for game_id in range(202400, 202405):  # through W3, including the altered W2 game
                    self.assertEqual(original.margins[game_id], replay.margins[game_id])
                self.assertNotEqual(original.margins[202405], replay.margins[202405])
                if model != cors.CONTROL:
                    self.assertNotEqual(original.margins, control.margins)

    def test_final_fallback_includes_cutoff_neighbors_and_excludes_ties_and_future_labels(self):
        # All 60 matches tie at the 50th-neighbour boundary. Dropping the last
        # ten makes the answer 20 instead of 30. Historical ties have no measured
        # target for this estimator, even when their final margin is closer.
        rows = [(2015, 7, 49, 20., 2.)] * 50 + [(2015, 7, 49, 80., 2.)] * 10
        rows += [(2015, 0, 0, 82., 2.)] * 60
        rows += [(2017, 7, 49, 64., 3.), (2017, 0, 14, 70., 2.), (2020, 7, 49, 99., 2.)]
        frame = pd.DataFrame(rows, columns=["year", "margin", "total", "aev", "bonus"])
        for bonuses, expected in ((False, 30.), (True, 31.)):
            original, train_size = appeal.fold(frame, 2017, "cfb", bonuses)
            self.assertEqual((train_size, len(original)), (60, 1))
            self.assertEqual(original["Margin kNN"].iloc[0], expected)
            self.assertEqual(original["Margin + total kNN"].iloc[0], expected)
            changed = frame.copy()
            changed.loc[changed.year >= 2017, "aev"] = 1.
            revised, _ = appeal.fold(changed, 2017, "cfb", bonuses)
            pd.testing.assert_frame_equal(original[list(appeal.METHODS)], revised[list(appeal.METHODS)])
            repeated, _ = appeal.fold(frame, 2017, "cfb", bonuses)
            pd.testing.assert_frame_equal(original, repeated, check_exact=True)

    def test_evaluators_read_real_archives_without_mutation(self):
        # Pin no mutable season counts in CI. The full dated reports have
        # separate --check entry points. Exercise both actual archive adapters.
        from tests.archive_site import private_archive
        paths = [private_archive(sport) for sport in ("cfb", "cbb")]
        def digests():
            result = []
            for path in paths:
                with path.open("rb") as f:
                    result.append(hashlib.file_digest(f, "sha256").digest())
            return result
        before = digests()
        expected_rows = []
        for path in paths:
            with closing(appeal.archive(path)) as db:
                with self.assertRaisesRegex(sqlite3.OperationalError, "readonly"):
                    # A zero-row write remains harmless if the guard regresses.
                    db.execute("UPDATE meta SET value=value WHERE 0")
                # Independent totals include the separate early football table.
                n, bev, aev = db.execute("""
                    SELECT SUM(n),SUM(b),SUM(a) FROM (
                        SELECT COUNT(*) n, COUNT(bev) b, COUNT(aev) a FROM games UNION ALL
                        SELECT COUNT(*), COUNT(bev), COUNT(aev) FROM early_excitement_games)
                    """).fetchone()
                expected_rows.append((n, bev, aev))
        try:
            report = appeal.evaluate(data=paths[0].parent)
            totals = [line.split(" | ") for line in report.splitlines() if line.startswith(("| CFB |", "| CBB |"))][:2]
            self.assertEqual([(int(r[1]), int(r[2]), int(r[5])) for r in totals], expected_rows)
            cbb, cbb_games = cors.read_basketball(paths[1], first_year=2024, last_year=2024)
            cfb, cfb_games = cors.read_football(paths[0])
            # Exercise both real input adapters and complete seasons of a
            # challenger. Full genesis-to-holdout determinism uses --check.
            basketball = cors.replay_basketball(cbb, "Combined", 2024)
            football = cors.replay_football([s for s in cfb if s.year == 2024], "FCS +14", 2024)
            self.assertEqual(set(cbb_games.key), basketball.margins.keys())
            self.assertEqual(set(cfb_games[cfb_games.ranked_pair & (cfb_games.year == 2024)].key),
                             football.margins.keys())
        finally:
            self.assertEqual(before, digests())


if __name__ == "__main__":
    unittest.main()
