#!/usr/bin/env python3
"""Rewrite History: flip one football result and let CORS replay the season.

``sweep`` swaps the final score of every decided FBS-vs-FBS game, one game at a
time, replays that season with the published model and follows the change into
later seasons. ``tipping`` finds how small a change each deciding game needs.
``verify`` checks the page's browser replay against the sweep on every flip.
``render`` writes the data file and counts behind /cfb/rewrite-history. ``all``
runs the four in order. Rerun it after a season is final or the archive's scores
change: the page is a snapshot and the weekly update does not touch it.

    python scripts/rewrite_history.py all --archive data/cfb-archive.sqlite3       # about 45 minutes
    python scripts/rewrite_history.py render --archive data/cfb-archive.sqlite3    # about 30 seconds

The model is never altered. Every number comes from ``cfb.cors_v1.replay_seasons``.
"""
from __future__ import annotations

import argparse
import copy
from dataclasses import dataclass, replace
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import sys
import time
from typing import Any, Iterable, Sequence

if __name__ == "__main__":
    # One math thread per process: the sweep gets its speed from worker processes.
    # The setting only counts if it is in place before numpy loads.
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
    os.environ.setdefault("OMP_NUM_THREADS", "1")

import numpy as np  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cfb.cors_v1 import (  # noqa: E402
    CARRY_TOTAL,
    ENTRANT_PRIOR,
    MODEL_VERSION,
    W_SLOW,
    KalmanState,
    SeasonInput,
    SeasonReplay,
    replay_seasons,
)

DEFAULT_ARCHIVE = ROOT / "data/cfb-archive.sqlite3"
DEFAULT_CACHE = ROOT / ".scratch/rewrite-history-cache"
MAX_WORKERS = 5

# A later season is replayed only while the leftover change could still reach its #1.
# The largest rating change still stored in the carried state bounds how far any
# two teams can drift apart, and CARRY_FADE is a slow estimate of its yearly decay.
# The rule is a search heuristic, so flips found to change a later #1 are a floor.
CARRY_FADE = 0.85
CARRY_MAX_DEPTH = 200  # longer than the archive, so no chain is cut short


def is_fbs_game(game) -> bool:
    return game.home_division.lower() == "fbs" and game.away_division.lower() == "fbs"


def flippable_indices(season: SeasonInput) -> list[int]:
    """Positions of the decided FBS-vs-FBS games. A tie has nothing to flip."""
    return [
        index for index, game in enumerate(season.completed_games)
        if is_fbs_game(game) and game.home_score != game.away_score
    ]


def with_score(season: SeasonInput, index: int, home_score: int, away_score: int) -> SeasonInput:
    """The same season with one game's final score replaced, found by position."""
    games = list(season.completed_games)
    games[index] = replace(games[index], home_score=home_score, away_score=away_score)
    return replace(season, completed_games=tuple(games))


def flip_game(season: SeasonInput, index: int) -> SeasonInput:
    """The canonical flip: the two final scores trade places."""
    game = season.completed_games[index]
    if game.home_score == game.away_score:
        raise ValueError("a tie has nothing to flip")
    return with_score(season, index, game.away_score, game.home_score)


def final_rows(replay: SeasonReplay) -> list[dict[str, Any]]:
    return replay.weekly_rankings[replay.max_completed_week]


def replay_one(
    season: SeasonInput, carried: KalmanState, genesis: int, *, keep: bool = True
) -> tuple[SeasonReplay, KalmanState]:
    """Replay one season from the state the archive carried into it.

    ``replay_seasons`` updates its state in place, so the carried state is copied
    unless the caller gives it up with ``keep=False``.
    """
    state = copy.deepcopy(carried) if keep else carried
    (replay,), state = replay_seasons([season], state=state, genesis_year=genesis)
    return replay, state


def cents(text: str) -> int:
    """A published two-decimal rating as an integer number of hundredths."""
    return int(round(float(text) * 100))


@dataclass
class SeasonBase:
    year: int
    teams: list[str]                 # sorted, the model's own order
    position: dict[str, int]
    rank: np.ndarray                 # final rank by team position
    cors: np.ndarray                 # final CORS in hundredths by team position
    record: list[str]
    top: str
    lead: float                      # #1's margin over #2 in rating points
    flippable: list[int]
    max_week: int


