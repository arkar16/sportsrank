"""Fluke or For Real: a season's CORS rating against the program's long-run level, and the luck in its record."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from math import ceil
import sqlite3
from urllib.parse import urlencode

from .cliche_index import cached

# The share of last season that enters the baseline each year. CORS itself keeps these slow averages of past ratings.
BASELINE_WEIGHT = {"cfb": 0.28, "cbb": 0.22}
MIN_HISTORY = 3
CLOSE_MARGIN = {"cfb": 7, "cbb": 5}
# About one standard deviation of the gap between a season and its baseline.
BIG_GAP = {"cfb": 7.5, "cbb": 4.5}
# Close wins above an even split that make a record lucky.
BIG_LUCK = 1.5

QUADRANTS = {
    (False, True): "Breakouts",
    (True, True): "Powerhouses",
    (True, False): "Paper Dynasties",
    (False, False): "Rebuilding",
}
VERDICTS = {
    "real": "For real", "fluke": "Fluke alert", "slide": "Real slide",
    "unlucky": "Unlucky", "lucky": "Lucky record", "steady": "True to form",
}


@dataclass(frozen=True)
class Team:
    program_id: int
    slug: str
    name: str
    mark: str | None
    conference: str
    rank: int
    rating: float
    record: str
    baseline: float
    history: int
    games: int
    wins: float
    expected: float
    close_wins: int
    close_losses: int
    big_gap: float

    @property
    def gap(self) -> float:
        return self.rating - self.baseline

    @property
    def luck(self) -> float:
        """Wins above the pregame CORS win chances."""
        return self.wins - self.expected

    @property
    def close_luck(self) -> float:
        """Close wins above an even split."""
        return (self.close_wins - self.close_losses) / 2

    @property
    def verdict(self) -> str:
        if self.gap >= self.big_gap:
            return "fluke" if self.close_luck >= BIG_LUCK else "real"
        if self.close_luck <= -BIG_LUCK:
            return "unlucky"
        if self.gap <= -self.big_gap:
            return "slide"
        return "lucky" if self.close_luck >= BIG_LUCK else "steady"


@dataclass(frozen=True)
class Board:
    sport: str
    year: int
    label: str
    is_final: bool
    baseline_line: float  # The top quarter of programs start here.
    rating_line: float
    teams: tuple[Team, ...]

    def quadrant(self, team: Team) -> str:
        return QUADRANTS[team.baseline >= self.baseline_line, team.rating >= self.rating_line]

    def breakouts(self) -> list[Team]:
        return sorted((t for t in self.teams if self.quadrant(t) == "Breakouts" and t.gap > 0), key=lambda t: (-t.gap, t.name))

    def paper_dynasties(self) -> list[Team]:
        return sorted((t for t in self.teams if self.quadrant(t) == "Paper Dynasties" and t.gap < 0), key=lambda t: (t.gap, t.name))

    def by_luck(self) -> list[Team]:
        return sorted((t for t in self.teams if t.games), key=lambda t: (-t.luck, t.name))


def has_history(con: sqlite3.Connection) -> bool:
    tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    return {"season_records_summary", "eval_game_facts"} <= tables


def _baselines(con: sqlite3.Connection, sport: str) -> dict[tuple[int, int], tuple[float, int]]:
    """(program, year) -> long-run level from earlier seasons only, and how many of them there were."""
    weight, slow, seen, found = BASELINE_WEIGHT[sport], {}, defaultdict(int), {}
    for pid, year, rating, previous in con.execute(
        "SELECT r.program_id,r.year,r.closing_cors,r.prev_cors FROM season_records_summary r JOIN sports USING(sport_id) "
        "WHERE slug=? ORDER BY r.year", (sport,),
    ):
        if seen[pid] >= MIN_HISTORY:
            found[pid, year] = slow[pid], seen[pid]
        elif previous is not None:
            found[pid, year] = previous, seen[pid]
        slow[pid] = rating if pid not in slow else (1 - weight) * slow[pid] + weight * rating
        seen[pid] += 1
    return found


def _carryover(con: sqlite3.Connection, sport: str) -> tuple[float, int] | None:
    """How much of the gap to its baseline a team kept the next season, over every finished pair of seasons."""
    baselines = cached(con, "baselines", _baselines, sport)
    ratings = {
        (pid, year): rating for pid, year, rating in con.execute(
            "SELECT r.program_id,r.year,r.closing_cors FROM season_records_summary r JOIN sports USING(sport_id) "
            "WHERE slug=? AND r.is_final=1", (sport,))
    }
    shared = square = 0.0
    count = 0
    for (pid, year), rating in ratings.items():
        after = ratings.get((pid, year + 1))
        baseline, history = baselines.get((pid, year), (None, 0))
        if after is None or baseline is None or history < MIN_HISTORY:
            continue
        gap = rating - baseline
        shared += gap * (after - baseline)
        square += gap * gap
        count += 1
    return (shared / square, count) if count >= 100 and square else None


def carryover(con: sqlite3.Connection, sport: str) -> tuple[float, int] | None:
    return cached(con, "carryover", _carryover, sport)


def _results(con: sqlite3.Connection, sport: str, year: int) -> dict[int, list]:
    """program -> [games, wins, expected wins, close wins, close losses] over finished games with a CORS line."""
    table = defaultdict(lambda: [0, 0.0, 0.0, 0, 0])
    for home, away, margin, home_favored, chance in con.execute(
        "SELECT g.home_program_id,g.away_program_id,g.home_score-g.away_score,f.home_favored,f.pred_win_prob "
        "FROM eval_game_facts f JOIN sports USING(sport_id) JOIN games g USING(game_id) WHERE slug=? AND f.year=? "
        "AND g.home_score IS NOT NULL AND g.away_score IS NOT NULL", (sport, year),
    ):
        home_chance = 0.5 if home_favored is None else chance if home_favored else 1 - chance
        for pid, own_margin, own_chance in ((home, margin, home_chance), (away, -margin, 1 - home_chance)):
            if pid is None:
                continue
            row = table[pid]
            row[0] += 1
            row[1] += 1 if own_margin > 0 else 0 if own_margin < 0 else 0.5
            row[2] += own_chance
            if 0 < abs(own_margin) <= CLOSE_MARGIN[sport]:
                row[3 if own_margin > 0 else 4] += 1
    return table


def _season_board(con: sqlite3.Connection, sport: str, year: int) -> Board | None:
    baselines = cached(con, "baselines", _baselines, sport)
    results = _results(con, sport, year)
    teams, label, is_final = [], "", False
    for row in con.execute(
        "SELECT r.program_id,p.slug,p.canonical_name,p.mark_path,r.conference,r.closing_rank,r.closing_cors,r.record_text,"
        "s.label,s.is_final FROM season_records_summary r JOIN sports sp USING(sport_id) JOIN programs p USING(program_id) "
        "JOIN seasons s ON s.sport_id=r.sport_id AND s.year=r.year WHERE sp.slug=? AND r.year=? ORDER BY r.closing_rank",
        (sport, year),
    ):
        *facts, label, final = row
        is_final = bool(final)
        if (facts[0], year) in baselines:
            teams.append(Team(*facts, *baselines[facts[0], year], *results.get(facts[0], (0, 0.0, 0.0, 0, 0)), BIG_GAP[sport]))
    if not teams:
        return None
    quarter = ceil(len(teams) / 4) - 1
    return Board(sport, year, label, is_final, sorted((t.baseline for t in teams), reverse=True)[quarter],
                 sorted((t.rating for t in teams), reverse=True)[quarter], tuple(teams))


def season_board(con: sqlite3.Connection, sport: str, year: int) -> Board | None:
    """Every ranked team with an earlier season to compare against, or None when there is no such season."""
    if sport not in BASELINE_WEIGHT or not has_history(con):
        return None
    return cached(con, "fluke", _season_board, sport, year)


def signed(value: float) -> str:
    return "0.0" if round(value, 1) == 0 else f"{value:+.1f}".replace("-", "−")


def explain(team: Team, sport: str) -> str:
    """One plain-text sentence or two behind the verdict."""
    side = "above" if team.gap >= 0 else "below"
    usual = "its long-run level" if team.history >= MIN_HISTORY else "last season"
    text = f"{abs(team.gap):.1f} points {side} {usual}"
    if team.games:
        text += f", {abs(team.luck):.1f} wins {'more' if team.luck >= 0 else 'fewer'} than its pregame lines expected"
    if team.close_wins or team.close_losses:
        text += f", {team.close_wins}–{team.close_losses} in games decided by {CLOSE_MARGIN[sport]} or fewer"
    return text + "."


def fluke_href(sport: str, year: int, slug: str = "") -> str:
    return f"/{sport}/fluke-or-real?" + urlencode({"season": year, **({"team": slug} if slug else {})})


def fluke_file_panel(con: sqlite3.Connection, sport_slug: str, program_id: int, year: int) -> dict | None:
    """The File's panel for one team season. Every value is plain text, so the caller escapes it."""
    board = season_board(con, sport_slug, year)
    team = next((t for t in board.teams if t.program_id == program_id), None) if board else None
    if team is None:
        return None
    verdict = VERDICTS[team.verdict]
    headline = f"{signed(team.gap)} vs. baseline"
    return {
        "key": "fluke-or-real", "category": "Fluke or For Real", "label": f"{team.name} {board.label}",
        "headline": headline, "verdict": f"{verdict}: {explain(team, sport_slug)}",
        "href": fluke_href(sport_slug, year, team.slug), "accent": "rise" if team.gap >= 0 else "fall",
        "card_text": f"{board.label} {team.name}: {verdict}. CORS {signed(team.rating)}, {headline}.",
    }
