"""Freeze weekly football BEVs and grade newly verified finals in the private archive."""

from bisect import bisect_left
from collections import defaultdict
from dataclasses import asdict, replace
import json
import zlib

from alltime_excitement import Game, Leaders, football_anchor
from cfb.cfbd_appeal import fingerprint, load
from cfb.cors_v1 import FCS_INIT_MEAN, FCS_MIN_YEAR, OTHER_INIT_MEAN
from cfb.excitement import QualifiedPregame, calculate_bev, matchup_quality
from cfb.game_excitement import GameAppeal, Matchup, grade_appeal
from cfb.sparse_excitement import pregame_prior
from .archive import CODE_TO_BASIS, _EVIDENCE_TO_CODE, _scaled


def _issued_inputs(db, year):
    """The imported scores can predate the archive's current CORS model."""
    saved = db.execute("SELECT data_zlib FROM provenance_blobs WHERE path=?",
                       (f"/cfb/years/{year}/excitement/bev-v1.json",)).fetchone()
    inputs = {}
    if saved:
        ledger = json.loads(zlib.decompress(saved[0]))
        for row in ledger.get("pregame_baselines_v1", []):
            inputs[tuple(row["matchup"])] = (_scaled(row["bev"], 10), "b", row["quality"], None)
        for row in ledger["games"]:
            f = row["forecast"]
            inputs[tuple(row["matchup"])] = (_scaled(row["bev"], 10), "", matchup_quality(f["home_rank"], f["away_rank"]),
                                             float(f["home_margin"]))
    return inputs


def _weekly_pregame(game, year, rows, checkpoint):
    home, away = rows.get(game["home_school_id"]), rows.get(game["away_school_id"])
    if home and away and game["home_handicap"] is not None and game["bev_basis"] != "b":
        margin = -game["home_handicap"] / 100
        pre = QualifiedPregame(home[0], away[0], margin, game["provider_game_id"] or str(game["game_id"]), checkpoint)
        return _scaled(calculate_bev(pre).value, 10), "", matchup_quality(home[0], away[0]), margin
    fcs = year >= FCS_MIN_YEAR and "fcs" in (game["home_division"], game["away_division"])
    prior = pregame_prior(home, away, field_size=len(rows), close=14,
                          missing_rating=FCS_INIT_MEAN if fcs else OTHER_INIT_MEAN)
    return _scaled(prior.bev, 10), "b", prior.quality, None


def refresh_appeal(db, year, periods):
    games = db.execute("""
        SELECT g.*,h.canonical_name AS home,a.canonical_name AS away FROM games g
        JOIN schools h ON h.school_id=g.home_school_id JOIN schools a ON a.school_id=g.away_school_id
        WHERE year=? AND (bev IS NULL OR (home_score IS NOT NULL AND aev IS NULL))
    """, (year,)).fetchall()
    if not games:
        return
    reference = load()
    evidence = reference.season(year)
    issued = _issued_inputs(db, year)
    db.execute("""CREATE TABLE IF NOT EXISTS football_appeal_inputs(
        game_id INTEGER PRIMARY KEY REFERENCES games(game_id), checkpoint TEXT NOT NULL,
        quality REAL NOT NULL, home_margin REAL)""")
    frozen = {gid: (q, m) for gid, q, m in db.execute("SELECT game_id,quality,home_margin FROM football_appeal_inputs")}
    standings = defaultdict(dict)
    for code, school, rank, rating in db.execute("""
        SELECT code,school_id,rank,rating FROM checkpoints JOIN rankings USING(checkpoint_id)
        WHERE year=? AND (code='PRESEASON' OR code LIKE 'W%')
    """, (year,)):
        standings[-1 if code == "PRESEASON" else int(code[1:])][school] = rank, rating / 100
    weeks = sorted(standings)
    additions = []
    for g in games:
        key = Matchup(g["week"], g["home"], g["away"], bool(g["neutral_site"]))
        gid, pid = g["game_id"], g["provider_game_id"]
        bev, basis = g["bev"], g["bev_basis"]
        if gid in frozen:
            quality, margin = frozen[gid]
        elif tuple(key[:4]) in issued:
            original_bev, original_basis, quality, margin = issued[tuple(key[:4])]
            if bev is None:
                bev, basis = original_bev, original_basis
        else:
            before = bisect_left(weeks, key.week)
            if not before:
                raise ValueError("Football appeal needs a preceding ranking checkpoint")
            week = weeks[before - 1]
            checkpoint = "PRESEASON" if week == -1 else f"W{week}"
            value, new_basis, quality, margin = _weekly_pregame(g, year, standings[week], checkpoint)
            if bev is None:
                bev, basis = value, new_basis
            db.execute("INSERT INTO football_appeal_inputs VALUES (?,?,?,?)", (gid, checkpoint, quality, margin))
        anchor = g["excitement_anchor"] or football_anchor(key)
        db.execute("UPDATE games SET bev=?,bev_basis=?,excitement_anchor=? WHERE game_id=?", (bev, basis, anchor, gid))
        final = None if g["home_score"] is None else (g["home_score"], g["away_score"])
        score = GameAppeal(f"{bev / 10:.1f}", final, bev_basis=CODE_TO_BASIS.get(basis, basis))
        if g["aev"] is not None:
            score = replace(score, aev=g["aev"] / 10000, tier=g["aev_tier"])
        elif final is not None:
            saved = evidence.get(fingerprint(year, key, final))
            score = grade_appeal(score, reference, quality, margin, evidence=saved, game_id=pid,
                                 ends=periods.get(pid, ()))
            stored = _scaled(score.aev, 10000)
            score = replace(score, aev=stored / 10000)
            db.execute("UPDATE games SET aev=?,aev_tier=?,aev_estimated=?,aev_evidence=? WHERE game_id=?",
                       (stored, score.tier, int(score.estimated), _EVIDENCE_TO_CODE[score.evidence_label], gid))
        additions.append(Game.from_score("cfb", year, g["game_date"] or f"Week {key.week}",
                                         key.away, key.home, anchor, score))
    db.execute("UPDATE seasons SET has_excitement=1 WHERE year=?", (year,))
    _refresh_leaders(db, additions)


def _refresh_leaders(db, additions):
    # Scores are append-only. Include previously ranked games once, with their newly verified final.
    anchors = {(g.year, g.anchor) for g in additions}
    leaders = Leaders()
    for metric, payload in db.execute("SELECT metric,games_json FROM excitement_leaders"):
        leaders.games[metric] = [Game(**r) for r in json.loads(payload) if (r["year"], r["anchor"]) not in anchors]
    leaders.add_season(additions)
    for metric, rows in leaders.games.items():
        count = db.execute(f"SELECT (SELECT count({metric}) FROM games) + "
                           f"(SELECT count({metric}) FROM early_excitement_games)").fetchone()[0]
        db.execute("INSERT OR REPLACE INTO excitement_leaders VALUES (?,?,?)",
                   (metric, count, json.dumps([asdict(g) for g in rows], separators=(",", ":"))))
