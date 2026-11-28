"""Paired, offline walk-forward CORS experiments for #100 and #102.

Run with OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1. Only the two v3 SQLite
archives supply data. The installed production filters supply the equations.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass, field, replace
from datetime import datetime, time
import json
import math
import os
from pathlib import Path
import sys
from types import FunctionType
from zoneinfo import ZoneInfo
import zlib

# Set these before the first NumPy import when invoked as a script.
if __name__ == "__main__":
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    os.environ["OMP_NUM_THREADS"] = "1"
ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

import numpy as np
import pandas as pd

from cbb import cors_v1 as basketball
from cbb.replay import _iso_utc, _previous_monday
from cbb.source import latest_start
from cfb import cors_v1 as football
from web.archive import expand_start, load_cfb_season_inputs
from scripts.evaluate_full_excitement_coverage import archive, basketball_ledger, fingerprints, md_table

DATA = ROOT / "data"
REPORT = ROOT / "docs/evidence/2026-11-cors-v12-benchmarks.md"
EASTERN = ZoneInfo("America/New_York")
PUBLISHED = "Archived v1.1.0"
CONTROL = "Replay v1.1.0"
CBB = (CONTROL, "Mismatch", "Court", "Combined")
CFB = (CONTROL, "Stage", "Prior", "FCS +14")


def variant(function, **settings):
    """Bind a frozen equation to private experiment settings, without patching its module.

    The production filters intentionally expose no tuning API. Copying only the
    function's global lookup table keeps the same bytecode, defaults and closure.
    Fail if a changed production function no longer reads an experiment setting.
    """
    if not settings.keys() <= set(function.__code__.co_names):
        raise ValueError(f"Unrecognized experiment setting for {function.__qualname__}")
    specialized = FunctionType(function.__code__, function.__globals__ | settings,
                               function.__name__, function.__defaults__, function.__closure__)
    specialized.__kwdefaults__ = function.__kwdefaults__
    return specialized


@dataclass
class Run:
    # CBB keys are archive row IDs. CFB uses season, week, oriented teams and venue.
    margins: dict = field(default_factory=dict)
    win_impacts: dict = field(default_factory=dict)
    fcs_strength: dict = field(default_factory=dict)


def football_key(year, week, home, away, neutral):
    return year, week, home, away, bool(neutral)


def stage_spread(week, home_team, away_team, neutral_site, home_rating, away_rating, site_hfa):
    scale = 1 - .08 * math.exp(-week / 4)
    return football._format_spread_row(week, home_team, away_team, neutral_site,
                                       scale * home_rating, scale * away_rating, site_hfa)


def replay_football(seasons, model, first_year):
    settings = {
        CONTROL: {}, "Stage": {"_format_spread_row": stage_spread},
        "Prior": {"W_SLOW": .60, "CARRY_TOTAL": .92, "SIGMA_OFF": 8.5},
        "FCS +14": {"FCS_MARGIN_HEADROOM": 14.},
    }
    result = Run()

    def collect(*, year, weekly_spreads, game_impacts, fcs_rating_end, **_):
        # Consume each season as the filter emits it. Avoid retaining 130 years
        # of formatted standings and other unused page data for every variant.
        if year < first_year:
            return
        result.fcs_strength[year] = fcs_rating_end
        for week, rows in weekly_spreads.items():
            for row in rows:
                key = football_key(year, week, row["home_team"], row["away_team"], row["neutral_site"] == "True")
                if key in result.margins:
                    raise ValueError(f"Ambiguous FBS fixture {key}")
                result.margins[key] = float(row["home_margin"])
        for g, impacts in game_impacts.items():
            if g.home_score == g.away_score:
                continue
            winner = g.home_team if g.home_score > g.away_score else g.away_team
            if winner in impacts:
                key = football_key(year, g.week, g.home_team, g.away_team, g.neutral_site)
                result.win_impacts[key] = impacts[winner]

    variant(football.replay_seasons, **settings[model], SeasonReplay=collect)(seasons)
    return result


def mismatch_information(node_mean, residual, margin_weight, final_margin, pregame_spread):
    # Inflate the effective margin-observation variance after the robust weight
    # is evaluated. Keep ADR-0031's winner likelihood and mixture share intact.
    inflation = 1 + (pregame_spread / 30.) ** 2
    return basketball._mixed_information(node_mean, residual, margin_weight / inflation,
                                         final_margin, pregame_spread)


@dataclass
class BasketballInputs:
    seasons: list
    keys: dict
    tiers: dict


def replay_basketball(inputs, model, first_year):
    if model not in CBB:
        raise ValueError(model)
    settings = {}
    if model in ("Mismatch", "Combined"):
        settings["_update"] = variant(basketball._update, _mixed_information=mismatch_information)
    if model in ("Court", "Combined"):
        settings["HFA_SHRINK"] = 80.
    replay = variant(basketball.iter_cors_v1_seasons, **settings)
    result = Run()
    for season in replay(inputs.seasons, inputs.keys, nond1_by_season=inputs.tiers, use_roster=True):
        if season["season"] < first_year:
            continue
        for g in season["forecasts"]:
            key = g["game_id"]
            result.margins[key] = g["home_margin"]
            side = "home" if g["actual_home_margin"] > 0 else "away"
            result.win_impacts[key] = g[f"{side}_cors_delta"]
    return result


def read_basketball(path, *, first_year=1949, last_year=2026):
    seasons, keys, tiers, cohort = [], {}, defaultdict(list), []
    with closing(archive(path)) as db:
        schools = {r["school_id"]: r for r in db.execute("SELECT * FROM schools")}
        by_year = defaultdict(list)
        for r in db.execute("SELECT * FROM checkpoints WHERE code != 'FINAL' AND year BETWEEN ? AND ? ORDER BY year,sort_order",
                            (first_year, last_year)):
            by_year[r["year"]].append(r)
        for year, checkpoints in by_year.items():
            roster = [r[0] for r in db.execute("SELECT school_id FROM rankings WHERE checkpoint_id=?",
                                               (checkpoints[0]["checkpoint_id"],))]
            members = set(roster)
            rows = []
            for team in roster:
                source = schools[team]
                keys[year, team] = source["provider_id"]
                rows.append(dict(team_id=team, school=source["canonical_name"], wins=0, losses=0))
            # The frozen filter uses the scheduled roster. Its formatted ranking
            # rows are discarded. The grade uses archived pregame ranks below.
            rankings = [dict(week=c["sort_order"], cutoff_utc=c["cutoff_utc"], rows=rows) for c in checkpoints]
            provider_to_team = {keys[year, team]: team for team in roster}
            baselines = basketball_ledger(db, year, "baselines")
            forecasts = []
            ranks = {}
            if year >= 2021:
                ranks = {(r[0], r[1]): r[2] for r in db.execute(
                    """SELECT sort_order,school_id,rank FROM checkpoints JOIN rankings USING(checkpoint_id)
                       WHERE year=? AND code!='FINAL'""", (year,))}
            for g in db.execute("""SELECT * FROM games WHERE year=? AND home_score IS NOT NULL
                                   AND away_score IS NOT NULL ORDER BY game_id""", (year,)):
                home, away = g["home_school_id"], g["away_school_id"]
                if not g["start_utc"]:
                    # The display-name join sometimes conflates a lower-division
                    # program with a ranked namesake. Resolve season membership
                    # using the source IDs in the archived pregame ledger.
                    prior = baselines.get(g["provider_game_id"])
                    if prior:
                        home = provider_to_team.get(int(prior["home_id"]))
                        away = provider_to_team.get(int(prior["away_id"]))
                home_member, away_member = home in members, away in members
                margin = g["home_score"] - g["away_score"]
                if margin == 0 or min(g["home_score"], g["away_score"]) < 0:
                    raise ValueError(f"Unqualified basketball final {g['game_id']}")
                if home_member != away_member:
                    sign = 1 if home_member else -1
                    # Supplemental guide rows retain only the Eastern day. The
                    # archive writer stores zero for their unavailable venue flag.
                    if g["start_utc"]:
                        start = datetime.fromisoformat(expand_start(g["start_utc"]))
                    else:
                        start = datetime.combine(datetime.fromisoformat(g["game_date"]).date(), time.min, EASTERN)
                    tiers[year].append((latest_start(start, bool(g["date_only"])),
                                        home if home_member else away, sign * margin,
                                        0 if g["neutral_site"] else sign))
                    continue
                if not home_member:
                    continue
                start = expand_start(g["start_utc"])
                week = g["week"]
                cutoff = rankings[week]["cutoff_utc"]
                if cutoff != _iso_utc(_previous_monday(datetime.fromisoformat(start))):
                    raise ValueError(f"Basketball forecast cutoff disagrees with tipoff for {g['game_id']}")
                forecasts.append(dict(game_id=g["game_id"], home_team_id=home, away_team_id=away,
                                      neutral_site=bool(g["neutral_site"]), start_utc=start, cutoff_utc=cutoff,
                                      actual_home_margin=margin, date_only=bool(g["date_only"])))
                if year >= 2021:
                    cohort.append(game_record(g["game_id"], year, week, home, away, margin, g,
                                              ranks[week, home], ranks[week, away]))
            seasons.append(dict(season=year, rankings=rankings, forecasts=forecasts,
                                final_cutoff_utc=rankings[-1]["cutoff_utc"]))
    return BasketballInputs(seasons, keys, tiers), pd.DataFrame(cohort)


def game_record(key, year, week, home, away, margin, row, home_rank, away_rank, market=None):
    winner = home if margin > 0 else away
    winner_delta = row["home_cors_delta"] if margin > 0 else row["away_cors_delta"]
    return dict(key=key, year=year, week=week, home=home, away=away, actual=margin, winner=winner,
                opp_rank=away_rank if margin > 0 else home_rank,
                published=None if row["home_handicap"] is None else -row["home_handicap"] / 100,
                published_impact=None if winner_delta is None else winner_delta / 10000, market=market)


def read_football(path):
    seasons = load_cfb_season_inputs(path)
    cohort, markets = [], {}
    with closing(archive(path)) as db:
        # Reuse the archive's resolved, oriented game-level market joins,
        # including seasons where the public fixture has a synthetic ID.
        for year, packed in db.execute("""SELECT year,report_json_zlib FROM performance_seasons
                                          WHERE year BETWEEN 2010 AND 2025"""):
            for r in json.loads(zlib.decompress(packed))["games"]:
                line = r.get("market_home_handicap")
                if line is not None:
                    key = football_key(year, r["week"], r["home"], r["away"], r["neutral_site"])
                    if key in markets:
                        raise ValueError(f"Duplicate market game {key}")
                    markets[key] = (-float(line), r["actual_home_margin"])
        ranks = {(y, cp, sid): rank for y, cp, sid, rank in db.execute(
            """SELECT year,code,school_id,rank FROM checkpoints JOIN rankings USING(checkpoint_id)
               WHERE year BETWEEN 2010 AND 2025 AND code!='FINAL'""")}
        for g in db.execute("""SELECT g.*,h.canonical_name home,a.canonical_name away FROM games g
                               JOIN schools h ON g.home_school_id=h.school_id
                               JOIN schools a ON g.away_school_id=a.school_id
                               WHERE year BETWEEN 2010 AND 2025 AND home_score IS NOT NULL
                               AND away_score IS NOT NULL ORDER BY game_id"""):
            year, week, home, away = g["year"], g["week"], g["home"], g["away"]
            key = football_key(year, week, home, away, g["neutral_site"])
            margin = g["home_score"] - g["away_score"]
            market, graded = markets.get(key, (None, None))
            if market is not None and float(graded) != margin:
                raise ValueError(f"Market result disagrees for {key}")
            cp = f"W{week-1}" if week else "PRESEASON"
            ranked = g["home_division"] == g["away_division"] == "fbs"
            record = game_record(key, year, week, home, away, margin, g,
                                 ranks.get((year, cp, g["home_school_id"])),
                                 ranks.get((year, cp, g["away_school_id"])), market)
            record["ranked_pair"] = ranked
            record["fcs_win"] = ((margin > 0 and g["home_division"] == "fbs" and g["away_division"] == "fcs")
                                 or (margin < 0 and g["away_division"] == "fbs" and g["home_division"] == "fcs"))
            cohort.append(record)
    return seasons, pd.DataFrame(cohort)


def check_cutoff(replay, original, changed, model, first_year, early, later):
    before = replay(original, model, first_year).margins
    after = replay(changed, model, first_year).margins
    if before.keys() != after.keys() or not early or any(before[k] != after[k] for k in early):
        raise ValueError(f"Cutoff violation for {model}")
    affected = sum(before[k] != after[k] for k in later)
    if not affected:
        raise ValueError(f"Uninformative future-final intervention for {model}")
    return len(early), affected


def cutoff_probes(cbb_inputs, cfb_inputs, year=2024, week=3):
    """Freeze earlier and same-slate predictions, then require a downstream response."""
    prior_cfb = next(s for s in cfb_inputs if s.year == year - 1)
    s = next(s for s in cfb_inputs if s.year == year)
    s = replace(s, completed_games=tuple(g for g in s.completed_games if g.week <= week + 2))
    target = next(g for g in s.completed_games if g.week == week and g.home_division == g.away_division == "fbs")
    changed = replace(s, completed_games=tuple(replace(g, home_score=g.home_score + 60) if g is target else g
                                               for g in s.completed_games))
    groups = defaultdict(set)
    for g in s.completed_games:
        if g.home_division == g.away_division == "fbs":
            groups[g.week <= week].add(football_key(year, g.week, g.home_team, g.away_team, g.neutral_site))
    checks = []
    for model in CFB:
        checks.append(("CFB", model, *check_cutoff(replay_football, [prior_cfb, s], [prior_cfb, changed], model, year,
                                                   groups[True], groups[False])))

    prior_cbb = next(s for s in cbb_inputs.seasons if s["season"] == year - 1)
    season = next(s for s in cbb_inputs.seasons if s["season"] == year)
    checkpoints = season["rankings"][:week + 4]
    boundary = checkpoints[week]["cutoff_utc"]
    games = [g for g in season["forecasts"] if g["cutoff_utc"] < checkpoints[-1]["cutoff_utc"]]
    original = {**season, "rankings": checkpoints, "forecasts": games, "final_cutoff_utc": checkpoints[-1]["cutoff_utc"]}
    target = next(g for g in games if g["cutoff_utc"] == boundary)
    changed = {**original, "forecasts": [{**g, "actual_home_margin": g["actual_home_margin"] + 60}
                                         if g is target else g for g in games]}
    # Retain only tier observations from this small real-data probe.
    tiers = {year - 1: cbb_inputs.tiers.get(year - 1, ()),
             year: [g for g in cbb_inputs.tiers.get(year, ()) if basketball._available(g[0]) <= checkpoints[-1]["cutoff_utc"]]}
    early = {g["game_id"] for g in games if g["cutoff_utc"] <= boundary}
    later = {g["game_id"] for g in games if g["cutoff_utc"] > boundary}
    for model in CBB:
        checks.append(("CBB", model, *check_cutoff(
            replay_basketball, BasketballInputs([prior_cbb, original], cbb_inputs.keys, tiers),
            BasketballInputs([prior_cbb, changed], cbb_inputs.keys, tiers), model, year, early, later)))
    return checks


def pair(frame, runs, *, football_sport):
    graded = frame[frame["ranked_pair"]].copy() if football_sport else frame.copy()
    if graded["key"].duplicated().any() or graded["published"].isna().any():
        raise ValueError("Missing or duplicate frozen forecast")
    expected = set(graded["key"])
    years = set(frame["year"])
    for name, run in runs.items():
        keys = {k for k in run.margins if k[0] in years} if football_sport else set(run.margins)
        if keys != expected:
            raise ValueError(f"Unpaired {name}: expected {len(expected)} keys, symmetric difference {len(keys ^ expected)}")
        graded[name] = [run.margins[k] for k in graded["key"]]
    graded[PUBLISHED] = graded["published"]
    return graded


def rmse(actual, predicted):
    return float(np.sqrt(np.mean((actual - predicted) ** 2)))


def paired_interval(frame, model, reference):
    # Resample whole (season, week) blocks with replacement within each season.
    # Keep both forecasts and their actual on the same draw. Pool games, not weeks.
    data = frame.assign(candidate_sse=(frame[model] - frame.actual) ** 2,
                        reference_sse=(frame[reference] - frame.actual) ** 2)
    blocks = data.groupby(["year", "week"]).agg(n=("actual", "size"),
                                                a=("candidate_sse", "sum"), b=("reference_sse", "sum"))
    rng = np.random.default_rng(185100102)
    sums = np.zeros((2000, 3))
    for _, block in blocks.groupby(level="year"):
        values = block.to_numpy()
        draws = rng.integers(len(values), size=(len(sums), len(values)))
        sums += values[draws].sum(axis=1)
    changes = np.sqrt(sums[:, 1] / sums[:, 0]) - np.sqrt(sums[:, 2] / sums[:, 0])
    lo, hi = np.quantile(changes, [.025, .975])
    return f"[{lo:+.4f}, {hi:+.4f}]"


def pooled_table(frame, models):
    rows = []
    for name in (PUBLISHED, *models):
        pred, actual = frame[name], frame.actual
        decided = (pred != 0) & (actual != 0)
        wins = int(((actual * pred > 0) & decided).sum())
        r = rmse(actual, pred)
        rows.append((name, len(frame), f"{r:.4f}", f"{abs(actual-pred).mean():.4f}",
                     f"{wins}/{decided.sum()} ({wins/decided.sum():.2%})",
                     f"{r-rmse(actual, frame[PUBLISHED]):+.4f}",
                     paired_interval(frame, name, PUBLISHED) if name != PUBLISHED else "—",
                     paired_interval(frame, name, CONTROL) if name not in (CONTROL, PUBLISHED) else "—"))
    return md_table(("Model", "Games", "RMSE", "MAE", "Correct / decided", "Δ RMSE vs archived",
                     "95% interval vs archived", "95% interval vs replay"), rows)


def season_table(frame, models):
    rows = []
    for year, group in frame.groupby("year"):
        baseline = rmse(group.actual, group[PUBLISHED])
        rows.append((year, len(group), f"{baseline:.4f}", *[f"{rmse(group.actual, group[m])-baseline:+.4f}"
                                                            for m in models]))
    return md_table(("Season", "Games", "Archived RMSE", *(f"Δ {m}" for m in models)), rows)


def market_table(frame, models):
    paired = frame.dropna(subset=["market"])
    rows = []
    for name in (PUBLISHED, *models):
        edge = paired[name] - paired.market
        result = paired.actual - paired.market
        wins = int((edge * result > 0).sum())
        losses = int((edge * result < 0).sum())
        pushes = int(((edge != 0) & (result == 0)).sum())
        passes = int((edge == 0).sum())
        rows.append((name, len(paired), wins, losses, pushes, passes, f"{wins/(wins+losses):.2%}",
                     f"{abs(paired.actual-paired[name]).mean():.4f}", f"{abs(result).mean():.4f}",
                     f"{rmse(paired.actual, paired[name]):.4f}", f"{rmse(paired.actual, paired.market):.4f}"))
    return md_table(("Model", "Lined", "W", "L", "Push", "No edge", "ATS", "Model MAE",
                     "Market MAE", "Model RMSE", "Market RMSE"), rows)


def incidence(frame, runs, *, football_sport):
    eligible = frame[frame.ranked_pair | frame.fcs_win].copy() if football_sport else frame.copy()
    eligible["weak"] = eligible.fcs_win if football_sport else eligible.opp_rank >= 201
    eligible["top"] = eligible.opp_rank <= 50
    rows = []
    for name in (PUBLISHED, *runs):
        if name == PUBLISHED:
            impacts = eligible.published_impact
        else:
            impacts = [runs[name].win_impacts[k] for k in eligible.key]
        if pd.isna(impacts).any():
            raise ValueError("Missing impact for an eligible winner")
        eligible["impact"] = np.round(impacts, 4)
        def maxima(mask):
            return eligible[mask].groupby(["year", "winner"]).impact.max()
        pairs = pd.concat([maxima(eligible.weak), maxima(eligible.top), maxima(~eligible.weak)],
                          axis=1, keys=["weak", "top", "other"]).dropna()
        rows.append((name, len(pairs), int((pairs.weak > pairs.top).sum()),
                     int((pairs.weak > pairs.other).sum()), int((pairs.weak == pairs.other).sum())))
    return md_table(("Model", "Eligible team-seasons", "Best weak > best top-50", "Weak is sole best group",
                     "Weak tied for overall best"), rows)


def benchmark(data=DATA):
    if basketball.VERSION != "CORS v1.1.0" or football.MODEL_VERSION != "v1.1.0":
        raise ValueError("This study requires the archived v1.1.0 model implementations")
    cbb_inputs, cbb_games = read_basketball(data / "cbb-archive.sqlite3")
    cfb_inputs, cfb_games = read_football(data / "cfb-archive.sqlite3")
    checks = cutoff_probes(cbb_inputs, cfb_inputs)
    basketball_runs = {m: replay_basketball(cbb_inputs, m, 2021) for m in CBB}
    football_runs = {m: replay_football(cfb_inputs, m, 2010) for m in CFB}
    cbb = pair(cbb_games, basketball_runs, football_sport=False)
    cfb = pair(cfb_games, football_runs, football_sport=True)
    return format_report(cbb, cfb, cbb_games, cfb_games, basketball_runs, football_runs, checks, data)


def format_report(cbb, cfb, cbb_games, cfb_games, basketball_runs, football_runs, checks, data):
    dev, test = cfb[cfb.year <= 2016], cfb[cfb.year >= 2017]
    impact_rows = []
    for name, run in football_runs.items():
        cases = [run.win_impacts[k] for k in sorted(run.win_impacts)
                 if k[0] == 2026 and k[2] == "NC State" and k[3] == "Richmond"]
        louisville = [v for k, v in run.win_impacts.items()
                      if k[0] == 2026 and k[2] == "NC State" and k[3] == "Louisville"]
        if len(cases) != 1 or len(louisville) != 1:
            raise ValueError("Missing NC State credit diagnostic")
        impact_rows.append((name, f"{cases[0]:+.4f}", f"{louisville[0]:+.4f}", f"{run.fcs_strength[2025]:+.4f}"))
    sections = [
        "# Walk-forward CORS v1.2 challenger scorecard",
        "## Decision",
        "**Retain v1.1.0 for both sports. None of the six challengers earns a promotion ADR on this evidence.**",
        "Basketball's mismatch rule reduces the incidence of a weak opponent supplying the best win, "
        "but increases margin error in all six holdout seasons. The combined rule has the same trade-off. "
        "Stronger team-court shrinkage alone has an RMSE interval spanning zero against both baselines. "
        "Adopting extra mismatch discounting would require the owner to value the change in win credit over the lost forecast accuracy.",
        "Football's +14 ceiling yields the lowest pooled holdout RMSE, with a paired interval spanning zero. "
        "It reverses the accepted NC State ordering, giving more credit for the Richmond blowout than the Louisville win. "
        "The stage taper offers no consistent improvement. The more conservative preseason prior improves winner accuracy "
        "slightly and raises margin RMSE in eight of nine holdout seasons.",
        "## Frozen comparison",
        "Each candidate was fixed before this run. No settings were selected on these panels. "
        "The football development reference covers 2010–16 and the holdout covers 2017–25. Basketball uses ending years 2021–26. "
        "Earlier studies inspected some of these seasons. These are reconstructed pregame forecasts. "
        "An issued edition answers a different question. [Basketball study](https://github.com/arkar16/sportsrank/issues/100) · "
        "[Football study](https://github.com/arkar16/sportsrank/issues/102)",
        "- **Basketball mismatch.** Multiply the robust margin observation variance by "
        "`1 + (pregame spread / 30)²` in D-I games. Keep the winner likelihood and its pregame mixture share.\n"
        "- **Basketball court.** Shrink prior-season team home/away residual effects toward league HFA with 80 pseudo-games "
        "(frozen setting 40). Keep the league update and 0.95 annual residual memory. Combined applies both changes.\n"
        "- **Football stage.** Multiply the neutral rating gap by `1 − 0.08 exp(−week / 4)` for the spread. Keep the venue term "
        "and rating update. The smooth taper avoids a discrete jump between stage bands.\n"
        "- **Football prior.** Change slow share, total carryover and offseason SD from 0.50 / 0.96 / 7.5 to 0.60 / 0.92 / 8.5.\n"
        "- **Football FCS +14.** Increase only the headroom in the favorite's ceiling from 7 to 14. "
        "Carry forward the centered shared FCS mean from the uncapped weekly fit whenever the ceiling binds.",
        "All replays start at archive genesis (1949 ending year for basketball, 1897 for ranked football) and carry state forward. "
        "The production filters execute with private research settings. Football forecasts precede the entire week's update. "
        "Basketball uses the Monday 06:00 Eastern checkpoint strictly before tipoff. A final enters after its latest possible start "
        "plus the production six-hour buffer. Classification comes from the season roster. Market lines, archived spreads, ranks "
        "and game deltas are grading data. No challenger uses them to fit ratings. "
        "[Football filter](../../cfb/cors_v1.py) · [Basketball filter](../../cbb/cors_v1.py) · [Archive schema](../../web/archive.py)",
        "## Baseline fidelity",
        "The archived column grades the actual retained v1.1.0 margins (hundredths) and signed win contributions (ten-thousandths). "
        "The replay column applies the same equations as the challengers on the available inputs. "
        "Basketball supplemental non-D-I rows can retain only the Eastern date and default designated-home venue. "
        "Their exact tipoffs and neutral-site flags cannot be recovered from these archives. Use the end of the date before "
        "applying the result buffer. Both baselines are shown so the input discrepancy is visible.",
        md_table(("Sport / comparison years", "Paired", "Margins identical to 0.01", "Mean absolute Δ spread", "Max absolute Δ"),
                 [(s, len(f), int((f[CONTROL] == f[PUBLISHED]).sum()), f"{abs(f[CONTROL]-f[PUBLISHED]).mean():.4f}",
                   f"{abs(f[CONTROL]-f[PUBLISHED]).max():.2f}") for s, f in (("CBB 2021–26", cbb), ("CFB 2010–25", cfb))]),
        "## Basketball",
        pooled_table(cbb, CBB),
        "Signed season differences are candidate minus archived RMSE, in points.",
        season_table(cbb, CBB),
        "For team-seasons with wins over both a pregame top-50 and a 201st-or-lower D-I opponent, compare the winner's centered "
        "rating contribution at its first eligible update. Use identical archived pregame ranks for every model. "
        "The overall comparison includes intermediate-ranked opponents. Compare at the archive's four-decimal impact precision. "
        "[Basketball game-credit decision](../adr/0031-weight-basketball-outcomes-by-pregame-spread.md)",
        incidence(cbb_games, basketball_runs, football_sport=False),
        "## Football",
    ]
    for label, frame in (("Development reference, 2010–16", dev), ("Chronological holdout, 2017–25", test)):
        sections.extend([f"### {label}", pooled_table(frame, CFB), market_table(frame, CFB)])
    sections.extend([
        "A positive model edge selects the home side when its predicted home margin exceeds the market's implied margin. "
        "Equal forecasts pass. A selected side landing exactly on the line pushes. ATS uses wins and losses. "
        "Both error columns use all lined games, including pushes and passes. Each line comes from the archive's resolved "
        "provider comparison for that fixture. Quote time is unavailable. [Market decision](../adr/0019-evaluate-predictions-against-market-lines.md)",
        season_table(cfb, CFB),
        "### FCS ceiling and game credit",
        "Weak means an FCS opponent here. The denominator consists of FBS team-seasons with at least one FCS win and one "
        "pregame top-50 FBS win in the holdout. Other unclassified opponents are outside this comparison.",
        incidence(cfb_games[cfb_games.year >= 2017], football_runs, football_sport=True),
        "The NC State cases are an external 2026 product check. The forecast holdout ends in 2025. "
        "The last column is the pooled tier's end-of-season rating relative to average FBS strength. "
        "[Football ceiling decision](../adr/0032-limit-football-credit-for-fcs-blowouts.md)",
        md_table(("Model", "Richmond win impact", "Louisville win impact", "2025 FCS rating"), impact_rows),
        "## Uncertainty and cutoff checks",
        "Winner accuracy excludes pick’ems and tied finals. MAE and RMSE pool every scored game. "
        "Intervals are paired percentile intervals for the RMSE difference from 2,000 resamples of whole weeks "
        "within each season (seed 185100102). They condition on the observed seasons and do not adjust for multiple comparisons.",
        "Warm each model on 2023, then add 60 home points to one real 2024 Week 3 final in memory. "
        "Verify every earlier **and same-slate** forecast stays equal at published precision and "
        "require at least one subsequent forecast to change. The perturbation never alters a database row.",
        md_table(("Sport", "Model", "Earlier / same slate identical", "Later forecasts changed"), checks),
        "## Reproduction",
        "```sh\nOPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 uv run --locked python scripts/evaluate_cors_v12_challengers.py --check\n```",
        "Omit `--check` to regenerate this report. The only data inputs are the committed archives.",
        fingerprints(data),
    ])
    return "\n\n".join(sections) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="compare generated Markdown to the checked-in evidence")
    args = parser.parse_args()
    report = benchmark()
    if args.check:
        if REPORT.read_bytes() != report.encode():
            raise SystemExit("CORS evidence differs. Regenerate and review.")
        print("CORS evidence matches", REPORT.name)
    else:
        REPORT.write_text(report, encoding="utf-8")
        print("Wrote", REPORT.name)


if __name__ == "__main__":
    main()
