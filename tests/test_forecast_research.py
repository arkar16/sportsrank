"""Portable tests for the read-only, forward-season forecast study."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
import pandas as pd

from scripts.forecast_research import calibration, metrics, panel
from web.render import _win_probability


class PanelTests(unittest.TestCase):
    def test_unverified_archive_refused_before_sql(self):
        with TemporaryDirectory() as tmp:
            (Path(tmp) / "cfb-archive.sqlite3").write_bytes(b"wrong vintage")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                panel.load(Path(tmp), "cfb")

    def test_monday_exact_buffer_and_date_only(self):
        monday = datetime(2024, 1, 1, 11, tzinfo=timezone.utc)
        def release(start, date_only=False):
            return panel.basketball_release(0, monday.isoformat(), start.isoformat(), date_only)
        self.assertEqual(release(monday + timedelta(days=6)), 1)
        self.assertEqual(release(monday + timedelta(days=6), True), 2)
        self.assertEqual(release(monday + timedelta(weeks=1, hours=-6)), 2)
        self.assertEqual(release(monday + timedelta(weeks=1)), 2)
        with self.assertRaisesRegex(ValueError, "cutoff"):
            release(monday)
        with self.assertRaisesRegex(ValueError, "cutoff"):
            release(monday + timedelta(weeks=1, seconds=1))

    def test_counts_use_only_available_finals_and_reset(self):
        rows = pd.DataFrame([
            (2021, 0, 1, 2, 2), (2021, 0, 1, 2, 1), (2021, 1, 2, 1, 2),
            (2021, 2, 1, 2, 3), (2022, 0, 1, 2, 1),
        ], columns=["year", "week", "home", "away", "release"])
        self.assertEqual(panel.prior_counts(rows).tolist(), [0, 0, 1, 3, 0])

    def test_website_and_research_probabilities_agree(self):
        for sport, sd in (("cfb", 15), ("cbb", 11)):
            margins = np.array([-5*sd, -sd, -0.01, 0, 0.01, sd, 5*sd])
            actual = panel.chances(margins, sport)
            expected = [_win_probability(m, sport_slug=sport) for m in margins]
            np.testing.assert_allclose(actual, expected, atol=1e-15, rtol=0)
            np.testing.assert_allclose(actual + actual[::-1], 1.)
            self.assertEqual(actual[3], .5)


class MetricTests(unittest.TestCase):
    def test_probabilities_and_average_ranks_with_ties(self):
        y, p = np.array([0, 0, 1, 1]), np.array([.1, .5, .5, .9])
        self.assertAlmostEqual(metrics.auc(y, p), 3.5 / 4)
        brier, loss = metrics.errors(y, p)
        self.assertAlmostEqual(brier.mean(), .13)
        self.assertAlmostEqual(loss.mean(), -np.log(.45) / 2)
        for bad in (np.array([0, .3]), np.array([0, .4, 1, np.nan]), np.array([0, .3, .5, 2])):
            with self.assertRaises(ValueError):
                metrics.errors(y, bad)

    def test_known_logit_calibration_and_reliability(self):
        y = np.array([1, 0, 0, 0, 1, 1, 1, 0])
        p = np.repeat([.25, .75], 4)
        np.testing.assert_allclose(metrics.calibration(y, p), [0., 1.], atol=1e-10)
        self.assertEqual(metrics.ece(y, p), 0.)
        overconfident = metrics.expit(2 * metrics.logit(p) + .2)
        np.testing.assert_allclose(metrics.calibration(y, overconfident), [-.1, .5], atol=1e-10)

    def test_resampling_keeps_games_paired_and_slates_together(self):
        frame = pd.DataFrame(dict(year=[1, 1, 2, 2, 2, 2], week=[0, 0, 0, 0, 1, 1]))
        # Every block equals zero. Independent game draws would not.
        d = np.array([1, -1, 2, -2, 3, -3])
        draws = metrics.Blocks(frame, season_draws=200, week_draws=100)
        for result in draws.means(d):
            np.testing.assert_array_equal(result, 0)
        # Whole-season sampling varies the mix, stratified weeks hold it fixed.
        seasons, weeks = draws.means(np.array([1, 1, 0, 0, 0, 0]))
        self.assertEqual(set(seasons), {0, 1/3, 1})
        np.testing.assert_allclose(weeks, 1/3)


def example_games():
    # Repeated fixtures at complementary margins with finite upset rates.
    m = np.tile([-15., -4., 0., 4., 15.], 24)
    y = np.tile([0, 0, 1, 1, 1, 0, 1, 0, 0, 1, 1, 0, 0, 1, 0, 0, 1, 0, 0, 1], 6)
    return pd.DataFrame(dict(year=np.repeat([2016, 2017, 2018], 40), margin=m, win=y,
                             actual=2*y-1, p=panel.chances(m, "cfb"), prior=3,
                             game_id=np.arange(len(y))))


class ConversionTests(unittest.TestCase):
    def test_forecast_symmetry_pickem_and_finite_upset_chances(self):
        data = example_games()
        train, test = data[data.year < 2017], data[data.year == 2017].copy()
        test.loc[test.margin.abs() == 15, "margin"] *= 5
        test["p"] = panel.chances(test.margin, "cfb")
        result, _ = calibration.predict(train, test, "cfb")
        self.assertEqual(len(result), 6)
        for name, p in result.items():
            with self.subTest(name=name):
                self.assertTrue(((p > 0) & (p < 1)).all())
                np.testing.assert_allclose(p[:5] + p[:5][::-1], 1., atol=1e-12)
                self.assertEqual(p[2], .5)
                self.assertTrue(np.all((p - .5) * test.margin >= 0))

    def test_decreasing_isotonic_bins_are_pooled_by_weight(self):
        counts = np.array([300, 100, 100])
        wins = np.array([270, 50, 95])
        # Two first bins pool to the weighted mean. Last is distinct.
        np.testing.assert_allclose(calibration.isotonic(wins, counts), [.8, .8, .95])

    def test_training_precedes_all_targets(self):
        games = example_games()
        with self.assertRaisesRegex(ValueError, "earlier"):
            calibration.predict(games, games, "cfb")
        original, _ = calibration.walk(games, "cfb")
        self.assertEqual(list(original.game_id), list(range(40, 120)))
        games.loc[games.year >= 2017, "actual"] *= 30
        games.loc[[40, 41, 82], "actual"] *= -1
        games["win"] = (games.actual > 0).astype(int)
        shifted, _ = calibration.walk(games, "cfb")
        for name in calibration.MODELS:
            np.testing.assert_array_equal(original[name][:40], shifted[name][:40])
        self.assertFalse(original["RMSE scale"].equals(shifted["RMSE scale"]))

    def test_negative_scale_cannot_reverse_the_favorite(self):
        games = example_games()
        games.loc[games.year == 2016, "win"] = 1 - games.win
        with self.assertRaisesRegex(ValueError, "Nonpositive"):
            calibration.walk(games, "cfb")

    def test_decision_gate_requires_all_four_conditions(self):
        change = dict(mean=-.001, wins=6, years=9, simultaneous=[-.0018, -.0002])
        self.assertTrue(calibration.advances(change, -.0001))
        for failure in (dict(mean=-.0004), dict(wins=5), dict(simultaneous=[-.002, .0001])):
            self.assertFalse(calibration.advances(change | failure, -.0001))
        self.assertFalse(calibration.advances(change, 0))
