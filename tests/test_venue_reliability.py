"""Overlap and partial pooling for favorite calibration by site."""
import unittest

import numpy as np
import pandas as pd

from scripts.forecast_research import metrics


class OverlapTests(unittest.TestCase):
    def test_band_endpoints(self):
        from scripts.forecast_research.venue import bands

        a = np.array([.5, np.nextafter(.55, 0.), .55, .7, .75, .8, .95, 1.])
        np.testing.assert_array_equal(bands(a), [0, 0, 1, 4, 5, 6, 9, 9])
        with self.assertRaisesRegex(ValueError, "favorite"):
            bands(np.array([.49, .9]))

    def test_common_season_and_probability_support_uses_whole_groups(self):
        from scripts.forecast_research.venue import overlap

        g = pd.DataFrame(dict(year=[2019]*4+[2020]*5, week=1))
        blocks = metrics.Blocks(g, 200, 30)
        p = np.array([.60, .62, .61, .80, .60, .60, .60, .60, .80])
        won = np.array([1, 0, 1, 1, 1, 1, 0, 1, 0])
        a = np.array([1, 1, 0, 1, 1, 1, 0, 0, 0], bool)
        r = overlap(p, won, a, ~a, blocks)
        # At .60 to .65 both 2019 rows on the left contribute. The
        # .80 rows have opposite sides but cannot match across years.
        self.assertEqual(r["total"], [5, 4])
        self.assertEqual(r["supported"], [4, 3])
        self.assertEqual((r["years"], r["cells"], r["weight"]), (2, 2, 3))
        self.assertAlmostEqual(r["raw"], (won-p)[a].mean() - (won-p)[~a].mean())
        self.assertAlmostEqual(r["matched"][0], (-.5+2*.5)/3)
        np.testing.assert_allclose(r["matched"][1:], [-.5, .5])
        with self.assertRaisesRegex(ValueError, "overlap"):
            overlap(p, won, a, a, blocks)
        with self.assertRaisesRegex(ValueError, "support"):
            overlap(p, won, a & (p >= .8), ~a, blocks)

    def test_only_decided_favorites_and_boolean_membership_enter_a_contrast(self):
        from scripts.forecast_research.venue import overlap

        g = pd.DataFrame(dict(year=[2017, 2017, 2018, 2018, 2018], week=1))
        blocks = metrics.Blocks(g, 200, 30)
        p, won = np.array([.55]*4+[.5]), np.array([1, 0, 0, 1, 0])
        a = np.array([1, 0, 1, 0, 0], bool)
        b = np.array([0, 1, 0, 1, 0], bool)
        self.assertAlmostEqual(overlap(p, won, a, b, blocks)["matched"][0], 0.)
        with self.assertRaisesRegex(ValueError, "overlap"):
            overlap(p, won, a, ~a, blocks)
        with self.assertRaisesRegex(ValueError, "overlap"):
            overlap(p, won, a.astype(int), b, blocks)


class VenueTests(unittest.TestCase):
    def test_duplicate_games_or_missing_years_cannot_supply_a_forecast(self):
        from scripts.forecast_research.venue import predict, walk

        g = pd.DataFrame(dict(year=[2016, 2016, 2017], p=[.65, .4, .6], win=[1, 1, 0],
                              neutral=0, game_id=[1, 2, 2]))
        with self.assertRaisesRegex(ValueError, "cohort"):
            walk(g, "cfb")
        with self.assertRaisesRegex(ValueError, "earlier"):
            predict(g.iloc[:2].assign(year=[2016, np.nan]), g.iloc[2:])

    def test_venue_is_from_favorite_orientation_and_neutral_is_symmetric(self):
        from scripts.forecast_research.venue import predict, sites

        rng = np.random.default_rng(315)
        g = pd.DataFrame(dict(year=2016, neutral=np.tile([0, 0, 1], 30),
                              p=np.tile([.75, .25, .75], 30), win=rng.binomial(1, .6, 90)))
        target = pd.DataFrame(dict(year=2017, p=[.7, .3, .7, .3, .5], neutral=[0, 0, 1, 1, 0]))
        np.testing.assert_array_equal(sites(target), [0, 1, 2, 2, 0])
        values, fit = predict(g, target)
        self.assertAlmostEqual(values["Pooled"][2] + values["Pooled"][3], 1.)
        for p in values.values():
            np.testing.assert_array_equal(np.sign(p-.5), np.sign(target.p-.5))
            self.assertEqual(p[-1], .5)
        self.assertAlmostEqual(np.mean(fit["slopes"]), fit["common"])
        later, _ = predict(g, target.assign(win=1, postseason=1, rank=5))
        np.testing.assert_array_equal(later["Pooled"], values["Pooled"])
        with self.assertRaisesRegex(ValueError, "earlier"):
            predict(g, target.assign(year=2016))
        with self.assertRaisesRegex(ValueError, "venue"):
            sites(target.assign(neutral=-1))

    def test_equal_site_calibration_recovers_unpenalized_shared_temperature(self):
        from scripts.forecast_research.venue import predict

        # Each group wins 3 in 4 with nominal 2 in 3 confidence.
        train = pd.DataFrame(dict(year=2010, neutral=[0]*8+[1]*4,
                                  p=[2/3]*4+[1/3]*4+[2/3]*4,
                                  win=[1,1,1,0, 0,0,0,1, 1,1,1,0]))
        result, fit = predict(train, train.assign(year=2017))
        np.testing.assert_allclose(fit["slopes"], np.log(3)/np.log(2))
        np.testing.assert_allclose(result["Pooled"], [.75]*4+[.25]*4+[.75]*4)
        np.testing.assert_allclose(result["Pooled"], result["Temperature"])
        # A site with no training data borrows the common effect wholly.
        _, borrowed = predict(train.iloc[:8], train.assign(year=2017))
        self.assertAlmostEqual(borrowed["slopes"][2], borrowed["common"])
