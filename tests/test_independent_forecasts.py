"""Hand-solvable replay and leakage checks for the independent benchmarks (#315)."""
import math
import unittest

import numpy as np
import pandas as pd


def games(rows):
    columns = ["year", "week", "release", "home", "away", "neutral", "actual"]
    g = pd.DataFrame(rows, columns=columns)
    return g.assign(game_id=np.arange(len(g)) + 1)


class ReplayTests(unittest.TestCase):
    def test_solver_roundoff_at_an_exact_half_cent_does_not_flip_the_tie(self):
        from scripts.forecast_research.independent import rounded

        # Two mathematically equivalent ridge solves can straddle 6.875 by
        # a floating-point unit. Keep the registered half-away rule.
        for sign in (-1, 1):
            self.assertEqual(rounded(sign * np.nextafter(6.875, 0.)), sign * 6.88)
            self.assertEqual(rounded(sign * 6.874999), sign * 6.87)

    def test_replay_rejects_active_duplicate_unreleased_or_invalid_finals(self):
        from scripts.forecast_research.independent import replay

        g = games([(2025, 0, 1, 1, 2, 0, 4), (2025, 1, 2, 3, 2, 1, 3)])
        for bad in (g.assign(year=2026), g.assign(game_id=1), g.assign(release=g.week),
                    g.assign(actual=np.nan), g.assign(actual=0), g.assign(neutral=-1),
                    g.assign(home=g.away), g.assign(away=np.nan)):
            with self.assertRaisesRegex(ValueError, "replay"):
                replay(bad, "cfb")

    def test_forecasts_ignore_future_teams_input_order_and_all_cors_fields(self):
        from scripts.forecast_research.independent import replay

        g = games([(2021, 0, 1, 1, 2, 0, 9), (2021, 0, 1, 2, 3, 1, -10),
                   (2021, 1, 2, 1, 3, 0, 7), (2021, 2, 3, 2, 4, 0, -17)])
        base = replay(g, "cfb")
        future = replay(g.iloc[:-1], "cfb")
        pd.testing.assert_frame_equal(future, base.iloc[:-1])
        changed = replay(g.assign(gap=1e9, p=0., margin=g.actual, conference=999,
                                  postseason=1, rank=1).iloc[::-1], "cfb")
        pd.testing.assert_frame_equal(base, changed.iloc[::-1].reset_index(drop=True))

    def test_home_effect_is_subtracted_from_ridge_and_used_with_logistic_elo(self):
        from scripts.forecast_research.independent import replay

        g = games([(2018, 0, 1, 1, 2, 0, 3), (2018, 1, 2, 1, 2, 1, -7)])
        result = replay(g, "cfb")
        q = 1 / (1 + math.exp(-3 * math.pi / (15*math.sqrt(3))))
        np.testing.assert_array_equal(result.Elo, [3., round(6 * (1 - q), 2)])
        np.testing.assert_array_equal(result.Ridge, [3., 0.])

    def test_final_delayed_result_enters_priors_and_absent_teams_start_cold(self):
        from scripts.forecast_research.independent import replay

        g = games([(2016, 3, 5, 1, 2, 1, 12), (2017, 0, 1, 1, 2, 1, 7),
                   (2018, 0, 1, 3, 4, 1, -8), (2019, 0, 1, 2, 5, 1, 4)])
        result = replay(g, "cbb")
        np.testing.assert_array_equal(result.Elo, [0, 1.54, 0, 0])
        np.testing.assert_array_equal(result.Ridge, [0, 3.2, 0, 0])

    def test_delayed_elo_update_uses_the_frozen_game_probability(self):
        from scripts.forecast_research.independent import replay

        g = games([(2020, 0, 2, 1, 2, 1, 7), (2020, 0, 1, 1, 3, 1, 7),
                   (2020, 1, 3, 2, 1, 1, 3), (2020, 2, 3, 1, 2, 1, 2)])
        result = replay(g, "cbb")
        # Each Week 0 game expected 50%. The delayed game's surprise must
        # still give team 1 another 1.10, despite winning the other game.
        np.testing.assert_array_equal(result.Elo, [0., 0., -1.1, 3.3])
        self.assertEqual(result.Ridge.iloc[-1], 3.)
        g.loc[0, "actual"] = -7
        changed = replay(g, "cbb")
        pd.testing.assert_frame_equal(result.iloc[:3], changed.iloc[:3])
        self.assertEqual(changed.Elo.iloc[-1], -1.1)
        self.assertNotEqual(changed.Ridge.iloc[-1], 3.)

    def test_one_observation_and_venue_are_hand_solvable(self):
        from scripts.forecast_research.independent import replay

        g = games([(2016, 0, 1, 1, 2, 1, 12), (2016, 1, 2, 1, 2, 0, 9),
                   (2016, 1, 2, 2, 1, 1, -2)])
        result = replay(g, "cfb")
        # First result gives +1.5 and -1.5 Elo. In Ridge each rating gets
        # 12 / (4 + 2) = 2. Both next lines use just that one result.
        np.testing.assert_array_equal(result.Elo, [0., 6., -3.])
        np.testing.assert_array_equal(result.Ridge, [0., 7., -4.])
        np.testing.assert_array_equal(result.Ridge_gap, [0., 4., -4.])
        self.assertEqual(result.game_id.tolist(), [1, 2, 3])


