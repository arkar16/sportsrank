"""Six Degrees of Victory, from a season's ranked teams and their actual finals."""

from collections import defaultdict
from datetime import date
from html import escape
import re
from urllib.parse import urlencode

from .archive_forms import field, form, game_link, lookup_program, program_list, season_choices, select
from .forecast_cards import recap_path
from .render import _layout, _team_label, plural, sport_crumbs
from .victory_chain import load_graph


_STYLE = """<style>
.chain-groups { table-layout: fixed; }
.chain-groups th:first-child { width: 6rem; }
.chain-groups th:nth-child(2) { width: 4rem; }
.chain-groups :is(td, th) { vertical-align: top; padding-block: .6rem; }
.chain-teams { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 11rem), 1fr));
  gap: .45rem .8rem; white-space: normal; overflow-wrap: anywhere; }
.chain-games { margin: 0; padding-left: 1.6rem; }
.chain-games li { padding: .55rem .3rem; border-bottom: 1px solid var(--rule); }
.chain-games li::marker { color: var(--rust); font-weight: bold; }
.chain-games [data-school] { display: inline-block; max-width: 100%; }
.chain-games a { float: right; margin-left: .6rem; font: 700 1.2rem var(--headline); }
.chain-games small { display: block; margin-top: .2rem; color: var(--muted); }
.chain-games small strong { color: var(--rust); }
</style>"""


def _pair_url(slug, year, a, b):
    return f"/{slug}/victory-chain?" + urlencode({"year": year, "a": a["slug"], "b": b["slug"]})


def victory_chain_link(con, slug, a, b, year):
    """Prefer the requested ranked season, otherwise the latest one both played."""
    shared = con.execute("""
        SELECT s.year, s.label FROM seasons s
        JOIN season_members a USING(season_id) JOIN season_members b USING(season_id)
        WHERE a.program_id=? AND b.program_id=? AND s.is_ranked=1
        ORDER BY CAST(s.year AS TEXT)=? DESC, s.year DESC LIMIT 1
    """, (a["program_id"], b["program_id"], year)).fetchone()
    if not shared:
        return ""
    href = _pair_url(slug, shared["year"], a, b)
    return f'<p><a href="{escape(href)}">See their {escape(shared["label"])} victory chains</a></p>'


def _reachability(slug, year, label, graph):
    leader = next(iter(graph.teams.values()))
    distances = graph.distances_to(leader["program_id"])
    groups = defaultdict(list)
    for pid, team in graph.teams.items():
        distance = distances.get(pid)
        href = _pair_url(slug, year, team, leader) if distance != 0 else None
        groups[distance].append(_team_label(team["canonical_name"], href, team["mark_path"]))

    name = escape(leader["canonical_name"])
    record = escape(leader["record_text"].replace("-", "–"))
    summary = f"<strong>{name}</strong> ({record}) is the {escape(label)} CORS #1."
    if len(distances) == 1:
        if re.fullmatch(r"[1-9]\d*–0(?:–\d+)?", record):
            summary += f" {name} is undefeated."
        summary += " No other ranked team beat the leader, so no chain can reach #1."
    else:
        summary += f" {len(distances) - 1} of {len(graph.teams) - 1} other teams can reach {name}."

    rows = []
    for distance in sorted(groups, key=lambda d: (d is None, d)):
        teams = groups[distance]
        heading = "No chain" if distance is None else plural(distance, "win")
        rows.append(
            f'<tr><th scope="row"><strong>{heading}</strong></th><td class="num">{len(teams)}</td>'
            f'<td><div class="chain-teams">{"".join(teams)}</div></td></tr>'
        )
    return (
        f"<h2>Who can reach #1?</h2><p>{summary} Select a team to check both directions.</p>"
        '<div class="table-scroll" role="region" aria-label="Shortest chains to number one" tabindex="0">'
        '<table class="movers-table chain-groups"><thead><tr><th scope="col">Shortest</th>'
        '<th scope="col" class="num">Teams</th><th scope="col">In CORS rank order</th></tr></thead>'
        f'<tbody>{"".join(rows)}</tbody></table></div>'
    )


def _line(game, home_won):
    handicap = game["home_handicap_num"]
    if handicap is None:
        return "No CORS line"
    line = handicap if home_won else -handicap
    if line > 0:
        return f"<strong>Upset (+{line:g})</strong>"
    return f"Favorite (−{abs(line):g})" if line else "Pick’em"


