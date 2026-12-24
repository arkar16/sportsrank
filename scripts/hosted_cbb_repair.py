"""Bounded corrections for retained basketball recoveries."""
from contextlib import closing
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3

from cbb.source import fixture_start
from scripts.hosted_state import StateError
from web.archive import _pack_start


DAY = date(2026, 11, 30)
# Hash the retained JSON document independently of gzip metadata and object key order.
CAPTURE_SHA256 = "c41f2d74a4a4e8a0af53094f43079c4dbbe582f69302f78e293a216ee93fa0f1"


def _unique_keys(pairs):
    if len(pairs) != len(dict(pairs)):
        raise StateError("Repeated key in basketball repair manifest")
    return dict(pairs)


def load_manifest(path=Path(__file__).with_name("cbb_repair_manifest.json")):
    """Strict versioned schema. Unknown fields and overlapping approvals are errors."""
    def require(condition, label):
        if not condition:
            raise StateError(f"Invalid basketball repair manifest: {label}")

    def fields(row, **schema):
        require(isinstance(row, dict) and row.keys() == schema.keys()
                and all(type(row[k]) is t for k, t in schema.items()), f"expected {list(schema)}")

    def tip(value):
        require(datetime.fromisoformat(value).isoformat(timespec="minutes") == value
                and len(value) == 16, "packed UTC tip")

    try:
        doc = json.loads(Path(path).read_text(), object_pairs_hook=_unique_keys)
        fields(doc, version=int, year=int, previous_week=int, cutoff_utc=str, captures=list,
               sites=list, shifts=list, dispositions=list, aliases=list)
        cutoff = datetime.fromisoformat(doc["cutoff_utc"])
        require(doc["version"] == 1 and doc["previous_week"] >= 0 and cutoff.tzinfo == timezone.utc
                and cutoff.year in (doc["year"] - 1, doc["year"]), "version or checkpoint")
        days = set()
        for capture in doc["captures"]:
            fields(capture, day=str, sha256=str, checkpoint=str)
            day = date.fromisoformat(capture["day"])
            require(day not in days and day > cutoff.date() and re.fullmatch("[0-9a-f]{64}", capture["sha256"])
                    and capture["checkpoint"] in ("LIVE", f"W{doc['previous_week'] + 1}"), "capture")
            days.add(day)
        require(days, "no captures")
        ids = set()
        for kind, schema in (
            ("sites", dict(neutral=bool, handicap=int)),
            ("shifts", dict(before=str, after=str)),
            ("dispositions", dict(status=str, week=int, handicap=int, start_utc=str, date_only=bool)),
        ):
            for item in doc[kind]:
                fields(item, id=int, event=str, **schema)
                key = doc["year"], item["id"]
                require(key not in ids and item["id"] > 0 and item["event"].isdecimal(), "fixture identity")
                ids.add(key)
                if kind == "shifts":
                    tip(item["before"])
                    tip(item["after"])
                    require(item["before"] != item["after"], "unchanged tip")
                if kind == "dispositions":
                    tip(item["start_utc"])
                    require(item["status"] in ("cancelled", "postponed")
                            and item["week"] > doc["previous_week"], "disposition")
        for item in doc["aliases"]:
            require(isinstance(item, dict), "alias")
            evidence = dict(evidence=str) if "evidence" in item else {}
            fields(item, year=int, tip=str, teams=list, keep=int, drop=int, score=list,
                   other=list if item.get("other") is not None else type(None), **evidence)
            tip(item["tip"])
            require(len(item["teams"]) == 2 and all(isinstance(t, str) and t.strip() for t in item["teams"])
                    and len(set(item["teams"])) == 2, "alias teams")
            for pid in (item["keep"], item["drop"]):
                key = item["year"], pid
                require(pid > 0 and key not in ids, "overlapping alias")
                ids.add(key)
            for score in (item["score"], item["other"]):
                require(score is None or (len(score) == 2 and all(type(v) is int and v >= 0 for v in score)
                                          and score[0] != score[1]), "alias score")
            if item["other"] is not None and item["other"] != item["score"]:
                require(item.get("evidence", "").startswith("https://"), "score conflict without evidence")
        return doc
    except (ValueError, TypeError) as exc:
        raise StateError("Invalid basketball repair manifest") from exc


