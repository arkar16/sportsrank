"""Approved corrections for the November 30, 2026 basketball recovery (issue #240)."""
from contextlib import closing
from datetime import date, datetime, timezone
import hashlib
import json
import sqlite3

from cbb.source import fixture_start
from scripts.hosted_state import StateError
from web.archive import _pack_start


DAY = date(2026, 11, 30)
# Hash the retained JSON document independently of gzip metadata and object key order.
CAPTURE_SHA256 = "c41f2d74a4a4e8a0af53094f43079c4dbbe582f69302f78e293a216ee93fa0f1"


def verify_capture(document):
    raw = json.dumps(document, sort_keys=True, separators=(",", ":")).encode()
    if hashlib.sha256(raw).hexdigest() != CAPTURE_SHA256:
        raise StateError("November 30 basketball recovery requires the approved retained snapshot")


def reconcile(staged, games):
    """Match the ten prior records on the staged copy before normal archive validation."""
    incoming = {g["provider_game_id"]: g for g in games}
    with closing(sqlite3.connect(staged)) as db, db:
        db.execute("PRAGMA foreign_keys = ON")
        previous = db.execute("""SELECT code,cutoff_utc FROM checkpoints WHERE year=2027 AND code LIKE 'W%'
            ORDER BY sort_order DESC LIMIT 1""").fetchone()
        if (not previous or previous[0] != "W4" or
                datetime.fromisoformat(previous[1]) != datetime(2026, 11, 23, 11, tzinfo=timezone.utc)):
            raise StateError("November 30 basketball recovery requires Week 4 as the last issued week")
        schools = dict(db.execute("SELECT canonical_name,school_id FROM schools"))

        def update_one(pid, sql, **fields):
            game = incoming[pid]
            params = dict(pid=str(pid), home=schools.get(game["home_team"]), away=schools.get(game["away_team"]),
                          **fields)
            if params["away"] is None or db.execute(sql, params).rowcount != 1:
                raise StateError(f"Unexpected basketball archive state for November 30 repair of game {pid}")

        # Florida State's official box score confirms 113–69. Preserve the pregame line.
        # The frozen weekly rankings through the last issued Monday used the earlier score.
        db.execute("""CREATE TABLE IF NOT EXISTS prior_final_scores(
            game_id INTEGER NOT NULL REFERENCES games(game_id), through_cutoff_utc TEXT NOT NULL,
            home_score INTEGER NOT NULL, away_score INTEGER NOT NULL,
            PRIMARY KEY(game_id,through_cutoff_utc)) WITHOUT ROWID""")
        db.execute("""INSERT INTO prior_final_scores
            SELECT game_id,?,home_score,away_score FROM games
            WHERE year=2027 AND provider_game_id='372666' AND home_score=112""", (previous[1],))
        update_one(372666, """UPDATE games SET home_score=113
            WHERE year=2027 AND provider_game_id=:pid AND home_school_id=:home AND away_school_id=:away
            AND home_score IN (112,113) AND away_score=69 AND neutral_site=1""")

        for pid in (378699, 378728, 378729):
            update_one(pid, """UPDATE games SET away_school_id=:away
                WHERE year=2027 AND provider_game_id=:pid AND home_school_id=:home AND neutral_site=1
                AND date(start_utc)=date(:tip) AND (away_school_id=:away OR
                    (away_school_id=(SELECT school_id FROM schools WHERE canonical_name='TBD')
                     AND home_score IS NULL AND away_score IS NULL AND home_handicap IS NULL AND pick_path=''))""",
                       tip=incoming[pid]["start_utc"])

        for pid in (375893, 375890, 375894, 373148, 375892, 375891):
            tip = fixture_start(incoming[pid]["start_utc"], False)
            update_one(pid, """UPDATE games SET start_utc=:tip,date_only=0
                WHERE year=2027 AND provider_game_id=:pid AND home_school_id=:home AND away_school_id=:away
                AND home_score IS NULL AND away_score IS NULL AND pick_path='' AND neutral_site=0
                AND ((date_only=1 AND julianday(start_utc)=julianday('2026-12-14T05:00Z')) OR
                     (date_only=0 AND julianday(start_utc)=julianday(:tip)))""", tip=_pack_start(tip.isoformat()))
