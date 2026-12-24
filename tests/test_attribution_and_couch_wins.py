"""Football receipts reconcile to unrounded replay state. Only closed weeks count."""
from __future__ import annotations

from contextlib import closing
from dataclasses import replace
import json
from math import fsum
import sqlite3
import unittest

from lxml import html

from cfb.attribution import attribute_seasons
from cfb.cors_v1 import CompletedGame, SeasonInput, replay_seasons
from tests.archive_site import private_archive
from web.archive import _read_cfb_inputs
from web.attribution_index import (
    ATTRIBUTION_SCHEMA_DDL, couch_boards, couch_wins_panel, export_attribution_tables,
    has_attribution_tables, rating_receipt_panel, why_above,
)
from web.render_couch_wins import render_couch_wins
from web.render_why_above import render_why_above
from web.schema import init_database

RECEIPT = ("own_preseason", "opp_preseason", "own_games", "non_played_games")
GAP = ("preseason", "one_team_games", "head_to_head", "neither_played")
PANEL = {"key", "category", "label", "headline", "verdict", "href", "accent", "card_text"}
ATTACK = '"><script>alert(1)</script>'


class ArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        uri = private_archive("cfb").resolve().as_uri() + "?mode=ro&immutable=1"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            db.row_factory = sqlite3.Row
            inputs = _read_cfb_inputs(db)
        # The Dec 24 archive already has partial W17 scores but only W16 is ranked.
        cls.years = {s.year: s for s in attribute_seasons(
            inputs, years={2011, 2019, 2020, 2023, 2026}, through_weeks={2026: 16})}

    def test_real_ratings_and_every_gap_component_reconcile(self):
        for year, a, b in ((2011, "Alabama", "LSU"), (2019, "Ohio State", "LSU"),
                           (2023, "Michigan", "Georgia"), (2026, "Texas", "Wake Forest"),
                           (2026, "Texas", "Georgia")):
            with self.subTest(year=year, a=a, b=b):
                season = self.years[year]
                for team in (a, b):
                    receipt = season.receipt(team)
                    rating = season.ratings[season.teams.index(team)]
                    self.assertAlmostEqual(fsum(receipt[k] for k in RECEIPT), rating, delta=1e-9)
                    self.assertEqual(len(receipt["top_indirect"]), 5)
                    for g, _ in receipt["top_indirect"]:
                        self.assertNotIn(team, (g.home_team, g.away_team))
                gap = season.gap(a, b)
                actual = season.receipt(a)["rating"] - season.receipt(b)["rating"]
                self.assertAlmostEqual(fsum(gap[k] for k in GAP), actual, delta=1e-9)
                self.assertEqual(len(gap["for_a"]), 5)
                self.assertEqual(len(gap["for_b"]), 5)
                self.assertTrue(all(v > 0 for _, v in gap["for_a"]))
                self.assertTrue(all(v < 0 for _, v in gap["for_b"]))
                reverse = season.gap(b, a)
                for k in GAP:
                    self.assertAlmostEqual(gap[k], -reverse[k], delta=1e-9)
        self.assertAlmostEqual(self.years[2011].gap("Alabama", "LSU")["head_to_head"], 3.71068246, places=6)
        gap = self.years[2023].gap("Michigan", "Georgia")
        self.assertAlmostEqual(gap["gap"], .57564643, places=6)
        self.assertAlmostEqual(gap["neither_played"], 1.52991365, places=6)
        self.assertEqual(max(g.week for g in self.years[2026].games), 16)

    def test_conference_and_individual_catalysts_are_distinct_from_idle_weeks(self):
        big12 = {m.kind: m for m in self.years[2020].couch_wins if m.team is None and m.conference == "Big 12"
                 and m.week == 18 and m.delta > 0}
        self.assertEqual(big12["idle"].members, 5)
        self.assertAlmostEqual(big12["idle"].delta, 1.081942999, places=6)
        self.assertEqual(big12["game"].members, 9)
        self.assertAlmostEqual(big12["game"].delta, .568923716, places=6)
        for move in big12.values():
            g = move.catalyst
            self.assertEqual((g.home_team, g.home_score, g.away_team, g.away_score), ("Oklahoma", 55, "Florida", 20))
        indiana = [m for m in self.years[2026].couch_wins if m.team == "Indiana"]
        self.assertFalse(any(m.week == 2 and m.kind == "idle" for m in indiana))  # played Howard
        gain = next(m for m in indiana if m.kind == "game" and m.delta > 0)
        self.assertEqual((gain.catalyst.home_team, gain.catalyst.away_team), ("North Texas", "UNLV"))
        self.assertAlmostEqual(gain.delta, 1.39486733, places=6)
        loss = next(m for m in indiana if m.kind == "idle" and m.week == 10)
        self.assertAlmostEqual(loss.delta, -.62205723, places=6)


