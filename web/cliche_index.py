"""Cliché Court: test sports sayings against every pregame CORS line in the archive.

Each saying names the team it is about and predicts that team beats or misses its line. A trial compares those
teams with other teams at the same line. Only facts known before kickoff decide which games count.
"""

from __future__ import annotations

from collections import OrderedDict, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime
import hashlib
from itertools import groupby
import json
import logging
from math import floor, sqrt
import os
from pathlib import Path
import sqlite3
import threading
from typing import NamedTuple

from .render import _win_probability

# A favorite big enough to look past this week's opponent.
TRAP_FAVORITE = {"cfb": 10.0, "cbb": 10.0}
TRAP_RANK = 15
# Title games and conference tournaments pair teams by this week's results, so the "next game" must come earlier.
TRAP_LAST_WEEK = {"cfb": 13, "cbb": 15}
RIVALRY_MEETINGS = {"cfb": 80, "cbb": 120}
RARE_MEETINGS = 5
UPSET_LINE = {"cfb": 7.0, "cbb": 6.0}
HALF_SERIES = 10
KRYPTONITE_SINCE, KRYPTONITE_MEETINGS = 2000, 10
_BIN = 3.0
# A saying has to be worth at least this much, and be this unlikely to be chance.
# The 99% level, because a dozen trials at 95% would convict something by luck.
MIN_POINTS, MIN_WIN_RATE, MIN_Z = 0.5, 0.01, 2.58
MIN_GAMES = 100
MIN_CORRELATION = 0.10
_EXAMPLES = 3


class Game(NamedTuple):
    game_id: int
    year: int
    week: int
    start: str
    home: str
    away: str
    home_id: int | None
    away_id: int | None
    home_score: int | None
    away_score: int | None
    line: float | None  # Points the home team was favored by.
    neutral: bool
    postseason: bool


class Facts(NamedTuple):
    """One team's side of a finished game with a line."""

    expected: float
    beat: float  # Points better than the line.
    result: float  # 1 for a win, 0.5 for a tie.
    chance: float
    cell: tuple[int, int]  # Line bucket and site, so that comparisons hold both equal.


class _Chances(dict):
    """Win chance by expected margin. Lines repeat, so each is worked out once."""

    def __init__(self, sport):
        self.sport = sport

    def __missing__(self, margin):
        self[margin] = value = _win_probability(margin, sport_slug=self.sport)
        return value

    def facts(self, game: Game, team: str) -> Facts | None:
        if game.line is None or game.home_score is None or game.away_score is None:
            return None
        home = team == game.home
        expected = game.line if home else -game.line
        margin = game.home_score - game.away_score
        if not home:
            margin = -margin
        return Facts(expected, margin - expected, 1.0 if margin > 0 else 0.0 if margin < 0 else 0.5, self[expected],
                     (floor(expected / _BIN), 0 if game.neutral else 1 if home else -1))


@dataclass
class Trial:
    key: str
    sport: str
    title: str
    claim: str
    sign: int
    unit: str = "points"
    games: int = 0
    win_rate: float | None = None
    expected_rate: float | None = None
    effect: float | None = None
    error: float | None = None
    win_effect: float | None = None
    win_error: float | None = None
    verdict: str | None = None
    examples: list[tuple[int, str]] = field(default_factory=list)


class _Tally:
    """Results by line bucket and site, so that treated and comparison games match on both."""

    def __init__(self):
        self.bins = defaultdict(lambda: [0, 0.0, 0.0, 0.0, 0.0])
        self.won = self.chance = 0.0

    def add(self, facts: Facts) -> None:
        _, beat, result, chance, key = facts
        cell = self.bins[key]
        extra = result - chance
        cell[0] += 1
        cell[1] += beat
        cell[2] += beat * beat
        cell[3] += extra
        cell[4] += extra * extra
        self.won += result
        self.chance += chance

    @property
    def games(self) -> int:
        return sum(cell[0] for cell in self.bins.values())


