"""Hosted archive update entry point with generation-checked private state.

Daily bowl checks are off by default. With owner authorization, pass --daily-bowls
or set SPORTSRANK_DAILY_BOWLS=1. The --no-daily-bowls flag overrides the environment.
On otherwise idle catch-up days an ungraded bowl from a prior Eastern day can
trigger one metered games request. Only a new final triggers the lines request.
Monday/Thursday, contest, replay and existing week-closing rules are unchanged.
"""
from __future__ import annotations

import argparse
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import gzip
import json
import logging
import os
from pathlib import Path
import shutil
import sqlite3
import sys
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import requests
from cbb.api_history import HOST as BASKETBALL_HOST
from cbb.api_history import fixture_status
from cbb.source import tournament_flags
from cfb import market_lines
from cfb.cfbd_appeal import period_ends
from cfb.request_meter import MeteredRequestFailed, RequestBudgetExhausted
from cfb.season_snapshot import SeasonSnapshotService
from cfb.season_source import SourceTeam, is_completed, normalize_game
from cfb.snapshot_cache import SnapshotCache
from cfb.week_calendar import POSTSEASON_WINDOWS, require_supported_season
from scripts import hosted_archives, hosted_cbb_repair, hosted_contest
from scripts.hosted_performance import refresh_performance
from scripts.hosted_state import DirectoryStore, GcsStore, HostedMeter, StateError, seed_ledger
from web.archive import (expand_start, game_names, provisional_spreads, stores_rating_sources,
                         update_cbb_archive, update_cfb_archive)
from web.archive_carryover import cache_path

EASTERN = ZoneInfo("America/New_York")
CBB_REPLAY_CHECKPOINTS = {
    hosted_cbb_repair.DAY: "W5",
    date(2026, 12, 1): "LIVE",
    date(2026, 12, 6): "LIVE",
    date(2026, 12, 7): "W6",
    **hosted_cbb_repair.CHECKPOINTS,
}


def utcnow():
    return datetime.now(timezone.utc)


def cycle_mode(sport, day, mode, force):
    if sport == "cfb":
        if force:
            return "weekly"
        if 2 <= day.month <= 7:
            return None
        year = require_supported_season(day.year - (day.month == 1))
        bowls = day >= POSTSEASON_WINDOWS[year].start_date
        weekly_days = (0, 3) if bowls else (6,)
        return "weekly" if day.weekday() in weekly_days else "catchup"
    if not force and 5 <= day.month <= 10:
        return None
    return ("monday" if day.weekday() == 0 else "daily") if mode == "auto" else mode


def http_transport(secret):
    token = os.environ.get(secret, "").strip()
    if not token:
        raise StateError("Required provider credential unavailable")

    def request(method, url, *, params=None, payload=None):
        response = requests.request(method, url, params=params, json=payload, allow_redirects=False, timeout=(10, 90),
                                    headers={"Authorization": "Bearer " + token, "User-Agent": "SportsRank/1.0",
                                             "Accept": "application/json"})
        if not 200 <= response.status_code < 300 or token.encode() in response.content:
            raise StateError("Provider request failed")
        return response.content
    return request


class DryRunMiss(Exception):
    pass


class Cycle:
    """Cache the exact response bytes, query, and uncertain attempts under one conditional generation."""
    def __init__(self, store, sport, year, day, now, cache_only):
        self.store, self.sport, self.year, self.cache_only = store, sport, year, cache_only
        self.key = f"state/snapshots/{sport}/{year}/{day}.json.gz"
        obj = store.read(self.key)
        self.generation = obj.generation
        self.doc = (json.loads(gzip.decompress(obj.body)) if obj.body is not None else
                    dict(as_of=now.isoformat(), responses={}, pending=None))

    def save(self):
        raw = json.dumps(self.doc, separators=(",", ":")).encode()
        self.generation = self.store.write(self.key, gzip.compress(raw, mtime=0), self.generation)

    def fetch(self, label, url, params, meter, transport):
        cached = self.doc["responses"].get(label)
        if cached:
            if (cached["url"], cached["params"]) != (url, params):
                raise StateError("Retained acquisition query changed")
            return cached["body"].encode()
        if self.doc["pending"]:
            raise StateError("Acquisition has an unresolved attempt; inspect the private cycle")
        if self.cache_only:
            raise DryRunMiss()
        transport = transport or http_transport("CFBD_API")

        def fetch_once():
            self.doc["pending"] = label
            self.save()
            raw = transport("GET", url, params=params)
            if not isinstance(json.loads(raw), list):
                raise StateError("Provider response is not a game array")
            stamp = meter.clock().astimezone(timezone.utc).isoformat()
            self.doc["responses"][label] = dict(url=url, params=params, retrieved_at=stamp, body=raw.decode())
            self.doc["as_of"] = stamp
            self.doc["pending"] = None
            self.save()
            return raw

        return meter.execute(label, self.year, fetch_once)


