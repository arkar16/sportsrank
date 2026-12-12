"""Frozen v1.1.0 reconstruction panel. No network, live season or write path."""
from collections import Counter
from contextlib import closing
from datetime import datetime
import hashlib
from pathlib import Path

import numpy as np
import pandas as pd

from cbb.cors_v1 import _available
from cbb.replay import _iso_utc, _previous_monday
from cbb.source import latest_start
from cfb.win_probability import win_probability
from scripts.evaluate_full_excitement_coverage import archive, basketball_ledger
from web.archive import expand_start

# Match the archived side of the November scorecard, even after a live refresh.
ARCHIVES = {
    "cfb": "dc6debf26bb7bef73ad7ac915a35b4134e233c84754a1070088e0ff7336b2db1",
    "cbb": "9b3e435edb833db512a98d7294ef98969326ae5761281562e7d34688c730c57d",
}
SPORT = {"cfb": "football", "cbb": "basketball"}
SD = {"cfb": 15., "cbb": 11.}
LAST = {"cfb": 2025, "cbb": 2026}
FIRST, VALIDATION = 2008, 2017


def chances(margins, sport):
    return np.array([win_probability(m, sport=SPORT[sport]) for m in margins])


def basketball_release(week, cutoff, start, date_only):
    """Week of the first Monday strictly after the last possible tip plus six hours."""
    tip = datetime.fromisoformat(expand_start(start))
    if _iso_utc(_previous_monday(tip)) != cutoff:
        raise ValueError(f"Forecast cutoff disagrees with tip {tip}")
    ready = datetime.fromisoformat(_available(latest_start(tip, date_only)))
    return week + (ready.date() - datetime.fromisoformat(cutoff).date()).days // 7


def prior_counts(frame):
    counts = Counter()
    result = []
    pending = iter(sorted(zip(frame.year, frame.release, frame.home, frame.away, strict=True)))
    event = next(pending, None)
    for g in frame.itertuples():
        while event and event[:2] <= (g.year, g.week):
            year, _, h, a = event
            counts[year, h] += 1
            counts[year, a] += 1
            event = next(pending, None)
        result.append(min(counts[g.year, g.home], counts[g.year, g.away]))
    return np.asarray(result)


# Football W1 uses PRESEASON when there was no W0. Basketball's Wk checkpoint
# is the Monday before games in week k. Never fall through to FINAL.
_QUERY = """
SELECT g.game_id, g.provider_game_id, g.year, g.week, g.home_school_id home, g.away_school_id away,
       g.home_score, g.away_score, g.home_handicap, g.neutral_site neutral, g.start_utc,
       g.date_only, g.home_division, g.away_division, g.conference_game, g.postseason,
       c.cutoff_utc, c.model_version, h.rating hr, a.rating ar, hc.name home_conf, ac.name away_conf
FROM games g
LEFT JOIN checkpoints c ON c.year=g.year AND c.code!='FINAL' AND c.sort_order=CASE
  WHEN :sport='cbb' THEN g.week
  WHEN g.week=1 AND NOT EXISTS (SELECT 1 FROM checkpoints w WHERE w.year=g.year AND w.code='W0')
  THEN -1 ELSE g.week-1 END
LEFT JOIN rankings h ON h.checkpoint_id=c.checkpoint_id AND h.school_id=g.home_school_id
LEFT JOIN rankings a ON a.checkpoint_id=c.checkpoint_id AND a.school_id=g.away_school_id
LEFT JOIN conferences hc ON hc.conf_id=h.conf_id
LEFT JOIN conferences ac ON ac.conf_id=a.conf_id
WHERE g.year BETWEEN :first AND :last ORDER BY g.year,g.week,g.game_id
"""


