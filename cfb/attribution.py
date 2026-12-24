"""Read-only CORS v1.1 accounting for one season at a time (ADR-0029 and ADR-0032).

Use the actual replay for the archive carry and the actual robust fit for each
week. With those weights and credited margins frozen, a week's posterior is
(I - K H) prior + K margin. Starting with the FBS centering matrix and walking
backwards gives all teams' receipts without replaying a single alternate score.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
from math import fsum, isclose
from typing import Iterator, Mapping, Sequence

import numpy as np

from . import cors_v1 as model


@dataclass(frozen=True)
class CouchMove:
    week: int
    team: str | None  # None for a conference mean
    conference: str
    members: int
    delta: float
    catalyst: model.CompletedGame
    impact: float
    kind: str  # "idle" = whole week, "game" = one result the team did not play


@dataclass(frozen=True)
class SeasonAttribution:
    year: int
    teams: tuple[str, ...]
    games: tuple[model.CompletedGame, ...]
    ratings: np.ndarray
    preseason_points: np.ndarray  # one column per school, then FCS and Other
    game_points: np.ndarray
    couch_wins: tuple[CouchMove, ...]

    def receipt(self, team: str) -> dict:
        i = self.teams.index(team)
        priors = self.preseason_points[i]
        points = self.game_points[i]
        own = np.fromiter((team in (g.home_team, g.away_team) for g in self.games), dtype=bool)
        parts = dict(own_preseason=float(priors[i]), opp_preseason=fsum(np.delete(priors, i)),
                     own_games=fsum(points[own]), non_played_games=fsum(points[~own]))
        if not isclose(fsum(parts.values()), self.ratings[i], rel_tol=0, abs_tol=1e-9):
            raise ArithmeticError(f"Unreconciled {self.year} receipt for {team}")
        indirect = np.flatnonzero(~own)
        top = indirect[np.argsort(-np.abs(points[indirect]), kind="stable")[:5]]
        return dict(team=team, rating=float(self.ratings[i]), **parts,
                    top_indirect=[(self.games[j], float(points[j])) for j in top if points[j]])

    def gap(self, team_a: str, team_b: str) -> dict:
        # Share the stdlib-only calculation with the serving container, which
        # ships neither numpy nor the model.
        from web.attribution_index import gap_breakdown

        a, b = self.teams.index(team_a), self.teams.index(team_b)
        return gap_breakdown(self.receipt(team_a), self.receipt(team_b), self.games,
                             self.game_points[a], self.game_points[b])


def _start(teams, year, genesis, state):
    """Reconstruct the unrounded preseason vector from the replay's input state."""
    k = len(teams)
    mu = np.zeros(k + 2)
    variance = np.full(k + 2, model.INITIAL_SD ** 2)
    for i, team in enumerate(teams):
        if team not in state.prev_fast:
            mu[i] = 0 if year == genesis else model.ENTRANT_PRIOR
        elif year - state.last_seen_yr[team] == 1:
            mu[i] = model.CARRY_TOTAL * ((1 - model.W_SLOW) * state.prev_fast[team]
                                         + model.W_SLOW * state.prev_slow[team])
            variance[i] = model.RETURN_VAR_DECAY ** 2 * state.prev_var[team] + model.SIGMA_OFF ** 2
        else:
            gap = min(year - state.last_seen_yr[team], 3)
            mu[i] = model.CARRY_TOTAL ** gap * state.prev_slow[team]
            variance[i] = min(variance[i], state.prev_var[team] + gap * model.SIGMA_OFF ** 2)
    mu[:k] -= mu[:k].mean()
    mu[k:] = state.fcs_mean, state.other_mean
    variance[k:] = (state.fcs_var + model.TIER_OFFSEASON_VAR,
                    state.other_var + model.TIER_OFFSEASON_VAR)
    return mu, np.diag(variance)


