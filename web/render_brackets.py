"""Fixed-field national tournament brackets and exact conditional advancement odds."""

from collections import defaultdict
from dataclasses import dataclass, replace
from functools import lru_cache
from hashlib import sha256
from html import escape
import json
import re
from threading import Lock
from urllib.parse import urlencode
import zlib

from .archive_forms import form, lookup_program, select
from .bracket_format import basketball_format
from .correlated_sim import (
    DEFAULT_SCALE, DEFAULT_VARIANCE, correlated_bracket_odds, picked_bracket_odds, posterior_covariance,
    render_correlated_comparison_panel,
    _SEED,
)
from .render import _MARGIN_ERROR, _layout, _versioned_asset, _win_probability, plural, sport_crumbs
from .render_conferences import _UNAFFILIATED
from .season_clock import football_format, season_clock
from .simulator_index import _bracket
from .team_sheets import TeamSheets, team_sheets

# Selection-day seed order. Week 16 is the last completed checkpoint before
# the Week 17 campus round in both archived seasons.
_CFP_FIELDS = {
    2024: ("Oregon", "Georgia", "Boise State", "Arizona State", "Texas", "Penn State",
           "Notre Dame", "Ohio State", "Tennessee", "Indiana", "SMU", "Clemson"),
    2025: ("Indiana", "Ohio State", "Georgia", "Texas Tech", "Oregon", "Ole Miss",
           "Texas A&M", "Oklahoma", "Alabama", "Miami", "Tulane", "James Madison"),
}
_CFP_HISTORY = "https://collegefootballplayoff.com/sports/2019/5/22/history"
# Selection-day paths by season. The top seeds choose sites, so do not carry these forward.
# https://collegefootballplayoff.com/documents/download/2026/12/20/2027_CFP_Bracket_Horizontal_2026-1219_B.pdf
_VERIFIED_CFP_SEMIFINAL_PAIRINGS = {
    2026: (("Sugar Bowl", "fiesta", "cotton"), ("Orange Bowl", "peach", "rose")),
}
_REGIONS = ("East", "West", "South", "Midwest")
_PATH = {"cfb": "/cfb/playoff", "cbb": "/cbb/bracket"}
_TITLE = {"cfb": "College Football Playoff simulator", "cbb": "March Madness bracket simulator"}


@dataclass
class Team:
    slug: str
    name: str
    rating: float | None
    seed: int | None = None
    region: str = ""
    bid: str = ""


@dataclass(frozen=True)
class Match:
    key: str
    label: str
    stage: int
    left: int
    right: int


class Bracket:
    """A node is either a team index or the winner of an earlier match."""

    def __init__(self, sport, rows, basis, rounds):
        self.sport = sport
        self.teams = [Team(r["slug"], r["canonical_name"], r["rating_num"]) for r in rows]
        self.rounds = rounds
        self.basis = basis
        self.selection = None  # the shared at-large selection of a projected basketball field
        self.results = {}  # fixed match node -> winner; independent of a fan's picks
        self.confirmed = False
        self.semifinals_verified = False
        self.matches = []
        self.entrants = [(i,) for i in range(len(rows))]
        self.probability = [[0.] * len(rows) for _ in rows]
        for a, team in enumerate(self.teams):
            for b in range(a):
                other = self.teams[b].rating
                p = .5 if team.rating is None or other is None else _win_probability(team.rating - other, sport_slug=sport)
                self.probability[a][b], self.probability[b][a] = p, 1 - p

    def match(self, stage, left, right, region=""):
        number = 1 + sum(m.stage == stage for m in self.matches)
        label = f"{self.rounds[stage]} {number}"
        if region:
            label = f"{region} · {label}"
        self.matches.append(Match(f"r{stage + 1}g{number}", label, stage, left, right))
        self.entrants.append(self.entrants[left] + self.entrants[right])
        return len(self.entrants) - 1

    def record_win(self, node, winner):
        """A later result also proves advancement through any missing earlier scores."""
        while node >= len(self.teams):
            if node in self.results:
                return self.results[node] == winner
            self.results[node] = winner
            game = self.matches[node - len(self.teams)]
            node = game.left if winner in self.entrants[game.left] else game.right
        return node == winner


def _leaders(standings):
    leaders = {}
    for row in standings:  # national rank breaks conference winning-percentage ties
        conference = row["conference"]
        if conference in _UNAFFILIATED:
            continue
        games = row["actual_conf_games"]
        pct = row["actual_conf_wins"] / games if games else 0
        if conference not in leaders or pct > leaders[conference][0]:
            leaders[conference] = pct, row
    return sorted((row for _, row in leaders.values()), key=lambda r: r["rank"])


