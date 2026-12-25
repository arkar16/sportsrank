"""Translate factual basketball archive rows to and from the frozen CORS replay."""

from collections import defaultdict
from contextlib import closing
import csv
from dataclasses import dataclass
from bisect import bisect_left
from datetime import datetime
import io
import json
from pathlib import Path
import sqlite3
import zlib

from cbb import cors_v1, replay
from cbb.source import EASTERN, Game, Season, Team, buffered_result_start, fixture_start, latest_start
from .archive import _pack_start, _scaled, _store_rankings, cancelled_game_ids, expand_start, postponed_game_ids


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


def season_inputs(db, *, active=None, live_window=None, prior_scores=None, prior_sites=None, only_year=None):
    """Use preseason membership and source IDs, including same-name non-D-I opponents."""
    schools = dict(db.execute("SELECT school_id, provider_id FROM schools"))
    cancelled = cancelled_game_ids(db)
    postponed = postponed_game_ids(db)
    rosters = defaultdict(dict)
    for year, tid, name, conf in db.execute("""
        SELECT c.year,s.provider_id,s.canonical_name,f.name FROM rankings r
        JOIN checkpoints c USING(checkpoint_id) JOIN schools s USING(school_id)
        JOIN conferences f USING(conf_id) WHERE c.code='W0' AND (:year IS NULL OR c.year=:year)
        ORDER BY c.year,s.provider_id
    """, {"year": only_year}):
        rosters[year][tid] = Team(tid, name, conf)
    late = {}
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='late_finals'").fetchone():
        late = {pid: datetime.fromisoformat(stamp) for pid, stamp in db.execute("SELECT * FROM late_finals")}
    verified = {}
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='verified_finals'").fetchone():
        verified = dict(db.execute("SELECT * FROM verified_finals"))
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
            if g["game_id"] in postponed:
                continue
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
            if prior_sites and g["game_id"] in prior_sites:
                neutral = prior_sites[g["game_id"]]
            score = None if g["home_score"] is None else (g["home_score"], g["away_score"])
            if prior_scores and g["game_id"] in prior_scores:
                score = prior_scores[g["game_id"]]
            if home in teams and away in teams:
                # Unverified historical fixtures outside the D-I replay have
                # supplemental ledger entries. They never define a weekly slate.
                if score is None and pid in identities and g["home_handicap"] is None:
                    continue
                status = "final" if score is not None else "scheduled"
                if g["game_id"] in cancelled:
                    status = "cancelled"
                games.append(Game(int(pid), start, home, away, neutral, status,
                                  score, date_only=date_only, observed_after=late.get(pid), verified_at=verified.get(pid)))
            elif score is not None and ((home in teams) != (away in teams)):
                sign = 1 if home in teams else -1
                available = buffered_result_start(start, date_only, late.get(pid), verified.get(pid),
                                                  live_window if year == active else None)
                tier.append((available, home if home in teams else away,
                             sign * (score[0] - score[1]), 0 if neutral else sign))
        yield SeasonInput(Season(year, teams, tuple(games)), tier)


def replay_inputs(inputs, *, active=None, live_window=None, through=None, seed=None, seed_after=None):
    # Stream the baseline stats and v1 fits together; release the matrices and
    # weekly tables for a season before constructing the next one.
    keys, tiers = {}, {}

    def baselines():
        previous = seed["baseline"] if seed else ()
        for item in inputs:
            season = item.season
            keys.update(((season.year, tid), tid) for tid in season.teams)
            tiers[season.year] = item.tier_observations
            baseline = replay._replay(season, previous, replay.HOME_ADVANTAGE, replay.CARRYOVER_STRENGTH,
                                      replay.MARGIN_WEIGHT, live_window=live_window if season.year == active else None,
                                      through=through if season.year == active else None)
            if season.year == active and live_window:
                baseline["live_window"] = live_window
            previous = baseline["final_rankings"]
            yield baseline
            del tiers[season.year]

    yield from cors_v1.iter_cors_v1_seasons(baselines(), keys, seed=seed, nond1_by_season=tiers,
                                           use_roster=True, seed_after=seed_after)


