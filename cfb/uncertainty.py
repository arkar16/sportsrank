"""How sure football CORS is of its own ratings.

CORS fits one joint normal estimate of every team's strength: a mean, which is the
published rating, and a covariance, which it uses to weigh results and then discards.
This module runs the unmodified replay in ``cfb.cors_v1``, keeps that covariance, and
turns it into chances. It never changes a rating.

How far to trust the stated covariance
--------------------------------------
Pregame misses test it. If CORS states a variance V for the gap between two teams, and
the true variance is ``scale * V``, then an average squared miss is
``scale * V + game noise``. One equation cannot separate the two parts. Assuming that
game noise is exactly the model's 15 points would settle it by assumption, and gives a
much smaller scale (``FIXED_NOISE_SCALE``).

A second fact separates them. A rating error carries into a team's next game, while game
noise does not. Misses in back-to-back games would therefore move together, or against
each other, if CORS reacted too little or too much. ``calibrate`` fits both facts at once.
``CALIBRATED_SCALE`` is its answer for 2017-2025, after the 2010-2016 seasons that set
the model's constants, from Week 10 on, when season-ending ratings take shape.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import struct
from types import FunctionType
from typing import Callable, Iterator, Sequence
import zlib

import numpy as np

from . import cors_v1
from .win_probability import win_probability

RAW_SCALE = 1.0
CALIBRATION_YEARS = (2017, 2025)
CALIBRATION_FIRST_WEEK = 10
# Frozen results of ``calibrate`` on the December 24, 2026 archive. A test recomputes them.
CALIBRATED_SCALE = 0.81
CALIBRATED_SCALE_RANGE = (0.64, 1.04)
FIXED_NOISE_SCALE = 0.47

DRAWS = 20_000
SEED = 20261224
PRESEASON_WEEK = -1

_MAGIC = b"CORSCOV1"
_HEADER = struct.Struct("<8sI")
_LAG_WEEKS = 2
_DRAW_BATCH = 2_500


@dataclass(frozen=True)
class PosteriorSnapshot:
    """Every FBS rating at one checkpoint. ``mu`` holds the unrounded published ratings.

    ``cov`` is in the filter's own frame, before ratings are centered on the FBS average.
    Rankings and gaps between teams are the same in either frame.
    """

    year: int
    week: int
    teams: tuple[str, ...]
    mu: np.ndarray
    cov: np.ndarray


@dataclass(frozen=True)
class RankProbabilities:
    p_first: np.ndarray
    rank_p10: np.ndarray
    rank_p50: np.ndarray
    rank_p90: np.ndarray


@dataclass(frozen=True)
class PairwiseChance:
    gap: float
    gap_sd: float
    p_stronger: float
    p_wins_game: float


@dataclass(frozen=True)
class Calibration:
    games: int
    seasons: int
    miss_variance: float
    stated_variance: float
    game_noise_variance: float
    scale: float
    scale_low: float
    scale_high: float
    fixed_noise_scale: float


class _Recorder:
    """Stands in for two functions of one season's replay, and passes both straight through."""

    def __init__(self, keep_weeks: bool, on_week: Callable | None):
        self.keep_weeks = keep_weeks
        self.on_week = on_week
        self.week = PRESEASON_WEEK
        self.cov = None
        self.fit = None
        self.snapshots: dict[int, tuple[tuple[str, ...], np.ndarray, np.ndarray | None]] = {}

    def fit_week(self, mu, cov, observations):
        if self.cov is None:
            self._fill_diagonals(np.diag(cov).copy())
        before = cov.copy() if self.on_week else None
        fitted = cors_v1._fit_week(mu, cov, observations)
        # A week with capped scores is fitted twice. The second fit is the published one.
        # The replay adds idle-week variance to this same array, so later reads stay current.
        self.cov = fitted[1]
        if self.on_week:
            self.fit = (mu, before, observations, fitted[2])
        return fitted

    def ranking_rows(self, teams, conferences, centered, *rest):
        cov = None if self.cov is None else self.cov[:len(teams), :len(teams)].copy()
        if not self.keep_weeks:
            self.snapshots.clear()
        self.snapshots[self.week] = tuple(teams), np.array([centered[t] for t in teams]), cov
        if self.fit is not None:
            self.on_week(self.week, *self.fit)
            self.fit = None
        self.week += 1
        return cors_v1._build_ranking_rows(teams, conferences, centered, *rest)

    def _fill_diagonals(self, diagonal):
        """Before any result counts, teams are independent and gain one innovation per week after Week 0."""
        for week, (teams, mu, cov) in self.snapshots.items():
            if cov is None:
                idle = max(self.week, 0) - max(week, 0)
                self.snapshots[week] = teams, mu, np.diag(
                    diagonal[:len(teams)] - idle * cors_v1.SIGMA_WK ** 2)

    def finish(self, year, final_uncertainty) -> dict[int, PosteriorSnapshot]:
        if self.cov is None:  # No results yet.
            teams = next(iter(self.snapshots.values()))[0]
            self.week -= 1
            self._fill_diagonals(np.array([final_uncertainty[t] ** 2 for t in teams]))
        return {week: PosteriorSnapshot(year, week, *parts) for week, parts in self.snapshots.items()}