def _observations(games, index, year, mu, hfa):
    """Match the model's orientation, pooled opponents and pre-week margin cap."""
    k = len(index)
    obs, raw = [], []
    capped = False
    for g in games:
        home = g.home_division.lower() == "fbs"
        away = g.away_division.lower() == "fbs"
        if not (home or away):
            continue
        site = 0.0 if g.neutral_site else hfa
        score = float(g.home_score - g.away_score)
        if home and away:
            i, j, sigma = index[g.home_team], index[g.away_team], model.SIGMA_G
            credit = score
        else:
            team, tier = (g.home_team, g.away_division) if home else (g.away_team, g.home_division)
            if team not in index:
                continue
            if not home:
                score, site = -score, -site
            i, j, sigma = index[team], k + 1, model.SIGMA_OTHER
            credit = score
            if tier.lower() == "fcs" and year >= model.FCS_MIN_YEAR:
                j, sigma = k, model.SIGMA_FCS
                expected = mu[i] - mu[j] + site
                if expected > 0:
                    credit = min(score, max(model.FCS_BLOWOUT_MARGIN, expected + model.FCS_MARGIN_HEADROOM))
                    capped |= credit < score
        obs.append((g, i, j, credit - site, sigma ** 2))
        raw.append((g, i, j, score - site, sigma ** 2))
    return obs, raw if capped else None


def _fit(mu, cov, obs):
    """Recover batch gains from the posterior covariance, K = P_post H' R^-1."""
    after, posterior, noise = model._fit_week(mu, cov, obs)
    home = [h for _, h, _, _, _ in obs]
    away = [a for _, _, a, _, _ in obs]
    margins = np.array([m for _, _, _, m, _ in obs])
    direction = posterior[:, home] - posterior[:, away]
    gain = direction / noise
    prior = np.eye(len(mu))
    for j, (h, a) in enumerate(zip(home, away)):
        prior[:, h] -= gain[:, j]
        prior[:, a] += gain[:, j]

    # Same fixed-peer downdate as _game_impacts, extended to nonparticipants.
    # It measures one game's effect this week, distinct from its receipt points.
    k = len(mu) - 2
    j = np.arange(len(obs))
    scale = (margins - (after[home] - after[away])) / (noise - (direction[home, j] - direction[away, j]))
    impacts = (direction[:k] - direction[:k].mean(axis=0)) * scale
    return after, posterior, prior, gain * margins, impacts


def _moves(obs, impacts, delta, teams, index, conferences, groups, best):
    """Whole idle weeks and each side's biggest single-game help and harm."""
    week = obs[0][0].week
    played = np.zeros(impacts.shape, dtype=bool)
    # A few early ranked schools are pooled for individual observations.
    # Their actual schedules still determine whether they were idle.
    for j, (game, *_) in enumerate(obs):
        for school in (game.home_team, game.away_team):
            if school in index:
                played[index[school], j] = True
    idle = ~played.any(axis=1)

    def weekly(team, conf, count, change, effects):
        j = int(np.abs(effects).argmax())
        return CouchMove(week, team, conf, count, float(change), obs[j][0], float(effects[j]), "idle")

    def record(team, conf, count, j, effect):
        key = team, conf, effect > 0
        if effect and (key not in best or abs(effect) > abs(best[key].delta)):
            best[key] = CouchMove(week, team, conf, count, float(effect), obs[j][0], float(effect), "game")

    for i in np.flatnonzero(idle):
        yield weekly(teams[i], conferences[teams[i]], 1, delta[i], impacts[i])
    other = np.where(played, 0, impacts)
    for js in (other.argmax(axis=1), other.argmin(axis=1)):
        for i, j in enumerate(js):
            record(teams[i], conferences[teams[i]], 1, j, other[i, j])
    for conf, indices in groups.items():
        off = indices[idle[indices]]
        if len(off) >= 2:
            yield weekly(None, conf, len(off), delta[off].mean(), impacts[off].mean(axis=0))
        counts = (~played[indices]).sum(axis=0)
        effects = other[indices].sum(axis=0) / np.maximum(counts, 1)
        effects[counts < 2] = 0
        for j in (effects.argmax(), effects.argmin()):
            record(None, conf, int(counts[j]), j, effects[j])