def _inputs():
    members = (("A", "East"), ("B", "East"), ("C", "East"), ("D", "West"))
    games = (
        CompletedGame(0, "B", "fbs", 7, "A", "fbs", 10, True),
        CompletedGame(1, "A", "fbs", 90, ATTACK, "fcs", 0, False),
        CompletedGame(1, "B", "fbs", 17, "Other", "ii", 21, False),
        CompletedGame(2, "FCS", "fcs", 13, "B", "fbs", 21, False),
        CompletedGame(2, "C", "fbs", 10, "D", "fbs", 31, True),
    )
    return [SeasonInput(2002, members, games), SeasonInput(2003, members[:3], games[:-1]),
            SeasonInput(2004, (*members, (ATTACK, "West")), games, is_final=False)]


class ModelTests(unittest.TestCase):
    def test_fcs_raw_tier_other_entrants_and_returning_priors(self):
        inputs = _inputs()
        results = list(attribute_seasons(inputs))
        replays, state = replay_seasons(inputs, track_sources=True)
        for season, replay in zip(results, replays, strict=True):
            for team in season.teams:
                r = season.receipt(team)
                pre, _ = replay.rating_sources["PRESEASON"][team]
                inherited, weight = replay.rating_sources["W2"][team]
                self.assertAlmostEqual(r["own_preseason"], pre * weight, delta=1e-9)
                self.assertAlmostEqual(r["own_preseason"] + r["opp_preseason"], inherited, delta=1e-9)
                if season.year == 2004:
                    self.assertAlmostEqual(fsum(r[k] for k in RECEIPT), state.prev_fast[team], delta=1e-9)

    def test_empty_season(self):
        result, = attribute_seasons([replace(_inputs()[0], completed_games=())])
        self.assertEqual(result.gap("A", "B")["gap"], 0.0)
        self.assertEqual(result.receipt("B")["top_indirect"], [])
        self.assertFalse(result.couch_wins)

    def test_pooled_opponent_on_roster_is_still_a_participant(self):
        result = list(attribute_seasons(_inputs()))[-1]
        self.assertFalse(any(m.week == 1 and m.team == ATTACK and m.kind == "idle" for m in result.couch_wins))
        self.assertTrue(all(ATTACK not in (m.catalyst.home_team, m.catalyst.away_team)
                            for m in result.couch_wins if m.team == ATTACK))