def _scorecard(con, slug, year, game, teams):
    home_won = game["home_score"] > game["away_score"]
    winner, loser = ("home", "away") if home_won else ("away", "home")

    def school(side):
        mark = teams[game[f"{side}_program_id"]]["mark_path"]
        return _team_label(game[f"{side}_school"], None, mark)

    when = f'Week {game["week"]}'
    if game["game_date"]:
        day = date.fromisoformat(game["game_date"][:10])
        when += f" · {day:%b} {day.day}, {day.year}"
    site = "Neutral site" if game["neutral_site"] else "Home" if home_won else "Away"
    href = recap_path(con, slug, year, game) or game_link(slug, year, game)
    score = f'{game[f"{winner}_score"]}–{game[f"{loser}_score"]}'
    result = f'{game[f"{winner}_school"]} beat {game[f"{loser}_school"]} {score}'
    return (
        f'<li><a href="{escape(href)}" aria-label="{escape(result)}">{score}</a>'
        f'<strong>{school(winner)}</strong> beat {school(loser)}'
        f'<small>{when} · {site} · {_line(game, home_won)}</small></li>'
    )


def _direction(con, slug, year, graph, start, end):
    title = f'{escape(start["canonical_name"])} → {escape(end["canonical_name"])}'
    chain = graph.shortest_chain(start["program_id"], end["program_id"])
    if not chain:
        content = "<p>No chain of wins in this direction.</p>"
    else:
        title += f' · {plural(len(chain), "win")}'
        placeholders = ",".join("?" for _ in chain)
        games = {g["game_id"]: g for g in con.execute(f"SELECT * FROM games WHERE game_id IN ({placeholders})", chain)}
        cards = "".join(_scorecard(con, slug, year, games[key], graph.teams) for key in chain)
        content = f'<ol class="chain-games">{cards}</ol>'
    return f'<section class="movers-panel"><h2>{title}</h2>{content}</section>'


def _results(con, slug, sport_id, year, label, a, b):
    season_id, = con.execute("SELECT season_id FROM seasons WHERE sport_id=? AND year=?", (sport_id, year)).fetchone()
    graph = load_graph(con, season_id)
    if not graph.teams:
        return f"<p>No ranked teams are available for {escape(label)}.</p>"
    if not a and not b:
        return _reachability(slug, year, label, graph)
    if not a or not b:
        return "<p>Choose both teams to find a chain.</p>"
    first, second = (lookup_program(con, sport_id, value) for value in (a, b))
    for value, program in ((a, first), (b, second)):
        if program is None:
            return f"<p>No team matches “{escape(value)}”.</p>"
        if program["program_id"] not in graph.teams:
            return f'<p>{escape(program["canonical_name"])} is outside the {escape(label)} rankings.</p>'
    if first["program_id"] == second["program_id"]:
        return "<p>That’s the same team. Choose two different teams to find a chain.</p>"
    return (
        f'<p class="edition">{escape(label)} · Shortest chains</p><div class="movers-grid">'
        + _direction(con, slug, year, graph, first, second)
        + _direction(con, slug, year, graph, second, first)
        + "</div>"
    )


def render_victory_chain(con, slug, query):
    sport = con.execute("SELECT * FROM sports WHERE slug=?", (slug,)).fetchone()
    if not sport:
        return None
    sid, path = sport["sport_id"], f"/{slug}/victory-chain"
    seasons = season_choices(con, sid)
    labels = {str(year): label for year, label in seasons}
    default = str(sport["current_season"])
    if default not in labels and seasons:
        default = str(seasons[0][0])
    year = query.get("year", "") or default
    a, b = (query.get(key, "").strip() for key in ("a", "b"))
    body = [
        "<h1>Six Degrees of Victory</h1>",
        "<p>Find the shortest chain of wins between two teams. Leave both fields blank to see who can reach #1.</p>",
        form(path, [select("year", "Season", seasons, year if year in labels else default),
                    field("a", "Team A", a, listing="programs"), field("b", "Team B", b, listing="programs")],
             "Find chains"),
        program_list(con, sid),
    ]
    if not seasons:
        body.append("<p>No ranked seasons are available.</p>")
    elif year not in labels:
        body.append("<p>Unknown season. Choose a season from the archive.</p>")
    else:
        if a or b:
            body.append(f'<p><a href="{path}?year={int(year)}">Who can reach #1?</a></p>')
        body.append(_results(con, slug, sid, int(year), labels[year], a, b))
    body.append(
        "<h2>How it works</h2><p>Beat the team that beat #1 and you’re two wins away. "
        "Only games between ranked teams in the same season count, in any order.</p>"
        "<p>Scores link to the archive. The site and pregame CORS line are shown from the winner’s perspective.</p>"
        "<p>Transitive victories make for fun historical arguments. They have no predictive significance.</p>"
    )
    return _layout(
        con, f"Six Degrees of Victory in {sport['name'].lower()} | SportsRank", "".join(body),
        sport_slug=slug, active="victory-chain", canonical_path=path, extra_head=(_STYLE,),
        description=f"Find the shortest chain of wins between two {sport['name'].lower()} teams in one season "
                    "and see who can reach the CORS #1.",
        breadcrumbs=sport_crumbs(slug, (path, "Six Degrees of Victory")),
    )