def _hundredths(value):
    # The imported ranking sheets formatted binary floats to two decimal places.
    return _scaled(f"{value:.2f}", 100)


def rankings_before_corrections(db):
    """Recompute frozen weeks with the scores and courts known when issued."""
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    def revisions(table, fields):
        if table not in tables:
            return []
        return list(db.execute(f"""SELECT year,through_cutoff_utc,game_id,{fields}
            FROM {table} p JOIN games USING(game_id) ORDER BY year,through_cutoff_utc DESC"""))

    scores = revisions("prior_final_scores", "p.home_score,p.away_score")
    sites = revisions("prior_game_sites", "p.neutral_site")
    issued = {}
    for year, cutoff in sorted({(r["year"], r["through_cutoff_utc"]) for r in scores + sites}):
        # For each fixture and field the earliest applicable observation wins.
        prior_scores = {gid: (h, a) for y, through, gid, h, a in scores if y == year and through >= cutoff}
        prior_sites = {gid: bool(site) for y, through, gid, site in sites if y == year and through >= cutoff}
        end = datetime.fromisoformat(cutoff)
        inputs = season_inputs(db, prior_scores=prior_scores, prior_sites=prior_sites)
        for model in replay_inputs(inputs, active=year, through=end):
            if model["season"] == year:
                for cp in model["rankings"]:
                    if datetime.fromisoformat(cp["cutoff_utc"]) <= end:
                        issued.setdefault((year, cp["cutoff_utc"]), cp["rows"])
                break
    return issued


def _rankings(db, cpid, rows, schools, confs):
    _store_rankings(db, (
        (cpid, schools[r["team_id"]], r["rank"], _hundredths(r["cors"]), f"{r['wins']}–{r['losses']}",
         confs[r["conference"]], _hundredths(r["mov"]), _hundredths(r["sos"])) for r in rows
    ))


