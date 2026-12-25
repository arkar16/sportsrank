"""Conference race inputs and deterministic, batched Monte Carlo projections."""

from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from fractions import Fraction
from hashlib import blake2b
from itertools import repeat
import json
from math import cos, log, pi, sin, sqrt
import multiprocessing
import os
from random import Random
import sqlite3

from .conference_policies import Step, rules_for
from .conference_standings import Results, Standings
from .conference_tournament import tournament_for
from .correlated_sim import DEFAULT_VARIANCE, _cutoff, _factor, posterior_covariance
from .render import _MARGIN_ERROR, _win_probability
from .render_conferences import _UNAFFILIATED, _is_conference_game, conference_slug
from .season_clock import Game, season_clock, title_week

_TWO_PI = 2.0 * pi
BASELINE_TRIALS = 10_000
LIVE_TRIALS = 1_000


@dataclass(frozen=True)
class Fixture:
    key: str
    game_id: int
    home: int
    away: int
    league: bool
    margin: float
    probability: float
    label: str
    when: str
    neutral: bool = False
    home_division: str = ""
    away_division: str = ""

    @property
    def cors_pick(self):
        if self.margin == 0:
            return None
        return "home" if self.margin > 0 else "away"


@dataclass
class Race:
    members: list
    overall_wins: list
    overall_games: list
    league_wins: list
    league_games: list
    head_wins: list
    head_games: list
    pending: list
    samples: dict
    road_wins: list = field(default_factory=list)
    road_games: list = field(default_factory=list)
    head_points: list = field(default_factory=list)
    nonleague_wins: list = field(default_factory=list)
    nonleague_games: list = field(default_factory=list)
    fcs_wins: list = field(default_factory=list)
    sec_margin: list | None = None
    d1_opponents: list | None = None
    championship: Game | None = None
    covariance: list[list[float]] | None = None


def _fixture_period(slug, g):
    return str(g["week"]) if slug == "cfb" else g["game_date"][:10]


def _fixture_key(slug, year, g):
    # The same team schedules can be re-exported after a newer sport grows.
    # Archive row offsets therefore cannot serve as public scenario identifiers.
    identity = "|".join((slug, str(year), _fixture_period(slug, g), g["home_school"], g["away_school"]))
    return blake2b(identity.encode(), digest_size=8).hexdigest()


def _sec_margins(race, scored, allowed, league_scores):
    """SEC Appendix A uses the opponent's full-season scoring and defensive averages."""
    unscored = {i for g in race.pending for i in (g.home, g.away) if i >= 0}
    totals = [Fraction(0)] * len(scored)
    unknown = unscored.copy()
    for home, away, h_points, a_points in league_scores:
        for i, j, pf, pa in ((home, away, h_points, a_points), (away, home, a_points, h_points)):
            if j in unscored or not allowed[j] or not scored[j]:
                unknown.add(i)
                continue
            games = race.overall_games[j]
            totals[i] += min(2, Fraction(pf * games, allowed[j])) - Fraction(pa * games, scored[j])
    return [total / race.league_games[i] if race.league_games[i] and i not in unknown else None
            for i, total in enumerate(totals)]


def _d1_opponents(con, season_id, opponents, positions):
    """Retain completed outside records and in-conference opponents priced in each trial."""
    records = defaultdict(lambda: [0, 0])
    unfinished = set()
    for home, away, h, a in con.execute(
        "SELECT home_program_id,away_program_id,home_score,away_score FROM games WHERE season_id=? "
        "AND postseason=0 AND status!='cancelled' AND home_division='d1' AND away_division='d1'", (season_id,)
    ):
        if h is None or a is None:
            unfinished.update((home, away))
        else:
            for team, win in ((home, h > a), (away, a > h)):
                records[team][0] += win
                records[team][1] += 1
    totals = []
    for teams in opponents:
        external = [team for team in teams if team not in positions]
        if any(team in unfinished or team not in records for team in external):
            totals.append(None)
        else:
            totals.append((sum(records[j][0] for j in external), sum(records[j][1] for j in external),
                           [positions[j] for j in teams if j in positions]))
    return totals