def _tier_pairs(db, games, sport):
    if sport == "cfb":
        return (games.home_division == "fbs") & (games.away_division == "fbs")
    paired = games.hr.notna() & games.ar.notna()
    # Some supplemental games are mapped to a D-I namesake. Use the pregame
    # ledger's two provider IDs to distinguish a missing line from a tier game.
    suspect = games[paired & games.home_handicap.isna()]
    for year, group in suspect.groupby("year"):
        ledger = basketball_ledger(db, int(year), "baselines")
        roster = {row[0] for row in db.execute("""
            SELECT provider_id FROM rankings JOIN schools USING(school_id)
            JOIN checkpoints USING(checkpoint_id) WHERE year=? AND code='W0'
        """, (int(year),))}
        for g in group.itertuples():
            pre = ledger[g.provider_game_id]
            paired.loc[g.Index] = int(pre["home_id"]) in roster and int(pre["away_id"]) in roster
    return paired


def _cohort(db, sport):
    version = "v1.1.0" if sport == "cfb" else "CORS v1.1.0"
    meta = dict(db.execute("SELECT key,value FROM meta"))
    seasons = list(db.execute("SELECT year FROM seasons WHERE year BETWEEN ? AND ? "
                              "AND is_final=1 AND model_version=? ORDER BY year",
                              (FIRST, LAST[sport], version)))
    if (meta["model_version"] != version or meta["sport_slug"] != sport
            or [row[0] for row in seasons] != list(range(FIRST, LAST[sport] + 1))):
        raise ValueError("Unexpected model, sport or incomplete study period")
    raw = pd.read_sql_query(_QUERY, db, params=dict(sport=sport, first=FIRST, last=LAST[sport]))
    finished = raw.home_score.notna() & raw.away_score.notna()
    games = raw[finished].copy()
    paired = _tier_pairs(db, games, sport)
    if not paired.equals(games.home_handicap.notna()):
        raise ValueError("Missing or extra in-tier forecast")
    games = games[paired].copy()
    if (games[["game_id", "home", "away", "hr", "ar", "provider_game_id"]].isna().any().any()
            or (games.provider_game_id == "").any() or (games.home == games.away).any()
            or games.game_id.duplicated().any() or games.duplicated(["year", "provider_game_id"]).any()
            or not games.model_version.eq(version).all()):
        raise ValueError("Invalid or unpaired pregame identity")
    # Conflicting IDs at the same tip must never receive double weight. Do not
    # pick one based on its score or change either source record.
    keys = ["year", "week", "home", "away", "start_utc"]
    conflicts = games.duplicated(keys, keep=False)
    if (games.loc[conflicts, "year"] >= VALIDATION).any():
        raise ValueError("Ambiguous validation fixture")
    g = games[~conflicts].reset_index(drop=True)
    if (g.home_score == g.away_score).any() or (g[["home_score", "away_score"]] < 0).any().any():
        raise ValueError("Expected decided finals on this pinned panel")
    coverage = dict(rows=len(raw), unfinished=int((~finished).sum()), other=int((~paired).sum()),
                    conflicts=int(conflicts.sum()), admitted=len(g))
    return g, coverage


def load(data: Path, sport: str):
    path = data / f"{sport}-archive.sqlite3"
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != ARCHIVES[sport]:
            raise ValueError(f"SHA-256 does not match the frozen {sport} archive")
    with closing(archive(path)) as db:
        g, coverage = _cohort(db, sport)
    if sport == "cfb":
        g["release"] = g.week + 1
        known = g.home_conf.ne("") & g.away_conf.ne("") & g.home_conf.notna() & g.away_conf.notna()
        same = g.home_conf.eq(g.away_conf) & ~g.home_conf.str.contains("Independent", na=False)
        g["conference"] = np.where(known, same.astype(int), -1)
    else:
        g["release"] = [basketball_release(r.week, r.cutoff_utc, r.start_utc, r.date_only)
                        for r in g.itertuples()]
        g["conference"] = g.conference_game.fillna(-1).astype(int)
    if (g.release <= g.week).any():
        raise ValueError("Same-slate result exposure")
    g["prior"] = prior_counts(g)
    g["margin"] = -g.home_handicap / 100
    g["gap"] = (g.hr - g.ar) / 100
    if (abs(g.margin - g.gap)[g.neutral == 1] > .010001).any():
        raise ValueError("Neutral forecast disagrees with pregame rating gap")
    g["actual"] = g.home_score - g.away_score
    g["win"] = (g.actual > 0).astype(int)
    g["p"] = chances(g.margin, sport)
    return g, coverage