@dataclass
class Baseline:
    genesis: int
    inputs: dict[int, SeasonInput]
    carried: dict[int, KalmanState]  # the state each season starts from
    seasons: dict[int, SeasonBase]
    final_state: KalmanState
    need: dict[int, float]           # see ``_carry_need``
    active: dict[int, frozenset[str]]  # programs that play in this season or a later one

    @property
    def years(self) -> list[int]:
        return sorted(self.inputs)


def _season_base(season: SeasonInput, replay: SeasonReplay) -> SeasonBase:
    teams = sorted(school for school, _ in season.members)
    position = {school: i for i, school in enumerate(teams)}
    rows = final_rows(replay)
    rank = np.zeros(len(teams), dtype=np.int16)
    cors = np.zeros(len(teams), dtype=np.int32)
    record = [""] * len(teams)
    for row in rows:
        i = position[row["school"]]
        rank[i] = row["rank"]
        cors[i] = cents(row["cors"])
        record[i] = row["record"]
    lead = (cents(rows[0]["cors"]) - cents(rows[1]["cors"])) / 100.0 if len(rows) > 1 else 0.0
    return SeasonBase(
        season.year, teams, position, rank, cors, record, rows[0]["school"], lead,
        flippable_indices(season), replay.max_completed_week,
    )


def _carry_need(seasons: dict[int, SeasonBase]) -> dict[int, float]:
    """The smallest leftover change at each season that could still move a #1 there or later."""
    need: dict[int, float] = {}
    running = float("inf")
    for year in sorted(seasons, reverse=True):
        running = min(seasons[year].lead, running / CARRY_FADE)
        need[year] = running
    return need


def build_baseline(inputs: Sequence[SeasonInput], *, keep_replays: bool = False):
    """Replay the archive one season at a time, keeping the state each season starts from."""
    ordered = sorted(inputs, key=lambda s: s.year)
    genesis = ordered[0].year
    state = KalmanState()
    carried: dict[int, KalmanState] = {}
    seasons: dict[int, SeasonBase] = {}
    replays: dict[int, SeasonReplay] = {}
    for season in ordered:
        carried[season.year] = copy.deepcopy(state)
        replay, state = replay_one(season, state, genesis, keep=False)
        seasons[season.year] = _season_base(season, replay)
        if keep_replays:
            replays[season.year] = replay
    active: dict[int, frozenset[str]] = {}
    still: set[str] = set()
    for season in reversed(ordered):
        still.update(school for school, _ in season.members)
        active[season.year] = frozenset(still)
    base = Baseline(genesis, {s.year: s for s in ordered}, carried, seasons, state, _carry_need(seasons), active)
    return (base, replays) if keep_replays else base


def prior_means(state: KalmanState, season: SeasonInput, genesis: int) -> np.ndarray:
    """Preseason means for a season, centered on FBS, as the model seeds them."""
    teams = sorted(school for school, _ in season.members)
    mu = np.zeros(len(teams), dtype=float)
    for i, school in enumerate(teams):
        if school in state.prev_fast:
            gap = season.year - state.last_seen_yr[school]
            if gap == 1:
                mu[i] = CARRY_TOTAL * ((1.0 - W_SLOW) * state.prev_fast[school] + W_SLOW * state.prev_slow[school])
            else:
                mu[i] = (CARRY_TOTAL ** min(gap, 3)) * state.prev_slow[school]
        else:
            mu[i] = 0.0 if season.year == genesis else ENTRANT_PRIOR
    if len(teams):
        mu -= float(np.mean(mu))
    return mu


def carried_reach(state: KalmanState, base_state: KalmanState, schools: Iterable[str]) -> float:
    """An upper bound, in rating points, on how far a carried change can pull two teams apart.

    ``schools`` are the programs that still play in the season ahead or later. A
    program that never returns keeps its changed rating forever without touching anyone.
    """
    biggest = 0.0
    for school in schools:
        if school in state.prev_fast:
            biggest = max(
                biggest,
                abs(state.prev_fast[school] - base_state.prev_fast[school]),
                abs(state.prev_slow[school] - base_state.prev_slow[school]),
            )
    return (
        2.0 * CARRY_TOTAL * biggest
        + 2.0 * abs(state.hfa_est - base_state.hfa_est)
        + abs(state.fcs_mean - base_state.fcs_mean)
        + abs(state.other_mean - base_state.other_mean)
    )


