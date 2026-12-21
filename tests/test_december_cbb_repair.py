"""Retained December 20–21 recovery with compact, offline provider captures."""

from datetime import date
import gzip
import hashlib
import json
from pathlib import Path
from unittest.mock import patch

from scripts import hosted_cbb_repair as repair, hosted_update as hosted
from scripts.cloud_run_rehearsal import issued_basketball
from scripts.hosted_state import StateError
from tests.test_archive_pipeline import connect
from tests.test_hosted_updates import HostedCase, when
from web.archive import reconstruct_cbb_archive, update_cbb_archive
from web.export_db import export_from_archives


class DecemberRecovery(HostedCase):
    def setUp(self):
        super().setUp()
        self.path = self.archive("cbb", "2026-10-26T10:00:00Z")
        with connect(self.path) as db, db:
            db.execute("UPDATE schools SET canonical_name='Northern Colorado' WHERE school_id=1")
            db.execute("UPDATE schools SET canonical_name='South Dakota State' WHERE school_id=2")
        base = dict(season=2027, homeTeam="Northern Colorado", awayTeam="South Dakota State",
                    homeTeamId=11, awayTeamId=12, startTimeTbd=False, neutralSite=False)
        opener = dict(base, id=42, startDate="2026-11-01T20:00:00Z", status="final", homePoints=61, awayPoints=60)
        final = dict(base, id=374956, sourceId="401925889", startDate="2026-11-14T21:00:00Z",
                     status="final", homePoints=46, awayPoints=71)
        future = dict(base, id=373505, sourceId="401905232", startDate="2027-01-09T00:00:00Z",
                      startTimeTbd=True, status="scheduled")
        pending = dict(future, id=373408, sourceId="401911971", startDate="2027-01-06T00:00:00Z")
        self.roster = {11: base["homeTeam"], 12: base["awayTeam"]}
        games = hosted.basketball_batch([opener, final, future, pending], self.roster, 2027)["games"]
        update_cbb_archive(self.path, games_json=self.batch(2027, games), updated_at="2026-12-14T11:01:00Z")
        with connect(self.path) as db, db:
            db.execute("UPDATE games SET home_handicap=-158 WHERE provider_game_id='374956'")
            db.execute("UPDATE games SET home_handicap=-243 WHERE provider_game_id='373408'")
        self.rows = [opener, dict(final, neutralSite=True),
                     dict(future, startTimeTbd=False, startDate="2027-01-12T01:30:00Z"),
                     dict(pending, startTimeTbd=False, startDate="2027-01-07T00:00:00Z", status="postponed")]
        # Production verifies the two full captures. Pin the same checks to a small fixture here.
        self.enterContext(patch.object(repair, "COURTS", {374956: repair.COURTS[374956]}))
        self.enterContext(patch.object(repair, "PREVIEW_TIPS", {373505: repair.PREVIEW_TIPS[373505]}))
        hashes = {}
        for day in repair.DECEMBER_CAPTURES:
            stamp = f"{day}T11:01:00+00:00"
            capture = dict(as_of=stamp, pending=None, windows=[{}], responses={"games-0": dict(
                url=f"https://{hosted.BASKETBALL_HOST}/games", params={"season": 2027},
                retrieved_at=stamp, body=json.dumps(self.rows))})
            self.store.write(f"state/snapshots/cbb/2027/{day}.json.gz", gzip.compress(json.dumps(capture).encode()), 0)
            hashes[day] = hashlib.sha256(json.dumps(capture, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        self.hashes = hashes

    def replay(self, day):
        return hosted.run_update("cbb", data=self.data, store=self.store, replay_date=date(2026, 12, day),
                                 clock=lambda: when("2026-12-21T15:00:00Z"), transport=self.fail, contest=self.fail)

    def test_verified_recovery_preserves_lines_editions_and_reproducible_rankings(self):
        picks, editions, rankings, _, lines = issued_basketball(self.path)
        with patch.dict(repair.DECEMBER_CAPTURES, self.hashes), patch("cbb.net_boxscores.urlopen") as network:
            for day, expected in ((20, "LIVE"), (21, "W8")):
                result = self.replay(day)
                self.assertEqual((result["checkpoint"], result["source_calls"]), (expected, 0))
                self.assertFalse(self.replay(day)["changed"])
                current = issued_basketball(self.path)
                self.assertTrue(picks <= current[0] and editions <= current[1] and lines <= current[4])
                self.assertEqual({r for r in current[2] if r[0] != "W8"}, rankings)
            network.assert_not_called()
        with connect(self.path) as db, db:
            self.assertEqual(db.execute("""SELECT g.neutral_site,g.home_handicap,p.neutral_site,p.through_cutoff_utc
                FROM games g JOIN prior_game_sites p USING(game_id) WHERE provider_game_id='374956'""").fetchall(),
                [(1, -158, 0, "2026-12-14T11:00:00+00:00")])
            self.assertEqual(db.execute("SELECT start_utc,week FROM games WHERE provider_game_id='373505'").fetchone(),
                             ("2027-01-12T01:30", 11))
            self.assertEqual(db.execute("SELECT home_handicap FROM postponed_games JOIN games USING(game_id)").fetchone(),
                             (-243,))
            db.execute("UPDATE rankings SET rating=999999 WHERE checkpoint_id IN "
                       "(SELECT checkpoint_id FROM checkpoints WHERE code IN ('W3','W7','W8'))")
        reconstruct_cbb_archive(self.path)
        rebuilt = issued_basketball(self.path)
        for rows in (current[2], rebuilt[2]):
            self.assertTrue(any(r[0] == "W8" for r in rows))
        self.assertEqual({r for r in current[2] if r[0] != "W0"}, {r for r in rebuilt[2] if r[0] != "W0"})
        self.assertEqual(current[4], rebuilt[4])

        self.archive("cfb", "2026-08-01T00:00:00Z")
        out = self.work / "serving.sqlite3"
        export_from_archives(self.data, Path("website"), out)
        with connect(out) as db:
            self.assertEqual(db.execute("""SELECT status,tipoff_label,start_utc,home_handicap,bev
                FROM games WHERE excitement_source_game='373408'""").fetchone(),
                ("postponed", "Postponed", "", None, None))

    def test_postponement_survives_ordinary_updates_until_the_fixture_returns(self):
        with patch.dict(repair.DECEMBER_CAPTURES, self.hashes):
            self.replay(20)
            self.replay(21)
        for day, status, count in ((22, "postponed", 1), (23, "scheduled", 0)):
            batch = hosted.basketball_batch([dict(self.rows[-1], status=status)], self.roster, 2027)
            update_cbb_archive(self.path, games_json=self.batch(2027, batch["games"]),
                               updated_at=f"2026-12-{day}T11:01:00Z", mode="daily")
            with connect(self.path) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM postponed_games").fetchone(), (count,))
                self.assertEqual(db.execute("SELECT count(*) FROM games WHERE provider_game_id='373408'").fetchone(),
                                 (1,))

    def test_unverified_capture_line_drift_and_ordinary_court_changes_fail_closed(self):
        before = self.path.read_bytes()
        with self.assertRaisesRegex(StateError, "verified court correction snapshot"):
            self.replay(20)
        games = hosted.basketball_batch(self.rows, self.roster, 2027)["games"]
        with self.assertRaisesRegex(ValueError, "Court or field changed"):
            update_cbb_archive(self.path, games_json=self.batch(2027, games), updated_at="2026-12-20T11:01:00Z",
                               mode="daily")
        self.assertEqual(self.path.read_bytes(), before)
        for pid, mutation in [(374956, "home_handicap=-159"), (373505, "pick_path='/issued'"),
                              (373408, "home_score=50,away_score=51")]:
            with self.subTest(pid=pid), patch.dict(repair.DECEMBER_CAPTURES, self.hashes):
                self.path.write_bytes(before)
                with connect(self.path) as db, db:
                    db.execute(f"UPDATE games SET {mutation} WHERE provider_game_id=?", (str(pid),))
                changed = self.path.read_bytes()
                with self.assertRaisesRegex(StateError, str(pid)):
                    self.replay(20)
                self.assertEqual(self.path.read_bytes(), changed)
