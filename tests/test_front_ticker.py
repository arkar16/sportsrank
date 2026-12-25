"""Tests for the front-page animated ticker, model report card, Jan–Mar bubble strip,
CBB team-season resume box, and /watch Upset Watch."""

from __future__ import annotations

from pathlib import Path
import unittest
from unittest import mock

from lxml import html

from tests.front_fixtures import (
    assert_web_stdlib_imports,
    make_db,
    seed_checkpoint,
    seed_game,
    seed_season,
    seed_sport,
)
from web.front_ticker import front_ticker_html
from web.render import render_home, render_program_season
from web.render_brackets import Selection
from web.render_watch import render_watch
from web.team_sheets import Sheet, TeamSheets

_make_db = make_db
_seed_sport = seed_sport


def _seed_checkpoint(*args, **kwargs) -> dict[str, int]:
    return seed_checkpoint(*args, **kwargs)[1]


class FrontTickerAndExtrasTests(unittest.TestCase):
    def setUp(self):
        self.con = make_db()
        self.addCleanup(self.con.close)

    def test_ticker_cross_sport_grade_spotlight_ranked_finals_and_no_provisional_spreads(self):
        cfb_id, cfb_s = seed_sport(self.con, "cfb", 2026, "2026-11-30T12:00:00+00:00")
        cbb_id, cbb_s = seed_sport(self.con, "cbb", 2027, "2026-11-29T00:35:00+00:00")

        seed_checkpoint(self.con, cfb_id, cfb_s, "W13", "Week 13", 13, [
            ("Georgia", 1, "29.00"), ("Alabama", 4, "25.00"), ("Auburn", 40, "10.00"),
        ])
        seed_checkpoint(self.con, cbb_id, cbb_s, "LIVE", "Live", 9990, [
            ("Duke", 2, "23.00"), ("Kansas", 5, "21.00"), ("Stale A", 6, "20.00"),
            ("Low A", 262, "-10.00"), ("Low B", 259, "-9.50"),
        ], cutoff_utc="2026-11-29T00:35:00+00:00")

        # Upcoming CFB Week 14: Friday game (Dec 4, BEV 35.0) + Saturday game (Dec 5, BEV 60.0).
        # Football spotlight picks the highest BEV in the earliest week (Dec 5, not Friday's lower-BEV game).
        seed_game(
            self.con, cfb_s, 14, "Florida", "Alabama",
            home_handicap="+6.5", start_utc="2026-12-05T00:00:00+00:00", game_date="2026-12-04", bev=35.0,
        )
        cfb_up_id = seed_game(
            self.con, cfb_s, 14, "Georgia", "Alabama",
            home_handicap=None, start_utc="2026-12-05T20:00:00+00:00", game_date="2026-12-05", bev=60.0,
            archive_game_id=57,
        )
        # Plant a provisional spread — ticker must NOT print it as issued.
        self.con.execute("INSERT INTO provisional_spreads(game_id, home_handicap) VALUES (?, '-7.5')", (cfb_up_id,))

        # Stale football upcoming game whose kickoff passed reference (Nov 30 12:00Z).
        seed_game(
            self.con, cfb_s, 14, "Auburn", "Georgia",
            home_handicap="+10.5", start_utc="2026-11-29T18:00:00+00:00", game_date="2026-11-29", bev=95.0,
        )
        # Stale basketball upcoming game timed AFTER CBB cutoff (Nov 29 00:35Z) but BEFORE reference (Nov 30 12:00Z).
        seed_game(
            self.con, cbb_s, 5, "Stale A", "Duke",
            home_handicap="-1.5", start_utc="2026-11-29T18:00:00+00:00", game_date="2026-11-29", bev=99.0,
        )
        # Future CBB games: Nov 30 (closest date, BEV 60.0) and Dec 1 (later date, higher BEV 80.0).
        # Spotlight must pick the highest BEV on the closest date (Nov 30), not Dec 1!
        seed_game(
            self.con, cbb_s, 5, "Duke", "Kansas",
            home_handicap="-3.5", start_utc="2026-12-01T00:00:00+00:00", game_date="2026-11-30", bev=60.0,
        )
        seed_game(
            self.con, cbb_s, 5, "Kansas", "Duke",
            home_handicap="-1.0", start_utc="2026-12-02T00:00:00+00:00", game_date="2026-12-01", bev=80.0,
        )

        # Undated CFB Week 13 final with estimated AEV (must appear with * and footnote).
        seed_game(
            self.con, cfb_s, 13, "Georgia", "Auburn",
            home_score=28, away_score=24, aev=72.0, aev_estimated=1, home_cors_delta=0.45,
        )
        # CBB Recent finals (Nov 28 and Nov 27: last 2 dates) + Past week (Nov 24: 3rd date within 7 days).
        seed_game(self.con, cbb_s, 4, "Duke", "Kansas", home_score=81, away_score=79, game_date="2026-11-28", aev=55.0)
        seed_game(self.con, cbb_s, 4, "Low A", "Low B", home_score=92, away_score=91, game_date="2026-11-28", aev=85.0)
        seed_game(self.con, cbb_s, 4, "Duke", "Stale A", home_score=75, away_score=71, game_date="2026-11-27", aev=58.0)
        # CBB Past Week (Nov 24): older ranked final so Past week differs from Recent finals (2 dates).
        seed_game(self.con, cbb_s, 4, "Kansas", "Duke", home_score=76, away_score=70, game_date="2026-11-24", aev=68.0)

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
        cbb_id, cbb_s = seed_sport(self.con, "cbb", 2027, "2026-11-29T12:00:00+00:00")
        teams = [(f"Team & <{i}>", i, f"{25 - i * 0.5:.2f}") for i in range(1, 15)]
        seed_checkpoint(self.con, cbb_id, cbb_s, "LIVE", "Live", 9990, teams, cutoff_utc="2026-11-29T12:00:00+00:00")

        # 6 upcoming games -> marquee animates with inert clone & Pause toggle.
        for i in range(6):
            seed_game(
                self.con, cbb_s, 5, teams[i * 2][0], teams[i * 2 + 1][0],
                home_handicap="-2.5", start_utc="2026-11-30T00:00:00+00:00", game_date="2026-11-29", bev=50.0 + i,
            )
        # Finals only on one date -> Recent finals and Past week are identical, so Past week tab is omitted.
        seed_game(
            self.con, cbb_s, 4, teams[0][0], teams[1][0],
            home_score=80, away_score=75, game_date="2026-11-28", aev=60.0,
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
        cfb_id, cfb_s = seed_sport(self.con, "cfb", 2026, "2026-06-15T12:00:00+00:00", is_final=1)
        cbb_id, cbb_s = seed_sport(self.con, "cbb", 2026, "2026-06-15T12:00:00+00:00", is_final=1)
        seed_checkpoint(self.con, cfb_id, cfb_s, "FINAL", "Final", 9999, [("Georgia", 1, "29.00")])
        seed_checkpoint(self.con, cbb_id, cbb_s, "FINAL", "Final", 9999, [("Duke", 1, "24.00")],
                        cutoff_utc="2026-04-08T12:00:00+00:00")
        self.assertEqual(front_ticker_html(self.con), "")

    def test_weekly_model_report_card_and_jan_mar_bubble_strip_on_front_page(self):
        cfb_id, cfb_s = seed_sport(self.con, "cfb", 2026, "2027-02-10T12:00:00+00:00", is_final=1)
        cbb_id, cbb_s = seed_sport(self.con, "cbb", 2027, "2027-02-10T12:00:00+00:00")
        seed_checkpoint(self.con, cfb_id, cfb_s, "FINAL", "Final", 9999, [("Georgia", 1, "29.00")])
        seed_checkpoint(self.con, cbb_id, cbb_s, "W14", "Week 14", 14, [("Duke", 1, "24.00")],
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
            gid = seed_game(self.con, cfb_s, wk, "A", "B", home_score=24, away_score=17)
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
        seed_game(self.con, cbb_s, 19, "Duke", "A", ncaa_round="Round of 64")
        with mock.patch("web.render_brackets.field_selection", return_value=fake_selection):
            tourney_doc = html.fromstring(render_home(self.con))
        self.assertFalse(tourney_doc.xpath("//section[@class='front-bubble']"))

    def test_cbb_team_season_resume_only_renders_for_active_seasons(self):
        cfb_id, cfb_s = seed_sport(self.con, "cfb", 2026, "2026-11-29T12:00:00+00:00")
        cbb_id, cbb_s = seed_sport(self.con, "cbb", 2027, "2026-11-29T12:00:00+00:00")
        seed_checkpoint(self.con, cfb_id, cfb_s, "W13", "Week 13", 13, [("Georgia", 1, "29.00")])
        seed_checkpoint(self.con, cbb_id, cbb_s, "W4", "Week 4", 4, [("Duke", 1, "24.00")],
                        cutoff_utc="2026-11-29T12:00:00+00:00")

        # Add a finished historical CBB season (2026) and a non-current active season (2025).
        cbb_2026 = seed_season(self.con, cbb_id, 2026, "2025–26", "2026-04-08T12:00:00+00:00", is_final=1, has_excitement=0)
        seed_checkpoint(self.con, cbb_id, cbb_2026, "FINAL", "Final", 9999, [("Duke", 1, "25.00")])
        cbb_2025 = seed_season(self.con, cbb_id, 2025, "2024–25", "2025-02-01T12:00:00+00:00", is_final=0, has_excitement=0)
        seed_checkpoint(self.con, cbb_id, cbb_2025, "W12", "Week 12", 12, [("Duke", 1, "23.00")])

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
        cbb_id, cbb_s = seed_sport(self.con, "cbb", 2027, "2026-11-29T12:00:00+00:00")
        seed_checkpoint(self.con, cbb_id, cbb_s, "LIVE", "Live", 9990, [
            ("Duke", 3, "23.00"), ("Kansas", 5, "22.00"), ("Gonzaga", 12, "19.00"),
            ("Ranked 24", 24, "16.00"), ("Mid Major", 60, "14.00"), ("Rival U", 65, "13.50"),
        ], cutoff_utc="2026-11-29T12:00:00+00:00")

        # 1) #12 Gonzaga is an underdog at unranked Mid Major (home favored -2.5): shows first!
        seed_game(
            self.con, cbb_s, 5, "Mid Major", "Gonzaga",
            home_handicap="-2.5", start_utc="2026-11-30T00:00:00+00:00", game_date="2026-11-29", bev=48.0,
        )
        # 2) Pick'em (handicap 0) involving #5 Kansas vs unranked Rival U: qualifies (50%).
        seed_game(
            self.con, cbb_s, 5, "Rival U", "Kansas",
            home_handicap="0", start_utc="2026-11-30T01:00:00+00:00", game_date="2026-11-29", bev=45.0,
        )
        # 3) Ranked-vs-ranked with gap >= 15 (#3 Duke away favorite +3.5 at #24 Ranked 24): qualifies (~63%).
        seed_game(
            self.con, cbb_s, 5, "Ranked 24", "Duke",
            home_handicap="+3.5", start_utc="2026-11-30T02:00:00+00:00", game_date="2026-11-29", bev=70.0,
        )
        # 4) #3 Duke vs #5 Kansas (rank gap < 15): excluded.
        seed_game(
            self.con, cbb_s, 5, "Duke", "Kansas",
            home_handicap="-1.5", start_utc="2026-11-30T03:00:00+00:00", game_date="2026-11-29", bev=75.0,
        )
        # 5) #3 Duke huge favorite (-24.0) over unranked Mid Major (>75% win prob): excluded.
        seed_game(
            self.con, cbb_s, 5, "Duke", "Mid Major",
            home_handicap="-24.0", start_utc="2026-11-30T04:00:00+00:00", game_date="2026-11-29", bev=20.0,
        )
        # 6) Completed final with upset score: must NOT leak into Upset watch.
        seed_game(
            self.con, cbb_s, 4, "Mid Major", "Duke",
            home_score=88, away_score=77, home_handicap="+2.5", game_date="2026-11-28", aev=80.0,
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
        assert_web_stdlib_imports(
            self,
            "import web.app, web.render_home, web.front_ticker, web.render_watch, "
            "web.render_bubble, web.render_movers, web.render_remaining; "
            "assert web.front_ticker._grade_index('cfb', 'BEV', 60.0) >= 0; "
            "assert web.front_ticker._format_grade('cbb', 'BEV', 60.0) == 'BEV 60.0 (A)'",
        )

    def test_ticker_spotlight_focus_disables_paused_animation_and_keeps_mirror_css_identical(self):
        root = Path(__file__).resolve().parents[1]
        website_css = (root / "website/cfb/assets/record-book.css").read_text(encoding="utf-8")
        mirror_css = (root / "cfb/assets/record-book.css").read_text(encoding="utf-8")
        self.assertEqual(website_css, mirror_css)
        block = (
            "html .front-ticker .ticker-spotlight-rotator > a.ticker-spot-slide:is(:focus, :focus-visible) {\n"
            "  animation: none;\n"
            "  opacity: 1;\n"
            "  z-index: 3;\n"
            "  pointer-events: auto;\n"
            "}"
        )
        self.assertIn(block, website_css)


if __name__ == "__main__":
    unittest.main()
