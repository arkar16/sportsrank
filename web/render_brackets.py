"""Fixed-field national tournament brackets and exact conditional advancement odds."""

from dataclasses import dataclass
from functools import lru_cache
from html import escape
import json
import zlib

from .archive_forms import form, select
from .bracket_format import basketball_format
from .render import _layout, _win_probability
from .render_conferences import _UNAFFILIATED
from .simulator_index import _bracket

# Selection-day seed order. Week 16 is the last completed checkpoint before
# the Week 17 campus round in both archived seasons.
_CFP_FIELDS = {
    2024: ("Oregon", "Georgia", "Boise State", "Arizona State", "Texas", "Penn State",
           "Notre Dame", "Ohio State", "Tennessee", "Indiana", "SMU", "Clemson"),
    2025: ("Indiana", "Ohio State", "Georgia", "Texas Tech", "Oregon", "Ole Miss",
           "Texas A&M", "Oklahoma", "Alabama", "Miami", "Tulane", "James Madison"),
}
_CFP_HISTORY = "https://collegefootballplayoff.com/sports/2019/5/22/history"
_REGIONS = ("East", "West", "South", "Midwest")
_CFB_ROUNDS = ("First round", "Quarterfinal", "Semifinal", "Title Game")
_PATH = {"cfb": "/cfb/playoff", "cbb": "/cbb/bracket"}
_TITLE = {"cfb": "College Football Playoff simulator", "cbb": "March Madness bracket simulator"}


@dataclass
class Team:
    slug: str
    name: str
    rating: float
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
        self.teams = [Team(r["slug"], r["canonical_name"], r["rating_num"]) for r in rows]
        self.rounds = rounds
        self.basis = basis
        self.matches = []
        self.entrants = [(i,) for i in range(len(rows))]
        self.probability = [[0.] * len(rows) for _ in rows]
        for a, team in enumerate(self.teams):
            for b in range(a):
                p = _win_probability(team.rating - self.teams[b].rating, sport_slug=sport)
                self.probability[a][b], self.probability[b][a] = p, 1 - p

    def match(self, stage, left, right, region=""):
        number = 1 + sum(m.stage == stage for m in self.matches)
        label = f"{self.rounds[stage]} {number}"
        if region:
            label = f"{region} · {label}"
        self.matches.append(Match(f"r{stage + 1}g{number}", label, stage, left, right))
        self.entrants.append(self.entrants[left] + self.entrants[right])
        return len(self.entrants) - 1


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


def _football(standings, year, active, hfa, checkpoint):
    if active:
        leaders = _leaders(standings)[:5]
        if len(leaders) < 5:
            return None
        automatic = {r["slug"] for r in leaders}
        at_large = [r for r in standings if r["slug"] not in automatic][:7]
        rows = leaders[:4] + sorted(leaders[4:] + at_large, key=lambda r: r["rank"])
        basis = (f"Projected field from {checkpoint} CORS. Conference win percentage selects each league’s "
                 "projected champion, with CORS breaking ties. The five highest-rated champions qualify. "
                 "The top four receive byes and CORS selects seven at-large teams.")
    else:
        by_name = {r["canonical_name"]: r for r in standings}
        if not all(name in by_name for name in _CFP_FIELDS[year]):
            return None
        rows = [by_name[name] for name in _CFP_FIELDS[year]]
        basis = (f'Historical field and seeds from the <a href="{_CFP_HISTORY}">College Football Playoff</a>. '
                 f"Reconstructed odds use {checkpoint} CORS before the first playoff game.")
    if len(rows) != 12:
        return None
    field = Bracket("cfb", rows, basis, _CFB_ROUNDS)
    for seed, team in enumerate(field.teams, 1):
        team.seed = seed
        if active:
            team.bid = "Projected champion" if team.slug in automatic else "At-large"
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


