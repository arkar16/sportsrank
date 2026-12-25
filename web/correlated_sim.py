"""One Season, One Team shared-strength simulation and covariance extraction.

Teams are zero-based indices into a covariance matrix in points squared. A
Game's margin includes its venue. Use only in-tier games and a single forecast
origin. The initial means are already in those lines, so the filter carries
*changes* to team strength. The runtime image has only web/ and the stdlib.
"""
from __future__ import annotations

from array import array
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from html import escape
import json
from math import ceil, cos, isfinite, log, pi, sin, sqrt, tanh, tau
from random import Random
import sqlite3
from statistics import NormalDist
import struct
from threading import Lock
import zlib

from .render import _MARGIN_ERROR, _win_probability

_SEED = 24122026
_BATCH = 32
# Raw variance (c_team=1.0) achieved the best pooled win-count log loss in both sports.
DEFAULT_VARIANCE = {"cfb": 29.0, "cbb": 5.0}
DEFAULT_SCALE = 1.0
# Latest held-out folds, fitted through 2024 football and 2025 basketball.
_PREVIEW_SCALE = {"cfb": 1., "cbb": 1.5}
_NORMAL = NormalDist()


@dataclass(frozen=True)
class Game:
    home: int
    away: int
    margin: float
    week: int = 0
    neutral: bool = True
    release: int | None = None  # first checkpoint allowed to use the result


@dataclass(frozen=True)
class Simulation:
    """One row per team, indexed by number of regular-season wins from zero.

    home_win follows input order. titles is empty when no playoff was requested.
    """
    win_counts: tuple[tuple[float, ...], ...]
    home_win: tuple[float, ...]
    titles: tuple[float, ...]


def _factor(cov):
    """Sparse rows of a Cholesky factor, allowing zero variance and common shocks."""
    n = len(cov)
    if n < 2 or any(len(row) != n for row in cov):
        raise ValueError("Expected a square team covariance")
    lower = [[0.] * n for _ in cov]
    for i in range(n):
        for j in range(i + 1):
            if not isfinite(cov[i][j] - cov[j][i]) or abs(cov[i][j] - cov[j][i]) > 1e-9:
                raise ValueError("Expected finite symmetric covariance")
            v = cov[i][j] - sum(lower[i][k] * lower[j][k] for k in range(j))
            if i == j:
                if v < -1e-9:
                    raise ValueError("Indefinite covariance")
                lower[i][j] = sqrt(max(v, 0.))
            elif lower[j][j]:
                lower[i][j] = v / lower[j][j]
            elif abs(v) > 1e-9:
                raise ValueError("Indefinite covariance")
    return tuple(tuple((j, x) for j, x in enumerate(row) if x) for row in lower)


def _cutoff(p, variance, sd, c_team):
    """For U ~ N(0,P), E ~ N(0,1) independent, the standardized sum
    (sqrt(c)*(U_h-U_a) + sd*E) / sqrt(sd²+c*V) is exactly N(0,1).
    Hence a threshold of -Phi^-1(p) gives P(home wins)=p for any c >= 0.
    """
    if not 0 <= p <= 1:
        raise ValueError("Invalid matchup probability")
    if p in (0., 1.):
        return float("inf") if p == 0 else float("-inf")
    return -_NORMAL.inv_cdf(p) * sqrt(sd**2 + c_team * variance)


def _design(game, basketball):
    x = [(game.home, 1.), (game.away, -1.)]
    if basketball and not game.neutral:
        x.append((-1, 1.))
    return x


def _projection(mu, x):
    return sum(mu[i] * w for i, w in x)


