"""Pregame CORS state pairing on the same immutable archives as the original lines."""
from contextlib import closing
from dataclasses import replace

import numpy as np

from cbb.replay import _iso_utc, _previous_monday
from scripts.evaluate_cors_v12_challengers import BasketballInputs
from web.archive import load_cfb_season_inputs
from web.archive_basketball import season_inputs
from . import panel, rating_variance


def basketball_inputs(db):
    """Use per-game provider IDs for all supplements, including those with tip times."""
    seasons, keys, tiers = [], {}, {}
    for item in season_inputs(db):
        s = item.season
        year = s.year
        keys.update({(year, tid): tid for tid in s.teams})
        tiers[year] = item.tier_observations
        # Only the scheduled roster, week and cutoff enter the filter.
        rows = [dict(team_id=t.id, school=t.school, wins=0, losses=0) for t in s.teams.values()]
        checkpoints = [dict(week=w, cutoff_utc=t, rows=rows) for w, t in db.execute("""
            SELECT sort_order,cutoff_utc FROM checkpoints
            WHERE year=? AND code!='FINAL' ORDER BY sort_order""", (year,))]
        ids = {pid: (gid, week) for pid, gid, week in db.execute("""
            SELECT provider_game_id,game_id,week FROM games
            WHERE year=? AND home_handicap IS NOT NULL AND home_score IS NOT NULL
            AND away_score IS NOT NULL""", (year,))}
        forecasts = []
        for game in s.games:
            if game.score is None:
                continue
            if game.status != "final" or game.observed_after is not None or game.verified_at is not None:
                raise ValueError("Unexpected basketball status or release override")
            key, week = ids.pop(str(game.id))
            cutoff = _iso_utc(_previous_monday(game.start_utc))
            if checkpoints[week]["cutoff_utc"] != cutoff:
                raise ValueError("Inconsistent pregame cutoff")
            forecasts.append(dict(game_id=key, home_team_id=game.home_team_id,
                                  away_team_id=game.away_team_id, neutral_site=game.neutral_site,
                                  start_utc=_iso_utc(game.start_utc), date_only=game.date_only,
                                  cutoff_utc=cutoff, actual_home_margin=game.score[0]-game.score[1]))
        if ids:
            raise ValueError("Missing historical basketball finals")
        seasons.append(dict(season=year, rankings=checkpoints, forecasts=forecasts,
                            final_cutoff_utc=checkpoints[-1]["cutoff_utc"]))
        if year == panel.LAST["cbb"]:
            break
    if [s["season"] for s in seasons] != list(range(1949, panel.LAST["cbb"] + 1)):
        raise ValueError("Incomplete basketball state history")
    return BasketballInputs(seasons, keys, tiers)


def conflicts(db):
    """Exactly the ambiguous, fit-excluded fixture IDs in the pinned panel."""
    ids = {r[0] for r in db.execute("""
        SELECT game_id FROM (
            SELECT game_id, COUNT(*) OVER (
                PARTITION BY year,week,home_school_id,away_school_id,start_utc
            ) AS n FROM games WHERE year BETWEEN ? AND ? AND home_handicap IS NOT NULL
            AND home_score IS NOT NULL AND away_score IS NOT NULL
        ) WHERE n>1""", (panel.FIRST, panel.LAST["cbb"]))}
    if len(ids) != 84:
        raise ValueError("Unexpected basketball conflict set")
    return ids


def aligned(games, keys, states, excluded, *, require_match=True):
    if (len(keys) != len(games) or len(set(keys)) != len(games)
            or set(keys) & excluded or set(keys) | excluded != set(states)):
        raise ValueError("Unpaired rating states")
    output = np.array([states[k] for k in keys])
    if not np.isfinite(output).all() or (output[:, 1] <= 0).any():
        raise ValueError("Invalid pregame covariance")
    if require_match and not np.array_equal(output[:, 0], games.margin):
        raise ValueError("Replay failed to recover archived margins exactly")
    return output[:, 1]


def _intervention(games, keys, states, changed, row):
    """Count in-year changes and fail if the altered score moved a pre-release state."""
    if states.keys() != changed.keys():
        raise ValueError("Intervention changed the schedule")
    moved = np.array([states[k] != changed[k] for k in keys])
    variance = np.array([states[k][1] != changed[k][1] for k in keys])
    early = (games.year < row.year) | ((games.year == row.year) & (games.week < row.release))
    later = int(((games.year == row.year) & variance).sum())
    if moved[early].any() or not later:
        raise ValueError("Pregame state intervention failed")
    return dict(before=int(early.sum()), later=later)


def recover(path, sport, games):
    """Return the primary prior, an optional sensitivity prior and intervention counts."""
    row = games[(games.year == 2024) & (games.week == 3)].iloc[0]
    if sport == "cfb":
        with closing(panel.archive(path)) as db:
            names = dict(db.execute("SELECT school_id,canonical_name FROM schools"))
        keys = [(r.year, r.week, names[r.home], names[r.away], bool(r.neutral)) for r in games.itertuples()]
        inputs = [s for s in load_cfb_season_inputs(path) if s.year <= panel.LAST[sport]]
        if [s.year for s in inputs] != list(range(1897, panel.LAST[sport]+1)):
            raise ValueError("Incomplete football state history")
        states = rating_variance.football_states(inputs)
        primary = aligned(games, keys, states, set())
        key = keys[row.name]
        seasons = []
        for s in inputs:
            if s.year == row.year:
                updated = tuple(replace(g, home_score=g.home_score + 60)
                                if (s.year, g.week, g.home_team, g.away_team, g.neutral_site) == key else g
                                for g in s.completed_games)
                s = replace(s, completed_games=updated)
            seasons.append(s)
        changed = rating_variance.football_states(seasons)
        sensitivity = None
    else:
        keys = games.game_id.tolist()
        with closing(panel.archive(path)) as db:
            inputs, omitted = basketball_inputs(db), conflicts(db)
        states = rating_variance.basketball_states(inputs)
        primary = aligned(games, keys, states, omitted)
        clean, altered = [], []
        for s in inputs.seasons:
            fixtures = s["forecasts"]
            clean.append(dict(s, forecasts=[g for g in fixtures if g["game_id"] not in omitted]))
            altered.append(dict(s, forecasts=[
                dict(g, actual_home_margin=g["actual_home_margin"] + 60) if g["game_id"] == row.game_id else g
                for g in fixtures]))
        other = rating_variance.basketball_states(replace(inputs, seasons=clean))
        # The alternative state changes past observations by design. Its own
        # point forecasts are discarded. Pair it with the same archived line.
        sensitivity = aligned(games, keys, other, set(), require_match=False)
        changed = rating_variance.basketball_states(replace(inputs, seasons=altered))
    return primary, sensitivity, _intervention(games, keys, states, changed, row)