def flip_result(base: Baseline, year: int, flip_number: int) -> dict[str, Any]:
    """Flip one game, replay its season and follow the change forward."""
    season = base.inputs[year]
    info = base.seasons[year]
    replay, state = replay_one(flip_game(season, info.flippable[flip_number]), base.carried[year], base.genesis)
    rank = np.zeros(len(info.teams), dtype=np.int16)
    cors = np.zeros(len(info.teams), dtype=np.int32)
    for row in final_rows(replay):
        i = info.position[row["school"]]
        rank[i] = row["rank"]
        cors[i] = cents(row["cors"])
    out: dict[str, Any] = {
        "rank": rank, "cors": cors, "next_top": -1, "next_lead": 0,
        "prior_spread": np.nan, "post_spread": np.nan, "reach": np.nan, "depth": 0, "later": [],
    }
    depth = 1
    later_year = year + 1
    while later_year in base.inputs and depth <= CARRY_MAX_DEPTH:
        reach = carried_reach(state, base.carried[later_year], base.active[later_year])
        if depth > 1 and reach < base.need[later_year]:
            break
        later = base.inputs[later_year]
        later_info = base.seasons[later_year]
        if depth == 1:
            shift = prior_means(state, later, base.genesis) - prior_means(base.carried[later_year], later, base.genesis)
            out["prior_spread"] = float(shift.max() - shift.min())
            out["reach"] = reach
        replay, state = replay_one(later, state, base.genesis, keep=False)
        rows = final_rows(replay)
        after = np.zeros(len(later_info.teams), dtype=np.int32)
        for row in rows:
            after[later_info.position[row["school"]]] = cents(row["cors"])
        champion = later_info.position[later_info.top]
        lead = int(after[champion] - np.delete(after, champion).max())
        top = later_info.position[rows[0]["school"]]
        if depth == 1:
            moved = after - later_info.cors
            out["post_spread"] = float(moved.max() - moved.min()) / 100.0
            out["next_top"] = top
            out["next_lead"] = lead
        if rows[0]["school"] != later_info.top:
            out["later"].append([later_year, top, lead])
        out["depth"] = depth
        depth += 1
        later_year += 1
    return out


def tipping_profile(
    base: Baseline, year: int, flip_number: int, *, first_only: bool = False
) -> list[list[int]]:
    """Who finishes #1 as the loser of one game is given a point at a time, up to the full swap.

    Returns ``[change, team position]`` for every change in margin at which #1
    changes hands, beginning with the first one that takes it from the real #1.
    Giving the loser twice the margin produces the same margin as the swap, and
    CORS reads nothing from a score but its margin, so the scan ends there.
    """
    season = base.inputs[year]
    info = base.seasons[year]
    index = info.flippable[flip_number]
    game = season.completed_games[index]
    margin = abs(game.home_score - game.away_score)
    holder = info.position[info.top]
    steps: list[list[int]] = []
    for change in range(1, 2 * margin + 1):
        if game.home_score > game.away_score:
            rewritten = with_score(season, index, game.home_score, game.away_score + change)
        else:
            rewritten = with_score(season, index, game.home_score + change, game.away_score)
        replay, _ = replay_one(rewritten, base.carried[year], base.genesis)
        top = info.position[final_rows(replay)[0]["school"]]
        if top != holder:
            steps.append([change, top])
            holder = top
            if first_only:
                break
    return steps


def tipping_point(base: Baseline, year: int, flip_number: int) -> int | None:
    """The smallest change in one game's margin that changes the season's #1, if any up to the swap."""
    steps = tipping_profile(base, year, flip_number, first_only=True)
    return steps[0][0] if steps else None


_BASE: Baseline | None = None


def _set_base(base: Baseline) -> None:
    global _BASE
    _BASE = base