def iter_posteriors(
    season_inputs: Sequence[cors_v1.SeasonInput],
    *,
    weekly_years: Sequence[int] = (),
    on_week: Callable | None = None,
) -> Iterator[tuple[cors_v1.SeasonReplay, dict[int, PosteriorSnapshot]]]:
    """Yield each season's official replay with its snapshots by week.

    Only the last week is kept, except for ``weekly_years``. Weeks are -1 for the preseason,
    then 0 and up. ``on_week(year, week, mu, cov, observations, noise)`` sees each week's
    ratings before its results.
    """
    ordered = sorted(season_inputs, key=lambda s: s.year)
    state = None
    replay = cors_v1.replay_seasons
    for season in ordered:
        year = season.year
        recorder = _Recorder(year in weekly_years,
                             None if on_week is None else lambda *args, y=year: on_week(y, *args))
        # Same bytecode and constants, with a private lookup table. The module itself is not patched.
        recorded = FunctionType(
            replay.__code__,
            replay.__globals__ | {"_fit_week": recorder.fit_week, "_build_ranking_rows": recorder.ranking_rows},
            replay.__name__, replay.__defaults__, replay.__closure__)
        recorded.__kwdefaults__ = replay.__kwdefaults__
        (result,), state = recorded([season], state=state, genesis_year=ordered[0].year)
        yield result, recorder.finish(year, result.final_uncertainty)


def _square_root(cov: np.ndarray) -> np.ndarray:
    try:
        return np.linalg.cholesky(cov)
    except np.linalg.LinAlgError:  # Stored float32 values can round a tiny eigenvalue below zero.
        values, vectors = np.linalg.eigh((cov + cov.T) / 2)
        return vectors * np.sqrt(np.clip(values, 0.0, None))


def draw_rank_probabilities(mu, cov, *, scale: float = 1.0, draws: int = DRAWS, seed: int = SEED) -> RankProbabilities:
    """Rank ``draws`` joint samples of every team's strength.

    The band from ``rank_p10`` to ``rank_p90`` holds the middle 80% of a team's ranks.
    """
    result, = rank_probabilities_at(mu, cov, (scale,), draws=draws, seed=seed)
    return result


def rank_probabilities_at(mu, cov, scales, *, draws: int = DRAWS, seed: int = SEED) -> list[RankProbabilities]:
    """``draw_rank_probabilities`` at each scale, drawing the shared random numbers and factor once."""
    mu, cov = np.asarray(mu, dtype=float), np.asarray(cov, dtype=float)
    k = len(mu)
    if cov.shape != (k, k):
        raise ValueError(f"covariance {cov.shape} does not match {k} ratings")
    if any(scale < 0 for scale in scales) or draws < 1:
        raise ValueError("scale cannot be negative and draws must be positive")
    if k == 0:
        empty = np.zeros(0)
        return [RankProbabilities(empty, *(empty.astype(int) for _ in range(3))) for _ in scales]
    rng, root = np.random.default_rng(seed), _square_root(cov).T
    spreads = [math.sqrt(scale) * root for scale in scales]
    counts = np.zeros((len(spreads), k * k), dtype=np.int64)
    for start in range(0, draws, _DRAW_BATCH):  # Batches hold memory down and draw the same numbers.
        noise = rng.standard_normal((min(_DRAW_BATCH, draws - start), k))
        for total, spread in zip(counts, spreads):
            order = np.argsort(-(mu + noise @ spread), axis=1, kind="stable")
            total += np.bincount((order * k + np.arange(k)).ravel(), minlength=k * k)
    results = []
    for total in counts.reshape(-1, k, k):
        reached = np.cumsum(total, axis=1)
        bands = [np.argmax(reached >= math.ceil(share * draws), axis=1) + 1 for share in (0.1, 0.5, 0.9)]
        results.append(RankProbabilities(total[:, 0] / draws, *bands))
    return results


def pairwise_strength_vs_game(mu, cov, i: int, j: int, *, scale: float = 1.0) -> PairwiseChance:
    """Compare "team i is stronger" with "team i wins a neutral-site game".

    The first asks which rating is truly higher. The second adds a game's own luck, and uses
    the site's published win-chance formula, so ``scale`` does not affect it.
    """
    gap = float(mu[i] - mu[j])
    sd = math.sqrt(max(scale * float(cov[i][i] + cov[j][j] - 2 * cov[i][j]), 0.0))
    if sd:
        stronger = 0.5 * (1.0 + math.erf(gap / (sd * math.sqrt(2.0))))
    else:
        stronger = 0.5 if gap == 0 else float(gap > 0)
    return PairwiseChance(gap, sd, stronger, win_probability(gap, sport="football"))