def _update(mu, cov, observations, basketball, elapsed):
    """Full rank-one weekly CORS update with all weights fixed at the prior.

    Each observation is (game, simulated margin, pregame spread). The last
    basketball coordinate tracks changes to the common home advantage.
    """
    n = len(mu) - int(basketball)
    for i in range(n):
        cov[i][i] += .55**2 if basketball else elapsed * 1.3**2
    if basketball:
        cov[-1][-1] += .08**2
    terms = []
    for game, margin, spread in observations:
        x = _design(game, basketball)
        gap = _projection(mu, x)
        residual = margin - game.margin - gap
        noise = _MARGIN_ERROR["cbb"]**2 * 12 / 14 if basketball else _MARGIN_ERROR["cfb"]**2
        v = noise + sum(a*b*cov[i][j] for i, a in x for j, b in x)
        precision = 15 / (14 + residual**2 / v) / noise
        score = precision * residual
        if basketball:
            share = 400 / (400 + spread**2)
            scale = _MARGIN_ERROR["cbb"] * sqrt(3) / pi
            p = .5 * (1 + tanh((game.margin + gap) / (2 * scale)))
            score = share * score + (1-share) * (float(margin > 0) - p) / scale
            precision = share * precision + (1-share) * p*(1-p) / scale**2
        terms.append((x, gap + score / precision, 1 / precision))
    for x, pseudo, variance in terms:
        direction = [_projection(row, x) for row in cov]
        denom = variance + _projection(direction, x)
        error = pseudo - _projection(mu, x)
        active = [(i, d) for i, d in enumerate(direction) if d]
        for i, d in active:
            gain = d / denom
            mu[i] += gain * error
            row = cov[i]
            for j, value in active:
                row[j] -= gain * value


def _ordered_margins(rng, game, states, sport):
    """Exchangeable paths. Moving a score to another path changes no game total.

    Rank ALL paths, including those in which a hypothetical playoff pairing
    didn't materialize. Conditioning on advancement can then move matchup odds.
    """
    x = _design(game, sport == "cbb")
    baseline, spreads = [], []
    for mu, _ in states:
        t = rng.gauss(0, 1) * sqrt(12 / rng.gammavariate(7, 2))
        baseline.append(game.margin + _MARGIN_ERROR[sport] * t)
        spreads.append(game.margin + _projection(mu, x))
    order = sorted(range(len(states)), key=lambda i: baseline[i] + spreads[i] - game.margin)
    outcomes = [None] * len(states)
    for i, margin in zip(order, sorted(baseline)):
        outcomes[i] = (game, margin, spreads[i])
    return outcomes


@lru_cache(maxsize=4096)
def _line(p, sport):
    # Bracket.probability includes campus games. Recover the *venue-adjusted*
    # spread for the updating model, without looking up a current home court.
    if not 0 < p < 1:
        raise ValueError("A simulated bracket needs open matchup probabilities")
    hi = _MARGIN_ERROR[sport]
    while _win_probability(hi, sport_slug=sport) < max(p, 1-p):
        hi *= 2
        if hi > 1e6:
            raise ValueError("Invalid bracket probability")
    lo = -hi
    for _ in range(55):
        mid = (lo + hi) / 2
        if _win_probability(mid, sport_slug=sport) < p:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def _tree(field, teams, n):
    """Validate a topologically ordered, single-elimination web bracket."""
    if (len(teams) != len(field.teams) or len(teams) < 2 or len(set(teams)) != len(teams)
            or any(i < 0 or i >= n for i in teams)):
        raise ValueError("Invalid playoff field")
    live = set(range(len(teams)))
    stages = [-1] * len(teams)
    for match in field.matches:
        if (match.left == match.right or not {match.left, match.right} <= live
                or match.stage <= max(stages[match.left], stages[match.right])):
            raise ValueError("Invalid bracket match")
        live.difference_update((match.left, match.right))
        live.add(len(stages))
        stages.append(match.stage)
    if len(live) != 1:
        raise ValueError("Incomplete bracket")
    results = getattr(field, "results", None)
    if results:
        num_teams = len(teams)
        limit = num_teams + len(field.matches)
        for node, winner in results.items():
            if not (num_teams <= node < limit) or not (0 <= winner < num_teams):
                raise ValueError("Invalid bracket result")