class FootballSource:
    """Supply the snapshot service with the authoritative preseason roster and retained raw CFBD responses."""
    requires_provider_metadata = True

    def __init__(self, db, cycle, meter, transport):
        self.db, self.cycle, self.meter, self.transport = db, cycle, meter, transport

    def fetch_teams(self, year, classification, *, cache_decision):
        return tuple(SourceTeam(*r) for r in self.db.execute("""
            SELECT canonical_name,f.name FROM schools JOIN rankings USING(school_id) JOIN conferences f USING(conf_id)
            JOIN checkpoints USING(checkpoint_id) WHERE year=? AND code='PRESEASON' ORDER BY canonical_name
        """, (year,)))

    def fetch_games(self, year, classification, *, cache_decision):
        raw = self.cycle.fetch("games", "https://api.collegefootballdata.com/games",
                               {"year": year, "classification": "fbs", "seasonType": "both"}, self.meter, self.transport)
        games = json.loads(raw)
        if not games or any(r["season"] != year or type(r["id"]) is not int for r in games):
            raise StateError("Football response is empty or mismatches the requested season")
        return tuple(normalize_game(r, season=year, from_provider=True) for r in games)

    def fetch_market_response(self, year):
        return self.cycle.fetch("lines", "https://api.collegefootballdata.com/lines",
                                {"year": year, "seasonType": "both"}, self.meter, self.transport)


def _contest_pick(line, home, away, neutral, remote_home, remote_away):
    if (remote_home, remote_away) == (home, away):
        return Decimal(line).scaleb(-2)
    if (remote_home, remote_away) == (away, home) and neutral:
        return Decimal(-line).scaleb(-2)
    raise StateError("Contest model sides differ from the retained source")


def contest_candidates(db, cycle):
    rows = {r["id"]: r for r in json.loads(cycle.doc["responses"]["games"]["body"])}
    candidates = {}
    for pid, line, neutral, home, away in db.execute("""
        SELECT provider_game_id,home_handicap,neutral_site,h.canonical_name,a.canonical_name FROM games
        JOIN schools h ON home_school_id=h.school_id JOIN schools a ON away_school_id=a.school_id
        WHERE year=? AND home_division='fbs' AND away_division='fbs' AND home_score IS NULL
        AND home_handicap IS NOT NULL AND provider_game_id!=''
    """, (cycle.year,)):
        r = rows.get(int(pid)) if str(pid).isdecimal() else None
        if not r or r.get("startTimeTBD") is not False or r.get("completed") is not False:
            continue
        neutral_confirmed = bool(neutral) and r.get("neutralSite") is True
        pick = _contest_pick(line, home, away, neutral_confirmed, r["homeTeam"], r["awayTeam"])
        candidates[r["id"]] = {k: r[k] for k in ("id", "season", "seasonType", "week", "homeTeam", "awayTeam")}
        candidates[r["id"]].update(kickoff=r["startDate"], pick=str(pick), neutral=neutral_confirmed)
    return candidates


