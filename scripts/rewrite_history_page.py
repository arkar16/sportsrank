"""Build both replay tools' season files and counts from the archive and the cached sweep."""
from __future__ import annotations

import base64
from collections import Counter
import hashlib
import json
from pathlib import Path
import pprint
import shutil
import struct
import subprocess
from typing import Any, Sequence

import numpy as np

from cfb.cors_v1 import MODEL_VERSION
from scripts.rewrite_history import Baseline, SeasonBase, build_baseline

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "website/cfb/assets/rewrite-history-engine.js"
ENGINE_CHECK = Path(__file__).with_name("rewrite_history_check.js")
DATA_FILE = "website/cfb/assets/rewrite-history-data.js"
REPLAY_DIR = "website/cfb/assets/replay"
# A module and not JSON: the data publisher packages only Python files from web/.
FACTS_FILE = "web/rewrite_history_facts.py"
DIVISION_CODES = {"fbs": 0, "fcs": 1}


def carried_state(base: Baseline, year: int) -> dict[str, Any]:
    """What the archive carried into a season, for that season's teams in the model's order."""
    state = base.carried[year]
    teams = base.seasons[year].teams
    known = [school in state.prev_fast for school in teams]
    return {
        "fast": [state.prev_fast[school] if has else 0.0 for school, has in zip(teams, known)],
        "slow": [state.prev_slow[school] if has else 0.0 for school, has in zip(teams, known)],
        "variance": [state.prev_var[school] if has else 0.0 for school, has in zip(teams, known)],
        # Zero marks a program with no history. Otherwise the last season it played.
        "seen": [state.last_seen_yr[school] if has else 0 for school, has in zip(teams, known)],
        "fcsMean": state.fcs_mean,
        "fcsVar": state.fcs_var,
        "otherMean": state.other_mean,
        "otherVar": state.other_var,
        "hfa": state.hfa_est,
        "hfaN": state.hfa_n,
    }


def program_ids(base: Baseline) -> dict[str, int]:
    """One number per FBS program, so a rewritten rating can follow it from season to season."""
    ids: dict[str, int] = {}
    for year in base.years:
        for school in base.seasons[year].teams:
            ids.setdefault(school, len(ids))
    return ids


def engine_season(base: Baseline, year: int, ids: dict[str, int] | None = None) -> dict[str, Any]:
    """One season in the plain shape the page engine replays."""
    season = base.inputs[year]
    info = base.seasons[year]
    ids = ids if ids is not None else program_ids(base)
    games = []
    for index, game in enumerate(season.completed_games):
        games.append({
            "i": index,
            "week": game.week,
            "home": info.position.get(game.home_team, -1) if game.home_division.lower() == "fbs" else -1,
            "away": info.position.get(game.away_team, -1) if game.away_division.lower() == "fbs" else -1,
            "hd": DIVISION_CODES.get(game.home_division.lower(), 2),
            "ad": DIVISION_CODES.get(game.away_division.lower(), 2),
            "hs": game.home_score,
            "as": game.away_score,
            "neutral": bool(game.neutral_site),
        })
    return {
        "year": year,
        "genesis": base.genesis,
        "k": len(info.teams),
        "names": info.teams,
        "ids": [ids[school] for school in info.teams],
        "state": carried_state(base, year),
        "maxWeek": info.max_week,
        "games": games,
    }


def node_binary() -> str | None:
    return shutil.which("node")


def run_engine(payload: dict[str, Any], *, node: str | None = None) -> Any:
    """Run ``rewrite_history_check.js`` on a JSON payload and return what it reports."""
    node = node or node_binary()
    if not node:
        raise RuntimeError("node is not installed")
    done = subprocess.run(
        [node, str(ENGINE_CHECK)],
        input=json.dumps(payload), capture_output=True, text=True, check=False,
    )
    if done.returncode != 0:
        raise RuntimeError(f"engine check failed: {done.stderr.strip()[:2000]}")
    return json.loads(done.stdout)


def engine_digest() -> str:
    """A fingerprint of the page's replay code, so a stored check is never credited to other code."""
    digest = hashlib.sha256()
    for path in (ENGINE, ENGINE_CHECK):
        digest.update(path.read_bytes())
    return digest.hexdigest()


def pack_floats(values: Sequence[float]) -> str:
    """Doubles as base64 so the page starts from the exact numbers the model carried."""
    return base64.b64encode(struct.pack(f"<{len(values)}d", *values)).decode("ascii")