def _compare(trial: Trial, treated: _Tally, control: _Tally) -> Trial:
    """Mean margin and win-rate gaps between treated games and comparison games at the same line and site."""
    count, points, points_sq, wins, wins_sq, noise, win_noise = 0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0
    for key, (n, beat, beat_sq, extra, extra_sq) in treated.bins.items():
        m, c_beat, c_beat_sq, c_extra, c_extra_sq = control.bins.get(key, (0, 0, 0, 0, 0))
        if m < 2:
            continue
        mean, win_mean = c_beat / m, c_extra / m
        count += n
        points += beat - n * mean
        points_sq += beat_sq - 2 * mean * beat + n * mean * mean
        wins += extra - n * win_mean
        wins_sq += extra_sq - 2 * win_mean * extra + n * win_mean * win_mean
        # The comparison mean is an estimate too.
        noise += n * n * max(0.0, c_beat_sq / m - mean * mean) / m
        win_noise += n * n * max(0.0, c_extra_sq / m - win_mean * win_mean) / m
    trial.games = treated.games
    if trial.games:
        trial.win_rate, trial.expected_rate = treated.won / trial.games, treated.chance / trial.games
    if count < 2:
        return trial
    trial.effect, trial.win_effect = points / count, wins / count
    trial.error = sqrt(max(0.0, points_sq - count * trial.effect ** 2) + noise) / count
    trial.win_error = sqrt(max(0.0, wins_sq - count * trial.win_effect ** 2) + win_noise) / count
    if count >= MIN_GAMES:
        trial.verdict = verdict(trial)
    return trial


def verdict(trial: Trial) -> str:
    """True needs both the margin and the win rate to back the saying, Mixed needs one, and Myth has neither."""
    def holds(effect, error, floor_):
        return effect * trial.sign >= max(floor_, MIN_Z * error)

    backed = holds(trial.effect, trial.error, MIN_POINTS) + holds(trial.win_effect, trial.win_error, MIN_WIN_RATE)
    return ("Myth", "Mixed", "True")[backed]


