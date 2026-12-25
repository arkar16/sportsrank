"""Advance the active football season from its normalized, transactional game rows."""

from collections import defaultdict
from dataclasses import astuple, replace
import json
import logging

from cfb.cors_v1 import CompletedGame, KalmanState, MODEL_VERSION, ScheduledGame, replay_seasons
from .archive import (PROVISIONAL_SPREADS_DDL, RATING_SOURCES_DDL, _cfb_checkpoint_sort, _compress,
                      _read_cfb_inputs, _scaled, _store_rankings)


def store_rating_sources(db, replays):
    """Replace the inherited points of every checkpoint whose stored ratings match its replay.

    Earned points are the stored rating minus inherited, so a checkpoint from another replay
    gets no rows. Returns the row count and those skipped checkpoints.
    """
    db.execute(RATING_SOURCES_DDL)
    schools = dict(db.execute("SELECT school_id, canonical_name FROM schools"))
    stored, skipped = 0, []
    for replay in replays:
        rankings = {"PRESEASON": replay.preseason, **{f"W{w}": rows for w, rows in replay.weekly_rankings.items()}}
        sources = dict(replay.rating_sources)
        if replay.final_ranking is not None:
            rankings["FINAL"] = replay.final_ranking
            sources["FINAL"] = sources[f"W{replay.max_completed_week}"]
        for cpid, code in db.execute("SELECT checkpoint_id, code FROM checkpoints WHERE year=?", (replay.year,)).fetchall():
            db.execute("DELETE FROM rating_sources WHERE checkpoint_id=?", (cpid,))
            ids = {schools[sid]: (sid, rating) for sid, rating in
                   db.execute("SELECT school_id, rating FROM rankings WHERE checkpoint_id=?", (cpid,))}
            if {name: rating for name, (_, rating) in ids.items()} != {
                    r["school"]: _scaled(r["cors"], 100) for r in rankings.get(code, ())}:
                skipped.append(f"{replay.year} {code}")
                continue
            rows = [
                (cpid, ids[name][0], _scaled(inherited, 10000), _scaled(weight, 10000))
                for name, (inherited, weight) in sources.get(code, {}).items()
            ]
            db.executemany("INSERT INTO rating_sources VALUES (?,?,?,?)", rows)
            stored += len(rows)
    return stored, skipped


def backfill_cfb_rating_sources(db):
    """Replay every football season and store its inherited points. Nothing else changes."""
    replays, _ = replay_seasons(_read_cfb_inputs(db), track_sources=True)
    stored, skipped = store_rating_sources(db, replays)
    if skipped:
        raise ValueError(f"Stored football ratings differ from their replay: {', '.join(skipped[:5])}")
    return {"seasons": len(replays), "rating_sources": stored}