def _run(function, tasks: list, workers: int, base: Baseline):
    """Run tasks and yield results as they finish: in this process for one worker, else in a pool.

    Tasks carry positions only, never game objects, so a worker finds its game in
    its own copy of the baseline. Linux workers are forked and share that baseline
    for free. Elsewhere each worker is handed one copy when it starts.
    """
    _set_base(base)
    if workers == 1 or len(tasks) < 2:
        yield from map(function, tasks)
        return
    method = "fork" if sys.platform.startswith("linux") else None
    context = multiprocessing.get_context(method)
    with context.Pool(workers, initializer=_set_base, initargs=(base,)) as pool:
        yield from pool.imap_unordered(function, tasks)


def _sweep_chunk(task: tuple[int, int, int]) -> tuple[int, int, list[dict[str, Any]]]:
    year, start, stop = task
    assert _BASE is not None
    return year, start, [flip_result(_BASE, year, number) for number in range(start, stop)]


def _tipping_chunk(task: list[tuple[int, int]]) -> list[tuple[int, int, list[list[int]]]]:
    assert _BASE is not None
    return [(year, number, tipping_profile(_BASE, year, number)) for year, number in task]


def archive_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def load_inputs(archive: Path) -> list[SeasonInput]:
    from web.archive import load_cfb_season_inputs

    return load_cfb_season_inputs(archive)


def _season_cache(cache: Path, year: int) -> Path:
    return cache / f"flips-{year}.npz"


def sweep(archive: Path, cache: Path, *, workers: int, years: Iterable[int] | None = None, chunk: int = 12) -> None:
    """Flip every decided FBS-vs-FBS game in the archive and cache what each flip does."""
    cache.mkdir(parents=True, exist_ok=True)
    digest = archive_digest(archive)
    meta_path = cache / "meta.json"
    if meta_path.exists():
        meta = json.loads(meta_path.read_text())
        if meta.get("archive_sha256") != digest or meta.get("model_version") != MODEL_VERSION:
            raise SystemExit(f"{cache} holds a sweep of a different archive or model; remove it first")
    base = build_baseline(load_inputs(archive))
    meta_path.write_text(json.dumps({
        "archive_sha256": digest, "model_version": MODEL_VERSION, "genesis": base.genesis,
        "carry_fade": CARRY_FADE,
    }, indent=1) + "\n")
    sweep_seasons(base, cache, workers=workers, years=years, chunk=chunk)


def sweep_seasons(
    base: Baseline, cache: Path, *, workers: int, years: Iterable[int] | None = None, chunk: int = 12
) -> None:
    """Run the flips for seasons not yet in the cache, one file per season."""
    workers = max(1, min(workers, MAX_WORKERS))
    cache.mkdir(parents=True, exist_ok=True)
    wanted = [y for y in (sorted(years) if years else base.years) if not _season_cache(cache, y).exists()]
    tasks = []
    for year in sorted(wanted, key=lambda y: -len(base.seasons[y].flippable)):
        count = len(base.seasons[year].flippable)
        tasks.extend((year, start, min(start + chunk, count)) for start in range(0, count, chunk))
    total = sum(stop - start for _, start, stop in tasks)
    print(f"sweep: {len(wanted)} seasons, {total} flips, {workers} workers", flush=True)
    pending: dict[int, dict[int, list[dict[str, Any]]]] = {y: {} for y in wanted}
    remaining = {y: len(range(0, len(base.seasons[y].flippable), chunk)) for y in wanted}
    for year in [y for y in wanted if not base.seasons[y].flippable]:
        _save_season(cache, base, year, [])
    if not tasks:
        return
    started = time.time()
    done = 0
    for year, start, results in _run(_sweep_chunk, tasks, workers, base):
        pending[year][start] = results
        remaining[year] -= 1
        done += len(results)
        if remaining[year] == 0:
            ordered = [r for s in sorted(pending[year]) for r in pending[year][s]]
            _save_season(cache, base, year, ordered)
            del pending[year]
            elapsed = time.time() - started
            print(
                f"  {year}: {len(ordered)} flips saved; {done}/{total} done, "
                f"{elapsed:.0f}s elapsed, about {elapsed / done * (total - done):.0f}s left",
                flush=True,
            )


