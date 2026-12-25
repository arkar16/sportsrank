"""Contracts for the opt-in simulator and its two offline comparisons."""
from math import sqrt
from random import Random
import sqlite3
from statistics import NormalDist
import unittest

import numpy as np
import pandas as pd

from cbb import cors_v1 as bb
from cfb import cors_v1 as fb
from cfb.win_probability import win_probability
from scripts.forecast_research import correlated_season_sim as study
from scripts.forecast_research import kalman_variance_winprob as kalman
from web import correlated_sim as sim
from web.render_brackets import Bracket, calculate
from web.schema import init_database
from web.simulator_index import _normals, _team_shocks


def diagonal(n, variance=80.):
    return [[variance if i == j else 0. for j in range(n)] for i in range(n)]


def field(ratings, sport="cfb"):
    rows = [dict(slug=str(i), canonical_name=f"Team {i}", rating_num=rating) for i, rating in enumerate(ratings)]
    result = Bracket(sport, rows, "", ["Semifinal", "Final"] if len(rows) == 4 else ["Final"])
    if len(rows) == 4:
        result.match(1, result.match(0, 0, 1), result.match(0, 2, 3))
    else:
        result.match(0, 0, 1)
    return result


class CorrelatedSimulationTests(unittest.TestCase):
    def test_seed_and_finite_sampling(self):
        games = [sim.Game(0, 1, 4), sim.Game(2, 0, 1, 1), sim.Game(0, 3, -2, 2)]
        for mode in ("shared", "updating"):
            def run(seed):
                return sim.simulate_correlated_season(games, diagonal(4), sport_slug="cfb", seed=seed,
                                                       mode=mode, trials=4096)
            one, two = run(19), run(20)
            self.assertEqual(one, run(19))
            self.assertNotEqual(one, two)
            for a, b in zip(one.win_counts, two.win_counts):
                self.assertAlmostEqual(sum(a), 1.)
                np.testing.assert_allclose(a, b, atol=.04)
            self.assertAlmostEqual(sum(sum(w*p for w, p in enumerate(row)) for row in one.win_counts), 3.)

    def test_exact_gaussian_marginal_and_off_diagonal_simulations(self):
        cov = [[65., 40.], [40., 75.]]
        for sport, label, sd in (("cfb", "football", 15.), ("cbb", "basketball", 11.)):
            for line in (-14., 0., 7.):
                p = win_probability(line, sport=label)
                for c in (0., .5, 1., 2.):
                    z = sim._cutoff(p, 65+75-2*40, sd, c)
                    self.assertAlmostEqual(NormalDist().cdf(-z / sqrt(sd**2+c*60)), p, places=14)
                result = sim.simulate_correlated_season([sim.Game(0, 1, line)], cov, sport_slug=sport,
                                                         c_team=2., trials=20000)
                self.assertAlmostEqual(result.home_win[0], p, delta=.012)

    def test_shared_strength_increases_both_tails(self):
        games = [sim.Game(0, i, 0., i) for i in range(1, 7)]
        def run(c):
            return sim.simulate_correlated_season(games, diagonal(7), sport_slug="cfb", c_team=c,
                                                   trials=20000).win_counts[0]
        independent, shared = run(0), run(1)
        for index in (0, 6):
            self.assertAlmostEqual(independent[index], 1/64, delta=.004)
            self.assertGreater(shared[index], 2 * independent[index])

    def test_updating_moves_second_game_only_after_release_and_keeps_marginals(self):
        for sport in ("cfb", "cbb"):
            def run(release):
                return sim.simulate_correlated_season(
                    [sim.Game(0, 1, 0., release=release), sim.Game(0, 2, 0., week=1)],
                    diagonal(3), sport_slug=sport, mode="updating", trials=16384)
            updated, delayed = run(1), run(2)
            self.assertEqual(updated.home_win, delayed.home_win)
            self.assertAlmostEqual(updated.home_win[1], .5, delta=.015)
            self.assertAlmostEqual(delayed.win_counts[0][2], .25, delta=.015)
            self.assertGreater(updated.win_counts[0][2] / updated.home_win[0], .53)

    def test_title_field_uses_bracket_prices_and_is_repeatable(self):
        tree = field([4., 0., -5., 6.])
        tree.probability[0][1], tree.probability[1][0] = .8, .2
        exact = [odds[-1] for odds in calculate(tree, {}).odds]
        def run():
            return sim.simulate_correlated_bracket(tree, diagonal(4), sport_slug="cfb", c_team=0, trials=16384)
        result = run()
        self.assertEqual(result, run())
        np.testing.assert_allclose(result.titles, exact, atol=.013)
        self.assertAlmostEqual(sum(result.titles), 1.)
        self.assertEqual(result.home_win, ())

    def test_winner_carries_strength_into_a_dynamic_conference_final(self):
        final = field([0., 0.])
        # The game-1 winner faces a rested team in the final. Forgetting the
        # qualification path would give the rested team exactly 50 percent.
        def qualify(outcomes):
            return final, (0 if outcomes[0] else 1, 2)
        for mode in ("shared", "updating"):
            result = sim.simulate_correlated_season([sim.Game(0, 1, 0.)], diagonal(3), sport_slug="cfb",
                                                     mode=mode, postseason=qualify, trials=16384)
            self.assertAlmostEqual(sum(result.titles), 1.)
            self.assertLess(result.titles[2], .47)

    def test_invalid_state_and_time_are_rejected(self):
        for cov in ([[1, 2], [2, 1]], [[1, 1], [0, 1]], [[1, 0], [0, float("nan")]]):
            with self.assertRaises(ValueError):
                sim.simulate_correlated_season([], cov, sport_slug="cfb")
        for game in (sim.Game(-1, 1, 0.), sim.Game(0, 0, 0.), sim.Game(0, 1, 0., 1, release=1)):
            with self.assertRaises(ValueError):
                sim.simulate_correlated_season([game], diagonal(2), sport_slug="cfb")
        with self.assertRaises(ValueError):
            sim.simulate_correlated_season([], diagonal(2), sport_slug="cbb", mode="updating",
                                           court_covariance=(50., 50.))

    def test_panel_escapes_names_and_does_not_require_archive_tables(self):
        tree = field([0., 1., 3., -2.])
        tree.teams[0].name = '<script>alert("x")</script> & Co.'
        panel = sim.render_correlated_comparison_panel(None, "cfb", field=tree, trials=128)
        self.assertIn("One Season, One Team", panel)
        self.assertIn("Independent", panel)
        self.assertIn("&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt; &amp; Co.", panel)
        self.assertNotIn("<script>", panel)
        self.assertEqual(sim.render_correlated_comparison_panel(None, "cfb"), "")
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        self.assertEqual(sim.render_correlated_comparison_panel(db, "cbb"), "")
        self.assertEqual(sim.render_correlated_comparison_panel(db, "unknown", field=tree), "")

    def test_panel_uses_only_unplayed_league_fixtures(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        init_database(db)
        db.execute("INSERT INTO sports VALUES (1,'cfb','Football','FBS',2026,'','')")
        db.execute("INSERT INTO seasons(season_id,sport_id,year,label,latest_checkpoint) VALUES(1,1,2026,'2026','W1')")
        for i, name in enumerate(("<Home>", "Away", "East"), 1):
            db.execute("INSERT INTO programs(program_id,sport_id,slug,canonical_name) VALUES(?,1,?,?)",
                       (i, str(i), name))
            db.execute("INSERT INTO season_members VALUES(1,?,?,10,'','Big Ten',0)", (i, i))
        db.executemany("""INSERT INTO games(season_id,week,home_program_id,away_program_id,home_school,
            away_school,home_handicap_num,conference_game,status) VALUES(1,?,1,?,'Home',?,0,1,'scheduled')""",
                       [(2, 2, "Away"), (3, 3, "East")])
        panel = sim.render_correlated_comparison_panel(db, "cfb", conference="Big Ten", trials=128)
        self.assertIn("&lt;Home&gt; · 2+ of 2", panel)
        self.assertIn("25.0%", panel)
        db.execute("UPDATE games SET status='cancelled'")
        self.assertEqual(sim.render_correlated_comparison_panel(db, "cfb", conference="Big Ten"), "")

    def test_bracket_results_lock_eliminated_teams_and_complete_brackets(self):
        tree = field([4., 0., -5., 6.])
        self.assertTrue(tree.record_win(4, 1))
        for mode in ("shared", "updating"):
            with self.subTest(mode=mode):
                result = sim.simulate_correlated_bracket(tree, diagonal(4), sport_slug="cfb", mode=mode, trials=1024)
                self.assertEqual(result.titles[0], 0.0)
                self.assertAlmostEqual(sum(result.titles), 1.0)
        panel = sim.render_correlated_comparison_panel(None, "cfb", field=tree, trials=256)
        self.assertIn("Win this bracket from the remaining rounds", panel)
        self.assertTrue(tree.record_win(6, 1))
        for mode in ("shared", "updating"):
            with self.subTest(mode=mode, complete=True):
                result = sim.simulate_correlated_bracket(tree, diagonal(4), sport_slug="cfb", mode=mode, trials=1024)
                self.assertEqual(result.titles, (0.0, 1.0, 0.0, 0.0))
        self.assertEqual(sim.render_correlated_comparison_panel(None, "cfb", field=tree, trials=256), "")

    def test_posterior_covariance_and_correlated_bracket_odds(self):
        import json
        from cfb.uncertainty import pack_posterior_snapshot
        from web.render_brackets import calculate_correlated

        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        init_database(db)
        db.execute("INSERT INTO sports VALUES (1,'cfb','Football','FBS',2026,'','')")
        db.execute("INSERT INTO seasons(season_id,sport_id,year,label,latest_checkpoint) VALUES(1,1,2026,'2026','W1')")
        db.execute("INSERT INTO checkpoints(checkpoint_id,season_id,code,label,sort_order) VALUES(1,1,'W1','Week 1',1)")
        for pid in (10, 20, 30):
            db.execute("INSERT INTO programs(program_id,sport_id,slug,canonical_name) VALUES(?,1,?,?)",
                       (pid, f"t{pid}", f"Team {pid}"))
        mu = np.array([10.0, 5.0, -2.0])
        full_cov = np.array([[40.0, 12.0, 2.0], [12.0, 30.0, -4.0], [2.0, -4.0, 25.0]])
        db.execute("INSERT INTO rating_posteriors VALUES (1, 0.81, ?, ?)",
                   (json.dumps([10, 20, 30]), pack_posterior_snapshot(mu, full_cov)))

        sub_cov, exact = sim.posterior_covariance(db, "cfb", 2026, [30, 10])
        self.assertTrue(exact)
        np.testing.assert_allclose(sub_cov, [[25.0, 2.0], [2.0, 40.0]], atol=1e-5)

        fallback_cov, exact_fb = sim.posterior_covariance(db, "cfb", 2026, [30, 999])
        self.assertFalse(exact_fb)
        self.assertEqual(fallback_cov, [[29.0, 0.0], [0.0, 29.0]])

        tree = field([4.0, 0.0, -5.0, 6.0])
        scenario = calculate_correlated(tree, {}, trials=4096)
        self.assertAlmostEqual(sum(r[0] for r in scenario.odds), 2.0, places=8)
        self.assertAlmostEqual(sum(r[1] for r in scenario.odds), 1.0, places=8)
        for row in scenario.odds:
            self.assertEqual(row, sorted(row, reverse=True))
        tree.record_win(4, 1)
        tree.record_win(5, 3)
        tree.record_win(6, 1)
        done = calculate_correlated(tree, {}, trials=128)
        self.assertEqual(done.odds, [[0.0, 0.0], [1.0, 1.0], [0.0, 0.0], [1.0, 0.0]])


class NormalDrawTests(unittest.TestCase):
    def test_batched_normals_equal_repeated_gauss_calls(self):
        for seed in ("cfb/2026/sec/team-shocks", "cbb/2027/acc/7", 0):
            for count in (0, 1, 2, 7, 2_000):
                rng = Random(seed)
                expected = [rng.gauss(0.0, 1.0) for _ in range(count)]
                self.assertEqual(_normals(Random(seed), count), expected)

    def test_team_shocks_equal_one_trial_at_a_time(self):
        factor = sim._factor([[9.0, 2.0, 0.0], [2.0, 5.0, 1.0], [0.0, 1.0, 4.0]])
        rng, expected = Random("shocks"), []
        for _ in range(101):
            z = [rng.gauss(0.0, 1.0) for _ in range(3)]
            expected.append([sum(value * z[j] for j, value in row) for row in factor])
        self.assertEqual(_team_shocks(Random("shocks"), factor, 101), expected)


class ResearchContracts(unittest.TestCase):
    def test_fits_disallow_current_or_missing_prior_seasons(self):
        train = pd.DataFrame(dict(year=range(2008, 2017), variance=range(1, 10), margin=0., actual=range(1, 10)))
        self.assertGreaterEqual(kalman.fit(train, 2017)["c"], 0)
        for year in (2016, 2018):
            with self.assertRaises(ValueError):
                kalman.fit(train, year)
        history = {2016: {c: (c-.25)**2 for c in study.GRID}}
        self.assertEqual(study.scale(history, 2017), .25)
        with self.assertRaises(ValueError):
            study.scale(history, 2016)

    def test_schedule_uses_opening_state_even_when_late_lines_and_scores_move(self):
        opening = kalman.Opening({1: 0, 2: 1}, np.array([5., 2., -26., 3.]),
                                 np.diag([25., 25., 10., .2]), np.array([3., 4.]))
        games = pd.DataFrame(dict(week=[0, 4, 20], release=[1, 5, 21], home=1, away=2,
                                  neutral=[False, True, True], conference_game=1, postseason=[0, 0, 1],
                                  margin=[6., -10., -12.], win=[1, 0, 0]))
        one = study.schedule(None, games, "cbb", 2018, opening)
        two = study.schedule(None, games.assign(win=1-games.win, margin=999.), "cbb", 2018, opening)
        np.testing.assert_array_equal(one.line, [6., 3.])
        np.testing.assert_array_equal(one.line, two.line)
        self.assertFalse(np.array_equal(one.actual, two.actual))
        np.testing.assert_array_equal(study._updating_batch(one, np.random.default_rng(8)),
                                      study._updating_batch(two, np.random.default_rng(8)))

    def test_football_blowout_carries_the_uncapped_tier_only(self):
        mu = np.array([12., 0., -8., -26., -22.])
        cov = np.diag([64., 80., 75., 30., 49.])
        home, away = np.array([0, 1]), np.array([3, 2])
        m, p = study._football_update(mu[None], cov[None], home, away,
                                      np.array([[90., 7.]]), np.array([3., 0.]))
        def production(margin):
            return fb._fit_week(mu, cov, [(None, 0, 3, margin-3, fb.SIGMA_FCS**2),
                                          (None, 1, 2, 7., fb.SIGMA_G**2)])
        expected, posterior, _ = production(48.)  # 12 - (-26) + 3 + 7
        raw, _, _ = production(90.)
        expected[3] = raw[3] - raw[:3].mean() + expected[:3].mean()
        np.testing.assert_allclose(m[0], expected, atol=1e-12)
        np.testing.assert_allclose(p[0], posterior, atol=1e-12)

    def test_weekly_batched_and_web_fits_match_production(self):
        # Repeated teams, mixed courts and a pregame line different from the
        # observation-time expectation exercise the robust weekly weights.
        h, a = np.array([0, 1, 0]), np.array([1, 2, 2])
        venue = np.array([1, 0, 0])
        line = np.array([4., -1., 3.])
        scored = np.array([14., 2., -20.])
        pre = np.array([4., -3., 8.])
        mu = np.array([2., -1., .5, 0., 0.])
        cov = np.diag([70., 60., 50., 25., .25])
        cov[0, 2] = cov[2, 0] = 8.
        for basketball in (False, True):
            site = line - (mu[h] - mu[a])
            if basketball:
                site = venue * 1.
                base = site
                obs = list(zip(h, a, scored-site, venue))
                m, p = bb._update(mu.copy(), cov.copy(), obs, True, d1_evidence=list(zip(scored, pre)))
                mb, pb = study._basketball_update(mu[None], cov[None].copy(), h, a, venue, site,
                                                   scored[None], pre[None])
                ix = [0, 1, 2, 4]
            else:
                base = site
                obs = [(None, i, j, value, 225.) for i, j, value in zip(h, a, scored-site)]
                m, p, _ = fb._fit_week(mu, cov, obs)
                mb, pb = study._football_update(mu[None], cov[None], h, a, scored[None], site)
                ix = [0, 1, 2]
            np.testing.assert_allclose(mb[0], m, atol=1e-12)
            np.testing.assert_allclose(pb[0], p, atol=1e-12)
            web_mu, web_cov = mu[ix].tolist(), cov[np.ix_(ix, ix)].tolist()
            games = [(sim.Game(i, j, offset, neutral=not v), score, spread)
                     for i, j, offset, v, score, spread in zip(h, a, base, venue, scored, pre)]
            sim._update(web_mu, web_cov, games, basketball, 0)
            np.testing.assert_allclose(web_mu, m[ix], atol=1e-12)
            np.testing.assert_allclose(web_cov, p[np.ix_(ix, ix)], atol=1e-12)
