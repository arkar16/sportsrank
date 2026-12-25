from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from bs4 import BeautifulSoup

from cbb.march_archive import _completed_games, build_tournaments


class MarchArchiveTests(unittest.TestCase):
    def setUp(self):
        self.row = {"home_id": "1", "away_id": "2", "weekly_cutoff": "2024-03-18T10:00:00+00:00",
                    "tipoff": "2024-03-22T20:30:00+00:00", "weekly_margin": "0", "tipoff_margin": "-2.5"}
        self.game = dict(game_id=10, home_team_id=1, away_team_id=2, home_team="A", away_team="B & C",
                         start_utc=self.row["tipoff"], cutoff_utc=self.row["weekly_cutoff"], status="final",
                         ncaa_round="Final Four", home_points=65, away_points=69, actual_home_margin=-4,
                         home_margin=1.5)
        self.buffer = datetime.fromisoformat(self.row["tipoff"]) + timedelta(hours=6)

    def test_visibility_picks_and_scores_in_each_rendered_matchup(self):
        season = {"season": 2024, "forecasts": [self.game, {**self.game, "game_id": 11, "ncaa_round": None}]}
        with TemporaryDirectory() as tmp, patch("cbb.march_archive._load_margins", return_value={2024: {10: self.row}}):
            root = Path(tmp)
            self.assertEqual(build_tournaments(root, [season], self.buffer, set()), set())
            self.assertFalse((root / "tournaments").exists())
            build_tournaments(root, [season], self.buffer + timedelta(seconds=1), set())
            page = BeautifulSoup((root / "tournaments/2024.html").read_text(), "html.parser")
            rows = page.select("table")[0].select("tbody tr")
            self.assertEqual([r.find_all("td")[2].text for r in rows], ["5.50", "4.00", "1.50"])
            self.assertEqual([r.find_all("td")[3].text for r in rows], ["0/1", "0/0", "1/1"])
            result = page.select("table")[1].select("tbody tr")
            self.assertEqual(len(result), 1)
            self.assertEqual(list(result[0].stripped_strings)[1:],
                             ["B & C", "69", "A", "65", "A by 1.50", "Pick’em", "B & C by 2.50"])
            self.assertTrue(page.select_one('a[href="/cbb/teams/2/2024.html"]'))
            self.assertTrue(page.select_one('a[href="/cbb/performance/2024/index.html"]'))
            self.assertTrue(page.select_one('a[href="#round-1"]'))

    def test_rejects_unpaired_or_reassigned_games_and_bad_margins(self):
        for key, value in [("game_id", 9), ("home_team_id", 2), ("start_utc", self.row["weekly_cutoff"]),
                           ("cutoff_utc", self.row["tipoff"]), ("ncaa_round", None)]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                _completed_games([{**self.game, key: value}], {10: self.row}, self.buffer + timedelta(days=1))
        with self.assertRaises(ValueError):
            _completed_games([self.game], {10: {**self.row, "tipoff_margin": "nan"}}, self.buffer + timedelta(days=1))

    def test_date_only_tournament_games_never_synthesize_midnight_tipoff(self):
        import json
        import sqlite3
        import zlib
        from web.render_cbb import render_cbb_tournament_year
        from web.schema import init_database

        midnight_et = "2008-03-22T04:00:00+00:00"
        date_only_game = {
            **self.game,
            "start_utc": midnight_et,
            "date_only": True,
            "ncaa_round": "National Championship",
        }
        season = {"season": 2008, "date_only": True, "forecasts": [date_only_game]}
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            built = build_tournaments(
                root, [season], datetime.fromisoformat("2008-04-10T00:00:00+00:00"), set(), api_only=True
            )
            self.assertEqual(built, {2008})
            page = BeautifulSoup((root / "tournaments/2008.html").read_text(), "html.parser")
            round_table = page.select("table")[1]
            self.assertEqual(round_table.select_one("thead th").text, "Date")
            self.assertEqual(round_table.select_one("tbody tr td").text, "Mar 22")
            self.assertNotIn("12:00 AM", round_table.text)

        # Existing archive rows in tournaments.games_json_zlib with baked-in "12:00 AM" must also render cleanly.
        con = sqlite3.connect(":memory:")
        self.addCleanup(con.close)
        con.row_factory = sqlite3.Row
        init_database(con)
        con.execute("INSERT INTO sports VALUES(1,'cbb','Men’s college basketball','Division I',2026,'','')")
        con.executemany(
            "INSERT INTO seasons(season_id,sport_id,year,label,is_ranked,is_final,date_only) VALUES(?,1,?,?,1,1,?)",
            [(1, 2008, "2007–08", 1), (2, 2024, "2023–24", 0)],
        )
        models = json.dumps({"models": ["CORS v1.1.0 · Monday"], "grades": []})
        # Fully date-only historical tournament with baked-in "12:00 AM"
        rounds_2008 = [{
            "name": "Final Four",
            "games": [{
                "tipoff": "Mar 22 · 12:00 AM",
                "away": {"team": "A", "team_id": 1, "points": 70},
                "home": {"team": "B", "team_id": 2, "points": 65},
                "picks": ["A by 2.00"],
            }],
        }]
        # Mixed season: one date-only midnight row + one real tipoff time
        rounds_2024 = [{
            "name": "First Round",
            "games": [
                {
                    "tipoff": "Mar 21 · 12:00 AM",
                    "away": {"team": "A", "team_id": 1, "points": 70},
                    "home": {"team": "B", "team_id": 2, "points": 65},
                    "picks": ["A by 2.00"],
                },
                {
                    "tipoff": "Mar 21 · 07:10 PM",
                    "away": {"team": "C", "team_id": 3, "points": 80},
                    "home": {"team": "D", "team_id": 4, "points": 75},
                    "picks": ["C by 3.00"],
                },
            ],
        }]
        con.executemany(
            "INSERT INTO tournaments(sport_id,year,method_html,models_json,games_json_zlib) VALUES(1,?,'',?,?)",
            [
                (2008, models, zlib.compress(json.dumps(rounds_2008).encode())),
                (2024, models, zlib.compress(json.dumps(rounds_2024).encode())),
            ],
        )
        out_2008, _ = render_cbb_tournament_year(con, 2008)
        doc_2008 = BeautifulSoup(out_2008, "html.parser")
        tbl_2008 = doc_2008.select("table")[1]
        self.assertEqual(tbl_2008.select_one("thead th").text, "Date")
        self.assertEqual(tbl_2008.select_one("tbody tr td").text, "Mar 22")
        self.assertNotIn("12:00 AM", out_2008)

        out_2024, _ = render_cbb_tournament_year(con, 2024)
        doc_2024 = BeautifulSoup(out_2024, "html.parser")
        tbl_2024 = doc_2024.select("table")[1]
        self.assertEqual(tbl_2024.select_one("thead th").text, "Tipoff (Eastern)")
        self.assertEqual([tr.select_one("td").text for tr in tbl_2024.select("tbody tr")],
                         ["Mar 21", "Mar 21 · 07:10 PM"])
        self.assertNotIn("12:00 AM", out_2024)
