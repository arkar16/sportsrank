"""Contracts for pregame state recovery and spread uncertainty on frozen CORS."""
from dataclasses import replace
from datetime import datetime, timedelta
import unittest

import numpy as np
import pandas as pd

from cfb import cors_v1 as football
from scripts import evaluate_cors_v12_challengers as prior
from tests.test_phase2_research import basketball_seasons, football_seasons


class StateTests(unittest.TestCase):
    def test_alignment_rejects_missing_duplicate_or_inexact_replays(self):
        from scripts.forecast_research.state_inputs import aligned

        g = pd.DataFrame(dict(margin=[1.03, -3.45]))
        states = {100: (1.03, 2.), 200: (-3.45, 4.), 300: (0., 9.)}
        np.testing.assert_array_equal(aligned(g, [100, 200], states, {300}), [2., 4.])
        for keys, omitted in [([100, 100], {200, 300}), ([200, 100], {300}),
                              ([100, 200], set()), ([100, 400], {300})]:
            with self.assertRaises(ValueError):
                aligned(g, keys, states, omitted)
        with self.assertRaises(ValueError):
            aligned(g, [100, 200], {**states, 200: (-3.46, 4.)}, {300})

    def test_tier_result_at_week_zero_does_not_invent_an_update(self):
        from scripts.forecast_research.rating_variance import basketball_states

        inputs = basketball_seasons()
        first = datetime.fromisoformat(inputs.seasons[0]["rankings"][0]["cutoff_utc"])
        # The frozen filter does not update at preseason. The archive has
        # one such supplemental observation, in the 1951 warm-up season.
        with_tier = replace(inputs, tiers={2023: [(first - timedelta(days=2), 1, 35, 1)]})
        self.assertEqual(basketball_states(with_tier), basketball_states(inputs))

    def test_covariance_cancels_shared_team_uncertainty(self):
        from scripts.forecast_research.rating_variance import gap

        self.assertEqual(gap(np.array([[10, 4], [4, 9]]), 0, 1), 11)
        with self.assertRaisesRegex(ValueError, "variance"):
            gap(np.ones((2, 2)), 0, 1)
        with self.assertRaisesRegex(ValueError, "variance"):
            gap(np.full((2, 2), np.nan), 0, 1)

    def test_football_week_one_precedes_innovation_and_later_result(self):
        from scripts.forecast_research.rating_variance import football_states

        a = football.CompletedGame(0, "A", "fbs", 19, "B", "fbs", 7, True)
        b = replace(a, week=1, home_score=30)
        season = football.SeasonInput(2024, (("A", "East"), ("B", "East")), (a, b))
        out = football_states([season])
        key = (2024, 1, "A", "B", True)
        self.assertEqual(out[2024, 0, "A", "B", True], (0., 288.))
        noise = 225 * (14 + 144 / (288 + 225)) / 15
        self.assertAlmostEqual(out[key][1], 288 * noise / (288 + noise))
        future = replace(season, completed_games=(a, replace(b, home_score=89)))
        self.assertEqual(out, football_states([future]))
        cold = replace(season, completed_games=(b,))
        self.assertAlmostEqual(football_states([cold])[key][1], 288.)

    def test_capped_and_raw_football_fits_share_one_pregame_state(self):
        from scripts.forecast_research.rating_variance import football_states

        seasons = football_seasons()
        before = football_states(seasons)
        self.assertEqual({k: m for k, (m, _) in before.items()},
                         prior.replay_football(seasons, prior.CONTROL, 2023).margins)
        self.assertEqual(len(before), 8)
        self.assertGreater(before[2023, 0, "A", "B", False][1], before[2024, 0, "A", "B", False][1])

    def test_basketball_uses_last_released_covariance_across_empty_and_delayed_weeks(self):
        from scripts.forecast_research.rating_variance import basketball_states

        inputs = basketball_seasons()
        before = basketball_states(inputs)
        self.assertEqual(before[202300][1], 200.)
        self.assertEqual(before[202301][1], 200.)
        self.assertEqual({k: m for k, (m, _) in before.items()},
                         prior.replay_basketball(inputs, prior.CONTROL, 2023).margins)
        current = inputs.seasons[-1]
        changed = [{**g, "actual_home_margin": 89} if g["game_id"] == 202403 else g
                   for g in current["forecasts"]]
        later = basketball_states(replace(inputs, seasons=[inputs.seasons[0], {**current, "forecasts": changed}]))
        for i in range(5):
            self.assertEqual(before[202400+i], later[202400+i])
        self.assertNotEqual(before[202405][1], later[202405][1])

    def test_neutral_basketball_posterior_matches_a_single_gaussian_update(self):
        from scripts.forecast_research.rating_variance import basketball_states

        inputs = basketball_seasons()
        season = inputs.seasons[0]
        first = dict(season["forecasts"][0], neutral_site=True, actual_home_margin=5)
        second = dict(season["forecasts"][2], home_team_id=1, away_team_id=2, neutral_site=True)
        result = basketball_states(replace(inputs, seasons=[dict(season, forecasts=[first, second])]))
        # A neutral zero-gap matchup carries only margin evidence in v1.1.0.
        prior_variance = 2*(100 + .55**2)
        noise = 11**2 * 12/14
        effective = noise * (14 + 25/(noise + prior_variance)) / 15
        expected = 1 / (1/prior_variance + 1/effective)
        self.assertAlmostEqual(result[second["game_id"]][1], expected)


