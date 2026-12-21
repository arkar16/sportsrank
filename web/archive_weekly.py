"""Reconcile normalized, offline game batches with the active sport archive."""

from collections import defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .archive import (GAME_NAME_LIMIT as _GAME_NAME_LIMIT, GAME_NAMES_TABLE, _pack_start, cancelled_game_ids,
                      expand_start, postponed_game_ids)


def archive_counts(db):
    counts = {table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
              for table in ("schools", "games", "checkpoints", "rankings", "editions", "picks")}
    counts["seasons"] = db.execute("SELECT count(*) FROM seasons WHERE is_ranked").fetchone()[0]
    counts["games_with_deltas"] = db.execute("""
        SELECT count(*) FROM games WHERE home_cors_delta IS NOT NULL OR away_cors_delta IS NOT NULL
    """).fetchone()[0]
    counts["sealed_receipts"] = db.execute("SELECT count(*) FROM provenance_blobs WHERE is_public=0").fetchone()[0]
    return counts


def finish_update(db, year, as_of, before):
    counts = archive_counts(db)
    for key, old in before.items():
        if counts[key] < old:
            raise ValueError(f"Weekly archive update reduced {key} from {old} to {counts[key]}")
    latest = db.execute("SELECT latest_checkpoint FROM seasons WHERE year=?", (year,)).fetchone()[0]
    stamp = as_of.isoformat()
    db.execute("UPDATE seasons SET updated_at=? WHERE year=?", (stamp, year))
    meta = {**counts, "latest_checkpoint": latest, "updated_at": stamp}
    db.executemany("INSERT INTO meta VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                   [(k, str(v)) for k, v in meta.items()])
    return {"year": year, **meta, "quick_check": "ok"}


def instant(value):
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError("A timestamp must include its UTC offset")
    return parsed.astimezone(timezone.utc)


def active_season(db, updated_at):
    meta = dict(db.execute("SELECT key, value FROM meta"))
    year = int(meta["current_season"])
    season = db.execute("SELECT * FROM seasons WHERE year=? AND is_final=0", (year,)).fetchone()
    if season is None:
        raise ValueError(f"No open season for {year}")
    stamp = instant(updated_at) if updated_at else datetime.now(timezone.utc).replace(microsecond=0)
    if stamp < instant(meta["updated_at"]):
        raise ValueError("Weekly update predates the current archive")
    return year, stamp


def read_batch(path, year, *, basketball=False):
    payload = json.loads(path.read_bytes())
    if not isinstance(payload, dict) or type(payload.get("season")) is not int or payload["season"] != year:
        raise ValueError(f"Expected a game batch for active season {year}")
    games = payload.get("games")
    if not isinstance(games, list) or not all(isinstance(g, dict) for g in games):
        raise ValueError("Expected a games array of objects")
    fields = {"season", "week", "provider_game_id", "home_team", "away_team", "home_division", "away_division",
              "home_score", "away_score", "neutral_site", "start_utc", "date_only", "postseason", "conference_game",
              "ncaa_round", "canceled", "disposition", "tournament", "conference_tournament", "verified_at",
              "game_name"}
    if basketball:
        fields.update(("source_game_id", "home_source_team_id", "away_source_team_id"))
    for row in games:
        unknown = row.keys() - fields
        if unknown:
            raise ValueError(f"Unknown normalized game fields: {', '.join(sorted(unknown))}")
    return games


def snapshot_batch(db, directory, year):
    from cfb.season_snapshot import SeasonSnapshotService
    from cfb.season_source import FixtureSeasonSource, is_completed, is_explicit_non_played
    from cfb.snapshot_cache import SnapshotCache

    # load_cached supports migrating old cache formats and takes a filesystem
    # lock. Run it against a private copy so retained input can be read-only.
    source = SnapshotCache(directory).path_for(year, "FBS")
    with TemporaryDirectory() as work:
        cache = SnapshotCache(Path(work))
        cache.path_for(year, "FBS").write_bytes(source.read_bytes())
        snapshot = SeasonSnapshotService(FixtureSeasonSource(work), cache).load_cached(year, "FBS")
    roster = {r[0] for r in db.execute("""
        SELECT canonical_name FROM schools JOIN rankings USING(school_id) JOIN checkpoints USING(checkpoint_id)
        WHERE code='PRESEASON' AND year=?
    """, (year,))}
    if {t.school for t in snapshot.teams} != roster:
        raise ValueError("Season Snapshot membership differs from the active FBS preseason roster")
    return [
        dict(week=g.week, home_team=g.home_team, away_team=g.away_team, home_division=g.home_classification,
             away_division=g.away_classification, home_score=g.home_points if is_completed(g) else None,
             away_score=g.away_points if is_completed(g) else None, neutral_site=g.neutral_site,
             provider_game_id=g.provider_id, start_utc=g.date, canceled=is_explicit_non_played(g),
             **({"postseason": g.phase == "postseason"} if g.phase else {}),
             **({"game_name": name} if (name := _postseason_name(g)) else {}))
        for g in snapshot.games
    ]


def _postseason_name(game):
    """The provider's bowl or playoff title, which CFBD carries in a postseason game's notes."""
    if game.phase != "postseason":
        return ""
    bowl = game.provider_playoff.bowl_name if game.provider_playoff else None
    for text in (game.notes, bowl):
        name = " ".join(str(text or "").split())
        if name:
            return name[:_GAME_NAME_LIMIT]
    return ""


def _flag(game, key, existing, default):
    if key not in game:
        return bool(existing[key]) if existing else default
    if type(game[key]) is not bool:
        raise ValueError(f"{key} must be a boolean")
    return game[key]


def _division(game, side, school_id, roster, existing, sport):
    member = school_id in roster
    ranked = "fbs" if sport == "cfb" else "d1"
    key = f"{side}_division"
    same_school = existing and existing[f"{side}_school_id"] == school_id
    value = game.get(key) or (existing[key] if same_school else "")
    if value:
        if not isinstance(value, str):
            raise ValueError(f"Invalid {key}")
        value = value.lower()
        if sport == "cfb" and (value == ranked) != member:
            raise ValueError(f"{key} disagrees with the FBS season roster")
        if sport == "cbb" and (value not in ("d1", "non-d1") or (value == ranked and not member)):
            raise ValueError(f"{key} disagrees with the basketball roster")
        return value
    if member:
        return ranked
    if sport == "cbb":
        return "non-d1"
    raise ValueError(f"Specify {key} for a non-FBS opponent")


class BasketballFixtureConflict(ValueError):
    def __init__(self, review):
        self.review = review
        super().__init__(f"Game identity changed for {review['provider_game_id']}")


def _non_d1_correction(row, game, previous, incoming, schools, roster):
    changed = [i for i, (old, new) in enumerate(zip(previous, incoming)) if old != new]
    if len(changed) != 1:
        return False
    index = changed[0]
    side, other = ("home", "away") if index == 0 else ("away", "home")
    old, new = previous[index], incoming[index]
    incoming_div = game.get(f"{side}_division")
    valid_div = incoming_div is None or (isinstance(incoming_div, str) and incoming_div.lower() in ("", "non-d1"))
    return (
        old != "TBD" and new != "TBD"
        and row[f"{side}_division"] == "non-d1"
        and row[f"{side}_school_id"] not in roster
        and row[f"{other}_division"] != "non-d1"
        and row[f"{other}_school_id"] in roster
        and schools.get(new) not in roster
        and valid_div
    )


def _opponent_resolution(row, game, school_names, schools, roster, cancelled):
    previous = [school_names[row["home_school_id"]], school_names[row["away_school_id"]]]
    incoming = [game["home_team"], game["away_team"]]
    if previous == incoming:
        return None

    review = dict(provider_game_id=str(game["provider_game_id"]), previous=previous, incoming=incoming)
    same_fixture = review["provider_game_id"] == row["provider_game_id"]
    fills_placeholder = all(old == new or old == "TBD" for old, new in zip(previous, incoming))
    non_d1_swap = _non_d1_correction(row, game, previous, incoming, schools, roster)
    if (not same_fixture or not (fills_placeholder or non_d1_swap) or row["home_score"] is not None
            or row["pick_path"] or row["game_id"] in cancelled or game.get("disposition")
            or game.get("canceled") or not row["start_utc"]):
        raise BasketballFixtureConflict(review)
    review["previous_home_handicap_hundredths"] = row["home_handicap"]
    return review


def _find_fixture(by_id, by_pair, batch_ids, pid, pair, sport):
    row = by_id.get(pid)
    if sport != "cfb":
        return row
    week, home, away = pair
    reversed_pair = (week, away, home)
    if row is not None:
        archived_pair = (row["week"], row["home_school_id"], row["away_school_id"])
        archived_pid = row["provider_game_id"] or row["excitement_source_game"]
        if archived_pair != pair and (archived_pair != reversed_pair or pid != archived_pid):
            raise ValueError(f"Game identity changed for {pid}")
    else:
        matches = by_pair.get(pair, ())
        if len(matches) > 1:
            raise ValueError(f"Ambiguous football pairing in week {pair[0]}")
        if matches:
            row = matches[0]
            known = {p for p in (row["provider_game_id"], row["excitement_source_game"])
                     if p and not p.startswith("archive:")}
            if known and pid and pid not in known:
                raise ValueError(f"Conflicting provider identity for football game {pid}")
        else:
            # The batch can add a separate fixture if it still reports the original one.
            for opposite in by_pair.get(reversed_pair, ()):
                opposite_id = opposite["provider_game_id"] or opposite["excitement_source_game"]
                if not pid or opposite_id not in batch_ids:
                    raise ValueError(f"Reversed football pairing requires a matching provider ID: {pid}")
    return row


def _timing(game, existing, sport, year, preseason):
    from cbb.replay import _previous_monday
    from cbb.source import EASTERN, fixture_start

    date_only = _flag(game, "date_only", existing, False)
    previous = instant(expand_start(existing["start_utc"])) if existing and existing["start_utc"] else None
    point = previous
    if game.get("start_utc"):
        stamp = game["start_utc"]
        point = fixture_start(stamp, date_only) if sport == "cbb" else instant(stamp)
    if (previous and existing["home_score"] is not None and
            (point != previous or date_only != bool(existing["date_only"]))):
        raise ValueError("Timing changed for a completed game")
    if sport == "cfb":
        week = game["week"]
    else:
        if point is None or not (datetime(year-1, 7, 1, tzinfo=timezone.utc) <= point <
                                 datetime(year, 7, 1, tzinfo=timezone.utc)):
            raise ValueError(f"Basketball requires a tipoff in season {year}")
        week = (_previous_monday(point).date() - preseason).days // 7
        if week < 0:
            raise ValueError("Tipoff precedes the archived preseason checkpoint")
        if (previous and existing["home_handicap"] is not None and
                _previous_monday(previous) != _previous_monday(point)):
            # Midnight is the lower bound for a date-only game. A confirmed time
            # on that Eastern date can put the fixture after Monday's 06:00 cutoff.
            if not (existing["date_only"] and not date_only and
                    previous.astimezone(EASTERN).date() == point.astimezone(EASTERN).date()):
                raise ValueError("Reschedule crossed a retained forecast cutoff")
    return week, point, date_only


def _scores(game, existing, sport, start, as_of):
    hs, aws = game.get("home_score"), game.get("away_score")
    if (hs, aws) != (None, None):
        if not all(type(n) is int and n >= 0 for n in (hs, aws)) or (sport == "cbb" and hs == aws):
            raise ValueError("Expected two valid final scores")
        if start and start > as_of:
            raise ValueError("Final score has a future start time")
    if existing and existing["home_score"] is not None:
        final = (existing["home_score"], existing["away_score"])
        if hs is not None and (hs, aws) != final:
            raise ValueError("Conflicting final score for an archived game")
        return final
    return hs, aws


def ingest_games(db, sport, year, games, as_of):
    """Match provider IDs first and return basketball resolutions and reversed football IDs."""
    from cbb.source import EASTERN, latest_start
    from datetime import timedelta

    schools = dict(db.execute("SELECT canonical_name,school_id FROM schools"))
    roster = {r[0] for r in db.execute("""
        SELECT school_id FROM rankings JOIN checkpoints USING(checkpoint_id)
        WHERE year=? AND code=?
    """, (year, "PRESEASON" if sport == "cfb" else "W0"))}
    preseason = None
    if sport == "cbb":
        preseason = instant(db.execute("SELECT cutoff_utc FROM checkpoints WHERE year=? AND code='W0'",
                                       (year,)).fetchone()[0]).date()
        latest_official = instant(db.execute(
            "SELECT max(cutoff_utc) FROM checkpoints WHERE year=? AND code LIKE 'W%'", (year,)
        ).fetchone()[0])
    school_names = {sid: name for name, sid in schools.items()} if sport == "cbb" else {}
    resolutions = []
    football_swaps = set()
    by_id, by_pair = {}, defaultdict(list)
    for row in db.execute("SELECT * FROM games WHERE year=?", (year,)):
        for pid in (row["provider_game_id"], row["excitement_source_game"]):
            if pid:
                by_id[pid] = row
        by_pair[row["week"], row["home_school_id"], row["away_school_id"]].append(row)

    cancelled_ids = cancelled_game_ids(db)
    postponed_ids = postponed_game_ids(db)
    batch_ids = set()
    if sport == "cfb":
        batch_ids = {str(g["provider_game_id"]) for g in games if g.get("provider_game_id") is not None}
    seen_ids, seen_pairs = set(), set()
    for g in games:
        if g.get("season", year) != year:
            raise ValueError(f"Game outside active season {year}")
        home, away = g.get("home_team"), g.get("away_team")
        if not all(isinstance(n, str) and n.strip() == n and n for n in (home, away)) or home == away:
            raise ValueError("Expected two distinct school names")
        pid = g.get("provider_game_id")
        if pid is not None and (type(pid) not in (int, str) or not str(pid).strip()):
            raise ValueError("Invalid provider_game_id")
        pid = "" if pid is None else str(pid)
        if sport == "cbb" and (not pid.isascii() or not pid.isdecimal() or pid != str(int(pid))):
            raise ValueError("Basketball requires a numeric provider_game_id")
        week = g.get("week")
        if sport == "cfb" and (type(week) is not int or week < 0):
            raise ValueError("Expected a non-negative football week")
        existing = _find_fixture(by_id, by_pair, batch_ids, pid, (week, schools.get(home), schools.get(away)), sport)
        swapped = existing and sport == "cfb" and schools[home] == existing["away_school_id"]
        pair = (week, away, home) if swapped else (week, home, away)
        if (pid and pid in seen_ids) or (sport == "cfb" and pair in seen_pairs):
            raise ValueError(f"Duplicate fixture in game batch: {away} at {home}")
        seen_ids.add(pid)
        seen_pairs.add(pair)
        resolution = None
        if existing and sport == "cbb":
            # Two source IDs can point to the same archived fixture.
            seen_ids.update((existing["provider_game_id"], existing["excitement_source_game"]))
            resolution = _opponent_resolution(existing, g, school_names, schools, roster, cancelled_ids)
        if swapped:
            football_swaps.add(pid)
            # Keep archived sides so pregame data, game links and results share one orientation.
            home, away = away, home
            g = g.copy()
            for field in ("team", "score", "division"):
                g[f"home_{field}"], g[f"away_{field}"] = g.get(f"away_{field}"), g.get(f"home_{field}")
        disposition = g.get("disposition")
        # The older 'canceled' flag also covered postponements.
        non_played = _flag(g, "canceled", None, False)
        if disposition is not None and (sport != "cbb" or disposition not in ("cancelled", "postponed") or non_played):
            raise ValueError(f"Invalid fixture disposition for {pid}")
        cancelled = disposition == "cancelled"
        if existing and existing["game_id"] in cancelled_ids and not cancelled:
            raise ValueError(f"Provider disposition changed for cancelled game {pid}; reconcile its identity")
        if disposition == "postponed" or non_played:
            if (existing and disposition == "postponed" and existing["game_id"] in postponed_ids
                    and pid == existing["provider_game_id"] and not existing["pick_path"]
                    and existing["home_score"] is None and g.get("home_score") is None and g.get("away_score") is None):
                continue
            if existing:
                raise ValueError(f"Reconcile the archived forecast for {disposition or 'non-played'} game {pid}")
            continue

        if existing and existing["game_id"] in postponed_ids:
            db.execute("DELETE FROM postponed_games WHERE game_id=?", (existing["game_id"],))

        for name in (home, away):
            if name not in schools:
                schools[name] = db.execute("INSERT INTO schools(canonical_name) VALUES (?)", (name,)).lastrowid
        h, a = schools[home], schools[away]
        home_div = _division(g, "home", h, roster, existing, sport)
        away_div = _division(g, "away", a, roster, existing, sport)
        if sport == "cfb" and "fbs" not in (home_div, away_div):
            raise ValueError("Football archive requires an FBS participant")
        if not existing and "neutral_site" not in g:
            raise ValueError("New games require neutral_site")
        neutral = _flag(g, "neutral_site", existing, False)
        if existing and (existing["home_handicap"] is not None or existing["home_score"] is not None):
            if neutral != bool(existing["neutral_site"]):
                raise ValueError(f"Court or field changed for a retained game: {away} at {home}")
        week, point, date_only = _timing(g, existing, sport, year, preseason)
        if resolution:
            if "TBD" in resolution["previous"] and existing["home_handicap"] is not None:
                # Legacy placeholder lines can only be replaced before either tipoff.
                previous_tip = instant(expand_start(existing["start_utc"]))
                if min(previous_tip, point) <= as_of or any(g.get(k) is not None for k in ("home_score", "away_score")):
                    raise BasketballFixtureConflict(resolution)
            resolutions.append(resolution)
        hs, aws = _scores(g, existing, sport, point, as_of)
        if cancelled:
            if hs is not None or aws is not None or "verified_at" in g:
                raise ValueError(f"Expected an unplayed basketball game for cancellation of {pid}")
            if existing:
                _mark_cancelled(db, existing["game_id"])
                continue
        if "verified_at" in g:
            verified = instant(g["verified_at"])
            if sport != "cbb" or hs is None or not point <= verified <= as_of:
                raise ValueError("Invalid final verification timestamp")
            if verified <= latest_start(point, date_only) + timedelta(hours=6):
                db.execute("""CREATE TABLE IF NOT EXISTS verified_finals(
                    provider_game_id TEXT PRIMARY KEY, verified_at TEXT NOT NULL) WITHOUT ROWID""")
                db.execute("""INSERT INTO verified_finals VALUES (?,?) ON CONFLICT(provider_game_id) DO UPDATE
                    SET verified_at=min(verified_at,excluded.verified_at)""", (pid, verified.isoformat()))
        if (sport == "cbb" and hs is not None and (not existing or existing["home_score"] is None)
                and latest_start(point, date_only) + timedelta(hours=6) < latest_official):
            db.execute("""CREATE TABLE IF NOT EXISTS late_finals(
                provider_game_id TEXT PRIMARY KEY, observed_after TEXT NOT NULL) WITHOUT ROWID""")
            db.execute("INSERT INTO late_finals VALUES (?,?)", (pid, latest_official.isoformat()))
        # Preserve exact imported timestamps on an ordinary score-only update.
        start = existing["start_utc"] if existing else ""
        day = existing["game_date"] if existing else ""
        tipoff = existing["tipoff_label"] if existing else ""
        if g.get("start_utc"):
            start = _pack_start(point.isoformat())
            day = point.astimezone(EASTERN).date().isoformat() if sport == "cbb" else point.isoformat()
            tipoff = ""
        conf = existing["conference_game"] if existing else None
        if "conference_game" in g:
            conf = _flag(g, "conference_game", existing, conf)
        values = dict(year=year, week=week, h=h, a=a, hs=hs, aws=aws, neutral=neutral, start=start, day=day,
                      tipoff=tipoff, date_only=date_only, hd=home_div, ad=away_div, conf=conf,
                      post=_flag(g, "postseason", existing, False),
                      pid=pid or (existing["provider_game_id"] if existing else ""))
        if existing:
            values["gid"] = existing["game_id"]
            gid = existing["game_id"]
            db.execute("""
                UPDATE games SET week=:week, home_school_id=:h, away_school_id=:a,
                    home_score=:hs, away_score=:aws, neutral_site=:neutral,
                    start_utc=:start, game_date=:day, tipoff_label=:tipoff, date_only=:date_only,
                    home_division=:hd, away_division=:ad, conference_game=:conf, postseason=:post,
                    provider_game_id=:pid WHERE game_id=:gid
            """, values)
        else:
            gid = db.execute("""
                INSERT INTO games(year,week,home_school_id,away_school_id,home_score,away_score,neutral_site,
                                  start_utc,game_date,tipoff_label,date_only,home_division,away_division,
                                  conference_game,postseason,provider_game_id)
                VALUES (:year,:week,:h,:a,:hs,:aws,:neutral,:start,:day,:tipoff,:date_only,:hd,:ad,:conf,:post,:pid)
            """, values).lastrowid
            if cancelled:
                _mark_cancelled(db, gid)
        if "ncaa_round" in g:
            if sport != "cbb" or not isinstance(g["ncaa_round"], str):
                raise ValueError("Invalid NCAA tournament round")
            db.execute("UPDATE games SET ncaa_round=? WHERE game_id=?", (g["ncaa_round"], gid))
        if "game_name" in g:
            _store_game_name(db, sport, gid, g["game_name"])
        if "tournament" in g or "conference_tournament" in g:
            if sport != "cbb" or not isinstance(g.get("tournament", ""), str):
                raise ValueError("Invalid basketball tournament")
            conf_tournament = _flag(g, "conference_tournament", None, False)
            db.execute("""CREATE TABLE IF NOT EXISTS game_tournaments(
                game_id INTEGER PRIMARY KEY REFERENCES games(game_id), tournament TEXT NOT NULL,
                conference_tournament INTEGER NOT NULL)""")
            db.execute("INSERT OR REPLACE INTO game_tournaments VALUES (?,?,?)",
                       (gid, g.get("tournament", ""), conf_tournament))
    if sport == "cbb" and db.execute("""
        SELECT 1 FROM games WHERE year<>? AND provider_game_id IN
        (SELECT provider_game_id FROM games WHERE year=?) LIMIT 1
    """, (year, year)).fetchone():
        raise ValueError("Basketball provider_game_id belongs to another season")
    return resolutions, football_swaps


def _store_game_name(db, sport, game_id, name):
    """Keep a football bowl or playoff title beside the fixture; an empty name clears it."""
    if sport != "cfb" or not isinstance(name, str) or len(name) > _GAME_NAME_LIMIT or name != " ".join(name.split()):
        raise ValueError("Invalid football game name")
    db.execute(f"CREATE TABLE IF NOT EXISTS {GAME_NAMES_TABLE}("
               "game_id INTEGER PRIMARY KEY REFERENCES games(game_id), name TEXT NOT NULL)")
    if name:
        db.execute(f"INSERT OR REPLACE INTO {GAME_NAMES_TABLE} VALUES (?,?)", (game_id, name))
    else:
        db.execute(f"DELETE FROM {GAME_NAMES_TABLE} WHERE game_id=?", (game_id,))


def _mark_cancelled(db, game_id):
    db.execute("""CREATE TABLE IF NOT EXISTS cancelled_games(
        game_id INTEGER PRIMARY KEY REFERENCES games(game_id))""")
    db.execute("INSERT OR IGNORE INTO cancelled_games VALUES (?)", (game_id,))