def pack_posterior_snapshot(mu, cov) -> bytes:
    """Compress ratings and the covariance's upper triangle as float32.

    Bytes are grouped by position first, because the leading bytes repeat and compress well.
    """
    mu, cov = np.asarray(mu, dtype=float), np.asarray(cov, dtype=float)
    k = len(mu)
    if cov.shape != (k, k):
        raise ValueError(f"covariance {cov.shape} does not match {k} ratings")
    values = np.concatenate((mu, cov[np.triu_indices(k)])).astype("<f4")
    if not np.isfinite(values).all():
        raise ValueError("ratings and covariance must be finite")
    planes = np.frombuffer(values.tobytes(), dtype=np.uint8).reshape(-1, 4).T
    return _HEADER.pack(_MAGIC, k) + zlib.compress(planes.tobytes(), 9)


def unpack_posterior_snapshot(blob: bytes) -> tuple[np.ndarray, np.ndarray]:
    if len(blob) < _HEADER.size or not blob.startswith(_MAGIC):
        raise ValueError("not a rating posterior snapshot")
    _, k = _HEADER.unpack_from(blob)
    raw = zlib.decompress(blob[_HEADER.size:])
    if len(raw) != 4 * (k + k * (k + 1) // 2):
        raise ValueError("rating posterior snapshot has the wrong length")
    planes = np.frombuffer(raw, dtype=np.uint8).reshape(4, -1)
    values = np.frombuffer(planes.T.tobytes(), dtype="<f4").astype(float)
    cov = np.zeros((k, k))
    cov[np.triu_indices(k)] = values[k:]
    return values[:k], cov + np.triu(cov, 1).T


class _Moments:
    """One season's least-squares sums for the scale and the game noise."""

    def __init__(self):
        self.games = 0
        self.miss = self.stated = 0.0
        self.normal = np.zeros((2, 2))
        self.target = np.zeros(2)
        self.previous = None

    def add(self, rows, values):
        self.normal += rows.T @ rows
        self.target += rows.T @ values

    def week(self, week, mu, cov, observations, noise, first_week):
        home = np.array([o[1] for o in observations])
        away = np.array([o[2] for o in observations])
        fbs = np.array([o[4] for o in observations]) == cors_v1.SIGMA_G ** 2
        miss = np.array([o[3] for o in observations]) - (mu[home] - mu[away])
        cross = cov[:, home] - cov[:, away]
        gaps = cross[home] - cross[away]
        stated = np.diag(gaps)
        gain = np.linalg.solve(gaps + np.diag(noise), cross.T).T
        if week >= first_week and fbs.any():
            self.games += int(fbs.sum())
            self.miss += float((miss[fbs] ** 2).sum())
            self.stated += float(stated[fbs].sum())
            # A squared miss varies about sqrt(2) times as much as a product of two misses.
            self.add(np.column_stack((stated[fbs], np.ones(fbs.sum()))) / math.sqrt(2), miss[fbs] ** 2 / math.sqrt(2))
            if self.previous and week - self.previous[0] <= _LAG_WEEKS:
                _, left, old_gain, old_home, old_away, old_fbs, old_miss = self.previous
                shared = ((home[:, None] == old_home) | (home[:, None] == old_away)
                          | (away[:, None] == old_home) | (away[:, None] == old_away))
                now, then = np.nonzero(shared & fbs[:, None] & old_fbs)
                if len(now):
                    # What the last update left behind, seen from this week's games: the part that
                    # grows with rating error, less the part that grows with game noise.
                    error = (left[home] - left[away])[now, then]
                    luck = (old_gain[home] - old_gain[away])[now, then]
                    self.add(np.column_stack((error, -luck)), miss[now] * old_miss[then])
        self.previous = week, cross - gain @ gaps, gain, home, away, fbs, miss


def calibrate(
    season_inputs: Sequence[cors_v1.SeasonInput],
    *,
    years: tuple[int, int] = CALIBRATION_YEARS,
    first_week: int = CALIBRATION_FIRST_WEEK,
    resamples: int = 2000,
    seed: int = SEED,
) -> Calibration:
    """Fit the covariance scale and the game noise to pregame misses, resampling whole seasons for the range."""
    seasons = {year: _Moments() for year in range(years[0], years[1] + 1)}

    def on_week(year, week, *fit):
        if year in seasons:
            seasons[year].week(week, *fit, first_week)

    for _ in iter_posteriors([s for s in season_inputs if s.year <= years[1]], on_week=on_week):
        pass
    used = [m for m in seasons.values() if m.games]
    if not used:
        raise ValueError(f"no football games to calibrate in {years[0]}-{years[1]}")
    normal, target = np.array([m.normal for m in used]), np.array([m.target for m in used])
    scale, game_noise = np.linalg.solve(normal.sum(axis=0), target.sum(axis=0))
    picks = np.random.default_rng(seed).integers(0, len(used), (resamples, len(used)))
    resampled = np.linalg.solve(normal[picks].sum(axis=1), target[picks].sum(axis=1)[..., None])[:, 0, 0]
    games = sum(m.games for m in used)
    miss, stated = sum(m.miss for m in used) / games, sum(m.stated for m in used) / games
    low, high = np.percentile(resampled, (2.5, 97.5))
    return Calibration(games, len(used), miss, stated, float(game_noise), float(scale), float(low), float(high),
                       (miss - cors_v1.SIGMA_G ** 2) / stated)
