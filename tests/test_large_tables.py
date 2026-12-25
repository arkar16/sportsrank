"""Focused tests for chunked rendering of large season tables."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import unittest
import zlib

from lxml import html

from web.render import (
    _CHUNK_THRESHOLD,
    render_cbb_performance_season,
    render_chunked_table,
    render_games_view,
    render_performance_season,
)
from web.render_excitement import (
    render_cbb_season_excitement,
    render_cfb_season_excitement,
)
from web.schema import init_database

ROOT = Path(__file__).resolve().parent.parent


def _seed_large_season_db() -> sqlite3.Connection:
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    init_database(con)
    con.execute(
        "INSERT INTO sports(sport_id, slug, name, classification, current_season, updated_at) "
        "VALUES (1, 'cfb', 'College Football', 'FBS', 2026, '2026-12-01'), "
        "(2, 'cbb', 'College Basketball', 'Division I', 2026, '2026-12-01')"
    )
    con.execute(
        "INSERT INTO seasons(season_id, sport_id, year, label, is_ranked, is_final, updated_at, "
        "latest_checkpoint, has_excitement, model_version) VALUES "
        "(1, 1, 2026, '2026', 1, 0, '2026-12-01', 'W14', 1, 'CORS v1'), "
        "(2, 2, 2026, '2025–26', 1, 1, '2026-12-01', 'final', 1, 'CORS v1')"
    )
    con.execute(
        "INSERT INTO seasons(season_id, sport_id, year, label, is_ranked, is_final, updated_at, "
        "latest_checkpoint, has_excitement, model_version) VALUES "
        "(3, 1, 1950, '1950', 1, 1, '2026-12-01', 'final', 0, 'CORS v1')"
    )

    # Seed 140 CBB games across Week 0 (90 games -> sub-chunked) and Week 1 (50 games -> 1 chunk)
    cbb_rows = []
    for i in range(140):
        wk = 0 if i < 90 else 1
        cbb_rows.append((
            1000 + i, 2, wk, f"2025-11-{(i % 28) + 1:02d}T19:00:00Z",
            f"Home {i}", f"Away {i}", 0, 70 + (i % 20), 65 + (i % 15),
            "final", "-3.50", "d1", "d1", 0, 75.0 - (i * 0.1), "Pregame CORS",
            80.0 - (i * 0.1), "A", 0, "Play-by-play", f"cbb-game-{i}", str(1000 + i), "", "",
        ))
    con.executemany(
        "INSERT INTO games(game_id, season_id, week, start_utc, home_school, away_school, "
        "neutral_site, home_score, away_score, status, home_handicap, home_division, away_division, "
        "postseason, bev, bev_basis, aev, aev_tier, aev_estimated, aev_evidence, excitement_anchor, "
        "excitement_source_game, pick_path, ncaa_round) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        cbb_rows,
    )

    # Seed 110 CFB games across 3 weeks (last 10 upcoming to test #upcoming anchor)
    cfb_rows = []
    perf_games = []
    for i in range(110):
        wk = (i // 40) + 1
        is_up = i >= 100
        cfb_rows.append((
            2000 + i, 1, wk, f"2026-09-{(i % 28) + 1:02d}T16:00:00Z",
            f"CFB Home {i}", f"CFB Away {i}", 0,
            None if is_up else 28, None if is_up else 21,
            "scheduled" if is_up else "final", "-6.50", "fbs", "fbs", 0,
            72.0 - (i * 0.1), "Pregame CORS",
            None if is_up else 78.0 - (i * 0.1), "" if is_up else "A", 0,
            "" if is_up else "Play-by-play", f"cfb-game-{i}", str(2000 + i), "", "",
        ))
        perf_games.append({
            "week": wk, "away": f"CFB Away {i}", "home": f"CFB Home {i}",
            "home_handicap": "-6.50", "market_home_handicap": "-6.0",
            "away_score": 21, "home_score": 28, "straight_up": "correct", "market_ats": "win",
        })
    con.executemany(
        "INSERT INTO games(game_id, season_id, week, start_utc, home_school, away_school, "
        "neutral_site, home_score, away_score, status, home_handicap, home_division, away_division, "
        "postseason, bev, bev_basis, aev, aev_tier, aev_estimated, aev_evidence, excitement_anchor, "
        "excitement_source_game, pick_path, ncaa_round) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        cfb_rows,
    )

    # Seed 15 small-season CFB games (below threshold)
    small_perf_games = perf_games[:15]
    for year, glist in ((2026, perf_games), (1950, small_perf_games)):
        report = {
            "summary": {"game_count": len(glist), "straight_up_wins": len(glist), "straight_up_losses": 0,
                        "straight_up_ties": 0, "straight_up_percentage": 1.0, "mae": 4.2, "rmse": 5.1},
            "weekly": [{"week": 1, "game_count": len(glist), "straight_up_wins": len(glist),
                        "straight_up_losses": 0, "covers": len(glist), "no_covers": 0,
                        "mae": 4.2, "rmse": 5.1, "market_wins": 0, "market_losses": 0, "market_ats_percentage": None}],
            "games": glist,
            "upcoming": [],
        }
        con.execute(
            "INSERT INTO performance_seasons(sport_id, year, summary_json, report_json_zlib) VALUES (1, ?, '{}', ?)",
            (year, zlib.compress(json.dumps(report).encode("utf-8"))),
        )
    return con


class LargeTableChunkingTests(unittest.TestCase):
    def test_helper_leaves_tables_at_or_below_threshold_unchunked(self):
        rows = [f"<tr><td>{i}</td><td>Team {i}</td></tr>" for i in range(_CHUNK_THRESHOLD)]
        out = render_chunked_table([("Week 1", rows)], "<th>Week</th><th>Team</th>", ("wk", "team"))
        self.assertNotIn("sr-chunk-wrap", out)
        self.assertNotIn("sr-chunk-table", out)
        doc = html.fromstring(out)
        self.assertEqual(len(doc.xpath("//table")), 1)
        self.assertEqual(len(doc.xpath("//tbody/tr")), _CHUNK_THRESHOLD)

    def test_helper_splits_by_group_and_subchunks_large_groups_with_captions_and_headers(self):
        w0 = [f'<tr id="r{i}"><td>0</td><td>Team {i}</td></tr>' for i in range(90)]
        w1 = [f'<tr id="r{90 + i}"><td>1</td><td>Team {90 + i}</td></tr>' for i in range(40)]
        out = render_chunked_table(
            [("Preseason", w0), ("Week 1", w1)],
            "<th>Week</th><th>Team</th>",
            ("wk", "team"),
        )
        doc = html.fromstring(out)
        tables = doc.xpath("//table[contains(@class, 'sr-chunk-table')]")
        self.assertEqual(len(tables), 3)  # Preseason 1-50, Preseason 51-90, Week 1 (40)
        captions = [t.xpath("string(./caption)") for t in tables]
        self.assertEqual(captions, ["Preseason (1–50 of 90)", "Preseason (51–90 of 90)", "Week 1 (40)"])
        self.assertEqual(len(doc.xpath("//div[@class='sr-chunk-first']")), 1)
        chunks = doc.xpath("//div[@class='sr-chunk']")
        self.assertEqual(len(chunks), 2)
        self.assertEqual([c.get("style") for c in chunks], ["--sr-rows:40", "--sr-rows:40"])
        for t in tables:
            self.assertEqual(t.xpath("./thead/tr/th/text()"), ["Week", "Team"])
            self.assertEqual(t.xpath("./colgroup/col/@class"), ["col-wk", "col-team"])
        row_ids = doc.xpath("//tbody/tr/@id")
        self.assertEqual(row_ids, [f"r{i}" for i in range(130)])

    def test_performance_games_and_excitement_pages_chunk_large_tables_and_preserve_anchors(self):
        con = _seed_large_season_db()
        try:
            # CBB performance (140 rows -> 3 chunks)
            cbb_perf, _ = render_cbb_performance_season(con, 2026)
            doc = html.fromstring(cbb_perf)
            self.assertIsNotNone(doc.xpath("//*[@id='weekly-performance']"))
            self.assertIsNotNone(doc.xpath("//*[@id='game-results']"))
            self.assertEqual(len(doc.xpath("//table[contains(@class, 'sr-chunk-table')]")), 3)
            self.assertEqual(len(doc.xpath("//table[contains(@class, 'sr-chunk-table')]//tbody/tr")), 140)

            # CFB performance: 2026 (110 rows -> chunked), 1950 (15 rows -> unchunked)
            cfb_big, _ = render_performance_season(con, 2026)
            cfb_small, _ = render_performance_season(con, 1950)
            self.assertIn("sr-chunk-wrap", cfb_big)
            self.assertEqual(len(html.fromstring(cfb_big).xpath("//table[contains(@class, 'sr-chunk-table')]//tbody/tr")), 110)
            self.assertNotIn("sr-chunk-wrap", cfb_small)

            # Season games views (results, spreads, schedule)
            for view in ("results", "spreads", "schedule"):
                page, _ = render_games_view(con, "cbb", 2026, view)
                pdoc = html.fromstring(page)
                self.assertEqual(len(pdoc.xpath("//table[contains(@class, 'sr-chunk-table')]")), 3, view)
                self.assertEqual(len(pdoc.xpath("//tbody/tr")), 140, view)

            # CFB schedule preserves football-schedule class and #upcoming row anchor; weekly stays unchunked
            cfb_sched, _ = render_games_view(con, "cfb", 2026, "schedule")
            sdoc = html.fromstring(cfb_sched)
            self.assertTrue(sdoc.xpath("//table[contains(@class, 'football-schedule') and contains(@class, 'sr-chunk-table')]"))
            self.assertEqual(len(sdoc.xpath("//tbody/tr[@id='upcoming']")), 1)
            cfb_wk1, _ = render_games_view(con, "cfb", 2026, "schedule", week=1)
            self.assertNotIn("sr-chunk-wrap", cfb_wk1)

            # Excitement pages chunk and preserve every excitement_anchor id
            cbb_exc, _ = render_cbb_season_excitement(con, 2026)
            edoc = html.fromstring(cbb_exc)
            self.assertEqual(len(edoc.xpath("//table[contains(@class, 'sr-chunk-table')]")), 3)
            self.assertEqual(set(edoc.xpath("//tbody/tr/@id")), {f"cbb-game-{i}" for i in range(140)})

            cfb_exc, _ = render_cfb_season_excitement(con, 2026)
            fdoc = html.fromstring(cfb_exc)
            self.assertEqual(len(fdoc.xpath("//table[contains(@class, 'sr-chunk-table')]")), 2)
            self.assertEqual(set(fdoc.xpath("//tbody/tr/@id")), {f"cfb-game-{i}" for i in range(110)})
        finally:
            con.close()

    def test_css_declares_content_visibility_print_override_and_mobile_football_schedule(self):
        css = (ROOT / "website/cfb/assets/record-book.css").read_text(encoding="utf-8")
        mirror = (ROOT / "cfb/assets/record-book.css").read_text(encoding="utf-8")
        self.assertEqual(css, mirror)
        self.assertIn("content-visibility: auto;", css)
        self.assertIn("contain-intrinsic-block-size:", css)
        self.assertIn("content-visibility: visible !important;", css)
        self.assertIn(".sr-chunk-wrap > .sr-chunk-first,\n.sr-chunk-wrap > .sr-chunk {\n  width: max(100%, var(--sr-w-desk, 60rem));", css)
        self.assertIn(".sr-chunk-wrap.sr-chunk-cards > .sr-chunk", css)
        self.assertIn(".sr-chunk-wrap table.sr-chunk-table.football-schedule", css)


if __name__ == "__main__":
    unittest.main()
