"""Offline manifest validation, guarded repairs and optional bowl acquisition."""
from contextlib import closing
from copy import deepcopy
from datetime import date
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import hosted_cbb_repair as repair, hosted_update as hosted
from scripts.hosted_state import StateError
from tests.test_hosted_updates import HostedCase, when
from web.archive import ARCHIVE_DDL


class ManifestTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.path = Path(work.name) / "manifest.json"

    def test_expected_scope_and_capture_checkpoints(self):
        doc = repair.load_manifest()
        self.assertEqual((len(doc["sites"]), len(doc["shifts"]), len(doc["dispositions"])), (20, 8, 1))
        self.assertEqual((len(doc["aliases"]), sum(r["other"] is None for r in doc["aliases"])), (56, 12))
        self.assertEqual([r["keep"] for r in doc["aliases"] if "evidence" in r], [118538, 74036])
        self.assertEqual(hosted.CBB_REPLAY_CHECKPOINTS[date(2026, 12, 21)], "W8")

    def test_schema_rejects_drift_duplicates_and_unsigned_conflicts(self):
        edits = [
            lambda d: d.update(version=True),
            lambda d: d.update(extra=[]),
            lambda d: d["captures"][0].update(sha256="f" * 63),
            lambda d: d["captures"].append(d["captures"][0]),
            lambda d: d["sites"][0].update(neutral=1),
            lambda d: d["shifts"][0].update(after="not-a-time"),
            lambda d: d["shifts"][0].update(id=d["sites"][0]["id"]),
            lambda d: d["dispositions"][0].update(status="deleted"),
            lambda d: d["aliases"][0].update(drop=d["aliases"][0]["keep"]),
            lambda d: d["aliases"][0].update(score=[1, -1]),
            lambda d: d["aliases"][0].update(other=[0, 10]),
            lambda d: d["aliases"][0].update(teams=["same", "same"]),
        ]
        for i, edit in enumerate(edits):
            doc = deepcopy(repair.MANIFEST)
            edit(doc)
            self.path.write_text(json.dumps(doc))
            with self.subTest(index=i), self.assertRaises(StateError):
                repair.load_manifest(self.path)
        self.path.write_text('{"version":1,"version":1}')
        with self.assertRaisesRegex(StateError, "Repeated key"):
            repair.load_manifest(self.path)

    def test_ingestion_resolves_verified_aliases_and_rejects_unknown_conflicts(self):
        keep = dict(provider_game_id=74036, start_utc="2012-12-23T21:00:00Z", date_only=False,
                    home_team="New Orleans", away_team="Boise State", home_score=51, away_score=67)
        drop = dict(keep, provider_game_id=74035, home_score=49)
        self.assertEqual(repair.canonical_games(2013, [drop, keep]), [keep])
        with self.assertRaisesRegex(StateError, "Missing canonical"):
            repair.canonical_games(2013, [drop])
        with self.assertRaisesRegex(StateError, "score conflict"):
            repair.canonical_games(2013, [keep, dict(drop, home_score=52)])
        swapped = dict(drop, provider_game_id=901, home_team="Boise State", away_team="New Orleans",
                       home_score=67, away_score=49)
        with self.assertRaisesRegex(StateError, "score conflict"):
            repair.canonical_games(2013, [keep, swapped])
        later = dict(swapped, start_utc="2012-12-26T21:00:00Z")
        self.assertEqual(repair.canonical_games(2013, [keep, later]), [keep, later])

    def test_aliases_validate_all_scores_before_deleting_and_preserve_other_tips(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript(ARCHIVE_DDL)
            db.executescript("""
                INSERT INTO schools VALUES(1,'A','a',1),(2,'B','b',2);
                INSERT INTO seasons(year,label,latest_checkpoint) VALUES(2013,'2013','FINAL');
                INSERT INTO games(year,week,home_school_id,away_school_id,start_utc,home_score,away_score,provider_game_id)
                VALUES(2013,1,1,2,'2012-11-09T02:00',51,67,'10'),
                      (2013,1,2,1,'2012-11-09T02:00',67,49,'11'),
                      (2013,2,1,2,'2012-11-16T01:00',51,67,'12'),
                      (2013,2,2,1,'2012-11-16T01:00',67,55,'13'),
                      (2013,3,1,2,'2012-11-22T01:00',62,69,'14');
            """)
            first = dict(year=2013, tip="2012-11-09T02:00", teams=["A", "B"], keep=10, drop=11,
                         score=[51, 67], other=[49, 67], evidence="https://example.org/box")
            second = dict(first, tip="2012-11-16T01:00", keep=12, drop=13, other=[51, 67])
            with self.assertRaisesRegex(StateError, "score conflict"):
                repair.apply_aliases(db, [first, second])
            self.assertEqual(db.execute("SELECT count(*) FROM games").fetchone()[0], 5)
            db.execute("UPDATE games SET away_score=51 WHERE provider_game_id='13'")
            db.execute("UPDATE games SET pick_path='/issued' WHERE provider_game_id='11'")
            with self.assertRaisesRegex(StateError, "Unexpected fixture"):
                repair.apply_aliases(db, [first])
            db.execute("UPDATE games SET pick_path=''")
            self.assertEqual(repair.apply_aliases(db, [second, first]), [first, second])
            self.assertEqual(list(db.execute("SELECT provider_game_id FROM games ORDER BY 1")), [("10",), ("12",), ("14",)])

    def test_cancellation_and_site_diff_are_idempotent_and_score_conflict_rolls_back(self):
        path = self.path.with_suffix(".sqlite3")
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript(ARCHIVE_DDL)
            db.executescript("""
                INSERT INTO schools VALUES(1,'A','a',1),(2,'B','b',2);
                INSERT INTO seasons(year,label,latest_checkpoint) VALUES(2027,'2027','W7');
                INSERT INTO checkpoints(year,code,label,sort_order,cutoff_utc)
                VALUES(2027,'W7','Week 7',7,'2026-12-14T11:00:00+00:00');
                INSERT INTO games(game_id,year,week,home_school_id,away_school_id,start_utc,home_score,away_score,
                                  home_handicap,provider_game_id,date_only)
                VALUES(1,2027,3,1,2,'2026-11-14T21:00',46,71,-158,'374956',0),
                      (2,2027,10,1,2,'2027-01-06T05:00',NULL,NULL,-243,'373408',1);
                CREATE TABLE cbb_game_sources(game_id,source_game_id);
                INSERT INTO cbb_game_sources VALUES(1,'401925889'),(2,'401911971');
            """)
        game = dict(home_team="A", away_team="B", start_utc="2026-11-14T21:00:00Z",
                    source_game_id="401925889", provider_game_id=374956, neutral_site=True, home_score=46, away_score=71)
        cancel = dict(home_team="A", away_team="B", provider_game_id=373408,
                      source_game_id="401911971", disposition="cancelled")
        doc = deepcopy(repair.MANIFEST)
        doc["dispositions"][0]["status"] = "cancelled"
        with patch.object(repair, "MANIFEST", doc), patch.object(repair, "COURTS", {374956: repair.COURTS[374956]}), \
                patch.object(repair, "PREVIEW_TIPS", {}):
            with self.assertRaisesRegex(StateError, "score conflict"):
                repair.reconcile_december(path, [dict(game, away_score=70), cancel])
            with self.assertRaisesRegex(StateError, "373408"):
                repair.reconcile_december(path, [game, dict(cancel, disposition="postponed")])
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("SELECT neutral_site FROM games WHERE game_id=1").fetchone(), (0,))
            self.assertEqual(repair.reconcile_december(path, [game, cancel]), [
                dict(id=373408, field="disposition", before="scheduled", after="cancelled"),
                dict(id=374956, field="neutral_site", before=False, after=True),
            ])
            self.assertEqual(repair.reconcile_december(path, [cancel, game]), [])
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(list(db.execute("SELECT * FROM cancelled_games")), [(2,)])