def load_race(con, slug, sid, year, conference):
    season = con.execute("SELECT * FROM seasons WHERE sport_id=? AND year=?", (sid, year)).fetchone()
    field = con.execute(
        "SELECT m.*,p.canonical_name,p.slug,COALESCE(h.points,?) AS hfa FROM season_members m "
        "JOIN programs p USING(program_id) LEFT JOIN home_courts h USING(season_id,program_id) "
        "WHERE m.season_id=? ORDER BY p.canonical_name",
        (season["home_advantage"], season["season_id"]),
    ).fetchall()
    members = [r for r in field if r["conference"] == conference]
    positions = {r["program_id"]: i for i, r in enumerate(members)}
    schools = {r["program_id"]: r for r in field}
    size = len(members)
    zero = [0] * size

    def square():
        return [[0] * size for _ in members]

    race = Race(
        members,
        zero.copy(),
        zero.copy(),
        zero.copy(),
        zero.copy(),
        square(),
        square(),
        [],
        {
            r["handicap_band"]: (r["winner_delta"], r["loser_delta"], r["samples"])
            for r in con.execute("SELECT * FROM impact_samples WHERE sport_id=?", (sid,))
        },
        square(), square(), square(), zero.copy(), zero.copy(), zero.copy(),
    )
    if not size:
        return race
    placeholders = ",".join("?" for _ in members)
    games = con.execute(
        "SELECT game_id,week,game_date,home_school,away_school,home_program_id,away_program_id,home_division,away_division,"
        "home_score,away_score,home_handicap_num,conference_game,postseason,neutral_site FROM games WHERE season_id=? "
        "AND status != 'cancelled' AND postseason=0 "
        f"AND (home_program_id IN ({placeholders}) OR away_program_id IN ({placeholders})) ORDER BY week,game_date,game_id",
        (season["season_id"], *positions, *positions),
    ).fetchall()

    def unordered_pair(game):
        return _fixture_period(slug, game), frozenset((game["home_school"], game["away_school"]))

    played = {unordered_pair(g) for g in games if g["home_score"] is not None and g["away_score"] is not None}
    checkpoint = (
        int(season["latest_checkpoint"].removeprefix("W"))
        if season["latest_checkpoint"].startswith("W")
        else 0
    )
    if season["latest_checkpoint"] == "LIVE":
        from .render import latest_week
        checkpoint = latest_week(con, season["season_id"])
    title_day = title_week(year)
    final = season_clock(con, slug, year).championships.get(conference)
    nonleague = rules_for(slug, year).exceptions.nonleague
    sec =(slug, conference) == ("cfb", "SEC")
    big_ten = (slug, conference) == ("cbb", "Big Ten")
    scored_points, allowed_points = zero.copy(), zero.copy()
    league_scores = []
    d1_opponents = [[] for _ in members]
    for g in games:
        if final and g["game_id"] == final.game_id:
            continue  # this is a postseason result even if the provider omitted its phase
        home = positions.get(g["home_program_id"], -1)
        away = positions.get(g["away_program_id"], -1)
        league = home >= 0 and away >= 0 and _is_conference_game(g, conference, conference)
        for name, week, school in nonleague:
            if name == conference and g["week"] == week and school in (None, g["home_school"], g["away_school"]):
                league = False
        scored = g["home_score"] is not None and g["away_score"] is not None
        # Conference title week can contain provider fixtures without a phase.
        # The postseason projection selects its field solely from simulated standings.
        if slug == "cfb" and league and g["conference_game"] is None and g["game_date"]:
            when = date.fromisoformat(g["game_date"][:10])
            if title_day <= when < title_day + timedelta(days=7):
                continue
            if when >= title_day + timedelta(days=7):
                league = False
        if scored:
            w = 1 if g["home_score"] > g["away_score"] else 0 if g["home_score"] < g["away_score"] else 0.5
            if league and sec:
                league_scores.append((home, away, g["home_score"], g["away_score"]))
            for team, other, won in ((home, away, w), (away, home, 1 - w)):
                if team < 0:
                    continue
                opponent_side = "away" if team == home else "home"
                if sec:
                    scored_points[team] += g["home_score"] if team == home else g["away_score"]
                    allowed_points[team] += g[opponent_side + "_score"]
                if big_ten and g[opponent_side + "_division"] == "d1":
                    d1_opponents[team].append(g[opponent_side + "_program_id"])
                race.overall_wins[team] += won
                race.overall_games[team] += 1
                if league:
                    race.league_wins[team] += won
                    race.league_games[team] += 1
                    race.head_wins[team][other] += won
                    race.head_games[team][other] += 1
                    diff = g["home_score"] - g["away_score"]
                    race.head_points[team][other] += diff if team == home else -diff
                    if (team == away and not g["neutral_site"]) or (g["neutral_site"] and conference == "Metro"):
                        race.road_wins[team][other] += won
                        race.road_games[team][other] += 1
                else:
                    opponent_division = g["away_division"] if team == home else g["home_division"]
                    if opponent_division == "fcs":
                        race.fcs_wins[team] += won
                    if opponent_division == "d1":
                        race.nonleague_wins[team] += won
                        race.nonleague_games[team] += 1
            continue
        key = _fixture_key(slug, year, g)
        if (
            unordered_pair(g) in played
            or g["postseason"]
            or g["week"] < checkpoint
            or (slug == "cfb" and g["week"] == checkpoint)
        ):
            continue
        if g["home_score"] is not None or g["away_score"] is not None:
            continue
        if big_ten:
            for i, side in ((home, "away"), (away, "home")):
                if i >= 0 and g[side + "_division"] == "d1":
                    d1_opponents[i].append(g[side + "_program_id"])
        margin = g["home_handicap_num"]
        if margin is None:
            h, a = schools.get(g["home_program_id"]), schools.get(g["away_program_id"])

            def rating(member, division):
                return member["rating"] if member else -26.0 if slug == "cbb" or division == "fcs" else -22.0

            advantage = 0 if g["neutral_site"] else h["hfa"] if h else season["home_advantage"]
            margin = rating(h, g["home_division"]) - rating(a, g["away_division"]) + advantage
        else:
            margin = -margin
        label = f"{g['away_school']} {'vs.' if g['neutral_site'] else 'at'} {g['home_school']}"
        race.pending.append(
            Fixture(
                key,
                g["game_id"],
                home,
                away,
                league,
                margin,
                _win_probability(margin, sport_slug=slug),
                label,
                g["game_date"] or f"Week {g['week']}",
                bool(g["neutral_site"]), g["home_division"], g["away_division"],
            )
        )
    if sec:
        race.sec_margin = _sec_margins(race, scored_points, allowed_points, league_scores)
    if big_ten:
        race.d1_opponents = _d1_opponents(con, season["season_id"], d1_opponents, positions)
    if not race.pending and final and final.winner:
        race.championship = final
    if size >= 2:
        race.covariance, _ = posterior_covariance(con, slug, year, [m["program_id"] for m in members])
    return race


