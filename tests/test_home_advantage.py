"""Offline tests for the Home-Field & Home-Court Advantage Atlas."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest
from xml.etree import ElementTree

from lxml import html

from tests.test_web_site import _wsgi_call
from web.app import create_app
from web.impact_index import build_impact_index
from web.render_home_advantage import (
    career_venue_summary,
    has_venue_tables,
    home_court_badge,
)
from web.schema import SCHEMA_VERSION, init_database
from web.venue_index import build_venue_index


def _cell_rows(page, section_id: str) -> list[list[str]]:
    return [
        [re.sub(r"\s+", " ", cell.text_content()).strip() for cell in row]
        for row in page.xpath(f"//section[@id='{section_id}']//tbody/tr")
    ]


def _build_synthetic_db(db_path: Path) -> dict[str, int]:
    """Create a synthetic CFB + CBB SQLite serving database with known exact fixtures."""
    with closing(sqlite3.connect(db_path)) as con, con:
        con.row_factory = sqlite3.Row
        init_database(con)
        con.execute("INSERT INTO meta(key, value) VALUES ('schema_version', ?), ('release_id', 'test-v17')", (SCHEMA_VERSION,))
        con.executemany(
            "INSERT INTO sports(sport_id, slug, name, classification, current_season, updated_at, model_version) "
            "VALUES (?, ?, ?, ?, ?, '', '')",
            [
                (1, "cfb", "College football", "FBS", 2021),
                (2, "cbb", "Men’s college basketball", "Division I", 2021),
            ],
        )

        # Programs: CFB (1..3), CBB (11..14)
        progs = [
            (1, 1, "alpha", "Alpha State"),
            (2, 1, "beta", "Beta Tech"),
            (3, 1, "gamma", "Gamma U"),
            (11, 2, "blue", "Blue Devils"),
            (12, 2, "jayhawks", "Jayhawks"),
            (13, 2, "wildcats", "Wildcats"),
            (14, 2, "eagles", "Eagles"),
        ]
        con.executemany("INSERT INTO programs(program_id, sport_id, slug, canonical_name) VALUES (?, ?, ?, ?)", progs)

        # CFB seasons: 2018, 2019 (2010s), 2020, 2021 (2020s)
        cfb_seasons = [
            (101, 1, 2018, "2018", 1, 1, "FINAL", 2.50),
            (102, 1, 2019, "2019", 1, 1, "FINAL", 2.80),
            (103, 1, 2020, "2020", 1, 1, "FINAL", 2.10),
            (104, 1, 2021, "2021", 1, 0, "W5", 2.60),
        ]
        # CBB seasons: 2005 (pre-2008, empty home_courts), 2020, 2021 (with home_courts)
        cbb_seasons = [
            (201, 2, 2005, "2004–05", 1, 1, "FINAL", 3.40),
            (202, 2, 2020, "2019–20", 1, 1, "FINAL", 3.50),
            (203, 2, 2021, "2020–21", 1, 0, "W10", 3.20),
        ]
        for sid, sport_id, year, label, is_ranked, is_final, latest_cp, hfa in cfb_seasons + cbb_seasons:
            con.execute(
                "INSERT INTO seasons(season_id, sport_id, year, label, is_ranked, is_final, latest_checkpoint, home_advantage) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (sid, sport_id, year, label, is_ranked, is_final, latest_cp, hfa),
            )
            cp_id = sid * 10
            sort_order = 9999 if latest_cp == "FINAL" else int(latest_cp[1:])
            con.execute(
                "INSERT INTO checkpoints(checkpoint_id, season_id, code, label, sort_order) VALUES (?, ?, ?, ?, ?)",
                (cp_id, sid, latest_cp, "Final" if latest_cp == "FINAL" else f"Week {sort_order}", sort_order),
            )
            if sport_id == 1:
                ranks = [
                    (cp_id, 1, 1, "20.00", 20.0, "10–2", "SEC"),
                    (cp_id, 2, 2, "15.00", 15.0, "8–4", "Big Ten"),
                    (cp_id, 3, 3, "10.00", 10.0, "6–6", "SEC"),
                ]
            else:
                ranks = [
                    (cp_id, 11, 1, "24.00", 24.0, "24–4", "ACC"),
                    (cp_id, 12, 2, "22.00", 22.0, "22–6", "Big 12"),
                    (cp_id, 13, 3, "18.00", 18.0, "19–9", "SEC"),
                    (cp_id, 14, 4, "14.00", 14.0, "15–13", "ACC"),
                ]
            con.executemany(
                "INSERT INTO rankings(checkpoint_id, program_id, rank, rating, rating_num, record_text, conference) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                ranks,
            )

        # CBB home_courts: 2005 intentionally empty; 2020 and 2021 populated (with a tie in 2021!).
        # 2020 (hfa=3.50): Jayhawks 5.10 (+1.60, #1), Blue Devils 4.50 (+1.00, #2), Wildcats 3.50 (0.00, #3), Eagles 2.30 (-1.20, #4)
        # 2021 (hfa=3.20): Jayhawks 4.80 (+1.60, #1), Blue Devils 4.20 (+1.00, #2), Wildcats 4.20 (+1.00, #2), Eagles 2.00 (-1.20, #4)
        con.executemany(
            "INSERT INTO home_courts(season_id, program_id, points) VALUES (?, ?, ?)",
            [
                (202, 12, 5.10), (202, 11, 4.50), (202, 13, 3.50), (202, 14, 2.30),
                (203, 12, 4.80), (203, 11, 4.20), (203, 13, 4.20), (203, 14, 2.00),
            ],
        )

        # Games (season_id, week, home_school, away_school, home_pid, away_pid, h_score, a_score,
        #        handicap_num, neutral, status, h_delta, a_delta)
        games = [
            # --- CFB 2018 (season 101) ---
            # Alpha hosts Beta: expected +6.0 (handicap -6.0), actual +14 (28-14) -> home resid +8.0 (cover), away resid -8.0
            (101, 1, "Alpha State", "Beta Tech", 1, 2, 28, 14, -6.0, 0, "final", 1.20, -1.20),
            # Alpha hosts Gamma as +4.0 underdog (handicap +4.0, expected -4.0), wins 24-21 (+3) -> resid +7.0, HOME UPSET!
            (101, 2, "Alpha State", "Gamma U", 1, 3, 24, 21, 4.0, 0, "final", 1.80, -1.80),
            # Beta hosts Alpha: expected +3.0 (handicap -3.0), actual -7 (10-17) -> home resid -10.0, away resid +10.0 (AWAY UPSET, NOT home_upset!)
            (101, 3, "Beta Tech", "Alpha State", 2, 1, 10, 17, -3.0, 0, "final", -1.50, 1.50),
            # Neutral game: Alpha vs Beta, Alpha wins 35-7, handicap -1.0, huge delta +9.0 -> MUST NOT enter home/away buckets!
            (101, 4, "Alpha State", "Beta Tech", 1, 2, 35, 7, -1.0, 1, "final", 9.00, -9.00),
            # Neutral upset: Gamma vs Alpha, handicap +10.0, Gamma wins 21-20 -> MUST NOT enter home_upsets!
            (101, 5, "Gamma U", "Alpha State", 3, 1, 21, 20, 10.0, 1, "final", 5.00, -5.00),
            # Cancelled game with scores shouldn't count either:
            (101, 6, "Alpha State", "Beta Tech", 1, 2, 99, 0, -1.0, 0, "cancelled", 9.00, -9.00),
            # Unplayed scheduled game:
            (101, 7, "Alpha State", "Beta Tech", 1, 2, None, None, -5.0, 0, "scheduled", None, None),

            # --- CFB 2019 (season 102) ---
            # Alpha hosts Beta: push! handicap -7.0, actual +7 (21-14) -> resid 0.0 (counts in resid_n, NOT in cover_n)
            (102, 1, "Alpha State", "Beta Tech", 1, 2, 21, 14, -7.0, 0, "final", 0.00, 0.00),
            # Gamma hosts Beta: tie 14-14, handicap -2.0 (expected +2.0) -> home resid -2.0, away resid +2.0
            (102, 2, "Gamma U", "Beta Tech", 3, 2, 14, 14, -2.0, 0, "final", -0.40, 0.40),
            # Alpha hosts Gamma: handicap -10.0, actual +14 (24-10) -> home resid +4.0
            (102, 3, "Alpha State", "Gamma U", 1, 3, 24, 10, -10.0, 0, "final", 0.60, -0.60),
            # Alpha hosts Beta: handicap -4.0, actual +6 (20-14) -> home resid +2.0
            (102, 4, "Alpha State", "Beta Tech", 1, 2, 20, 14, -4.0, 0, "final", 0.30, -0.30),

            # --- CFB 2020 (season 103) ---
            # Beta hosts Alpha: handicap +5.0 (Beta underdog), Beta wins 27-20 (+7) -> Beta home resid +12.0, HOME UPSET!
            (103, 1, "Beta Tech", "Alpha State", 2, 1, 27, 20, 5.0, 0, "final", 2.10, -2.10),
            # Alpha hosts Beta: handicap -8.0, actual +2 (17-15) -> home resid -6.0, away resid +6.0
            (103, 2, "Alpha State", "Beta Tech", 1, 2, 17, 15, -8.0, 0, "final", -0.80, 0.80),

            # --- CFB 2021 (season 104, active) ---
            # Gamma hosts Alpha: handicap +6.0 (expected -6.0), actual +3 (24-21) -> home resid +9.0, HOME UPSET!
            (104, 1, "Gamma U", "Alpha State", 3, 1, 24, 21, 6.0, 0, "final", 1.70, -1.70),

            # --- CBB 2005 (season 201, pre-2008 empty home_courts) ---
            (201, 1, "Jayhawks", "Blue Devils", 12, 11, 80, 70, -4.0, 0, "final", 1.10, -1.10),

            # --- CBB 2020 (season 202) ---
            (202, 1, "Jayhawks", "Wildcats", 12, 13, 85, 70, -8.0, 0, "final", 1.40, -1.40),
            (202, 2, "Blue Devils", "Eagles", 11, 14, 78, 72, -10.0, 0, "final", -0.70, 0.70),
            # Neutral CBB game: MUST NOT pollute home/away splits!
            (202, 3, "Jayhawks", "Blue Devils", 12, 11, 90, 60, -2.0, 1, "final", 4.00, -4.00),

            # --- CBB 2021 (season 203) ---
            (203, 1, "Jayhawks", "Blue Devils", 12, 11, 82, 70, -5.0, 0, "final", 1.30, -1.30),
            (203, 2, "Eagles", "Wildcats", 14, 13, 74, 71, 6.0, 0, "final", 2.00, -2.00),  # Home upset!
        ]
        con.executemany(
            "INSERT INTO games(season_id, week, home_school, away_school, home_program_id, away_program_id, "
            "home_score, away_score, home_handicap, home_handicap_num, neutral_site, status, "
            "home_cors_delta, away_cors_delta) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (sid, wk, hs, aws, hpid, apid, sc_h, sc_a,
                 None if hc is None else f"{hc:.2f}", hc, neut, status, hd, ad)
                for sid, wk, hs, aws, hpid, apid, sc_h, sc_a, hc, neut, status, hd, ad in games
            ],
        )

        build_impact_index(con)
        build_venue_index(con)
    return {"alpha": 1, "beta": 2, "gamma": 3, "blue": 11, "jayhawks": 12, "wildcats": 13, "eagles": 14}


class HomeAdvantageAtlasTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db_path = self.root / "sportsrank.sqlite3"
        self.assets_dir = self.root / "website"
        (self.assets_dir / "cfb/assets").mkdir(parents=True, exist_ok=True)
        (self.assets_dir / "cfb/assets/record-book.css").write_text("body {}", encoding="utf-8")
        self.pids = _build_synthetic_db(self.db_path)
        self.app = create_app(self.db_path, self.assets_dir)

    def tearDown(self):
        self.app.close()
        self._tmp.cleanup()

    def _get(self, path: str, expected: int = 200):
        code, headers, body = _wsgi_call(self.app, path)
        self.assertEqual(code, expected, path)
        return headers, body.decode("utf-8")

    def test_neutral_games_never_enter_home_or_away_buckets(self):
        con = self.app._db()
        # CFB 2018 (season 101):
        # Alpha non-neutral home: 2 games (vs Beta +14/-6 => resid +8, delta +1.2; vs Gamma +3/+4 => resid +7, delta +1.8, upset)
        # Alpha non-neutral away: 1 game (at Beta +7/-3 => away resid +10, delta +1.5)
        # Alpha neutral: 2 games (beat Beta 35-7, lost to Gamma 20-21) -> neut_g=2, neut_w=1, neut_l=1
        alpha_2018 = con.execute(
            "SELECT * FROM program_venue_seasons WHERE sport_id=1 AND year=2018 AND program_id=1"
        ).fetchone()
        self.assertEqual((alpha_2018["home_g"], alpha_2018["home_w"], alpha_2018["home_l"], alpha_2018["home_t"]), (2, 2, 0, 0))
        self.assertEqual((alpha_2018["away_g"], alpha_2018["away_w"], alpha_2018["away_l"], alpha_2018["away_t"]), (1, 1, 0, 0))
        self.assertEqual((alpha_2018["neut_g"], alpha_2018["neut_w"], alpha_2018["neut_l"], alpha_2018["neut_t"]), (2, 1, 1, 0))
        self.assertAlmostEqual(alpha_2018["home_resid_sum"], 15.0)
        self.assertEqual(alpha_2018["home_resid_n"], 2)
        self.assertAlmostEqual(alpha_2018["away_resid_sum"], 10.0)
        self.assertEqual(alpha_2018["away_resid_n"], 1)
        self.assertAlmostEqual(alpha_2018["home_delta_sum"], 3.0)  # +9.0 neutral delta excluded!
        self.assertAlmostEqual(alpha_2018["away_delta_sum"], 1.5)  # -5.0 neutral delta excluded!
        self.assertEqual(alpha_2018["home_upsets"], 1)

        # Gamma 2018 had a neutral upset over Alpha (+10 dog win), which MUST NOT count as home_upsets.
        gamma_2018 = con.execute(
            "SELECT * FROM program_venue_seasons WHERE sport_id=1 AND year=2018 AND program_id=3"
        ).fetchone()
        self.assertEqual(gamma_2018["home_g"], 0)
        self.assertEqual((gamma_2018["neut_g"], gamma_2018["neut_w"]), (1, 1))
        self.assertEqual(gamma_2018["home_upsets"], 0)

        # Season summary for CFB 2018: 3 non-neutral rated games, 2 neutral rated games (cancelled & scheduled excluded).
        svs_2018 = con.execute("SELECT * FROM season_venue_summary WHERE sport_id=1 AND year=2018").fetchone()
        self.assertEqual((svs_2018["home_games"], svs_2018["home_wins"], svs_2018["home_ties"]), (3, 2, 0))
        self.assertEqual(svs_2018["neutral_games"], 2)
        # Non-neutral home margins: +14, +3, -7 -> sum = 10, avg = 10/3
        self.assertAlmostEqual(svs_2018["avg_home_margin"], 10.0 / 3.0)
        # Non-neutral home residuals: +8, +7, -10 -> sum = 5, avg = 5/3
        self.assertAlmostEqual(svs_2018["avg_residual"], 5.0 / 3.0)

    def test_push_and_upset_sign_conventions(self):
        con = self.app._db()
        # CFB 2019 Alpha home games:
        # 1) vs Beta: margin +7, handicap -7.0 -> resid 0.0 (push: counts in home_resid_n, excluded from home_cover_n)
        # 2) vs Gamma: margin +14, handicap -10.0 -> resid +4.0 (cover)
        # 3) vs Beta: margin +6, handicap -4.0 -> resid +2.0 (cover)
        row = con.execute(
            "SELECT * FROM program_venue_seasons WHERE sport_id=1 AND year=2019 AND program_id=1"
        ).fetchone()
        self.assertEqual(row["home_resid_n"], 3)
        self.assertAlmostEqual(row["home_resid_sum"], 6.0)
        self.assertEqual((row["home_covers"], row["home_cover_n"]), (2, 2))

        # Beta 2018 hosted Alpha as -3.0 favorite and lost 10-17 -> away upset, NOT Beta home upset.
        beta_2018 = con.execute(
            "SELECT * FROM program_venue_seasons WHERE sport_id=1 AND year=2018 AND program_id=2"
        ).fetchone()
        self.assertEqual(beta_2018["home_upsets"], 0)
        # Beta 2020 hosted Alpha as +5.0 underdog and won 27-20 -> Beta home upset = 1!
        beta_2020 = con.execute(
            "SELECT * FROM program_venue_seasons WHERE sport_id=1 AND year=2020 AND program_id=2"
        ).fetchone()
        self.assertEqual(beta_2020["home_upsets"], 1)

    def test_home_courts_ranks_and_deltas_match_fixtures(self):
        # 2021 CBB (hfa=3.20): Jayhawks 4.80 (+1.60, #1), Blue Devils 4.20 (+1.00, #2),
        # Wildcats 4.20 (+1.00, #2), Eagles 2.00 (−1.20, #4).
        _, html_text = self._get("/cbb/home-advantage?season=2021&min_games=1")
        page = html.fromstring(html_text)
        rows = _cell_rows(page, "home-courts")
        self.assertEqual(
            [(r[0], r[1], r[3], r[4]) for r in rows],
            [
                ("1", "Jayhawks", "+4.80", "+1.60"),
                ("2", "Blue Devils", "+4.20", "+1.00"),
                ("2", "Wildcats", "+4.20", "+1.00"),
                ("4", "Eagles", "+2.00", "−1.20"),
            ],
        )

        # Filtering by ACC keeps true D-I ranks (#2 Blue Devils, #4 Eagles).
        _, acc_html = self._get("/cbb/home-advantage?season=2021&conference=acc&min_games=1")
        acc_rows = _cell_rows(html.fromstring(acc_html), "home-courts")
        self.assertEqual(
            [(r[0], r[1], r[3], r[4]) for r in acc_rows],
            [("2", "Blue Devils", "+4.20", "+1.00"), ("4", "Eagles", "+2.00", "−1.20")],
        )

        # Multi-season career average across 2020–2021:
        # Jayhawks: avg(5.10, 4.80) = 4.95, avg delta (+1.60, +1.60) = +1.60
        # Blue Devils: avg(4.50, 4.20) = 4.35, avg delta (+1.00, +1.00) = +1.00
        # Wildcats: avg(3.50, 4.20) = 3.85, avg delta (0.00, +1.00) = +0.50
        # Eagles: avg(2.30, 2.00) = 2.15, avg delta (-1.20, -1.20) = -1.20
        _, era_html = self._get("/cbb/home-advantage?era=2020-2021&min_games=1")
        era_rows = _cell_rows(html.fromstring(era_html), "home-courts")
        self.assertEqual(
            [(r[0], r[1], r[2], r[3], r[4]) for r in era_rows],
            [
                ("1", "Jayhawks", "2", "+4.95", "+1.60"),
                ("2", "Blue Devils", "2", "+4.35", "+1.00"),
                ("3", "Wildcats", "2", "+3.85", "+0.50"),
                ("4", "Eagles", "2", "+2.15", "−1.20"),
            ],
        )

    def test_additive_era_rollup_matches_raw_game_level_averages(self):
        con = self.app._db()
        # Compare 2018-2020 CFB Alpha home residual against raw game-level calculation in Python!
        # 2018: +8.0, +7.0 (2 games, sum 15.0)
        # 2019: 0.0, +4.0, +2.0 (3 games, sum 6.0)
        # 2020: -6.0 (1 game, sum -6.0)
        # Total = 15.0 / 6 = +2.50 (whereas unweighted average of season means (7.5 + 2.0 - 6.0)/3 = +1.17!)
        raw_resids = [
            (g["home_score"] - g["away_score"]) + g["home_handicap_num"]
            for g in con.execute(
                "SELECT g.* FROM games g JOIN seasons sn USING(season_id) "
                "WHERE sn.sport_id=1 AND sn.year BETWEEN 2018 AND 2020 "
                "AND g.home_program_id=1 AND g.neutral_site=0 AND g.status!='cancelled' "
                "AND g.home_score IS NOT NULL AND g.home_handicap_num IS NOT NULL"
            )
        ]
        expected_avg = sum(raw_resids) / len(raw_resids)
        self.assertAlmostEqual(expected_avg, 2.50)

        _, html_text = self._get("/cfb/home-advantage?era=2018-2020&min_games=1")
        page = html.fromstring(html_text)
        fort_rows = _cell_rows(page, "fortresses")
        alpha_row = next(r for r in fort_rows if r[1] == "Alpha State")
        # Rank, Team, Conf, Home W-L, Home vs CORS, Home cover %, Home Δ CORS, Home upsets, Away W-L, Neutral W-L
        self.assertEqual(alpha_row[3], "6–0")
        self.assertEqual(alpha_row[4], "+2.50")
        self.assertEqual(alpha_row[5], "80.0% (4–1)")  # 4 covers, 1 loss (2020), 1 push excluded
        self.assertEqual(alpha_row[6], "+3.10")        # 1.2 + 1.8 + 0.0 + 0.6 + 0.3 - 0.8 = +3.10
        self.assertEqual(alpha_row[7], "1")
        self.assertEqual(alpha_row[8], "1–1")
        self.assertEqual(alpha_row[9], "1–1")

        # Also check Era summary table game-weighted averages and sort values for 2010s (2018 + 2019):
        # 2018 non-neutral rated games: 3 (margins +14, +3, -7 -> sum 10; wins 2, ties 0; resids +8, +7, -10 -> sum 5)
        # 2019 non-neutral rated games: 4 (margins +7, 0, +14, +6 -> sum 27; wins 3, ties 1; resids 0, -2, +4, +2 -> sum 4)
        # 2010s combined: 7 games, margin sum 37 => 5.29; wins 5 + 0.5*1 = 5.5 / 7 => 78.6%; resid sum 9 / 7 => +1.29
        _, full_html = self._get("/cfb/home-advantage?min_games=1")
        full_doc = html.fromstring(full_html)
        era_rows = _cell_rows(full_doc, "era-summary")
        row_2010s = next(r for r in era_rows if r[0].startswith("2010s"))
        self.assertEqual(row_2010s[1], "2")      # 2 seasons
        self.assertEqual(row_2010s[2], "7")      # 7 home games
        self.assertEqual(row_2010s[3], "2")      # 2 neutral games
        self.assertEqual(row_2010s[4], "2.65")   # avg(2.50, 2.80)
        self.assertEqual(row_2010s[5], f"{37 / 7:.2f}")
        self.assertEqual(row_2010s[6], f"{100 * 5.5 / 7:.1f}%")
        self.assertEqual(row_2010s[7], f"+{9 / 7:.2f}")
        # Era labels and game counts expose numeric data-sort-value for client-side sorting.
        self.assertEqual(
            full_doc.xpath("//section[@id='era-summary']//tbody/tr/th/@data-sort-value"),
            ["2020", "2010"],
        )
        self.assertEqual(
            full_doc.xpath("//section[@id='era-summary']//tbody/tr/td[2]/@data-sort-value"),
            ["3", "7"],
        )
        self.assertEqual(
            full_doc.xpath("//section[@id='era-summary']//tbody/tr/td[3]/@data-sort-value"),
            ["0", "2"],
        )

    def test_season_home_court_ratings_shows_all_rated_arenas_beyond_50(self):
        with closing(sqlite3.connect(self.db_path)) as con, con:
            for idx in range(60):
                pid = 1000 + idx
                con.execute(
                    "INSERT INTO programs(program_id, sport_id, slug, canonical_name) VALUES (?, 2, ?, ?)",
                    (pid, f"arena-{idx:02d}", f"Arena {idx:02d}"),
                )
                con.execute(
                    "INSERT INTO program_venue_seasons("
                    "sport_id, year, program_id, closed, conference, court_points, "
                    "home_g, home_w, home_l, home_t, away_g, away_w, away_l, away_t, "
                    "neut_g, neut_w, neut_l, neut_t, home_resid_sum, home_resid_n, "
                    "away_resid_sum, away_resid_n, home_covers, home_cover_n, "
                    "away_covers, away_cover_n, home_delta_sum, away_delta_sum, home_upsets"
                    ") VALUES (2, 2021, ?, 0, 'Big Test', ?, 10, 8, 2, 0, 10, 5, 5, 0, "
                    "0, 0, 0, 0, 5.0, 10, 0.0, 10, 6, 10, 5, 10, 1.0, 0.0, 0)",
                    (pid, 1.0 + idx * 0.05),
                )
            # Also seed >1,000 games in one decade to verify comma-grouped counts keep numeric data-sort-value.
            con.execute(
                "UPDATE season_venue_summary SET home_games = 42315, neutral_games = 1450 "
                "WHERE sport_id = 2 AND year = 2021"
            )

        # Overview caps at top 25 and links to the full season table.
        _, overview_html = self._get("/cbb/home-advantage")
        overview_doc = html.fromstring(overview_html)
        self.assertEqual(len(_cell_rows(overview_doc, "home-courts")), 25)
        self.assertIn("/cbb/home-advantage?season=2021", overview_doc.xpath("//section[@id='home-courts']//a/@href"))
        # Era summary preserves raw numeric data-sort-value on comma-grouped counts.
        era_tr = overview_doc.xpath("//section[@id='era-summary']//tbody/tr")[0]
        self.assertEqual(era_tr.xpath("td[2]/@data-sort-value"), ["42317"])
        self.assertEqual(era_tr.xpath("td[2]/text()"), ["42,317"])
        self.assertEqual(era_tr.xpath("td[3]/@data-sort-value"), ["1451"])
        self.assertEqual(era_tr.xpath("td[3]/text()"), ["1,451"])

        # Full-season view must show all 64 rated arenas (4 base + 60 added), never truncated at 50.
        _, full_season_html = self._get("/cbb/home-advantage?season=2021")
        full_season_doc = html.fromstring(full_season_html)
        self.assertIn("across 64 rated arenas", full_season_html)
        self.assertEqual(len(_cell_rows(full_season_doc, "home-courts")), 64)

    def test_graceful_degradation_empty_home_courts_and_missing_tables(self):
        # 1) CFB has no home_courts: renders cleanly without #home-courts section.
        _, cfb_html = self._get("/cfb/home-advantage?min_games=1")
        cfb_doc = html.fromstring(cfb_html)
        self.assertFalse(cfb_doc.xpath("//section[@id='home-courts']"))
        self.assertTrue(cfb_doc.xpath("//section[@id='fortresses']"))
        self.assertTrue(cfb_doc.xpath("//section[@id='road-warriors']"))
        self.assertTrue(cfb_doc.xpath("//section[@id='over-time']"))

        # 2) Pre-2008 CBB season (2005) has empty home_courts: renders cleanly with fallback notice.
        _, cbb_2005 = self._get("/cbb/home-advantage?season=2005&min_games=1")
        self.assertIn("Per-arena CORS home-court estimates are unavailable", cbb_2005)
        self.assertIn("Jayhawks", cbb_2005)

        # 3) Missing v17 tables on an older serving DB: routes still return 200 and helpers degrade to "".
        old_db = self.root / "legacy.sqlite3"
        old_db.write_bytes(self.db_path.read_bytes())
        with closing(sqlite3.connect(old_db)) as con, con:
            con.execute("DROP TABLE season_venue_summary")
            con.execute("DROP TABLE program_venue_seasons")
            con.execute("DELETE FROM home_courts")
        legacy_app = create_app(old_db, self.assets_dir)
        self.addCleanup(legacy_app.close)
        self.assertFalse(has_venue_tables(legacy_app._db()))
        self.assertEqual(career_venue_summary(legacy_app._db(), "cfb", 1), "")
        self.assertEqual(home_court_badge(legacy_app._db(), "cbb", "jayhawks", 12, 2021), "")

        for route in ("/cfb/home-advantage", "/cbb/home-advantage", "/cfb/teams/alpha", "/cbb/teams/jayhawks/2021"):
            code, _, body = _wsgi_call(legacy_app, route)
            self.assertEqual(code, 200, route)
            text = body.decode("utf-8")
            if route.endswith("/home-advantage"):
                self.assertIn("not available in this database release", text)

    def test_helpers_integrate_into_team_pages(self):
        con = self.app._db()
        badge = home_court_badge(con, "cbb", "jayhawks", 12, 2021)
        self.assertIn("Home court: +4.80 pts · #1", badge)
        self.assertIn('href="/cbb/home-advantage?team=jayhawks"', badge)
        self.assertEqual(home_court_badge(con, "cfb", "alpha", 1, 2021), "")
        self.assertEqual(home_court_badge(con, "cbb", "jayhawks", 12, 2005), "")

        # CBB team-season page renders the badge with the link.
        _, cbb_team_season = self._get("/cbb/teams/jayhawks/2021")
        self.assertIn("Home court: +4.80 pts · #1", cbb_team_season)
        self.assertIn('href="/cbb/home-advantage?team=jayhawks"', cbb_team_season)

        # Program history pages render career_venue_summary.
        summary = career_venue_summary(con, "cfb", 1)
        self.assertIn("Career venue splits", summary)
        self.assertIn("6–0", summary)
        self.assertIn("+2.50 vs. CORS", summary)
        self.assertIn('href="/cfb/home-advantage?team=alpha"', summary)

        _, cfb_history = self._get("/cfb/teams/alpha")
        self.assertIn("Career venue splits", cfb_history)
        self.assertIn('href="/cfb/home-advantage?team=alpha"', cfb_history)

    def test_svg_charts_accessibility_and_xss_safety(self):
        for sport in ("cfb", "cbb"):
            with self.subTest(sport=sport):
                _, html_text = self._get(f"/{sport}/home-advantage?min_games=1")
                doc = html.fromstring(html_text)
                svgs = doc.xpath("//section[@id='over-time']//figure[@class='rank-trend']/svg")
                self.assertEqual(len(svgs), 2)
                for svg in svgs:
                    self.assertEqual(svg.get("role"), "img")
                    self.assertTrue(svg.get("aria-label"))
                    self.assertTrue(svg.xpath("string(title)"))
                    self.assertTrue(svg.xpath("string(desc)"))
                # No hardcoded light-only inline color styles.
                self.assertNotIn("color:#000", html_text)
                self.assertNotIn("background:#fff", html_text)

        # XSS & invalid filter payloads must be safely escaped and return 200.
        payload = "<script>alert(1)</script>"
        for qs in (
            f"team={payload}",
            f"era={payload}",
            f"conference={payload}",
            f"season={payload}&min_games={payload}",
        ):
            with self.subTest(qs=qs):
                _, body = self._get(f"/cfb/home-advantage?{qs}")
                self.assertNotIn("<script>alert(1)</script>", body)

        # Team view with valid team slug renders season-by-season splits.
        _, team_body = self._get("/cbb/home-advantage?team=jayhawks")
        team_doc = html.fromstring(team_body)
        self.assertTrue(team_doc.xpath("//section[@id='team-summary']"))
        self.assertEqual(len(_cell_rows(team_doc, "team-seasons")), 3)

    def test_routes_metadata_masthead_and_sitemap(self):
        for sport in ("cfb", "cbb"):
            with self.subTest(sport=sport):
                path = f"/{sport}/home-advantage"
                headers, body = self._get(path)
                self.assertTrue(headers["Content-Type"].startswith("text/html"))
                doc = html.fromstring(body)
                self.assertEqual(
                    doc.xpath("//head/link[@rel='canonical']/@href"),
                    [f"https://sportsrank.top{path}"],
                )
                self.assertTrue(doc.xpath("string(//head/meta[@name='description']/@content)"))
                self.assertEqual(doc.xpath("//header//a[@aria-current='page']/@href"), [path])

                # Trailing slash redirects cleanly; HEAD returns empty body.
                code, redir_headers, _ = _wsgi_call(self.app, path + "/")
                self.assertEqual((code, redir_headers["Location"]), (301, path))
                h_code, _, h_body = _wsgi_call(self.app, path, method="HEAD")
                self.assertEqual((h_code, h_body), (200, b""))

        _, sitemap_body = self._get("/sitemap.xml")
        ns = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
        locs = {el.text for el in ElementTree.fromstring(sitemap_body).findall(f"{ns}url/{ns}loc")}
        self.assertIn("https://sportsrank.top/cfb/home-advantage", locs)
        self.assertIn("https://sportsrank.top/cbb/home-advantage", locs)


if __name__ == "__main__":
    unittest.main()