class WebTests(unittest.TestCase):
    def setUp(self):
        self.db = db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        init_database(db)
        db.executemany("INSERT INTO sports(sport_id,slug,name,classification,current_season) VALUES (?,?,?,?,?)",
                       [(1, "cfb", "Football", "FBS", 2004), (2, "cbb", "Basketball", "D1", 2027)])
        db.executemany("INSERT INTO seasons(season_id,sport_id,year,label,latest_checkpoint) VALUES (?,?,?,?,?)",
                       [(1, 1, 2004, "2004", "W2"), (2, 2, 2027, "2026–27", "LIVE")])
        self.inputs = _inputs()
        rows = replay_seasons(self.inputs)[0][-1].weekly_rankings[2]
        db.execute("INSERT INTO checkpoints(checkpoint_id,season_id,code,label,sort_order) VALUES (1,1,'W2','Week 2',2)")
        for i, r in enumerate(sorted(rows, key=lambda row: row["school"]), 1):
            db.execute("INSERT INTO programs(program_id,sport_id,slug,canonical_name) VALUES (?,1,?,?)",
                       (i, f"team-{i}", r["school"]))
            db.execute("INSERT INTO rankings VALUES (1,?,?,?,?,?,?,NULL,NULL)",
                       (i, r["rank"], r["cors"], float(r["cors"]), r["record"], r["conference"]))
        self.ids = dict(db.execute("SELECT canonical_name, program_id FROM programs"))
        for i in range(11, 15):
            db.execute("INSERT INTO programs(program_id,sport_id,slug,canonical_name) VALUES (?,2,?,?)",
                       (i, f"school-{i}", f"School {i}"))
        for order, code in [(0, "W0"), (1, "W1"), (2, "W2"), (9990, "LIVE"), (9999, "FINAL")]:
            db.execute("INSERT INTO checkpoints(checkpoint_id,season_id,code,label,sort_order) VALUES (?,2,?,?,?)",
                       (10 + order, code, code, order))
            for pid in range(11, 15):
                value = (pid - 12.5) * order
                record = "1–0" if pid == 12 and order else "0–0"
                db.execute("INSERT INTO rankings VALUES (?,?,?,?,?,?,'East',NULL,NULL)",
                           (10 + order, pid, pid - 10, str(value), value, record))
        db.execute("INSERT INTO games(season_id,week,home_school,away_school,home_program_id,away_program_id,"
                   "home_score,away_score) VALUES (2,0,'School 11','School 12',11,12,60,59)")

    def export(self):
        # An already scored game beyond W2 must not leak into any published receipt.
        last = self.inputs[-1]
        future = replace(last.completed_games[0], week=3, home_score=80)
        return export_attribution_tables(self.db, inputs=[*self.inputs[:-1], replace(
            last, completed_games=(*last.completed_games, future))])

    def test_absent_tables_and_live_basketball_fallback(self):
        for table in ("rating_receipts", "attribution_seasons", "couch_moves"):
            self.db.execute(f"DROP TABLE IF EXISTS {table}")
        self.assertFalse(has_attribution_tables(self.db))
        self.assertIsNone(why_above(self.db, 2004, 1, 2))
        self.assertIsNone(couch_wins_panel(self.db, "cfb", 1, 2004))
        self.assertIsNone(rating_receipt_panel(self.db, "cfb", 1, 2004))
        self.assertIn("No football rating receipts", render_why_above(self.db, "cfb", {}))
        self.assertIn("No qualifying Couch Wins", render_couch_wins(self.db, "cfb", {}))
        self.assertIn("School 14", render_couch_wins(self.db, "cbb", {}))
        self.assertIsNone(render_why_above(self.db, "cbb", {}))

    def test_export_parity_idempotence_and_mismatched_checkpoint(self):
        self.db.executescript(ATTRIBUTION_SCHEMA_DDL)
        stats = self.export()
        self.assertEqual(stats, self.export())
        self.assertEqual(stats["rating_receipts"], 5)
        result = why_above(self.db, 2004, self.ids["A"], self.ids["B"])
        season = list(attribute_seasons(self.inputs))[-1]
        for key in GAP:
            self.assertAlmostEqual(result[key], season.gap("A", "B")[key], delta=1e-5)
        self.assertLessEqual(max(g.week for g, _ in result["a"]["top_indirect"]), 2)
        self.db.execute("UPDATE rankings SET rating_num=99 WHERE checkpoint_id=1")
        self.assertEqual(self.export()["attribution_skipped_seasons"], 1)
        self.assertIsNone(why_above(self.db, 2004, 1, 2))

    def test_game_points_z7_compression_and_legacy_decode(self):
        import struct
        from web.attribution_index import _decode_game_points, _encode_game_points

        self.db.executescript(ATTRIBUTION_SCHEMA_DDL)
        self.export()
        blob = self.db.execute("SELECT game_points FROM rating_receipts LIMIT 1").fetchone()[0]
        self.assertTrue(blob.startswith(b"Z7"))

        sample = [0.0, 1.2345678, -4.5678912, 12.5, -0.0000003]
        enc = _encode_game_points(sample)
        self.assertTrue(enc.startswith(b"Z7"))
        for a, b in zip(sample, _decode_game_points(enc, len(sample)), strict=True):
            self.assertAlmostEqual(a, b, delta=1e-6)

        big = [250.25, -310.75, 0.125]
        enc_big = _encode_game_points(big)
        self.assertTrue(enc_big.startswith(b"Z8"))
        self.assertEqual(_decode_game_points(enc_big, len(big)), tuple(big))

        raw_legacy = struct.pack(f"<{len(sample)}d", *sample)
        self.assertEqual(_decode_game_points(raw_legacy, len(sample)), tuple(sample))
        self.assertEqual(_decode_game_points(b"", 0), ())

    def test_cbb_uses_completed_games_records_and_weekly_transitions(self):
        for exported in (False, True):
            if exported:
                self.export()
            boards = couch_boards(self.db, "cbb", 2027)
            self.assertEqual({(r["week"], r["program_id"]) for r in boards["idle", False]},
                             {(1, 13), (1, 14), (2, 11), (2, 12), (2, 13), (2, 14)})
            conf, = boards["idle", True]
            self.assertEqual((conf["members"], conf["delta"]), (2, 1.0))
        self.assertIn("School 14", render_couch_wins(self.db, "cbb", {"season": "all", "team": "school-14"}))

    def test_pages_and_cards_escape_names_and_inputs(self):
        self.export()
        self.db.execute("PRAGMA query_only=ON")
        for render, sport, path in [(render_why_above, "cfb", "why-above"),
                                    (render_couch_wins, "cfb", "couch-wins"),
                                    (render_couch_wins, "cbb", "couch-wins")]:
            with self.subTest(sport=sport, path=path):
                query = dict(season=ATTACK, a=f"team-{self.ids[ATTACK]}", b=ATTACK, team=ATTACK + "x")
                page = render(self.db, sport, query)
                self.assertNotIn("<script>alert", page)
                doc = html.fromstring(page)
                self.assertTrue(doc.xpath('//form[@method="get"]'))
                self.assertTrue(doc.xpath('//link[@rel="canonical"]/@href')[0].endswith(f"/{sport}/{path}"))
                spec = json.loads(doc.xpath('//*[@class="share-card-bar"]/@data-card-spec')[0])
                self.assertIn(f"/{sport}/{path}?", spec["url"])
                if path == "why-above":
                    self.assertIn(ATTACK, spec["title"])
                    self.assertTrue(doc.xpath('//svg[@role="img"]'))
                    self.assertTrue(doc.xpath('//a[@href="/cfb/rewrite-history"]'))
                    for text in ("Preseason", "Games involving one team", "Head-to-head", "Games involving neither",
                                 "Total gap", "Rating’s Receipt"):
                        self.assertIn(text, page)
                else:
                    self.assertIn("Conference idle weeks", page)

    def test_file_panel_contract(self):
        self.export()
        for provider, sport, pid, year in [(rating_receipt_panel, "cfb", self.ids["B"], 2004),
                                          (couch_wins_panel, "cfb", self.ids["B"], 2004),
                                          (couch_wins_panel, "cbb", 14, 2027)]:
            panel = provider(self.db, sport, pid, year)
            self.assertEqual(set(panel), PANEL)
            self.assertTrue(panel["href"].startswith(f"/{sport}/"))
            self.assertRegex(panel["headline"], r"^[+−]\d+\.\d{2}$")
        self.assertIsNone(rating_receipt_panel(self.db, "cbb", 14, 2027))
        self.assertIsNone(couch_wins_panel(self.db, "cfb", 1234, 2004))