def _bracket(seeds):
    """Order the next power-of-two bracket, giving byes to the highest seeds."""
    positions = [0]
    while len(positions) < len(seeds):
        last = 2 * len(positions) - 1
        positions = [v for pos in positions for v in (pos, last - pos)]
    return [seeds[pos] if pos < len(seeds) else None for pos in positions]


@dataclass
class Projection:
    order: list
    conf_wins: list
    conf_games: list
    overall_wins: list
    overall_games: list
    first: list
    finalists: list
    titles: list
    first_high: list
    finalists_high: list
    titles_high: list
    reasons: set
    # Fixture key -> (team, P(title | home win), P(title | away win)) for the
    # team whose title chance depends most on that game.
    swings: dict = field(default_factory=dict)

    def standings(self, race):
        for i in self.order:
            yield race.members[i], (
                race.league_wins[i], race.league_games[i], race.overall_wins[i], race.overall_games[i],
                self.conf_wins[i], self.conf_games[i], self.overall_wins[i], self.overall_games[i],
                self.first[i], self.finalists[i], self.titles[i],
                self.first_high[i], self.finalists_high[i], self.titles_high[i],
            )


def _trial_results(race, conf):
    size = len(race.members)
    def matrix(values):
        return [row.copy() for row in values] if values else [[0] * size for _ in range(size)]

    r = Results(
        race.league_wins.copy(), race.league_games.copy(), matrix(race.head_wins), matrix(race.head_games),
        matrix(race.road_wins), matrix(race.road_games), matrix(race.head_points),
        race.overall_wins.copy(), race.overall_games.copy(),
        list(race.nonleague_wins or [0] * size), list(race.nonleague_games or [0] * size),
        list(race.fcs_wins or [0] * size), race.sec_margin, race.d1_opponents,
    )
    for g in race.pending:
        for i, j, division in ((g.home, g.away, g.away_division), (g.away, g.home, g.home_division)):
            if i < 0:
                continue
            r.overall_games[i] += 1
            if g.league:
                r.games[i] += 1
                r.meetings[i][j] += 1
                r.points[i][j] = None
                if (i == g.away and not g.neutral) or (g.neutral and conf == "metro"):
                    r.road_games[i][j] += 1
            elif division == "d1":
                r.nonleague_d1_games[i] += 1
    return r


