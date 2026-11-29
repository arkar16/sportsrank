"""Conditional active-season conference standings and modeled title odds."""

from collections import defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
from html import escape
import json
from math import ceil, floor

from .archive_forms import form, select
from .bracket_format import basketball_bracket_link
from .render import _conference_slug, _layout
from .simulator_index import LIVE_TRIALS, load_race, project


_load_race = lru_cache(maxsize=80)(load_race)


def _fixture_row(fixture, side=None, preview="—"):
    key, _, probability, label, when = fixture
    away = " checked" if side == "away" else ""
    home = " checked" if side == "home" else ""
    pick = (
        f'<label><input type="radio" name="pick_{key}" value="away"{away}> Away</label> '
        f'<label><input type="radio" name="pick_{key}" value="home"{home}> Home</label>'
    )
    if side:
        pick += f' <label><input type="radio" name="pick_{key}" value=""> Use CORS</label>'
    label = escape(label)
    return (
        f"<tr><td>{escape(when)}</td><th>{label}</th><td>{probability:.1%}</td>"
        f'<td><div role="group" aria-label="Winner for {label}">{pick}</div></td>'
        f"<td>{preview}</td></tr>"
    )


@dataclass
class Schedule:
    name: str
    fixtures: list
    default_rows: list[str]
    baseline: list = field(default_factory=list)


@lru_cache(maxsize=4)
def prepare_schedules(con):
    """Load published baseline rows and reusable form controls once per release."""
    seasons = defaultdict(dict)
    for season, name, payload in con.execute(
        "SELECT season_id,conference,fixtures_json FROM conference_sim_schedules ORDER BY season_id,conference"
    ):
        fixtures = json.loads(payload)
        seasons[season][_conference_slug(name)] = Schedule(name, fixtures, [_fixture_row(g) for g in fixtures])
    for row in con.execute(
        "SELECT b.season_id,m.conference,p.slug,p.canonical_name,actual_conf_wins,actual_conf_games,"
        "actual_overall_wins,actual_overall_games,proj_conf_wins,proj_conf_games,proj_overall_wins,"
        "proj_overall_games,finish_first_prob,reach_final_prob,win_title_prob,trials "
        "FROM conference_sim_baselines b JOIN season_members m USING(season_id,program_id) "
        "JOIN programs p USING(program_id) ORDER BY b.season_id,m.conference,projected_rank"
    ):
        seasons[row[0]][_conference_slug(row[1])].baseline.append(row[2:])
    return seasons


def _preview(race, g, side):
    # The winner's handicap is negative when the selected side was favored.
    handicap = -g.margin if side == "home" else g.margin
    nearest = floor(handicap / 5 + 0.5) if handicap >= 0 else ceil(handicap / 5 - 0.5)
    if not race.samples:
        return "No historical sample"
    band = min(race.samples, key=lambda b: abs(b - nearest))
    gain, loss, n = race.samples[band]
    return f"Winner {gain:+.2f}, loser {loss:+.2f} ({n:,} games)"


def _record(wins, games):
    return f"{wins:g}–{games - wins:g}"


