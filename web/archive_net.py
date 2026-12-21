"""Optional, private basketball NET inputs and dated estimates for v3 archives."""

from dataclasses import astuple
from datetime import date
from hashlib import sha256
import json
import sqlite3
from time import monotonic

from cbb.net import MODEL_VERSION, MIN_COVERAGE, InsufficientCoverage, NetGameInput, estimate_net
from cbb.net_boxscores import fetch_espn_summary, read_sportsdataverse
from cbb.source import visible_final
from .archive import cancelled_game_ids, expand_start
from .archive_weekly import instant


def ensure_net_tables(con):
    # executescript would implicitly commit an in-progress archive update.
    con.execute("""CREATE TABLE IF NOT EXISTS cbb_game_sources(
        game_id INTEGER PRIMARY KEY REFERENCES games(game_id) ON DELETE CASCADE,
        provider_game_id TEXT NOT NULL DEFAULT '', source_game_id TEXT NOT NULL DEFAULT '',
        home_source_team_id TEXT NOT NULL DEFAULT '', away_source_team_id TEXT NOT NULL DEFAULT '')""")
    con.execute("""CREATE TABLE IF NOT EXISTS cbb_box_scores(
        game_id INTEGER NOT NULL REFERENCES games(game_id) ON DELETE CASCADE,
        school_id INTEGER NOT NULL REFERENCES schools(school_id), source TEXT NOT NULL,
        source_game_id TEXT NOT NULL DEFAULT '', source_team_id TEXT NOT NULL DEFAULT '',
        points INTEGER NOT NULL, fga INTEGER NOT NULL, orb INTEGER NOT NULL, tov INTEGER NOT NULL,
        fta INTEGER NOT NULL, retrieved_at TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'ok',
        PRIMARY KEY(game_id, school_id))""")
    con.execute("""CREATE TABLE IF NOT EXISTS cbb_net_snapshots(
        snapshot_id INTEGER PRIMARY KEY AUTOINCREMENT, year INTEGER NOT NULL, as_of_date TEXT NOT NULL,
        cutoff_utc TEXT NOT NULL, model_version TEXT NOT NULL, input_digest TEXT NOT NULL,
        games_counted INTEGER NOT NULL, box_score_games INTEGER NOT NULL, missing_box_score_games INTEGER NOT NULL,
        hca_eff REAL NOT NULL, hca_val REAL NOT NULL, bubble_pythag REAL,
        baseline_snapshot_id INTEGER REFERENCES cbb_net_snapshots(snapshot_id),
        updated_at TEXT NOT NULL DEFAULT '', UNIQUE(year, as_of_date))""")
    con.execute("""CREATE TABLE IF NOT EXISTS cbb_net_rankings(
        snapshot_id INTEGER NOT NULL REFERENCES cbb_net_snapshots(snapshot_id) ON DELETE CASCADE,
        school_id INTEGER NOT NULL REFERENCES schools(school_id), rank INTEGER NOT NULL, prev_rank INTEGER,
        combined_score REAL NOT NULL, efficiency REAL NOT NULL, efficiency_rank INTEGER NOT NULL,
        value REAL NOT NULL, value_rank INTEGER NOT NULL,
        wab REAL, wab_rank INTEGER, prev_wab REAL, prev_wab_rank INTEGER, net_off_eff REAL, net_def_eff REAL,
        PRIMARY KEY(snapshot_id, school_id))""")
    if "bubble_pythag" not in {r[1] for r in con.execute("PRAGMA table_info(cbb_net_snapshots)")}:
        con.execute("ALTER TABLE cbb_net_snapshots ADD COLUMN bubble_pythag REAL")
    columns = {r[1] for r in con.execute("PRAGMA table_info(cbb_net_rankings)")}
    for name, kind in (("wab", "REAL"), ("wab_rank", "INTEGER"), ("prev_wab", "REAL"), ("prev_wab_rank", "INTEGER"),
                       ("net_off_eff", "REAL"), ("net_def_eff", "REAL")):
        if name not in columns:
            con.execute(f"ALTER TABLE cbb_net_rankings ADD COLUMN {name} {kind}")


