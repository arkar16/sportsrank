"""Portable tests for the read-only, forward-season forecast study."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

import numpy as np
import pandas as pd

from scripts.forecast_research import calibration, metrics, panel
from web.render import _win_probability


class PanelTests(unittest.TestCase):
    def test_raw_score_check_refuses_a_reversed_line_or_omitted_game(self):
        from scripts.forecast_research.verify import check_games

        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE games (game_id, year, home_handicap, home_score, away_score)")
        db.executemany("INSERT INTO games VALUES (?, ?, ?, ?, ?)",
                       [(1, 2025, -200, 7, 3), (2, 2025, 550, 10, 14), (3, 2025, None, 0, 3),
                        (4, 2026, -400, 7, 0), (5, 2016, 150, 7, 0)])
        g = pd.DataFrame(dict(game_id=[2, 1], year=2025, margin=[-5.5, 2.], actual=[-4, 4],
                              win=[0, 1], p=panel.chances([-5.5, 2.], "cfb")))
        check_games(db, g, "cfb")
        for bad in (g.iloc[:1], g.assign(margin=-g.margin), g.assign(p=1-g.p)):
            with self.assertRaisesRegex(ValueError, "Independent"):
                check_games(db, bad, "cfb")

    def test_check_cloud_aggregate_detects_a_changed_band_with_equal_brier(self):
        from scripts.forecast_research.verify import check_cloud

        g = pd.DataFrame(dict(year=[2024, 2025, 2025], p=[.5, .2, .75], win=[1, 0, 1]))
        pilot = dict(sport="cfb", year=2025, games=2, brier=.05125, home_probability_bins={
            "20": dict(games=1, home_wins=0, expected_home_wins=.2),
            "70": dict(games=1, home_wins=1, expected_home_wins=.75),
        })
        check_cloud(g, "cfb", pilot)
        pilot["home_probability_bins"]["20"]["home_wins"] = 1
        with self.assertRaisesRegex(ValueError, "band"):
            check_cloud(g, "cfb", pilot)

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
        from scripts.forecast_research.verify import integrate_t

        for sport, sd in (("cfb", 15), ("cbb", 11)):
            margins = np.array([-5*sd, -sd, -0.01, 0, 0.01, sd, 5*sd])
            actual = panel.chances(margins, sport)
            expected = [_win_probability(m, sport_slug=sport) for m in margins]
            np.testing.assert_allclose(actual, expected, atol=1e-15, rtol=0)
            np.testing.assert_allclose(actual, integrate_t(margins, sd), atol=4e-15, rtol=0)
            np.testing.assert_allclose(actual + actual[::-1], 1.)
            self.assertEqual(actual[3], .5)


class MetricTests(unittest.TestCase):
    def test_exact_cluster_tail_uses_cluster_multiplicity_and_game_counts(self):
        # Draw two seasons with replacement. AA, AB, BA, BB have means
        # -1, 1/3, 1/3, 1. The middle two must count twice together.
        exact = metrics.ExactSeasons(np.array([1, 2, 2]))
        values = np.array([-1., 1., 1.])
        np.testing.assert_allclose(exact.quantiles(values, [.1, .3, .7, .9]), [-1, 1/3, 1/3, 1])
        with self.assertRaises(ValueError):
            exact.quantiles(values[:-1], [.5])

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

    def test_brier_decomposition_keeps_variation_inside_bands(self):
        y = np.array([0, 1, 0, 1])
        p = np.array([.10, .15, .85, .90 - .001])
        # First band predicts 1/8, second .8745. Both win half the time.
        result = metrics.decompose(y, p)
        self.assertAlmostEqual(result["reliability"], (.375**2 + .3745**2)/2)
        self.assertEqual(result["resolution"], 0)
        self.assertEqual(result["uncertainty"], .25)
        self.assertLess(result["within"], 0)
        self.assertAlmostEqual(result["uncertainty"] - result["resolution"]
                               + result["reliability"] + result["within"], ((y-p)**2).mean())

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


class ScorecardTests(unittest.TestCase):
    def test_check_does_not_replace_stale_evidence_or_authored_summary(self):
        from scripts.forecast_research.ledger import publish

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "ledger.md"
            path.write_text("# Findings\n\n<!-- computed -->\nold\n")
            with self.assertRaisesRegex(ValueError, "stale"):
                publish(path, "new", check=True)
            self.assertTrue(path.read_text().endswith("old\n"))
            publish(path, "new")
            publish(path, "new", check=True)
            self.assertEqual(path.read_text(), "# Findings\n\n<!-- computed -->\nnew\n")

    def test_locked_scorecard_keeps_equal_pairs_and_identifies_the_fit(self):
        from scripts.forecast_research import study

        # A season-independent synthetic signal. Copying baseline probabilities
        # must leave zero paired difference on all 50,000 season draws.
        frame = example_games().iloc[:40].copy()
        frame = pd.concat([frame.assign(year=y, game_id=frame.game_id + 100*y)
                           for y in range(2016, 2026)], ignore_index=True)
        frame = frame.assign(week=np.arange(len(frame)) % 15, neutral=0,
                             postseason=0, conference=0, home_conf="A", away_conf="B")
        scored, fits = calibration.walk(frame, "cfb")
        scored["Adaptive"] = scored.p
        result = study.compare(scored, "cfb")
        paired = result["models"]["Adaptive"]
        self.assertEqual(paired["loss"]["wins"], 0)
        self.assertEqual(paired["loss"]["mean"], 0.)
        np.testing.assert_array_equal(paired["exact"], [0., 0.])
        self.assertFalse(paired["advance"])
        self.assertEqual(paired["flattened"], 0)
        self.assertEqual(len(result["years"]), 9)
        identity = study.fit_digest(fits)
        fits[2025]["temperature"] += .0001
        self.assertNotEqual(study.fit_digest(fits), identity)

    def test_ledger_distinguishes_ordinary_and_simultaneous_decisions(self):
        from scripts.forecast_research import scorecard

        # Exercise the output on a synthetic fixture, including the no-change
        # decision in the presence of a negative ordinary interval.
        row = dict(mean=-.001, wins=7, years=9, season=[-.002, -.0001],
                   week=[-.002, -.0002], simultaneous=[-.003, .0001], loo=[-.002, -.0005])
        models = {"Regression": dict(loss=row, brier=row, advance=False,
                                     exact=[-.003, .0001], flattened=0)}
        table = scorecard.comparison(models)
        self.assertIn("7/9", table)
        self.assertIn("No", table)
        self.assertIn("+0.000100", table)

    def test_away_upset_is_an_excess_home_win_and_a_favorite_shortfall(self):
        from scripts.forecast_research.diagnostics import slice_scores

        game = pd.DataFrame(dict(year=[2017, 2018], week=[1, 1], win=[1, 0],
                                 p=[.3, .5], margin=[-7., 0.], actual=[7., -1.]))
        row = slice_scores(game, np.array([True, True]), metrics.Blocks(game, 100, 20))
        self.assertEqual(row["n"], 2)
        self.assertEqual(row["decided"], 1)
        self.assertAlmostEqual(row["gap"][0], .1)
        self.assertAlmostEqual(row["favorite_gap"][0], -.7)
        self.assertEqual(row["bias"][0], 6.5)

    def test_joint_diagnostics_repeat_independent_perfectly_calibrated_seasons(self):
        from scripts.forecast_research.diagnostics import probability_scores

        y = np.tile([1, 0, 0, 0, 1, 1, 1, 0], 9)
        p = np.tile(np.repeat([.25, .75], 4), 9)
        frame = pd.DataFrame(dict(year=np.repeat(np.arange(9), 8), week=0))
        scored = probability_scores(y, p, metrics.Blocks(frame, season_draws=100, week_draws=10))
        for key, value in dict(brier=.1875, auc=.75, slope=1., intercept=0., ece=0.).items():
            np.testing.assert_allclose(scored[key], [value]*3, atol=1e-10)

    def test_win_selection_is_distinct_from_grading_probabilities(self):
        from scripts.forecast_research.diagnostics import margin_scores

        # Pick'em contributes a four-point error. Favorite won the second
        # game and lost the third. The home side won twice.
        row = margin_scores(np.array([4., -3., 1.]), np.array([0., -1., -2.]))
        self.assertEqual((row["correct"], row["decided"]), (1, 2))
        self.assertEqual(row["mae"], 3)
        self.assertAlmostEqual(row["rmse"], np.sqrt(29/3))
        self.assertAlmostEqual(row["bias"], 5/3)

    def test_groups_distinguish_neutral_away_and_unknown_phase(self):
        from scripts.forecast_research.diagnostics import groups

        frame = pd.DataFrame(dict(year=[2020, 2021, 2022, 2023], week=[0, 5, 14, 20],
                                  margin=[-1., 1., 16.5, -20.], neutral=[0, 0, 1, 1],
                                  conference=[0, 1, -1, 0], postseason=[0, 0, 0, 1],
                                  prior=[0, 4, 12, 16]))
        masks = groups(frame, "cbb")
        self.assertEqual([np.flatnonzero(masks[k]).tolist() for k in
                          ("Road favorite", "Home favorite", "Neutral", "Large mismatch",
                           "Regular subset", "Phase uncertain", "Postseason flag", "Conference unknown")],
                         [[0], [1], [2, 3], [2, 3], [0, 1], [2], [3], [2]])


class ConversionTests(unittest.TestCase):
    def test_active_year_and_a_repeated_training_game_fail_closed(self):
        games = example_games()
        for bad in (games.assign(year=games.year + 8),
                    pd.concat([games.iloc[[0]], games], ignore_index=True)):
            with self.assertRaisesRegex(ValueError, "study period|duplicate"):
                calibration.walk(bad, "cfb")

    def test_empirical_midrank_uses_the_archived_hundredth(self):
        games = example_games()
        # One residual of exactly +0.10 among 40 games, all others larger
        # in absolute value. The two orientations split that tie equally.
        games.loc[3, "margin"] = .90
        games.loc[[40, 41], "margin"] = [.10, -.10]
        games["p"] = panel.chances(games.margin, "cfb")
        scored, _ = calibration.walk(games, "cfb")
        np.testing.assert_allclose(scored.Empirical[:2], [41/81, 40/81], atol=1e-15)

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
