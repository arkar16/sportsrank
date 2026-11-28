"""Translate factual basketball archive rows to and from the frozen CORS replay."""

from collections import defaultdict
from contextlib import closing
import csv
from dataclasses import dataclass
from datetime import datetime
import io
import json
from pathlib import Path
import sqlite3
import zlib

from cbb import cors_v1, replay
from cbb.source import EASTERN, Game, Season, Team, fixture_start, latest_start
from .archive import _pack_start, _scaled, _store_rankings, expand_start


def repair_fixtures(db, model_db: Path):
    """v3 HTML import dropped time precision and court for supplemental fixtures."""
    query = """
        SELECT g.game_id, g.year, g.provider_game_id, g.game_date, g.date_only, g.neutral_site,
               h.canonical_name, a.canonical_name, g.home_score, g.away_score
        FROM games g JOIN schools h ON h.school_id=g.home_school_id
                     JOIN schools a ON a.school_id=g.away_school_id
        WHERE g.start_utc='' ORDER BY g.game_id
    """
    repaired = changed_time_precision = changed_venue = 0
    with closing(sqlite3.connect(model_db.resolve().as_uri() + "?mode=ro", uri=True)) as source:
        source.execute("BEGIN")
        for gid, year, pid, day, old_precision, old_venue, home, away, hs, aws in db.execute(query):
            row = source.execute("SELECT start_utc, status, raw_json FROM games WHERE id=? AND season=?",
                                 (pid, year)).fetchone()
            if row is None:
                raise ValueError(f"Missing CBBD source fixture {year}/{pid}")
            stamp, status, raw = row
            g = json.loads(raw)
            date_only, neutral = g["startTimeTbd"], g["neutralSite"]
            if (type(date_only) is not bool or type(neutral) is not bool or
                    (g["id"], g["season"], g["homeTeam"], g["awayTeam"]) != (int(pid), year, home, away)):
                raise ValueError(f"CBBD fixture identity mismatch for {year}/{pid}")
            start = fixture_start(stamp, date_only)
            if (day != start.astimezone(EASTERN).date().isoformat() or
                    (hs is not None and (status, g['homePoints'], g['awayPoints']) != ('final', hs, aws))):
                raise ValueError(f"CBBD fixture date or score mismatch for {year}/{pid}")
            db.execute("UPDATE games SET start_utc=?, date_only=?, neutral_site=? WHERE game_id=?",
                       (_pack_start(start.isoformat()), int(date_only), int(neutral), gid))
            repaired += 1
            changed_time_precision += date_only != old_precision
            changed_venue += neutral != old_venue
    return {"repaired_games": repaired, "changed_date_only": changed_time_precision, "changed_venue": changed_venue}


@dataclass
class SeasonInput:
    season: Season
    tier_observations: list[tuple[datetime, int, int, int]]


def season_inputs(db):
    """Use preseason membership and source IDs, including same-name non-D-I opponents."""
    schools = dict(db.execute("SELECT school_id, provider_id FROM schools"))
    rosters = defaultdict(dict)
    for year, tid, name, conf in db.execute("""
        SELECT c.year,s.provider_id,s.canonical_name,f.name FROM rankings r
        JOIN checkpoints c USING(checkpoint_id) JOIN schools s USING(school_id)
        JOIN conferences f USING(conf_id) WHERE c.code='W0' ORDER BY c.year,s.provider_id
    """):
        rosters[year][tid] = Team(tid, name, conf)
    for year, teams in rosters.items():
        ledger = db.execute("SELECT data_zlib FROM provenance_blobs WHERE path=?",
                            (f"/cbb/seasons/{year}/excitement/baselines-v1.csv",)).fetchone()
        # Some historical CBBD opponent names denote two distinct provider IDs.
        # The supplemental ledger retained the per-game ID on both sides.
        identities = {}
        if ledger:
            for row in csv.DictReader(io.StringIO(zlib.decompress(ledger[0]).decode())):
                identities[row["game"]] = tuple(int(row[k]) if row[k].isdecimal() else None
                                               for k in ("home_id", "away_id"))
        games, tier = [], []
        for g in db.execute("SELECT * FROM games WHERE year=? ORDER BY game_id", (year,)):
            if not g["start_utc"]:
                raise ValueError("Incomplete basketball replay inputs; run web.archive repair-cbb on this archive")
            pid = g["provider_game_id"]
            home, away = identities.get(pid, (schools[g["home_school_id"]], schools[g["away_school_id"]]))
            if pid not in identities:
                if g["home_division"] == "non-d1":
                    home = None
                if g["away_division"] == "non-d1":
                    away = None
            start = datetime.fromisoformat(expand_start(g["start_utc"]))
            date_only, neutral = bool(g["date_only"]), bool(g["neutral_site"])
            score = None if g["home_score"] is None else (g["home_score"], g["away_score"])
            if home in teams and away in teams:
                # Unverified historical fixtures outside the D-I replay have
                # supplemental ledger entries. They never define a weekly slate.
                if score is None and pid in identities and g["home_handicap"] is None:
                    continue
                games.append(Game(int(pid), start, home, away, neutral, "scheduled" if score is None else "final",
                                  score, date_only=date_only))
            elif score is not None and ((home in teams) != (away in teams)):
                sign = 1 if home in teams else -1
                tier.append((latest_start(start, date_only), home if home in teams else away,
                             sign * (score[0] - score[1]), 0 if neutral else sign))
        yield SeasonInput(Season(year, teams, tuple(games)), tier)


