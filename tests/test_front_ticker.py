"""Tests for the front-page animated ticker, model report card, Jan–Mar bubble strip,
CBB team-season resume box, and /watch Upset Watch."""

from __future__ import annotations

from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from lxml import html

from web.front_ticker import front_ticker_html
from web.render import render_home, render_program_season
from web.render_brackets import Selection
from web.render_watch import render_watch
from web.schema import init_database
from web.team_sheets import Sheet, TeamSheets


def _make_db() -> sqlite3.Connection:
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    init_database(con)
    return con


def _seed_sport(con: sqlite3.Connection, slug: str, year: int, updated_at: str, *, is_final: int = 0) -> tuple[int, int]:
    if slug == "cfb":
        name, classification, label = "College football", "FBS", str(year)
    else:
        name, classification, label = "Men’s college basketball", "Division I", f"{year - 1}–{str(year)[-2:]}"
    sport_id = int(con.execute(
        "INSERT INTO sports(slug, name, classification, current_season, updated_at, model_version) "
        "VALUES (?, ?, ?, ?, ?, 'cors-v1')",
        (slug, name, classification, year, updated_at),
    ).lastrowid)
    season_id = int(con.execute(
        "INSERT INTO seasons(sport_id, year, label, is_ranked, is_final, updated_at, latest_checkpoint, has_excitement, model_version) "
        "VALUES (?, ?, ?, 1, ?, ?, '', 1, 'cors-v1')",
        (sport_id, year, label, is_final, updated_at),
    ).lastrowid)
    return sport_id, season_id