def football_catchup_due(db, year, now, contest):
    # A fresh set of finals can close the oldest open week after its last kickoff.
    first_open = db.execute("""
        SELECT week, max(julianday(coalesce(nullif(start_utc, ''), game_date))) <= julianday(?)
        FROM games WHERE year=? AND home_score IS NULL GROUP BY week ORDER BY week LIMIT 1
    """, (now.isoformat(), year)).fetchone()
    if first_open and first_open[1]:
        return True
    if contest is None:
        return False

    # A matchup can appear on Pick’em after Sunday, even before it is in our archive.
    # Only spend the games/lines allowance when there is a pick we could issue.
    for game in hosted_contest.read_slate(contest).values():
        if game["season"] != year:
            continue
        fixture = db.execute("""
            SELECT week, home_score, home_handicap, start_utc, neutral_site, h.canonical_name, a.canonical_name
            FROM games
            JOIN schools h ON home_school_id=h.school_id JOIN schools a ON away_school_id=a.school_id
            WHERE year=? AND provider_game_id=?
        """, (year, str(game["id"]))).fetchone()
        start = game.get("startDate")
        if fixture:
            week, score, handicap, archived_start, neutral, home, away = fixture
            if score is not None or (handicap is None and first_open and week != first_open[0]):
                continue
            start = start or expand_start(archived_start)
        if start and datetime.fromisoformat(start) <= now:
            continue
        if game["pick"] is None:
            return True
        if fixture and handicap is not None:
            expected = _contest_pick(handicap, home, away,
                                     bool(neutral) and game.get("neutralSite") is not False,
                                     game["homeTeam"], game["awayTeam"])
            if Decimal(game["pick"]) != expected:
                raise StateError("Conflicting existing contest pick")
    return False


def daily_bowl_ids(db, year, now):
    """Only probe ungraded postseason fixtures after their Eastern game day."""
    window = POSTSEASON_WINDOWS[year]
    today = now.astimezone(EASTERN).date()
    if not window.start_date <= today <= window.end_date + timedelta(days=1):
        return []
    midnight = datetime.combine(today, datetime.min.time(), EASTERN)
    return [pid for pid, in db.execute("""
        SELECT provider_game_id FROM games WHERE year=? AND postseason=1 AND home_score IS NULL
          AND away_score IS NULL AND provider_game_id!=''
          AND julianday(coalesce(nullif(start_utc,''),game_date)) < julianday(?)
        ORDER BY provider_game_id""", (year, midnight.isoformat()))]


def football_update(path, work, cycle, meter, transport):
    cache = SnapshotCache(work / "snapshots")
    clock = lambda: datetime.fromisoformat(cycle.doc["as_of"])
    with closing(sqlite3.connect(path)) as db:
        source = FootballSource(db, cycle, meter, transport)
        service = SeasonSnapshotService(source, cache, clock)
        snapshot = service.get(cycle.year)
        pending = cycle.doc.get("daily_bowl_ids")
        if pending and not any(g.provider_id in pending and is_completed(g) for g in snapshot.games):
            return {"status": "no new bowl finals"}
        service.fetch_market_snapshot(cycle.year, work / "market")
        previously_priced = {r[0] for r in db.execute(
            "SELECT game_id FROM games WHERE year=? AND home_handicap IS NOT NULL", (cycle.year,))}
    games = json.loads(cycle.doc["responses"]["games"]["body"])
    periods = {str(g["id"]): period_ends(g.get("homeLineScores"), g.get("awayLineScores"),
                                        (g["homePoints"], g["awayPoints"]))
               for g in games if g.get("completed") and g.get("homePoints") is not None and g.get("awayPoints") is not None}
    result = update_cfb_archive(path, snapshot_dir=cache.root, updated_at=cycle.doc["as_of"], periods_by_game=periods)
    market = market_lines.load_inputs(work / "market/inputs.json")
    with closing(sqlite3.connect(path)) as db, db:
        db.row_factory = sqlite3.Row
        report = refresh_performance(db, cycle.year, market, previously_priced)
    return dict(checkpoint=result["latest_checkpoint"], **report)


