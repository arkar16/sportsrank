"""Offline regression for the owner-approved November 30 recovery."""
from datetime import date, datetime
import gzip
import hashlib
import json
from unittest.mock import patch

from scripts import hosted_update as hosted
from scripts.hosted_state import StateError
from tests.test_archive_pipeline import connect
from tests.test_hosted_updates import HostedCase
from web.archive import reconstruct_cbb_archive, update_cbb_archive


DAY = date(2026, 11, 30)
KEY = "state/snapshots/cbb/2027/2026-11-30.json.gz"
STAMP = "2026-11-30T23:47:07+00:00"
FINALS = [
    (372666, "Florida State", "Florida A&M", "2026-11-03T02:15", 113, 69),
    (378699, "Temple", "UT Martin", "2026-11-23T23:00", 81, 90),
    (378728, "Georgetown", "UCLA", "2026-11-27T19:30", 63, 75),
    (378729, "Texas", "Saint Mary's", "2026-11-27T22:00", 76, 73),
]
TIPOFFS = [
    (375893, "Mercyhurst", "Mount Aloysius", "2026-12-14T17:00"),
    (375890, "Cincinnati", "Stetson", "2026-12-15T00:00"),
    (375894, "Wichita State", "Cameron", "2026-12-15T00:30"),
    (373148, "UC Davis", "California Baptist", "2026-12-15T02:00"),
    (375892, "Stanford", "Northern Colorado", "2026-12-15T03:00"),
    (375891, "Oregon State", "Arizona State", "2026-12-15T03:00"),
]


