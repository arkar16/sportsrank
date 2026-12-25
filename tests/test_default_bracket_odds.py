"""Default odds belong to one complete set of simulation inputs."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from math import nextafter
from threading import Barrier
from unittest.mock import patch

from tests.test_bubble_watch import _Case
from tests.test_front_ticker import _make_db, _seed_checkpoint, _seed_sport
from tests.test_web_site import _wsgi_call
from web import export_db, render_brackets as brackets
from web.app import create_app


class DefaultBracketOddsTests(_Case):
    def setUp(self):
        super().setUp()
        brackets._cached_correlated_odds.cache_clear()
        self.addCleanup(brackets._cached_correlated_odds.cache_clear)

    def football(self):
        con = _make_db()
        self.addCleanup(con.close)
        sport, season = _seed_sport(con, "cfb", 2026, "")
        ids = _seed_checkpoint(con, sport, season, "W5", "Week 5", 5,
                               [(f"School {i}", i, str(20 - i)) for i in range(1, 13)])
        for i, pid in enumerate(ids.values()):
            con.execute("UPDATE rankings SET conference=? WHERE program_id=?", (f"C{i % 5}", pid))
        return con, brackets.load_bracket(con, "cfb", 2026)

    def test_export_serves_identical_bracket_and_outlook_without_simulating(self):
        fx = self.season(count=100)
        urls = ("/cbb/bracket", "/cbb/teams/t1/2027")
        fx.con.commit()
        before = create_app(fx.db_path, fx.assets)
        self.addCleanup(before.close)
        expected = [_wsgi_call(before, url) for url in urls]
        self.assertTrue(all(status == 200 for status, _, _ in expected))
        before.close()
        export_db._store_bracket_odds(fx.con)
        self.assertIsNone(fx.con.row_factory)
        brackets._cached_correlated_odds.cache_clear()
        with patch.object(brackets, "correlated_bracket_odds", side_effect=AssertionError("simulated")):
            after = fx.app()
            self.addCleanup(after.close)
            self.assertEqual([_wsgi_call(after, url) for url in urls], expected)

    def test_exact_floats_and_picks_bypass_storage(self):
        con, field = self.football()
        expected = brackets.calculate_correlated(field, {})
        export_db._store_bracket_odds(con)
        brackets._cached_correlated_odds.cache_clear()
        with patch.object(brackets, "correlated_bracket_odds", side_effect=AssertionError("simulated")):
            actual = brackets.calculate_correlated(field, {}, con=con, year=2026)
        self.assertEqual(actual, expected)
        team = field.matches[0].left
        self.assertLess(actual.odds[team][0], 1.)
        query = {"pick_r1g1": field.teams[team].slug}
        picked = brackets.calculate_correlated(field, query, con=con, year=2026)
        self.assertEqual(picked.odds[team][0], 1.)
        self.assertEqual(picked.selected, {len(field.teams): team})
        self.assertEqual(picked, brackets.calculate_correlated(field, query))

    def test_changed_inputs_and_damaged_data_fall_back(self):
        con, field = self.football()
        export_db._store_bracket_odds(con)
        brackets._cached_correlated_odds.cache_clear()
        changed = deepcopy(field)
        changed.teams[0].slug = "replacement"
        prices = deepcopy(field)
        prices.probability[0][1] = nextafter(prices.probability[0][1], 1.)
        locked = deepcopy(field)
        locked.record_win(len(field.teams), field.matches[0].right)
        cov = brackets.bracket_covariance(con, field, 2026)
        cov[0][0] = nextafter(cov[0][0], 0.)

        def check_miss(tree, **kwargs):
            with patch.object(brackets, "correlated_bracket_odds", return_value=[[0.]]) as simulate:
                brackets.calculate_correlated(tree, {}, con=con, year=2026, **kwargs)
                simulate.assert_called_once()

        check_miss(changed)
        check_miss(prices)
        check_miss(locked)
        check_miss(field, covariance=cov)
        check_miss(field, trials=16)
        check_miss(field, c_team=1.1)
        with patch.object(brackets, "_SEED", brackets._SEED + 1):
            check_miss(field)
        with patch.object(brackets, "_ODDS_VERSION", brackets._ODDS_VERSION + 1):
            check_miss(field)
        with patch.dict(brackets._MARGIN_ERROR, cfb=16.):
            check_miss(field)
        con.execute("UPDATE meta SET value=substr(value,1,65)||'[]' WHERE key LIKE 'bracket_odds:%'")
        with patch.object(brackets, "correlated_bracket_odds", wraps=brackets.correlated_bracket_odds) as simulate:
            actual = brackets.calculate_correlated(field, {}, con=con, year=2026)
            simulate.assert_called_once()
            self.assertAlmostEqual(sum(row[-1] for row in actual.odds), 1.)

    def test_historical_playoff_without_a_current_field(self):
        con = _make_db()
        self.addCleanup(con.close)
        sport, season = _seed_sport(con, "cfb", 2024, "", is_final=1)
        con.execute("UPDATE sports SET current_season=2026")
        _seed_checkpoint(con, sport, season, "W16", "Week 16", 16,
                         [(name, i, str(20 - i)) for i, name in enumerate(brackets._CFP_FIELDS[2024], 1)])
        export_db._store_bracket_odds(con)
        keys = [r[0] for r in con.execute("SELECT key FROM meta WHERE key LIKE 'bracket_odds:%'")]
        self.assertEqual(keys, ["bracket_odds:cfb:2024"])
        with patch.object(brackets, "correlated_bracket_odds", side_effect=AssertionError("simulated")):
            self.assertIn('id="advancement"', brackets.render_bracket(con, "cfb", {"year": "2024"}))

    def test_simultaneous_fallback_runs_once(self):
        _, field = self.football()
        start = Barrier(8)

        def request(_):
            tree = deepcopy(field)
            start.wait(timeout=10)
            return brackets.calculate_correlated(tree, {}).odds

        with patch.object(brackets, "correlated_bracket_odds", wraps=brackets.correlated_bracket_odds) as simulate:
            with ThreadPoolExecutor(max_workers=8) as pool:
                results = list(pool.map(request, range(8)))
            simulate.assert_called_once()
            self.assertTrue(all(odds == results[0] for odds in results))
            self.assertIsNot(results[0][0], results[1][0])