MANIFEST = load_manifest()
DECEMBER_CAPTURES = {date.fromisoformat(r["day"]): r["sha256"] for r in MANIFEST["captures"]}
CHECKPOINTS = {date.fromisoformat(r["day"]): r["checkpoint"] for r in MANIFEST["captures"]}
# Retain the original public mappings for compact offline recovery fixtures.
COURTS = {r["id"]: (r["event"], r["neutral"], r["handicap"]) for r in MANIFEST["sites"]}
PREVIEW_TIPS = {r["id"]: r["before"] for r in MANIFEST["shifts"]}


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


def _check_alias(pair, pid, tip, home, away, hs, aws):
    if tip != pair["tip"] or {home, away} != set(pair["teams"]):
        raise StateError(f"Unexpected fixture for basketball alias {pair['year']}/{pid}")
    score = [hs, aws] if home == pair["teams"][0] else [aws, hs]
    if score == [None, None]:
        score = None
    if score != pair["score" if pid == pair["keep"] else "other"]:
        raise StateError(f"Unapproved score conflict for basketball alias {pair['year']}/{pid}")


def canonical_games(year, games):
    """Validate provider aliases and block competing finals before archive ingestion."""
    incoming = {g["provider_game_id"]: g for g in games}
    if len(incoming) != len(games):
        raise StateError("Repeated basketball fixture in provider batch")
    for pair in MANIFEST["aliases"]:
        if pair["year"] != year or pair["drop"] not in incoming:
            continue
        if pair["keep"] not in incoming:
            raise StateError(f"Missing canonical fixture for basketball alias {pair['drop']}")
        for pid in (pair["keep"], pair["drop"]):
            game = incoming[pid]
            tip = fixture_start(game["start_utc"], game["date_only"])
            _check_alias(pair, pid, _pack_start(tip.isoformat()), game["home_team"], game["away_team"],
                         game.get("home_score"), game.get("away_score"))
        del incoming[pair["drop"]]

    finals = {}
    for pid, game in incoming.items():
        if game.get("home_score") is None or not game.get("start_utc"):
            continue
        tip = fixture_start(game["start_utc"], game["date_only"])
        home, away = game["home_team"], game["away_team"]
        key = (tip, min(home, away), max(home, away))
        score = game["home_score"], game["away_score"]
        if home > away:
            score = score[::-1]
        if finals.setdefault(key, score) != score:
            raise StateError(f"Unapproved basketball score conflict in {year} for game {pid}")
    return list(incoming.values())


def apply_aliases(db, aliases):
    """Coalesce only approved pairs on the caller's staged transaction.

    Both scores use the canonical team's order. A new score, missing canonical
    record or changed fixture invalidates the approval, even for a known ID.
    Validate the whole batch before removing any redundant rows.
    """
    planned = []
    for pair in sorted(aliases, key=lambda r: (r["year"], r["tip"], r["keep"])):
        year, keep, drop = pair["year"], pair["keep"], pair["drop"]
        rows = db.execute("""
            SELECT g.game_id, g.provider_game_id, g.start_utc, h.canonical_name, a.canonical_name,
                   g.home_score, g.away_score, g.pick_path FROM games g
            JOIN schools h ON h.school_id=g.home_school_id JOIN schools a ON a.school_id=g.away_school_id
            WHERE g.year=? AND g.provider_game_id IN (?,?)""", (year, str(keep), str(drop))).fetchall()
        if sorted(int(r[1]) for r in rows) != sorted([keep, drop]):
            raise StateError(f"Missing or ambiguous basketball alias {year}/{keep}/{drop}")
        for gid, pid, tip, home, away, hs, aws, pick in rows:
            _check_alias(pair, int(pid), tip, home, away, hs, aws)
            if int(pid) == drop:
                if pick:
                    raise StateError(f"Unexpected fixture with issued pick for basketball alias {year}/{pid}")
                planned.append((gid, pair))
    db.executemany("DELETE FROM games WHERE game_id=?", ((gid,) for gid, _ in planned))
    return [pair for _, pair in planned]