def simulate_correlated_season(games, covariance, *, sport_slug, trials=2048, seed=_SEED,
                               mode="shared", c_team=1., postseason=None, court_variance=.25,
                               court_covariance=None):
    """Simulate one forecast origin. Supply the prior-only scale for shared mode.

    mode="shared" uses a single shock per team (c_team=0 gives independence).
    mode="updating" uses sequential CORS only and evaluates in batches of 32.
    A deterministic postseason(home_wins) callback may seed a conference final
    or whole playoff from each trial's tuple of booleans. Return (web Bracket,
    indices), mapping each bracket slot to its season team. Rounds are successive
    observation periods. Bracket probabilities come from the same forecast
    origin, before conditioning on who makes it through earlier games. For
    basketball feedback, supply the common court node's variance and vector
    of cross-covariances at that origin. The default is an independent node.
    """
    if sport_slug not in _MARGIN_ERROR or mode not in ("shared", "updating"):
        raise ValueError("Invalid sport or simulation mode")
    updating = mode == "updating"
    if (type(trials) is not int or trials < (2 if updating else 1)
            or not isfinite(c_team) or c_team < 0 or not isfinite(court_variance) or court_variance < 0):
        raise ValueError("Invalid trial count, team scale or court variance")
    games = tuple(games)
    cov = tuple(tuple(map(float, row)) for row in covariance)
    n = len(cov)
    basketball = sport_slug == "cbb"
    prior = cov
    if updating and basketball:
        court = (0.,) * n if court_covariance is None else tuple(map(float, court_covariance))
        if len(court) != n:
            raise ValueError("Expected one court covariance per team")
        prior = tuple(row + (court[i],) for i, row in enumerate(cov)) + (court + (court_variance,),)
    factor = _factor(prior)
    sd = _MARGIN_ERROR[sport_slug]
    rng = Random(seed)
    fixtures = defaultdict(list)
    played = [0] * n
    for i, game in enumerate(games):
        if (game.home == game.away or not 0 <= game.home < n or not 0 <= game.away < n
                or not isfinite(game.margin) or type(game.week) is not int or game.week < 0
                or (game.release is not None and (type(game.release) is not int or game.release <= game.week))):
            raise ValueError("Invalid game or result release")
        fixtures[game.week].append(i)
        played[game.home] += 1
        played[game.away] += 1
    records = [[0] * (v + 1) for v in played]
    home = [0] * len(games)
    titles = [0] * n if postseason else []
    scale = sqrt(c_team)

    @lru_cache(maxsize=8192)
    def cutoff(h, a, p):
        v = cov[h][h] + cov[a][a] - 2 * cov[h][a]
        return _cutoff(p, v, sd, c_team)

    def draw(shock, h, a, p):
        return shock[h] - shock[a] + rng.gauss(0, sd) > cutoff(h, a, p)

    def shocks():
        z = [rng.gauss(0, scale) for _ in range(n)]
        return [sum(value * z[j] for j, value in row) for row in factor]

    def state():
        return [0.] * len(prior), [list(row) for row in prior]

    probabilities = [_win_probability(g.margin, sport_slug=sport_slug) for g in games]
    weeks = set(fixtures)
    if updating:
        weeks.update(g.release or g.week + 1 for g in games)
    for start in range(0, trials, _BATCH):
        size = min(_BATCH, trials-start)
        paths = range(size)
        strengths = [] if updating else [shocks() for _ in paths]
        states = [state() for _ in paths] if updating else []
        outcomes = [[False] * len(games) for _ in paths]
        pending = defaultdict(list)
        previous = 0

        def apply(week, observations):
            nonlocal previous
            for k, obs in enumerate(observations):
                if obs:
                    _update(*states[k], obs, basketball, week-previous)
            previous = week

        for week in sorted(weeks):
            if week in pending:
                apply(week - 1, zip(*pending.pop(week)))
            for i in fixtures[week]:
                g = games[i]
                if updating:
                    scores = _ordered_margins(rng, g, states, sport_slug)
                    pending[g.release or week+1].append(scores)
                for k in paths:
                    won = (scores[k][1] > 0 if updating
                           else draw(strengths[k], g.home, g.away, probabilities[i]))
                    outcomes[k][i] = won
                    home[i] += won
        for result in outcomes:
            wins = [0] * n
            for g, won in zip(games, result):
                wins[g.home if won else g.away] += 1
            for i, w in enumerate(wins):
                records[i][w] += 1
        if not postseason:
            continue

        fields, slots, winners = [], [], []
        rounds = defaultdict(list)
        for k, result in enumerate(outcomes):
            field, teams = postseason(tuple(result))
            teams = tuple(teams)
            _tree(field, teams, n)
            fields.append(field)
            slots.append(teams)
            winners.append(list(range(len(teams))) + [None] * len(field.matches))
            for node, match in enumerate(field.matches, len(teams)):
                rounds[match.stage].append((k, node, match))
        for stage in sorted(rounds):
            scores_by_pair = {}
            observations = [[] for _ in paths]
            for k, node, match in rounds[stage]:
                results = getattr(fields[k], "results", None)
                if results and node in results:
                    winners[k][node] = results[node]
                    continue
                left, right = winners[k][match.left], winners[k][match.right]
                h, a = slots[k][left], slots[k][right]
                p = fields[k].probability[left][right]
                if updating:
                    key = h, a, p
                    if key not in scores_by_pair:
                        game = Game(h, a, _line(p, sport_slug))
                        scores_by_pair[key] = _ordered_margins(rng, game, states, sport_slug)
                    obs = scores_by_pair[key][k]
                    observations[k].append(obs)
                    won = obs[1] > 0
                else:
                    won = draw(strengths[k], h, a, p)
                winners[k][node] = left if won else right
            if updating and stage < max(rounds) and any(observations):
                apply(previous + 1, observations)
        for k in paths:
            titles[slots[k][winners[k][-1]]] += 1

    def odds(values):
        return tuple(x / trials for x in values)
    return Simulation(tuple(odds(row) for row in records), odds(home), odds(titles))