class NovemberRecovery(HostedCase):
    def setUp(self):
        super().setUp()
        self.path = self.archive("cbb", "2026-10-26T10:00:00Z")
        rows = [dict(id=42, season=2027, homeTeam="Home", awayTeam="Away", homeTeamId=11, awayTeamId=12,
                     status="final", homePoints=60, awayPoints=55, startDate="2026-11-01T20:00:00Z",
                     startTimeTbd=False, neutralSite=False)]
        games = FINALS + [(*game, None, None) for game in TIPOFFS]
        names = sorted({name for _, h, a, *_ in games for name in (h, a)} | {"TBD"})
        ids = {name: i for i, name in enumerate(names, 100)}
        slots = []
        insert = """INSERT INTO games
            (year,week,home_school_id,away_school_id,home_score,away_score,home_handicap,
             neutral_site,start_utc,date_only,home_division,away_division,provider_game_id,pick_path)
            VALUES (2027,?,?,?,?,?,?,?,?,?,'d1',?,?,?)"""
        with connect(self.path) as db, db:
            # This opener establishes the October 26 preseason cutoff, as in the active archive.
            db.execute("""INSERT INTO games (year,week,home_school_id,away_school_id,home_score,away_score,
                neutral_site,start_utc,home_division,away_division,provider_game_id)
                VALUES (2027,0,1,2,60,55,0,'2026-11-01T20:00','d1','d1','42')""")
            for name, tid in ids.items():
                db.execute("INSERT INTO schools VALUES (?,?,?,?)", (tid, name, str(tid), tid))
                if name not in ("TBD", "Mount Aloysius", "Cameron"):
                    db.execute("INSERT INTO rankings VALUES (1,?,?,0,'0–0',0,0,0)", (tid, tid))
            for pid, home, away, tip, hs, aws in games:
                tournament = hs is not None and pid != 372666
                old_tip = ("2026-12-14T05:00" if hs is None else
                           "2026-11-23T22:30" if pid == 378699 else tip)
                prior = (6 if hs is None else 1, ids[home], ids["TBD" if tournament else away],
                         112 if pid == 372666 else None, 69 if pid == 372666 else None,
                         None if tournament else -1700, hs is not None, old_tip, hs is None,
                         "non-d1" if tournament or away in ("Mount Aloysius", "Cameron") else "d1",
                         str(pid), "/issued/nov2" if pid == 372666 else "")
                if tournament:
                    slots.append(prior)
                else:
                    db.execute(insert, prior)
                rows.append(dict(id=pid, season=2027, homeTeam=home, awayTeam=away, homeTeamId=ids[home],
                                 awayTeamId=ids[away], status="final" if hs is not None else "scheduled",
                                 homePoints=hs, awayPoints=aws, startDate=tip + ":00Z", startTimeTbd=False,
                                 neutralSite=hs is not None))
        # Week 4 was issued on 112–69. The unresolved tournament slots had never been priced.
        update_cbb_archive(self.path, games_json=self.batch(2027, []), updated_at="2026-11-23T13:00:00Z")
        with connect(self.path) as db, db:
            db.executemany(insert, slots)
        self.doc = dict(as_of=STAMP, pending=None, windows=[{}], responses={"games-0": dict(
            url=f"https://{hosted.BASKETBALL_HOST}/games", params={"season": 2027}, retrieved_at=STAMP,
            body=json.dumps(rows))})
        self.store.write(KEY, gzip.compress(json.dumps(self.doc).encode()), 0)

    def replay(self, *, day=DAY, **options):
        return hosted.run_update("cbb", data=self.data, store=self.store, replay_date=day,
                                 clock=lambda: datetime.fromisoformat("2026-12-02T15:00:00Z"),
                                 transport=self.fail, contest=self.fail, **options)

    def approve_fixture(self):
        # The portable suite uses a small fixture. Production pins the full retained capture.
        digest = hashlib.sha256(json.dumps(self.doc, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        return patch("scripts.hosted_cbb_repair.CAPTURE_SHA256", digest)

    def test_later_replay_and_retry_preserve_issued_pick(self):
        before = self.path.read_bytes()
        with self.approve_fixture():
            preview = self.replay(dry_run=True)
            self.assertEqual((preview["checkpoint"], preview["source_calls"], preview["changed"]), ("W5", 0, False))
            self.assertEqual(self.path.read_bytes(), before)
            result = self.replay()
            self.assertEqual((result["checkpoint"], result["source_calls"]), ("W5", 0))
            with connect(self.path) as db:
                for pid, home, away, _, hs, aws in FINALS:
                    row = db.execute("""SELECT h.canonical_name,a.canonical_name,home_score,away_score
                        FROM games JOIN schools h ON h.school_id=home_school_id JOIN schools a ON a.school_id=away_school_id
                        WHERE provider_game_id=?""", (str(pid),)).fetchone()
                    self.assertEqual(row, (home, away, hs, aws))
                for pid, _, _, tip in TIPOFFS:
                    self.assertEqual(db.execute("SELECT start_utc,date_only,week FROM games WHERE provider_game_id=?",
                                                (str(pid),)).fetchone(), (tip, 0, 7))
                self.assertEqual(db.execute("SELECT home_handicap,pick_path FROM games WHERE provider_game_id='372666'")
                                 .fetchone(), (-1700, "/issued/nov2"))
            repaired = self.path.read_bytes()
            self.assertFalse(self.replay()["changed"])
            self.assertEqual(self.path.read_bytes(), repaired)

    def test_unapproved_capture_or_date_fails_before_writing(self):
        before = self.path.read_bytes()
        with self.assertRaisesRegex(StateError, "snapshot"):
            self.replay()
        with self.assertRaises(StateError):
            self.replay(day=date(2026, 11, 29))
        with self.assertRaises(StateError):
            self.replay(mode="daily")
        self.assertEqual(self.path.read_bytes(), before)

    def test_cold_rebuild_uses_the_score_known_at_each_issued_checkpoint(self):
        standings = """SELECT code,s.canonical_name,rank,rating,mov,sos FROM rankings
            JOIN checkpoints USING(checkpoint_id) JOIN schools s USING(school_id)
            WHERE sort_order BETWEEN 2 AND ? ORDER BY sort_order,school_id"""
        with connect(self.path) as db:
            old = db.execute(standings, (4,)).fetchall()
        with self.approve_fixture():
            self.assertEqual(self.replay()["checkpoint"], "W5")
        with connect(self.path) as db, db:
            self.assertEqual(db.execute(standings, (4,)).fetchall(), old)
            all_weeks = db.execute(standings, (5,)).fetchall()
            self.assertGreater(len(all_weeks), len(old))
            db.execute("""UPDATE rankings SET rating=999999 WHERE checkpoint_id IN
                (SELECT checkpoint_id FROM checkpoints WHERE code IN ('W2','W5'))""")
        reconstruct_cbb_archive(self.path)
        with connect(self.path) as db:
            self.assertEqual(db.execute(standings, (5,)).fetchall(), all_weeks)

    def test_unexpected_archive_state_rolls_back_the_entire_batch(self):
        mutations = [("home_score=111", "372666"), ("home_handicap=-375", "378728"),
                     ("pick_path='/issued/dec14'", "375891"), ("start_utc='2026-12-13T05:00'", "375891")]
        base = self.path.read_bytes()
        for assignment, pid in mutations:
            with self.subTest(assignment=assignment), self.approve_fixture():
                self.path.write_bytes(base)
                with connect(self.path) as db, db:
                    db.execute(f"UPDATE games SET {assignment} WHERE provider_game_id=?", (pid,))
                before = self.path.read_bytes()
                with self.assertRaisesRegex(StateError, pid):
                    self.replay()
                self.assertEqual(self.path.read_bytes(), before)

    def test_regular_final_validation_survives_recovery(self):
        with self.assertRaisesRegex(ValueError, "Conflicting final score"):
            hosted.run_update("cbb", data=self.data, store=self.store, dry_run=True,
                              clock=lambda: datetime.fromisoformat(STAMP), transport=self.fail, contest=self.fail)
        with connect(self.path) as db, db:
            db.execute("UPDATE games SET home_score=63 WHERE provider_game_id='42'")
        before = self.path.read_bytes()
        with self.approve_fixture(), self.assertRaisesRegex(ValueError, "Conflicting final score"):
            self.replay()
        self.assertEqual(self.path.read_bytes(), before)

    def test_recovery_refuses_to_replace_a_week_already_issued(self):
        with connect(self.path) as db, db:
            db.execute("""INSERT INTO checkpoints(year,code,label,sort_order,cutoff_utc)
                VALUES (2027,'W5','Week 5',5,'2026-11-30T11:00:00+00:00')""")
        before = self.path.read_bytes()
        with self.approve_fixture(), self.assertRaisesRegex(StateError, "last issued week"):
            self.replay()
        self.assertEqual(self.path.read_bytes(), before)