def reconcile_december(staged, games):
    """Apply manifest corrections transactionally, reporting only actual changes."""
    incoming = {g["provider_game_id"]: g for g in games}
    if len(incoming) != len(games):
        raise StateError("Repeated basketball fixture in repair capture")
    year, week = MANIFEST["year"], MANIFEST["previous_week"]
    changes = []
    with closing(sqlite3.connect(staged)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("BEGIN IMMEDIATE")
        previous = db.execute("""SELECT code,cutoff_utc FROM checkpoints WHERE year=? AND code LIKE 'W%'
            ORDER BY sort_order DESC LIMIT 1""", (year,)).fetchone()
        if (not previous or previous[0] != f"W{week}" or
                datetime.fromisoformat(previous[1]) != datetime.fromisoformat(MANIFEST["cutoff_utc"])):
            raise StateError(f"Court corrections require Week {week} as the last issued week")

        def fixture(pid, event):
            game = incoming.get(pid, {})
            rows = db.execute("""SELECT g.* FROM games g JOIN cbb_game_sources s USING(game_id)
                JOIN schools h ON h.school_id=g.home_school_id JOIN schools a ON a.school_id=g.away_school_id
                WHERE g.year=? AND g.provider_game_id=? AND s.source_game_id=?
                AND h.canonical_name=? AND a.canonical_name=?""",
                (year, str(pid), event, game.get("home_team"), game.get("away_team"))).fetchall()
            if len(rows) != 1 or game.get("source_game_id") != event:
                raise StateError(f"Unexpected archived fixture for correction {pid}")
            archived = rows[0]
            if any(archived[k] is not None and archived[k] != game.get(k) for k in ("home_score", "away_score")):
                raise StateError(f"Unexpected basketball score conflict for game {pid}")
            return game, archived

        db.execute("""CREATE TABLE IF NOT EXISTS prior_game_sites(
            game_id INTEGER NOT NULL REFERENCES games(game_id), through_cutoff_utc TEXT NOT NULL,
            neutral_site INTEGER NOT NULL, PRIMARY KEY(game_id,through_cutoff_utc)) WITHOUT ROWID""")
        for pid, (event, neutral, line) in sorted(COURTS.items()):
            game, row = fixture(pid, event)
            tip = _pack_start(fixture_start(game["start_utc"], False).isoformat())
            if game.get("neutral_site") is not neutral or row["start_utc"] != tip or row["date_only"]:
                raise StateError(f"Unexpected basketball court correction for game {pid}")
            gid, old = row["game_id"], row["neutral_site"]
            if row["home_handicap"] != line and (old != neutral or game.get("home_score") is not None):
                raise StateError(f"Unexpected archived line for court correction {pid}")
            if old == neutral:
                prior = db.execute("SELECT neutral_site FROM prior_game_sites WHERE game_id=? AND through_cutoff_utc=?",
                                   (gid, previous[1])).fetchone()
                if not prior or prior[0] != int(not neutral):
                    raise StateError(f"Missing original court for game {pid}")
                continue
            db.execute("INSERT INTO prior_game_sites VALUES (?,?,?)", (gid, previous[1], old))
            db.execute("UPDATE games SET neutral_site=? WHERE game_id=?", (neutral, gid))
            changes.append(dict(id=pid, field="neutral_site", before=bool(old), after=neutral))

        for item in MANIFEST["dispositions"]:
            pid, status = item["id"], item["status"]
            game, row = fixture(pid, item["event"])
            if (game.get("disposition") != status or row["pick_path"]
                    or any(row[k] is not None or game.get(k) is not None for k in ("home_score", "away_score"))
                    or row["home_handicap"] != item["handicap"]
                    or any(row[k] != item[k] for k in ("start_utc", "date_only", "week"))):
                raise StateError(f"Unexpected archived preview for {status} game {pid}")
            table = "cancelled_games" if status == "cancelled" else "postponed_games"
            db.execute(f"CREATE TABLE IF NOT EXISTS {table}(game_id INTEGER PRIMARY KEY REFERENCES games(game_id))")
            if db.execute(f"INSERT OR IGNORE INTO {table} VALUES (?)", (row["game_id"],)).rowcount:
                changes.append(dict(id=pid, field="disposition", before="scheduled", after=status))

        shifts = {r["id"]: r for r in MANIFEST["shifts"]}
        for pid, original in sorted(PREVIEW_TIPS.items()):
            item = shifts[pid]
            game, row = fixture(pid, item["event"])
            tip = _pack_start(fixture_start(game["start_utc"], False).isoformat())
            if (tip != item["after"] or game.get("date_only") or row["pick_path"] or row["week"] <= week + 1
                    or any(row[k] is not None or game.get(k) is not None for k in ("home_score", "away_score"))
                    or row["start_utc"] not in (original, tip)):
                raise StateError(f"Unexpected archived preview for rescheduled game {pid}")
            if row["start_utc"] != tip or row["date_only"]:
                db.execute("UPDATE games SET start_utc=?,date_only=0 WHERE game_id=?", (tip, row["game_id"]))
                changes.append(dict(id=pid, field="start_utc", before=row["start_utc"], after=tip))
    return sorted(changes, key=lambda r: r["id"])
