"""Fluke or For Real: a season's CORS rating against the program's long-run level, and the luck in its record."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from math import ceil
import sqlite3
from urllib.parse import urlencode

from . import cliche_index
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


def _baseline_step(
    slow: float | None, seen: int, rating: float, previous: float | None, weight: float,
) -> tuple[tuple[float, int] | None, float, int]:
    """One season of a program's slow-average baseline: returns (baseline_for_year, next_slow, next_seen)."""
    baseline = (slow, seen) if seen >= MIN_HISTORY else ((previous, seen) if previous is not None else None)
    next_slow = rating if slow is None else (1 - weight) * slow + weight * rating
    return baseline, next_slow, seen + 1


def _baselines(con: sqlite3.Connection, sport: str) -> dict[tuple[int, int], tuple[float, int]]:
    """(program, year) -> long-run level from earlier seasons only, and how many of them there were."""
    weight, slow, seen, found = BASELINE_WEIGHT[sport], {}, defaultdict(int), {}
    for pid, year, rating, previous in con.execute(
        "SELECT r.program_id,r.year,r.closing_cors,r.prev_cors FROM season_records_summary r JOIN sports USING(sport_id) "
        "WHERE slug=? ORDER BY r.year", (sport,),
    ):
        baseline, slow[pid], seen[pid] = _baseline_step(slow.get(pid), seen[pid], rating, previous, weight)
        if baseline is not None:
            found[pid, year] = baseline
    return found


def _program_baseline(
    con: sqlite3.Connection, sport: str, sport_id: int, program_id: int, year: int,
) -> tuple[float, int] | None:
    """One program's long-run level before ``year``, sharing ``_baseline_step`` with ``_baselines``."""
    weight, slow, seen = BASELINE_WEIGHT[sport], None, 0
    for yr, rating, previous in con.execute(
        "SELECT year,closing_cors,prev_cors FROM season_records_summary "
        "WHERE sport_id=? AND program_id=? AND year<=? ORDER BY year",
        (sport_id, program_id, year),
    ):
        baseline, slow, seen = _baseline_step(slow, seen, rating, previous, weight)
        if yr == year:
            return baseline
    return None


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


def _home_chance(home_favored: int | None, chance: float) -> float:
    return 0.5 if home_favored is None else chance if home_favored else 1 - chance


def _tally_game(stats: list, own_margin: int, own_chance: float, close_margin: int) -> None:
    stats[0] += 1
    stats[1] += 1 if own_margin > 0 else 0 if own_margin < 0 else 0.5
    stats[2] += own_chance
    if 0 < abs(own_margin) <= close_margin:
        stats[3 if own_margin > 0 else 4] += 1


def _results(con: sqlite3.Connection, sport: str, year: int) -> dict[int, list]:
    """program -> [games, wins, expected wins, close wins, close losses] over finished games with a CORS line."""
    table = defaultdict(lambda: [0, 0.0, 0.0, 0, 0])
    close_margin = CLOSE_MARGIN[sport]
    for home, away, margin, home_favored, chance in con.execute(
        "SELECT g.home_program_id,g.away_program_id,g.home_score-g.away_score,f.home_favored,f.pred_win_prob "
        "FROM eval_game_facts f JOIN sports USING(sport_id) JOIN games g USING(game_id) WHERE slug=? AND f.year=? "
        "AND g.home_score IS NOT NULL AND g.away_score IS NOT NULL", (sport, year),
    ):
        home_chance = _home_chance(home_favored, chance)
        for pid, own_margin, own_chance in ((home, margin, home_chance), (away, -margin, 1 - home_chance)):
            if pid is not None:
                _tally_game(table[pid], own_margin, own_chance, close_margin)
    return table