def _seed_checkpoint(
    con: sqlite3.Connection,
    sport_id: int,
    season_id: int,
    code: str,
    label: str,
    sort_order: int,
    teams: list[tuple[str, int, str]],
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
    for school, rank, rating in teams:
        slug = school.lower().replace(" ", "-")
        con.execute("INSERT OR IGNORE INTO programs(sport_id, slug, canonical_name) VALUES (?, ?, ?)",
                    (sport_id, slug, school))
        (pid,) = con.execute("SELECT program_id FROM programs WHERE sport_id = ? AND canonical_name = ?",
                             (sport_id, school)).fetchone()
        pids[school] = int(pid)
        con.execute(
            "INSERT INTO rankings(checkpoint_id, program_id, rank, rating, rating_num, record_text, conference) "
            "VALUES (?, ?, ?, ?, ?, '8–2', 'Conf')",
            (cp_id, pid, rank, rating, float(rating)),
        )
    return pids


class FrontTickerAndExtrasTests(unittest.TestCase):
    def setUp(self):
        self.con = _make_db()
        self.addCleanup(self.con.close)

    def test_ticker_cross_sport_grade_spotlight_ranked_finals_and_no_provisional_spreads(self):
        cfb_id, cfb_s = _seed_sport(self.con, "cfb", 2026, "2026-11-30T12:00:00+00:00")
        cbb_id, cbb_s = _seed_sport(self.con, "cbb", 2027, "2026-11-29T00:35:00+00:00")

        _seed_checkpoint(self.con, cfb_id, cfb_s, "W13", "Week 13", 13, [
            ("Georgia", 1, "29.00"), ("Alabama", 4, "25.00"), ("Auburn", 40, "10.00"),
        ])
        _seed_checkpoint(self.con, cbb_id, cbb_s, "LIVE", "Live", 9990, [
            ("Duke", 2, "23.00"), ("Kansas", 5, "21.00"), ("Stale A", 6, "20.00"),
            ("Low A", 262, "-10.00"), ("Low B", 259, "-9.50"),
        ], cutoff_utc="2026-11-29T00:35:00+00:00")

        # Upcoming CFB Week 14: Friday game (Dec 4, BEV 35.0) + Saturday game (Dec 5, BEV 60.0).
        # Football spotlight picks the highest BEV in the earliest week (Dec 5, not Friday's lower-BEV game).
        self.con.execute(
            "INSERT INTO games(season_id, week, home_school, away_school, home_handicap, start_utc, game_date, bev) "
            "VALUES (?, 14, 'Florida', 'Alabama', '+6.5', '2026-12-05T00:00:00+00:00', '2026-12-04', 35.0)",
            (cfb_s,),
        )
        self.con.execute(
            "INSERT INTO games(season_id, week, home_school, away_school, home_handicap, start_utc, game_date, bev) "
            "VALUES (?, 14, 'Georgia', 'Alabama', NULL, '2026-12-05T20:00:00+00:00', '2026-12-05', 60.0)",
            (cfb_s,),
        )
        cfb_up_id = self.con.execute("SELECT last_insert_rowid()").fetchone()[0]
        self.con.execute("UPDATE games SET archive_game_id=57 WHERE game_id=?", (cfb_up_id,))
        # Plant a provisional spread — ticker must NOT print it as issued.
        self.con.execute("INSERT INTO provisional_spreads(game_id, home_handicap) VALUES (?, '-7.5')", (cfb_up_id,))

        # Stale football upcoming game whose kickoff passed reference (Nov 30 12:00Z).
        self.con.execute(
            "INSERT INTO games(season_id, week, home_school, away_school, home_handicap, start_utc, game_date, bev) "
            "VALUES (?, 14, 'Auburn', 'Georgia', '+10.5', '2026-11-29T18:00:00+00:00', '2026-11-29', 95.0)",
            (cfb_s,),
        )
        # Stale basketball upcoming game timed AFTER CBB cutoff (Nov 29 00:35Z) but BEFORE reference (Nov 30 12:00Z).
        self.con.execute(
            "INSERT INTO games(season_id, week, home_school, away_school, home_handicap, start_utc, game_date, bev) "
            "VALUES (?, 5, 'Stale A', 'Duke', '-1.5', '2026-11-29T18:00:00+00:00', '2026-11-29', 99.0)",
            (cbb_s,),
        )
        # Future CBB games: Nov 30 (closest date, BEV 60.0) and Dec 1 (later date, higher BEV 80.0).
        # Spotlight must pick the highest BEV on the closest date (Nov 30), not Dec 1!
        self.con.execute(
            "INSERT INTO games(season_id, week, home_school, away_school, home_handicap, start_utc, game_date, bev) "
            "VALUES (?, 5, 'Duke', 'Kansas', '-3.5', '2026-12-01T00:00:00+00:00', '2026-11-30', 60.0)",
            (cbb_s,),
        )
        self.con.execute(
            "INSERT INTO games(season_id, week, home_school, away_school, home_handicap, start_utc, game_date, bev) "
            "VALUES (?, 5, 'Kansas', 'Duke', '-1.0', '2026-12-02T00:00:00+00:00', '2026-12-01', 80.0)",
            (cbb_s,),
        )

        # Undated CFB Week 13 final with estimated AEV (must appear with * and footnote).
        self.con.execute(
            "INSERT INTO games(season_id, week, home_school, away_school, home_score, away_score, aev, aev_estimated, home_cors_delta) "
            "VALUES (?, 13, 'Georgia', 'Auburn', 28, 24, 72.0, 1, 0.45)",
            (cfb_s,),
        )
        # CBB Recent finals (Nov 28 and Nov 27: last 2 dates) + Past week (Nov 24: 3rd date within 7 days).
        self.con.execute(
            "INSERT INTO games(season_id, week, home_school, away_school, home_score, away_score, game_date, aev) "
            "VALUES (?, 4, 'Duke', 'Kansas', 81, 79, '2026-11-28', 55.0)",
            (cbb_s,),
        )
        self.con.execute(
            "INSERT INTO games(season_id, week, home_school, away_school, home_score, away_score, game_date, aev) "
            "VALUES (?, 4, 'Low A', 'Low B', 92, 91, '2026-11-28', 85.0)",
            (cbb_s,),
        )
        self.con.execute(
            "INSERT INTO games(season_id, week, home_school, away_school, home_score, away_score, game_date, aev) "
            "VALUES (?, 4, 'Duke', 'Stale A', 75, 71, '2026-11-27', 58.0)",
            (cbb_s,),
        )
        # CBB Past Week (Nov 24): older ranked final so Past week differs from Recent finals (2 dates).
        self.con.execute(
            "INSERT INTO games(season_id, week, home_school, away_school, home_score, away_score, game_date, aev) "
            "VALUES (?, 4, 'Kansas', 'Duke', 76, 70, '2026-11-24', 68.0)",
            (cbb_s,),
        )

        markup = front_ticker_html(self.con)
        doc = html.fromstring(markup)

        self.assertFalse(doc.xpath("//script"))
        self.assertEqual(doc.xpath("//div[@class='ticker-tabs']/label/text()"), ["Up next", "Recent finals", "Past week"])

        # Rotating spotlight has both sports: CBB closest date (Nov 30, BEV 60.0) first, CFB (Dec 5) second.
        rotator, = doc.xpath("//div[@class='ticker-spotlight-rotator']")
        slides = rotator.xpath("a")
        self.assertEqual(len(slides), 2)
        self.assertIn("#5 Kansas at #2 Duke", " ".join(slides[0].text_content().split()))
        self.assertIn("Duke -3.5", slides[0].text_content())
        self.assertIn("60.0 (A)", slides[0].text_content())
        self.assertIn("#4 Alabama at #1 Georgia", " ".join(slides[1].text_content().split()))
        self.assertIn("60.0 (B)", slides[1].text_content())

        upcoming_panel, = doc.xpath("//div[contains(@class,'ticker-panel-upcoming')]")
        self.assertNotIn("Auburn", upcoming_panel.text_content())
        self.assertNotIn("Stale A", upcoming_panel.text_content())
        self.assertNotIn("-7.5", upcoming_panel.text_content())
        self.assertEqual(slides[1].get("href"), "/cfb/picks/2026/game-57")
        # Fewer than 6 cards -> static track with no clone, while Pause stays available for the rotating spotlight.
        self.assertIn("ticker-panel-static", upcoming_panel.get("class"))
        self.assertFalse(doc.xpath("//div[contains(@class,'ticker-clone')]"))
        self.assertTrue(doc.xpath("//input[@id='ticker-pause']"))

        recent_panel, = doc.xpath("//div[contains(@class,'ticker-panel-recent')]")
        self.assertIn("72.0 (A-)", recent_panel.text_content())
        self.assertNotIn("72.0*", recent_panel.text_content())
        self.assertIn("#2 Duke", recent_panel.text_content())
        self.assertNotIn("Low A", recent_panel.text_content())
        self.assertFalse(doc.xpath("//p[@class='ticker-footnote']"))
        self.assertTrue(doc.xpath("//div[contains(@class,'ticker-panel-week')]"))

    def test_ticker_large_tab_uses_inert_clone_escaping_and_drops_duplicate_past_week(self):
        cbb_id, cbb_s = _seed_sport(self.con, "cbb", 2027, "2026-11-29T12:00:00+00:00")
        teams = [(f"Team & <{i}>", i, f"{25 - i * 0.5:.2f}") for i in range(1, 15)]
        _seed_checkpoint(self.con, cbb_id, cbb_s, "LIVE", "Live", 9990, teams, cutoff_utc="2026-11-29T12:00:00+00:00")

        # 6 upcoming games -> marquee animates with inert clone & Pause toggle.
        for i in range(6):
            self.con.execute(
                "INSERT INTO games(season_id, week, home_school, away_school, home_handicap, start_utc, game_date, bev) "
                "VALUES (?, 5, ?, ?, '-2.5', '2026-11-30T00:00:00+00:00', '2026-11-29', ?)",
                (cbb_s, teams[i * 2][0], teams[i * 2 + 1][0], 50.0 + i),
            )
        # Finals only on one date -> Recent finals and Past week are identical, so Past week tab is omitted.
        self.con.execute(
            "INSERT INTO games(season_id, week, home_school, away_school, home_score, away_score, game_date, aev) "
            "VALUES (?, 4, ?, ?, 80, 75, '2026-11-28', 60.0)",
            (cbb_s, teams[0][0], teams[1][0]),
        )

        markup = front_ticker_html(self.con)
        self.assertNotIn("<1>", markup)
        self.assertIn("Team &amp; &lt;1&gt;", markup)
        doc = html.fromstring(markup)
        self.assertEqual(doc.xpath("//div[@class='ticker-tabs']/label/text()"), ["Up next", "Recent finals"])
        # Single-sport spotlight renders statically (no rotator) while the 6-card tab still animates.
        self.assertFalse(doc.xpath("//div[@class='ticker-spotlight-rotator']"))
        self.assertEqual(len(doc.xpath("//a[@class='ticker-spotlight']")), 1)
        self.assertTrue(doc.xpath("//input[@id='ticker-pause']"))
        clone, = doc.xpath("//div[contains(@class,'ticker-clone')]")
        self.assertEqual(clone.get("aria-hidden"), "true")
        self.assertIn("inert", clone.attrib)
        clone_links = clone.xpath(".//a")
        self.assertEqual(len(clone_links), 6)
        self.assertTrue(all(a.get("tabindex") == "-1" for a in clone_links))

    def test_ticker_hidden_in_offseason(self):
        cfb_id, cfb_s = _seed_sport(self.con, "cfb", 2026, "2026-06-15T12:00:00+00:00", is_final=1)
        cbb_id, cbb_s = _seed_sport(self.con, "cbb", 2026, "2026-06-15T12:00:00+00:00", is_final=1)
        _seed_checkpoint(self.con, cfb_id, cfb_s, "FINAL", "Final", 9999, [("Georgia", 1, "29.00")])
        _seed_checkpoint(self.con, cbb_id, cbb_s, "FINAL", "Final", 9999, [("Duke", 1, "24.00")],
                         cutoff_utc="2026-04-08T12:00:00+00:00")
        self.assertEqual(front_ticker_html(self.con), "")

    def test_weekly_model_report_card_and_jan_mar_bubble_strip_on_front_page(self):
        cfb_id, cfb_s = _seed_sport(self.con, "cfb", 2026, "2027-02-10T12:00:00+00:00", is_final=1)
        cbb_id, cbb_s = _seed_sport(self.con, "cbb", 2027, "2027-02-10T12:00:00+00:00")
        _seed_checkpoint(self.con, cfb_id, cfb_s, "FINAL", "Final", 9999, [("Georgia", 1, "29.00")])
        _seed_checkpoint(self.con, cbb_id, cbb_s, "W14", "Week 14", 14, [("Duke", 1, "24.00")],
                         cutoff_utc="2027-02-10T12:00:00+00:00")

        # Without eval_game_facts rows, report card stays omitted.
        with mock.patch("web.render_brackets.field_selection", return_value=None):
            empty_doc = html.fromstring(render_home(self.con))
        self.assertFalse(empty_doc.xpath("//section[@class='front-report']"))

        # Insert games + eval_game_facts (CFB W12 has market ATS; CFB W13 has no market ATS yet).
        for wk, fav_won, err, ats in [
            (12, 1, 6.0, "Win"), (12, 0, 10.0, "Loss"),
            (13, 1, 8.0, None), (13, 1, 12.0, None), (13, 0, 10.0, None),
        ]:
            gid = self.con.execute(
                "INSERT INTO games(season_id, week, home_school, away_school, home_score, away_score) "
                "VALUES (?, ?, 'A', 'B', 24, 17)", (cfb_s, wk),
            ).lastrowid
            self.con.execute(
                "INSERT INTO eval_game_facts(game_id, sport_id, year, week, season_stage, neutral_site, home_favored, "
                "abs_spread, spread_bucket, pred_win_prob, fav_won, covered_cors, signed_err, abs_err, sq_err, market_ats) "
                "VALUES (?, ?, 2026, ?, 'late', 0, 1, 7.0, '4-10', 0.7, ?, 1, 1.0, ?, ?, ?)",
                (gid, cfb_id, wk, fav_won, err, err * err, ats),
            )

        teams = {
            f"in-{i}": Sheet(f"in-{i}", f"Bubble In {i}", "Conf", 40 + i, 10.0, 0.50 - i * 0.1, 18, 9, ((3, 4), (4, 3), (5, 1), (6, 1)))
            for i in range(1, 5)
        }
        teams.update({
            f"out-{i}": Sheet(f"out-{i}", f"Bubble Out {i}", "Conf", 45 + i, 9.0, -0.10 - i * 0.1, 17, 10, ((2, 5), (4, 3), (5, 1), (6, 1)))
            for i in range(1, 5)
        })
        fake_selection = Selection(
            automatic=(),
            at_large=tuple({"slug": f"in-{i}", "canonical_name": f"Bubble In {i}"} for i in range(1, 5)),
            out=tuple({"slug": f"out-{i}", "canonical_name": f"Bubble Out {i}"} for i in range(1, 5)),
            sheets=TeamSheets(2027, "W14", "Week 14", "2027-02-10T12:00:00+00:00", 9.5, 100, teams),
        )
        with mock.patch("web.render_brackets.field_selection", return_value=fake_selection):
            doc = html.fromstring(render_home(self.con))

        report, = doc.xpath("//section[@class='front-report']")
        text = " ".join(report.text_content().split())
        self.assertIn("Week 13", text)
        self.assertIn("2–1 favorites (66.7%)", text)
        self.assertIn("10.00 pts avg error", text)
        self.assertIn("Week 12 vs. market 1–1", text)

        bubble, = doc.xpath("//section[@class='front-bubble']")
        self.assertIn("Last four in", bubble.text_content())
        self.assertIn("First four out", bubble.text_content())
        self.assertIn("Bubble In 1", bubble.text_content())
        self.assertIn("Bubble Out 1", bubble.text_content())
        self.assertIn("Q1 3–4", bubble.text_content())

        # Outside Jan–Mar (November and April), bubble strip stays hidden.
        for stamp in ("2026-11-29T12:00:00+00:00", "2027-04-01T12:00:00+00:00"):
            with self.subTest(stamp=stamp):
                self.con.execute("UPDATE checkpoints SET cutoff_utc = ? WHERE season_id = ?", (stamp, cbb_s))
                with mock.patch("web.render_brackets.field_selection", return_value=fake_selection):
                    out_doc = html.fromstring(render_home(self.con))
                self.assertFalse(out_doc.xpath("//section[@class='front-bubble']"))

        # Back in March, but once NCAA tournament games exist, bubble strip hides.
        self.con.execute("UPDATE checkpoints SET cutoff_utc = '2027-03-19T12:00:00+00:00' WHERE season_id = ?", (cbb_s,))
        self.con.execute(
            "INSERT INTO games(season_id, week, home_school, away_school, ncaa_round) VALUES (?, 19, 'Duke', 'A', 'Round of 64')",
            (cbb_s,),
        )
        with mock.patch("web.render_brackets.field_selection", return_value=fake_selection):
            tourney_doc = html.fromstring(render_home(self.con))
        self.assertFalse(tourney_doc.xpath("//section[@class='front-bubble']"))

    def test_cbb_team_season_resume_only_renders_for_active_seasons(self):
        cfb_id, cfb_s = _seed_sport(self.con, "cfb", 2026, "2026-11-29T12:00:00+00:00")
        cbb_id, cbb_s = _seed_sport(self.con, "cbb", 2027, "2026-11-29T12:00:00+00:00")
        _seed_checkpoint(self.con, cfb_id, cfb_s, "W13", "Week 13", 13, [("Georgia", 1, "29.00")])
        _seed_checkpoint(self.con, cbb_id, cbb_s, "W4", "Week 4", 4, [("Duke", 1, "24.00")],
                         cutoff_utc="2026-11-29T12:00:00+00:00")

        # Add a finished historical CBB season (2026) and a non-current active season (2025).
        cbb_2026 = int(self.con.execute(
            "INSERT INTO seasons(sport_id, year, label, is_ranked, is_final, updated_at, latest_checkpoint, model_version) "
            "VALUES (?, 2026, '2025–26', 1, 1, '2026-04-08T12:00:00+00:00', 'FINAL', 'cors-v1')", (cbb_id,),
        ).lastrowid)
        _seed_checkpoint(self.con, cbb_id, cbb_2026, "FINAL", "Final", 9999, [("Duke", 1, "25.00")])
        cbb_2025 = int(self.con.execute(
            "INSERT INTO seasons(sport_id, year, label, is_ranked, is_final, updated_at, latest_checkpoint, model_version) "
            "VALUES (?, 2025, '2024–25', 1, 0, '2025-02-01T12:00:00+00:00', 'W12', 'cors-v1')", (cbb_id,),
        ).lastrowid)
        _seed_checkpoint(self.con, cbb_id, cbb_2025, "W12", "Week 12", 12, [("Duke", 1, "23.00")])

        fake_sheets = TeamSheets(
            2027, "W4", "Week 4", "2026-11-29T12:00:00+00:00", 8.0, 20,
            {"duke": Sheet("duke", "Duke", "ACC", 1, 24.0, 2.35, 7, 1, ((2, 1), (1, 0), (2, 0), (2, 0)))},
        )
        with mock.patch("web.team_sheets.team_sheets", return_value=fake_sheets):
            # Current active season shows resume + Bubble Watch link.
            cbb_doc = html.fromstring(render_program_season(self.con, "cbb", "duke", 2027))
            sheet_box, = cbb_doc.xpath("//section[@class='team-sheet']")
            self.assertIn("Tournament resume", sheet_box.text_content())
            self.assertIn("+2.35", sheet_box.text_content())
            self.assertIn("7–1", sheet_box.text_content())
            self.assertIn("/cbb/bubble", sheet_box.xpath(".//a/@href"))

            # Finished historical season stays untouched (no resume box).
            final_doc = html.fromstring(render_program_season(self.con, "cbb", "duke", 2026))
            self.assertFalse(final_doc.xpath("//section[@class='team-sheet']"))

            # Non-current active season omits the current-year Bubble Watch link.
            other_doc = html.fromstring(render_program_season(self.con, "cbb", "duke", 2025))
            other_box, = other_doc.xpath("//section[@class='team-sheet']")
            self.assertNotIn("/cbb/bubble", other_box.xpath(".//a/@href"))

        cfb_doc = html.fromstring(render_program_season(self.con, "cfb", "georgia", 2026))
        self.assertFalse(cfb_doc.xpath("//section[@class='team-sheet']"))

    def test_watch_guide_upset_watch_flags_vulnerable_top_25_teams_without_spoilers(self):
        cbb_id, cbb_s = _seed_sport(self.con, "cbb", 2027, "2026-11-29T12:00:00+00:00")
        _seed_checkpoint(self.con, cbb_id, cbb_s, "LIVE", "Live", 9990, [
            ("Duke", 3, "23.00"), ("Kansas", 5, "22.00"), ("Gonzaga", 12, "19.00"),
            ("Ranked 24", 24, "16.00"), ("Mid Major", 60, "14.00"), ("Rival U", 65, "13.50"),
        ], cutoff_utc="2026-11-29T12:00:00+00:00")

        # 1) #12 Gonzaga is an underdog at unranked Mid Major (home favored -2.5): shows first!
        self.con.execute(
            "INSERT INTO games(season_id, week, home_school, away_school, home_handicap, start_utc, game_date, bev) "
            "VALUES (?, 5, 'Mid Major', 'Gonzaga', '-2.5', '2026-11-30T00:00:00+00:00', '2026-11-29', 48.0)",
            (cbb_s,),
        )
        # 2) Pick'em (handicap 0) involving #5 Kansas vs unranked Rival U: qualifies (50%).
        self.con.execute(
            "INSERT INTO games(season_id, week, home_school, away_school, home_handicap, start_utc, game_date, bev) "
            "VALUES (?, 5, 'Rival U', 'Kansas', '0', '2026-11-30T01:00:00+00:00', '2026-11-29', 45.0)",
            (cbb_s,),
        )
        # 3) Ranked-vs-ranked with gap >= 15 (#3 Duke away favorite +3.5 at #24 Ranked 24): qualifies (~63%).
        self.con.execute(
            "INSERT INTO games(season_id, week, home_school, away_school, home_handicap, start_utc, game_date, bev) "
            "VALUES (?, 5, 'Ranked 24', 'Duke', '+3.5', '2026-11-30T02:00:00+00:00', '2026-11-29', 70.0)",
            (cbb_s,),
        )
        # 4) #3 Duke vs #5 Kansas (rank gap < 15): excluded.
        self.con.execute(
            "INSERT INTO games(season_id, week, home_school, away_school, home_handicap, start_utc, game_date, bev) "
            "VALUES (?, 5, 'Duke', 'Kansas', '-1.5', '2026-11-30T03:00:00+00:00', '2026-11-29', 75.0)",
            (cbb_s,),
        )
        # 5) #3 Duke huge favorite (-24.0) over unranked Mid Major (>75% win prob): excluded.
        self.con.execute(
            "INSERT INTO games(season_id, week, home_school, away_school, home_handicap, start_utc, game_date, bev) "
            "VALUES (?, 5, 'Duke', 'Mid Major', '-24.0', '2026-11-30T04:00:00+00:00', '2026-11-29', 20.0)",
            (cbb_s,),
        )
        # 6) Completed final with upset score: must NOT leak into Upset watch.
        self.con.execute(
            "INSERT INTO games(season_id, week, home_school, away_school, home_score, away_score, home_handicap, game_date, aev) "
            "VALUES (?, 4, 'Mid Major', 'Duke', 88, 77, '+2.5', '2026-11-28', 80.0)",
            (cbb_s,),
        )

        doc = html.fromstring(render_watch(self.con))
        upset_h3, = doc.xpath("//section[@aria-labelledby='watch-cbb']/h3[text()='Upset watch']")
        table = upset_h3.getnext().getnext().xpath("table")[0]
        rows = [" ".join(r.text_content().split()) for r in table.xpath("tbody/tr")]
        self.assertEqual(len(rows), 3)
        self.assertIn("#12 Gonzaga at Mid Major", rows[0])
        self.assertIn("Mid Major -2.5", rows[0])
        self.assertIn("Pick’em", rows[1])
        self.assertIn("#3 Duke at #24 Ranked 24", rows[2])
        self.assertIn("Duke -3.5", rows[2])
        # No completed scores leak into Upset watch.
        self.assertNotIn("88–77", " ".join(rows))
        self.assertNotIn("77–88", " ".join(rows))

    def test_web_runtime_imports_without_repo_root_or_third_party_packages(self):
        """Mirror ops/cloud-run-jobs/Dockerfile.web-base: only web/ and stdlib are present at runtime."""
        repo_web = Path(__file__).resolve().parents[1] / "web"
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copytree(repo_web, Path(tmp) / "web", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            code = (
                "import sys; sys.path.insert(0, sys.argv[1]); "
                "import web.app, web.render_home, web.front_ticker, web.render_watch, "
                "web.render_bubble, web.render_movers, web.render_remaining; "
                "assert web.front_ticker._grade_index('cfb', 'BEV', 60.0) >= 0; "
                "assert web.front_ticker._format_grade('cbb', 'BEV', 60.0) == 'BEV 60.0 (A)'"
            )
            result = subprocess.run(
                [sys.executable, "-I", "-c", code, tmp],
                cwd=tmp,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
