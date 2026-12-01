"""Offline regression for the owner-approved November 30 recovery."""
from datetime import date, datetime
import gzip
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from scripts import hosted_archives, native_sport_job as native
from scripts import hosted_update as hosted
from scripts.hosted_state import LEDGERS, StateError
from tests.test_archive_pipeline import connect
from tests.test_hosted_updates import HostedCase, official
from web.archive import reconstruct_cbb_archive, update_cbb_archive
from web.release_binding import candidate_id


DAY = date(2026, 11, 30)
KEY = "state/snapshots/cbb/2027/2026-11-30.json.gz"
STAMP = "2026-11-30T23:47:07+00:00"
DAILY_DAY = date(2026, 12, 1)
DAILY_KEY = "state/snapshots/cbb/2027/2026-12-01.json.gz"
DAILY_STAMP = "2026-12-01T11:00:07+00:00"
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

    def replay(self, *, day=DAY, data=None, **options):
        return hosted.run_update("cbb", data=self.data if data is None else data, store=self.store, replay_date=day,
                                 clock=lambda: datetime.fromisoformat("2026-12-02T15:00:00Z"),
                                 transport=self.fail, contest=self.fail, **options)

    def approve_fixture(self):
        # The portable suite uses a small fixture. Production pins the full retained capture.
        digest = hashlib.sha256(json.dumps(self.doc, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        return patch("scripts.hosted_cbb_repair.CAPTURE_SHA256", digest)

    def daily_snapshot(self):
        response = self.doc["responses"]["games-0"]
        rows = json.loads(response["body"])
        rows.append(dict(rows[0], id=43, homePoints=77, awayPoints=59, startDate="2026-12-01T00:00:00Z"))
        return dict(self.doc, as_of=DAILY_STAMP, responses={"games-0": dict(
            response, retrieved_at=DAILY_STAMP, body=json.dumps(rows))})

    def test_december_first_replay_updates_live_and_preserves_issued_weeks(self):
        with self.approve_fixture():
            self.assertEqual(self.replay()["checkpoint"], "W5")
        with connect(self.path) as db:
            issued = official(db)
        self.store.write(DAILY_KEY, gzip.compress(json.dumps(self.daily_snapshot()).encode()), 0)

        result = self.replay(day=DAILY_DAY)

        self.assertEqual((result["changed"], result["mode"], result["checkpoint"], result["source_calls"]),
                         (True, "daily", "LIVE", 0))
        with connect(self.path) as db:
            self.assertEqual(official(db), issued)
            self.assertEqual(db.execute("SELECT cutoff_utc FROM checkpoints WHERE code='LIVE'").fetchone(),
                             (DAILY_STAMP,))
            self.assertEqual(db.execute("SELECT home_score,away_score FROM games WHERE provider_game_id='43'").fetchone(),
                             (77, 59))

    def test_december_first_replay_requires_an_issued_week_five(self):
        daily = self.daily_snapshot()
        response = daily["responses"]["games-0"]
        rows = json.loads(response["body"])
        # Even if the daily capture omits the corrected fixtures, it cannot bypass Week 5.
        response["body"] = json.dumps([rows[0], rows[-1]])
        self.store.write(DAILY_KEY, gzip.compress(json.dumps(daily).encode()), 0)
        before = self.path.read_bytes()
        with self.assertRaisesRegex(StateError, "issued Week 5 checkpoint"):
            self.replay(day=DAILY_DAY)
        self.assertEqual(self.path.read_bytes(), before)

    def test_december_first_replay_requires_a_complete_matching_capture(self):
        with self.approve_fixture():
            self.assertEqual(self.replay()["checkpoint"], "W5")
        before = self.path.read_bytes()
        with self.assertRaisesRegex(StateError, "complete retained acquisition cycle"):
            self.replay(day=DAILY_DAY)

        daily = self.daily_snapshot()
        response = daily["responses"]["games-0"]
        rows = json.loads(response["body"])
        rows[0]["homePoints"] += 1
        cases = (
            (dict(daily, pending="games-0"), StateError, "complete retained acquisition cycle"),
            (dict(daily, responses={}), StateError, "complete retained acquisition cycle"),
            (dict(daily, as_of=STAMP), StateError, "different Eastern date"),
            (dict(daily, responses={"games-0": dict(response, params={"season": 2026})}),
             StateError, "query changed"),
            (dict(daily, responses={"games-0": dict(response, body=json.dumps(rows))}),
             ValueError, "Conflicting final score"),
        )
        generation = 0
        for snapshot, error, message in cases:
            with self.subTest(message=message):
                generation = self.store.write(DAILY_KEY, gzip.compress(json.dumps(snapshot).encode()), generation)
                with self.assertRaisesRegex(error, message):
                    self.replay(day=DAILY_DAY)
                self.assertEqual(self.path.read_bytes(), before)

    def test_native_replays_resume_across_days_without_republishing_or_replacing_football(self):
        football = self.archive("cfb", "2026-08-01T00:00:00Z")
        hosted_archives.seed_archives(self.store, self.data)
        self.store.write(DAILY_KEY, gzip.compress(json.dumps(self.daily_snapshot()).encode()), 0)
        timers = tuple(f"state/timers/cbb/{day}.json" for day in (DAY, DAILY_DAY))
        for key in timers:
            self.store.write(key, b'{"run_id":"12345"}', 0)
        tracked = (KEY, DAILY_KEY, LEDGERS["cbb"], LEDGERS["cfb"], *timers)
        old_inputs = {key: self.store.read(key) for key in tracked}
        revision = "12" * 20
        native.write(self.store, native.CONTROL, {"owner": "cloud-run", "revision": revision}, 0)
        seal = Mock()
        publish = Mock(side_effect=lambda store, root, revision, pair: f"{revision}-{pair}")

        def invoke(mode, day, candidate, delivered="2026-12-02"):
            now = datetime.fromisoformat(delivered + "T16:00:00Z")
            dispatch = now.strftime("%Y%m%d") + "-7cb2-40f6-a3d2-777104a07039"
            with (TemporaryDirectory(dir=self.work) as workspace,
                  patch.object(hosted, "utcnow", return_value=now)):
                return native.run(self.store, Path(workspace), mode, revision, "cbb", now.date(), dispatch,
                                  native.JOBS[mode] + "-example", replay_date=day, verified_candidate=candidate,
                                  seal=seal, publish=publish, finished=lambda job, execution: True)

        approved = self.work / "approved"
        hosted_archives.download_archives(self.store, approved)
        with self.approve_fixture():
            self.assertEqual(self.replay(data=approved)["checkpoint"], "W5")
            week_id = candidate_id(revision, native.verified_web_release.hashes(approved))
        self.assertEqual(self.replay(day=DAILY_DAY, data=approved)["checkpoint"], "LIVE")
        stale_live_id = candidate_id(revision, native.verified_web_release.hashes(approved))

        with (self.approve_fixture(), patch.dict("os.environ", {"CFBD_API": "", "CFBD_API_KEY": "",
                                                               "CFBD_PRED_API": "unused-fixture"}),
              patch.object(hosted, "http_transport", side_effect=AssertionError("sports or contest transport")),
              patch.object(hosted, "claim_timer", side_effect=AssertionError("timer ownership"))):
            self.assertEqual(invoke("update", DAY, week_id)["archive_pair"], "1-2")
            week = invoke("publish", DAY, week_id)

            # A football update after verification makes the previously checked daily pair stale.
            manifest = hosted_archives.download_archives(self.store, self.data)
            with connect(football) as db, db:
                db.execute("INSERT INTO meta VALUES ('hosted_cycle','2026-12-01/catchup')")
            manifest["candidates"] = native.verified_web_release.hashes(self.data)
            self.assertEqual(hosted_archives.upload_archives(self.store, self.data, manifest), "2-2")
            updated_football = self.store.read(hosted_archives.archive_key("cfb"))
            before = self.store.read(hosted_archives.RELEASE)
            with self.assertRaisesRegex(StateError, "differs from the fully verified basketball candidate"):
                invoke("update", DAILY_DAY, stale_live_id)
            seal.assert_called_once()
            self.assertEqual(self.store.read(hosted_archives.RELEASE), before)
            self.assertIsNone(self.store.read(native.LOCK).body)

            (approved / football.name).write_bytes(updated_football.body)
            live_id = candidate_id(revision, native.verified_web_release.hashes(approved))
            promote_staged = hosted_archives.promote_staged

            def interrupt(store, staged):
                promote_staged(store, staged)
                raise KeyboardInterrupt("Interrupted after archive commit")

            with patch.object(hosted_archives, "promote_staged", side_effect=interrupt):
                with self.assertRaisesRegex(KeyboardInterrupt, "Interrupted after archive commit"):
                    invoke("update", DAILY_DAY, live_id)
            daily_key = "state/native/cycles/cbb/replay-2026-12-01.json"
            lock, _ = native.read(self.store, native.LOCK)
            journal, _ = native.read(self.store, daily_key)
            self.assertEqual((lock["phase"], lock["verified_candidate"]), ("updating", live_id))
            self.assertEqual((journal["phase"], journal["verified_candidate"]), ("verified", live_id))
            with self.assertRaisesRegex(StateError, "cycle belongs to another.*verified candidate"):
                invoke("update", DAILY_DAY, stale_live_id, "2026-12-03")
            self.assertEqual(invoke("update", DAILY_DAY, live_id, "2026-12-03")["archive_pair"], "2-3")
            live = invoke("publish", DAILY_DAY, live_id, "2026-12-03")
            before_duplicates = self.store.read(hosted_archives.RELEASE)
            for mode in ("update", "publish"):
                self.assertEqual(invoke(mode, DAY, week_id, "2026-12-04"), week)
                self.assertEqual(invoke(mode, DAILY_DAY, live_id, "2026-12-04"), live)

        self.assertEqual(seal.call_count, 2)
        self.assertEqual([call.args[-1] for call in publish.call_args_list], ["1-2", "2-3"])
        self.assertEqual(self.store.read(hosted_archives.RELEASE), before_duplicates)
        self.assertEqual(self.store.read(hosted_archives.archive_key("cfb")), updated_football)
        self.assertEqual(native.read(self.store, daily_key)[0], live)
        self.assertEqual({key: self.store.read(key) for key in tracked}, old_inputs)
        self.assertIsNone(self.store.read(native.LOCK).body)
        for day in (DAY, DAILY_DAY, date(2026, 12, 2), date(2026, 12, 3), date(2026, 12, 4)):
            self.assertIsNone(self.store.read(f"state/native/cycles/cbb/{day}.json").body)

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
