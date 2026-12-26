"""Tests for The Wire export-time story generation, ranking, deduplication, and rendering."""

from __future__ import annotations

from pathlib import Path
import sqlite3
import tempfile
import unittest
from xml.etree import ElementTree as ET

from lxml import html

from scripts.verify_web_parity import _call
from web.app import create_app
from web.feeds import combined_feed_xml
from web.render_home import render_front_page
from web.render_wire import WIRE_PATH, render_wire, wire_home_strip
from web.schema import init_database
from web.seo import sitemap_xml
from web.wire_index import (
    WireStory,
    build_wire_index,
    has_wire_stories,
    load_homepage_wire,
    load_wire_stories,
    select_wire_stories,
)

ATOM_NS = {"a": "http://www.w3.org/2005/Atom"}


def _seed_two_sport_db(con: sqlite3.Connection) -> None:
    """Create a rich synthetic CFB + CBB database with active games, upsets, movers, and features."""
    init_database(con)
    con.executemany(
        "INSERT INTO sports(sport_id, slug, name, classification, current_season, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
        [
            (1, "cfb", "College football", "FBS", 2026, "2026-12-25T13:00:00+00:00"),
            (2, "cbb", "Men’s college basketball", "Division I", 2027, "2026-12-25T11:00:00+00:00"),
        ],
    )
    con.executemany(
        "INSERT INTO programs(program_id, sport_id, slug, canonical_name, mark_path) VALUES (?, ?, ?, ?, ?)",
        [
            (1, 1, "georgia", "Georgia", None),
            (2, 1, "texas", "Texas", None),
            (3, 1, "utah", "Utah", None),
            (4, 1, "miami", "Miami", None),
            (5, 1, "stanford", "Stanford", None),
            (6, 1, "oregon-state", "Oregon State", None),
            (11, 2, "duke", "Duke", None),
            (12, 2, "kansas", "Kansas", None),
            (13, 2, "utah-state", "Utah State", None),
            (14, 2, "high-point", "High Point", None),
            (15, 2, "texas", "Texas", None),
        ],
    )
    con.executemany(
        "INSERT INTO seasons(season_id, sport_id, year, label, is_ranked, is_final, updated_at, latest_checkpoint, home_advantage, has_excitement) "
        "VALUES (?, ?, ?, ?, 1, 0, ?, ?, ?, 1)",
        [
            (1, 1, 2026, "2026", "2026-12-25T13:00:00+00:00", "W16", 2.5),
            (2, 2, 2027, "2026–27", "2026-12-25T11:00:00+00:00", "LIVE", 3.5),
        ],
    )
    con.executemany(
        "INSERT INTO checkpoints(checkpoint_id, season_id, code, label, sort_order, cutoff_utc, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            (1, 1, "W15", "Week 15", 15, "2026-12-18T12:00:00+00:00", "2026-12-18T12:00:00+00:00"),
            (2, 1, "W16", "Week 16", 16, "2026-12-25T12:00:00+00:00", "2026-12-25T12:00:00+00:00"),
            (3, 2, "W8", "Week 8", 8, "2026-12-21T11:00:00+00:00", "2026-12-21T11:00:00+00:00"),
            (4, 2, "LIVE", "Live", 9, "2026-12-25T11:00:00+00:00", "2026-12-25T11:00:00+00:00"),
        ],
    )
    # CFB rankings W15 -> W16
    con.executemany(
        "INSERT INTO rankings(checkpoint_id, program_id, rank, rating, rating_num, record_text, conference) VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            (1, 1, 1, "28.00", 28.0, "12-1", "SEC"),
            (1, 2, 2, "24.00", 24.0, "11-2", "SEC"),
            (1, 3, 5, "19.00", 19.0, "13-0", "Big 12"),
            (1, 4, 8, "18.50", 18.5, "11-2", "ACC"),
            (1, 5, 35, "3.00", 3.0, "6-6", "ACC"),
            (1, 6, 30, "5.50", 5.5, "7-5", "Pac-12"),
            (2, 1, 1, "28.10", 28.1, "12-1", "SEC"),
            (2, 2, 2, "26.20", 26.2, "12-2", "SEC"),
            (2, 3, 6, "19.00", 19.0, "13-0", "Big 12"),
            (2, 4, 7, "19.40", 19.4, "12-2", "ACC"),
            (2, 5, 29, "5.30", 5.3, "7-6", "ACC"),
            (2, 6, 38, "3.20", 3.2, "7-6", "Pac-12"),
            # CBB rankings W8 -> LIVE
            (3, 11, 3, "23.50", 23.5, "10-2", "ACC"),
            (3, 12, 1, "25.00", 25.0, "11-1", "Big 12"),
            (3, 13, 8, "19.50", 19.5, "11-1", "Mountain West"),
            (3, 14, 68, "8.20", 8.2, "12-1", "Big South"),
            (3, 15, 13, "17.40", 17.4, "10-2", "SEC"),
            (4, 11, 2, "25.10", 25.1, "11-2", "ACC"),
            (4, 12, 1, "25.40", 25.4, "12-1", "Big 12"),
            (4, 13, 15, "17.80", 17.8, "11-2", "Mountain West"),
            (4, 14, 68, "8.40", 8.4, "13-1", "Big South"),
            (4, 15, 13, "17.50", 17.5, "10-2", "SEC"),
        ],
    )
    # Upcoming CFB CFP quarterfinal + recent bowl upset + stale old upset + upcoming CBB marquee
    con.executemany(
        "INSERT INTO games(game_id, season_id, week, home_school, away_school, home_program_id, away_program_id, "
        "home_score, away_score, home_handicap, home_handicap_num, neutral_site, start_utc, status, "
        "home_division, away_division, postseason, game_date, home_cors_delta, away_cors_delta, bev, aev, pick_path, game_name) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            # Upcoming CFB Quarterfinal
            (101, 1, 18, "Utah", "Miami", 3, 4, None, None, "0.50", 0.5, 1,
             "2026-12-31T00:30:00+00:00", "scheduled", "fbs", "fbs", 1, "2026-12-30", None, None, 92.7, None,
             "/cfb/picks/2026/game-101", "College Football Playoff Quarterfinal at the Vrbo Fiesta Bowl"),
            # Recent bowl upset (Dec 24)
            (102, 1, 17, "Oregon State", "Stanford", 6, 5, 35, 50, "-8.50", -8.5, 1,
             "2026-12-24T00:30:00+00:00", "final", "fbs", "fbs", 1, "2026-12-23", -1.9, 1.9, 55.0, 72.4,
             "/cfb/picks/2026/game-102", "Poinsettia Bowl"),
            # Stale September upset (should be suppressed!)
            (103, 1, 2, "Georgia", "Stanford", 1, 5, 14, 21, "-24.00", -24.0, 0,
             "2026-09-12T19:00:00+00:00", "final", "fbs", "fbs", 0, "2026-09-12", -2.5, 2.5, 40.0, 88.0,
             "/cfb/picks/2026/game-103", ""),
            # Upcoming CBB marquee game
            (201, 2, 9, "Kansas", "Duke", 12, 11, None, None, "-2.50", -2.5, 0,
             "2026-12-27T20:00:00+00:00", "scheduled", "d1", "d1", 0, "2026-12-27", None, None, 86.2, None,
             "/cbb/picks/2027/game-201", ""),
            # Low-BEV blowout CBB game (should NOT appear as Marquee Matchup)
            (202, 2, 9, "Duke", "High Point", 11, 14, None, None, "-26.00", -26.0, 0,
             "2026-12-27T18:00:00+00:00", "scheduled", "d1", "d1", 0, "2026-12-27", None, None, 12.0, None,
             "/cbb/picks/2027/game-202", ""),
        ],
    )
    con.executemany(
        "INSERT INTO game_impact(game_id, sport_id, year, closed, home_id, away_id, home_conf, away_conf, entrant, upset) "
        "VALUES (?, ?, ?, 0, ?, ?, '', '', 0, ?)",
        [
            (102, 1, 2026, 6, 5, 8.5),
            (103, 1, 2026, 1, 5, 24.0),
        ],
    )
    con.executemany(
        "INSERT INTO team_resume_seasons(sport_id, year, program_id, closed, conference, cors_rank, games, wins, losses, ties, "
        "skipped, perfect, played_sos, sor_prob, sor_rank, expected_wins, wins_vs_expected, cutline_expected, cutline_wab, avg_expected, avg_waa) "
        "VALUES (?, ?, ?, 0, ?, ?, ?, ?, ?, 0, 0, 0, 0.5, 0.25, ?, 11.0, 2.0, ?, 2.1, 10.0, 3.0)",
        [
            (2, 2027, 14, "Big South", 68, 14, 13, 1, 23, 10.9),
        ],
    )
    con.execute(
        "INSERT INTO couch_moves(sport_id, year, week, kind, program_id, conference, members, delta, catalyst, impact) "
        "VALUES (1, 2026, 16, 'idle', 6, 'Pac-12', 1, 0.58, 'Stanford 50–35 Oregon State', 0.42)"
    )
    con.execute(
        "INSERT INTO double_years(school_slug, name, academic_year, cfb_year, cbb_year, cfb_program_id, cbb_program_id, "
        "cfb_slug, cbb_slug, cfb_rank, cbb_rank, cfb_rating, cbb_rating, cfb_z, cbb_z, score, closed) "
        "VALUES ('texas', 'Texas', 2026, 2026, 2027, 2, 15, 'texas', 'texas', 2, 13, 26.2, 17.5, 2.1, 1.8, 3.9, 0)"
    )
    con.execute("INSERT INTO meta(key, value) VALUES ('release_id', 'test-wire-v1'), ('built_at_utc', '2026-12-25T13:05:00+00:00')")
    con.commit()