def store_replay(db, model, *, as_of=None, impact_cutoff=None, issued_rankings=None, resolved_ids=()):
    """Cold rebuilds restore every stored fit. Updates only write new official fits or LIVE."""
    year = model["season"]
    schools = dict(db.execute("SELECT provider_id,school_id FROM schools WHERE provider_id IS NOT NULL"))
    confs = dict(db.execute("SELECT name,conf_id FROM conferences"))
    cps = {r["code"]: r for r in db.execute("SELECT * FROM checkpoints WHERE year=?", (year,))}
    previous = max((r for code, r in cps.items() if code.startswith("W")), key=lambda r: r["sort_order"])
    live = model.get("live_window")
    old_live = cps.pop("LIVE", None)
    by_code = {("LIVE" if live and cp["cutoff_utc"] == live[1].isoformat() else f"W{cp['week']}"): cp
               for cp in model["rankings"]}
    if "FINAL" in cps:
        by_code["FINAL"] = next(c for c in model["rankings"] if c["cutoff_utc"] == model["final_cutoff_utc"])
    if cps.keys() - by_code.keys():
        raise ValueError(f"Missing replay checkpoint for {year}")
    if old_live and not live:
        db.execute("DELETE FROM rankings WHERE checkpoint_id=?", (old_live["checkpoint_id"],))
        db.execute("DELETE FROM checkpoints WHERE checkpoint_id=?", (old_live["checkpoint_id"],))
    latest = previous["code"] if as_of else db.execute(
        "SELECT latest_checkpoint FROM seasons WHERE year=?", (year,)).fetchone()[0]
    new_editions = []
    ranked = 0
    for code, cp in by_code.items():
        cutoff = cp["cutoff_utc"]
        if code in cps:
            if datetime.fromisoformat(cps[code]["cutoff_utc"]) != datetime.fromisoformat(cutoff):
                raise ValueError(f"Basketball checkpoint boundary changed for {year}/{code}")
            if as_of:
                continue
            cpid = cps[code]["checkpoint_id"]
        elif code == "LIVE" and old_live:
            cpid = old_live["checkpoint_id"]
            db.execute("UPDATE checkpoints SET cutoff_utc=?,updated_at=? WHERE checkpoint_id=?", (cutoff, cutoff, cpid))
            latest = code
        elif as_of and datetime.fromisoformat(cutoff) <= as_of:
            label, order = ("Live", 9990) if code == "LIVE" else (f"Week {cp['week']}", cp["week"])
            cpid = db.execute("""
                INSERT INTO checkpoints(year,code,label,sort_order,cutoff_utc,updated_at,model_version)
                VALUES (?,?,?,?,?,?,?)
            """, (year, code, label, order, cutoff, as_of.isoformat(), cors_v1.VERSION)).lastrowid
            latest = code
            if code != "LIVE":
                new_editions.append(cp)
        else:
            continue
        rows = (issued_rankings or {}).get((year, cutoff), cp["rows"])
        _rankings(db, cpid, rows, schools, confs)
        ranked += len(rows)
    cp = by_code[latest]
    courts = cp["home_advantages"]
    db.executemany("""
        INSERT INTO home_courts VALUES (?,?,?) ON CONFLICT(year,school_id) DO UPDATE SET points=excluded.points
    """, ((year, schools[tid], points) for tid, points in courts.items()))
    db.execute("UPDATE seasons SET home_advantage=?,latest_checkpoint=? WHERE year=?",
               (sum(courts.values()) / len(courts), latest, year))

    ids = dict(db.execute("SELECT provider_game_id,game_id FROM games WHERE year=?", (year,)))
    if as_of:
        db.execute("""CREATE TABLE IF NOT EXISTS live_impacts(
            game_id INTEGER PRIMARY KEY REFERENCES games(game_id), home_delta INTEGER, away_delta INTEGER)""")
        db.execute("""UPDATE games SET (home_cors_delta,away_cors_delta)=(
            SELECT home_delta,away_delta FROM live_impacts WHERE live_impacts.game_id=games.game_id)
            WHERE game_id IN (SELECT game_id FROM live_impacts)""")
        db.execute("DELETE FROM live_impacts")
        if live:
            db.executemany("""INSERT INTO live_impacts SELECT game_id,home_cors_delta,away_cors_delta
                FROM games WHERE game_id=?""", ((ids[str(g["game_id"])],) for g in model["forecasts"]
                                                if g.get("result_cutoff_utc") == cp["cutoff_utc"]))
        impact_cutoff = cp["cutoff_utc"]
        db.execute("INSERT OR REPLACE INTO meta VALUES ('latest_fit_cutoff',?)", (impact_cutoff,))
    impacts = [(_scaled(g["home_cors_delta"], 10000), _scaled(g["away_cors_delta"], 10000), ids[str(g["game_id"])])
               for g in model["forecasts"] if "home_cors_delta" in g and
               (impact_cutoff is None or g["result_cutoff_utc"] <= impact_cutoff)]
    db.executemany("UPDATE games SET home_cors_delta=?,away_cors_delta=? WHERE game_id=?", impacts)
    if as_of:
        prior_label = "LIVE@" + old_live["cutoff_utc"] if old_live else previous["code"]
        _price_games(db, year, model, cp, previous, prior_label, as_of, resolved_ids)
        for edition in new_editions:
            _freeze_edition(db, year, edition, as_of)
    return ranked, len(impacts)