def _attribute(season, state, genesis):
    conferences = dict(season.members)
    teams = tuple(sorted(conferences))
    index = {team: i for i, team in enumerate(teams)}
    k = len(teams)
    mu, cov = _start(teams, season.year, genesis, state)
    preseason = mu.copy()
    groups = defaultdict(list)
    for team, i in index.items():
        conf = conferences[team]
        if conf and conf != "—" and not conf.lower().startswith(("indep", "fbs indep")):
            groups[conf].append(i)
    groups = {conf: np.array(ids) for conf, ids in groups.items() if len(ids) >= 2}
    weeks = defaultdict(list)
    for g in season.completed_games:
        weeks[g.week].append(g)
    fitted, games, moves, best = [], [], [], {}
    diag = np.arange(k)
    for week in range(max(weeks, default=0) + 1):
        if week:
            cov[diag, diag] += model.SIGMA_WK ** 2
        obs, raw = _observations(weeks[week], index, season.year, mu, state.hfa_est)
        if not obs:
            continue
        after, posterior, prior, scores, impacts = _fit(mu, cov, obs)
        if raw:
            # The pooled FCS row uses the *raw* fit relative to its FBS mean,
            # added to the capped FBS mean. This applies to every source column.
            raw_mu, _, raw_prior, raw_scores, _ = _fit(mu, cov, raw)
            for capped, full in ((after, raw_mu), (prior, raw_prior), (scores, raw_scores)):
                capped[k] = full[k] - full[:k].mean(axis=0) + capped[:k].mean(axis=0)
        delta = after[:k] - mu[:k]
        moves.extend(_moves(obs, impacts, delta - delta.mean(), teams, index, conferences, groups, best))
        games.extend(row[0] for row in obs)
        fitted.append((prior, scores))
        mu, cov = after, posterior

    weights = np.eye(k, k + 2)
    weights[:, :k] -= 1 / k
    points = np.empty((k, len(games)))
    end = len(games)
    for prior, scores in reversed(fitted):
        start = end - scores.shape[1]
        # These small products should not start a BLAS thread pool per week.
        points[:, start:end] = np.einsum("ij,jk->ik", weights, scores)
        weights = np.einsum("ij,jk->ik", weights, prior)
        end = start
    return SeasonAttribution(season.year, teams, tuple(games), mu[:k] - mu[:k].mean(),
                             weights * preseason, points, (*moves, *best.values()))


def attribute_seasons(inputs: Sequence[model.SeasonInput], *, years: set[int] | None = None,
                      through_weeks: Mapping[int, int] | None = None) -> Iterator[SeasonAttribution]:
    """Pass the full archive from genesis. Filter output only after carrying earlier seasons.

    A week cutoff excludes unpublished partial weeks from that season's receipt.
    The canonical replay owns carryover and supplies an independent unrounded check.
    """
    ordered = sorted(inputs, key=lambda s: s.year)
    state = model.KalmanState()
    for season in ordered:
        genesis = ordered[0].year
        wanted = years is None or season.year in years
        if through_weeks and season.year in through_weeks:
            limit = through_weeks[season.year]
            season = replace(season, completed_games=tuple(g for g in season.completed_games if g.week <= limit))
        result = _attribute(season, state, genesis) if wanted and season.members else None
        _, state = model.replay_seasons([season], state=state, genesis_year=genesis)
        if result:
            actual = [state.prev_fast[t] for t in result.teams]
            totals = result.preseason_points.sum(axis=1) + result.game_points.sum(axis=1)
            if not (np.allclose(actual, result.ratings, rtol=0, atol=1e-9)
                    and np.allclose(actual, totals, rtol=0, atol=1e-9)):
                raise ArithmeticError(f"Attribution differs from {season.year} CORS")
            yield result
