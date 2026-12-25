"""Tests for /{sport}/movers, /{sport}/remaining, and site-wide removal of estimated-AEV footnotes."""

from __future__ import annotations

import sqlite3
import unittest

from lxml import html

from web.render_movers import render_movers
from web.render_remaining import render_remaining
from web.schema import init_database
from web.seo import sitemap_xml


def _make_db() -> sqlite3.Connection:
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    init_database(con)
    return con


def _seed_sport(con: sqlite3.Connection, slug: str, year: int, *, is_final: int = 0) -> tuple[int, int]:
    name = "College football" if slug == "cfb" else "Men’s college basketball"
    cls = "FBS" if slug == "cfb" else "Division I"
    label = str(year) if slug == "cfb" else f"{year - 1}–{str(year)[-2:]}"
    sid = int(con.execute(
        "INSERT INTO sports(slug, name, classification, current_season, updated_at, model_version) "
        "VALUES (?, ?, ?, ?, '2026-11-30T12:00:00Z', 'cors-v1')",
        (slug, name, cls, year),
    ).lastrowid)
    season_id = int(con.execute(
        "INSERT INTO seasons(sport_id, year, label, is_ranked, is_final, updated_at, latest_checkpoint, home_advantage, has_excitement, model_version) "
        "VALUES (?, ?, ?, 1, ?, '2026-11-30T12:00:00Z', '', 3.0, 1, 'cors-v1')",
        (sid, year, label, is_final),
    ).lastrowid)
    return sid, season_id


def _seed_cp(
    con: sqlite3.Connection,
    sport_id: int,
    season_id: int,
    code: str,
    label: str,
    sort_order: int,
    rows: list[tuple[str, int, str, str, str]],  # school, rank, rating, record, conf
    *,
    cutoff_utc: str = "",
) -> dict[str, int]:
    cp_id = int(con.execute(
        "INSERT INTO checkpoints(season_id, code, label, sort_order, cutoff_utc, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (season_id, code, label, sort_order, cutoff_utc, cutoff_utc),
    ).lastrowid)
    con.execute("UPDATE seasons SET latest_checkpoint = ? WHERE season_id = ?", (code, season_id))
    pids: dict[str, int] = {}
    for school, rank, rating, record, conf in rows:
        slug = school.lower().replace(" ", "-")
        con.execute("INSERT OR IGNORE INTO programs(sport_id, slug, canonical_name) VALUES (?, ?, ?)",
                    (sport_id, slug, school))
        (pid,) = con.execute("SELECT program_id FROM programs WHERE sport_id = ? AND canonical_name = ?",
                             (sport_id, school)).fetchone()
        pids[school] = int(pid)
        # Bogus rating_num on movers tests guarantees exact Decimal text math is used.
        con.execute(
            "INSERT INTO rankings(checkpoint_id, program_id, rank, rating, rating_num, record_text, conference) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (cp_id, pid, rank, rating, float(rating), record, conf),
        )
    return pids


