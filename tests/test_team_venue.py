"""Behavior of the offline team venue experiments in #326."""
import unittest

import numpy as np
import pandas as pd


def fixtures():
    # A hosting B, C hosting A, and B hosting D. Residuals are +8, +4, 0.
    rows = [
        (2017, 0, 2, 1, 2, 0, 10, 2),
        (2017, 0, 1, 3, 1, 0, 8, 4),
        (2017, 0, 1, 2, 4, 0, -2, -2),
        (2017, 1, 3, 2, 1, 0, 1, 1),
        (2017, 1, 2, 1, 2, 1, 99, 1),
        (2017, 2, 3, 1, 4, 0, 1, 1),
        (2017, 2, 3, 4, 1, 0, 1, 1),
        (2017, 2, 3, 2, 1, 0, 1, 1),
        (2018, 0, 1, 1, 4, 0, 1, 1),
        (2018, 0, 1, 1, 2, 1, 1, 1.23),
    ]
    g = pd.DataFrame(rows, columns="year week release home away neutral actual margin".split())
    return g.assign(game_id=np.arange(len(g)))


class VenueTests(unittest.TestCase):
    def test_residual_orientation_shrinkage_and_delayed_reverse_fixture(self):
        from scripts.forecast_research.team_venue import walk

        g = walk(fixtures(), "cfb")
        # The 8-point miss is unavailable at week 1. No team yet has both sides.
        self.assertAlmostEqual(g.league[3], 4 / (225 + 2))
        self.assertFalse(g.reverse[3])
        self.assertEqual(g.host[3], 0)
        # By week 2 A and B have raw signals +6 and +4, each at support 1.
        self.assertAlmostEqual(g.league[5], 12 / (225 + 3))
        self.assertAlmostEqual(g.host[5], 1 / 41)
        self.assertEqual(g.host[6], 0)
        self.assertAlmostEqual(g.host[7], -1 / 41)
        self.assertAlmostEqual(g.visitor[6], 1 / 41)
        self.assertTrue(g.reverse[7])
        self.assertFalse(g.reverse[8])
        self.assertEqual(g.loc[5, "Season host"], 1.05)
        self.assertEqual(g.loc[5, "Live host"], 1.08)
        self.assertEqual(g.loc[6, "Both teams"], 1.08)
        self.assertEqual(g.loc[7, "Both teams"], 1.05)

    def test_decay_weighted_centering_and_closed_year_buffer(self):
        from scripts.forecast_research.team_venue import walk

        games = fixtures()
        games.loc[7, "release"] = 4
        g = walk(games, "cbb")
        # A has home 8/2 and road -4/4, B has 0/3 and -8/1, D has zero on both sides.
        self.assertAlmostEqual(g.league[8], (12 * .5) / (121 + 7 * .5))
        a = .5 * (8/2 + 4/4) * 1.7 / (40 + 1.7)
        b = 4 * .85 / (40 + .85)
        self.assertAlmostEqual(g.host_n[8], 1.7)
        self.assertAlmostEqual(g.host[8], a - (2*a + b)/4)
        self.assertEqual(g.preseason[8], g.host[8])
        self.assertEqual(g.loc[8, "Season host"], g.loc[8, "Live host"])

    def test_cutoffs_neutrals_and_frozen_season_host(self):
        from scripts.forecast_research.team_venue import MODELS, walk

        games = fixtures()
        baseline = walk(games, "cbb")
        games.loc[4, "actual"] = -50
        games["home_courts"] = 1234
        games["gap"] = games.actual
        games["postseason"] = 1
        changed = walk(games, "cbb")
        cols = list(MODELS)
        pd.testing.assert_frame_equal(baseline[cols], changed[cols])
        for name in cols:
            np.testing.assert_array_equal(changed.loc[[4, 9], name], [1, 1.23])
        games.loc[0, "actual"] = -60
        moved = walk(games, "cbb")
        pd.testing.assert_frame_equal(moved.loc[:4, cols], baseline.loc[:4, cols])
        self.assertNotEqual(moved.host[5], baseline.host[5])
        self.assertEqual(moved.preseason[5], 0)
        self.assertNotEqual(moved.preseason[8], baseline.preseason[8])

    def test_independent_recalculation_rejects_missing_and_changed_lines(self):
        from scripts.forecast_research.team_venue import walk
        from scripts.forecast_research.team_venue_audit import check

        games = fixtures()
        g = walk(games, "cbb")
        self.assertEqual(check(games, g, "cbb"), len(g) * 4)
        for error in (g.iloc[:-1], g.assign(host=g.host + .0001), g.assign(reverse=~g.reverse),
                      g.assign(**{"Both teams": g["Live host"]})):
            with self.assertRaises(ValueError):
                check(games, error, "cbb")

    def test_no_venue_correction_preserves_original_precision_at_neutral_sites(self):
        from scripts.forecast_research.team_venue import MODELS, walk

        g = walk(fixtures().assign(neutral=1, margin=-1.125), "cfb")
        for name in MODELS:
            np.testing.assert_array_equal(g[name], g.margin)
        self.assertFalse(g.reverse.any())

    def test_cap_applies_to_sum_and_pregame_state_is_independent_of_row_order(self):
        from scripts.forecast_research.team_venue import MODELS, walk

        for sign in (-1, 1):
            games = fixtures()
            games.loc[0, "actual"] = 1000 * sign
            g = walk(games, "cfb")
            other = walk(games.sample(frac=1, random_state=1), "cfb")
            pd.testing.assert_frame_equal(g, other)
            self.assertEqual(g.loc[5, "Live host"], 1 + 3 * sign)
            for model in MODELS:
                self.assertLessEqual(abs(g[model] - games.margin).max(), 3 + 1e-12)

    def test_fail_closed_on_invalid_games(self):
        from scripts.forecast_research.team_venue import walk

        games = fixtures()
        for bad in (games.assign(game_id=1), games.assign(home=games.away), games.assign(home=np.nan),
                    games.assign(actual=np.nan), games.assign(margin=np.inf), games.assign(release=games.week),
                    games.assign(neutral=2), games.assign(year=2026), games.assign(week=np.nan)):
            with self.assertRaises(ValueError):
                walk(bad, "cfb")