def _price_games(db, year, model, latest, previous, prior_label, as_of, resolved_ids):
    from cbb.game_excitement import basketball_bev, checkpoint_prior, final_value
    from cfb.excitement import matchup_quality

    checkpoints = [c for c in model["rankings"] if c["cutoff_utc"] <= latest["cutoff_utc"]]
    cutoffs = [datetime.fromisoformat(c["cutoff_utc"]) for c in checkpoints]
    standings = [{r["team_id"]: r for r in c["rows"]} for c in checkpoints]
    preseason = cutoffs[0].astimezone(EASTERN).date()
    db.execute("""CREATE TABLE IF NOT EXISTS retained_projections(
        game_id INTEGER NOT NULL REFERENCES games(game_id), observed_checkpoint TEXT NOT NULL,
        home_handicap INTEGER NOT NULL, PRIMARY KEY(game_id,observed_checkpoint)) WITHOUT ROWID""")
    db.execute("""CREATE TABLE IF NOT EXISTS forecast_quality(
        game_id INTEGER PRIMARY KEY REFERENCES games(game_id), quality REAL NOT NULL)""")
    # Imported BEVs retain the ranks or baseline quality used at issuance.
    qualities = {}
    cancelled = cancelled_game_ids(db)
    postponed = postponed_game_ids(db)
    for kind in ("bev", "baselines"):
        path = f"/cbb/seasons/{year}/excitement/{kind}-v1.csv"
        blob = db.execute("SELECT data_zlib FROM provenance_blobs WHERE path=?", (path,)).fetchone()
        if blob:
            for r in csv.DictReader(io.StringIO(zlib.decompress(blob[0]).decode())):
                qualities[r["game"]] = (float(r["quality"]) if kind == "baselines"
                                         else matchup_quality(int(r["home_rank"]), int(r["away_rank"])))
    for g in db.execute("""
        SELECT g.*,h.provider_id AS h,a.provider_id AS a,q.quality,
               (h.canonical_name='TBD' OR a.canonical_name='TBD') AS unresolved FROM games g
        JOIN schools h ON h.school_id=g.home_school_id JOIN schools a ON a.school_id=g.away_school_id
        LEFT JOIN forecast_quality q USING(game_id) WHERE year=? ORDER BY game_id
    """, (year,)):
        if g["game_id"] in cancelled or g["game_id"] in postponed:
            continue
        tip = datetime.fromisoformat(expand_start(g["start_utc"]))
        week = (replay._previous_monday(tip).date() - preseason).days // 7
        gid, pid, line = g["game_id"], g["provider_game_id"], g["home_handicap"]
        future = g["home_score"] is None and latest_start(tip, g["date_only"]) > as_of
        unresolved = future and g["unresolved"] and not g["pick_path"]
        if unresolved or pid in resolved_ids:
            # Keep the earlier placeholder estimate under its original checkpoint.
            if line is not None:
                db.execute("INSERT OR IGNORE INTO retained_projections VALUES (?,?,?)", (gid, prior_label, line))
            db.execute("UPDATE games SET home_handicap=NULL, bev=NULL, bev_basis='' WHERE game_id=?", (gid,))
            line = None
        if unresolved:
            continue
        preview = future and (week > previous["sort_order"] or pid in resolved_ids) and not g["pick_path"]
        # Weekly forecast origins are permanent even when a daily fit prices a future game.
        if week != g["week"]:
            db.execute("UPDATE games SET week=? WHERE game_id=?", (week, gid))
        if not preview and g["bev"] is not None and (g["home_score"] is None or g["aev"] is not None) and line is not None:
            continue
        index = bisect_left(cutoffs, tip) - 1
        if index < 0:
            continue
        cp, rows = checkpoints[index], standings[index]
        home = None if g["home_division"] == "non-d1" else rows.get(g["h"])
        away = None if g["away_division"] == "non-d1" else rows.get(g["a"])
        if home is None and away is None:
            continue
        prior = None
        if home and away:
            site = 0 if g["neutral_site"] else cp["home_advantages"][g["h"]]
            margin = cors_v1.rounded(home["cors"] - away["cors"] + site)
            quality = matchup_quality(home["rank"], away["rank"])
        else:
            prior = checkpoint_prior(rows, g["h"] if home else None, g["a"] if away else None, g["neutral_site"], cp)
            quality = prior.quality
            site = 0 if g["neutral_site"] else cp["home_advantages"].get(g["h"], 3.6)
            margin = cors_v1.rounded((home or {}).get("cors", cp["non_d1_rating"])
                                     - (away or {}).get("cors", cp["non_d1_rating"]) + site)
        current = -_scaled(margin, 100)
        if preview or (line is None and (future or prior is None)):
            if line is not None and line != current:
                db.execute("INSERT OR IGNORE INTO retained_projections VALUES (?,?,?)", (gid, prior_label, line))
            line = current
        bev, basis = g["bev"], g["bev_basis"]
        if bev is None or preview:
            bev = (_scaled(prior.bev, 10) if prior else
                   _scaled(basketball_bev(home["rank"], away["rank"], -line / 100, pid, cp["cutoff_utc"]), 10))
            basis = "b" if prior else ""
            db.execute("INSERT OR REPLACE INTO forecast_quality VALUES (?,?)", (gid, quality))
        else:
            quality = g["quality"] if g["quality"] is not None else qualities.get(pid, quality)
        db.execute("UPDATE games SET home_handicap=?,bev=?,bev_basis=? WHERE game_id=?", (line, bev, basis, gid))
        if g["home_score"] is not None and g["aev"] is None:
            value, _ = final_value((g["home_score"], g["away_score"]), quality, -line/100 if line is not None else None,
                                   identity=pid)
            db.execute("UPDATE games SET aev=?,aev_tier='final',aev_evidence='s',aev_estimated=1 WHERE game_id=?",
                       (_scaled(value, 10000), gid))


