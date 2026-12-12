"""Offline contracts for the forecast-only margin experiments (#313)."""
import json
import sqlite3
import unittest
import zlib

import numpy as np
import pandas as pd

from scripts.forecast_research import metrics, panel


class PregameTests(unittest.TestCase):
    def test_refuse_active_duplicate_missing_or_nonfinite_observations(self):
        from scripts.forecast_research.adjustments import walk

        games = season_panel()
        for bad in (games.assign(year=games.year+8), games.assign(game_id=1),
                    games[games.year != 2017], games.assign(actual=np.nan),
                    games.assign(gap=np.inf)):
            with self.assertRaises(ValueError):
                walk(bad, "cfb")

    def test_perturbation_moves_only_released_form_then_future_coefficients(self):
        from scripts.forecast_research.adjustments import MODELS, walk

        g = season_panel()
        at = (g.year == 2017) & (g.week == 2) & (g.home == 1)
        g.loc[at, "release"] = 4
        original, fits = walk(g, "cfb")
        g.loc[at, "actual"] += 40
        g["postseason"] = 1
        g["market"] = g.actual
        changed, other = walk(g, "cfb")
        self.assertEqual(fits[2017], other[2017])
        self.assertNotEqual(fits[2018], other[2018])
        year = original.year == 2017
        for model in MODELS:
            early = year & ((original.week < 4) if model == "Form" else True)
            np.testing.assert_array_equal(original.loc[early, model], changed.loc[early, model])
        self.assertTrue((original.loc[year, "Form"] != changed.loc[year, "Form"]).any())
        self.assertTrue((original.loc[original.neutral == 1, "Venue"] ==
                         original.loc[original.neutral == 1, "margin"]).all())
        self.assertEqual(len(original), 24)
        np.testing.assert_array_equal(original.game_id, np.arange(12, 36))

    def test_context_uses_pregame_affiliation_and_is_symmetric_on_neutral_ground(self):
        from scripts.forecast_research.adjustments import features

        frame = season_panel()
        frame.loc[:3, "home_conf"] = ["West", "East", "Indep.", None]
        frame.loc[:3, "away_conf"] = ["East", "East", "Indep.", "West"]
        frame.loc[:3, "neutral"] = 0
        frame["conference_game"] = 1
        x = features(frame, "cfb")
        np.testing.assert_array_equal(x["site_cross"][:4], [1, 0, 1, 0])
        frame["neutral"] = 1
        flip = frame.assign(home=frame.away, away=frame.home, gap=-frame.gap,
                            actual=-frame.actual, margin=-frame.margin,
                            home_conf=frame.away_conf, away_conf=frame.home_conf)
        np.testing.assert_allclose(features(frame, "cfb"), -features(flip, "cfb"))

    def test_form_respects_release_cohort_orientation_and_season_reset(self):
        from scripts.forecast_research.adjustments import form

        # A wins by ten more than expected but its result is delayed. B gets
        # the opposite residual. Reversing the game reverses the feature.
        g = pd.DataFrame(dict(
            year=[2017]*4 + [2018], week=[0, 1, 2, 3, 0], release=[2, 2, 3, 4, 1],
            home=[1, 1, 1, 2, 1], away=[2, 2, 2, 1, 2],
            actual=[12, -6, 1, -1, 2], margin=[2, -6, 1, -1, 1],
        ))
        np.testing.assert_allclose(form(g, 15), [0, 0, 20/90, -20/105, 0])
        g.loc[0, "release"] = 0
        with self.assertRaisesRegex(ValueError, "release"):
            form(g, 15)


def season_panel():
    games = []
    for year in (2016, 2017, 2018):
        for week in range(6):
            for k in range(2):
                home, away = (1, 2) if k == 0 else (3, 4)
                gap = (1 if week % 2 else -1) * (4 + 7*k)
                margin = gap + 3*k
                actual = margin + 6*(week+1) - 10*k
                games.append(dict(year=year, week=week, release=week+1, home=home, away=away,
                                  neutral=1-k, home_conf="East", away_conf="West" if k else "East",
                                  gap=gap, margin=margin, actual=actual, prior=week,
                                  win=int(actual > 0), game_id=len(games)))
    return pd.DataFrame(games)