def _football(standings, year, active, hfa, checkpoint, championships=None):
    rules = football_format(year)
    if active:
        leaders = _leaders(standings)
        if championships:
            by_name = {r["canonical_name"]: r for r in standings}
            for i, leader in enumerate(leaders):
                final = championships.get(leader["conference"])
                if final and final.winner in by_name:
                    leaders[i] = by_name[final.winner]
            leaders.sort(key=lambda r: r["rank"])
        leaders = leaders[:5]
        if len(leaders) < 5:
            return None
        automatic = {r["slug"] for r in leaders}
        at_large = [r for r in standings if r["slug"] not in automatic][:7]
        reserved = 4 if rules.champion_byes else 0
        rows = leaders[:reserved] + sorted(leaders[reserved:] + at_large, key=lambda r: r["rank"])
        byes = "four highest-rated champions" if reserved else "four highest-rated teams"
        basis = (f"Projected field from {checkpoint} CORS. Decided conference titles are fixed. Conference win "
                 "percentage projects undecided champions, with CORS breaking ties. The five highest-rated "
                 f"champions and seven at-large teams qualify. The {byes} receive byes.")
    else:
        by_name = {r["canonical_name"]: r for r in standings}
        if not all(name in by_name for name in _CFP_FIELDS[year]):
            return None
        rows = [by_name[name] for name in _CFP_FIELDS[year]]
        basis = (f'Historical field and seeds from the <a href="{_CFP_HISTORY}">College Football Playoff</a>. '
                 f"Reconstructed odds use {checkpoint} CORS before the first playoff game.")
    if len(rows) != rules.field_size:
        return None
    field = Bracket("cfb", rows, basis, rules.rounds)
    for seed, team in enumerate(field.teams, 1):
        team.seed = seed
        if active:
            final = (championships or {}).get(rows[seed - 1]["conference"])
            if team.slug in automatic:
                team.bid = "Conference champion" if final and final.winner == team.name else "Projected champion"
            else:
                team.bid = "At-large"
    slots = list(range(4))
    for home in range(4, 8):
        away = 15 - home  # seed 5 hosts 12, 6 hosts 11, 7 hosts 10, 8 hosts 9
        slots.append(field.match(0, home, away))
        # This pair can meet only here. All other pairs play on neutral fields.
        p = _win_probability(rows[home]["rating_num"] - rows[away]["rating_num"] + hfa, sport_slug="cfb")
        field.probability[home][away], field.probability[away][home] = p, 1 - p
    slots = _bracket(slots)
    for stage in range(1, 4):
        slots = [field.match(stage, a, b) for a, b in zip(slots[::2], slots[1::2])]
    return field


@dataclass(frozen=True)
class Selection:
    """A projected basketball field: automatic qualifiers in CORS order, then the
    at-large teams and the teams left out, both in CORS WAB order."""

    automatic: tuple
    at_large: tuple
    out: tuple
    sheets: TeamSheets

    def key(self, row, delta=0.):
        return _wab_key(self.sheets, row, delta)


def _wab_key(sheets, row, delta=0.):
    """At-large order: most CORS WAB first, CORS rank breaking ties."""
    return -(sheets.teams[row["slug"]].wab + delta), row["rank"], row["slug"]


def select_field(standings, sheets, rules):
    """The one at-large selection that the bracket and the bubble page share."""
    leaders = _leaders(standings)[:32]
    automatic = {r["slug"] for r in leaders}
    rest = sorted((r for r in standings if r["slug"] not in automatic), key=lambda r: _wab_key(sheets, r))
    bids = max(rules.field_size - len(leaders), 0)
    return Selection(tuple(leaders), tuple(rest[:bids]), tuple(rest[bids:]), sheets)


def _standings(con, season_id, checkpoint):
    return con.execute(
        "SELECT p.slug,p.canonical_name,p.provider_id,r.rating_num,r.rank,r.conference,"
        "b.actual_conf_wins,b.actual_conf_games FROM rankings r JOIN checkpoints cp USING(checkpoint_id) "
        "JOIN programs p USING(program_id) LEFT JOIN conference_sim_baselines b USING(season_id,program_id) "
        "WHERE cp.season_id=? AND cp.code=? ORDER BY r.rank,p.slug", (season_id, checkpoint),
    ).fetchall()


def field_selection(con, year):
    """The projected field for an active basketball season from its latest ranking, or None."""
    if season_clock(con, "cbb", year).phase not in ("regular", "conf_champs"):
        return None
    return _projected_selection(con, year)


@lru_cache(maxsize=8)
def _projected_selection(con, year):
    season = con.execute(
        "SELECT s.*,p.current_season FROM seasons s JOIN sports p USING(sport_id) "
        "WHERE p.slug='cbb' AND s.year=?", (year,),
    ).fetchone()
    if not season or year != season["current_season"] or season["is_final"]:
        return None
    sheets = team_sheets(con, year)
    if sheets is None:
        return None
    standings = _standings(con, season["season_id"], season["latest_checkpoint"])
    return select_field(standings, sheets, basketball_format(year))