def record_game_sources(con, year, games):
    """Reuse mappings from retained /teams, including for new fixtures."""
    ensure_net_tables(con)
    known = {}
    for h, a, hs, aws in con.execute("""SELECT home_school_id,away_school_id,home_source_team_id,away_source_team_id
            FROM games JOIN cbb_game_sources USING(game_id) WHERE year=?""", (year,)):
        for school, team in ((h, hs), (a, aws)):
            if team:
                known[school] = team
    fixtures = {}
    for gid, pid, alias, h, a in con.execute("""SELECT game_id,provider_game_id,excitement_source_game,
            home_school_id,away_school_id FROM games WHERE year=?""", (year,)):
        for key in (pid, alias):
            if key:
                fixtures[key] = gid, h, a
    sources = []
    for game in games:
        pid = str(game["provider_game_id"])
        if pid not in fixtures or not game.get("source_game_id"):
            continue
        gid, h, a = fixtures[pid]
        sources.append((gid, pid, str(game["source_game_id"]), str(game.get("home_source_team_id") or known.get(h, "")),
                        str(game.get("away_source_team_id") or known.get(a, ""))))
    con.executemany("""INSERT INTO cbb_game_sources VALUES(?,?,?,?,?) ON CONFLICT(game_id) DO UPDATE SET
        provider_game_id=excluded.provider_game_id,source_game_id=excluded.source_game_id,
        home_source_team_id=CASE WHEN excluded.home_source_team_id!='' THEN excluded.home_source_team_id
                                 ELSE cbb_game_sources.home_source_team_id END,
        away_source_team_id=CASE WHEN excluded.away_source_team_id!='' THEN excluded.away_source_team_id
                                 ELSE cbb_game_sources.away_source_team_id END""", sources)
    return len(sources)


def counted_games(con, year, cutoff_utc):
    """Apply the same final visibility, late-report and W0 membership boundaries at export and fit."""
    cutoff = instant(cutoff_utc)
    cancelled = cancelled_game_ids(con)
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    verified = dict(con.execute("SELECT * FROM verified_finals")) if "verified_finals" in tables else {}
    late = dict(con.execute("SELECT * FROM late_finals")) if "late_finals" in tables else {}
    cursor = con.cursor()
    cursor.row_factory = sqlite3.Row
    for row in cursor.execute("""WITH roster AS (
            SELECT school_id FROM rankings JOIN checkpoints USING(checkpoint_id) WHERE year=? AND code='W0')
            SELECT * FROM games WHERE year=? AND home_school_id IN roster AND away_school_id IN roster
            AND home_division!='non-d1' AND away_division!='non-d1' AND home_school_id!=away_school_id
            AND home_score IS NOT NULL AND away_score IS NOT NULL AND home_score!=away_score ORDER BY game_id""", (year, year)):
        pid = row["provider_game_id"]
        if row["game_id"] in cancelled or not row["start_utc"] or (pid in late and instant(late[pid]) >= cutoff):
            continue
        if visible_final(dict(status="final", start_utc=expand_start(row["start_utc"]), date_only=row["date_only"],
                              verified_at=verified.get(pid)), cutoff):
            yield row


def _inputs(con, year, cutoff_utc):
    boxes = {(gid, team): (score, fga, orb, tov, fta) for gid, team, score, fga, orb, tov, fta in con.execute("""
        SELECT b.game_id,b.school_id,b.points,b.fga,b.orb,b.tov,b.fta FROM cbb_box_scores b
        JOIN games g USING(game_id) JOIN cbb_game_sources s USING(game_id)
        WHERE g.year=? AND b.status='ok' AND b.source_game_id=s.source_game_id
        AND b.source_team_id=CASE WHEN b.school_id=g.home_school_id THEN s.home_source_team_id
                                  ELSE s.away_source_team_id END""", (year,))}
    for row in counted_games(con, year, cutoff_utc):
        gid, h, a = row["game_id"], row["home_school_id"], row["away_school_id"]
        hs, aws = row["home_score"], row["away_score"]
        home, away = boxes.get((gid, h)), boxes.get((gid, a))
        stats = (*home[1:], *away[1:]) if home and away and (home[0], away[0]) == (hs, aws) else ()
        yield NetGameInput(gid, h, a, hs, aws, bool(row["neutral_site"]), *stats)


def upsert_boxes(con, game, source_ids, boxes, source, retrieved_at):
    event, home, away = source_ids
    teams = {b.team_id: b for b in boxes}
    if len(teams) != 2 or len(boxes) != 2:
        raise ValueError("Expected two distinct team IDs")
    # A raw /games dump may lack /teams. In that case require explicit sides as
    # well as both scores before retaining the event's team IDs.
    sides = {b.side: b.team_id for b in boxes}
    home, away = home or sides.get("home"), away or sides.get("away")
    if {home, away} != teams.keys():
        raise ValueError("Team ID mismatch")
    if (teams[home].points, teams[away].points) != (game.home_score, game.away_score):
        raise ValueError("Final score mismatch")
    rows = []
    for school, team in ((game.home_team_id, home), (game.away_team_id, away)):
        b = teams[team]
        rows.append((game.game_id, school, source, event, team, b.points, b.fga, b.orb, b.tov, b.fta, retrieved_at))
    con.execute("UPDATE cbb_game_sources SET home_source_team_id=?,away_source_team_id=? WHERE game_id=?",
                (home, away, game.game_id))
    con.executemany("""INSERT INTO cbb_box_scores VALUES(?,?,?,?,?,?,?,?,?,?,?,'ok')
        ON CONFLICT(game_id,school_id) DO UPDATE SET source=excluded.source,source_game_id=excluded.source_game_id,
        source_team_id=excluded.source_team_id,points=excluded.points,fga=excluded.fga,orb=excluded.orb,
        tov=excluded.tov,fta=excluded.fta,retrieved_at=excluded.retrieved_at,status='ok'""", rows)


