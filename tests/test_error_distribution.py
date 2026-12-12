"""Chronological scale windows, distribution quantiles and screens for issue #320."""
from math import sqrt
import unittest

import numpy as np
import pandas as pd


def season_panel():
    year = np.arange(2008, 2020)
    return pd.DataFrame(dict(game_id=year, year=year, margin=0., actual=year-2007))


class WindowTests(unittest.TestCase):
    def test_windows_expand_and_expire_on_complete_years_only(self):
        from scripts.forecast_research.shape import windows

        g = season_panel()
        test, fits = windows(g, "cfb")
        self.assertEqual(test.game_id.tolist(), [2017, 2018, 2019])
        np.testing.assert_allclose(test.recent, [sqrt((a*a+(a+1)**2+(a+2)**2)/3) for a in (7, 8, 9)])
        self.assertAlmostEqual(test["expanding"].iloc[0], sqrt(sum(i**2 for i in range(1, 10))/9))
        self.assertEqual(fits[2018]["recent_n"], 3)
        self.assertEqual(fits[2018]["n"], 10)
        changed = g.copy()
        changed.loc[g.year == 2014, "actual"] = 100
        new, _ = windows(changed, "cfb")
        self.assertNotEqual(new.recent.iloc[0], test.recent.iloc[0])
        np.testing.assert_array_equal(test.recent.iloc[1:], new.recent.iloc[1:])
        self.assertTrue((test["expanding"] != new["expanding"]).all())
        changed = g.copy()
        changed.loc[g.year == 2018, "actual"] = 50
        _, updated = windows(changed, "cfb")
        self.assertEqual(fits[2018], updated[2018])
        self.assertNotEqual(fits[2019], updated[2019])

    def test_different_season_sizes_keep_each_game_at_equal_weight(self):
        from scripts.forecast_research.shape import windows

        g = pd.concat([season_panel(), pd.DataFrame([dict(game_id=1, year=2015, actual=12, margin=0.)])])
        test, _ = windows(g.sort_values("year"), "cfb")
        self.assertAlmostEqual(test.recent.iloc[0], sqrt((7**2+8**2+9**2+12**2)/4))

    def test_fails_on_gaps_duplicates_invalid_scales_and_open_years(self):
        from scripts.forecast_research.shape import windows

        g = season_panel()
        for bad in (g[g.year != 2013], g.assign(game_id=1), g.assign(year=g.year + 8),
                    g.assign(actual=0.), g.assign(margin=np.nan), g.assign(actual=np.inf)):
            with self.assertRaises(ValueError):
                windows(bad, "cfb")


class DistributionTests(unittest.TestCase):
    def test_both_controls_must_reproduce_the_reference_panel(self):
        from scripts.forecast_research.shape_study import check_controls

        def summary(wis, loss, brier):
            return dict(wis=[wis], scores=dict(loss=[loss], brier=[brier]))
        d = {"Fixed": summary(6.10889992, .532863355, .180022070),
             "RMSE scale": summary(6.08983474, .531912079, .179708087)}
        check_controls(d, "cfb")
        for k in d:
            with self.assertRaisesRegex(ValueError, "control"):
                check_controls(d | {k: summary(6., .532863355, .180022070)}, "cfb")

    def test_gaussian_probabilities_and_interval_endpoints(self):
        from scripts.forecast_research.shape import normal

        center = np.array([-2., -1., 0., 2.])
        result = normal(center, np.array([-1., -3., 1., 3.]), np.ones(4))
        np.testing.assert_allclose(result["p"], [.0227501319481792, .158655253931457, .5, .977249868051821],
                                   atol=1e-15, rtol=0)
        np.testing.assert_allclose(result["widths"][0]/2, [.67448975, 1.28155157, 1.64485363, 1.95996398])
        self.assertEqual(result["inside"][:, 1].tolist(), [True, False, True, False])
        flipped = normal(-center, np.array([1., 3., -1., -3.]), np.ones(4))
        np.testing.assert_allclose(result["p"] + flipped["p"], 1.)
        np.testing.assert_allclose(result["wis"], flipped["wis"])
        with self.assertRaisesRegex(ValueError, "scale"):
            normal(center, center, np.zeros(4))

    def test_odds_need_both_control_intervals_and_original_thresholds(self):
        from scripts.forecast_research.shape import odds_advance

        good = dict(mean=-.0005, wins=6, years=9, simultaneous=[-.001, -.0001])
        crossing = dict(good, simultaneous=[-.001, 0.])
        self.assertTrue(odds_advance(good, good, -.001))
        self.assertFalse(odds_advance(good, crossing, -.001))
        self.assertFalse(odds_advance(crossing, good, -.001))
        self.assertFalse(odds_advance(good, good, 0.))
        self.assertFalse(odds_advance(dict(good, mean=-.0004), good, -.001))
