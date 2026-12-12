"""Independent checks on the fixed pregame cohorts and probability scale."""
from math import gamma, isclose, pi, sqrt

import numpy as np
from web.render import _win_probability

from . import panel


def integrate_t(margins, sd):
    """Integrate the t(14) density directly, independently of the renderer."""
    nodes, weights = np.polynomial.legendre.leggauss(48)
    half = np.asarray(margins) / (2 * sd * sqrt(12/14))
    density = gamma(7.5) / (sqrt(14 * pi) * gamma(7))
    total = sum(w * (1 + ((x + 1) * half)**2 / 14)**-7.5
                for x, w in zip(nodes, weights, strict=True))
    return .5 + density * half * total


def check_games(db, games, sport):
    """Rederive every validation outcome and line without any checkpoint join."""
    raw = np.asarray(db.execute("""
        SELECT game_id,year,-home_handicap / 100.0,home_score-away_score,home_score>away_score
        FROM games WHERE year BETWEEN ? AND ? AND home_handicap IS NOT NULL
        AND home_score != away_score ORDER BY game_id
    """, (panel.VALIDATION, panel.LAST[sport])).fetchall(), float)
    ordered = games.sort_values("game_id")
    if not np.array_equal(raw, ordered[["game_id", "year", "margin", "actual", "win"]]):
        raise ValueError("Independent line, cohort or outcome differs")
    integrated = integrate_t(raw[:, 2], panel.SD[sport])
    rendered = [_win_probability(m, sport_slug=sport) for m in raw[:, 2]]
    for p in (rendered, ordered.p):
        if not np.allclose(p, integrated, atol=5e-15, rtol=0):
            raise ValueError("Independent probability differs")


def check_november(games, sport):
    """Anchor the archived side of the v1.2 scorecard at its printed precision."""
    first, expected = {
        "cfb": (2017, (6800, 16.0248, 12.7012, 4885, 6800)),
        "cbb": (2021, (32376, 11.4839, 9.0505, 23317, 32352)),
    }[sport]
    g = games[games.year >= first]
    err = g.actual - g.margin
    found = (len(g), round(np.sqrt((err**2).mean()), 4), round(err.abs().mean(), 4),
             (g.margin * g.actual > 0).sum(), (g.margin != 0).sum())
    if found != expected:
        raise ValueError(f"November {sport} scorecard mismatch {found}")


def check_cloud(games, sport, result):
    """Compare diagnostic totals only. A new archive may have a different vintage."""
    g = games[games.year == result["year"]]
    if (result["sport"] != sport or g.empty or len(g) != result["games"]
            or not isclose(((g.p - g.win)**2).mean(), result["brier"], abs_tol=1e-12, rel_tol=0)):
        raise ValueError("Cloud cohort or Brier mismatch")
    groups = g.groupby((g.p * 10).astype(int).clip(upper=9) * 10)
    bands = result["home_probability_bins"]
    if {str(k) for k in groups.groups} != set(bands):
        raise ValueError("Different cloud probability bands")
    for band, part in groups:
        tally = bands[str(band)]
        if (len(part) != tally["games"] or part.win.sum() != tally["home_wins"]
                or not isclose(part.p.sum(), tally["expected_home_wins"], abs_tol=1e-9, rel_tol=0)):
            raise ValueError(f"Cloud probability band {band} differs")
