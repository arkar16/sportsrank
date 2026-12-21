"""Bounded corrections for retained basketball recoveries."""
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


DECEMBER_CAPTURES = {
    date(2026, 12, 20): "321527b0ea2cd295b3b22ecc983e26c22e6f2e48d2b8c4eb4eabfd8456bc5c37",
    date(2026, 12, 21): "d9638203d409471bd6a8db5b4925a3318c4090a9832664e607cb40fef71721b0",
}


def verify_capture(document, day=DAY):
    raw = json.dumps(document, sort_keys=True, separators=(",", ":")).encode()
    expected = CAPTURE_SHA256 if day == DAY else DECEMBER_CAPTURES[day]
    if hashlib.sha256(raw).hexdigest() != expected:
        if day != DAY:
            raise StateError(f"{day} basketball recovery requires the verified court correction snapshot")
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


# Both pinned captures agree with the corresponding ESPN events. These are
# the only retained lines affected. Penn State hosted Lafayette at Rec Hall.
# CBBD game -> (ESPN event, corrected neutral flag, original handicap).
COURTS = {
    374956: ("401925889", True, -158), 372895: ("401911199", True, 46),
    372897: ("401911024", True, -126), 375315: ("401925688", True, -2510),
    372966: ("401911032", True, -645), 378186: ("401929374", True, -2197),
    375756: ("401926230", True, 353), 373125: ("401911052", True, -958),
    375832: ("401917986", True, -3285), 375856: ("401917570", True, -317),
    373196: ("401916301", True, -290), 376032: ("401917174", False, -1072),
    376015: ("401920407", True, -210), 376025: ("401918964", True, -687),
    376031: ("401917579", True, 38), 376027: ("401918081", True, -1261),
    373215: ("401909756", True, 472), 376102: ("401917583", True, -681),
    376143: ("401919013", True, 428), 376171: ("401917589", True, -499),
}


# ESPN also confirms eight future previews moved across Monday cutoffs.
PREVIEW_TIPS = {
    373505: "2027-01-09T05:00", 373656: "2027-01-18T05:00",
    373773: "2027-01-23T05:00", 373907: "2027-01-30T05:00",
    378595: "2027-02-20T22:00", 374028: "2027-02-06T05:00",
    374153: "2027-02-13T05:00", 374283: "2027-02-20T05:00",
}


def reconcile_december(staged, games):
    """Apply the verified December corrections before ordinary fixture validation."""
    incoming = {g["provider_game_id"]: g for g in games}
    with closing(sqlite3.connect(staged)) as db, db:
        db.execute("PRAGMA foreign_keys = ON")
        previous = db.execute("""SELECT code,cutoff_utc FROM checkpoints WHERE year=2027 AND code LIKE 'W%'
            ORDER BY sort_order DESC LIMIT 1""").fetchone()
        if (not previous or previous[0] != "W7" or
                datetime.fromisoformat(previous[1]) != datetime(2026, 12, 14, 11, tzinfo=timezone.utc)):
            raise StateError("Court corrections require Week 7 as the last issued week")
        db.execute("""CREATE TABLE IF NOT EXISTS prior_game_sites(
            game_id INTEGER NOT NULL REFERENCES games(game_id), through_cutoff_utc TEXT NOT NULL,
            neutral_site INTEGER NOT NULL, PRIMARY KEY(game_id,through_cutoff_utc)) WITHOUT ROWID""")
        for pid, (event, neutral, line) in COURTS.items():
            game = incoming.get(pid, {})
            if game.get("source_game_id") != event or game.get("neutral_site") is not neutral:
                raise StateError(f"Unexpected basketball court correction for game {pid}")
            tip = _pack_start(fixture_start(game["start_utc"], False).isoformat())
            rows = db.execute("""SELECT g.game_id,g.neutral_site,g.home_handicap FROM games g
                JOIN cbb_game_sources s USING(game_id)
                JOIN schools h ON h.school_id=g.home_school_id JOIN schools a ON a.school_id=g.away_school_id
                WHERE g.year=2027 AND g.provider_game_id=? AND s.source_game_id=?
                AND h.canonical_name=? AND a.canonical_name=? AND g.start_utc=? AND g.date_only=0""",
                (str(pid), event, game["home_team"], game["away_team"], tip)).fetchall()
            if len(rows) != 1:
                raise StateError(f"Unexpected archived fixture for court correction {pid}")
            gid, old, handicap = rows[0]
            if handicap != line and (old != neutral or game.get("home_score") is not None):
                raise StateError(f"Unexpected archived line for court correction {pid}")
            if old == neutral:
                # Monday follows the daily repair. Future previews may have been repriced.
                if db.execute("SELECT neutral_site FROM prior_game_sites WHERE game_id=? AND through_cutoff_utc=?",
                              (gid, previous[1])).fetchone() != (int(not neutral),):
                    raise StateError(f"Missing original court for game {pid}")
                continue
            db.execute("INSERT INTO prior_game_sites VALUES (?,?,?)", (gid, previous[1], old))
            db.execute("UPDATE games SET neutral_site=? WHERE game_id=?", (neutral, gid))

        # ESPN 401911971 confirms this future Troy–Georgia State preview was
        # postponed. No weekly edition or pick has issued it. Keep its history.
        game = incoming.get(373408, {})
        if game.get("source_game_id") != "401911971" or game.get("disposition") != "postponed":
            raise StateError("Expected the Troy postponement in the retained capture")
        rows = db.execute("""SELECT g.game_id FROM games g JOIN cbb_game_sources s USING(game_id)
            WHERE g.year=2027 AND g.provider_game_id='373408' AND s.source_game_id='401911971'
            AND g.week=10 AND g.pick_path='' AND g.home_score IS NULL AND g.away_score IS NULL
            AND g.home_handicap=-243 AND g.date_only=1 AND g.start_utc='2027-01-06T05:00'""").fetchall()
        if len(rows) != 1:
            raise StateError("Unexpected archived preview for postponed game 373408")
        db.execute("""CREATE TABLE IF NOT EXISTS postponed_games(
            game_id INTEGER PRIMARY KEY REFERENCES games(game_id))""")
        db.execute("INSERT OR IGNORE INTO postponed_games VALUES (?)", rows[0])

        for pid, original in PREVIEW_TIPS.items():
            game = incoming[pid]
            tip = _pack_start(fixture_start(game["start_utc"], False).isoformat())
            changed = db.execute("""UPDATE games SET start_utc=?, date_only=0
                WHERE year=2027 AND provider_game_id=? AND pick_path='' AND week>8
                AND home_score IS NULL AND away_score IS NULL AND start_utc IN (?,?)
                AND game_id IN (SELECT game_id FROM cbb_game_sources WHERE source_game_id=?)""",
                (tip, str(pid), original, tip, game["source_game_id"]))
            if changed.rowcount != 1:
                raise StateError(f"Unexpected archived preview for rescheduled game {pid}")
