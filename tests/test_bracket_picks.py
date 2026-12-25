"""Picked brackets must use the same draws as a fresh seeded simulation."""

from math import sqrt
from random import Random
import unittest
from unittest.mock import patch

from web.correlated_sim import DEFAULT_VARIANCE, _SEED, _pick_draws, correlated_bracket_odds
from web.render import _MARGIN_ERROR
from web.render_brackets import Bracket, _resolve_bracket, calculate_correlated


def bracket(sport):
    rows = [dict(slug=str(i), canonical_name=str(i), rating_num=i) for i in range(6)]
    field = Bracket(sport, rows, "", ("Opening", "Semi", "Final"))
    left = field.match(1, 0, field.match(0, 1, 2))
    right = field.match(1, 3, field.match(0, 4, 5))
    field.match(2, left, right)
    return field


class BracketPickTests(unittest.TestCase):
    def test_packed_draws_match_random_gauss(self):
        for sport in ("cbb", "cfb"):
            team, game = _pick_draws(sport)
            weight = sqrt(DEFAULT_VARIANCE[sport]) if sport == "cbb" else 1.
            rng = Random(_SEED)
            for i in range(1025):
                z = rng.gauss(0., 1.)
                self.assertEqual(team[i], weight * z)
                self.assertEqual(game[i], _MARGIN_ERROR[sport] * z)

    def assert_matches_simulation(self, field, query, cov):
        _, selected, forced = _resolve_bracket(field, query)
        self.assertTrue(selected)
        expected = correlated_bracket_odds(field, forced, cov, sport_slug=field.sport)
        scenario = calculate_correlated(field, query, covariance=cov)
        self.assertEqual(scenario.odds, expected)
        self.assertEqual(scenario.selected, selected)

    def test_picks_preserve_draw_order_with_byes_and_locked_results(self):
        for sport in ("cbb", "cfb"):
            field = bracket(sport)
            cross = 0. if sport == "cbb" else 1.
            cov = [[DEFAULT_VARIANCE[sport] if a == b else cross for b in range(6)] for a in range(6)]
            for query in (
                {"pick_r1g1": "1"},
                {"pick_r3g1": "5"},
                {"pick_r1g2": "4", "pick_r3g1": "5"},
                {"pick_r2g1": "2", "pick_r3g1": "4"},
            ):
                with self.subTest(sport=sport, query=query):
                    self.assert_matches_simulation(field, query, cov)
            self.assertTrue(field.record_win(7, 2))
            self.assert_matches_simulation(field, {"pick_r1g1": "1", "pick_r1g2": "4"}, cov)

    def test_certain_pairings_skip_a_draw_only_when_the_teams_meet(self):
        field = bracket("cbb")
        cov = [[5. if a == b else 0. for b in range(6)] for a in range(6)]
        for p in (0., 1.):
            field.probability[0][1] = p
            self.assert_matches_simulation(field, {"pick_r1g2": "4"}, cov)

    def test_changing_a_pick_reuses_the_seeded_draws(self):
        field = bracket("cbb")
        first = calculate_correlated(field, {"pick_r1g1": "1"})
        with patch.object(Random, "random", side_effect=AssertionError("regenerated draws")):
            second = calculate_correlated(field, {"pick_r1g1": "2"})
        self.assertNotEqual(first.odds, second.odds)

    def test_non_default_covariance_and_scale_use_the_supplied_inputs(self):
        field = bracket("cbb")
        query = {"pick_r1g1": "1"}
        cov = [[20. if a == b else 2. for b in range(6)] for a in range(6)]
        self.assert_matches_simulation(field, query, cov)
        expected = correlated_bracket_odds(field, {6: 1}, cov, sport_slug="cbb", c_team=.5, trials=237)
        actual = calculate_correlated(field, query, covariance=cov, c_team=.5, trials=237)
        self.assertEqual(actual.odds, expected)