def posterior_covariance(
    con: sqlite3.Connection | None,
    sport_slug: str,
    year: int,
    program_ids,
    *,
    checkpoint_code: str = "",
) -> tuple[list[list[float]], bool]:
    """Extract an n×n posterior covariance submatrix from CORSCOV1 when available, else diagonal fallback."""
    ids = list(program_ids)
    n = len(ids)
    variance = DEFAULT_VARIANCE.get(sport_slug, 29.0)
    diag = [[variance if i == j else 0.0 for j in range(n)] for i in range(n)]
    if con is None or sport_slug != "cfb" or n < 2 or any(pid is None for pid in ids):
        return diag, False
    try:
        has_table = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='rating_posteriors'"
        ).fetchone()
        if not has_table:
            return diag, False
        row = None
        if checkpoint_code:
            row = con.execute(
                "SELECT rp.program_ids, rp.snapshot FROM rating_posteriors rp "
                "JOIN checkpoints c USING(checkpoint_id) JOIN seasons s USING(season_id) "
                "JOIN sports sp USING(sport_id) WHERE sp.slug='cfb' AND s.year=? AND c.code=?",
                (year, checkpoint_code),
            ).fetchone()
        if row is None:
            row = con.execute(
                "SELECT rp.program_ids, rp.snapshot FROM rating_posteriors rp "
                "JOIN checkpoints c USING(checkpoint_id) JOIN seasons s USING(season_id) "
                "JOIN sports sp USING(sport_id) WHERE sp.slug='cfb' AND s.year=? "
                "ORDER BY (c.code = s.latest_checkpoint) DESC, c.sort_order DESC LIMIT 1",
                (year,),
            ).fetchone()
        if row is None:
            return diag, False
        stored_ids = json.loads(row[0])
        pos = {int(pid): idx for idx, pid in enumerate(stored_ids)}
        if not all(int(pid) in pos for pid in ids):
            return diag, False
        mapped = [pos[int(pid)] for pid in ids]
        blob = row[1]
        magic, k = struct.unpack_from("<8sI", blob)
        planes = zlib.decompress(blob[12:])
        size = k + k * (k + 1) // 2
        if magic != b"CORSCOV1" or k != len(stored_ids) or len(planes) != 4 * size:
            return diag, False

        def entry(idx: int) -> float:
            return struct.unpack("<f", bytes(planes[idx + plane * size] for plane in range(4)))[0]

        cov = [[0.0] * n for _ in range(n)]
        for i in range(n):
            ia = mapped[i]
            for j in range(i, n):
                ib = mapped[j]
                a, b = (ia, ib) if ia <= ib else (ib, ia)
                val = entry(k + a * k - a * (a - 1) // 2 + b - a)
                cov[i][j] = cov[j][i] = val
        _factor(cov)
        return cov, True
    except (sqlite3.Error, ValueError, TypeError, KeyError, IndexError, struct.error, zlib.error):
        return diag, False


_PICK_TRIALS = 8192
# Bound the per-worker cache to the largest fields served today. A different
# format can still use correlated_bracket_odds without allocating a larger cache.
_PICK_TEAMS = {"cbb": 76, "cfb": 12}
_pick_lock = Lock()


@lru_cache(maxsize=2)
def _pick_draws(sport):
    """Two scalings of the same seeded stream, packed as doubles (about 22 MiB total)."""
    n = _PICK_TEAMS[sport]
    sd = _MARGIN_ERROR[sport]
    # Basketball has one common diagonal weight. Football applies its full factor later.
    weight = sqrt(DEFAULT_VARIANCE[sport]) if sport == "cbb" else 1.
    team, game = array("d"), array("d")
    draw = Random(_SEED).random
    for _ in range(_PICK_TRIALS * (2 * n - 1) // 2):
        # Random.gauss returns the cosine first and saves the sine for its next call.
        angle = draw() * tau
        radius = sqrt(-2. * log(1. - draw()))
        for z in (cos(angle) * radius, sin(angle) * radius):
            team.append(weight * z)
            game.append(sd * z)
    return team, game


@lru_cache(maxsize=8)
def _football_shocks(factor, width):
    """The same number of open games gives each trial the same starting offset."""
    team, _ = _pick_draws("cfb")
    unpack = struct.Struct(f"{len(factor)}d").unpack_from
    shocks = array("d")
    for start in range(0, width * _PICK_TRIALS, width):
        z = unpack(team, start * team.itemsize)
        shocks.extend(sum(val * z[j] for j, val in row) for row in factor)
    return shocks


@lru_cache(maxsize=16)
def _pick_parameters(sport, cov, probability):
    # A certain matchup consumes no game draw. If one is possible, trial widths
    # can depend on earlier winners, so keep the variable-length simulation.
    if any(p in (0., 1.) for i, row in enumerate(probability) for j, p in enumerate(row) if i != j):
        return None
    factor = _factor(cov)
    if sport == "cbb":
        weight = sqrt(DEFAULT_VARIANCE[sport])
        if any(row != ((i, weight),) for i, row in enumerate(factor)):
            return None
    sd = _MARGIN_ERROR[sport]
    cuts = [[_cutoff(p, cov[a][a] + cov[b][b] - 2. * cov[a][b], sd, 1.)
             for b, p in enumerate(row)] for a, row in enumerate(probability)]
    return factor, cuts


def picked_bracket_odds(field, forced, cov, *, c_team, trials):
    """Replay only open games. A trial consumes one draw per team, then one per open game."""
    sport = field.sport
    n = len(field.teams)
    remaining = len(field.matches) - len(forced)
    params = None
    if (0 < remaining < n <= _PICK_TEAMS[sport] and len(cov) == n
            and c_team == 1. and trials == _PICK_TRIALS):
        params = _pick_parameters(sport, cov, tuple(map(tuple, field.probability)))
    if params is None:
        return correlated_bracket_odds(field, forced, cov, sport_slug=sport, c_team=c_team, trials=trials)

    factor, cuts = params
    width = n + remaining
    # Concurrent first picks must not each build a copy of the same draws.
    with _pick_lock:
        team, game = _pick_draws(sport)
        if sport == "cfb":
            team = _football_shocks(factor, width)

    hits = [[0] * n for _ in field.rounds]
    hits[0] = [trials] * n  # byes
    winners = list(range(n)) + [0] * len(field.matches)
    pending = []
    for node, match in enumerate(field.matches, n):
        row = hits[match.stage]
        if match.stage == 0:
            row[match.left] = row[match.right] = 0
        if node in forced:
            winners[node] = forced[node]
            row[forced[node]] = trials
        else:
            pending.append((match.left, match.right, node, row, len(pending)))

    # Only the transformed football strengths are packed without the game slots.
    strengths = struct.Struct(f"{n}d").unpack_from
    noise = struct.Struct(f"{remaining}d").unpack_from
    stride = (n if sport == "cfb" else width) * team.itemsize
    for trial in range(trials):
        shock = strengths(team, trial * stride)
        errors = noise(game, (trial * width + n) * game.itemsize)
        for left, right, node, row, i in pending:
            a, b = winners[left], winners[right]
            winner = a if shock[a] - shock[b] + errors[i] > cuts[a][b] else b
            winners[node] = winner
            row[winner] += 1
    return [[count / trials for count in row] for row in zip(*hits)]


def correlated_bracket_odds(
    field,
    forced: dict[int, int],
    covariance,
    *,
    sport_slug: str,
    c_team: float = DEFAULT_SCALE,
    trials: int = 8192,
    seed: int = _SEED,
) -> list[list[float]]:
    """Round-by-round advancement odds carrying one shared strength draw per team across rounds."""
    count = len(field.teams)
    num_rounds = len(field.rounds)
    odds = [[1.0] + [0.0] * (num_rounds - 1) for _ in range(count)]
    for match in field.matches:
        if match.stage == 0:
            odds[match.left][0] = odds[match.right][0] = 0.0
    if len(forced) == len(field.matches):
        for node, match in enumerate(field.matches, count):
            odds[forced[node]][match.stage] = 1.0
        return odds
    cov = tuple(tuple(float(x) for x in row) for row in covariance)
    factor = _factor(cov)
    sd = _MARGIN_ERROR[sport_slug]
    scale = sqrt(c_team)
    rng = Random(seed)
    gauss = rng.gauss
    cuts: dict[tuple[int, int], tuple[float, float]] = {}

    def pair_cut(a: int, b: int) -> tuple[float, float]:
        key = (a, b)
        found = cuts.get(key)
        if found is None:
            p = field.probability[a][b]
            v = cov[a][a] + cov[b][b] - 2.0 * cov[a][b]
            found = (p, _cutoff(p, v, sd, c_team))
            cuts[key] = found
        return found

    hits = [[0] * num_rounds for _ in range(count)]
    n = len(cov)
    matches = [(node, match.stage, match.left, match.right, forced.get(node))
               for node, match in enumerate(field.matches, count)]
    for _ in range(trials):
        z = [gauss(0.0, scale) for _ in range(n)]
        shock = [sum(val * z[j] for j, val in row) for row in factor]
        winners = list(range(count)) + [0] * len(matches)
        for node, stage, left_node, right_node, locked in matches:
            if locked is not None:
                winner = locked
            else:
                left = winners[left_node]
                right = winners[right_node]
                p, cut = pair_cut(left, right)
                if p == 1.0:
                    winner = left
                elif p == 0.0:
                    winner = right
                else:
                    winner = left if (shock[left] - shock[right] + gauss(0.0, sd)) > cut else right
            winners[node] = winner
            hits[winner][stage] += 1
    inv = 1.0 / trials
    for t in range(count):
        for stage in range(num_rounds):
            if stage > 0 or odds[t][0] == 0.0:
                odds[t][stage] = hits[t][stage] * inv
    return odds


def simulate_correlated_bracket(field, covariance, *, sport_slug, trials=2048, seed=_SEED,
                                mode="shared", c_team=1., games=(), court_variance=.25, court_covariance=None):
    """A web.render_brackets.Bracket, in covariance order, with optional prior games."""
    teams = tuple(range(len(field.teams)))
    return simulate_correlated_season(games, covariance, sport_slug=sport_slug, trials=trials, seed=seed,
                                      mode=mode, c_team=c_team, postseason=lambda _: (field, teams),
                                      court_variance=court_variance, court_covariance=court_covariance)


def _independent_tail(probabilities, minimum):
    mass = [1.]
    for p in probabilities:
        mass.append(0.)
        for i in range(len(mass)-1, 0, -1):
            mass[i] = (1-p) * mass[i] + p * mass[i-1]
        mass[0] *= 1-p
    return sum(mass[minimum:])


def _race_rows(race, sport, cov, scale, trials, seed):
    games = [Game(g.home, g.away, g.margin) for g in race.pending if g.league and min(g.home, g.away) >= 0]
    if not games:
        return []
    prices = [[] for _ in race.members]
    for g in games:
        p = _win_probability(g.margin, sport_slug=sport)
        prices[g.home].append(p)
        prices[g.away].append(1-p)
    sim = simulate_correlated_season(games, cov, sport_slug=sport, c_team=scale, trials=trials, seed=seed)
    rows = []
    for i, odds in enumerate(prices):
        if len(odds) < 2:
            continue
        minimum = ceil(.75 * len(odds))
        name = f"{race.members[i]['canonical_name']} · {minimum}+ of {len(odds)}"
        rows.append((name, _independent_tail(odds, minimum), sum(sim.win_counts[i][minimum:])))
    return rows


def render_correlated_comparison_panel(con, sport_slug, *, field=None, conference=None, covariance=None,
                                       c_team=None, trials=4096, seed=_SEED):
    """Small unpicked scenario for an explicitly requested comparison.

    Pass an existing web Bracket or the display name of the active conference.
    Without either, use the current bracket. No covariance is persisted in the
    serving schema. The illustrative fallback is labeled in the panel itself.
    """
    from .render_brackets import calculate, load_bracket
    from .simulator_index import load_race

    if sport_slug not in _MARGIN_ERROR or (field is not None and conference is not None):
        return ""
    try:
        if field is None:
            if con is None:
                return ""
            row = con.execute("SELECT sport_id,current_season FROM sports JOIN seasons USING(sport_id) "
                              "WHERE slug=? AND year=current_season", (sport_slug,)).fetchone()
            if row is None:
                return ""
            if conference is not None:
                race = load_race(con, sport_slug, row[0], row[1], conference)
                n = len(race.members)
            else:
                field = load_bracket(con, sport_slug, row[1])
                if field is None:
                    return ""
        if field is not None:
            n = len(field.teams)
        if n < 2:
            return ""
        # Illustrative late-season per-team variance, half the rounded late
        # pair variance. Explicit covariance overrides this sensitivity example.
        variance = DEFAULT_VARIANCE[sport_slug]
        scale = _PREVIEW_SCALE[sport_slug] if c_team is None else c_team
        cov = covariance
        if cov is None:
            cov = [[variance if i == j else 0. for j in range(n)] for i in range(n)]
        if len(cov) != n:
            return ""
        if field is not None:
            if len(field.results) >= len(field.matches) or (
                field.matches and len(field.teams) + len(field.matches) - 1 in field.results
            ):
                return ""
            sim = simulate_correlated_bracket(field, cov, sport_slug=sport_slug,
                                              c_team=scale, trials=trials, seed=seed)
            baseline = calculate(field, {}).odds
            rows = [(team.name, baseline[i][-1], sim.titles[i]) for i, team in enumerate(field.teams)]
            heading = ("Win this bracket from the remaining rounds" if field.results
                       else "Win this bracket from the opening round")
            example = "An underdog that pulls off an upset may also be tougher in the next round."
        else:
            rows = _race_rows(race, sport_slug, cov, scale, trials, seed)
            heading = "Win at least three quarters of the remaining league games"
            example = "A stronger team can string together more wins. A weaker one can slip further."
    except (sqlite3.Error, KeyError, IndexError, ValueError):
        return ""
    if not rows:
        return ""
    rows.sort(key=lambda r: -r[1])
    cells = "".join(f'<tr><th scope="row">{escape(name)}</th><td>{base:.1%}</td><td>{shared:.1%}</td></tr>'
                    for name, base, shared in rows[:5])
    assumption = ("This example assumes the same uncertainty for each team. "
                  if covariance is None else "")
    return (f'<section class="correlated-comparison"><h2>One Season, One Team</h2>'
            '<p>Independent odds start fresh each game. Here each team can be stronger or weaker '
            f'than its rating for the whole run. {example} Each game on its own keeps its original odds.</p>'
            f'<div class="table-scroll"><table><caption>{heading}</caption>'
            '<thead><tr><th scope="col">Team</th><th scope="col">Independent</th>'
            f'<th scope="col">One Season, One Team</th></tr></thead><tbody>{cells}</tbody></table></div>'
            f'<p>Experimental preview from {trials:,} simulations before any picks. {assumption}'
            'Small differences can come from chance. Published odds stay the same.</p></section>')