def _project_basketball(standings, checkpoint, rules):
    leaders = _leaders(standings)[:32]
    automatic = {r["slug"] for r in leaders}
    at_large = [r for r in standings if r["slug"] not in automatic][:rules.field_size - len(leaders)]
    rows = sorted(leaders + at_large, key=lambda r: r["rank"])
    if len(rows) != rules.field_size:
        return None

    # If the release has too few leaders to form six pairs, fill the unused
    # play-ins with at-large pairs as well as filling the vacant field bids.
    auto_games = min(rules.play_in_games // 2, len(leaders) // 2)
    at_large_games = rules.play_in_games - auto_games
    basis = (f"Projected {rules.field_size}-team field from {checkpoint} CORS. Conference win percentage "
             f"selects each league leader, with CORS breaking ties. The {len(leaders)} highest-ranked "
             f"leaders qualify automatically. CORS awards the remaining {len(at_large)} at-large bids. "
             f"The {rules.opening_round} ({rules.play_in_games} play-in games) pairs the bottom "
             f"{2 * auto_games} automatic qualifiers and bottom {2 * at_large_games} at-large teams within "
             f"each group. The winners join {64 - rules.play_in_games} teams with byes in the Round of 64. "
             "Each seed line reverses the order of the four regions.")
    field = Bracket("cbb", rows, basis, rules.rounds)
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
    return field


@lru_cache(maxsize=32)
def load_bracket(con, sport, year):
    season = con.execute(
        "SELECT s.*,p.current_season FROM seasons s JOIN sports p USING(sport_id) "
        "WHERE p.slug=? AND s.year=?", (sport, year),
    ).fetchone()
    if not season:
        return None
    active = year == season["current_season"] and not season["is_final"]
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

    standings = con.execute(
        "SELECT p.slug,p.canonical_name,p.provider_id,r.rating_num,r.rank,r.conference,"
        "b.actual_conf_wins,b.actual_conf_games FROM rankings r JOIN checkpoints cp USING(checkpoint_id) "
        "JOIN programs p USING(program_id) LEFT JOIN conference_sim_baselines b USING(season_id,program_id) "
        "WHERE cp.season_id=? AND cp.code=? ORDER BY r.rank,p.slug", (season["season_id"], checkpoint),
    ).fetchall()
    if sport == "cfb":
        return _football(standings, year, active, season["home_advantage"], checkpoint)
    if active:
        return _project_basketball(standings, checkpoint, rules)
    return _historical_basketball(standings, rounds, checkpoint, cutoff, rules)


@dataclass
class Scenario:
    odds: list
    choices: list
    selected: dict


def calculate(field, query):
    """Propagate exact win mass through disjoint sub-brackets with fixed ratings."""
    count = len(field.teams)
    by_slug = {t.slug: i for i, t in enumerate(field.teams)}
    eligible = list(field.entrants[:count])
    choices, selected = [], {}
    for node, match in enumerate(field.matches, count):
        possible = eligible[match.left] + eligible[match.right]
        choices.append(possible)
        team = by_slug.get(query.get("pick_" + match.key))
        if team in possible:
            selected[node] = team
            eligible.append((team,))
        else:
            eligible.append(possible)

    # A late-round winner must also win its own path. Earlier explicit locks
    # have already removed contradictory later picks from the eligible lists.
    forced = selected.copy()
    for node in reversed(range(count, len(field.entrants))):
        if node in forced:
            game = field.matches[node - count]
            team = forced[node]
            child = game.left if team in field.entrants[game.left] else game.right
            if child >= count:
                forced[child] = team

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
    return Scenario(odds, choices, selected)


def render_bracket(con, sport, query):
    row = con.execute("SELECT current_season FROM sports WHERE slug=?", (sport,)).fetchone()
    if row is None:
        return None
    current = row[0]
    years = sorted({current, *(_CFP_FIELDS if sport == "cfb" else range(2021, current))}, reverse=True)
    year = query.get("year", str(current))
    if year not in {str(y) for y in years}:
        return None
    year = int(year)
    path, title = _PATH[sport], _TITLE[sport]
    body = [f"<h1>{year} {title}</h1>",
            form(path, [select("year", "Season", [(y, y) for y in years], year)], "Open bracket")]
    field = load_bracket(con, sport, year)
    if field is None:
        body.append("<p>The archive has no complete bracket with pre-tournament ratings for this season.</p>")
        return _layout(con, title, "".join(body), sport_slug=sport, active="bracket")
    scenario = calculate(field, query)
    body.append(f"<p>{field.basis}</p>")
    venue = ("Seeds 5–8 host the first round. The quarterfinals, semifinals and title game use neutral fields."
             if sport == "cfb" else "All games use neutral courts.")
    body.append(f'<p>{venue} Exact odds use every possible matchup and fixed CORS ratings. '
                '<a href="#bracket-picks">Pick games</a></p>')
    heads = ("Team", *field.rounds[1:], "National Champion")
    body.append('<h2>Advancement odds</h2><div class="table-scroll"><table id="advancement"><thead><tr>'
                + "".join(f'<th scope="col">{h}</th>' for h in heads) + "</tr></thead><tbody>")
    names = []
    for i, team in enumerate(field.teams):
        name = escape(team.name)
        label = f"#{team.seed} {name}" if team.seed else name
        names.append(label)
        detail = " · ".join(t for t in (team.region, team.bid) if t)
        body.append(f'<tr><th scope="row"><a href="/{sport}/teams/{escape(team.slug)}/{year}">{label}</a>'
                    + (f" · {detail}" if detail else "") + "</th>"
                    + "".join(f'<td data-probability="{p:.12g}">{p:.1%}</td>' for p in scenario.odds[i]) + "</tr>")
    body.append('</tbody></table></div><h2 id="bracket-picks">Pick a bracket</h2>'
                '<p>Selecting a winner updates the odds and advances that team through earlier rounds. Changing an earlier pick clears '
                f'later picks it rules out. <a href="{path}?year={year}">Reset picks</a></p>'
                f'<form action="{path}#advancement" method="get" onchange="this.requestSubmit()">'
                f'<input type="hidden" name="year" value="{year}">')

    def participant(node):
        if node < len(names):
            return names[node]
        feeder = field.matches[node - len(names)]
        return f'<a href="#{feeder.key}">Winner of {feeder.label}</a>'

    for n, match in enumerate(field.matches):
        if n == 0 or match.stage != field.matches[n - 1].stage:
            body.append(f"<h3>{field.rounds[match.stage]}</h3>")
        choice = scenario.selected.get(len(names) + n)
        body.append(f'<fieldset id="{match.key}"><legend>{match.label}</legend>'
                    f'<p>{participant(match.left)} vs. {participant(match.right)}</p>')
        options = scenario.choices[n]
        if len(options) > 2:
            caption = names[choice] if choice is not None else "Choose a winner"
            body.append(f"<details><summary>{caption}</summary>")
        for team in options:
            checked = " checked" if team == choice else ""
            body.append(f'<label><input type="radio" name="pick_{match.key}" '
                        f'value="{escape(field.teams[team].slug)}"{checked}> {names[team]}</label> ')
        if choice is not None:
            body.append(f'<label><input type="radio" name="pick_{match.key}" value=""> Use CORS</label>')
        if len(options) > 2:
            body.append("</details>")
        body.append("</fieldset>")
    body.append('<button type="submit">Recalculate odds</button></form>')
    return _layout(con, f"{year} {title} | SportsRank", "".join(body), sport_slug=sport, active="bracket")