def ingest_box_scores(con, year, *, cutoff_utc, retrieved_at, csv_path=None, fetch_espn=False,
                      transport=None, time_budget=None):
    ensure_net_tables(con)
    ids = {gid: (event, h, a) for gid, event, h, a in con.execute("""SELECT game_id,source_game_id,
        home_source_team_id,away_source_team_id FROM cbb_game_sources JOIN games USING(game_id)
        WHERE year=? AND source_game_id!=''""", (year,))}
    games = list(_inputs(con, year, cutoff_utc))
    local, errors = {}, []
    if csv_path:
        local, errors = read_sportsdataverse(csv_path, {ids[g.game_id][0] for g in games if g.game_id in ids})
    imported = fetched = absent = 0
    started = monotonic()
    for g in games:
        if g.game_id not in ids:
            absent += 1
            continue
        keys = ids[g.game_id]
        event = keys[0]
        if event in local:
            try:
                upsert_boxes(con, g, keys, local[event], "sportsdataverse", retrieved_at)
                imported += 1
                continue
            except ValueError as exc:
                errors.append(f"{event}: {exc}")
        if fetch_espn and g.home_fga is None:
            if time_budget is not None and monotonic() - started >= time_budget:
                errors.append("ESPN time budget exhausted")
                break
            try:
                boxes = fetch_espn_summary(event, transport)
                upsert_boxes(con, g, keys, boxes, "espn", retrieved_at)
                fetched += 1
            except Exception as exc:
                errors.append(f"{event}: {exc}")
    return dict(imported=imported, fetched=fetched, missing_source_ids=absent, errors=errors)


def recompute_cbb_net(con, year, *, as_of_date, cutoff_utc, updated_at, min_box_score_coverage=MIN_COVERAGE):
    ensure_net_tables(con)
    day = date.fromisoformat(str(as_of_date)).isoformat()
    games = list(_inputs(con, year, cutoff_utc))
    try:
        fit = estimate_net(games, min_box_score_coverage=min_box_score_coverage)
    except InsufficientCoverage as exc:
        return dict(status="insufficient_coverage", reason=str(exc), games_counted=len(games),
                    box_score_games=sum(g.home_fga is not None for g in games))
    digest = sha256(json.dumps([MODEL_VERSION, [astuple(g) for g in games]], separators=(",", ":")).encode()).hexdigest()
    baseline = con.execute("""SELECT snapshot_id FROM cbb_net_snapshots WHERE year=? AND as_of_date<?
                              ORDER BY as_of_date DESC LIMIT 1""", (year, day)).fetchone()
    prior = baseline[0] if baseline else None
    sid, prior = con.execute("""INSERT INTO cbb_net_snapshots(year,as_of_date,cutoff_utc,model_version,input_digest,
        games_counted,box_score_games,missing_box_score_games,hca_eff,hca_val,baseline_snapshot_id,updated_at,bubble_pythag)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(year,as_of_date) DO UPDATE SET
        cutoff_utc=excluded.cutoff_utc,model_version=excluded.model_version,input_digest=excluded.input_digest,
        games_counted=excluded.games_counted,box_score_games=excluded.box_score_games,
        missing_box_score_games=excluded.missing_box_score_games,hca_eff=excluded.hca_eff,hca_val=excluded.hca_val,
        bubble_pythag=excluded.bubble_pythag,updated_at=excluded.updated_at RETURNING snapshot_id,baseline_snapshot_id""",
        (year, day, cutoff_utc, MODEL_VERSION, digest, fit.games_counted, fit.box_score_games,
         fit.missing_box_score_games, fit.hca_eff, fit.hca_val, prior, updated_at, fit.bubble_pythag)).fetchone()
    # A historical backfill between reruns must not silently change the comparison day.
    previous = {team: (rank, wab, wab_rank) for team, rank, wab, wab_rank in con.execute(
        "SELECT school_id,rank,wab,wab_rank FROM cbb_net_rankings WHERE snapshot_id=?", (prior,))}
    con.execute("DELETE FROM cbb_net_rankings WHERE snapshot_id=?", (sid,))
    con.executemany("""INSERT INTO cbb_net_rankings(snapshot_id,school_id,rank,combined_score,efficiency,
        efficiency_rank,value,value_rank,wab,wab_rank,net_off_eff,net_def_eff,prev_rank,prev_wab,prev_wab_rank)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", [
        (sid, r.team_id, r.rank, r.combined_score, r.efficiency, r.efficiency_rank, r.value, r.value_rank,
         r.wab, r.wab_rank, r.net_off_eff, r.net_def_eff, *previous.get(r.team_id, (None, None, None)))
        for r in fit.ordered])
    return dict(status="ok", snapshot_id=sid, input_digest=digest, games_counted=fit.games_counted,
                box_score_games=fit.box_score_games, teams=len(fit.ordered))