class ScaleTests(unittest.TestCase):
    def test_environment_waits_for_release_and_resets_every_year(self):
        from scripts.forecast_research.dispersion import scoring_environment

        g = pd.DataFrame(dict(year=[2020]*4+[2021], week=[0, 0, 1, 2, 0],
                              release=[2, 1, 2, 3, 1], home=[1, 1, 1, 2, 1], away=[2, 3, 2, 1, 2],
                              home_score=[85, 80, 75, 75, 65], away_score=[75, 70, 65, 65, 55]))
        # Team 1 saw only the 150 total in week one. At week two
        # the 160 and 140 totals also enter both teams' histories.
        expected = [0., 0., 10/5/22, (30/7 + 20/6)/22, 0.]
        np.testing.assert_allclose(scoring_environment(g, "cbb"), expected)
        with self.assertRaisesRegex(ValueError, "release"):
            scoring_environment(g.assign(release=g.week), "cbb")

    def test_learned_variance_has_unpenalized_intercept_and_bounded_ratio(self):
        from scripts.forecast_research.dispersion import predict

        a = pd.DataFrame(dict(year=[2010, 2011], actual=[15., 30.], margin=[0., 0.],
                              variance=[225*.25, 225*.75], environment=[0., 0.]))
        new = a.assign(year=2017, actual=[500., -500.])
        sd, fits = predict(a, new, "cfb")
        slope = .75/(.125+25)
        np.testing.assert_allclose(fits["State"]["beta"], [2.5 - .5*slope, slope])
        np.testing.assert_allclose(sd["State"]**2 / 225, [2.5 - .25*slope, 2.5])
        np.testing.assert_array_equal(sd["State"], sd["Context"])
        np.testing.assert_allclose(sd["Add"]**2 / 225, [1.25, 1.75])
        np.testing.assert_allclose(sd["RMSE scale"], 15*np.sqrt(2.5))
        self.assertEqual(fits["State"]["upper"], 1)
        with self.assertRaisesRegex(ValueError, "earlier"):
            predict(new, a, "cfb")
        with self.assertRaisesRegex(ValueError, "variance"):
            predict(a, new.assign(variance=-2), "cfb")
        changed, _ = predict(a, new.assign(actual=1, margin=-new.margin), "cfb")
        for k in sd:
            np.testing.assert_array_equal(sd[k], changed[k])


class IntervalTests(unittest.TestCase):
    def test_report_preserves_the_pick_and_counts_interval_ties_as_covered(self):
        from scripts.forecast_research import intervals, uncertainty

        m = np.array([0., -3., 3., 0.])
        scale = np.full(len(m), 11.)
        q = intervals.quantiles("cbb")
        err = np.array([q[1]*11, -40., 40., -q[1]*11])
        r = uncertainty.grade("cbb", m, err, scale, q)
        self.assertEqual(r["p"][0], .5)
        np.testing.assert_array_equal(np.sign(r["p"] - .5), np.sign(m))
        np.testing.assert_array_equal(r["inside"][:, 1], [True, False, False, True])
        np.testing.assert_array_equal(r["below"][:, 1], [False, True, False, False])
        np.testing.assert_array_equal(r["above"][:, 1], [False, False, True, False])
        with self.assertRaisesRegex(ValueError, "scale"):
            uncertainty.grade("cbb", m, err, scale[:1], q)

    def test_t_central_ranges_use_variance_matched_quantiles_in_both_sports(self):
        from scripts.forecast_research import intervals, verify

        for sport, sd in (("cfb", 15.), ("cbb", 11.)):
            widths = intervals.quantiles(sport)
            self.assertTrue(np.all(np.diff(widths) > 0))
            np.testing.assert_allclose(verify.integrate_t(widths * sd, sd),
                                       [.75, .90, .95, .975], atol=4e-15, rtol=0)

    def test_weighted_score_equals_quantile_loss_and_is_symmetric(self):
        from scripts.forecast_research import intervals

        residual = np.array([-13., -1., 0., 3., 13.])
        half = np.tile([1., 3., 4., 5.], (len(residual), 1))
        pairs = [(0., .5), (-1., .25), (1., .75), (-3., .1), (3., .9),
                 (-4., .05), (4., .95), (-5., .025), (5., .975)]
        expected = [2*np.mean([(r - q) * (tau - int(r < q)) for q, tau in pairs]) for r in residual]
        np.testing.assert_allclose(intervals.wis(residual, half), expected)
        np.testing.assert_allclose(intervals.wis(-residual, half), expected)
        for bad in (half[::-1, ::-1], half[:-1], half*0., half*np.nan):
            with self.assertRaisesRegex(ValueError, "interval"):
                intervals.wis(residual, bad)

    def test_interval_screen_requires_both_controls_and_coverage(self):
        from scripts.forecast_research.intervals import advances

        fixed = dict(mean=-.010, wins=6, years=9, simultaneous=[-.014, -.002])
        nested = dict(simultaneous=[-.01,-.001])
        coverage = {80: .82, 90: .89}
        self.assertTrue(advances(fixed, nested, coverage, coverage))
        self.assertFalse(advances(fixed, nested, {80: .83, 90: .9}, coverage))
        self.assertFalse(advances(fixed, dict(simultaneous=[-.02, 0]), coverage, coverage))
        for failure in (dict(mean=-.0099), dict(wins=5), dict(simultaneous=[-.03, .001])):
            self.assertFalse(advances(fixed | failure, nested, coverage, coverage))
