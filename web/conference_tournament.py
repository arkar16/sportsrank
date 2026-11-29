"""Play the modeled postseason from the seeds produced by a regular-season trial."""

from dataclasses import dataclass
from itertools import permutations, product
from math import perm


# Number of teams still alive at the start of each round, including teams on byes.
# A sequence such as (8, 6, 4, 2) sends the top two seeds directly to the semifinals.
# Published 2027 ladders: Big Ten tournament information (Aug 7); MAC bracket
# (Aug 27); ASUN (Oct 20); American (Sep 30); SWAC (Jun 11); Pac-12 (Jun 30);
# Big West championship calendar (Jul 29); Sun Belt 2027 championship schedule.
BASKETBALL_ROUNDS = {
    "a-10": (14, 12, 8, 4, 2), "acc": (15, 12, 8, 4, 2), "am-east": (8, 4, 2),
    "american": (10, 8, 6, 4, 2), "asun": (8, 6, 4, 2), "big-12": (16, 12, 8, 4, 2),
    "big-east": (11, 8, 4, 2), "big-sky": (11, 10, 8, 4, 2), "big-south": (9, 8, 4, 2),
    "big-ten": (18, 16, 12, 8, 4, 2), "big-west": (8, 6, 4, 2), "caa": (13, 12, 8, 4, 2),
    "cusa": (10, 8, 4, 2), "horizon": (11, 10, 5, 4, 2), "ivy": (4, 2),
    "mac": (8, 6, 4, 2), "meac": (8, 4, 2), "metro": (10, 8, 4, 2),
    "mountain-west": (10, 8, 4, 2), "mvc": (11, 8, 4, 2), "nec": (8, 4, 2),
    "ovc": (8, 6, 4, 2), "pac-12": (9, 8, 6, 4, 2), "patriot": (10, 8, 4, 2),
    "sec": (16, 12, 8, 4, 2), "socon": (11, 8, 4, 2), "southland": (8, 6, 4, 2),
    "summit": (8, 4, 2), "sun-belt": (14, 12, 10, 8, 6, 4, 2),
    "swac": (10, 8, 6, 4, 2), "wcc": (10, 8, 4, 2),
}


@dataclass(frozen=True)
class Tournament:
    rounds: tuple
    conf: str
    reseed: bool = False
    provisional: bool = False

    def round_pairs(self, n, next_size):
        byes = 2 * next_size - n
        pairs = [(i, n - 1 - i + byes) for i in range(byes, next_size)]
        if self.conf == "socon" and n == 11:
            pairs = [(5, 6), (7, 8), (9, 10)]
        if self.conf == "big-sky" and n == 10:
            # Conference Code 22.3.2 pairs 7/8 and 9/the winner of 10/11.
            pairs = [(6, 7), (8, 9)]
        return byes, pairs

    def _play(self, seeds, decide):
        current = list(enumerate(seeds))
        for n, next_size in zip(self.rounds, self.rounds[1:]):
            byes, pairs = self.round_pairs(n, next_size)
            advancing = current[:byes]
            for i, j in pairs:
                left, right = current[i], current[j]
                advancing.append(left if decide(left[1], right[1]) == left[1] else right)
            current = sorted(advancing) if self.reseed else advancing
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
    rounds = BASKETBALL_ROUNDS.get(conf) if year == 2027 else None
    if rounds and rounds[0] <= size:
        return Tournament(rounds, conf, conf in ("horizon", "nec", "am-east"))
    # Retain a clearly labeled hypothetical bracket when no format is confirmed.
    rounds = [size]
    while rounds[-1] > 2:
        rounds.append(1 << ((rounds[-1] - 1).bit_length() - 1))
    return Tournament(tuple(rounds), conf, provisional=True)
