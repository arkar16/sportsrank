"""Basketball team sheets: CORS wins above bubble (WAB), Division I records and quadrant records."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import sqlite3

from .render import _cbb_counted, _win_probability

# The bubble team is rated as the mean of CORS Nos. 43 to 47, centred on 45th
# like the reference point of the official NCAA metric.
BUBBLE_RANKS = (43, 47)
# Highest opponent CORS rank in Q1, Q2 and Q3 by site from the team's side; Q4 is everything else.
QUADRANT_CUTS = {"home": (30, 75, 160), "neutral": (50, 100, 200), "away": (75, 135, 240)}


def format_wab(value: float) -> str:
    """Format a signed WAB value, suppressing -0.00/+0.00."""
    text = f"{value:+.2f}"
    return "0.00" if text in ("+0.00", "-0.00") else text


def quadrant(rank: int, site: str) -> int:
    """The quadrant (1 to 4) of a game against an opponent of this CORS rank at this site."""
    return next((q for q, cut in enumerate(QUADRANT_CUTS[site], 1) if rank <= cut), 4)


def bubble_win_probability(bubble: float, opponent: float, venue: float) -> float:
    """Expected win credit against this opponent, with venue signed for the team being evaluated."""
    return _win_probability(bubble - opponent + venue, sport_slug="cbb")


@dataclass(frozen=True)
class Sheet:
    slug: str
    name: str
    conference: str
    rank: int
    rating: float
    wab: float
    wins: int
    losses: int
    quadrants: tuple[tuple[int, int], ...]  # (wins, losses) for Q1 to Q4

    @property
    def record(self) -> str:
        return f"{self.wins}–{self.losses}"


@dataclass(frozen=True)
class TeamSheets:
    year: int
    checkpoint: str
    label: str
    cutoff: str
    bubble: float
    games: int
    teams: dict[str, Sheet]


@lru_cache(maxsize=8)
def team_sheets(con: sqlite3.Connection, year: int) -> TeamSheets | None:
    """Sheets for every team in the season's latest basketball ranking.

    Only completed games between two ranked teams that the ranking has taken in count.
    The bubble team keeps the real team's venue: at home it has that court's
    advantage, on the road it faces the opponent's, and neutral sites have none.
    """
    season = con.execute(
        "SELECT s.season_id,s.latest_checkpoint,s.home_advantage FROM seasons s JOIN sports p USING(sport_id) "
        "WHERE p.slug='cbb' AND s.year=?", (year,),
    ).fetchone()
    if season is None:
        return None
    cp = con.execute(
        "SELECT checkpoint_id,code,label,cutoff_utc FROM checkpoints WHERE season_id=? AND code=?",
        (season["season_id"], season["latest_checkpoint"]),
    ).fetchone()
    if cp is None:
        return None
    rows = con.execute(
        "SELECT r.program_id,p.slug,p.canonical_name,r.rank,r.rating_num,r.conference FROM rankings r "
        "JOIN programs p USING(program_id) WHERE r.checkpoint_id=? ORDER BY r.rank,p.slug", (cp["checkpoint_id"],),
    ).fetchall()
    first, last = BUBBLE_RANKS
    if len(rows) < last:
        return None
    bubble = sum(r["rating_num"] for r in rows[first - 1:last]) / (last - first + 1)
    ranked = {r["program_id"]: r for r in rows}
    default = float(season["home_advantage"])
    courts = dict(con.execute("SELECT program_id,points FROM home_courts WHERE season_id=?", (season["season_id"],)))

    wab = dict.fromkeys(ranked, 0.)
    record = {pid: [0, 0] for pid in ranked}
    quads = {pid: [[0, 0] for _ in range(4)] for pid in ranked}
    games = 0
    for g in con.execute(
        "SELECT home_program_id,away_program_id,home_score,away_score,neutral_site,start_utc,date_only FROM games "
        "WHERE season_id=? AND status!='cancelled' AND home_score IS NOT NULL AND away_score IS NOT NULL",
        (season["season_id"],),
    ):
        home, away = g["home_program_id"], g["away_program_id"]
        if home not in ranked or away not in ranked or home == away or g["home_score"] == g["away_score"]:
            continue
        if not _cbb_counted(g, cp):  # unknown times count only once they are known to be in
            continue
        games += 1
        for team, opp, won in ((home, away, g["home_score"] > g["away_score"]),
                               (away, home, g["away_score"] > g["home_score"])):
            if g["neutral_site"]:
                site, venue = "neutral", 0.
            elif team == home:
                site, venue = "home", courts.get(team, default)
            else:
                site, venue = "away", -courts.get(opp, default)
            p = bubble_win_probability(bubble, ranked[opp]["rating_num"], venue)
            wab[team] += 1 - p if won else -p
            record[team][not won] += 1
            quads[team][quadrant(ranked[opp]["rank"], site) - 1][not won] += 1

    teams = {
        r["slug"]: Sheet(r["slug"], r["canonical_name"], r["conference"], r["rank"], r["rating_num"], wab[pid],
                         *record[pid], tuple(tuple(q) for q in quads[pid]))
        for pid, r in ranked.items()
    }
    return TeamSheets(year, cp["code"], cp["label"], cp["cutoff_utc"], bubble, games, teams)