def replay_inputs(inputs):
    # Stream the baseline stats and v1 fits together; release the matrices and
    # weekly tables for a season before constructing the next one.
    keys, tiers = {}, {}

    def baselines():
        previous = ()
        for item in inputs:
            season = item.season
            keys.update(((season.year, tid), tid) for tid in season.teams)
            tiers[season.year] = item.tier_observations
            baseline = replay._replay(season, previous, replay.HOME_ADVANTAGE, replay.CARRYOVER_STRENGTH,
                                      replay.MARGIN_WEIGHT)
            previous = baseline["final_rankings"]
            yield baseline
            del tiers[season.year]

    yield from cors_v1.iter_cors_v1_seasons(baselines(), keys, nond1_by_season=tiers, use_roster=True)


def _hundredths(value):
    # The imported ranking sheets formatted binary floats to two decimal places.
    return _scaled(f"{value:.2f}", 100)


def store_replay(db, model, *, as_of=None):
    """Rebuild stored checkpoints, or advance the active edition through as_of."""
    year = model["season"]
    schools = {r[0]: r[1] for r in db.execute("SELECT provider_id,school_id FROM schools WHERE provider_id IS NOT NULL")}
    confs = dict(db.execute("SELECT name,conf_id FROM conferences"))
    cps = {r["code"]: r for r in db.execute("SELECT * FROM checkpoints WHERE year=?", (year,))}
    season = db.execute("SELECT latest_checkpoint FROM seasons WHERE year=?", (year,)).fetchone()
    latest = season[0]
    previous_cutoff = cps[latest]["cutoff_utc"]
    weeks = {c["cutoff_utc"]: c["week"] for c in model["rankings"]}
    by_code = {f"W{c['week']}": c for c in model["rankings"]}
    if "FINAL" in cps:
        by_code["FINAL"] = by_code[f"W{weeks[model['final_cutoff_utc']]}"]
    if cps.keys() - by_code.keys():
        raise ValueError(f"Missing replay checkpoint for {year}")

    ranked = 0
    for code, cp in by_code.items():
        cutoff = cp["cutoff_utc"]
        if code in cps:
            if cps[code]["cutoff_utc"] != cutoff:
                raise ValueError(f"Basketball checkpoint boundary changed for {year}/{code}")
            cpid = cps[code]["checkpoint_id"]
        elif as_of and datetime.fromisoformat(cutoff) <= as_of:
            cpid = db.execute("""
                INSERT INTO checkpoints(year, code, label, sort_order, cutoff_utc, updated_at, model_version)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (year, code, f"Week {cp['week']}", cp["week"], cutoff, as_of.isoformat(), cors_v1.VERSION)).lastrowid
            latest = code
        else:
            continue
        rows = [(cpid, schools[r["team_id"]], r["rank"], _hundredths(r["cors"]),
                 f"{r['wins']}–{r['losses']}", confs[r["conference"]], _hundredths(r["mov"]), _hundredths(r["sos"]))
                for r in cp["rows"]]
        _store_rankings(db, rows)
        ranked += len(rows)
    courts = by_code[latest]["home_advantages"]
    db.executemany("""
        INSERT INTO home_courts VALUES (?,?,?) ON CONFLICT(year,school_id) DO UPDATE SET points=excluded.points
    """, ((year, schools[tid], points) for tid, points in courts.items()))
    db.execute("UPDATE seasons SET home_advantage=?, latest_checkpoint=? WHERE year=?",
               (sum(courts.values()) / len(courts), latest, year))

    games = {int(r["provider_game_id"]): r for r in db.execute(
        "SELECT game_id,provider_game_id,home_handicap,pick_path FROM games WHERE year=?", (year,))}
    impacts, forecasts, previous_projections = [], [], []
    for g in model["forecasts"]:
        archived = games[g["game_id"]]
        gid = archived["game_id"]
        if "home_cors_delta" in g:
            impacts.append((_scaled(g["home_cors_delta"], 10000), _scaled(g["away_cors_delta"], 10000), gid))
        if as_of is None:
            continue
        cutoff = g["cutoff_utc"]
        handicap = archived["home_handicap"]
        if cutoff <= by_code[latest]["cutoff_utc"]:
            current = -_scaled(g["home_margin"], 100)
            if handicap is None:
                handicap = current
            elif (cutoff > previous_cutoff and g["home_points"] is None and
                  datetime.fromisoformat(g["start_utc"]) > as_of and not archived["pick_path"] and handicap != current):
                # A remaining-season schedule preview can now use its actual
                # Monday. Retain the old value with the edition where we saw it.
                previous_projections.append((gid, season[0], handicap))
                handicap = current
        forecasts.append((weeks[cutoff], handicap, gid))
    if as_of is not None:
        db.execute("""
            CREATE TABLE IF NOT EXISTS retained_projections(
                game_id INTEGER NOT NULL REFERENCES games(game_id), observed_checkpoint TEXT NOT NULL,
                home_handicap INTEGER NOT NULL, PRIMARY KEY(game_id,observed_checkpoint)
            ) WITHOUT ROWID
        """)
        db.executemany("INSERT INTO retained_projections VALUES (?,?,?)", previous_projections)
    db.executemany("UPDATE games SET home_cors_delta=?, away_cors_delta=? WHERE game_id=?", impacts)
    db.executemany("UPDATE games SET week=?, home_handicap=? WHERE game_id=?", forecasts)
    return ranked, len(impacts)