class BlendTests(unittest.TestCase):
    def test_reversing_a_score_only_changes_released_lines_and_future_fits(self):
        from scripts.forecast_research import benchmark, independent

        g = games([(year, 3, 4, 1, 2, 0, 7) for year in range(2010, 2025)]
                  + [(2024, 3, 4, 3, 4, 1, 7), (2024, 4, 5, 1, 2, 0, 3)])
        g = g.assign(margin=1.)
        lines = independent.replay(g, "cfb")
        v, weights = independent.blend(g, lines)
        self.assertEqual(benchmark.intervention(g, "cfb", lines, v, weights),
                         dict(pre_release=16, Elo=1, Ridge=1))
        with self.assertRaisesRegex(ValueError, "boundary"):
            benchmark.intervention(g, "cfb", lines.assign(Elo=0.), v, weights)

    def test_disagreement_requires_two_picks_and_includes_exact_gap_boundary(self):
        from scripts.forecast_research.benchmark import disagreement

        g = pd.DataFrame(dict(margin=[4., 4., 0., 1., .53], Ridge=[-3.5, 5., 8., 0., 8.03]))
        masks = disagreement(g, "cfb")
        self.assertEqual(np.flatnonzero(masks["Opposite picks"]).tolist(), [0])
        self.assertEqual(np.flatnonzero(masks["Same pick"]).tolist(), [1, 4])
        self.assertEqual(np.flatnonzero(masks["Far apart"]).tolist(), [0, 2, 4])
        self.assertEqual(np.flatnonzero(masks["Closer lines"]).tolist(), [1, 3])

    def test_weight_excludes_warmup_and_target_outcomes(self):
        from scripts.forecast_research.independent import blend

        g = pd.DataFrame(dict(game_id=[1, 2, 3, 4], year=[2009, 2010, 2017, 2018],
                              margin=[0, 0, -2, 0], actual=[100, 2, 12, 7]))
        independent = pd.DataFrame(dict(game_id=[1, 2, 3, 4], Ridge=[100., 4., 4., 3.]))
        output, weights = blend(g, independent)
        self.assertEqual(weights[2017], .5)
        self.assertEqual(weights[2018], 1.)
        np.testing.assert_array_equal(output.Blend, [1., 3.])
        g.loc[2, "actual"] = -12
        changed, updated = blend(g, independent)
        self.assertEqual(updated[2017], .5)
        self.assertEqual(updated[2018], 0.)
        np.testing.assert_array_equal(changed.Blend, [1., 0.])
        with self.assertRaisesRegex(ValueError, "pair"):
            blend(g, independent.iloc[::-1])
        _, equal = blend(g, independent.assign(Ridge=g.margin))
        self.assertEqual(set(equal.values()), {0.})