class WireIndexTests(unittest.TestCase):
    def setUp(self):
        self.con = sqlite3.connect(":memory:")
        self.con.row_factory = sqlite3.Row
        self.addCleanup(self.con.close)
        _seed_two_sport_db(self.con)

    def test_build_is_deterministic_and_filters_stale_and_blowouts(self):
        count1 = build_wire_index(self.con)
        rows1 = [dict(r) for r in load_wire_stories(self.con)]
        count2 = build_wire_index(self.con)
        rows2 = [dict(r) for r in load_wire_stories(self.con)]

        self.assertGreaterEqual(count1, 5)
        self.assertEqual(count1, count2)
        self.assertEqual(rows1, rows2)

        headlines = [r["headline"] for r in rows1]
        # CFP quarterfinal, recent Dec 24 bowl upset, CBB marquee, movers, résumé, couch, double appear.
        self.assertTrue(any("Miami" in h and "Utah" in h for h in headlines))
        self.assertTrue(any("Stanford" in h and "Oregon State" in h for h in headlines))
        self.assertTrue(any("Duke" in h and "Kansas" in h for h in headlines))
        # Stale September upset (game 103) and low-BEV blowout (game 202) are suppressed.
        self.assertFalse(any("Georgia" in h and "Stanford" in h for h in headlines))
        self.assertFalse(any("Duke" in h and "High Point" in h for h in headlines))
        # Every stored story links to a safe internal path.
        for r in rows1:
            self.assertTrue(r["evidence_href"].startswith("/"), r)

    def test_select_wire_stories_deduplicates_and_caps_repeats(self):
        def mk(i: int, sport: str, cat: str, subj: str, score: float, teams: tuple[str, ...] = ()) -> WireStory:
            return WireStory(
                story_id=f"id-{i}",
                sport=sport,
                category=cat,
                story_date="2026-12-25",
                score=score,
                kicker="Kicker",
                headline=f"Headline {i}",
                dek=f"Summary {i}.",
                evidence_label="Evidence",
                evidence_href="/cfb",
                subject_key=subj,
                facts={"i": i},
                team_keys=teams,
            )

        candidates = [
            mk(1, "cbb", "upset", "game:cbb:1", 90.0, ("cbb:a",)),
            mk(2, "cbb", "upset", "game:cbb:1", 80.0, ("cbb:a",)),  # duplicate subject
            mk(3, "cbb", "upset", "game:cbb:2", 85.0, ("cbb:b",)),
            mk(4, "cbb", "upset", "game:cbb:3", 82.0, ("cbb:c",)),  # 3rd cbb upset -> capped at 2 per (sport, cat)
            mk(5, "cfb", "upset", "game:cfb:1", 75.0, ("cfb:x",)),  # allowed: CFB gets upset slot!
            mk(6, "cfb", "movers", "mover:cfb:x", 70.0, ("cfb:x",)),
            mk(7, "cfb", "couch", "couch:cfb:x", 65.0, ("cfb:x",)),  # 3rd story for cfb:x -> capped at 2 per team
            mk(8, "cfb", "watch", "bad:href", 99.0),
        ]
        # Replace #8 with unsafe link to confirm rejection.
        candidates[-1] = WireStory(
            story_id="bad", sport="cfb", category="watch", story_date="2026-12-25", score=99.0,
            kicker="Bad", headline="Bad", dek="Bad", evidence_label="Bad",
            evidence_href="javascript:alert(1)", subject_key="bad", facts={},
        )
        chosen = select_wire_stories(candidates)
        ids = [s.story_id for s in chosen]
        self.assertEqual(ids, ["id-1", "id-3", "id-5", "id-6"])

    def test_homepage_wire_balances_both_sports(self):
        build_wire_index(self.con)
        home_stories = load_homepage_wire(self.con, limit=4)
        self.assertEqual(len(home_stories), 4)
        sports = {r["sport"] for r in home_stories}
        self.assertIn("cfb", sports)
        self.assertIn("cbb", sports)

    def test_legacy_db_without_wire_table_degrades_gracefully(self):
        self.con.execute("DROP TABLE wire_stories")
        self.assertFalse(has_wire_stories(self.con))
        self.assertEqual(load_wire_stories(self.con), [])
        self.assertEqual(wire_home_strip(self.con), "")
        page = render_wire(self.con)
        self.assertIn("quiet day", page.lower())

    def test_wire_rendering_filters_escaping_and_discovery(self):
        build_wire_index(self.con)
        # Inject an XSS payload into a story to verify strict HTML escaping.
        self.con.execute(
            "INSERT INTO wire_stories VALUES ('xss', 'cfb', 'watch', '2026-12-25', 99.9, '<k>', "
            "'<script>alert(1)</script>', 'Dek & \"quote\"', 'Link', '/cfb', 'xss', '{}')"
        )
        all_html = render_wire(self.con)
        self.assertNotIn("<script>alert(1)</script>", all_html)
        doc = html.fromstring(all_html)
        self.assertIn("The Wire", doc.xpath("string(//h1)"))
        self.assertEqual(doc.xpath("//meta[@name='robots']"), [])
        self.assertTrue(doc.xpath("//article[contains(@class,'wire-card')]"))

        cfb_doc = html.fromstring(render_wire(self.con, {"sport": "cfb"}))
        self.assertEqual(cfb_doc.xpath("//meta[@name='robots']/@content"), ["noindex"])
        self.assertTrue(all(s == "cfb" for s in cfb_doc.xpath("//article/@data-wire-sport")))

        cbb_doc = html.fromstring(render_wire(self.con, {"sport": "cbb"}))
        self.assertTrue(all(s == "cbb" for s in cbb_doc.xpath("//article/@data-wire-sport")))

        # Homepage includes Wire strip and nav link.
        home_doc = html.fromstring(render_front_page(self.con))
        self.assertTrue(home_doc.xpath("//section[@class='front-wire']"))
        self.assertEqual(home_doc.xpath("//header//a[@href='/wire']/text()"), ["The Wire"])

        # Sitemap & Atom feed include /wire and Wire stories.
        sm = sitemap_xml(self.con).decode("utf-8")
        self.assertIn("https://sportsrank.top/wire", sm)
        feed_root = ET.fromstring(combined_feed_xml(self.con))
        entry_ids = [e.text for e in feed_root.findall("a:entry/a:id", ATOM_NS)]
        self.assertTrue(any("/wire#" in eid for eid in entry_ids))

    def test_wsgi_wire_route_and_cache_headers(self):
        build_wire_index(self.con)
        self.con.commit()
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "test.sqlite3"
            disk = sqlite3.connect(db_path)
            self.con.backup(disk)
            disk.close()
            app = create_app(db_path, Path(__file__).resolve().parents[1] / "website")
            try:
                status, headers, body = _call(app, WIRE_PATH)
                self.assertEqual(status, 200)
                self.assertEqual(headers["Cache-Control"], "public, max-age=300, s-maxage=3600")
                self.assertIn(b"The Wire", body)

                status_f, _, body_f = _call(app, f"{WIRE_PATH}?sport=cbb")
                self.assertEqual(status_f, 200)
                self.assertIn(b'content="noindex"', body_f)
            finally:
                app.close()

    def test_couch_wins_restricts_to_idle_moves_and_offseason_sport_ages_out(self):
        # Replace idle couch move with Utah (not capped by MAX_PER_TEAM) and add a larger non-idle ('game') move
        # in a newer week: must select Utah's idle move and NOT emit a false "without playing" story for Georgia.
        self.con.execute("UPDATE couch_moves SET program_id = 3, conference = 'Big 12' WHERE sport_id = 1 AND week = 16")
        self.con.execute(
            "INSERT INTO couch_moves(sport_id, year, week, kind, program_id, conference, members, delta, catalyst, impact) "
            "VALUES (1, 2026, 17, 'game', 1, 'SEC', 1, 2.50, 'Texas 44–18 Boise State', 2.50)"
        )
        build_wire_index(self.con)
        couch_rows = [dict(r) for r in load_wire_stories(self.con) if r["category"] == "couch"]
        self.assertEqual(len(couch_rows), 1)
        self.assertIn("Utah", couch_rows[0]["headline"])
        self.assertNotIn("Georgia", couch_rows[0]["headline"])

        # Advance only basketball's clock to March: December football upsets and couch moves must age out.
        self.con.execute("UPDATE sports SET updated_at = '2027-03-10T11:00:00+00:00' WHERE slug = 'cbb'")
        build_wire_index(self.con)
        cfb_rows = [dict(r) for r in load_wire_stories(self.con, sport="cfb")]
        self.assertFalse(any(r["category"] in ("upset", "drama", "couch", "resume", "dead-heat") for r in cfb_rows), cfb_rows)


if __name__ == "__main__":
    unittest.main()