def _freeze_edition(db, year, cp, prepared):
    from .render import edition_body
    from html import escape
    from hashlib import sha256

    cutoff = datetime.fromisoformat(cp["cutoff_utc"])
    slug = cutoff.strftime("%Y-%m-%dT%H%M%SZ")
    title = f"{year - 1}–{year % 100:02d} men's basketball · Week {cp['week']}"
    ranks = [dict(rank=r["rank"], team=r["school"], record=f"{r['wins']}–{r['losses']}", rating=f"{r['cors']:.2f}")
             for r in cp["rows"]]
    forecasts = []
    cancelled = cancelled_game_ids(db)
    postponed = postponed_game_ids(db)
    for r in db.execute("""
        SELECT g.*,h.canonical_name AS home,a.canonical_name AS away FROM games g
        JOIN schools h ON h.school_id=g.home_school_id JOIN schools a ON a.school_id=g.away_school_id
        WHERE g.year=? AND week=? AND home_handicap IS NOT NULL ORDER BY start_utc,game_id
    """, (year, cp["week"])):
        if r["game_id"] in postponed:
            continue
        margin = -r["home_handicap"]/100
        tip = datetime.fromisoformat(expand_start(r["start_utc"])).astimezone(EASTERN)
        forecasts.append(dict(tipoff=tip.strftime("%b %d" if r["date_only"] else "%b %d, %I:%M %p ET"),
                              away=r["away"], home=r["home"], pick=r["home"] if margin > 0 else r["away"] if margin < 0 else "Pick’em",
                              margin=f"{abs(margin):.2f}", bev=f"{r['bev']/10:.1f}" if r["bev"] is not None else "—"))
        if r["game_id"] in cancelled:
            forecasts[-1]["status"] = "cancelled"
    info = dict(sport_name="Men’s college basketball", cutoff_utc=cp["cutoff_utc"], prepared_at=prepared.isoformat())
    body = edition_body(info, ranks, forecasts)
    raw = (f'<!doctype html><html lang="en"><meta charset="utf-8"><title>{escape(title)}</title>'
           f'<link rel="stylesheet" href="/cfb/assets/record-book.css"><main>{body}</main></html>\n').encode()
    db.execute("INSERT INTO editions VALUES (?,?,?,?,?,?,?,?,?)", (
        slug, year, cp["cutoff_utc"], prepared.isoformat(), title, sha256(raw).hexdigest(),
        zlib.compress(json.dumps(ranks).encode()), zlib.compress(json.dumps(forecasts).encode()), zlib.compress(raw)))
