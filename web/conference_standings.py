"""Resolve one simulated regular season into ordered groups of possible seeds."""

from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction

from .conference_policies import Step as S


def _groups(teams, scores):
    if len(teams) == 2:
        a, b = teams
        sa, sb = scores
        if sa > sb:
            return [[a], [b]]
        if sb > sa:
            return [[b], [a]]
        return [[a, b]]
    by_score = defaultdict(list)
    for team, score in zip(teams, scores):
        by_score[score].append(team)
    if len(by_score) == 1:
        return [list(teams)]
    return [by_score[value] for value in sorted(by_score, reverse=True)]


class MissingEvidence(Exception):
    """The next official comparison cannot be made from this scenario."""


@dataclass
class Results:
    wins: list
    games: list
    head: list
    meetings: list
    road: list
    road_games: list
    # Completed score differences. An unscored simulated game makes its pair unknown.
    points: list
    overall: list
    overall_games: list
    nonleague_d1_wins: list
    nonleague_d1_games: list
    fcs_wins: list
    sec_margin: list | None = None
    d1_opponents: list | None = None


class Standings:
    def __init__(self, policy, results, draw, division=None, common_cache=None):
        self.policy = policy
        self.r = results
        self.draw = draw
        self.division = division
        self.reasons = set()
        self.used_draw = False
        self.all_teams = range(len(results.wins))
        self._common_cache = common_cache

    def _contenders(self, remaining):
        r = self.r
        leader = max(remaining, key=lambda i: r.wins[i] / r.games[i] if r.games[i] else 0)
        w, n = r.wins[leader], r.games[leader]
        pool = [i for i in remaining if r.wins[i] * n == w * r.games[i]]
        for i in remaining:
            if i in pool or r.games[i] == n:
                continue
            same_losses = r.games[i] - r.wins[i] == n - w
            if self.policy.alternate == "acc" and (r.wins[i] == w or same_losses):
                pool.append(i)
            elif self.policy.alternate == "cusa" and same_losses and abs(r.wins[i] - w) <= 1:
                pool.append(i)
        if self.policy.alternate == "american":
            contenders = [i for i in remaining if r.games[i] - r.wins[i] == n - w]
            sweep = [i for i in contenders if r.games[i] < n and
                     all(r.head[i][j] for j in contenders if j != i)]
            if sweep:
                return sweep
        return pool

    def possible_berths(self, teams):
        """Some leagues restart with a different pool after awarding a single berth."""
        candidates = self._resolve(self._contenders(teams), 0, 0, first_only=True)[0]
        pairs = []
        for first in candidates:
            pool = self._contenders([i for i in teams if i != first])
            for second in self._resolve(pool, 0, 1, first_only=True)[0]:
                pairs.append((first, second))
        return pairs

    def order(self, teams):
        r = self.r
        percentages = [r.wins[i] / r.games[i] if r.games[i] else 0 for i in teams]
        self.records = _groups(teams, percentages)
        self.seeded = []
        if self.policy.alternate and len({r.games[i] for i in teams}) > 1:
            # Re-identify alternate-schedule contenders after each berth is awarded.
            remaining = list(teams)
            while remaining:
                tiers = self._resolve(self._contenders(remaining), 0, len(teams) - len(remaining), first_only=True)
                self.seeded.append(tiers[0])
                remaining = [i for i in remaining if i not in tiers[0]]
        else:
            for group in self.records:
                self.seeded.extend(self._resolve(group, 0, sum(map(len, self.seeded))))
        # After qualifying from a multiway tie, seed the Big Ten finalists by
        # the two-team procedure. The league's Nov. 27 clinch bulletin gives
        # UCLA the first seed over Iowa in both Purdue-win scenarios.
        if (self.policy.reduction == "big-ten" and self.records and len(self.records[0]) > 2
                and len(self.seeded) >= 2 and len(self.seeded[0]) == len(self.seeded[1]) == 1):
            self.seeded[:2] = self._resolve(self.seeded[0] + self.seeded[1], 0, 0)
        return self.seeded

    def _resolve(self, group, start, offset, first_only=False):
        if len(group) < 2:
            return [group]
        steps = self.policy.multi if len(group) > 2 and self.policy.multi else self.policy.steps
        for pos in range(start, len(steps)):
            step = steps[pos]
            if step == S.DRAW:
                # An authorized lottery is itself a stochastic part of the conference procedure.
                self.used_draw = True
                return [[i] for i in self.draw.sample(group, len(group))]
            try:
                parts = self._compare(step, group, offset)
            except MissingEvidence as missing:
                self.reasons.add(str(missing))
                return [group]
            if len(parts) < 2:
                continue

            mode = self.policy.reduction
            if first_only:
                return self._resolve(parts[0], 0, offset, first_only=True)
            if mode in ("one", "progressive", "football", "big-ten"):
                best = parts[0]
                # A clear leader earns a berth. Reconsider everyone still in contention.
                # When several teams lead and fill both berths, the two-team rule seeds them.
                if mode in ("one", "progressive") or len(best) == 1:
                    next_step = pos + 1 if mode == "progressive" and len(best) > 2 else 0
                    winner = self._resolve(best, next_step, offset)[0]
                    if len(winner) > 1:
                        # Which team leaves on the next restart can change the remaining seeds.
                        return [group]
                    rest = [i for i in group if i not in winner]
                    return [winner, *self._resolve(rest, 0, offset + len(winner))]
            ranked = []
            for part in parts:
                resume = pos + 1 if mode == "continue" or (mode == "big-ten" and len(part) > 2) else 0
                ranked.extend(self._resolve(part, resume, offset + sum(map(len, ranked))))
            return ranked
        self.reasons.add(S.UNVERIFIED.value)
        return [group]

    def _record_values(self, group, opponents, *, road=False, metric=None):
        wins, games = (self.r.road, self.r.road_games) if road else (self.r.head, self.r.meetings)
        if len(opponents) == 1:
            opp = next(iter(opponents))
            records = [(wins[i][opp], games[i][opp]) for i in group]
        elif len(group) == 2 and opponents is group:
            a, b = group
            records = [(wins[a][b], games[a][b]), (wins[b][a], games[b][a])]
        else:
            records = [(sum([wins[i][j] for j in opponents]), sum([games[i][j] for j in opponents])) for i in group]
        for _, n in records:
            if not n:
                return []
        if metric == "equal":
            n0 = records[0][1]
            for _, n in records:
                if n != n0:
                    return []
        if metric == "catchable":
            # A team must still lead if each opponent wins all of its games in hand.
            total = max(n for _, n in records)
            intervals = [(w, w + total - n) for w, n in records]
            ordered = sorted(zip(intervals, group), key=lambda row: row[0][1], reverse=True)
            tiers = []
            for (low, high), i in ordered:
                if not tiers or high < floor:
                    tiers.append([i])
                    floor = low
                else:
                    tiers[-1].append(i)
                    floor = min(floor, low)
            return tiers
        if metric == "wins":
            return _groups(group, [w for w, _ in records])
        style = self.policy.record
        if style == "percentage":
            return _groups(group, [w / n for w, n in records])
        scores = []
        for w, n in records:
            extra = 0
            if style == "wins" or (w == n and style in ("extremes", "perfect-wins")):
                extra = w
            elif not w and style == "extremes":
                extra = -n
            scores.append((w / n, extra))
        return _groups(group, scores)

    def _head(self, step, group):
        r = self.r
        if step == S.HEAD or len(group) == 2:
            return self._record_values(group, group)
        counts = {r.meetings[i][j] for i in group for j in group if i != j}
        complete = 0 not in counts
        balanced = len(counts) == 1 and complete
        if (step == S.DOUBLE_SWEEP and balanced) or (step != S.DOUBLE_SWEEP and complete):
            return self._record_values(group, group)
        if step == S.ROUND_ROBIN:
            return []
        scores = []
        for i in group:
            opponents = [j for j in group if i != j]
            required_games = 2 if step == S.DOUBLE_SWEEP else 1
            faced_all = all(r.meetings[i][j] >= required_games for j in opponents)
            wins = sum(r.head[i][j] for j in opponents)
            games = sum(r.meetings[i][j] for j in opponents)
            score = 0
            if faced_all and wins == games:
                score = 1
            elif faced_all and wins == 0 and step != S.UNBEATEN:
                score = -1
            scores.append(score)
        return _groups(group, scores)

    def _common(self, group):
        cache = self._common_cache
        if cache is not None:
            key = tuple(group)
            cached = cache.get(key)
            if cached is not None:
                return cached
            meetings = self.r.meetings
            result = frozenset(j for j in self.all_teams if all(meetings[i][j] for i in group))
            cache[key] = result
            return result
        return {j for j in self.all_teams if all(self.r.meetings[i][j] for i in group)}

    def _opponents(self, group):
        """Resolve the reference teams only as far as the league permits."""
        for peers in self.records:
            if self.policy.comparison in ("seeded", "head-seeded"):
                prior = [p for p in self.seeded if p[0] in peers]
                if prior:
                    for tier in prior:
                        yield tier, len(tier) > 1
                    continue
            separate = self.policy.comparison in ("head", "head-seeded") or (
                self.policy.comparison == "pair-head" and len(peers) == 2)
            if separate and len(peers) > 1 and not any(i in peers for i in group):
                yield from ((part, False) for part in self._head(self.policy.steps[0], peers) or [peers])
            else:
                yield peers, False

    def _ranked(self, step, group):
        common = self._common(group) if step in (S.RANKED_COMMON, S.EQUAL_GAMES, S.RANKED_WINS) else None
        for peers, uncertain_seed in self._opponents(group):
            relevant = [j for j in peers if j not in group and (common is None or j in common)]
            if not relevant:
                continue
            metric = {S.EQUAL_GAMES: "equal", S.CATCHABLE: "catchable", S.RANKED_WINS: "wins"}.get(step)
            if uncertain_seed:
                # Individual opponents are required, but their order is unknown.
                # If their comparisons agree, the unknown order has no effect.
                decisions = [self._record_values(group, [j], road=step == S.ROAD_ORDER, metric=metric)
                             for j in relevant]
                splits = [parts for parts in decisions if len(parts) > 1]
                if splits:
                    if any(parts != splits[0] for parts in splits[1:]):
                        raise MissingEvidence("the seed of another tied opponent")
                    return splits[0]
                continue
            parts = self._record_values(group, relevant, road=step == S.ROAD_ORDER, metric=metric)
            if len(parts) > 1:
                return parts
        return []

    def _compare(self, step, group, offset):
        r = self.r
        if step in (S.HEAD, S.ROUND_ROBIN, S.UNBEATEN, S.SWEEP, S.DOUBLE_SWEEP):
            return self._head(step, group)
        if step in (S.RANKED, S.RANKED_COMMON, S.EQUAL_GAMES, S.RANKED_WINS, S.DIVISION_ORDER,
                    S.CATCHABLE, S.ROAD_ORDER):
            return self._ranked(step, group)
        if step in (S.COMMON, S.CROSS_DIVISION, S.DIVISION):
            opponents = set(self.division) if step == S.DIVISION else self._common(group)
            if step == S.CROSS_DIVISION:
                opponents = opponents.difference(self.division)
            return self._record_values(group, opponents)
        if step in (S.SOS, S.MEAN_SOS):
            scores = []
            for i in group:
                opponents = [(j, n) for j, n in enumerate(r.meetings[i]) if n and r.games[j]]
                if not opponents:
                    return []
                if step == S.MEAN_SOS:
                    scores.append(sum(n * Fraction(r.wins[j]) / r.games[j] for j, n in opponents) /
                                  sum(n for _, n in opponents))
                else:
                    scores.append(sum(n * r.wins[j] for j, n in opponents) /
                                  sum(n * r.games[j] for j, n in opponents))
            return _groups(group, scores)
        if step in (S.ROAD, S.ROAD_CUTOFF):
            if step == S.ROAD_CUTOFF and not offset < 8 < offset + len(group):
                return []
            return self._record_values(group, self.all_teams, road=True)
        if step in (S.POINTS, S.COMMON_POINTS):
            opponents = group if step == S.POINTS else self._common(group)
            margins = [[r.points[i][j] for j in opponents] for i in group]
            if any(None in row for row in margins):
                raise MissingEvidence(step.value)
            return _groups(group, map(sum, margins))
        if step == S.SEC_MARGIN and r.sec_margin is not None:
            margins = [r.sec_margin[i] for i in group]
            if None not in margins:
                return _groups(group, margins)
        if step == S.D1_RECORD:
            return _groups(group, [(r.wins[i] + r.nonleague_d1_wins[i]) /
                                   max(1, r.games[i] + r.nonleague_d1_games[i]) for i in group])
        if step == S.DI_OPP and r.d1_opponents:
            scores = []
            for i in group:
                if r.d1_opponents[i] is None:
                    raise MissingEvidence(step.value)
                wins, games, league_opponents = r.d1_opponents[i]
                wins += sum(r.wins[j] + r.nonleague_d1_wins[j] for j in league_opponents)
                games += sum(r.games[j] + r.nonleague_d1_games[j] for j in league_opponents)
                if not games:
                    raise MissingEvidence(step.value)
                scores.append(wins / games)
            return _groups(group, scores)
        if step == S.NONLEAGUE:
            if all(r.nonleague_d1_games[i] for i in group):
                return _groups(group, [r.nonleague_d1_wins[i] / r.nonleague_d1_games[i] for i in group])
            return []
        if step in (S.WINS, S.GAMES):
            values = r.wins if step == S.WINS else r.games
            return _groups(group, [values[i] for i in group])
        if step == S.WINS_12:
            if any(r.overall_games[i] > 12 for i in group):
                raise MissingEvidence("the exempt game in the twelve-game wins comparison")
            return _groups(group, [r.overall[i] - max(0, r.fcs_wins[i] - 1) for i in group])
        if step == S.CFP:
            if self.policy.carried:
                raise MissingEvidence(step.value)
            # None of the Pac-12 was ranked in the applicable 2026 poll.
            return []
        raise MissingEvidence(step.value)