def football_changed(staged, original, year):
    """Avoid timestamp-only commits after a bye or the end of the season."""
    # ATTACH reads a file: URI, and so mode=ro, only on a URI connection unless SQLite was built with
    # SQLITE_USE_URI, which uv's CPython on macOS is not. A plain path still opens the staged archive as before.
    with closing(sqlite3.connect(staged, uri=True)) as db:
        db.execute("ATTACH DATABASE ? AS old", (original.resolve().as_uri() + "?mode=ro",))
        # Updates only add or amend rows in these relations. Counts are checked by the archive writer.
        for query in ("SELECT * FROM {}.games WHERE year=?", "SELECT * FROM {}.checkpoints WHERE year=?",
                      "SELECT r.* FROM {0}.rankings r JOIN {0}.checkpoints USING(checkpoint_id) WHERE year=?",
                      "SELECT * FROM {}.performance_seasons WHERE year=?",
                      "SELECT * FROM {}.performance_blobs"):
            params = (year, year) if "?" in query else ()
            if db.execute(query.format("main") + " EXCEPT " + query.format("old") + " LIMIT 1", params).fetchone():
                return True
        # Provisional lines are replaced every run and can move or disappear on their own.
        # Bowl names live beside the games and can arrive after the fixture itself.
        with closing(sqlite3.connect(original.resolve().as_uri() + "?mode=ro", uri=True)) as old:
            if stores_rating_sources(db) != stores_rating_sources(old):
                return True
            if stores_rating_sources(db):
                rs_main = "SELECT rs.* FROM main.rating_sources rs JOIN main.checkpoints USING(checkpoint_id) WHERE year=?"
                rs_old = "SELECT rs.* FROM old.rating_sources rs JOIN old.checkpoints USING(checkpoint_id) WHERE year=?"
                if (db.execute(rs_main + " EXCEPT " + rs_old + " LIMIT 1", (year, year)).fetchone()
                        or db.execute(rs_old + " EXCEPT " + rs_main + " LIMIT 1", (year, year)).fetchone()):
                    return True
            return (provisional_spreads(db) != provisional_spreads(old)
                    or game_names(db) != game_names(old))