def _project_basketball(selection, checkpoint, rules):
    leaders, at_large = list(selection.automatic), list(selection.at_large)
    automatic = {r["slug"] for r in leaders}
    # Seeds stay in CORS order: only membership of the at-large group follows WAB.
    rows = sorted(leaders + sorted(at_large, key=lambda r: (r["rank"], r["slug"])), key=lambda r: r["rank"])
    if len(rows) != rules.field_size:
        return None

    # If the release has too few leaders to form six pairs, fill the unused
    # play-ins with at-large pairs as well as filling the vacant field bids.
    auto_games = min(rules.play_in_games // 2, len(leaders) // 2)
    at_large_games = rules.play_in_games - auto_games
    basis = (f"Projected {rules.field_size}-team field from {checkpoint} CORS. Conference win percentage "
             f"selects each league leader, with CORS breaking ties. The {len(leaders)} highest-ranked "
             f"leaders qualify automatically. The remaining {len(at_large)} at-large bids go by CORS WAB "
             "(wins above bubble), with CORS breaking ties. "
             f"The {rules.opening_round} ({rules.play_in_games} play-in games) pairs the bottom "
             f"{2 * auto_games} automatic qualifiers and bottom {2 * at_large_games} at-large teams within "
             f"each group. The winners join {64 - rules.play_in_games} teams with byes in the Round of 64. "
             "Each seed line reverses the order of the four regions.")
    field = Bracket("cbb", rows, basis, rules.rounds)
    field.selection = selection
    groups = {"At-large": [], "Automatic": []}
    for i, team in enumerate(field.teams):
        team.bid = "Automatic" if team.slug in automatic else "At-large"
        groups[team.bid].append(i)
    slots = []
    for group, games in ((groups["At-large"], at_large_games), (groups["Automatic"], auto_games)):
        byes = len(group) - 2 * games
        slots.extend((i, i) for i in group[:byes])
        pool = group[byes:]
        # Strongest vs. weakest in each play-in pool. The better rank places
        # the shared slot on the same S-curve as the teams with byes.
        for a, b in zip(pool[:games], reversed(pool[games:]), strict=True):
            slots.append((a, field.match(0, a, b)))
    regions = [[] for _ in _REGIONS]
    for place, (_, node) in enumerate(sorted(slots)):
        line, pos = divmod(place, 4)
        region = 3 - pos if line % 2 else pos
        regions[region].append(node)
        for i in field.entrants[node]:
            field.teams[i].seed, field.teams[i].region = line + 1, _REGIONS[region]
    regions = [_bracket(slots) for slots in regions]
    for stage in range(1, 5):
        for i, slots in enumerate(regions):
            regions[i] = [field.match(stage, a, b, _REGIONS[i]) for a, b in zip(slots[::2], slots[1::2])]
    east, west, south, midwest = (slots[0] for slots in regions)
    field.match(6, field.match(5, east, midwest), field.match(5, west, south))
    return field


def _historical_basketball(standings, rounds, checkpoint, cutoff, rules):
    """Repeated team IDs connect each archived matchup to its feeders.

    Scores and forecast columns have no part in pricing or advancing either side.
    """
    if [len(r["games"]) for r in rounds] != [rules.play_in_games, 32, 16, 8, 4, 2, 1]:
        return None
    ids = {g[side]["team_id"] for r in rounds[:2] for g in r["games"] for side in ("away", "home")}
    rows = [r for r in standings if r["provider_id"] in ids]
    if len(rows) != rules.field_size or len(ids) != rules.field_size:
        return None
    basis = (f"Historical {rules.field_size}-team tournament field and matchups. Reconstructed odds use "
             f"{checkpoint} CORS from {escape(cutoff)}, before the {rules.opening_round}.")
    field = Bracket("cbb", rows, basis, rules.rounds)
    feeder = {r["provider_id"]: i for i, r in enumerate(rows)}
    used = set()
    for stage, rnd in enumerate(rounds):
        prior_nodes = len(field.entrants)
        for game in rnd["games"]:
            a, b = game["home"]["team_id"], game["away"]["team_id"]
            left, right = feeder.get(a), feeder.get(b)
            if left is None or right is None or left == right or left in used or right in used:
                return None
            if max(left, right) >= prior_nodes or (stage > 1 and min(left, right) < len(rows)):
                return None
            node = field.match(stage, left, right)
            feeder[a] = feeder[b] = node
            used.update((left, right))
    if len(set(field.entrants[-1])) != rules.field_size:
        return None
    _number_regions(field)
    return field


def _number_regions(field):
    """Name each Elite Eight subtree after its place in the Final Four pairings.

    The archive records matchups but neither seeds nor region names.
    """
    count = len(field.teams)
    title = field.matches[-1]
    semifinals = (field.matches[title.left - count], field.matches[title.right - count])
    for number, root in enumerate((node for semi in semifinals for node in (semi.left, semi.right)), 1):
        region = f"Region {number}"
        for team in field.entrants[root]:
            field.teams[team].region = region
        for node in _games_under(field, root):
            match = field.matches[node - count]
            if match.stage:
                field.matches[node - count] = replace(match, label=f"{region} · {match.label}")


def _pregame_checkpoint(con, sport, season, games):
    """Football checkpoints close a week. Basketball checkpoints open a slate."""
    week = min((g.week for g in games if g.week is not None), default=None)
    start = min((g.start for g in games if g.start), default=None)
    played = any(g.winner for g in games)
    for cp in con.execute(
        "SELECT checkpoint_id,code,cutoff_utc,julianday(cutoff_utc)<julianday(?) AS before_start "
        "FROM checkpoints WHERE season_id=? AND code!='FINAL' ORDER BY sort_order DESC",
        (start, season["season_id"]),
    ):
        code = cp["code"]
        if sport == "cbb" and start and cp["cutoff_utc"]:
            if cp["before_start"]:
                return cp
        elif week is not None and code.startswith("W") and code[1:].isdigit():
            if int(code[1:]) < week or (sport == "cbb" and int(code[1:]) == week):
                return cp
        elif code == "PRESEASON" or (not played and code == season["latest_checkpoint"]):
            return cp
    return None


def _cfp_semifinals(year, quarterfinals):
    """Require a one-to-one match between the four bowl names and the four feeders."""
    paths = _VERIFIED_CFP_SEMIFINAL_PAIRINGS.get(year, ())
    bowls = {bowl for _, left, right in paths for bowl in (left, right)}
    nodes = {}
    for node, label in quarterfinals.items():
        tokens = bowls.intersection(re.findall(r"[a-z]+", label.casefold()))
        if len(tokens) != 1:
            return ()
        nodes[tokens.pop()] = node
    if len(nodes) != 4:
        return ()
    return tuple((name, nodes[left], nodes[right]) for name, left, right in paths)


def _live_bracket(con, sport, season, clock):
    """Connect real fixtures by repeated participants. Never fill gaps with projected teams."""
    games, rules = clock.games, clock.format
    names = {name for g in games for name in (g.home, g.away)}
    if len(names) != rules.field_size or any(g.stage is None for g in games):
        return None
    cp = _pregame_checkpoint(con, sport, season, games)
    rows = [r for r in con.execute(
        "SELECT p.slug,p.canonical_name,r.rating_num FROM programs p "
        "LEFT JOIN rankings r ON r.program_id=p.program_id AND r.checkpoint_id=? "
        "WHERE p.sport_id=? ORDER BY r.rank,p.slug", (cp["checkpoint_id"] if cp else None, season["sport_id"]),
    ) if r["canonical_name"] in names]
    if len(rows) != rules.field_size:
        return None
    basis = f"Confirmed {rules.field_size}-team field. Completed games are fixed."
    finished = any(g.stage == len(rules.rounds) - 1 and g.winner for g in games)
    if cp and not finished:
        basis += f' Remaining games use {escape(cp["code"])} CORS.'
    if not finished and any(r["rating_num"] is None for r in rows):
        basis += " Matchups missing a pre-tournament rating use even odds."
    field = Bracket(sport, rows, basis, rules.rounds)
    field.confirmed = True
    index = {t.name: i for i, t in enumerate(field.teams)}
    slots = list(range(len(rows)))
    modeled = []
    quarterfinals = {}
    for stage, size in enumerate(clock.round_sizes):
        feeders = {i: node for node in slots for i in field.entrants[node]}
        used, made = set(), []
        for g in games:
            if g.stage != stage:
                continue
            a, b = index[g.home], index[g.away]
            left, right = feeders[a], feeders[b]
            if (left == right or left in used or right in used or
                    field.results.get(left, a) != a or field.results.get(right, b) != b):
                return None
            node = field.match(stage, left, right)
            if sport == "cfb" and stage == 1:
                quarterfinals[node] = g.label
            used.update((left, right))
            made.append(node)
            if g.winner:
                if not field.record_win(left, a) or not field.record_win(right, b):
                    return None
                field.results[node] = index[g.winner]
            if sport == "cfb" and stage == 0:
                home, away = field.teams[a].rating, field.teams[b].rating
                if home is not None and away is not None:
                    p = _win_probability(home - away + season["home_advantage"], sport_slug="cfb")
                    field.probability[a][b], field.probability[b][a] = p, 1 - p
        remaining = [node for node in slots if node not in used]
        if stage == 0:
            if len(made) != size:
                return None
            slots = made + remaining  # the remaining teams have byes
            continue
        if sport == "cfb" and stage == 2:
            # One listed semifinal also fixes the only possible other pair.
            if made:
                field.semifinals_verified = len(quarterfinals) == 4
            elif paths := _cfp_semifinals(season["year"], quarterfinals):
                made.extend(field.match(stage, left, right, name) for name, left, right in paths)
                remaining = []
                field.semifinals_verified = True
        if len(remaining) > 2:
            modeled.append(rules.rounds[stage])
        made.extend(field.match(stage, left, right) for left, right in zip(remaining[::2], remaining[1::2]))
        if len(made) != size:
            return None
        slots = made
    if modeled:
        field.basis += (" Unlisted matchups pair adjacent games in schedule order "
                        f"({', '.join(modeled)}). These pairings may change.")
    if sport == "cbb":
        _number_regions(field)
    return field


def _known_games(clock):
    """Keep confirmed teams and results visible while the provider fills open slots."""
    out = ["<p>The field is being loaded. Full bracket odds will appear when all participants are known.</p>",
           "<h2>Confirmed games</h2><ul>"]
    for game in clock.games:
        home, away = escape(game.home or "TBD"), escape(game.away or "TBD")
        matchup = f"{home} vs. {away}"
        if game.winner:
            loser = away if game.winner == game.home else home
            matchup = (f"{home} {game.home_score}–{game.away_score} {away} · "
                       f"{loser} eliminated (0.0% title chance)")
        out.append(f"<li>{escape(game.label)} · {matchup}</li>")
    return "".join(out) + "</ul>"


def load_bracket(con, sport, year):
    return _load_bracket(con, sport, year, con.total_changes)


@lru_cache(maxsize=32)
def _load_bracket(con, sport, year, _revision):
    season = con.execute(
        "SELECT s.*,p.current_season FROM seasons s JOIN sports p USING(sport_id) "
        "WHERE p.slug=? AND s.year=?", (sport, year),
    ).fetchone()
    if not season:
        return None
    clock = season_clock(con, sport, year) if year == season["current_season"] else None
    active = clock is not None and clock.phase != "final"
    replay = sport == "cfb" and year in _CFP_FIELDS and season["is_final"]
    if clock and clock.games and not replay:
        return _live_bracket(con, sport, season, clock)
    if sport == "cbb":
        rules = basketball_format(year)
    cutoff = ""
    if active:
        checkpoint = season["latest_checkpoint"]
    elif sport == "cfb" and year in _CFP_FIELDS:
        checkpoint = "W16"
    elif sport == "cbb":
        archive = con.execute("SELECT games_json_zlib FROM tournaments WHERE sport_id=? AND year=?",
                              (season["sport_id"], year)).fetchone()
        if archive is None:
            return None
        rounds = json.loads(zlib.decompress(archive[0]))
        if not rounds:
            return None
        cp = con.execute(
            "SELECT code,cutoff_utc FROM checkpoints WHERE season_id=? AND code LIKE 'W%' AND cutoff_utc!='' "
            "AND julianday(cutoff_utc) < (SELECT MIN(julianday(start_utc)) FROM games "
            "WHERE season_id=? AND ncaa_round=? HAVING COUNT(*)=? AND COUNT(julianday(start_utc))=COUNT(*)) "
            "ORDER BY sort_order DESC LIMIT 1",
            (season["season_id"], season["season_id"], rounds[0]["name"], rules.play_in_games),
        ).fetchone()
        if cp is None:
            return None
        checkpoint, cutoff = cp
    else:
        return None

    if sport == "cbb" and active:
        selection = field_selection(con, year)
        return None if selection is None else _project_basketball(selection, checkpoint, rules)
    standings = _standings(con, season["season_id"], checkpoint)
    if sport == "cfb":
        return _football(standings, year, active, season["home_advantage"], checkpoint,
                         clock.championships if active else None)
    return _historical_basketball(standings, rounds, checkpoint, cutoff, rules)


def _tournament_field_size(year):
    """Men's NCAA field sizes for the eras without first-round byes."""
    if year >= 2011:
        return basketball_format(year).field_size
    if year >= 2001:
        return 65
    if year >= 1985:
        return 64
    return None


@lru_cache(maxsize=128)
def champion_odds(con, year):
    """The archived champion's exact pre-tournament title odds, or None.

    Tournament games are linked in tipoff order by repeated program IDs, so
    rounds split by venue still form one bracket. A game between two teams that
    have already lost is a consolation game and has no part in the bracket. Odds
    need the whole field: an incomplete archive would price a smaller bracket.
    """
    size = _tournament_field_size(year)
    season = con.execute(
        "SELECT s.season_id FROM seasons s JOIN sports p USING(sport_id) WHERE p.slug='cbb' AND s.year=?", (year,)
    ).fetchone()
    if size is None or season is None:
        return None
    games = con.execute(
        "SELECT home_program_id,away_program_id,home_score,away_score,"
        "COALESCE(NULLIF(start_utc,''),game_date) AS tipoff FROM games "
        "WHERE season_id=? AND ncaa_round!='' ORDER BY tipoff,game_id", (season[0],),
    ).fetchall()
    if not games or any(not g["tipoff"] for g in games):
        return None
    lost, played, order = set(), [], {}
    for g in games:
        a, b = g["home_program_id"], g["away_program_id"]
        if a is None or b is None or a == b or g["home_score"] is None or g["away_score"] is None \
                or g["home_score"] == g["away_score"]:
            return None
        if a in lost and b in lost:
            continue
        if a in lost or b in lost:
            return None
        order.setdefault(a, len(order))
        order.setdefault(b, len(order))
        winner, loser = (a, b) if g["home_score"] > g["away_score"] else (b, a)
        lost.add(loser)
        played.append((a, b, winner))
    if len(order) != size or len(played) != size - 1:
        return None
    champion, = set(order) - lost

    first = games[0]["tipoff"]
    cp = con.execute(
        "SELECT code FROM checkpoints WHERE season_id=? AND code LIKE 'W%' AND cutoff_utc!='' "
        "AND julianday(cutoff_utc) < julianday(?) ORDER BY sort_order DESC LIMIT 1", (season[0], first),
    ).fetchone()
    if cp is None:
        return None
    ratings = {r["program_id"]: r for r in con.execute(
        "SELECT r.program_id,p.slug,p.canonical_name,r.rating_num FROM rankings r "
        "JOIN checkpoints cp USING(checkpoint_id) JOIN programs p USING(program_id) "
        "WHERE cp.season_id=? AND cp.code=?", (season[0], cp[0]),
    )}
    if not set(order) <= ratings.keys():
        return None
    ids = sorted(order, key=order.get)
    stages = len(_tournament_rounds(size))
    field = Bracket("cbb", [ratings[i] for i in ids], "", _tournament_rounds(size))
    node, depth = {pid: i for i, pid in enumerate(ids)}, [0] * len(ids)
    for a, b, winner in played:
        stage = max(depth[node[a]], depth[node[b]])
        if stage >= stages:
            return None
        made = field.match(stage, node[a], node[b])
        depth.append(stage + 1)
        node[winner] = made
    if sorted(field.entrants[-1]) != list(range(len(ids))):
        return None
    final = field.matches[-1]
    odds = calculate(field, {}).odds
    return ratings[champion]["canonical_name"], odds[ids.index(champion)][final.stage], cp[0]


def _tournament_rounds(size):
    return tuple(f"Round {n}" for n in range(1, 8 if size > 64 else 7))


@dataclass
class Scenario:
    odds: list
    choices: list
    selected: dict
    forced: dict  # includes results and the earlier wins required by a later pick


def _resolve_bracket(field, query):
    count = len(field.teams)
    by_slug = {t.slug: i for i, t in enumerate(field.teams)}
    eligible = list(field.entrants[:count])
    choices, selected = [], {}
    for node, match in enumerate(field.matches, count):
        possible = eligible[match.left] + eligible[match.right]
        choices.append(possible)
        if node in field.results:
            eligible.append((field.results[node],))
            continue
        team = by_slug.get(query.get("pick_" + match.key))
        if team in possible:
            selected[node] = team
            eligible.append((team,))
        else:
            eligible.append(possible)

    # A late-round winner must also win its own path. Earlier explicit locks
    # have already removed contradictory later picks from the eligible lists.
    forced = field.results | selected
    for node in reversed(range(count, len(field.entrants))):
        if node in forced:
            game = field.matches[node - count]
            team = forced[node]
            child = game.left if team in field.entrants[game.left] else game.right
            if child >= count:
                forced[child] = team
    return choices, selected, forced


_ODDS_VERSION = 1  # Bump when the correlated bracket algorithm or its random draws change.
_TRIALS = 8192
_ODDS_LOCKS = defaultdict(Lock)


def bracket_covariance(con, field, year):
    slug_to_id = dict(con.execute(
        "SELECT p.slug, p.program_id FROM programs p JOIN sports s ON s.sport_id=p.sport_id WHERE s.slug=?",
        (field.sport,),
    ))
    cov, _ = posterior_covariance(con, field.sport, year, [slug_to_id.get(t.slug) for t in field.teams])
    return cov


@dataclass(frozen=True)
class _OddsInputs:
    """The same immutable field and settings drive export, lookup and fallback."""
    sport: str
    teams: tuple
    rounds: tuple
    matches: tuple
    probability: tuple
    forced: tuple
    covariance: tuple
    c_team: float
    trials: int
    seed: int
    margin_error: float
    version: int

    def simulate(self):
        return correlated_bracket_odds(
            self, dict(self.forced), self.covariance, sport_slug=self.sport,
            c_team=self.c_team, trials=self.trials, seed=self.seed,
        )

    @lru_cache(maxsize=64)
    def fingerprint(self):
        return sha256(json.dumps(self, default=vars, sort_keys=True).encode()).digest()

    def checksum(self, payload):
        return sha256(self.fingerprint() + payload.encode()).hexdigest()


def _odds_inputs(field, forced, covariance, c_team, trials):
    return _OddsInputs(
        field.sport, tuple((t.slug, t.seed, t.region, t.rating) for t in field.teams),
        tuple(field.rounds), tuple(field.matches), tuple(map(tuple, field.probability)),
        tuple(sorted(forced.items())), tuple(map(tuple, covariance)), c_team, trials,
        _SEED, _MARGIN_ERROR[field.sport], _ODDS_VERSION,
    )


def bracket_odds_rows(con):
    """Historical basketball adds a full large simulation per season to every export."""
    for sport, current in con.execute("SELECT slug,current_season FROM sports WHERE slug IN ('cfb','cbb')"):
        years = {current, *_CFP_FIELDS} if sport == "cfb" else {current}
        for year in sorted(years):
            field = load_bracket(con, sport, year)
            if field is None:
                continue
            _, _, forced = _resolve_bracket(field, {})
            inputs = _odds_inputs(field, forced, bracket_covariance(con, field, year), DEFAULT_SCALE, _TRIALS)
            payload = json.dumps(inputs.simulate(), separators=(",", ":"))
            yield f"bracket_odds:{sport}:{year}", inputs.checksum(payload) + ":" + payload


@lru_cache(maxsize=64)
def _cached_correlated_odds(inputs):
    return tuple(tuple(row) for row in inputs.simulate())


def calculate_correlated(field, query, *, con=None, year=None, covariance=None, c_team=DEFAULT_SCALE, trials=_TRIALS):
    """Advancement odds carrying one consistent strength shock per team across rounds."""
    choices, selected, forced = _resolve_bracket(field, query)
    count = len(field.teams)
    if covariance is None and con is not None:
        covariance = bracket_covariance(con, field, year)
    if covariance is None:
        v = DEFAULT_VARIANCE.get(field.sport, 29.0)
        cov = tuple(tuple(v if i == j else 0.0 for j in range(count)) for i in range(count))
    else:
        cov = tuple(tuple(float(x) for x in row) for row in covariance)
    if not selected:
        inputs = _odds_inputs(field, forced, cov, c_team, trials)
        if con is not None:
            row = con.execute("SELECT value FROM meta WHERE key=?", (f"bracket_odds:{field.sport}:{year}",)).fetchone()
            if row and isinstance(row[0], str):
                checksum, _, payload = row[0].partition(":")
                if checksum == inputs.checksum(payload):
                    return Scenario(json.loads(payload), choices, selected, forced)
        # lru_cache alone allows concurrent misses to run the same simulation.
        with _ODDS_LOCKS[field.sport, year]:
            odds = _cached_correlated_odds(inputs)
        return Scenario([list(row) for row in odds], choices, selected, forced)
    odds = picked_bracket_odds(field, forced, cov, c_team=c_team, trials=trials)
    return Scenario(odds, choices, selected, forced)


def calculate(field, query):
    """Propagate exact win mass through disjoint sub-brackets with fixed ratings."""
    count = len(field.teams)
    choices, selected, forced = _resolve_bracket(field, query)

    odds = [[1.] + [0.] * (len(field.rounds) - 1) for _ in field.teams]
    winners = [{i: 1.} for i in range(count)]
    for node, game in enumerate(field.matches, count):
        if game.stage == 0:  # teams with a bye already reached the next round
            odds[game.left][0] = odds[game.right][0] = 0.
        if node in forced:
            advanced = {forced[node]: 1.}
        else:
            left, right = winners[game.left], winners[game.right]
            advanced = dict.fromkeys(left.keys() | right.keys(), 0.)
            for a, weight_a in left.items():
                prices = field.probability[a]
                for b, weight_b in right.items():
                    paired = weight_a * weight_b
                    a_wins = paired * prices[b]
                    advanced[a] += a_wins
                    advanced[b] += paired - a_wins
        for team, chance in advanced.items():
            odds[team][game.stage] = chance
        winners.append(advanced)
    return Scenario(odds, choices, selected, forced)


def _resolve_pick_aliases(con, sport_id, field, query):
    if not any(key.startswith("pick_") for key in query):
        return query
    slugs = {t.slug for t in field.teams}
    resolved = None
    for key, value in query.items():
        if key.startswith("pick_") and value and value not in slugs:
            program = lookup_program(con, sport_id, value)
            if program is not None and program["slug"] in slugs:
                if resolved is None:
                    resolved = dict(query)
                resolved[key] = program["slug"]
    return resolved if resolved is not None else query


def render_bracket(con, sport, query):
    row = con.execute("SELECT sport_id,current_season FROM sports WHERE slug=?", (sport,)).fetchone()
    if row is None:
        return None
    sport_id, current = row[0], row[1]
    years = sorted({current, *(_CFP_FIELDS if sport == "cfb" else range(2021, current))}, reverse=True)
    year = query.get("year", str(current))
    if year not in {str(y) for y in years}:
        return None
    year = int(year)
    path, title = _PATH[sport], _TITLE[sport]
    body = [f"<h1>{year} {title}</h1>",
            form(path, [select("year", "Season", [(y, y) for y in years], year)], "Open bracket")]
    if sport == "cfb":
        body.append(f'<p><a href="/cfb/resume?season={year}">Compare Strength of Record and wins above the CFP cutline</a></p>')
    field = load_bracket(con, sport, year)
    # The season names the bracket; picks are view state. The current season keeps the bare path.
    canonical = path if year == current else f"{path}?year={year}"
    crumbs = sport_crumbs(sport, (canonical, f"{year} {title}"))
    if field is None:
        clock = season_clock(con, sport, year) if year == current else None
        body.append(_known_games(clock) if clock and clock.games else
                    "<p>The archive has no complete bracket with pre-tournament ratings for this season.</p>")
        return _layout(con, title, "".join(body), sport_slug=sport, active="bracket", canonical_path=canonical,
                       description=f"{year} {title}: CORS advancement odds appear once the field is set.",
                       breadcrumbs=crumbs)
    resolved_query = _resolve_pick_aliases(con, sport_id, field, query)
    independent = query.get("sim_mode") == "independent"
    if independent:
        scenario = calculate(field, resolved_query)
    else:
        scenario = calculate_correlated(field, resolved_query, con=con, year=year)
    body.append(f'<div id="bracket-results"><p>{field.basis}</p>')
    body.append('<p><a href="/cbb/bubble">Bubble Watch: the at-large cut line by CORS WAB</a></p>' if field.selection else "")
    venue = ("Seeds 5–8 host the first round. The quarterfinals, semifinals and title game use neutral fields."
             if sport == "cfb" else "All games use neutral courts.")
    complete = len(field.results) == len(field.matches)
    default_href = f"{path}?year={year}" if year != current else path
    toggle_href = f"{default_href}{'&' if '?' in default_href else '?'}sim_mode=independent"
    switch_href = default_href if independent else toggle_href
    if scenario.selected:
        picks = [("pick_" + field.matches[node - len(field.teams)].key, field.teams[i].slug)
                 for node, i in scenario.selected.items()]
        switch_href += ("&" if "?" in switch_href else "?") + urlencode(picks)
    if complete:
        champion = field.teams[field.results[len(field.entrants) - 1]]
        body.append(f"<p><strong>National champion · {escape(champion.name)}</strong></p>")
    elif independent:
        body.append(f'<p>{venue} Exact independent odds use every possible matchup and fixed CORS ratings. '
                    f'<a href="#bracket-picks">Pick games</a> · '
                    f'<a href="{escape(switch_href)}">Switch to One Season, One Team</a></p>')
    else:
        body.append(f'<p>{venue} Odds use One Season, One Team so a team’s strength carries across rounds '
                    f'while each matchup keeps its CORS win chance. <a href="#bracket-picks">Pick games</a> · '
                    f'<a href="{escape(switch_href)}">Compare independent odds</a></p>')
    sections = _sections(field, sport)
    regions = sections[:-1] if sport == "cbb" else []

    def team_link(team, text):
        return f'<a href="/{sport}/teams/{escape(team.slug)}/{year}">{text}</a>'

    if regions:
        body.append('<h2>The field</h2><div class="bracket-field">')
        for name, root, _ in regions:
            body.append(_field_panel(field, scenario, name, root, team_link))
        body.append("</div>")

    heads = ("Team", *field.rounds[1:], "National Champion")
    body.append('<h2>Advancement odds</h2><div class="table-scroll"><table id="advancement" class="bracket-odds">'
                "<thead><tr>" + "".join(f'<th scope="col">{h}</th>' for h in heads) + "</tr></thead>")
    names = [f"#{t.seed} {escape(t.name)}" if t.seed else escape(t.name) for t in field.teams]
    groups = [(name, sorted((i for i, t in enumerate(field.teams) if t.region == name),
                            key=lambda i: (field.teams[i].seed or 0, i))) for name, _, _ in regions]
    for name, members in groups or [("", range(len(field.teams)))]:
        body.append("<tbody>")
        if name:
            body.append(f'<tr class="bracket-group"><th scope="rowgroup" colspan="{len(heads)}">{name}</th></tr>')
        for i in members:
            team = field.teams[i]
            body.append(f'<tr><th scope="row">{team_link(team, names[i])}'
                        + (f" · {team.bid}" if team.bid else "") + "</th>"
                        + "".join(f'<td data-probability="{p:.12g}">{p:.1%}</td>' for p in scenario.odds[i])
                        + "</tr>")
        body.append("</tbody>")
    body.append('</table></div>')
    if query.get("sim_mode") == "compare" and not scenario.selected and not complete:
        body.append(render_correlated_comparison_panel(con, sport, field=field))
    body.append('</div>')
    scripts = ()
    if complete:
        body.append('<h2 id="bracket-picks">Results</h2>')
    else:
        reset_href = toggle_href if independent else default_href
        sim_mode_input = '<input type="hidden" name="sim_mode" value="independent">' if independent else ""
        script = _versioned_asset(con, "/cfb/assets/bracket-picks.js")
        scripts = (f'<script src="{escape(script)}" defer></script>',)
        body.append('<h2 id="bracket-picks">Pick a bracket</h2>'
                    '<p>Selecting a winner updates the odds and advances that team through earlier rounds. Changing an earlier pick clears '
                    'later picks it rules out.</p>'
                    f'<form id="bracket-form" action="{path}#advancement" method="get" autocomplete="off">'
                    f'<input type="hidden" name="year" value="{year}">{sim_mode_input}'
                    '<div class="bracket-tools">'
                    f'<span role="status">{plural(len(scenario.selected), "pick")}</span>'
                    '<button type="button" hidden>Retry</button>'
                    '<a href="#advancement">View odds</a>'
                    f'<a id="bracket-reset" href="{escape(reset_href)}">Reset picks</a></div>')
    for name, root, games in sections:
        if name:
            body.append(f'<section class="bracket-region"><h3>{name}</h3>')
        body.append(_pick_grid(field, scenario, names, root, games, "h4" if name else "h3"))
        if name:
            body.append("</section>")
    if not complete:
        body.append('<button type="submit">Recalculate odds</button></form>')
    description = (f"{year} {title}: {champion.name} won the national championship." if complete else
                   f"{year} {title}: exact CORS advancement and title odds for all {plural(len(field.teams), 'team')}, "
                   "with a bracket you can pick game by game.")
    return _layout(con, f"{year} {title} | SportsRank", "".join(body), sport_slug=sport, active="bracket",
                   canonical_path=canonical, breadcrumbs=crumbs, description=description, extra_head=scripts)


def _games_under(field, node):
    """Match nodes in the sub-bracket that ends at node, feeders first."""
    count = len(field.teams)
    if node < count:
        return []
    match = field.matches[node - count]
    return [*_games_under(field, match.left), *_games_under(field, match.right), node]


def _sections(field, sport):
    """(heading, final node, match nodes) for each region and then the national rounds."""
    count = len(field.teams)
    last = count + len(field.matches) - 1
    if sport != "cbb":
        return [("", last, set(range(count, last + 1)))]
    regions = []
    for node, match in enumerate(field.matches, count):
        if match.stage == 4:
            regions.append((field.teams[field.entrants[node][0]].region, node, set(_games_under(field, node))))
    regions.sort(key=lambda r: (_REGIONS.index(r[0]) if r[0] in _REGIONS else len(_REGIONS), r[0]))
    national = {node for node, match in enumerate(field.matches, count) if match.stage >= 5}
    return [*regions, ("Final Four and championship", last, national)]


def _field_panel(field, scenario, name, root, team_link):
    """One region's seed lines, or its first-round pairings where the archive has no seeds."""
    count = len(field.teams)

    def lines(node):
        if node < count:
            return [(node,)]
        match = field.matches[node - count]
        if match.stage == 0:  # a play-in fills one line of the Round of 64
            return [tuple(sorted(field.entrants[node]))]
        return lines(match.left) + lines(match.right)

    slots = lines(root)
    seeded = all(field.teams[i].seed for slot in slots for i in slot)
    if seeded:
        slots.sort(key=lambda slot: field.teams[slot[0]].seed)
    out = [f'<section><h3>{name}</h3><table class="bracket-lines"><thead><tr>'
           f'<th scope="col">{"Seed" if seeded else "Game"}</th><th scope="col">Team</th>'
           '<th scope="col">Title</th></tr></thead><tbody>']
    for place, slot in enumerate(slots):
        line = field.teams[slot[0]].seed if seeded else place // 2 + 1
        teams = "".join(f'<span class="bracket-entrant">{team_link(field.teams[i], escape(field.teams[i].name))}</span>'
                        for i in slot)
        odds = "".join(f'<span class="bracket-entrant">{scenario.odds[i][-1]:.1%}</span>' for i in slot)
        out.append(f'<tr><th scope="row">{line}</th><td>{teams}</td><td>{odds}</td></tr>')
    out.append("</tbody></table></section>")
    return "".join(out)


def _pick_grid(field, scenario, names, root, games, heading):
    """Rounds as columns, each game level with the games that feed it, as on a printed bracket.

    Narrow screens ignore the placement and stack the rounds in document order.
    """
    count = len(field.teams)
    span, row = {}, {}

    def measure(node):
        if node not in games:
            return 0
        match = field.matches[node - count]
        span[node] = max(2, measure(match.left) + measure(match.right))
        return span[node]

    def place(node, start):
        if node in games:
            row[node] = start
            match = field.matches[node - count]
            place(match.left, start)
            place(match.right, start + span.get(match.left, 0))

    measure(root)
    place(root, 2)  # the round headings take the first row
    stages = sorted({field.matches[node - count].stage for node in games})
    out = [f'<div class="bracket-grid" style="--cols:{len(stages)}">']
    for column, stage in enumerate(stages, 1):
        out.append(f'<{heading} class="bracket-round-head" style="--col:{column}">{field.rounds[stage]}</{heading}>')
        for node in sorted((n for n in games if field.matches[n - count].stage == stage), key=row.get):
            match = field.matches[node - count]
            feeders = sum(side in games for side in (match.left, match.right))
            joint = ("", " bracket-feed", " bracket-join")[feeders]
            out.append(f'<div class="bracket-game{joint}" style="--col:{column};--row:{row[node]};'
                       f'--span:{span[node]}">{_pick(field, scenario, names, node)}</div>')
    out.append("</div>")
    return "".join(out)


def _pick(field, scenario, names, node):
    count = len(field.teams)
    match = field.matches[node - count]

    def participant(side):
        if side < count:
            return names[side]
        feeder = field.matches[side - count]
        if side in scenario.forced:
            return f'<a href="#{feeder.key}">{names[scenario.forced[side]]}</a>'
        return f'<a href="#{feeder.key}">Winner of {feeder.label}</a>'

    out = [f'<fieldset id="{match.key}"><legend>{match.label}</legend>']
    if max(match.left, match.right) >= count:
        out.append(f"<p>{participant(match.left)} vs. {participant(match.right)}</p>")
    if node in field.results:
        winner = field.results[node]
        for team in scenario.choices[node - count]:
            result = "Advanced · 100.0%" if team == winner else "Eliminated · 0.0%"
            out.append(f"<p>{names[team]} <small>{result}</small></p>")
        return "".join(out) + "</fieldset>"
    choice = scenario.selected.get(node)
    winner = scenario.forced.get(node)
    options = scenario.choices[node - count]
    if len(options) > 2:
        caption = names[winner] if winner is not None else "Choose a winner"
        if winner is not None and choice is None:
            caption += " (later pick)"
        out.append(f"<details><summary>{caption}</summary>")
    for team in options:
        checked = " checked" if team == choice else ""
        implied = " · later pick" if team == winner and choice is None else ""
        out.append(f'<label><input type="radio" name="pick_{match.key}" '
                   f'value="{escape(field.teams[team].slug)}"{checked}> {names[team]}'
                   f" <small>{scenario.odds[team][match.stage]:.1%}{implied}</small></label>")
    if len(options) > 2:
        out.append("</details>")
    if choice is not None:
        out.append(f'<label class="bracket-clear"><input type="radio" name="pick_{match.key}" value="">'
                   " Clear</label>")
    out.append("</fieldset>")
    return "".join(out)