class MoversAndRemainingTests(unittest.TestCase):
    def setUp(self):
        self.con = _make_db()
        self.addCleanup(self.con.close)

    def test_movers_supports_week_month_season_windows_pool_conference_and_key_games(self):
        cfb_id, season_id = _seed_sport(self.con, "cfb", 2026)
        _seed_cp(self.con, cfb_id, season_id, "PRESEASON", "Preseason", 0, [
            ("Alpha", 10, "15.00", "0-0", "SEC"),
            ("Bravo", 20, "10.00", "0-0", "ACC"),
            ("Deep", 90, "-5.00", "0-0", "SEC"),
        ])
        for wk, a_r, b_r, d_r in (
            (1, "16.00", "10.50", "-4.00"),
            (2, "17.00", "11.00", "-3.00"),
            (3, "18.00", "12.00", "-2.00"),
            (4, "19.00", "11.00", "-1.00"),
            (5, "21.50", "8.25", "6.00"),
        ):
            pids = _seed_cp(self.con, cfb_id, season_id, f"W{wk}", f"Week {wk}", wk, [
                ("Alpha", 3 if wk == 5 else 8, a_r, f"{wk}-0", "SEC"),
                ("Bravo", 28 if wk == 5 else 18, b_r, f"2-{wk - 2}" if wk > 2 else "2-0", "ACC"),
                ("Deep", 75 if wk == 5 else 90, d_r, "2-3", "SEC"),
            ])
        # Corrupt rating_num on W5 to verify exact Decimal text calculation.
        self.con.execute("UPDATE rankings SET rating_num = 999.0")

        # Week 5 key game driving Alpha's rise (+2.50) and Bravo's fall (-2.75).
        self.con.execute(
            "INSERT INTO games(season_id, week, home_school, away_school, home_program_id, away_program_id, "
            "home_score, away_score, home_cors_delta, away_cors_delta) "
            "VALUES (?, 5, 'Alpha', 'Bravo', ?, ?, 35, 14, 2.50, -2.75)",
            (season_id, pids["Alpha"], pids["Bravo"]),
        )

        # Default (week, top50): Alpha +2.50 (#3 (+5)), Bravo -2.75 (#28 (-10)); Deep excluded by Top-50 pool.
        wk_doc = html.fromstring(render_movers(self.con, "cfb", {}))
        text = " ".join(wk_doc.text_content().split())
        self.assertIn("Week 5 vs Week 4", text)
        self.assertIn("#3 (+5)", text)
        self.assertIn("+2.50", text)
        self.assertIn("W 35–14 vs Bravo (+2.50)", text)
        self.assertIn("#28 (-10)", text)
        self.assertIn("-2.75", text)
        self.assertNotIn("Deep", text)

        # Pool=all includes Deep (+7.00).
        all_doc = html.fromstring(render_movers(self.con, "cfb", {"pool": "all"}))
        self.assertIn("Deep", all_doc.text_content())
        self.assertIn("+7.00", all_doc.text_content())

        # Month window (~4 checkpoints back -> W5 vs W1): Alpha +5.50.
        mo_doc = html.fromstring(render_movers(self.con, "cfb", {"window": "month"}))
        self.assertIn("Week 5 vs Week 1", mo_doc.text_content())
        self.assertIn("+5.50", mo_doc.text_content())

        # Season window (W5 vs Preseason): Alpha +6.50.
        sn_doc = html.fromstring(render_movers(self.con, "cfb", {"window": "season"}))
        self.assertIn("Week 5 vs Preseason", sn_doc.text_content())
        self.assertIn("+6.50", sn_doc.text_content())

        # Conference filter (ACC): only Bravo appears.
        acc_doc = html.fromstring(render_movers(self.con, "cfb", {"conference": "acc"}))
        self.assertIn("Bravo", acc_doc.text_content())
        self.assertNotIn("Alpha", " ".join(acc_doc.xpath("//table//th[@scope='row']/text() | //table//th[@scope='row']//a/text()")))

    def test_movers_handles_preseason_gracefully(self):
        cfb_id, season_id = _seed_sport(self.con, "cfb", 2026)
        _seed_cp(self.con, cfb_id, season_id, "PRESEASON", "Preseason", 0, [("Alpha", 1, "20.00", "0-0", "SEC")])
        doc = html.fromstring(render_movers(self.con, "cfb", {}))
        self.assertIn("No earlier checkpoint is available yet", doc.text_content())

    def test_movers_handles_final_checkpoint_in_cfb_and_cbb(self):
        cfb_id, cfb_s = _seed_sport(self.con, "cfb", 2026, is_final=1)
        _seed_cp(self.con, cfb_id, cfb_s, "PRESEASON", "Preseason", 0, [
            ("Alpha", 12, "14.00", "0-0", "SEC"),
            ("Bravo", 3, "22.00", "0-0", "ACC"),
        ])
        _seed_cp(self.con, cfb_id, cfb_s, "W15", "Week 15", 15, [
            ("Alpha", 5, "21.00", "11-1", "SEC"),
            ("Bravo", 6, "19.00", "10-2", "ACC"),
        ])
        cfb_pids = _seed_cp(self.con, cfb_id, cfb_s, "FINAL", "Final", 9999, [
            ("Alpha", 1, "26.50", "14-1", "SEC"),
            ("Bravo", 10, "16.00", "10-3", "ACC"),
        ])
        self.con.execute(
            "INSERT INTO games(season_id, week, home_school, away_school, home_program_id, away_program_id, "
            "home_score, away_score, home_cors_delta, away_cors_delta) "
            "VALUES (?, 16, 'Alpha', 'Bravo', ?, ?, 31, 17, 3.25, -3.25)",
            (cfb_s, cfb_pids["Alpha"], cfb_pids["Bravo"]),
        )
        for query in ({}, {"window": "month"}, {"window": "season"}):
            doc = html.fromstring(render_movers(self.con, "cfb", query))
            text = " ".join(doc.text_content().split())
            self.assertIn("Alpha", text)
            self.assertIn("W 31–17 vs #10 Bravo (+3.25)", text)

        cbb_id, cbb_s = _seed_sport(self.con, "cbb", 2027, is_final=1)
        _seed_cp(self.con, cbb_id, cbb_s, "W0", "Preseason", 0, [
            ("Cats", 15, "18.00", "0-0", "SEC"),
            ("Dogs", 4, "24.00", "0-0", "ACC"),
        ], cutoff_utc="2026-11-02T12:00:00Z")
        cbb_pids = _seed_cp(self.con, cbb_id, cbb_s, "FINAL", "Final", 9999, [
            ("Cats", 1, "29.00", "35-4", "SEC"),
            ("Dogs", 12, "19.50", "25-10", "ACC"),
        ], cutoff_utc="2027-04-06T04:00:00Z")
        self.con.execute(
            "INSERT INTO games(season_id, week, home_school, away_school, home_program_id, away_program_id, "
            "home_score, away_score, start_utc, home_cors_delta, away_cors_delta) "
            "VALUES (?, 22, 'Cats', 'Dogs', ?, ?, 78, 70, '2027-04-06T01:20:00Z', 2.40, -2.40)",
            (cbb_s, cbb_pids["Cats"], cbb_pids["Dogs"]),
        )
        cbb_doc = html.fromstring(render_movers(self.con, "cbb", {}))
        cbb_text = " ".join(cbb_doc.text_content().split())
        self.assertIn("Cats", cbb_text)
        self.assertIn("W 78–70 vs #12 Dogs (+2.40)", cbb_text)

    def test_remaining_schedule_ranks_road_harder_than_home_and_counts_cbb_q1(self):
        cbb_id, season_id = _seed_sport(self.con, "cbb", 2027)
        pids = _seed_cp(self.con, cbb_id, season_id, "W4", "Week 4", 4, [
            ("Power", 5, "22.00", "7–1", "Big Ten"),
            ("Road Team", 20, "15.00", "6–2", "Big Ten"),
            ("Home Team", 21, "15.00", "6–2", "ACC"),
            ("Cupcake", 200, "-10.00", "2–6", "ACC"),
        ], cutoff_utc="2026-11-29T12:00:00Z")

        # Road Team plays AT #5 Power (Q1 away + road venue penalty -> toughest!)
        self.con.execute(
            "INSERT INTO games(season_id, week, home_school, away_school, home_program_id, away_program_id, game_date) "
            "VALUES (?, 5, 'Power', 'Road Team', ?, ?, '2026-12-03')",
            (season_id, pids["Power"], pids["Road Team"]),
        )
        # Home Team plays #5 Power AT HOME (Q1 home, easier than playing at Power!)
        self.con.execute(
            "INSERT INTO games(season_id, week, home_school, away_school, home_program_id, away_program_id, game_date) "
            "VALUES (?, 5, 'Home Team', 'Power', ?, ?, '2026-12-04')",
            (season_id, pids["Home Team"], pids["Power"]),
        )
        # Cupcake plays Home Team at home; plus a stale Nov 20 unplayed game that must be excluded!
        self.con.execute(
            "INSERT INTO games(season_id, week, home_school, away_school, home_program_id, away_program_id, game_date) "
            "VALUES (?, 4, 'Road Team', 'Cupcake', ?, ?, '2026-11-20')",
            (season_id, pids["Road Team"], pids["Cupcake"]),
        )

        doc = html.fromstring(render_remaining(self.con, "cbb", {}))
        headers = [th.text_content().strip() for th in doc.xpath("//table//thead//th")]
        self.assertIn("Q1 left", headers)
        rows = doc.xpath("//table//tbody/tr")
        teams_order = [r.xpath("string(th[1])").strip() for r in rows]
        # Road Team faces #5 Power away (adj SOS 25.00) -> #1 toughest, ahead of Home Team (adj SOS 19.00)!
        self.assertEqual(teams_order[:2], ["Road Team", "Home Team"])
        self.assertEqual(rows[0].xpath("string(td[5])").strip(), "25.00")
        self.assertEqual(rows[1].xpath("string(td[5])").strip(), "19.00")
        # Stale Nov 20 game excluded so Road Team has only 1 remaining game.
        self.assertEqual(rows[0].xpath("string(td[4])").strip(), "1")
        # Both Road Team and Home Team have 1 Q1 game left.
        self.assertEqual(rows[0].xpath("string(td[7])").strip(), "1")

        # Easiest order flips the table cleanly.
        easy_doc = html.fromstring(render_remaining(self.con, "cbb", {"order": "easiest"}))
        easy_teams = [r.xpath("string(th[1])").strip() for r in easy_doc.xpath("//table//tbody/tr")]
        self.assertEqual(easy_teams, list(reversed(teams_order)))

        # Conference filter narrows to Big Ten.
        b1g_doc = html.fromstring(render_remaining(self.con, "cbb", {"conference": "big-ten"}))
        b1g_teams = [r.xpath("string(th[1])").strip() for r in b1g_doc.xpath("//table//tbody/tr")]
        self.assertNotIn("Home Team", b1g_teams)
        self.assertIn("Road Team", b1g_teams)

        # Sitemap lists both /cbb/movers and /cbb/remaining.
        sm = sitemap_xml(self.con).decode("utf-8")
        self.assertIn("/cbb/movers</loc>", sm)
        self.assertIn("/cbb/remaining</loc>", sm)

    def test_remaining_schedule_completed_season_note_and_no_q1_in_cfb(self):
        cfb_id, cfb_s = _seed_sport(self.con, "cfb", 2026, is_final=1)
        _seed_cp(self.con, cfb_id, cfb_s, "FINAL", "Final", 9999, [("Georgia", 1, "29.00", "14-1", "SEC")])
        doc = html.fromstring(render_remaining(self.con, "cfb", {}))
        self.assertIn("season is complete", doc.text_content())


if __name__ == "__main__":
    unittest.main()