def render_simulator(con, slug, query, schedules=None):
    sport = con.execute(
        "SELECT s.*,sn.season_id FROM sports s JOIN seasons sn ON s.sport_id=sn.sport_id "
        "AND s.current_season=sn.year WHERE slug=?", (slug,),
    ).fetchone()
    if not sport:
        return None
    sid, year = sport["sport_id"], sport["current_season"]
    season = sport["season_id"]
    if schedules is None:
        schedules = prepare_schedules(con)
    conferences = schedules.get(season, {})
    conf = query.get("conf", "")
    path = f"/{slug}/simulator"
    bracket_link = ('<a href="/cfb/playoff">College Football Playoff simulator</a>' if slug == "cfb"
                    else basketball_bracket_link(year))
    body = [
        f"<h1>{year} conference race simulator</h1><p>{escape(sport['name'])} · Choose a conference to project its standings and postseason.</p>",
        f"<p>{bracket_link}</p>",
        form(
            path,
            [select("conf", "Conference", [("", "Choose conference"), *((k, s.name) for k, s in conferences.items())], conf)],
            "Open race",
        ),
    ]
    if conf not in conferences:
        return _layout(
            con, "Conference race simulator | SportsRank", "".join(body), sport_slug=slug, active="simulator"
        )
    schedule = conferences[conf]
    picks = {}
    if any(key.startswith("pick_") for key in query):
        for key, game_id, *_ in schedule.fixtures:
            side = query.get("pick_" + key, query.get(f"pick_{game_id}"))
            if side in ("home", "away"):
                picks[key] = side

    previews = {}
    if picks:
        trials = LIVE_TRIALS
        race = _load_race(con, slug, sid, year, schedule.name)
        sim = project(race, slug, picks, year, conf)
        previews = {g.key: _preview(race, g, picks[g.key]) for g in race.pending if g.key in picks}
        projections = (
            (team["slug"], team["canonical_name"], *values) for team, values in sim.standings(race)
        )
    else:
        if not schedule.baseline:
            return _layout(con, "Conference race simulator | SportsRank",
                           "".join(body) + "<p>This release has no baseline for this conference.</p>",
                           sport_slug=slug, active="simulator")
        trials = schedule.baseline[0][-1]
        projections = (row[:-1] for row in schedule.baseline)
    body += [
        (
            f"<h2>{escape(schedule.name)} projected standings</h2><p>{len(picks)} selected outcomes. "
            f'<a href="{path}?conf={conf}">Reset picks</a> · <a href="/{slug}/conferences/{conf}/{year}">Conference record book</a></p>'
        ),
        (
            '<div class="table-scroll"><table id="race"><thead><tr><th>Team</th><th>Actual conference W–L</th>'
            "<th>Projected conference W–L</th><th>Actual overall W–L</th><th>Projected overall W–L</th>"
            "<th>Finish first</th><th>Reach final</th><th>Win title</th></tr></thead><tbody>"
        ),
    ]
    for (route, name, conf_wins, conf_games, overall_wins, overall_games, proj_conf, proj_conf_games,
         proj_overall, proj_overall_games, first, finalists, titles) in projections:
        body.append(
            f'<tr><th><a href="/{slug}/teams/{escape(route)}/{year}">{escape(name)}</a></th>'
            f"<td>{_record(conf_wins, conf_games)}</td><td>{proj_conf:.1f}–{proj_conf_games - proj_conf:.1f}</td>"
            f"<td>{_record(overall_wins, overall_games)}</td><td>{proj_overall:.1f}–{proj_overall_games - proj_overall:.1f}</td>"
            f"<td>{first:.1%}</td><td>{finalists:.1%}</td><td>{titles:.1%}</td></tr>"
        )
    bracket_note = (
        "The top two play a neutral-site final."
        if slug == "cfb"
        else "All league members enter a seeded neutral-site single-elimination bracket with byes."
    )
    body += [
        "</tbody></table></div>",
        f"<p>Projected records sum expected wins across the retained regular-season schedule. "
        f"The {trials:,} repeatable trials order teams by conference win percentage, head-to-head percentage "
        "within a tie, overall win percentage, then CORS. " + bracket_note + " These are modeled title odds. "
        f"At 50%, the approximate 95% sampling interval is ±{98 / trials**0.5:.1f} percentage points. "
        "Conference-specific qualification and tournament formats may differ.</p>",
        (
            f'<h2>Remaining games</h2><form method="get" action="{path}"><input type="hidden" name="conf" value="{conf}">'
            '<div class="table-scroll"><table><thead><tr><th>Date or week</th><th>Game</th><th>Home win chance</th>'
            "<th>Your outcome</th><th>Estimated ΔCORS</th></tr></thead><tbody>"
        ),
    ]
    if picks:
        for fixture, default_row in zip(schedule.fixtures, schedule.default_rows):
            key = fixture[0]
            body.append(_fixture_row(fixture, picks[key], previews[key]) if key in picks else default_row)
    else:
        body.extend(schedule.default_rows)
    body += [
        '</tbody></table></div><button type="submit">Recalculate standings</button></form>',
        (
            "<p>Finished games are fixed. Unselected games use archived pregame probabilities or the latest "
            "ratings and venue when a spread is unavailable. Estimated rating changes average observed winner and loser "
            "Kalman changes in completed seasons with a similar pregame handicap (five-point bands). "
            "The preview leaves the ratings used for other games fixed.</p>"
        ),
    ]
    return _layout(
        con, "Conference race simulator | SportsRank", "".join(body), sport_slug=slug, active="simulator"
    )