def _add_winner(r, g, home_won, neutral_road):
    i, j, division = (g.home, g.away, g.away_division) if home_won else (g.away, g.home, g.home_division)
    if i < 0:
        return
    r.overall[i] += 1
    if g.league:
        r.wins[i] += 1
        r.head[i][j] += 1
        if (not home_won and not g.neutral) or (neutral_road and g.neutral):
            r.road[i][j] += 1
    elif division == "d1":
        r.nonleague_d1_wins[i] += 1
    elif division == "fcs":
        r.fcs_wins[i] += 1


def _season_trial(base, uncertain, outcomes, neutral_road):
    if not uncertain:
        return base
    r = replace(base, wins=base.wins.copy(), overall=base.overall.copy(),
                head=[row.copy() for row in base.head], road=[row.copy() for row in base.road],
                nonleague_d1_wins=base.nonleague_d1_wins.copy(), fcs_wins=base.fcs_wins.copy())
    for g, won in zip(uncertain, outcomes):
        _add_winner(r, g, won, neutral_road)
    return r


# Each result of a game must occur in this many trials before its swing is reported.
SWING_MIN_TRIALS = 100
_BITS = bytes.maketrans(b"\x00\x01", b"01")


def _title_swings(uncertain, columns, champions, size):
    """For each conference game, the team whose title chance differs most between its two results.

    Trials become bit masks, so every conditional count is a popcount of an AND.
    """
    trials = len(champions)
    titles = []
    for team in range(size):
        if team + 1 in champions:
            table = bytearray(b"0" * 256)
            table[team + 1] = ord("1")
            wins = int(champions.translate(table), 2)
            titles.append((team, wins, wins.bit_count()))
    swings = {}
    for g, column in zip(uncertain, columns):
        if not g.league:
            continue
        home = int(column.translate(_BITS), 2)
        home_trials = home.bit_count()
        away_trials = trials - home_trials
        if not titles or min(home_trials, away_trials) < SWING_MIN_TRIALS:
            continue
        best = None
        for team, wins, total in titles:
            both = (home & wins).bit_count()
            given_home, given_away = both / home_trials, (total - both) / away_trials
            if best is None or abs(given_home - given_away) > abs(best[1] - best[2]):
                best = (team, given_home, given_away)
        swings[g.key] = best
    return swings


def fixture_rows(race, sim):
    """The remaining-games payload stored in conference_sim_schedules.fixtures_json.

    Each row starts with key, game ID, home win chance, label and date. An
    optional sixth item is an object of later additions, such as the title swing.
    """
    rows = []
    for g in race.pending:
        row = [g.key, g.game_id, g.probability, g.label, g.when]
        if g.key in sim.swings:
            team, home, away = sim.swings[g.key]
            row.append({"title_swing": {"team": race.members[team]["canonical_name"],
                                        "home": round(home, 4), "away": round(away, 4)}})
        rows.append(row)
    return rows


_NONLEAGUE_STEPS = frozenset((Step.NONLEAGUE, Step.D1_RECORD, Step.WINS_12))
_ROAD_STEPS = frozenset((Step.ROAD, Step.ROAD_ORDER, Step.ROAD_CUTOFF))


