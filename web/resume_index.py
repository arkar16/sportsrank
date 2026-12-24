"""Retrospective strength of record and hypothetical schedules at fixed CORS ratings."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from math import fsum, prod
import sqlite3

from .render import _venue_points, _win_probability
from .render_matchup import venue_adjustment
from .season_snapshot import win_distribution
from .team_sheets import BUBBLE_RANKS, _cbb_counted

_SEASONS = """
    SELECT s.*,p.slug,cp.code,cp.cutoff_utc FROM seasons s JOIN sports p USING(sport_id)
    JOIN checkpoints cp ON cp.season_id=s.season_id AND cp.code=s.latest_checkpoint
    WHERE s.is_ranked=1
"""


def sor_probability(probabilities: list[float], wins: int, ties: int = 0) -> float:
    """Chance the reference team matches or beats the observed win credit.

    Each game is Bernoulli. Two historical ties make one win. At a half-win
    threshold interpolate between the two adjacent integer upper tails, so
    exactly the lower total earns half credit. No separate tie rate is fitted.
    """
    threshold = wins + ties // 2
    if not threshold and not ties:
        return 1.0
    odds = win_distribution(probabilities)
    tail = fsum(odds[threshold + 1:])
    credit = odds[threshold] * (0.5 if ties % 2 else 1.0)
    return min(1.0, tail + credit)


def _members(cursor, season):
    rows = cursor.execute("""
        SELECT m.program_id,m.rating,m.rank,m.conference,p.slug,p.canonical_name,p.mark_path,
               s.year,COALESCE(h.points,s.home_advantage) AS advantage
        FROM season_members m JOIN programs p USING(program_id) JOIN seasons s USING(season_id)
        LEFT JOIN home_courts h USING(season_id,program_id)
        WHERE m.season_id=? ORDER BY m.rank,p.slug
    """, (season["season_id"],))
    return {r["program_id"]: r for r in rows}


def _benchmarks(slug, members):
    """Use the same rank order and arithmetic as the basketball team sheets."""
    ratings = [m["rating"] for m in members.values()]
    first, last = BUBBLE_RANKS if slug == "cbb" else (10, 14)
    band = ratings[first - 1:last] or ratings[-5:]
    cutline = sum(band) / len(band)
    seeds = ratings[:4]
    return cutline, sum(seeds) / len(seeds) if slug == "cbb" else 0.0


def _played(cursor, season, owner_id=None):
    """The export and the swap must count the same games, including postseason."""
    sql = """
        SELECT game_id,week,game_date,start_utc,date_only,home_program_id,away_program_id,
               home_score,away_score,neutral_site FROM games
        WHERE season_id=? AND status!='cancelled' AND home_score IS NOT NULL AND away_score IS NOT NULL
    """
    args = [season["season_id"]]
    if owner_id is not None:
        sql += " AND (home_program_id=? OR away_program_id=?)"
        args += [owner_id, owner_id]
    code = season["code"]
    if code == "PRESEASON":
        return
    if season["slug"] == "cfb" and code.startswith("W") and code[1:].isdigit():
        sql += " AND week<=?"
        args.append(int(code[1:]))
    # Entire historical basketball seasons have dates but no tipoff times.
    # FINAL covers those results. Never guess unknown tipoffs for a live cutoff.
    dated_final = season["is_final"] and season["date_only"]
    for game in cursor.execute(sql + " ORDER BY week,game_id", args):
        if game["home_program_id"] == game["away_program_id"]:
            continue
        if season["slug"] == "cbb":
            if game["home_score"] == game["away_score"]:
                continue
            if not dated_final and not _cbb_counted(game, season):
                continue
        yield game


def _season_rows(cursor, season):
    members = _members(cursor, season)
    if not members:
        return
    slug = season["slug"]
    cutline, average = _benchmarks(slug, members)
    slates = defaultdict(list)
    skipped = Counter()
    imperfect = set()
    for g in _played(cursor, season):
        home, away = g["home_program_id"], g["away_program_id"]
        margin = g["home_score"] - g["away_score"]
        for pid, opponent, result in ((home, away, margin), (away, home, -margin)):
            if pid not in members:
                continue
            if result <= 0:
                imperfect.add(pid)  # A loss to an unrated team still breaks a perfect season.
            if opponent not in members:
                skipped[pid] += 1
                continue
            venue = _venue_points(g["neutral_site"], pid == home, members[home]["advantage"])
            slates[pid].append((members[opponent]["rating"], venue, result))

    rows = []
    for pid, games in slates.items():
        member = members[pid]

        def probabilities(rating):
            return [_win_probability(rating - opp + venue, sport_slug=slug) for opp, venue, _ in games]

        wins = sum(result > 0 for _, _, result in games)
        ties = sum(result == 0 for _, _, result in games)
        credit = wins + ties / 2
        sos = fsum(opp for opp, _, _ in games) / len(games)
        own, reference = probabilities(member["rating"]), probabilities(cutline)
        expected, ref_wins, avg_wins = fsum(own), fsum(reference), fsum(probabilities(average))
        sor = sor_probability(reference, wins, ties)
        key = (season["sport_id"], season["year"], pid, season["is_final"])
        record = (*key, member["conference"], member["rank"], len(games), wins, len(games) - wins - ties,
                  ties, skipped[pid], pid not in imperfect, sos, sor)
        comparison = (expected, credit - expected, ref_wins, credit - ref_wins, avg_wins, credit - avg_wins)
        grade = (*key, len(games), ref_wins, prod(reference), expected, prod(own))
        rows.append((sor, record, comparison, grade))

    previous = None
    for place, (sor, record, comparison, grade) in enumerate(sorted(rows), 1):
        if sor != previous:
            rank = place
            previous = sor
        yield (*record, rank, *comparison), grade


def build_resume_index(con: sqlite3.Connection) -> None:
    """Build both tables in a fresh export after season_members is populated."""
    cursor = con.cursor()
    cursor.row_factory = sqlite3.Row
    for season in cursor.execute(_SEASONS).fetchall():
        rows = list(_season_rows(cursor, season))
        con.executemany("""
            INSERT INTO team_resume_seasons (
                sport_id,year,program_id,closed,conference,cors_rank,games,wins,losses,ties,skipped,perfect,
                played_sos,sor_prob,sor_rank,expected_wins,wins_vs_expected,cutline_expected,cutline_wab,
                avg_expected,avg_waa
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (row for row, _ in rows))
        con.executemany("INSERT INTO schedule_grades VALUES (?,?,?,?,?,?,?,?,?)", (grade for _, grade in rows))