class PairedScoringTests(unittest.TestCase):
    def test_early_and_mismatch_breakdown_reconciles_to_squared_error_saved(self):
        from scripts.forecast_research.margin_study import overlap

        g = pd.DataFrame(dict(prior=[0, 1, 2, 3], margin=[30., 1., -22.5, 1.], actual=[20, 2, -20, 4],
                              Form=[25., 0., -23., 2.]))
        rows = overlap(g, "cfb")
        self.assertEqual([r["n"] for r in rows.values()], [1, 1, 1, 1])
        self.assertAlmostEqual(sum(r["saved"] for r in rows.values()), 75 - 3 - 2.75 + 5)

    def test_identical_margin_candidate_has_zero_paired_changes(self):
        from scripts.forecast_research.spreads import compare

        # Generate nine seasons with both wins and losses at each spread.
        year = np.repeat(np.arange(2017, 2026), 8)
        m = np.tile([-4., -4., -4., -4., 4., 4., 4., 4.], 9)
        y = np.tile([1, 0, 0, 0, 0, 1, 1, 1], 9)
        g = pd.DataFrame(dict(year=year, game_id=np.arange(len(y)), margin=m, Equal=m,
                              actual=2*y-1, win=y, p=panel.chances(m, "cfb"), week=0))
        report = compare(g, "cfb", ["Equal"], 8, {"All": np.ones(len(y), bool)})
        for key in ("rmse", "mae", "brier", "loss"):
            change = report["deltas"]["Equal"][key]
            self.assertEqual(change["mean"], 0.)
            np.testing.assert_array_equal(change["week"], 0.)
        self.assertFalse(report["deltas"]["Equal"]["advance"])
        with self.assertRaisesRegex(ValueError, "identity"):
            compare(g.assign(game_id=3), "cfb", ["Equal"], 8, {})

    def test_screen_rejects_an_accuracy_trade_off_or_a_near_miss(self):
        from scripts.forecast_research.spreads import advances

        result = dict(mean=-.02, wins=6, years=9, simultaneous=[-.03, -.0001])
        self.assertTrue(advances(result, 0, 0))
        for changes in (dict(mean=-.0199), dict(wins=5), dict(simultaneous=[-.03, 0.])):
            self.assertFalse(advances(result | changes, -.01, -.001))
        self.assertFalse(advances(result, .001, -.001))
        self.assertFalse(advances(result, -.001, .0001))

    def test_picks_use_line_and_signal_when_picking_population_changes(self):
        from scripts.forecast_research.spreads import picks

        # Both right, flip from wrong, flip from right, new pick, lost pick.
        actual = np.array([1, 5, 4, -1, 8])
        reference = np.array([3, -1, 2, 0, 1])
        new = np.array([4, 2, -1, -4, 0])
        report = picks(actual, new, reference)
        self.assertEqual(report, dict(common=3, gains=1, losses=1, added=1, dropped=1))

    def test_rmse_roots_are_taken_after_resampling_each_side(self):
        from scripts.forecast_research.spreads import change

        # One slate of each size. Each season draw duplicates the first,
        # duplicates the second, or includes both in their original ratio.
        games = pd.DataFrame(dict(year=[1, 2, 2], week=0, actual=1.))
        candidate = np.array([1., 2., 2.])
        reference = np.array([4., 1., 1.])
        result = change(games, candidate, reference, metrics.Blocks(games, 500, 50), 8)
        expected = np.sqrt(2/3) - np.sqrt(3)
        self.assertAlmostEqual(result["mean"], expected)
        self.assertEqual(result["wins"], 1)
        np.testing.assert_allclose(result["season"], [-3, 1])
        np.testing.assert_allclose(result["week"], expected)
        np.testing.assert_allclose(result["loo"], [-3, 1])
        with self.assertRaises(ValueError):
            change(games, candidate[1:], reference, metrics.Blocks(games, 10, 10), 8)


class ReferenceTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE schools(school_id,canonical_name);
            INSERT INTO schools VALUES(1,'A'),(2,'B');
            CREATE TABLE performance_seasons(year,report_json_zlib);
            CREATE TABLE games(year,home_school_id,away_school_id,home_score,away_score,
                               home_cors_delta,away_cors_delta);
        """)

    def test_reference_credit_uses_the_right_side_and_the_specific_loss(self):
        from scripts.forecast_research.references import credit

        self.db.executemany("INSERT INTO games VALUES(?,?,?,?,?,?,?)",
                            [(2023, 1, 2, 90, 60, 6300, -4800), (2023, 1, 2, 51, 60, -8200, 7100)])
        self.assertEqual(credit(self.db, 2023, "A", "B", win=False), -.82)
        self.assertEqual(credit(self.db, 2023, "B", "A", win=False), -.48)
        self.db.execute("INSERT INTO games VALUES(2023,1,2,50,60,-1234,2345)")
        with self.assertRaisesRegex(ValueError, "credit"):
            credit(self.db, 2023, "A", "B", win=False)

    def test_market_is_oriented_and_must_match_the_game_and_score(self):
        from scripts.forecast_research.references import market_lines

        g = pd.DataFrame(dict(year=[2020, 2020], home=[1, 2], away=[2, 1],
                              week=[1, 2], neutral=[0, 1], actual=[3, -7]))
        first = dict(week=1, home="A", away="B", neutral_site=False,
                     actual_home_margin=3, provider="teamrankings", market_home_handicap=-5)
        second = dict(first, home="B", away="A", week=2, neutral_site=True,
                      actual_home_margin=-7, market_home_handicap=None)
        for records in ([second, first], [first], [first, first], [dict(first, actual_home_margin=-3), second],
                        [dict(first, provider="Bovada"), second], [first, dict(second, neutral_site=False)]):
            self.db.execute("DELETE FROM performance_seasons")
            blob = zlib.compress(json.dumps(dict(games=records)).encode())
            self.db.execute("INSERT INTO performance_seasons VALUES(2020, ?)", (blob,))
            if records == [second, first]:
                np.testing.assert_allclose(market_lines(self.db, g), [5., np.nan])
            else:
                with self.assertRaises(ValueError):
                    market_lines(self.db, g)