def _instant(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(value) if value else None
    except ValueError:
        return None


class PreweekRanks:
    """The top teams at the newest checkpoint that existed before a game.

    ADR 0020: football Week N already holds week N's results, so only an earlier checkpoint counts. Basketball
    issues WN before week N's games, so WN counts once its cutoff has passed.
    """

    def __init__(self, con: sqlite3.Connection, sport_id: int, sport: str, through: int = TRAP_RANK):
        self.weekly = sport == "cbb"
        self.seasons = defaultdict(list)
        for year, order, cutoff, checkpoint_id in con.execute(
            "SELECT s.year,c.sort_order,c.cutoff_utc,c.checkpoint_id FROM seasons s JOIN checkpoints c USING(season_id) "
            "WHERE s.sport_id=? ORDER BY s.year,c.sort_order DESC", (sport_id,),
        ):
            self.seasons[year].append((order, _instant(cutoff), checkpoint_id))
        self.top = defaultdict(set)
        for checkpoint_id, program_id in con.execute(
            "SELECT r.checkpoint_id,r.program_id FROM seasons s JOIN checkpoints c USING(season_id) "
            "JOIN rankings r USING(checkpoint_id) WHERE s.sport_id=? AND r.rank<=?", (sport_id, through),
        ):
            self.top[checkpoint_id].add(program_id)

    def before(self, game: Game) -> set[int] | None:
        start = None
        for order, cutoff, checkpoint_id in self.seasons.get(game.year, ()):
            if order > game.week or (order == game.week and not self.weekly):
                continue
            if cutoff and game.start:
                start = start or _instant(game.start)
                if start and (cutoff.tzinfo is None) == (start.tzinfo is None) and cutoff > start:
                    continue
            return self.top.get(checkpoint_id, set())
        return None


def read_games(con: sqlite3.Connection, sport_id: int):
    for row in con.execute(
        "SELECT g.game_id,s.year,g.week,g.start_utc,g.home_school,g.away_school,g.home_program_id,g.away_program_id,"
        "g.home_score,g.away_score,-g.home_handicap_num,g.neutral_site,g.postseason "
        "FROM seasons s JOIN games g USING(season_id) WHERE s.sport_id=? "
        "AND g.status NOT IN ('cancelled','canceled','postponed') "
        "ORDER BY s.year,g.week,g.start_utc,g.game_id", (sport_id,),
    ):
        yield Game(*row[:11], bool(row[11]), bool(row[12]))


def _by_team(games) -> dict[str, list[Game]]:
    teams = defaultdict(list)
    for game in games:
        teams[game.home].append(game)
        teams[game.away].append(game)
    return teams


def _scheduled_next(sport: str, game: Game, following: Game | None) -> bool:
    """Whether the next game was on the calendar before this one, and close enough to look ahead to."""
    if following is None or game.postseason or following.postseason or following.neutral:
        return False
    if following.week > TRAP_LAST_WEEK[sport]:
        return False
    if sport == "cfb":
        return following.week == game.week + 1
    first, second = _instant(game.start), _instant(following.start)
    return first is not None and second is not None and 0 < (second - first).days + 1 <= 7


def trap_games(sport: str, games, ranks: PreweekRanks):
    """Yield (game, favorite, is_trap) for each big favorite with a scheduled next game.

    Everything here is known before this week's kickoff: this game's pregame line, the calendar, and the next
    opponent's rank at the checkpoint before this game. The next game's line, score and later ranks are never read,
    because they already contain this week's result.
    """
    for team, schedule in _by_team(games).items():
        if sport == "cbb":
            # Postponed or undated fixtures sort ahead of timed games in a week and would mask the real next opponent.
            schedule = [game for game in schedule if _instant(game.start) is not None]
        for game, following in zip(schedule, schedule[1:]):
            if game.line is None or (game.line if team == game.home else -game.line) < TRAP_FAVORITE[sport]:
                continue
            if not _scheduled_next(sport, game, following):
                continue
            top = ranks.before(game)
            if top is None:
                continue
            opponent = following.away_id if following.home == team else following.home_id
            yield game, team, opponent in top


def idle_edges(games):
    """Yield (game, team) where the team had the previous week off and its opponent played."""
    weeks = defaultdict(set)
    for game in games:
        weeks[game.home].add(game.week)
        weeks[game.away].add(game.week)
    first = {team: min(played) for team, played in weeks.items()}

    def rested(team, week):
        return first[team] < week and week - 1 not in weeks[team]

    for game in games:
        if game.postseason:
            continue
        home, away = rested(game.home, game.week), rested(game.away, game.week)
        if home and game.week - 1 in weeks[game.away]:
            yield game, game.home
        elif away and game.week - 1 in weeks[game.home]:
            yield game, game.away


def _bye_sides(games):
    """Yield (game, team, rested) for the bye trial: rested teams, then both sides of games where neither has the edge."""
    idle = {game.game_id: team for game, team in idle_edges(games)}
    for game in games:
        if game.postseason:
            continue
        if team := idle.get(game.game_id):
            yield game, team, True
        else:
            yield game, game.home, False
            yield game, game.away, False


class _Examples:
    """The few most striking treated games."""

    def __init__(self):
        self.best = []

    def offer(self, size: float, game: Game, team: str) -> None:
        if len(self.best) < _EXAMPLES or size > self.best[-1][0]:
            self.best = sorted([*self.best, (size, game.game_id, team)], key=lambda e: (-e[0], e[1]))[:_EXAMPLES]

    def list(self):
        return [(game_id, team) for _, game_id, team in self.best]


@dataclass
class Court:
    """One sport's verdicts, its longest rivalries and its Kryptonite table."""

    sport: str
    trials: list[Trial]
    rivalries: list[dict]
    kryptonite: list[dict]
    first_year: int | None = None
    lined_games: int = 0

    def trial(self, key: str) -> Trial | None:
        return next((t for t in self.trials if t.key == key), None)


_CLAIMS = {
    "trap": ("Trap games", "A big favorite plays down when a top-15 opponent is up next.", -1),
    "rivalry": ("Throw out the records in a rivalry", "Favorites are less safe in the most-played series.", -1),
    "three": ("It’s hard to beat a team three times", "A team up 2–0 on an opponent is vulnerable in the third meeting.", -1),
    "number": ("They have our number", "A team that keeps beating expectations against one opponent will keep doing it.", 1),
    "bye": ("A bye week helps", "A team coming off an idle week beats a team that just played.", 1),
    "letdown": ("The letdown game", "A team that just pulled a big upset comes out flat.", -1),
    "revenge": ("The revenge game", "A team that lost the last meeting is fired up for the rematch.", 1),
}


def _new(key: str, sport: str) -> Trial:
    title, claim, sign = _CLAIMS[key]
    return Trial(key, sport, title, claim, sign)


def _correlation(pairs) -> tuple[float, float] | None:
    """Correlation through zero, so it does not matter which team of a series is listed first."""
    xx, yy = sum(x * x for x, _ in pairs), sum(y * y for _, y in pairs)
    if len(pairs) < 3 or not xx or not yy:
        return None
    r = sum(x * y for x, y in pairs) / sqrt(xx * yy)
    return r, 1 / sqrt(len(pairs))


def hold_court(con: sqlite3.Connection, sport: str) -> Court | None:
    """Run every trial for one sport in a single pass over its games."""
    row = con.execute("SELECT sport_id FROM sports WHERE slug=?", (sport,)).fetchone()
    if row is None:
        return None
    sport_id = row[0]
    prior_meetings: defaultdict[tuple[str, str], int] = defaultdict(int)
    ranks, chances = PreweekRanks(con, sport_id, sport), _Chances(sport)
    keys = [key for key in _CLAIMS if key != ("bye" if sport == "cbb" else "three")]
    treated, control = {k: _Tally() for k in keys}, {k: _Tally() for k in keys}
    examples = {k: _Examples() for k in keys}
    series = defaultdict(list)       # Every lined meeting: excess wins for the alphabetically first team.
    modern = defaultdict(lambda: [0, 0.0, 0.0, 0, 0])
    rivalry_record = defaultdict(lambda: [0, 0, 0.0])
    last_meeting: dict[tuple[str, str], tuple[int, int, str]] = {}  # (year, week, winner)
    lined, first_year = 0, None

    def enter(key, game, team, facts, applies, shock):
        """File one game. shock ranks the examples by what the saying would brag about."""
        if applies:
            treated[key].add(facts)
            if (size := shock(facts)) is not None:
                examples[key].offer(size, game, team)
        else:
            control[key].add(facts)

    def favorite_lost(facts):
        return facts.expected if facts.result == 0 else None

    def underdog_won(facts):
        return -facts.expected if facts.result == 1 else None

    for year, season in groupby(read_games(con, sport_id), key=lambda g: g.year):
        games = list(season)
        for game, team, trap in trap_games(sport, games, ranks):
            if facts := chances.facts(game, team):
                enter("trap", game, team, facts, trap, favorite_lost)
        if sport == "cfb":
            for game, team, rested in _bye_sides(games):
                if facts := chances.facts(game, team):
                    enter("bye", game, team, facts, rested, underdog_won)

        # Each team's last final this season, as (week, pulled a big upset).
        previous: dict[str, tuple[int, bool]] = {}
        met = defaultdict(list)  # Winners of this season's earlier meetings.
        for game in games:
            final = game.home_score is not None and game.away_score is not None
            if not final:
                continue
            pair = (game.home, game.away) if game.home < game.away else (game.away, game.home)
            margin = game.home_score - game.away_score
            winner = game.home if margin > 0 else game.away if margin else ""
            home, away = chances.facts(game, game.home), chances.facts(game, game.away)
            if home:
                lined += 1
                first_year = first_year or year
                favorite, facts = (game.home, home) if home.expected > 0 else (game.away, away)
                count = prior_meetings[pair]
                famous = count >= RIVALRY_MEETINGS[sport]
                if home.expected and (famous or count <= RARE_MEETINGS):
                    enter("rivalry", game, favorite, facts, famous, favorite_lost)
                    if famous:
                        record = rivalry_record[pair]
                        record[0] += 1
                        record[1] += facts.result == 1
                        record[2] += facts.chance
                first = home if pair[0] == game.home else away
                series[pair].append(first.result - first.chance)
                if year >= KRYPTONITE_SINCE:
                    cell = modern[pair]
                    cell[0] += 1
                    cell[1] += first.result
                    cell[2] += first.chance
                    cell[3] += first.expected < 0
                    cell[4] += first.expected > 0

                earlier, last = met[pair], last_meeting.get(pair)
                for team, facts in ((game.home, home), (game.away, away)):
                    if sport == "cbb" and len(earlier) == 2:
                        wins = earlier.count(team)
                        # A series split 1–1 meets a third time in the same weeks and gyms, so it is the fair comparison.
                        if wins == 2 or (wins == 1 and earlier[0] != earlier[1]):
                            enter("three", game, team, facts, wins == 2, favorite_lost)
                    # Basketball lines are set weekly, so one later in the same week cannot know about the upset.
                    if (before := previous.get(team)) and before[0] < game.week:
                        enter("letdown", game, team, facts, before[1], favorite_lost)
                    if last is None or year - last[0] > 1:
                        control["revenge"].add(facts)
                    elif last[2] and last[2] != team and last[:2] < (year, game.week):
                        enter("revenge", game, team, facts, True, underdog_won)
            for team, facts in ((game.home, home), (game.away, away)):
                previous[team] = game.week, bool(facts and facts.result == 1 and facts.expected <= -UPSET_LINE[sport])
            met[pair].append(winner)
            last_meeting[pair] = year, game.week, winner
            prior_meetings[pair] += 1

    trials = []
    for key in keys:
        trial = _new(key, sport)
        if key == "number":
            pairs = [(sum(x[:len(x) // 2]) / (len(x) // 2), sum(x[len(x) // 2:]) / (len(x) - len(x) // 2))
                     for x in series.values() if len(x) >= 2 * HALF_SERIES]
            trial.unit, trial.games = "correlation", len(pairs)
            if found := _correlation(pairs):
                trial.effect, trial.error = found
                if len(pairs) >= MIN_GAMES:
                    trial.verdict = ("True" if trial.effect >= max(MIN_CORRELATION, MIN_Z * trial.error)
                                     else "Mixed" if trial.effect >= MIN_Z * trial.error else "Myth")
        else:
            _compare(trial, treated[key], control[key])
            trial.examples = examples[key].list()
        trials.append(trial)

    rivalries = [
        {"teams": pair, "meetings": prior_meetings[pair], "favorites": n, "won": w, "expected": e}
        for pair, (n, w, e) in rivalry_record.items()
    ]
    rivalries.sort(key=lambda r: (-r["meetings"], r["teams"]))
    kryptonite = []
    for (first, second), (n, wins, expected, dog, fav) in modern.items():
        if n < KRYPTONITE_MEETINGS:
            continue
        ahead = wins >= expected
        kryptonite.append({
            "team": first if ahead else second, "opponent": second if ahead else first, "games": n,
            "wins": wins if ahead else n - wins, "expected": expected if ahead else n - expected,
            "excess": abs(wins - expected), "underdog": dog if ahead else fav,
        })
    kryptonite.sort(key=lambda r: (-r["excess"], r["team"], r["opponent"]))
    return Court(sport, trials, rivalries[:10], kryptonite[:15], first_year, lined)


# Verdicts read the whole archive, so each worker process keeps them for as long as it serves the same release.
_LOCK = threading.Lock()
_CACHE: OrderedDict = OrderedDict()  # key -> [lock, value or _PENDING]
_CACHE_SIZE = 16
_PENDING = object()


def release_key(con: sqlite3.Connection) -> tuple:
    """Identify the data behind a connection, so every request thread shares one computation per release.

    An in-memory database has no file to name it, so its key holds the connection itself.
    """
    path = next((row[2] for row in con.execute("PRAGMA database_list") if row[1] == "main"), "")
    release = con.execute("SELECT value FROM meta WHERE key='release_id'").fetchone()
    owner = con
    if path:
        try:
            stat = os.stat(path)
            owner = (path, stat.st_ino, stat.st_mtime_ns, stat.st_size)
        except OSError:
            pass
    return owner, release[0] if release else "", con.total_changes


def cached(con: sqlite3.Connection, name: str, compute, *args):
    """compute(con, *args), once per release."""
    key = (release_key(con), name, args)
    with _LOCK:
        entry = _CACHE.setdefault(key, [threading.Lock(), _PENDING])
        _CACHE.move_to_end(key)
        while len(_CACHE) > _CACHE_SIZE:
            _CACHE.popitem(last=False)
    # A second reader of the same page waits for the first one's work. Other pages carry on.
    with entry[0]:
        if entry[1] is _PENDING:
            entry[1] = compute(con, *args)
        return entry[1]


def court_key(sport: str) -> str:
    return f"cliche_court:{sport}"


def _code_digest() -> str:
    """Changes with the trials or the win-probability model, so a stored court never outlives the code behind it.

    Every release exports and serves from one revision, so unrelated edits to these files do not reject its courts.
    """
    here = Path(__file__)
    return hashlib.sha256(here.read_bytes() + here.with_name("render.py").read_bytes()).hexdigest()


def dump_court(found: Court) -> str:
    return json.dumps({"code": _code_digest(), "court": asdict(found)}, ensure_ascii=False, separators=(",", ":"))


def _load_court(text: str) -> Court | None:
    """The court dump_court wrote, or None if it is damaged or other code computed it."""
    try:
        stored = json.loads(text)
        if stored["code"] != _code_digest():
            return None
        found = Court(**stored["court"])
        found.trials = [Trial(**trial) for trial in found.trials]
        # JSON has no tuples.
        for trial in found.trials:
            trial.examples = [(game_id, team) for game_id, team in trial.examples]
        for rivalry in found.rivalries:
            rivalry["teams"] = tuple(rivalry["teams"])
        return found
    except (KeyError, OSError, TypeError, ValueError):
        return None


def _stored_or_held(con: sqlite3.Connection, sport: str) -> Court | None:
    # The trials read every game, so the export stores each court with the release.
    row = con.execute("SELECT value FROM meta WHERE key=?", (court_key(sport),)).fetchone()
    if row:
        if found := _load_court(row[0]):
            return found
        logging.getLogger(__name__).warning("Computing the %s court: the stored one is damaged or from other code", sport)
    return hold_court(con, sport)


def court(con: sqlite3.Connection, sport: str) -> Court | None:
    return cached(con, "court", _stored_or_held, sport)


def _bye_verdict(con: sqlite3.Connection, sport_id: int) -> Trial:
    """The bye-week trial alone, light enough for a page that only wants badges."""
    treated, control, chances = _Tally(), _Tally(), _Chances("cfb")
    for _, season in groupby(read_games(con, sport_id), key=lambda g: g.year):
        for game, team, rested in _bye_sides(list(season)):
            if facts := chances.facts(game, team):
                (treated if rested else control).add(facts)
    return _compare(_new("bye", "cfb"), treated, control)


def watch_cliche_badges(con: sqlite3.Connection, sport_slug: str, game_ids) -> dict[int, list[dict]]:
    """Badges for unplayed games that fit a saying the archive backs, keyed by game_id.

    Only the bye week has ever earned a True verdict, so it is the only saying checked. Each badge has
    key, label, title, href and team.
    """
    wanted = {int(game_id) for game_id in game_ids}
    if sport_slug != "cfb" or not wanted:
        return {}
    marks = ",".join("?" * len(wanted))
    seasons = con.execute(
        f"SELECT DISTINCT sp.sport_id,s.season_id FROM games g JOIN seasons s USING(season_id) JOIN sports sp USING(sport_id) "
        f"WHERE sp.slug=? AND g.game_id IN ({marks}) AND g.home_score IS NULL AND g.postseason=0", (sport_slug, *wanted),
    ).fetchall()
    badges: dict[int, list[dict]] = {}
    for sport_id, season_id in seasons:
        games = [
            Game(*row, None, bool(neutral), bool(postseason)) for *row, neutral, postseason in con.execute(
                "SELECT g.game_id,s.year,g.week,g.start_utc,g.home_school,g.away_school,g.home_program_id,g.away_program_id,"
                "g.home_score,g.away_score,g.neutral_site,g.postseason FROM games g JOIN seasons s USING(season_id) "
                "WHERE g.season_id=? AND g.status NOT IN ('cancelled','canceled','postponed') ORDER BY g.week,g.game_id", (season_id,))
        ]
        found = [(g, team) for g, team in idle_edges(games) if g.game_id in wanted and g.home_score is None]
        if not found:
            continue
        trial = cached(con, "bye", _bye_verdict, sport_id)
        if trial.verdict != "True":
            return {}
        for game, team in found:
            opponent = game.away if team == game.home else game.home
            badges[game.game_id] = [{
                "key": "bye", "label": f"Bye-week edge: {team}", "team": team, "href": "/cfb/cliche-court#bye",
                "title": f"{team} had last week off and {opponent} did not. Teams in that spot have beaten "
                         f"their CORS line by {trial.effect:.1f} points more than others.",
            }]
    return badges