class EvaluationTests(unittest.TestCase):
    def test_hindsight_ceiling_is_only_the_projectable_error(self):
        from scripts.forecast_research.team_venue import MODELS
        from scripts.forecast_research.team_venue_checks import ceiling

        # All changes span only the first coordinate. The other miss is irreducible.
        g = pd.DataFrame({"margin": [1., 1.], "actual": [4., 5.]})
        for i, name in enumerate(MODELS):
            g[name] = [1. + i, 1.]
        result = ceiling(g)
        self.assertAlmostEqual(result["gain"], (5 - 4) / np.sqrt(2))
        self.assertAlmostEqual(result["models"]["Live host"]["cost"], 2.)
        self.assertAlmostEqual(result["models"]["Live host"]["alignment"], 6.)
        g["Both teams"] = g.actual
        self.assertAlmostEqual(ceiling(g)["gain"], 5 / np.sqrt(2), places=6)

    def test_common_picks_and_neutral_orientation(self):
        from scripts.forecast_research.metrics import Blocks
        from scripts.forecast_research.team_venue_checks import picks, roles

        g = pd.DataFrame(dict(year=np.repeat([2017, 2018], 4), week=[0, 0, 1, 1]*2, neutral=[0, 0, 1, 1]*2,
                              margin=[-1, 1, 0, 1]*2, actual=[1, -1, 1, 2]*2,
                              host=[2, -2, 1, -1]*2, visitor=[2, -2, 1, -1]*2,
                              host_n=1., visitor_n=1.))
        g["New"] = [1, 0, 1, 1]*2
        result = picks(g, "New", Blocks(g))
        self.assertEqual((result["common"], result["net"], result["mean"]), (4, 2, .5))
        self.assertEqual(result["years"], {2017: 1, 2018: 1})
        np.testing.assert_allclose(result["interval"], [.5, .5])
        np.testing.assert_allclose(result["week"], [0., 1.])
        data = roles(g)
        self.assertAlmostEqual(data["Home"]["mean"], 1.)
        self.assertAlmostEqual(data["Road"]["mean"], -1.)
        self.assertAlmostEqual(data["Neutral"]["mean"], 0.)
        self.assertEqual(data["Neutral"]["n"], 8)

    def test_persistence_requires_both_venues_in_each_adjacent_year(self):
        from scripts.forecast_research.team_venue_study import repeatability

        # Each of the three supported teams plays a home and road game.
        # The other two teams have only one role. Neutral observations do not count.
        games = []
        for year in (2014, 2016, 2017, 2018, 2019, 2020):
            for team in (1, 2, 3):
                for h, a in ((team, 4), (5, team)):
                    games.append((year, h, a, 0, (year - 2010)*team, 0))
            games.append((year, 4, 5, 1, 1000, 0))
        frame = pd.DataFrame(games, columns="year home away neutral actual margin".split())
        result = repeatability(frame)
        self.assertEqual(result["n"], 12)
        self.assertAlmostEqual(result["centered"], 1, places=2)
        self.assertTrue(all(np.isclose(c, 1) for c in result["by_year"].values()))
        self.assertLess(result["interval"][0], result["centered"])

    def test_exact_interval_takes_two_roots_after_weighting_games(self):
        from itertools import product
        from scripts.forecast_research.metrics import ExactSeasons
        from scripts.forecast_research.team_venue_study import exact_interval

        year = np.array([2017, 2018, 2018, 2019, 2019, 2019])
        actual = np.arange(1., 7.)
        m = np.array([1., 3., 1., 0., 3., 7.])
        old = np.array([2., 2., 3., 3., 1., 6.])
        draws = []
        for years in product(range(2017, 2020), repeat=3):
            indices = np.concatenate([np.flatnonzero(year == y) for y in years])
            new = np.sqrt(np.mean((m[indices] - actual[indices])**2))
            draws.append(new - np.sqrt(np.mean((old[indices] - actual[indices])**2)))
        for family in (1, 18):
            tails = [.025 / family, 1 - .025 / family]
            np.testing.assert_allclose(exact_interval(ExactSeasons(year), actual, m, old, family),
                                       np.quantile(draws, tails, method="inverted_cdf"))

    def test_screen_checks_both_controls_and_the_specific_extra_term(self):
        from scripts.forecast_research.team_venue_study import CONTROLS, FAMILY, advances

        self.assertEqual(FAMILY, 18)
        self.assertEqual(CONTROLS["Live host"], ("Archived", "League", "Season host"))
        self.assertEqual(CONTROLS["Both teams"], ("Archived", "League", "Live host"))
        good = dict(mean=-.02, simultaneous=[-.04, -.01], exact=[-.04, -.01], wins=6, years=9)
        comparisons = dict.fromkeys(CONTROLS["Live host"], good)
        self.assertTrue(advances(comparisons, 0, 0))
        self.assertFalse(advances(comparisons, 1e-6, 0))
        self.assertFalse(advances(comparisons, 0, 1e-6))
        for key in comparisons:
            for field in ("exact", "simultaneous"):
                problem = {**comparisons, key: {**good, field: [-.01, 0]}}
                self.assertFalse(advances(problem, 0, 0))
        for altered in (dict(wins=5), dict(mean=-.01999)):
            self.assertFalse(advances({**comparisons, "Archived": {**good, **altered}}, 0, 0))