class DailyBowls(HostedCase):
    def setUp(self):
        super().setUp()
        self.path = self.archive("cfb", "2026-08-01T00:00:00Z")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript("""
                INSERT INTO schools VALUES(3,'Third','third',NULL),(4,'Fourth','fourth',NULL);
                INSERT INTO rankings VALUES(1,3,3,0,'0-0',0,0,0),(1,4,4,0,'0-0',0,0,0);
                INSERT INTO games(year,week,home_school_id,away_school_id,home_division,away_division,
                                  neutral_site,start_utc,provider_game_id,postseason)
                VALUES(2026,16,1,2,'fbs','fbs',1,'2026-12-16T02:00','801',1),
                      (2026,16,3,4,'fbs','fbs',1,'2026-12-19T18:00','802',1);
            """)
        self.options = dict(data=self.data, store=self.store, clock=lambda: when("2026-12-16T13:00:00Z"))
        self.enterContext(patch.dict(os.environ, {"SPORTSRANK_DAILY_BOWLS": ""}))

    def test_off_by_default_and_dry_run_observes_toggle_and_eastern_game_day(self):
        with patch.object(hosted, "http_transport", side_effect=self.fail):
            result = hosted.run_update("cfb", **self.options, transport=self.fail)
            self.assertFalse(result["changed"])
            self.assertNotIn("source_calls", result)
            with patch.dict(os.environ, {"SPORTSRANK_DAILY_BOWLS": "1"}):
                result = hosted.run_update("cfb", **self.options, dry_run=True)
                self.assertEqual(result["status"], "would acquire")
                disabled = hosted.run_update("cfb", **self.options, daily_bowls=False, transport=self.fail)
                self.assertFalse(disabled["changed"])
            with closing(sqlite3.connect(self.path)) as db:
                self.assertEqual(hosted.daily_bowl_ids(db, 2026, when("2026-12-16T04:00:00Z")), [])
                self.assertEqual(hosted.daily_bowl_ids(db, 2026, self.options["clock"]()), ["801"])

    def acquire(self, completed):
        self.calls = []
        game = dict(id=801, season=2026, week=1, seasonType="postseason", neutralSite=True,
                    homeTeam="Home", awayTeam="Away", homeClassification="fbs", awayClassification="fbs",
                    startDate="2026-12-16T02:00:00Z", startTimeTBD=False, completed=False)
        future = dict(game, id=802, homeTeam="Third", awayTeam="Fourth", startDate="2026-12-19T18:00:00Z")
        if completed:
            game.update(completed=True, homePoints=14, awayPoints=17)

        def transport(method, url, *, params):
            self.calls.append(url.rsplit("/", 1)[1])
            return json.dumps([game, future] if url.endswith("/games") else []).encode()

        return hosted.run_update("cfb", **self.options, daily_bowls=True, transport=transport)

    def test_no_new_final_skips_lines_and_reuses_retained_cycle(self):
        before = self.path.read_bytes()
        report = self.acquire(False)
        self.assertEqual((report["status"], report["changed"], self.calls), ("no new bowl finals", False, ["games"]))
        self.assertEqual(self.path.read_bytes(), before)
        again = hosted.run_update("cfb", **self.options, daily_bowls=True, transport=self.fail)
        self.assertEqual((again["changed"], again["source_calls"]), (False, 0))

    def test_new_final_grades_midweek_without_closing_the_whole_week(self):
        report = self.acquire(True)
        self.assertEqual((report["changed"], self.calls), (True, ["games", "lines"]))
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(list(db.execute("SELECT home_score,away_score FROM games ORDER BY provider_game_id")),
                             [(14, 17), (None, None)])
            self.assertIsNone(db.execute("SELECT 1 FROM checkpoints WHERE code='W16'").fetchone())