def basketball_windows(db, year):
    dates = [r[0][:10] for r in db.execute("SELECT start_utc FROM games WHERE year=? ORDER BY start_utc", (year,))]
    if len(dates) < 3000:
        return [{}]
    # A known modern season exceeds two full response pages. Partition by actual fixture density.
    boundaries = [f"{year - 1}-07-01", dates[len(dates)//3], dates[2*len(dates)//3], f"{year}-07-01"]
    if sorted(set(boundaries)) != boundaries:
        raise StateError("Cannot partition the basketball schedule")
    return [dict(startDateRange=start + "T00:00:00Z", endDateRange=end + "T00:00:00Z")
            for start, end in zip(boundaries, boundaries[1:])]


def basketball_batch(rows, roster, year, verified=None):
    batch = []
    for r in rows:
        if r["season"] != year or type(r["id"]) is not int:
            raise StateError("Basketball fixture identity mismatch")
        g = dict(provider_game_id=r["id"], neutral_site=r["neutralSite"], start_utc=r["startDate"],
                 date_only=r["startTimeTbd"])
        if r.get("sourceId"):
            g["source_game_id"] = str(r["sourceId"])
        for side in ("home", "away"):
            if r.get(side + "TeamSourceId"):
                g[side + "_source_team_id"] = str(r[side + "TeamSourceId"])
            tid = r[side+"TeamId"]
            g[side+"_division"] = "d1" if tid in roster else "non-d1"
            g[side+"_team"] = roster.get(tid, r[side+"Team"])
        if r.get("conferenceGame") is not None:
            g["conference_game"] = r["conferenceGame"]
        ncaa_round, conference_tournament = tournament_flags(r)
        g["postseason"] = r.get("seasonType") == "postseason" or bool(ncaa_round) or conference_tournament
        if r.get("tournament") or conference_tournament:
            g.update(tournament=r.get("tournament") or "", conference_tournament=conference_tournament)
        if ncaa_round:
            g["ncaa_round"] = ncaa_round
        status = fixture_status(r)
        if status == "final":
            g.update(home_score=r["homePoints"], away_score=r["awayPoints"])
            if verified:
                g["verified_at"] = verified[r["id"]]
        elif status in ("canceled", "cancelled"):
            if any(r.get(key) not in (None, 0) for key in ("homePoints", "awayPoints")):
                raise StateError(f"Cancelled basketball fixture {r['id']} has reported points")
            g["disposition"] = "cancelled"
        elif status == "postponed":
            g["disposition"] = "postponed"
        elif status not in ("scheduled", "in_progress", "in progress", "unverified"):
            raise StateError("Unknown basketball fixture status")
        batch.append(g)
    return dict(season=year, games=batch)


def basketball_update(path, work, cycle, meter, transport, mode, *, replay_date=None, espn_transport=None):
    year = cycle.year
    with closing(sqlite3.connect(path)) as db:
        roster = dict(db.execute("""SELECT provider_id,canonical_name FROM schools JOIN rankings USING(school_id)
            JOIN checkpoints USING(checkpoint_id) WHERE year=? AND code='W0'""", (year,)))
        windows = cycle.doc.setdefault("windows", basketball_windows(db, year))
    url = f"https://{BASKETBALL_HOST}/games"
    rows = {}
    verified = {}

    def read(label, filters):
        page = json.loads(cycle.fetch(label, url, dict(season=year, **filters), meter, transport))
        received = cycle.doc["responses"][label]["retrieved_at"]
        for row in page:
            if fixture_status(row) == "final":
                verified.setdefault(row["id"], received)
        return page

    for i, window in enumerate(windows):
        page = read(f"games-{i}", window)
        if len(page) >= 3000 and not window:
            # The first full response saturated unexpectedly. Two half-season calls remain.
            left = read("games-before-january", {"endDateRange": f"{year}-01-01T00:00:00Z"})
            right = read("games-from-january", {"startDateRange": f"{year}-01-01T00:00:00Z"})
            if max(len(left), len(right)) >= 3000:
                raise StateError("Basketball response reached its row cap")
            page = left + right
        elif len(page) >= 3000:
            raise StateError("Basketball response reached its row cap")
        for r in page:
            if rows.setdefault(r["id"], r) != r:
                raise StateError("Conflicting basketball fixture across response windows")
    if not rows:
        raise StateError("Empty active basketball schedule")
    normalized = basketball_batch(rows.values(), roster, year, verified)
    normalized["games"] = hosted_cbb_repair.canonical_games(year, normalized["games"])
    changes = []
    if replay_date == hosted_cbb_repair.DAY:
        hosted_cbb_repair.reconcile(path, normalized["games"])
    elif replay_date in hosted_cbb_repair.DECEMBER_CAPTURES:
        changes = hosted_cbb_repair.reconcile_december(path, normalized["games"])
    batch = work / "games.json"
    batch.write_text(json.dumps(normalized))
    result = update_cbb_archive(path, games_json=batch, updated_at=cycle.doc["as_of"], mode=mode)
    if replay_date and result["latest_checkpoint"] != CBB_REPLAY_CHECKPOINTS[replay_date]:
        raise StateError(f"{replay_date} basketball recovery did not produce {CBB_REPLAY_CHECKPOINTS[replay_date]}")
    stats = {"checkpoint": result["latest_checkpoint"]}
    if changes:
        stats["repair_diff"] = changes
    if "resolved_opponents" in result:
        stats["resolved_opponents"] = result["resolved_opponents"]
    # A separate transaction protects the already graded archive. Never use the
    # authenticated provider transport for ESPN or fetch during retained replay.
    try:
        from web.archive import _edit_archive
        from web.archive_net import ingest_box_scores, recompute_cbb_net
        stamp = cycle.doc["as_of"]
        day = datetime.fromisoformat(stamp).astimezone(EASTERN).date().isoformat()
        fetch = espn_transport is not None or (transport is None and not cycle.cache_only)
        with _edit_archive(path, "cbb") as db:
            boxes = ingest_box_scores(db, year, cutoff_utc=stamp, retrieved_at=stamp, fetch_espn=fetch,
                                      transport=espn_transport, time_budget=90)
            net = recompute_cbb_net(db, year, as_of_date=day, cutoff_utc=stamp, updated_at=stamp)
            stats["net"] = {**boxes, **net}
    except Exception as exc:
        stats["net"] = dict(status="error", reason=str(exc))
    return stats


def validate_replay(sport, day, today, mode, force):
    if day > today:
        raise StateError("Replay date must be on or before today's Eastern date")
    if sport == "cfb":
        return
    if (sport != "cbb" or force or day not in CBB_REPLAY_CHECKPOINTS
            or mode not in ("auto", cycle_mode("cbb", day, "auto", False))):
        raise StateError("Choose an approved basketball replay date in its scheduled mode: "
                         + ", ".join(map(str, CBB_REPLAY_CHECKPOINTS)))


@contextmanager
def _carryover(store, staged, sport, cache_only):
    """The worker's staging directory disappears between jobs. Rehearsals stay read-only."""
    if cache_only:
        yield
        return
    key = f"state/snapshots/{sport}/carryover.json"
    path = cache_path(staged)
    try:
        old = store.read(key)
        if old.body is not None:
            path.write_bytes(old.body)
    except (StateError, OSError, requests.RequestException):
        logging.warning("Cannot read %s carryover, replaying history", sport)
        yield
        return
    yield
    try:
        if path.is_file() and (body := path.read_bytes()) != old.body:
            store.write(key, body, old.generation)
    except (StateError, OSError, requests.RequestException):
        logging.warning("Cannot persist %s carryover, next update may replay history", sport)


def run_update(sport, *, data, store, mode="auto", force=False, dry_run=False,
               clock=utcnow, transport=None, contest=None, replay_date=None, timer_date=None, daily_bowls=None):
    if daily_bowls is None:
        daily_bowls = os.environ.get("SPORTSRANK_DAILY_BOWLS") == "1"
    now = clock().astimezone(timezone.utc).replace(microsecond=0)
    today = now.astimezone(EASTERN).date()
    if timer_date and timer_date != today:
        raise StateError("Timer delivery is for a different Eastern date")
    day = replay_date or today
    if replay_date:
        validate_replay(sport, day, today, mode, force)
    repair = sport == "cbb" and replay_date == hosted_cbb_repair.DAY
    cbb_replay = sport == "cbb" and replay_date is not None
    december_repair = cbb_replay and day in hosted_cbb_repair.DECEMBER_CAPTURES
    mode = cycle_mode(sport, day, mode, force)
    if mode is None:
        return {"sport": sport, "changed": False, "status": "outside cadence"}
    path = Path(data) / f"{sport}-archive.sqlite3"
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        meta = dict(db.execute("SELECT * FROM meta"))
        year = int(meta["current_season"])
        if not db.execute("SELECT 1 FROM seasons WHERE year=? AND NOT is_final", (year,)).fetchone():
            raise StateError("No active archive season")
        required_week = hosted_cbb_repair.MANIFEST["previous_week"] if december_repair else 5
        if cbb_replay and not repair and not db.execute(
            "SELECT 1 FROM checkpoints WHERE year=? AND code=?", (year, f"W{required_week}")
        ).fetchone():
            raise StateError(f"{day} basketball recovery requires the issued Week {required_week} checkpoint")
    expected = day.year - (day.month == 1) if sport == "cfb" else day.year + (day.month >= 7)
    in_season = day.month in (8, 9, 10, 11, 12, 1) if sport == "cfb" else day.month not in range(5, 11)
    if in_season and year != expected:
        raise StateError("Archive needs the new season roster before acquisition")
    if sport == "cfb":
        require_supported_season(year)
    cycle_id = day.isoformat()
    cache_only = dry_run or replay_date is not None
    cycle = Cycle(store, sport, year, day, now, cache_only)
    if replay_date:
        if repair:
            hosted_cbb_repair.verify_capture(cycle.doc)
        elif cbb_replay:
            if not cycle.generation or cycle.doc["pending"] or not cycle.doc.get("windows"):
                raise StateError(f"{day} basketball recovery requires a complete retained acquisition cycle")
            stamp = datetime.fromisoformat(cycle.doc["as_of"])
            if stamp.utcoffset() is None or stamp.astimezone(EASTERN).date() != day:
                raise StateError(f"{day} basketball recovery snapshot has a different Eastern date")
            if december_repair:
                hosted_cbb_repair.verify_capture(cycle.doc, day)
        elif (not cycle.generation or cycle.doc["pending"] or
              not {"games", "lines"} <= cycle.doc["responses"].keys()):
            raise StateError("Football replay requires a complete retained games and lines cycle")
        contest = None
    # Once acquisition starts, resume its pinned inputs even if the pick is now on CFBD.
    if mode == "catchup" and not cycle.generation:
        live_contest = None if dry_run else contest
        if live_contest:
            # Resolve an uncertain prior POST read-only, even on an otherwise idle day.
            hosted_contest.submit(store, year, cycle_id, {}, live_contest, clock)
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            if not football_catchup_due(db, year, now, live_contest):
                pending = daily_bowl_ids(db, year, now) if daily_bowls else []
                if not pending:
                    return dict(sport=sport, mode=mode, cycle=cycle_id, changed=False,
                                status="no catch-up due" if live_contest else "no final due; contest not checked")
                # Cycle.fetch persists this decision before the first metered call.
                # A retry with no new finals must not acquire lines or submit picks.
                cycle.doc["daily_bowl_ids"] = pending
    marker = f"{cycle_id}/{mode}"
    changed = meta.get("hosted_cycle") != marker
    result = dict(sport=sport, mode=mode, cycle=cycle_id, changed=changed)
    with TemporaryDirectory() as private, TemporaryDirectory(dir=path.parent) as staging:
        work = Path(private)
        staged = Path(staging) / path.name
        if changed:
            if dry_run and not cycle.generation:
                return {**result, "changed": False, "status": "would acquire"}
            shutil.copyfile(path, staged)
            meter = None if cache_only else HostedMeter(store, work, sport, clock)
            try:
                with _carryover(store, staged, sport, cache_only):
                    if sport == "cfb":
                        stats = football_update(staged, work, cycle, meter, transport)
                    else:
                        stats = basketball_update(staged, work, cycle, meter, transport, mode, replay_date=replay_date)
            except DryRunMiss:
                if replay_date:
                    raise StateError("Replay requires a complete retained acquisition cycle")
                return {**result, "changed": False, "status": "would acquire"}
            result.update(stats, source_calls=meter.calls if meter else 0)
            if stats.get("status") == "no new bowl finals":
                return {**result, "changed": False}
            if sport == "cfb":
                changed = result["changed"] = football_changed(staged, path, year)
            with closing(sqlite3.connect(staged)) as db, db:
                db.execute("INSERT OR REPLACE INTO meta VALUES ('hosted_cycle', ?)", (marker,))
                if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise StateError("Staged archive failed its integrity check")
        if sport == "cfb" and contest and not dry_run:
            with closing(sqlite3.connect(staged if changed else path)) as db:
                candidates = contest_candidates(db, cycle)
            result["contest_verified"] = hosted_contest.submit(store, year, cycle_id, candidates, contest, clock)
        if changed and not dry_run:
            staged.replace(path)
    if dry_run:
        result.update(changed=False, would_change=changed)
    return result


def claim_timer(store, sport, day, run_id, *, native=False):
    """Admit one clock per sport and Eastern date, across both runtime generations."""
    if native and run_id != f"gcp:{sport}:{day.isoformat()}":
        raise StateError("Invalid Google timer delivery identity")
    if not native and not run_id.isdecimal():
        raise StateError("A timer delivery requires a GitHub Actions run ID")
    key = f"state/timers/{sport}/{day}.json"
    claim = store.read(key)
    if not claim.generation:
        try:
            store.write(key, json.dumps({"run_id": run_id}).encode(), 0)
            return run_id
        except StateError:
            claim = store.read(key)
            if not claim.generation:
                raise
    return json.loads(claim.body)["run_id"]


def prepare_updates(args, store, *, timer_owner=None):
    sports = ("cbb", "cfb") if args.sport in ("both", "auto") else (args.sport,)
    today = utcnow().astimezone(EASTERN).date()
    day = args.replay_date or today
    if args.replay_date:
        validate_replay(args.sport, day, today, args.mode, args.force)
    if args.timer_date:
        if args.timer_date != day or args.replay_date or args.force or len(sports) != 1 or args.mode != "auto":
            raise StateError("A timer must select one sport for today's Eastern date and ordinary cadence")
    if not any(cycle_mode(s, day, args.mode, args.force) for s in sports):
        return dict(changed=False, status="outside cadence", timer_handled=bool(args.timer_date and args.dry_run))
    if args.timer_date and not args.dry_run:
        run_id = os.environ.get("GITHUB_RUN_ID", "") if timer_owner is None else timer_owner
        owner = claim_timer(store, args.sport, day, run_id, native=timer_owner is not None)
        if owner != run_id:
            return dict(changed=False, status="duplicate timer delivery", owner_run_id=owner)
    active_sports = tuple(s for s in sports if cycle_mode(s, day, args.mode, args.force))
    manifest = hosted_archives.download_archives(
        store, args.data, resume=not (args.dry_run or args.replay_date), sports=active_sports
    )
    contest = None
    if not (args.dry_run or args.no_contest or args.replay_date) and os.environ.get("CFBD_PRED_API"):
        contest = http_transport("CFBD_PRED_API")
    reports = [run_update(s, data=args.data, mode=args.mode, force=args.force, dry_run=args.dry_run,
                          store=store, contest=contest, replay_date=args.replay_date,
                          timer_date=args.timer_date, clock=utcnow,
                          daily_bowls=getattr(args, "daily_bowls", None)) for s in sports]
    changed = manifest["recovered"] or any(r["changed"] for r in reports)
    if changed and not args.dry_run:
        remaining = tuple(s for s in hosted_archives.SPORTS if s not in active_sports)
        if remaining:
            hosted_archives.ensure_archives(store, args.data, manifest, sports=remaining)
        manifest["candidates"] = {s: hosted_archives.digest((args.data / hosted_archives.name(s)).read_bytes())
                                  for s in hosted_archives.SPORTS}
        args.archive_manifest.parent.mkdir(parents=True, exist_ok=True)
        args.archive_manifest.write_text(json.dumps(manifest))
    return dict(changed=changed, updates=reports, timer_handled=bool(args.timer_date))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    state = parser.add_mutually_exclusive_group()
    state.add_argument("--bucket", default="gs://sportsrank-private-inputs")
    state.add_argument("--state-dir", type=Path)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--sport", choices=("cfb", "cbb", "auto", "both"), default="cfb")
    parser.add_argument("--mode", choices=("auto", "daily", "monday"), default="auto")
    operation = parser.add_mutually_exclusive_group()
    operation.add_argument("--seed-ledger", type=Path)
    operation.add_argument("--seed-archives", action="store_true")
    operation.add_argument("--upload-archives", action="store_true", help="Promote the locally verified archive pair")
    parser.add_argument("--archive-manifest", type=Path, default=Path(".sportsrank/hosted/archives.json"))
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--no-contest", action="store_true")
    parser.add_argument("--daily-bowls", action=argparse.BooleanOptionalAction, default=None,
                        help="Enable owner-authorized daily CFBD checks for outstanding bowls after game day "
                             "(SPORTSRANK_DAILY_BOWLS=1, off by default). Lines require a new final.")
    parser.add_argument("--replay-date", type=date.fromisoformat,
                        help="Replay retained football or an approved basketball recovery date")
    parser.add_argument("--timer-date", type=date.fromisoformat,
                        help="Admit one automatic delivery for this Eastern date")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.state_dir or args.bucket.startswith("file://"):
            store = DirectoryStore(args.state_dir or args.bucket.removeprefix("file://"))
        else:
            store = GcsStore(args.bucket)
        if args.seed_ledger:
            if args.sport not in ("cbb", "cfb") or args.dry_run:
                parser.error("select a single sport for ledger seeding")
            seed_ledger(store, args.seed_ledger, args.sport, args.force)
            summary = dict(changed=False, status="ledger seeded")
        elif args.seed_archives or args.upload_archives:
            if args.dry_run:
                parser.error("seeding and promoting archives require a write")
            if args.seed_archives:
                pair = hosted_archives.seed_archives(store, args.data)
            else:
                pair = hosted_archives.upload_archives(store, args.data, json.loads(args.archive_manifest.read_text()))
            summary = dict(changed=args.upload_archives, archive_pair=pair)
        else:
            summary = prepare_updates(args, store)
    except Exception as exc:
        # HTTP/auth/provider exception text and malformed response fields may contain private inputs.
        reason = str(exc) if isinstance(exc, (StateError, RequestBudgetExhausted, MeteredRequestFailed)) else type(exc).__name__
        print(json.dumps({"changed": False, "error": reason}), file=sys.stderr)
        return 1
    line = json.dumps(summary, separators=(",", ":"))
    print(line)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as stream:
            print("changed=" + str(summary["changed"]).lower(), "summary=" + line, sep="\n", file=stream)
            if summary.get("timer_handled"):
                print("timer_handled=true", file=stream)
            if "archive_pair" in summary:
                print("archive_pair=" + summary["archive_pair"], file=stream)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