def title_deciders(base: Baseline, cache: Path) -> list[tuple[int, int]]:
    """Every (season, flip) in the cached sweep whose swap changes that season's #1."""
    found = []
    for year in base.years:
        info = base.seasons[year]
        with np.load(_season_cache(cache, year)) as saved:
            rank = saved["rank"]
        if len(rank):
            champion = info.position[info.top]
            found.extend((year, int(number)) for number in np.nonzero(rank[:, champion] != 1)[0])
    return found


def tipping(archive: Path, cache: Path, *, workers: int, chunk: int = 4) -> None:
    """Scan every title-deciding game for how small a change still changes #1, and who takes over."""
    workers = max(1, min(workers, MAX_WORKERS))
    target = cache / "tipping.json"
    base = build_baseline(load_inputs(archive))
    known: dict[str, list[list[int]]] = json.loads(target.read_text()) if target.exists() else {}
    todo = [pair for pair in title_deciders(base, cache) if f"{pair[0]}:{pair[1]}" not in known]
    print(f"tipping: {len(todo)} title-deciding games to scan, {workers} workers", flush=True)
    if todo:
        # Blowouts take the most replays, so they go out first and the pool stays busy to the end.
        todo.sort(key=lambda pair: -_margin(base, *pair))
        tasks = [todo[start:start + chunk] for start in range(0, len(todo), chunk)]
        started = time.time()
        for count, results in enumerate(_run(_tipping_chunk, tasks, workers, base), 1):
            for year, number, steps in results:
                known[f"{year}:{number}"] = steps
            if count % 50 == 0 or count == len(tasks):
                target.write_text(json.dumps(known, sort_keys=True))
                print(f"  {count}/{len(tasks)} chunks, {time.time() - started:.0f}s", flush=True)
    target.write_text(json.dumps(known, sort_keys=True))


def _margin(base: Baseline, year: int, flip_number: int) -> int:
    game = base.inputs[year].completed_games[base.seasons[year].flippable[flip_number]]
    return abs(game.home_score - game.away_score)


def _save_season(cache: Path, base: Baseline, year: int, results: list[dict[str, Any]]) -> None:
    info = base.seasons[year]
    width = len(info.teams)
    later = [[number, *event] for number, r in enumerate(results) for event in r["later"]]
    target = _season_cache(cache, year)
    partial = target.with_suffix(".partial.npz")
    np.savez_compressed(
        partial,
        game_index=np.array(info.flippable, dtype=np.int32),
        rank=np.array([r["rank"] for r in results], dtype=np.int16).reshape(len(results), width),
        cors=np.array([r["cors"] for r in results], dtype=np.int32).reshape(len(results), width),
        next_top=np.array([r["next_top"] for r in results], dtype=np.int16),
        next_lead=np.array([r["next_lead"] for r in results], dtype=np.int32),
        prior_spread=np.array([r["prior_spread"] for r in results], dtype=np.float64),
        post_spread=np.array([r["post_spread"] for r in results], dtype=np.float64),
        reach=np.array([r["reach"] for r in results], dtype=np.float64),
        depth=np.array([r["depth"] for r in results], dtype=np.int16),
        later=np.array(later, dtype=np.int32).reshape(len(later), 4),
    )
    os.replace(partial, target)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("sweep", "tipping", "verify", "render", "all"):
        command = commands.add_parser(name)
        command.add_argument("--archive", type=Path, default=DEFAULT_ARCHIVE)
        command.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
        command.add_argument("--out", type=Path, default=ROOT, help="checkout to write the page files into")
        command.add_argument("--workers", type=int, default=MAX_WORKERS)
        command.add_argument("--years", type=int, nargs="*", help="limit the sweep to these seasons")
    args = parser.parse_args(argv)
    if args.command in ("sweep", "all"):
        sweep(args.archive, args.cache, workers=args.workers, years=args.years)
    if args.command in ("tipping", "all"):
        tipping(args.archive, args.cache, workers=args.workers)
    if args.command in ("verify", "all"):
        from scripts.rewrite_history_page import verify_engine

        print(json.dumps(verify_engine(args.archive, args.cache, workers=args.workers)))
    if args.command in ("render", "all"):
        from scripts.rewrite_history_page import render

        render(args.archive, args.cache, args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