def update_replay(db, year, stamp, cache):
    inputs = _read_cfb_inputs(db, from_year=year if cache.state else None)
    if not inputs or inputs[-1].year != year:
        raise ValueError("Active football season must follow its historical carryover")
    members = dict(inputs[-1].members)
    schools = dict(db.execute("SELECT school_id, canonical_name FROM schools"))
    standings = {r[0]: (r[1], r[2]) for r in db.execute("""
        SELECT s.canonical_name,s.school_id,r.conf_id FROM rankings r JOIN checkpoints c USING(checkpoint_id)
        JOIN schools s USING(school_id) WHERE c.year=? AND c.code='PRESEASON'
    """, (year,))}
    completed, scheduled = {}, []
    ids = defaultdict(list)
    # The issued week 13 import has blank divisions even for roster members.
    db.execute("""
        UPDATE games SET home_division='fbs' WHERE year=? AND home_division='' AND home_school_id IN
        (SELECT school_id FROM rankings JOIN checkpoints USING(checkpoint_id) WHERE year=? AND code='PRESEASON')
    """, (year, year))
    db.execute("""
        UPDATE games SET away_division='fbs' WHERE year=? AND away_division='' AND away_school_id IN
        (SELECT school_id FROM rankings JOIN checkpoints USING(checkpoint_id) WHERE year=? AND code='PRESEASON')
    """, (year, year))
    for g in db.execute("SELECT * FROM games WHERE year=? ORDER BY game_id", (year,)):
        h, a = schools[g["home_school_id"]], schools[g["away_school_id"]]
        hd, ad = g["home_division"], g["away_division"]
        if (hd == "fbs") != (h in members) or (ad == "fbs") != (a in members) or not (hd and ad):
            raise ValueError(f"Incomplete football classification for {a} at {h}")
        week, neutral = g["week"], bool(g["neutral_site"])
        ids[week, h, a, neutral].append(g["game_id"])
        if g["home_score"] is None:
            scheduled.append(ScheduledGame(week, h, hd, a, ad, neutral))
        else:
            obs = CompletedGame(week, h, hd, g["home_score"], a, ad, g["away_score"], neutral,
                                g["provider_game_id"], g["game_date"])
            if obs in completed:
                raise ValueError("Ambiguous completed football game")
            completed[obs] = g["game_id"]

    # A partial week can acquire impacts, but its unfinished slate cannot use
    # those results as its own pregame evidence or close the weekly ranking.
    first_open = min((g.week for g in scheduled), default=None)
    closed = max((g.week for g in completed if first_open is None or g.week < first_open), default=-1)
    old_weeks = inputs[-1].existing_ranking_weeks
    edge = max(closed, max(old_weeks, default=-1))
    ranking_weeks = tuple(sorted(set(old_weeks) | {g.week for g in completed if g.week <= closed}))
    inputs[-1] = replace(inputs[-1], completed_games=tuple(completed), upcoming_games=tuple(scheduled),
                         existing_ranking_weeks=ranking_weeks)
    db.execute("""
        UPDATE replay_inputs SET completed_override_zlib=NULL, upcoming_zlib=?, ranking_weeks=? WHERE year=?
    """, (_compress(json.dumps([astuple(g) for g in scheduled]).encode()), json.dumps(ranking_weeks), year))
    if cache.state:
        genesis = cache.state["genesis"]
        state = KalmanState(**cache.state["filter"])
    else:
        genesis = inputs[0].year
        _, state = replay_seasons(inputs[:-1], track_sources=True)
        if len(inputs) > 1:
            # replay_seasons mutates state. Serialize it before the active fit.
            cache.capture(dict(genesis=genesis, filter=vars(state)))
    (model,), _ = replay_seasons(inputs[-1:], state=state, genesis_year=genesis, track_sources=True)
    for week in ranking_weeks:
        code = f"W{week}"
        sort, label = _cfb_checkpoint_sort(code)
        cp = db.execute("SELECT checkpoint_id FROM checkpoints WHERE year=? AND code=?", (year, code)).fetchone()
        if cp:
            cpid = cp[0]
        else:
            cpid = db.execute("""
                INSERT INTO checkpoints(year,code,label,sort_order,updated_at,model_version) VALUES (?,?,?,?,?,?)
            """, (year, code, label, sort, stamp, MODEL_VERSION)).lastrowid
        _store_rankings(db, (
            (cpid, standings[r["school"]][0], r["rank"], _scaled(r["cors"], 100), r["record"],
             standings[r["school"]][1], _scaled(r["mov"], 100), _scaled(r["sos"], 100))
            for r in model.weekly_rankings[week]
        ))
    _, skipped = store_rating_sources(db, (model,))
    if skipped:
        logging.getLogger(__name__).warning("Skipped rating_sources for mismatched checkpoints: %s", ", ".join(skipped))
    db.executemany("""
        UPDATE games SET home_cors_delta=?,away_cors_delta=? WHERE game_id=?
    """, ((_scaled(changes.get(g.home_team), 10000), _scaled(changes.get(g.away_team), 10000), completed[g])
          for g, changes in model.game_impacts.items()))
    for slates in (model.weekly_spreads, model.upcoming_spreads):
        for week, rows in slates.items():
            if week > edge and week != first_open:
                continue
            for r in rows:
                key = (week, r["home_team"], r["away_team"], r["neutral_site"] == "True")
                db.executemany("UPDATE games SET home_handicap=? WHERE game_id=? AND home_handicap IS NULL",
                               ((_scaled(r["home_handicap"], 100), gid) for gid in ids[key]))
    # The slates skipped above follow the latest ratings until their week opens.
    # Each run replaces every provisional line. None becomes an issued forecast.
    db.execute(PROVISIONAL_SPREADS_DDL)
    db.execute("DELETE FROM provisional_spreads")
    unissued = {r[0] for r in db.execute(
        "SELECT game_id FROM games WHERE year=? AND home_score IS NULL AND home_handicap IS NULL", (year,))}
    provisional = {}
    for week, rows in model.upcoming_spreads.items():
        if week <= edge or week == first_open:
            continue
        for r in rows:
            key = (week, r["home_team"], r["away_team"], r["neutral_site"] == "True")
            line = _scaled(r["home_handicap"], 100)
            for gid in ids[key]:
                if gid in unissued and provisional.setdefault(gid, line) != line:
                    raise ValueError("Conflicting provisional football spreads")
    db.executemany("INSERT INTO provisional_spreads VALUES (?,?)", provisional.items())
    latest = f"W{edge}" if edge >= 0 else "PRESEASON"
    db.execute("UPDATE seasons SET latest_checkpoint=?,home_advantage=? WHERE year=?", (latest, model.hfa_used, year))
