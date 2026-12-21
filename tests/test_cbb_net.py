"""Offline mathematical contracts for the independent NET estimate."""

from dataclasses import replace
from math import exp
import random
import unittest
from unittest.mock import patch

import numpy as np

from cbb.net import InsufficientCoverage, NetGameInput, _efficiency, _newton, _ranks, _wab, estimate_net, game_wab_credit, possessions


GAME = NetGameInput(1, 1, 2, 88, 67, True, 63, 8, 12, 20, 60, 14, 9, 10)


class EstimatorTests(unittest.TestCase):
    def test_wab_ridge_has_two_targets_unpenalized_intercept_and_no_site(self):
        rows = [(0, 1, 1, 20, 120, 100), (0, 2, 0, -10, 80, 90), (0, 1, 1, 5, 110, 105)]
        # Independently solve augmented least squares with a constant and six
        # unit penalty rows. Team 0 plays three times and is never away.
        indicators = np.eye(3)
        design, targets = [], []
        for home, away, _, _, h, a in rows:
            design.extend([[1, *indicators[home], *indicators[away]], [1, *indicators[away], *indicators[home]]])
            targets.extend([[h, a], [a, h]])
        penalty = np.eye(7)[1:]
        coef = np.linalg.lstsq(np.vstack([design, penalty]), np.vstack([targets, np.zeros((6, 2))]), rcond=None)[0]
        _, _, fitted = _efficiency(3, rows)
        np.testing.assert_allclose(fitted, coef[0] + coef[1:4], atol=1e-12, rtol=0)

    def test_wab_uses_55th_strength_and_net_order_including_shared_ranks(self):
        # Strength increases with team ID. Two teams share NET No. 1, while
        # team 55 receives No. 55's strength (101/100), not the weakest pair.
        pairs = np.array([(100 + i, 100) for i in range(56)])
        ranks = np.arange(1, 57)
        ranks[1], ranks[54], ranks[55] = 1, 56, 55
        totals, bubble, off, defense = _wab(pairs, ranks, [(0, 55, 0, True), (1, 55, 0, False)])
        self.assertEqual((off[0], off[1], off[55], defense[55]), (155, 155, 101, 100))
        self.assertAlmostEqual(bubble, 101**11.5 / (101**11.5 + 100**11.5))
        self.assertAlmostEqual(totals[0], .5)
        self.assertAlmostEqual(totals[1], -.5)
        # On a neutral court the Log5 odds are the ratio of Pythagorean odds.
        odds = (155 / 101) ** 11.5
        self.assertAlmostEqual(totals[55], 2 * odds / (1 + odds) - 1)

    def test_wab_site_factors_clamped_bubble_and_loss_debit(self):
        pairs, ranks = np.array([[110, 90], [95, 105]]), np.array([2, 1])
        bubble = 95 ** 11.5 / (95 ** 11.5 + 105 ** 11.5)

        def credit(off, defense, factor, other):
            odds = (off * other / (defense * factor)) ** 11.5
            return odds / (odds + bubble * factor / (1 - bubble * factor))

        home = credit(110, 90, 1.013, .987)
        away = credit(95, 105, .987, 1.013)
        for won in (True, False):
            result, *_ = _wab(pairs, ranks, [(0, 1, 1, won)])
            np.testing.assert_allclose(result, [home - (not won), away - won], atol=1e-12, rtol=0)
        neutral, *_ = _wab(pairs, ranks, [(0, 1, 0, True)])
        np.testing.assert_allclose(neutral, [credit(110, 90, 1, 1), -.5])
        self.assertLess(home, neutral[0])
        self.assertGreater(away, .5)
        extreme, *_ = _wab(np.array([[0, -1], [1e9, 0]]), ranks, [(0, 1, 1, True)])
        self.assertTrue(np.isfinite(extreme).all())

    def test_per_game_log5_credits_recover_the_fitted_totals(self):
        games = [GAME, replace(GAME, game_id=2, home_score=60, neutral_site=False),
                 replace(GAME, game_id=3, home_team_id=3, neutral_site=False)]
        fit = estimate_net(games)
        totals = dict.fromkeys(fit.ratings, 0.)
        for game in games:
            home, away = game.home_team_id, game.away_team_id
            site = 0 if game.neutral_site else 1
            for team, opp, where in ((home, away, site), (away, home, -site)):
                opponent = fit.ratings[opp]
                args = fit.bubble_pythag, opponent.net_off_eff, opponent.net_def_eff, where
                self.assertAlmostEqual(game_wab_credit(*args, True) - game_wab_credit(*args, False), 1.)
                won = (game.home_score > game.away_score) == (team == home)
                totals[team] += game_wab_credit(*args, won)
        for team, total in totals.items():
            self.assertAlmostEqual(total, fit.ratings[team].wab, places=12)
        with self.assertRaises(ValueError):
            game_wab_credit(.5, 100., 100., 2, True)

    def test_mirrored_ridge_with_separate_possessions(self):
        self.assertEqual(possessions(63, 8, 12, 20), 76.5)
        margin = 100 * (88 / 76.5 - 67 / 59.75)
        result = estimate_net([GAME])
        # Two opposite centered rows. Team and opponent each absorb one
        # third of the margin, leaving a third in the residual at alpha=1.
        self.assertAlmostEqual(result.ratings[1].efficiency, margin / 3)
        self.assertAlmostEqual(result.ratings[2].efficiency, -margin / 3)
        self.assertEqual((result.hca_eff, result.hca_val), (0., 0.))
        result = estimate_net([replace(GAME, neutral_site=False)])
        self.assertAlmostEqual(result.hca_eff, 2 * margin / 5)
        self.assertAlmostEqual(result.ratings[1].efficiency, margin / 5)
        self.assertGreater(result.hca_val, 0)

    def test_weighted_logistic_score_equations_and_blend(self):
        games = [replace(GAME, game_id=i) for i in range(7)]
        result = estimate_net(games)
        winner, loser = result.ordered
        v = winner.value
        self.assertAlmostEqual(loser.value, -v)
        # Symmetry puts the fictional team at zero. Real games have two
        # perspectives and the fictional win and loss each carry weight 7/30.
        gradient = -14 / (1 + exp(2 * v)) + 7 / 30 * (2 / (1 + exp(-v)) - 1) + v / 10
        self.assertLess(abs(gradient), 1e-10)
        self.assertAlmostEqual(winner.combined_score, .3 * winner.efficiency + .7 * v)

    def test_ties_and_permutations(self):
        np.testing.assert_array_equal(_ranks(np.array([3., 2., 2., 1.])), [1, 2, 2, 4])
        games = [replace(GAME, game_id=i, home_team_id=i, away_team_id=i % 3 + 1) for i in range(1, 4)]
        result = estimate_net(games)
        self.assertEqual([(r.rank, r.efficiency_rank, r.value_rank) for r in result.ordered], [(1, 1, 1)] * 3)
        self.assertEqual([r.wab_rank for r in result.ordered], [1, 1, 1])
        np.testing.assert_allclose([r.wab for r in result.ordered], 0., atol=1e-12)
        self.assertEqual(result, estimate_net(reversed(games)))

    def test_sparse_boxes_keep_all_results_for_value(self):
        games = [replace(GAME, game_id=i) for i in range(19)]
        missing = NetGameInput(20, 1, 2, 45, 65, True)
        fit = estimate_net(games + [missing])
        self.assertEqual((fit.box_score_games, fit.games_counted, fit.missing_box_score_games), (19, 20, 1))
        self.assertEqual((fit.ratings[1].games_played, fit.ratings[1].box_score_games), (20, 19))
        self.assertLess(fit.ratings[1].value, estimate_net(games).ratings[1].value)
        # Neutral against the weaker of two teams, each win is worth half a
        # win. The boxless loss counts too, without changing the strength fit.
        self.assertAlmostEqual(fit.ratings[1].wab, 19 * .5 - .5)
        self.assertEqual(fit.ratings[1].wab_rank, 1)
        self.assertEqual(fit.model_version, "net-est-v2")
        with self.assertRaises(InsufficientCoverage):
            estimate_net(games[1:] + [missing])
        estimate_net(games[1:] + [missing], min_box_score_coverage=.9)
        with self.assertRaises(InsufficientCoverage):
            estimate_net(games + [replace(missing, away_team_id=3)], min_box_score_coverage=0)

    def test_invalid_inputs_and_solver_failure(self):
        for games in ([], [GAME, GAME], [replace(GAME, away_team_id=1)], [replace(GAME, home_score=67)],
                      [replace(GAME, away_fga=-1)], [replace(GAME, home_orb=100)], [replace(GAME, home_score=-5)],
                      [replace(GAME, home_fta=float("nan"))]):
            with self.subTest(games=games), self.assertRaises(ValueError):
                estimate_net(games)
        with self.assertRaises(ValueError):
            estimate_net([GAME], min_box_score_coverage=1.1)
        with self.assertRaisesRegex(ValueError, "Non-finite"):
            _newton(np.array([[np.inf]]), np.ones(1), np.ones(1))
        with patch("numpy.linalg.solve", return_value=np.zeros(1)), self.assertRaisesRegex(ValueError, "converge"):
            _newton(np.ones((1, 1)), np.ones(1), np.ones(1))

    def test_balanced_synthetic_league_recovers_strength_and_home_advantage(self):
        games = []
        for home in range(12):
            for away in range(12):
                if home != away:
                    games.append(NetGameInput(len(games), home, away, 74 + 3 * (away - home), 70, False,
                                              60, 10, 10, 0, 60, 10, 10, 0))
        result = estimate_net(games)
        self.assertEqual([r.team_id for r in result.ordered], list(range(12)))
        self.assertAlmostEqual(result.hca_eff, 100 * 4 / 60, delta=.05)
        random.Random(33).shuffle(games)
        self.assertEqual(result, estimate_net(games))