def margin_band(margin: int) -> int:
    """Within a field goal, within one score, or a wider win on its own margin."""
    return 0 if margin <= 3 else 1 if margin <= 8 else margin


def page_order(deciders: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Close games first, with every season taking one turn in a margin band before any takes a second.

    Inside a band, a new #1 that is clearly ahead goes before a dead heat, then a game that
    changes #1 on a one-point win for the loser, then one the real #1 was not playing in.
    """
    def interest(d):
        return (
            margin_band(d["margin"]), d["level_with"] >= 0, not d["by_one"],
            d["kind"] not in (CHALLENGER_PLAYED, NEITHER_PLAYED), d["margin"], -d["year"], d["week"], d["game_index"],
        )

    turns: Counter[tuple[int, int]] = Counter()

    def turn(d):
        band = margin_band(d["margin"])
        turns[band, d["year"]] += 1
        return band, turns[band, d["year"]]

    return sorted(sorted(deciders, key=interest), key=turn)


def holder_after(steps: list[list[int]], change: int, champion: int) -> int:
    """Who is #1 once the loser has been given ``change`` points, from a tipping scan."""
    holder = champion
    for size, top in steps:
        if size > change:
            break
        holder = top
    return holder


# A title-deciding game is sorted into one of four kinds by who was on the field.
HEAD_TO_HEAD, CHAMPION_PLAYED, CHALLENGER_PLAYED, NEITHER_PLAYED = range(4)
KIND_NAMES = ("head_to_head", "number_one_played", "new_number_one_played", "neither_played")


def load_sweep(cache: Path, base: Baseline) -> dict[int, dict[str, np.ndarray]]:
    sweep = {}
    for year in base.years:
        path = cache / f"flips-{year}.npz"
        if not path.exists():
            raise SystemExit(f"{path} is missing; run the sweep first")
        with np.load(path) as saved:
            sweep[year] = {key: saved[key] for key in saved.files}
        if list(sweep[year]["game_index"]) != base.seasons[year].flippable:
            raise SystemExit(f"{path} does not match this archive")
    return sweep


def game_sides(info: SeasonBase, game) -> tuple[str, str, int, int]:
    """Winner, loser and their scores for a decided game."""
    if game.home_score > game.away_score:
        return game.home_team, game.away_team, game.home_score, game.away_score
    return game.away_team, game.home_team, game.away_score, game.home_score


def analyze(
    base: Baseline, sweep: dict[int, dict[str, np.ndarray]], tipping: dict[str, list[list[int]]]
) -> dict[str, Any]:
    """Turn the raw sweep into title-deciding games, season tallies and aftershocks.

    ``tipping`` maps ``"year:flip"`` to the scan from ``tipping_profile``. A game
    without one is judged on the full swap, which is always a change that works.
    """
    last_year = base.years[-1]
    final_years = [y for y in base.years if base.inputs[y].is_final]
    deciders: list[dict[str, Any]] = []
    seasons: dict[int, dict[str, Any]] = {}
    aftershocks: list[dict[str, Any]] = []
    flips_tested = 0
    bound_checked = bound_broken = 0
    for year in base.years:
        info = base.seasons[year]
        season = base.inputs[year]
        saved = sweep[year]
        rank, cors = saved["rank"], saved["cors"]
        champion = info.position[info.top]
        order = np.argsort(info.rank)
        lead_after = np.zeros(len(info.flippable), dtype=np.int32)
        moved = np.zeros(len(info.flippable), dtype=np.int32)
        new_tops = np.full(len(info.flippable), -1, dtype=np.int32)
        counts = [0, 0, 0, 0]
        later_by_flip: dict[int, list[list[int]]] = {}
        for number, later_year, top, lead in saved["later"].tolist():
            later_by_flip.setdefault(number, []).append([later_year, top, lead])
        for number, index in enumerate(info.flippable):
            game = season.completed_games[index]
            home, away = info.position[game.home_team], info.position[game.away_team]
            after_rank, after_cors = rank[number], cors[number]
            rest = np.delete(after_cors, champion)
            lead_after[number] = int(after_cors[champion]) - int(rest.max())
            changed = after_rank != info.rank
            moved[number] = int(changed.sum()) - int(changed[home]) - int(changed[away])
            new_top = int(np.argmin(after_rank))
            if new_top != champion:
                new_tops[number] = new_top
            winner, loser, winner_score, loser_score = game_sides(info, game)
            margin = winner_score - loser_score
            common = {
                "year": year, "week": game.week, "game_index": index, "flip_number": number,
                "winner": winner, "loser": loser, "winner_score": winner_score, "loser_score": loser_score,
                "margin": margin, "neutral": bool(game.neutral_site), "home": game.home_team,
            }
            if after_rank[champion] != 1 and season.is_final:
                playing = {home, away}
                if champion in playing and new_top in playing:
                    kind = HEAD_TO_HEAD
                elif champion in playing:
                    kind = CHAMPION_PLAYED
                elif new_top in playing:
                    kind = CHALLENGER_PLAYED
                else:
                    kind = NEITHER_PLAYED
                counts[kind] += 1
                steps = tipping.get(f"{year}:{number}") or [[2 * margin, new_top]]
                if steps[-1][1] != new_top:
                    raise SystemExit(f"the tipping scan and the sweep disagree on {year} flip {number}")
                # The smallest change that takes #1 away, who gets it, and the lead that erases.
                tip, tip_top = int(steps[0][0]), int(steps[0][1])
                erased = int(info.cors[champion]) - int(info.cors[tip_top])
                new_lead = int(after_cors[new_top]) - int(np.delete(after_cors, new_top).max())
                # Level on the published rating means the ranking's tiebreak put the new #1 first.
                level_with = int(np.nonzero(after_rank == 2)[0][0]) if new_lead == 0 else -1
                deciders.append({
                    **common,
                    "old": info.top, "new": info.teams[new_top], "kind": kind,
                    "old_position": champion, "new_position": new_top,
                    "overturned": int(info.cors[champion]) - int(info.cors[new_top]),
                    "new_lead": new_lead, "level_with": level_with,
                    "old_rank_after": int(after_rank[champion]),
                    "new_rank_before": int(info.rank[new_top]),
                    "tip": tip, "tip_position": tip_top, "tip_team": info.teams[tip_top], "erased": erased,
                    "by_one": holder_after(steps, margin + 1, champion) != champion,
                })
            events = [
                event for event in later_by_flip.get(number, [])
                if base.inputs[event[0]].is_final
            ]
            if events and season.is_final:
                aftershocks.append({
                    **common,
                    "own": bool(after_rank[champion] != 1),
                    "events": [
                        {
                            "year": later_year,
                            "old": base.seasons[later_year].top,
                            "new": base.seasons[later_year].teams[top],
                            "new_position": top,
                            "lead": lead,
                        }
                        for later_year, top, lead in events
                    ],
                })
        if season.is_final:
            flips_tested += len(info.flippable)
        if year != last_year and len(info.flippable):
            checked = ~np.isnan(saved["reach"])
            bound_checked += int(checked.sum())
            bound_broken += int((saved["post_spread"][checked] > saved["reach"][checked] + 0.021).sum())
        seasons[year] = {
            "flips": len(info.flippable), "kinds": counts, "lead_after": lead_after, "moved": moved,
            "new_top": new_tops, "champion": champion, "second": int(order[1]) if len(order) > 1 else 0,
            "deepest": int(saved["depth"].max()) if len(info.flippable) else 0,
        }
    deciders = page_order(deciders)
    for place, decider in enumerate(deciders, 1):
        decider["place"] = place
    decided_years = sorted({d["year"] for d in deciders})
    return {
        "final_years": final_years,
        "deciders": deciders,
        "seasons": seasons,
        "aftershocks": aftershocks,
        "flips_tested": flips_tested,
        "decided_years": decided_years,
        "without_champion": sum(d["kind"] in (CHALLENGER_PLAYED, NEITHER_PLAYED) for d in deciders),
        "carry_bound": {"checked": bound_checked, "broken": bound_broken},
    }


def pack_season(base: Baseline, year: int, tally: dict[str, Any], name_id) -> dict[str, Any]:
    """One season as the page stores it: teams, the model's starting point, games and flip results."""
    season = base.inputs[year]
    info = base.seasons[year]
    state = carried_state(base, year)
    local = dict(info.position)
    extras: list[str] = []
    rows: list[int] = []
    for game in season.completed_games:
        ids = []
        for team in (game.home_team, game.away_team):
            if team not in local:
                local[team] = len(info.teams) + len(extras)
                extras.append(team)
            ids.append(local[team])
        flags = (
            int(bool(game.neutral_site))
            | DIVISION_CODES.get(game.home_division.lower(), 2) << 1
            | DIVISION_CODES.get(game.away_division.lower(), 2) << 3
        )
        rows.extend([game.week, ids[0], ids[1], game.home_score, game.away_score, flags])
    flips: list[int] = []
    for lead, moved, new_top in zip(tally["lead_after"], tally["moved"], tally["new_top"]):
        flips.extend([int(lead), int(moved), int(new_top)])
    return {
        "y": year,
        "fin": int(season.is_final),
        "mw": info.max_week,
        "t": [name_id(name) for name in info.teams],
        "x": [name_id(name) for name in extras],
        "seed": pack_floats([
            *state["fast"], *state["slow"], *state["variance"], state["fcsMean"], state["fcsVar"],
            state["otherMean"], state["otherVar"], state["hfa"], state["hfaN"],
        ]),
        # Seasons since each team last played: 1 for nearly everyone, 0 for a program with no history.
        "away": [year - seen if seen else 0 for seen in state["seen"]],
        "g": rows,
        "c": [int(v) for v in info.cors],
        "f": flips,
        "k": tally["kinds"],
        "lead": int(round(info.lead * 100)),
        "top": tally["champion"],
        "second": tally["second"],
    }


def page_data(base: Baseline, analysis: dict[str, Any]) -> dict[str, Any]:
    names: dict[str, int] = {}

    def name_id(name: str) -> int:
        return names.setdefault(name, len(names))

    place = {year: i for i, year in enumerate(base.years)}
    seasons = [pack_season(base, year, analysis["seasons"][year], name_id) for year in base.years]
    live = [year for year in base.years if not base.inputs[year].is_final]
    return {
        "meta": {
            "model": MODEL_VERSION,
            "first": base.years[0],
            "lastFinal": analysis["final_years"][-1],
            "finalSeasons": len(analysis["final_years"]),
            "live": {"year": live[-1], "week": base.seasons[live[-1]].max_week} if live else None,
            "flips": analysis["flips_tested"],
        },
        "names": list(names),
        "seasons": seasons,
        "dec": [
            [
                place[d["year"]], d["game_index"], d["new_position"], d["kind"], d["erased"],
                d["new_rank_before"], d["tip"], d["tip_position"], d["level_with"],
            ]
            for d in analysis["deciders"]
        ],
        "aft": [
            [
                place[a["year"]], a["game_index"], int(a["own"]),
                [[place[e["year"]], e["new_position"], e["lead"]] for e in a["events"]],
            ]
            for a in analysis["aftershocks"]
        ],
    }


def check_page_engine(base: Baseline, sweep: dict[int, dict[str, np.ndarray]], analysis: dict[str, Any]) -> dict[str, int]:
    """Replay every season, every title-deciding flip and every aftershock with the page's engine."""
    place = {year: i for i, year in enumerate(base.years)}
    ids = program_ids(base)
    flips = []
    for d in analysis["deciders"]:
        game = base.inputs[d["year"]].completed_games[d["game_index"]]
        flips.append({
            "season": place[d["year"]],
            "scores": {str(d["game_index"]): [game.away_score, game.home_score]},
            "full": True,
        })
    for a in analysis["aftershocks"]:
        game = base.inputs[a["year"]].completed_games[a["game_index"]]
        flips.append({
            "season": place[a["year"]],
            "scores": {str(a["game_index"]): [game.away_score, game.home_score]},
            "chain": max(event["year"] for event in a["events"]) - a["year"],
        })
    got = run_engine({"seasons": [engine_season(base, year, ids) for year in base.years], "flips": flips})
    teams = 0
    for year, result in zip(base.years, got["baseline"]):
        info = base.seasons[year]
        if result["cors"] != [int(v) for v in info.cors] or result["rank"] != [int(v) for v in info.rank]:
            raise SystemExit(f"the page engine disagrees with the model on the {year} final ranking")
        if result["record"] != info.record:
            raise SystemExit(f"the page engine disagrees with the model on {year} records")
        teams += len(info.teams)
    results = iter(got["flips"])
    for d in analysis["deciders"]:
        result = next(results)
        saved = sweep[d["year"]]
        if (
            result["cors"] != [int(v) for v in saved["cors"][d["flip_number"]]]
            or result["rank"] != [int(v) for v in saved["rank"][d["flip_number"]]]
        ):
            raise SystemExit(f"the page engine disagrees with the model on a {d['year']} flip")
    for a in analysis["aftershocks"]:
        result = next(results)
        events = {event["year"]: event for event in a["events"]}
        for step, later in enumerate(result["later"], 1):
            later_year = a["year"] + step
            if not base.inputs[later_year].is_final:
                continue
            info = base.seasons[later_year]
            expected = events[later_year]["new_position"] if later_year in events else info.position[info.top]
            if later["top"] != expected or (later_year in events and later["lead"] != events[later_year]["lead"]):
                raise SystemExit(
                    f"the page engine disagrees with the model on what a {a['year']} flip does to {later_year}"
                )
    return {"team_seasons": teams, "flips": len(analysis["deciders"]), "aftershocks": len(analysis["aftershocks"])}


def verify_engine(archive: Path, cache: Path, *, workers: int = 5) -> dict[str, int]:
    """Compare the page engine with the cached Python sweep on every flip and the season after it."""
    from concurrent.futures import ThreadPoolExecutor

    from scripts.rewrite_history import archive_digest, load_inputs

    base = build_baseline(load_inputs(archive))
    sweep = load_sweep(cache, base)
    ids = program_ids(base)

    def one(year: int) -> tuple[int, int, int]:
        info = base.seasons[year]
        season = base.inputs[year]
        follows = year + 1 in base.inputs
        flips = []
        for index in info.flippable:
            game = season.completed_games[index]
            flips.append({
                "season": 0, "scores": {str(index): [game.away_score, game.home_score]}, "chain": int(follows),
            })
        seasons = [engine_season(base, year, ids)] + ([engine_season(base, year + 1, ids)] if follows else [])
        got = run_engine({"seasons": seasons, "flips": flips})
        wrong = wrong_next = 0
        saved = sweep[year]
        for number, result in enumerate(got["flips"]):
            if (
                result["cors"] != [int(v) for v in saved["cors"][number]]
                or result["rank"] != [int(v) for v in saved["rank"][number]]
            ):
                wrong += 1
            if follows and (
                result["later"][0]["top"] != int(saved["next_top"][number])
                or result["later"][0]["lead"] != int(saved["next_lead"][number])
            ):
                wrong_next += 1
        return len(flips), wrong, wrong_next

    with ThreadPoolExecutor(max_workers=max(1, min(workers, 5))) as pool:
        results = list(pool.map(one, base.years))
    report = {
        "flips": sum(count for count, _, _ in results),
        "mismatches": sum(wrong for _, wrong, _ in results),
        "next_season_mismatches": sum(wrong for _, _, wrong in results),
        "seasons": len(results),
        "archive_sha256": archive_digest(archive),
        "engine_sha256": engine_digest(),
    }
    (cache / "verify.json").write_text(json.dumps(report, indent=1) + "\n")
    return report


def data_script(data: dict[str, Any]) -> str:
    """The page's data as a script, because Firebase Hosting serves .js files and skips .json."""
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return f"window.RH_DATA={text};\n"


def write_replay_assets(out: Path, data: dict[str, Any]) -> tuple[str, str]:
    """Ship the selected season inline, with one shared, immutable file per other season."""
    folder = out / REPLAY_DIR
    folder.mkdir(parents=True, exist_ok=True)

    def write(name: str, text: str) -> str:
        content = text.encode("utf-8")
        digest = base64.urlsafe_b64encode(hashlib.sha256(content).digest()).decode().rstrip("=")
        filename = f"{name}-{digest}.js"
        (folder / filename).write_bytes(content)
        return digest

    # Only the games in these two lists are needed before a season is opened in the lab.
    seasons = data["seasons"]
    games: list[dict[int, list[int]]] = [{} for _ in seasons]
    for si, gi, *_ in data["dec"] + data["aft"]:
        games[si][gi] = seasons[si]["g"][gi * 6:gi * 6 + 6]

    first = data["dec"][0][0] if data["dec"] else next(
        i for i, s in enumerate(seasons) if s["y"] == data["meta"]["lastFinal"]
    )
    poll, history = [], []
    for i, raw in enumerate(seasons):
        # Group like values so separate downloads still compress as well as the whole archive.
        # A JS array literal is also safe to read as data with fetch, without executing code.
        packed = {**raw, "g": [raw["g"][j::6] for j in range(6)], "f": [raw["f"][j::3] for j in range(3)]}
        digest = write(str(raw["y"]), json.dumps([packed], separators=(",", ":")) + "\n")
        entry = {"y": raw["y"], "fin": raw["fin"], "hash": digest}
        poll.append(raw if i == len(seasons) - 1 else entry)
        history.append(raw if i == first else {
            **entry, **{k: raw[k] for k in ("t", "k", "lead", "top", "second")},
            "games": games[i], "flips": len(raw["f"]) // 3, "closest": min(raw["f"][::3], default=None),
        })

    mixer = {"meta": data["meta"], "names": data["names"], "seasons": poll}
    pm = write("poll-mixer", data_script(mixer))
    rh = write("rewrite-history", data_script({**data, "seasons": history}))
    return f"replay/poll-mixer-{pm}.js", f"replay/rewrite-history-{rh}.js"


def build(
    base: Baseline,
    sweep: dict[int, dict[str, np.ndarray]],
    tipping: dict[str, list[list[int]]],
    *,
    all_flips_checked: int = 0,
    built: str = "",
    archive: str = "",
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """The page's data, the counts its text quotes and the analysis behind both."""
    analysis = analyze(base, sweep, tipping)
    checked = check_page_engine(base, sweep, analysis)
    flips = f"all {all_flips_checked:,} flips" if all_flips_checked else f"all {checked['flips']:,} flips that change #1"
    data = page_data(base, analysis)
    meta = data["meta"]
    facts = {
        "model": MODEL_VERSION,
        "built": built,
        "archive": archive,
        "first": meta["first"],
        "last_final": meta["lastFinal"],
        "final_seasons": meta["finalSeasons"],
        "live": meta["live"],
        "flips": analysis["flips_tested"],
        "deciders": len(analysis["deciders"]),
        "seasons_with": len(analysis["decided_years"]),
        "without": analysis["without_champion"],
        "dead_heats": sum(d["level_with"] >= 0 for d in analysis["deciders"]),
        "aftershocks": len(analysis["aftershocks"]),
        "verified": (
            f"The browser replay was checked against the CORS model on {checked['team_seasons']:,} team seasons "
            f"and {flips}. Every rank and rating matched."
        ),
    }
    return data, facts, analysis


def facts_module(facts: dict[str, Any], poll_data: str, rewrite_data: str) -> str:
    return (
        '"""Counts quoted by the Rewrite History pages. Written by scripts/rewrite_history.py render."""\n\n'
        f'POLL_DATA = "{poll_data}"\n'
        f'REWRITE_DATA = "{rewrite_data}"\n\n'
        f"FACTS = {pprint.pformat(facts, sort_dicts=False, width=110)}\n"
    )


def render(archive: Path, cache: Path, out: Path) -> dict[str, Any]:
    """Write the data file and the counts module from the cached sweep."""
    from datetime import date

    from scripts.rewrite_history import archive_digest, load_inputs

    if not node_binary():
        raise SystemExit("node is needed to check the page engine against the model")
    digest = archive_digest(archive)
    meta = json.loads((cache / "meta.json").read_text())
    if meta.get("archive_sha256") != digest or meta.get("model_version") != MODEL_VERSION:
        raise SystemExit(f"{cache} holds a sweep of a different archive or model")
    base = build_baseline(load_inputs(archive))
    sweep = load_sweep(cache, base)
    tipping_path = cache / "tipping.json"
    tipping = json.loads(tipping_path.read_text()) if tipping_path.exists() else {}
    all_flips = 0
    verify_path = cache / "verify.json"
    if verify_path.exists():
        report = json.loads(verify_path.read_text())
        if (
            report.get("archive_sha256") == digest
            and report.get("engine_sha256") == engine_digest()
            and report.get("mismatches") == 0
            and report.get("next_season_mismatches") == 0
        ):
            all_flips = int(report["flips"])
    today = date.today()
    data, facts, analysis = build(
        base, sweep, tipping, all_flips_checked=all_flips, built=f"{today:%B} {today.day}, {today.year}",
        archive=digest[:12],
    )
    missing = [d for d in analysis["deciders"] if f"{d['year']}:{d['flip_number']}" not in tipping]
    if missing:
        raise SystemExit(f"{len(missing)} title-deciding games have no tipping point; run the tipping stage")
    scripts = write_replay_assets(out, data)
    # Retain the complete snapshot for pages cached before the split and offline parity checks.
    (out / DATA_FILE).write_text(data_script(data), encoding="utf-8")
    (out / FACTS_FILE).write_text(facts_module(facts, *scripts), encoding="utf-8")
    print(json.dumps(facts))
    print(f"carry bound: {analysis['carry_bound']}")
    print(f"wrote {out / REPLAY_DIR}, {out / DATA_FILE} and {out / FACTS_FILE}")
    return analysis
