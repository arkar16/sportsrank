"""Play the modeled postseason from the seeds produced by a regular-season trial."""

from dataclasses import dataclass
from functools import lru_cache
from itertools import permutations, product
from math import perm

from .conference_policies import rules_for


@lru_cache(maxsize=256)
def _round_pairs(conf, n, next_size):
    byes = 2 * next_size - n
    pairs = [(i, n - 1 - i + byes) for i in range(byes, next_size)]
    if conf == "socon" and n == 11:
        pairs = [(5, 6), (7, 8), (9, 10)]
    if conf == "big-sky" and n == 10:
        # Conference Code 22.3.2 pairs 7/8 and 9/the winner of 10/11.
        pairs = [(6, 7), (8, 9)]
    return byes, tuple(pairs)


@dataclass(frozen=True)
class Tournament:
    rounds: tuple
    conf: str
    reseed: bool = False
    provisional: bool = False

    def round_pairs(self, n, next_size):
        return _round_pairs(self.conf, n, next_size)

    def _play(self, seeds, decide):
        if not self.reseed:
            current = list(seeds)
            for n, next_size in zip(self.rounds, self.rounds[1:]):
                byes, pairs = _round_pairs(self.conf, n, next_size)
                advancing = current[:byes]
                add = advancing.append
                for i, j in pairs:
                    add(decide(current[i], current[j]))
                current = advancing
            a, b = current
            return {a, b}, {decide(a, b)}
        current = list(enumerate(seeds))
        for n, next_size in zip(self.rounds, self.rounds[1:]):
            byes, pairs = _round_pairs(self.conf, n, next_size)
            advancing = current[:byes]
            for i, j in pairs:
                left, right = current[i], current[j]
                advancing.append(left if decide(left[1], right[1]) == left[1] else right)
            current = sorted(advancing)
        a, b = (team for _, team in current)
        return {a, b}, {decide(a, b)}

    def possible(self, slots, decide):
        # Every valid seeding appears in these sets. Overlapping branches can
        # widen the bounds; no unobserved ranking is assigned a probability.
        current = slots
        for n, next_size in zip(self.rounds, self.rounds[1:]):
            byes, pairs = self.round_pairs(n, next_size)
            advancing = current[:byes]
            for i, j in pairs:
                advancing.append({decide(a, b) for a in current[i] for b in current[j] if a != b})
            current = advancing
        left, right = current
        possible = left | right
        certain = {next(iter(side)) for side in current if len(side) == 1}
        if len(possible) == 2:
            certain = possible
        champions = {decide(a, b) for a in left for b in right if a != b}
        return certain, possible, champions if len(champions) == 1 else set(), champions

    @staticmethod
    def final_pairs(pairs, decide):
        fields = [set(pair) for pair in pairs]
        winners = {decide(a, b) for a, b in pairs}
        return set.intersection(*fields), set.union(*fields), winners if len(winners) == 1 else set(), winners

    def outcomes(self, groups, decide):
        places = self.rounds[0]
        slots = []
        choices = []
        variants = 1
        for group in groups:
            take = min(places - len(slots), len(group))
            if not take:
                break
            slots.extend([set(group)] * take)
            variants *= perm(len(group), take)
            choices.append((group, take))
        if variants == 1:
            finalists, champion = self._play([g[0] for g, _ in choices], decide)
            return finalists, finalists, champion, champion
        if not self.reseed:
            return self.possible(slots, decide)
        # For reseeded tournaments the actual seed survives upsets. Evaluate
        # alternatives with the same matchup draws. Bound exceptional wide ties.
        field = set.union(*slots)
        if variants > 120:
            return set(), field, set(), field
        finals_low, title_low = field.copy(), field.copy()
        finals_high, title_high = set(), set()
        for blocks in product(*(permutations(g, take) for g, take in choices)):
            f, t = self._play([i for block in blocks for i in block], decide)
            finals_low &= f
            finals_high |= f
            title_low &= t
            title_high |= t
        return finals_low, finals_high, title_low, title_high


def tournament_for(sport, year, conf, size):
    if sport == "cfb":
        return Tournament((2,), conf)
    rules = rules_for(sport, year).rules
    rounds = rules.rounds.get(conf)
    if rounds and rounds[0] <= size:
        return Tournament(rounds, conf, conf in rules.reseeded)
    # Retain a clearly labeled hypothetical bracket when no format is confirmed.
    rounds = [size]
    while rounds[-1] > 2:
        rounds.append(1 << ((rounds[-1] - 1).bit_length() - 1))
    return Tournament(tuple(rounds), conf, provisional=True)
