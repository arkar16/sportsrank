"""Read-only grading references. Never supplied to a forecast fit."""
import json
import zlib

import numpy as np

from . import panel


def credit(db, year, team, opponent, win):
    rows = db.execute("""
        SELECT CASE WHEN h.canonical_name=:team THEN g.home_cors_delta ELSE g.away_cors_delta END
        FROM games g JOIN schools h ON h.school_id=g.home_school_id
        JOIN schools a ON a.school_id=g.away_school_id
        WHERE g.year=:year AND g.home_score != g.away_score
        AND ((h.canonical_name=:team AND a.canonical_name=:opponent AND (g.home_score>g.away_score)=:win)
          OR (a.canonical_name=:team AND h.canonical_name=:opponent AND (g.away_score>g.home_score)=:win))
    """, dict(year=year, team=team, opponent=opponent, win=win)).fetchall()
    if len(rows) != 1 or rows[0][0] is None:
        raise ValueError("Missing or ambiguous game credit")
    return rows[0][0] / 10000


def check_credits(db, sport):
    """ADR-0031/0032 witnesses. The 2026 football example is outside all fits and scoring."""
    if sport == "cfb":
        cases = [(2026, "NC State", True, {"Louisville": 1.2176, "Richmond": .9247})]
    else:
        cases = [(2024, "Arizona", True, {"Duke": 1.2194, "Morgan State": 1.1309}),
                 (2023, "Norfolk State", False, {"Coppin State": -.9293, "Houston": -.6884})]
    for year, team, win, expected in cases:
        for opponent, value in expected.items():
            if credit(db, year, team, opponent, win) != value:
                raise ValueError(f"Archived credit changed for {team} against {opponent}")


def market_lines(db, games):
    """Join even missing quotes. Archived IDs may be synthetic, so verify oriented fixtures."""
    schools = dict(db.execute("SELECT school_id,canonical_name FROM schools"))
    by_key = {}
    for year, blob in db.execute("SELECT year,report_json_zlib FROM performance_seasons "
                                 "WHERE year BETWEEN ? AND ?", (panel.VALIDATION, panel.LAST["cfb"])):
        for game in json.loads(zlib.decompress(blob))["games"]:
            key = year, game["week"], game["home"], game["away"], game["neutral_site"]
            if key in by_key or game["provider"] != ("teamrankings" if year <= 2020 else "Bovada"):
                raise ValueError("Duplicate fixture or unexpected comparison provider")
            by_key[key] = game
    lines = []
    for r in games.itertuples():
        key = r.year, r.week, schools[r.home], schools[r.away], bool(r.neutral)
        record = by_key.pop(key, None)
        if record is None or float(record["actual_home_margin"]) != r.actual:
            raise ValueError("Market fixture or outcome mismatch")
        line = record["market_home_handicap"]
        if line is not None and not np.isfinite(float(line)):
            raise ValueError("Nonfinite market quote")
        lines.append(np.nan if line is None else -float(line))
    if by_key:
        raise ValueError("Unpaired market fixtures")
    return np.array(lines)