def _normals(rng, count):
    """The next ``count`` values of ``rng.gauss(0.0, 1.0)`` from a fresh generator, bit for bit.

    A projection needs up to a few million of these, and the method call costs more than the arithmetic.
    """
    draw, values = rng.random, []
    add = values.append
    for _ in range((count + 1) // 2):
        angle = draw() * _TWO_PI
        radius = sqrt(-2.0 * log(1.0 - draw()))
        add(cos(angle) * radius)
        add(sin(angle) * radius)
    del values[count:]
    return values


def _team_shocks(rng, factor, trials):
    """One row of correlated team strengths for each trial."""
    size = len(factor)
    normals = _normals(rng, trials * size)
    return [[sum([val * z[j] for j, val in row]) for row in factor]
            for z in (normals[start:start + size] for start in range(0, trials * size, size))]


def project(race, slug, picks, year, conf, trials=LIVE_TRIALS, *, correlated: bool = True, include_swings: bool = True):
    size = len(race.members)
    base = _trial_results(race, conf)
    expected_l = race.league_wins.copy()
    expected_o = race.overall_wins.copy()
    rules = rules_for(slug, year)
    policy = rules.policy(conf)
    verified = policy.seeding_verified
    steps = set(policy.steps) | set(policy.multi)
    need_nonleague = bool(
        (steps & _NONLEAGUE_STEPS)
        or (Step.DI_OPP in steps and race.d1_opponents and any(x is not None for x in race.d1_opponents))
    )
    need_road = bool(steps & _ROAD_STEPS)
    need_overall = Step.WINS_12 in steps
    need_nl_d1 = bool(steps & {Step.NONLEAGUE, Step.D1_RECORD, Step.DI_OPP})
    uncertain, columns = [], []
    league_ops, nl_ops = [], []
    neutral_road = conf == "metro"
    use_correlated = verified and correlated and size >= 2
    cov = None
    shocks = None
    sd = _MARGIN_ERROR.get(slug, 15.0)
    fallback_var = DEFAULT_VARIANCE.get(slug, 29.0)
    if use_correlated:
        raw_cov = race.covariance
        if raw_cov is not None and len(raw_cov) == size and all(len(row) == size for row in raw_cov):
            cov = raw_cov
        else:
            cov = [[fallback_var if i == j else 0.0 for j in range(size)] for i in range(size)]
        factor = _factor(cov)
        shock_rng = Random(f"{slug}/{year}/{conf}/team-shocks")
        shocks = _team_shocks(shock_rng, factor, trials)
        by_team = list(zip(*shocks))
    for g in race.pending:
        side = picks.get(g.key)
        p = g.probability if side is None else float(side == "home")
        for team, win_chance in ((g.home, p), (g.away, 1 - p)):
            if team >= 0:
                expected_o[team] += win_chance
                if g.league:
                    expected_l[team] += win_chance
        if not verified or (not g.league and not need_nonleague):
            continue
        if p in (0., 1.):
            _add_winner(base, g, bool(p), neutral_road)
        else:
            # A lock leaves all other regular-season draws unchanged.
            g_rng = Random(f"{slug}/{year}/{g.key}")
            idx = len(uncertain)
            uncertain.append(g)
            if use_correlated:
                if g.home >= 0 and g.away >= 0:
                    h, a = g.home, g.away
                    v = cov[h][h] + cov[a][a] - 2.0 * cov[h][a]
                    cut = _cutoff(p, v, sd, 1.0)
                    columns.append(bytes([(x - y + z * sd) > cut for x, y, z in
                                          zip(by_team[h], by_team[a], _normals(g_rng, trials))]))
                elif g.home >= 0:
                    h = g.home
                    v = cov[h][h] + fallback_var
                    cut = _cutoff(p, v, sd, 1.0)
                    ext_sd = sqrt(sd * sd + fallback_var)
                    columns.append(bytes([(x + z * ext_sd) > cut for x, z in
                                          zip(by_team[h], _normals(g_rng, trials))]))
                elif g.away >= 0:
                    a = g.away
                    v = cov[a][a] + fallback_var
                    cut = _cutoff(p, v, sd, 1.0)
                    ext_sd = sqrt(sd * sd + fallback_var)
                    columns.append(bytes([(-y + z * ext_sd) > cut for y, z in
                                          zip(by_team[a], _normals(g_rng, trials))]))
                else:
                    draw = g_rng.random
                    columns.append(bytes([draw() < p for _ in range(trials)]))
            else:
                draw = g_rng.random
                columns.append(bytes([draw() < p for _ in range(trials)]))
            if g.league:
                h_road = neutral_road and g.neutral
                a_road = (not g.neutral) or (neutral_road and g.neutral)
                league_ops.append((idx, g.home, g.away, h_road, a_road))
            else:
                nl_ops.append((idx, g.home, g.away,
                               g.away_division == "d1", g.home_division == "d1",
                               g.away_division == "fcs", g.home_division == "fcs"))

    final = race.championship if not race.pending else None

    def with_result(projection):
        if final and final.winner:
            participants = (final.home, final.away)
            projection.finalists = projection.finalists_high = [
                float(t["canonical_name"] in participants) for t in race.members]
            projection.titles = projection.titles_high = [
                float(t["canonical_name"] == final.winner) for t in race.members]
        return projection

    def unranked(reason):
        order = sorted(range(size), key=lambda i: -expected_l[i] / max(1, base.games[i]))
        low, high = [0.] * size, [1.] * size
        return with_result(Projection(order, expected_l, base.games, expected_o, base.overall_games,
                                      low, low, low, high, high, high, {reason}))

    if not policy.seeding_verified:
        return unranked(policy.steps[0].value)
    ineligible = rules.exceptions.ineligible.get(conf, ())
    minimum = rules.rules.min_games.get(conf, 0)
    eligible = [i for i in range(size) if base.games[i] >= minimum
                and not (ineligible and race.members[i]["canonical_name"] in ineligible)]

    divisions = []
    for _, schools in rules.rules.divisions.get(conf, ()):
        divisions.append([i for i in eligible if race.members[i]["canonical_name"] in schools])
    if divisions and (set(eligible) != {i for d in divisions for i in d} or not all(divisions)):
        if not rules.carried:
            raise ValueError(f"Unknown {year} {conf} football division membership")
        # Membership has changed since the divisions were confirmed.
        return unranked("confirmation of the conference divisions")

    tournament = tournament_for(slug, year, conf, len(eligible))
    ratings = [team["rating"] for team in race.members]
    probabilities = [[_win_probability(a - b, sport_slug=slug) for b in ratings] for a in ratings]
    lots = Random(f"{slug}/{year}/{conf}/conference-draw")
    games = Random(f"{slug}/{year}/{conf}/postseason")
    first, first_high, finalists, finalists_high, titles, titles_high = ([0] * size for _ in range(6))
    rank_sum = [0] * size
    reasons = set()
    seed_cache = {}
    common_cache = {}
    # The sole certain champion of each trial, offset by one. Zero means none.
    champions = bytearray(trials) if include_swings else None
    pair_cuts: dict[tuple[int, int], tuple[float, float]] = {}

    base_wins, base_games = base.wins, base.games
    base_head, base_meetings = base.head, base.meetings
    base_road, base_road_games = base.road, base.road_games
    base_points, base_overall, base_overall_games = base.points, base.overall, base.overall_games
    base_nl_wins, base_nl_games = base.nonleague_d1_wins, base.nonleague_d1_games
    base_fcs, base_sec, base_d1 = base.fcs_wins, base.sec_margin, base.d1_opponents
    use_cache = len(uncertain) <= 10
    simple_league = [(h, a) for _, h, a, _, _ in league_ops] if (not need_road and not need_overall and not nl_ops) else None

    for trial, outcomes in enumerate(zip(*columns) if columns else repeat((), trials)):
        cached = seed_cache.get(outcomes) if use_cache else None
        if cached is None:
            if not uncertain:
                results = base
            elif simple_league is not None:
                wins = base_wins.copy()
                head = [row.copy() for row in base_head]
                for (h, a), won in zip(simple_league, outcomes):
                    if won:
                        wins[h] += 1
                        head[h][a] += 1
                    else:
                        wins[a] += 1
                        head[a][h] += 1
                results = Results(wins, base_games, head, base_meetings, base_road, base_road_games,
                                  base_points, base_overall, base_overall_games, base_nl_wins,
                                  base_nl_games, base_fcs, base_sec, base_d1)
            else:
                wins = base_wins.copy()
                head = [row.copy() for row in base_head]
                road = [row.copy() for row in base_road] if need_road else base_road
                overall = base_overall.copy() if need_overall else base_overall
                nl_wins = base_nl_wins.copy() if need_nl_d1 else base_nl_wins
                fcs = base_fcs.copy() if need_overall else base_fcs
                for idx, h, a, h_road, a_road in league_ops:
                    if outcomes[idx]:
                        wins[h] += 1
                        head[h][a] += 1
                        if need_road and h_road:
                            road[h][a] += 1
                        if need_overall:
                            overall[h] += 1
                    else:
                        wins[a] += 1
                        head[a][h] += 1
                        if need_road and a_road:
                            road[a][h] += 1
                        if need_overall:
                            overall[a] += 1
                for idx, h, a, h_d1, a_d1, h_fcs, a_fcs in nl_ops:
                    if outcomes[idx]:
                        if h >= 0:
                            if need_overall:
                                overall[h] += 1
                                if h_fcs:
                                    fcs[h] += 1
                            if need_nl_d1 and h_d1:
                                nl_wins[h] += 1
                    else:
                        if a >= 0:
                            if need_overall:
                                overall[a] += 1
                                if a_fcs:
                                    fcs[a] += 1
                            if need_nl_d1 and a_d1:
                                nl_wins[a] += 1
                results = Results(wins, base_games, head, base_meetings, road, base_road_games,
                                  base_points, overall, base_overall_games, nl_wins,
                                  base_nl_games, fcs, base_sec, base_d1)
            resolver = Standings(policy, results, lots, common_cache=common_cache)
            pairs = None
            if divisions:
                orders = []
                for division in divisions:
                    resolver.division = division
                    orders.append(resolver.order(division))
            else:
                orders = [resolver.order(eligible)]
                if slug == "cfb" and policy.reduction == "one" and resolver.reasons and len(eligible) >= 2:
                    pairs = resolver.possible_berths(eligible)
            reasons.update(resolver.reasons)
            if use_cache and not resolver.used_draw:
                seed_cache[outcomes] = orders, pairs
        else:
            orders, pairs = cached
        for groups in orders:
            if not groups:
                continue
            top = sorted({a for a, _ in pairs}) if pairs else groups[0]
            for team in top:
                first_high[team] += 1
            if len(top) == 1:
                first[top[0]] += 1
            start = 0
            for tier in groups:
                for team in tier:
                    rank_sum[team] += 2 * start + len(tier) - 1
                start += len(tier)

        if final and final.winner:
            continue  # standings can still have seed ties, but the title is decided

        # Every possible placement in an unresolved tie sees the same draw for a
        # given matchup. Reversing the seeds must preserve that game's winner.
        matchup_draws = {}
        def decide(a, b):
            pair = (min(a, b), max(a, b))
            if pair not in matchup_draws:
                high, low = pair
                if use_correlated:
                    found = pair_cuts.get(pair)
                    if found is None:
                        p = probabilities[high][low]
                        v = cov[high][high] + cov[low][low] - 2.0 * cov[high][low]
                        found = (p, _cutoff(p, v, sd, 1.0))
                        pair_cuts[pair] = found
                    p, cut = found
                    if p == 1.0:
                        matchup_draws[pair] = high
                    elif p == 0.0:
                        matchup_draws[pair] = low
                    else:
                        s = shocks[trial]
                        matchup_draws[pair] = high if (s[high] - s[low] + games.gauss(0.0, sd)) > cut else low
                else:
                    matchup_draws[pair] = high if games.random() < probabilities[high][low] else low
            return matchup_draws[pair]

        if len(eligible) < 2:
            reasons.add("two eligible championship participants")
            continue
        if divisions:
            possibilities = [set(groups[0]) for groups in orders]
            bounds = tournament.possible(possibilities, decide)
        elif pairs:
            bounds = tournament.final_pairs(pairs, decide)
        else:
            bounds = tournament.outcomes(orders[0], decide)
        for counts, teams in zip((finalists, finalists_high, titles, titles_high), bounds):
            for team in teams:
                counts[team] += 1
        if include_swings and len(bounds[2]) == 1:
            champions[trial] = next(iter(bounds[2])) + 1
    order = sorted(range(size), key=lambda i: (i not in eligible, rank_sum[i], -expected_l[i], i))

    def frequencies(counts):
        return [n / trials for n in counts]
    return with_result(Projection(order, expected_l, base.games, expected_o, base.overall_games,
                                  frequencies(first), frequencies(finalists), frequencies(titles),
                                  frequencies(first_high), frequencies(finalists_high), frequencies(titles_high), reasons,
                                  _title_swings(uncertain, columns, champions, size) if include_swings else {}))


def _project_baseline(task):
    race, slug, year, conference, correlated, include_swings = task
    return project(
        race, slug, {}, year, conference_slug(conference), BASELINE_TRIALS,
        correlated=correlated, include_swings=include_swings,
    )


def _run_projections(tasks):
    """Project each task in order, sharing the work between CPUs where the platform can fork."""
    workers = min(os.cpu_count() or 1, len(tasks), 4)
    if workers < 2 or "fork" not in multiprocessing.get_all_start_methods():
        return list(map(_project_baseline, tasks))
    # Each league has its own seed, so the split cannot change a result. The database stays
    # in this process, and its rows cannot be pickled.
    portable = [(replace(race, members=[dict(m) for m in race.members]), *rest) for race, *rest in tasks]
    with ProcessPoolExecutor(workers, mp_context=multiprocessing.get_context("fork")) as pool:
        return list(pool.map(_project_baseline, portable))


def _baseline_projections(leagues):
    """Project each league in order, sharing the work between CPUs where the platform can fork."""
    return _run_projections([(*league, True, True) for league in leagues])


_BASELINE_COLUMNS = (
    "season_id,program_id,projected_rank,"
    "actual_conf_wins,actual_conf_games,actual_overall_wins,actual_overall_games,proj_conf_wins,proj_conf_games,"
    "proj_overall_wins,proj_overall_games,finish_first_prob,reach_final_prob,win_title_prob,"
    "first_upper,final_upper,title_upper,trials"
)


def build_simulator_index(con: sqlite3.Connection) -> None:
    # The exporter normally uses tuples. A cursor-local adapter would not cover
    # the shared race loader, so restore the connection factory before returning.
    factory = con.row_factory
    con.row_factory = sqlite3.Row
    try:
        leagues = con.execute(
            "SELECT DISTINCT s.slug, s.sport_id, sn.season_id, sn.year, m.conference "
            "FROM sports s JOIN seasons sn ON sn.sport_id=s.sport_id AND sn.year=s.current_season "
            "JOIN season_members m USING(season_id) WHERE sn.is_final=0 ORDER BY s.slug,m.conference"
        ).fetchall()
        leagues = [league for league in leagues if league["conference"] not in _UNAFFILIATED]
        races = [
            (load_race(con, slug, sid, year, conference), slug, year, conference)
            for slug, sid, _, year, conference in leagues
        ]
        tasks = [(*league, True, True) for league in races] + [(*league, False, False) for league in races]
        projections = _run_projections(tasks)
        correlated_sims = projections[:len(races)]
        independent_sims = projections[len(races):]
        for (_, _, season, _, conference), (race, *_), sim, ind in zip(leagues, races, correlated_sims, independent_sims):
            con.executemany(
                f"INSERT INTO conference_sim_baselines({_BASELINE_COLUMNS}) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ((season, team["program_id"], rank, *values, BASELINE_TRIALS)
                 for rank, (team, values) in enumerate(sim.standings(race), 1)),
            )
            # The selector needs one conference's public choices in display order.
            # Keep that small read independent of loading/repricing a live race.
            fixtures = fixture_rows(race, sim)
            con.execute(
                "INSERT INTO conference_sim_schedules VALUES (?,?,?,?)",
                (season, conference, json.dumps(fixtures, separators=(",", ":")), json.dumps(sorted(sim.reasons))),
            )
            con.executemany(
                f"INSERT INTO conference_sim_independent_baselines({_BASELINE_COLUMNS}) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ((season, team["program_id"], rank, *values, BASELINE_TRIALS)
                 for rank, (team, values) in enumerate(ind.standings(race), 1)),
            )
            con.execute(
                "INSERT INTO conference_sim_independent_schedules VALUES (?,?,?)",
                (season, conference, json.dumps(sorted(ind.reasons))),
            )
    finally:
        con.row_factory = factory
