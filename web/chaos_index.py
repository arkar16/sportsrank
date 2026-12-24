"""Score how far each week's results strayed from the pregame CORS win chances."""

from __future__ import annotations

from collections import defaultdict
from math import log2, sqrt
import sqlite3

SCOPES = ("all", "ranked")
# A ranked favorite was in the CORS top 25 before the game.
RANKED_THROUGH = 25
# A win chance of exactly 1 would make an upset infinitely surprising. This caps one game at about 40 bits.
_NEAR_CERTAIN = 1 - 1e-12

# The favorite's rank going into game g, graded as f. ADR 0020: football Week N already holds week
# N's results, so only a checkpoint numbered below the game's week counts. Basketball issues WN
# before week N's games, so WN applies once its cutoff precedes tipoff (cp.sort_order <= f.week
# and cutoff_utc <= start_utc). FINAL and LIVE sort after every week, so they never qualify.
# Callers must join sports as sp.
FAVORITE_RANK_SQL = """(
    SELECT r.rank FROM rankings r
    WHERE r.program_id = CASE WHEN f.home_favored THEN g.home_program_id ELSE g.away_program_id END
      AND r.checkpoint_id = (
        SELECT cp.checkpoint_id FROM checkpoints cp
        WHERE cp.season_id = g.season_id
          AND ((sp.slug = 'cbb' AND cp.sort_order <= f.week) OR cp.sort_order < f.week)
          AND (cp.cutoff_utc = '' OR g.start_utc = '' OR julianday(cp.cutoff_utc) <= julianday(g.start_utc))
        ORDER BY cp.sort_order DESC LIMIT 1
      )
)"""


def game_surprise(favorite_chance: float, favorite_won: bool) -> tuple[float, float, float]:
    """One game's surprise in bits, with the mean and variance its pregame win chance implied."""
    p = min(favorite_chance, _NEAR_CERTAIN)
    q = 1 - p
    return (
        -log2(p if favorite_won else q),
        -p * log2(p) - q * log2(q),
        p * q * log2(p / q) ** 2,
    )


def chaos_score(surprise: float, expected: float, variance: float) -> float | None:
    """Standard deviations above the expected surprise, or None when the games carried no uncertainty."""
    return (surprise - expected) / sqrt(variance) if variance > 0 else None


def has_chaos(con: sqlite3.Connection) -> bool:
    """Older releases may still be attached while the v17 database rolls out."""
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chaos_weeks'").fetchone() is not None


def build_chaos_index(con: sqlite3.Connection) -> None:
    """Build once in a fresh export, after eval_game_facts. Pick'ems and ties have no favorite to upset."""
    totals = defaultdict(lambda: [0, 0, 0.0, 0.0, 0.0])
    closed = {}
    for sport_id, year, week, chance, won, is_final, rank in con.execute(f"""
        SELECT f.sport_id, f.year, f.week, f.pred_win_prob, f.fav_won, s.is_final, {FAVORITE_RANK_SQL}
        FROM eval_game_facts f JOIN games g USING(game_id) JOIN seasons s USING(season_id) JOIN sports sp USING(sport_id)
        WHERE f.fav_won IS NOT NULL AND f.home_favored IS NOT NULL
        ORDER BY f.game_id
    """):
        closed[sport_id, year] = is_final
        values = (1, 0 if won else 1, *game_surprise(chance, bool(won)))
        for scope in SCOPES if rank is not None and rank <= RANKED_THROUGH else SCOPES[:1]:
            total = totals[sport_id, year, week, scope]
            for i, value in enumerate(values):
                total[i] += value
    con.executemany(
        "INSERT INTO chaos_weeks(sport_id, year, week, scope, games, upsets, surprise, expected, variance, score, closed) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        [(*key, *total, chaos_score(*total[2:]), closed[key[:2]]) for key, total in sorted(totals.items())],
    )
