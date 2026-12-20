"""Offline mathematical contracts for the independent NET estimate."""

from dataclasses import replace
from math import exp
import random
import unittest
from unittest.mock import patch

import numpy as np

from cbb.net import InsufficientCoverage, NetGameInput, _newton, _ranks, estimate_net, possessions


GAME = NetGameInput(1, 1, 2, 88, 67, True, 63, 8, 12, 20, 60, 14, 9, 10)


class EstimatorTests(unittest.TestCase):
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
        self.assertEqual(result, estimate_net(reversed(games)))

    def test_sparse_boxes_keep_all_results_for_value(self):
        games = [replace(GAME, game_id=i) for i in range(19)]
        missing = NetGameInput(20, 1, 2, 45, 65, True)
        fit = estimate_net(games + [missing])
        self.assertEqual((fit.box_score_games, fit.games_counted, fit.missing_box_score_games), (19, 20, 1))
        self.assertEqual((fit.ratings[1].games_played, fit.ratings[1].box_score_games), (20, 19))
        self.assertLess(fit.ratings[1].value, estimate_net(games).ratings[1].value)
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
