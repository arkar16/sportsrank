"""Conference race inputs and deterministic, batched Monte Carlo projections."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from hashlib import blake2b
import json
from random import Random
import sqlite3

from .render import _win_probability
from .render_conferences import _UNAFFILIATED, _is_conference_game, conference_slug

BASELINE_TRIALS = 10_000
LIVE_TRIALS = 1_000


@dataclass(frozen=True)
class Fixture:
    key: str
    game_id: int
    home: int
    away: int
    league: bool
    margin: float
    probability: float
    label: str
    when: str


@dataclass
class Race:
    members: list
    overall_wins: list
    overall_games: list
    league_wins: list
    league_games: list
    head_wins: list
    head_games: list
    pending: list
    samples: dict


def _fixture_period(slug, g):
    return str(g["week"]) if slug == "cfb" else g["game_date"][:10]


def _fixture_key(slug, year, g):
    # The same team schedules can be re-exported after a newer sport grows.
    # Archive row offsets therefore cannot serve as public scenario identifiers.
    identity = "|".join((slug, str(year), _fixture_period(slug, g), g["home_school"], g["away_school"]))
    return blake2b(identity.encode(), digest_size=8).hexdigest()


def _title_week(year):
    end = date(year, 11, 30)
    thanksgiving = end - timedelta(days=(end.weekday() - 3) % 7)
    return thanksgiving + timedelta(days=4)


def load_race(con, slug, sid, year, conference):
    season = con.execute("SELECT * FROM seasons WHERE sport_id=? AND year=?", (sid, year)).fetchone()
    field = con.execute(
        "SELECT m.*,p.canonical_name,p.slug,COALESCE(h.points,?) AS hfa FROM season_members m "
        "JOIN programs p USING(program_id) LEFT JOIN home_courts h USING(season_id,program_id) "
        "WHERE m.season_id=? ORDER BY p.canonical_name",
        (season["home_advantage"], season["season_id"]),
    ).fetchall()
    members = [r for r in field if r["conference"] == conference]
    positions = {r["program_id"]: i for i, r in enumerate(members)}
    schools = {r["program_id"]: r for r in field}
    size = len(members)
    zero = [0] * size

    def square():
        return [[0] * size for _ in members]

    race = Race(
        members,
        zero.copy(),
        zero.copy(),
        zero.copy(),
        zero.copy(),
        square(),
        square(),
        [],
        {
            r["handicap_band"]: (r["winner_delta"], r["loser_delta"], r["samples"])
            for r in con.execute("SELECT * FROM impact_samples WHERE sport_id=?", (sid,))
        },
    )
    if not size:
        return race
    placeholders = ",".join("?" for _ in members)
    games = con.execute(
        "SELECT game_id,week,game_date,home_school,away_school,home_program_id,away_program_id,home_division,away_division,"
        "home_score,away_score,home_handicap_num,conference_game,postseason,neutral_site FROM games WHERE season_id=? "
        "AND status != 'cancelled' "
        f"AND (home_program_id IN ({placeholders}) OR away_program_id IN ({placeholders})) ORDER BY week,game_date,game_id",
        (season["season_id"], *positions, *positions),
    ).fetchall()

    def unordered_pair(game):
        return _fixture_period(slug, game), frozenset((game["home_school"], game["away_school"]))

    played = {unordered_pair(g) for g in games if g["home_score"] is not None and g["away_score"] is not None}
    checkpoint = (
        int(season["latest_checkpoint"].removeprefix("W"))
        if season["latest_checkpoint"].startswith("W")
        else 0
    )
    if season["latest_checkpoint"] == "LIVE":
        from .render import latest_week
        checkpoint = latest_week(con, season["season_id"])
    title_day = _title_week(year)
    for g in games:
        home = positions.get(g["home_program_id"], -1)
        away = positions.get(g["away_program_id"], -1)
        league = home >= 0 and away >= 0 and _is_conference_game(g, conference, conference)
        scored = g["home_score"] is not None and g["away_score"] is not None
        # Conference title week can contain provider fixtures without a phase.
        # The postseason projection selects its field solely from simulated standings.
        if slug == "cfb" and league and g["conference_game"] is None and g["game_date"]:
            when = date.fromisoformat(g["game_date"][:10])
            if title_day <= when < title_day + timedelta(days=7):
                if not scored:
                    continue
                league = False
            if when >= title_day + timedelta(days=7):
                league = False
        if scored:
            w = 1 if g["home_score"] > g["away_score"] else 0 if g["home_score"] < g["away_score"] else 0.5
            for team, other, won in ((home, away, w), (away, home, 1 - w)):
                if team < 0:
                    continue
                race.overall_wins[team] += won
                race.overall_games[team] += 1
                if league:
                    race.league_wins[team] += won
                    race.league_games[team] += 1
                    race.head_wins[team][other] += won
                    race.head_games[team][other] += 1
            continue
        key = _fixture_key(slug, year, g)
        if (
            unordered_pair(g) in played
            or g["postseason"]
            or g["week"] < checkpoint
            or (slug == "cfb" and g["week"] == checkpoint)
        ):
            continue
        if g["home_score"] is not None or g["away_score"] is not None:
            continue
        margin = g["home_handicap_num"]
        if margin is None:
            h, a = schools.get(g["home_program_id"]), schools.get(g["away_program_id"])

            def rating(member, division):
                return member["rating"] if member else -26.0 if slug == "cbb" or division == "fcs" else -22.0

            advantage = 0 if g["neutral_site"] else h["hfa"] if h else season["home_advantage"]
            margin = rating(h, g["home_division"]) - rating(a, g["away_division"]) + advantage
        else:
            margin = -margin
        label = f"{g['away_school']} {'vs.' if g['neutral_site'] else 'at'} {g['home_school']}"
        race.pending.append(
            Fixture(
                key,
                g["game_id"],
                home,
                away,
                league,
                margin,
                _win_probability(margin, sport_slug=slug),
                label,
                g["game_date"] or f"Week {g['week']}",
            )
        )
    return race


def _ordering(wins, games, overall, overall_games, head, head_games, ratings):
    def pct(w, n):
        return w / n if n else 0

    tied = defaultdict(list)
    for i, w in enumerate(wins):
        tied[pct(w, games[i])].append(i)
    order = []
    for p, group in sorted(tied.items(), reverse=True):

        def tiebreak(i, peers=group):
            return (
                pct(sum(head[i][j] for j in peers), sum(head_games[i][j] for j in peers)),
                pct(overall[i], overall_games[i]),
                ratings[i],
                -i,
            )

        order.extend(sorted(group, key=tiebreak, reverse=True))
    return order


def _bracket(seeds):
    """Order the next power-of-two bracket, giving byes to the highest seeds."""
    positions = [0]
    while len(positions) < len(seeds):
        last = 2 * len(positions) - 1
        positions = [v for pos in positions for v in (pos, last - pos)]
    return [seeds[pos] if pos < len(seeds) else None for pos in positions]


class _TrialCounts:
    """One integer count per trial. Each bit plane holds that bit for all trials."""

    def __init__(self):
        self.planes = []

    def add(self, mask, amount=1):
        """Increment only trials in mask, carrying into higher bits as needed."""
        index = 0
        while amount:
            if amount & 1:
                carry = mask
                bit = index
                while carry:
                    while bit >= len(self.planes):
                        self.planes.append(0)
                    carry, self.planes[bit] = carry & self.planes[bit], carry ^ self.planes[bit]
                    bit += 1
            index += 1
            amount >>= 1

    def groups(self, all_trials):
        """Group trial IDs by their final count."""
        groups = {0: all_trials}
        for bit, plane in enumerate(self.planes):
            updated = {}
            for value, mask in groups.items():
                if low := mask & ~plane:
                    updated[value] = low
                if high := mask & plane:
                    updated[value + (1 << bit)] = high
            groups = updated
        return groups


def _draw(probability, rng, trials, all_trials):
    """Independent Bernoulli draws. Compare random bits to the binary expansion of p."""
    wins = 0
    undecided = all_trials
    while undecided and 0 < probability < 1:
        coins = rng.getrandbits(trials)
        probability *= 2
        if probability >= 1:
            wins |= undecided & coins
            undecided &= ~coins
            probability -= 1
        else:
            undecided &= coins
    return wins | undecided if probability == 1 else wins


def _compare(left, right):
    """Masks for trials where left has a higher or equal winning percentage."""
    higher = equal = lower_right = 0
    for pct in sorted(left.keys() | right.keys()):
        lmask, rmask = left.get(pct, 0), right.get(pct, 0)
        higher |= lmask & lower_right
        equal |= lmask & rmask
        lower_right |= rmask
    return higher, equal


def _seed_trials(race, league, overall, league_n, overall_n, head_n, meetings, all_trials):
    size = len(race.members)

    def percentages(initial, counts, games):
        return [
            {(base + n) / total if total else 0: mask for n, mask in bucket.groups(all_trials).items()}
            for base, bucket, total in zip(initial, counts, games)
        ]

    league_pct = percentages(race.league_wins, league, league_n)
    overall_pct = percentages(race.overall_wins, overall, overall_n)
    mini_wins = [_TrialCounts() for _ in range(size)]
    mini_games = [_TrialCounts() for _ in range(size)]
    pairs = []
    # Head-to-head within the entire tied group, including three-way and larger ties.
    for i in range(size):
        for j in range(i):
            higher, tied = _compare(league_pct[i], league_pct[j])
            pairs.append((i, j, higher, tied))
            if tied and head_n[i][j]:
                for team, opponent in ((i, j), (j, i)):
                    mini_games[team].add(tied, head_n[team][opponent])
                    mini_wins[team].add(tied, int(2 * race.head_wins[team][opponent]))
                    for won in meetings[team, opponent]:
                        mini_wins[team].add(tied & won, 2)
    mini_pct = []
    for wins, games in zip(mini_wins, mini_games):
        pct = defaultdict(int)
        win_groups = wins.groups(all_trials)
        for total, game_mask in games.groups(all_trials).items():
            for count, win_mask in win_groups.items():
                if mask := game_mask & win_mask:
                    pct[count / total if total else 0] |= mask
        mini_pct.append(pct)

    seeds = [_TrialCounts() for _ in range(size)]
    ratings = [team["rating"] for team in race.members]
    for i, j, higher, tied in pairs:
        if tied:
            by_head, still_tied = _compare(mini_pct[i], mini_pct[j])
            by_overall, equal_overall = _compare(overall_pct[i], overall_pct[j])
            if ratings[i] > ratings[j]:  # j has the earlier alphabetical index on equal ratings.
                by_overall |= equal_overall
            higher |= tied & (by_head | (still_tied & by_overall))
        seeds[j].add(higher)
        seeds[i].add(all_trials ^ higher)
    slots = [{} for _ in range(size)]
    for team, counter in enumerate(seeds):
        for seed, mask in counter.groups(all_trials).items():
            slots[seed][team] = mask
    return slots


@dataclass
class Projection:
    order: list
    conf_wins: list
    conf_games: list
    overall_wins: list
    overall_games: list
    first: list
    finalists: list
    titles: list

    def standings(self, race):
        for i in self.order:
            yield race.members[i], (
                race.league_wins[i], race.league_games[i], race.overall_wins[i], race.overall_games[i],
                self.conf_wins[i], self.conf_games[i], self.overall_wins[i], self.overall_games[i],
                self.first[i], self.finalists[i], self.titles[i],
            )


def project(race, slug, picks, year, conf, trials=LIVE_TRIALS):
    size = len(race.members)
    league_n = race.league_games.copy()
    overall_n = race.overall_games.copy()
    head_n = [r.copy() for r in race.head_games]
    expected_l = race.league_wins.copy()
    expected_o = race.overall_wins.copy()
    expected_head = [r.copy() for r in race.head_wins]
    league = [_TrialCounts() for _ in range(size)]
    overall = [_TrialCounts() for _ in range(size)]
    meetings = defaultdict(list)
    rng = Random(f"{slug}/{year}/{conf}")
    all_trials = (1 << trials) - 1
    for g in race.pending:
        # Draw before applying a lock so other fixtures keep their draws across scenarios.
        home_wins = _draw(g.probability, rng, trials, all_trials)
        p = g.probability
        if g.key in picks:
            p = float(picks[g.key] == "home")
            home_wins = all_trials if p else 0
        for team, other, prob, won in (
            (g.home, g.away, p, home_wins), (g.away, g.home, 1 - p, all_trials ^ home_wins)
        ):
            if team < 0:
                continue
            overall_n[team] += 1
            expected_o[team] += prob
            overall[team].add(won)
            if g.league:
                league_n[team] += 1
                expected_l[team] += prob
                head_n[team][other] += 1
                expected_head[team][other] += prob
                league[team].add(won)
                meetings[team, other].append(won)

    ratings = [team["rating"] for team in race.members]
    order = _ordering(expected_l, league_n, expected_o, overall_n, expected_head, head_n, ratings)
    slots = _seed_trials(race, league, overall, league_n, overall_n, head_n, meetings, all_trials)
    bracket = slots[:2] if slug == "cfb" else _bracket(slots)
    first = [slots[0].get(team, 0).bit_count() / trials for team in range(size)]
    finalists = [0.] * size
    draws = {}
    while len(bracket) > 1:
        winners = []
        for left, right in zip(bracket[::2], bracket[1::2]):
            if left is None or right is None:
                winners.append(left or right)
                continue
            if len(bracket) == 2:
                finalists = [
                    (left.get(team, 0) | right.get(team, 0)).bit_count() / trials for team in range(size)
                ]
            advanced = defaultdict(int)
            for a, a_mask in left.items():
                for b, b_mask in right.items():
                    if paired := a_mask & b_mask:
                        # Each pair can meet only once per trial.
                        if (a, b) not in draws:
                            p = _win_probability(ratings[a] - ratings[b], sport_slug=slug)
                            draws[a, b] = _draw(p, rng, trials, all_trials)
                            draws[b, a] = all_trials ^ draws[a, b]
                        wins = paired & draws[a, b]
                        advanced[a] |= wins
                        advanced[b] |= paired ^ wins
            winners.append(advanced)
        bracket = winners
    titles = [bracket[0].get(team, 0).bit_count() / trials for team in range(size)]
    return Projection(order, expected_l, league_n, expected_o, overall_n, first, finalists, titles)


def build_simulator_index(con: sqlite3.Connection) -> None:
    # The exporter normally uses tuples. A cursor-local adapter would not cover
    # the shared race loader, so restore the connection factory before returning.
    factory = con.row_factory
    con.row_factory = sqlite3.Row
    try:
        leagues = con.execute(
            "SELECT DISTINCT s.slug, s.sport_id, sn.season_id, sn.year, m.conference "
            "FROM sports s JOIN seasons sn ON sn.sport_id=s.sport_id AND sn.year=s.current_season "
            "JOIN season_members m USING(season_id) WHERE sn.is_final=0 ORDER BY s.slug,m.conference"
        ).fetchall()
        for slug, sid, season, year, conference in leagues:
            if conference in _UNAFFILIATED:
                continue
            race = load_race(con, slug, sid, year, conference)
            sim = project(race, slug, {}, year, conference_slug(conference), BASELINE_TRIALS)
            con.executemany(
                "INSERT INTO conference_sim_baselines(season_id,program_id,projected_rank,"
                "actual_conf_wins,actual_conf_games,actual_overall_wins,actual_overall_games,proj_conf_wins,proj_conf_games,"
                "proj_overall_wins,proj_overall_games,finish_first_prob,reach_final_prob,win_title_prob,trials) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ((season, team["program_id"], rank, *values, BASELINE_TRIALS)
                 for rank, (team, values) in enumerate(sim.standings(race), 1)),
            )
            # The selector needs one conference's public choices in display order.
            # Keep that small read independent of loading/repricing a live race.
            fixtures = [(g.key, g.game_id, g.probability, g.label, g.when) for g in race.pending]
            con.execute(
                "INSERT INTO conference_sim_schedules VALUES (?,?,?)",
                (season, conference, json.dumps(fixtures, separators=(",", ":"))),
            )
    finally:
        con.row_factory = factory