@dataclass(frozen=True)
class SwapGame:
    week: int
    date: str
    opponent: sqlite3.Row
    site: str
    venue: float
    substituted: bool
    probability: float


@dataclass(frozen=True)
class ScheduleSwap:
    games: list[SwapGame]
    skipped: int

    @property
    def expected_wins(self) -> float:
        return fsum(game.probability for game in self.games)

    @property
    def distribution(self) -> list[float]:
        return win_distribution([game.probability for game in self.games])


def swap_schedule(con, sport, team, owner) -> ScheduleSwap:
    """Put team on owner's played slate. Inputs are the two matchup_team rows."""
    season = con.execute(_SEASONS + " AND s.season_id=?", (owner["season_id"],)).fetchone()
    if season is None:
        return ScheduleSwap([], 0)
    members = _members(con.cursor(), season)
    games, skipped = [], 0
    for g in _played(con.cursor(), season, owner["program_id"]):
        home = g["home_program_id"] == owner["program_id"]
        opponent_id = g["away_program_id"] if home else g["home_program_id"]
        substituted = opponent_id == team["program_id"]
        opponent = members.get(owner["program_id"] if substituted else opponent_id)
        if opponent is None:
            skipped += 1
            continue
        site = "neutral" if g["neutral_site"] else "home" if home else "away"
        _, venue = venue_adjustment(con, sport, team, opponent, site)
        probability = _win_probability(team["rating"] - opponent["rating"] + venue, sport_slug=sport["slug"])
        games.append(SwapGame(g["week"], g["game_date"][:10], opponent, site, venue, substituted, probability))
    games.sort(key=lambda game: (game.week, game.date))
    return ScheduleSwap(games, skipped)