def _program_results(
    con: sqlite3.Connection, sport: str, sport_id: int, season_id: int, program_id: int, year: int,
) -> list:
    """One program's [games, wins, expected wins, close wins, close losses], matching ``_results``."""
    stats = [0, 0.0, 0.0, 0, 0]
    close_margin = CLOSE_MARGIN[sport]
    for _, is_home, margin, home_favored, chance in con.execute(
        "SELECT g.game_id,1,g.home_score-g.away_score,f.home_favored,f.pred_win_prob "
        "FROM games g JOIN eval_game_facts f USING(game_id) "
        "WHERE g.season_id=? AND g.home_program_id=? AND f.sport_id=? AND f.year=? "
        "AND g.home_score IS NOT NULL AND g.away_score IS NOT NULL "
        "UNION ALL "
        "SELECT g.game_id,0,g.away_score-g.home_score,f.home_favored,f.pred_win_prob "
        "FROM games g JOIN eval_game_facts f USING(game_id) "
        "WHERE g.season_id=? AND g.away_program_id=? AND f.sport_id=? AND f.year=? "
        "AND g.home_score IS NOT NULL AND g.away_score IS NOT NULL "
        "ORDER BY 1,2 DESC",
        (season_id, program_id, sport_id, year, season_id, program_id, sport_id, year),
    ):
        home_chance = _home_chance(home_favored, chance)
        _tally_game(stats, margin, home_chance if is_home else 1 - home_chance, close_margin)
    return stats


def _build_team(facts, baseline: tuple[float, int], stats, sport: str) -> Team:
    return Team(*facts, *baseline, *stats, BIG_GAP[sport])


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
            teams.append(_build_team(facts, baselines[facts[0], year], results.get(facts[0], (0, 0.0, 0.0, 0, 0)), sport))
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


def _cached_lookup(release: tuple, name: str, *args) -> tuple[bool, object]:
    """Return (True, value) when ``cliche_index`` already holds a completed cached value for this release."""
    key = (release, name, args)
    with cliche_index._LOCK:
        entry = cliche_index._CACHE.get(key)
        if entry is None:
            return False, None
        cliche_index._CACHE.move_to_end(key)
    value = entry[1]
    return (False, None) if value is cliche_index._PENDING else (True, value)


def _season_team(con: sqlite3.Connection, sport: str, program_id: int, year: int) -> tuple[Team, str] | None:
    """One team's row and season label, reusing a cached full board or baselines when already present."""
    if sport not in BASELINE_WEIGHT or not has_history(con):
        return None
    release = cliche_index.release_key(con)
    hit, board = _cached_lookup(release, "fluke", sport, year)
    if hit:
        team = next((t for t in board.teams if t.program_id == program_id), None) if board else None
        return None if team is None else (team, board.label)

    row = con.execute(
        "SELECT r.program_id,p.slug,p.canonical_name,p.mark_path,r.conference,r.closing_rank,r.closing_cors,r.record_text,"
        "s.label,s.sport_id,s.season_id FROM season_records_summary r JOIN sports sp USING(sport_id) "
        "JOIN programs p USING(program_id) JOIN seasons s ON s.sport_id=r.sport_id AND s.year=r.year "
        "WHERE sp.slug=? AND r.program_id=? AND r.year=?",
        (sport, program_id, year),
    ).fetchone()
    if row is None:
        return None
    *facts, label, sport_id, season_id = row

    b_hit, baselines = _cached_lookup(release, "baselines", sport)
    baseline = baselines.get((program_id, year)) if b_hit else _program_baseline(con, sport, sport_id, program_id, year)
    if baseline is None:
        return None
    stats = _program_results(con, sport, sport_id, season_id, program_id, year)
    return _build_team(facts, baseline, stats, sport), label


def fluke_file_panel(con: sqlite3.Connection, sport_slug: str, program_id: int, year: int) -> dict | None:
    """The File's panel for one team season. Every value is plain text, so the caller escapes it."""
    found = _season_team(con, sport_slug, program_id, year)
    if found is None:
        return None
    team, label = found
    verdict = VERDICTS[team.verdict]
    headline = f"{signed(team.gap)} vs. baseline"
    return {
        "key": "fluke-or-real", "category": "Fluke or For Real", "label": f"{team.name} {label}",
        "headline": headline, "verdict": f"{verdict}: {explain(team, sport_slug)}",
        "href": fluke_href(sport_slug, year, team.slug), "accent": "rise" if team.gap >= 0 else "fall",
        "card_text": f"{label} {team.name}: {verdict}. CORS {signed(team.rating)}, {headline}.",
    }
