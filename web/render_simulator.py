"""Conditional active-season conference standings and modeled title odds."""

from collections import defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
from html import escape
import json
from math import ceil, floor

from .archive_forms import form, select
from .bracket_format import basketball_bracket_link
from .conference_policies import rules_for
from .conference_tournament import tournament_for
from urllib.parse import urlencode

from .correlated_sim import render_correlated_comparison_panel
from .render import _conference_slug, _layout, plural, sport_crumbs
from .season_clock import season_clock
from .simulator_index import BASELINE_TRIALS, LIVE_TRIALS, fixture_rows, load_race, project


_load_race = lru_cache(maxsize=80)(load_race)


def _swing(fixture):
    """Releases before the title swing store five items per fixture."""
    extra = fixture[5] if len(fixture) > 5 and isinstance(fixture[5], dict) else {}
    swing = extra.get("title_swing")
    if not swing:
        return "<td></td>"
    team, home, away = escape(swing["team"]), swing["home"], swing["away"]
    points = round(abs(home - away) * 100)
    if not points:
        # No team's chance moves; naming one would be arbitrary.
        return "<td>0 pts</td>"
    return (f'<td title="{team} title chance: {home:.1%} with a home win, {away:.1%} with an away win">'
            f"{team} {points} {'pt' if points == 1 else 'pts'}</td>")


def _fixture_row(fixture, side=None, preview="—"):
    key, _, probability, label, when = fixture[:5]
    away = " checked" if side == "away" else ""
    home = " checked" if side == "home" else ""
    pick = (
        f'<label><input type="radio" name="pick_{key}" value="away"{away}> Away</label> '
        f'<label><input type="radio" name="pick_{key}" value="home"{home}> Home</label>'
    )
    if side:
        pick += f' <label><input type="radio" name="pick_{key}" value="open">Leave open</label>'
    label = escape(label)
    return (
        f"<tr><td>{escape(when)}</td><th>{label}</th><td>{probability:.1%}</td>{_swing(fixture)}"
        f'<td><div role="group" aria-label="Winner for {label}">{pick}</div></td>'
        f"<td>{preview}</td></tr>"
    )


@dataclass
class Schedule:
    name: str
    fixtures: list
    default_rows: list[str]
    baseline: list = field(default_factory=list)
    reasons: tuple = ()
    legacy: bool = False
    independent_baseline: list = field(default_factory=list)
    independent_reasons: tuple = ()


def load_schedules(con):
    """Load published baseline rows and reusable form controls without retaining the connection."""
    seasons = defaultdict(dict)
    columns = {r[1] for r in con.execute("PRAGMA table_info(conference_sim_schedules)")}
    if "unresolved_json" not in columns:
        # Earlier release bundles contain odds calculated with the generic tiebreaker.
        for season, name in con.execute("SELECT season_id,conference FROM conference_sim_schedules ORDER BY conference"):
            seasons[season][_conference_slug(name)] = Schedule(name, [], [], legacy=True)
        return seasons
    for season, name, payload, reasons in con.execute(
        "SELECT season_id,conference,fixtures_json,unresolved_json FROM conference_sim_schedules ORDER BY season_id,conference"
    ):
        fixtures = json.loads(payload)
        seasons[season][_conference_slug(name)] = Schedule(name, fixtures, [_fixture_row(g) for g in fixtures],
                                                          reasons=tuple(json.loads(reasons)))
    for row in con.execute(
        "SELECT b.season_id,m.conference,p.slug,p.canonical_name,actual_conf_wins,actual_conf_games,"
        "actual_overall_wins,actual_overall_games,proj_conf_wins,proj_conf_games,proj_overall_wins,"
        "proj_overall_games,finish_first_prob,reach_final_prob,win_title_prob,first_upper,final_upper,title_upper,trials "
        "FROM conference_sim_baselines b JOIN season_members m USING(season_id,program_id) "
        "JOIN programs p USING(program_id) ORDER BY b.season_id,m.conference,projected_rank"
    ):
        seasons[row[0]][_conference_slug(row[1])].baseline.append(row[2:])
    tables = {
        r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name IN ('conference_sim_independent_baselines','conference_sim_independent_schedules')"
        )
    }
    if "conference_sim_independent_baselines" in tables:
        if "conference_sim_independent_schedules" in tables:
            for season, name, reasons in con.execute(
                "SELECT season_id,conference,unresolved_json FROM conference_sim_independent_schedules"
            ):
                schedule = seasons[season].get(_conference_slug(name))
                if schedule is not None:
                    schedule.independent_reasons = tuple(json.loads(reasons))
        for row in con.execute(
            "SELECT b.season_id,m.conference,p.slug,p.canonical_name,actual_conf_wins,actual_conf_games,"
            "actual_overall_wins,actual_overall_games,proj_conf_wins,proj_conf_games,proj_overall_wins,"
            "proj_overall_games,finish_first_prob,reach_final_prob,win_title_prob,first_upper,final_upper,title_upper,trials "
            "FROM conference_sim_independent_baselines b JOIN season_members m USING(season_id,program_id) "
            "JOIN programs p USING(program_id) ORDER BY b.season_id,m.conference,projected_rank"
        ):
            schedule = seasons[row[0]].get(_conference_slug(row[1]))
            if schedule is not None:
                schedule.independent_baseline.append(row[2:])
    return seasons


prepare_schedules = lru_cache(maxsize=4)(load_schedules)


@lru_cache(maxsize=80)
def _rebuild_schedule(con, slug, sid, year, conf, name):
    race = _load_race(con, slug, sid, year, name)
    sim = project(race, slug, {}, year, conf, BASELINE_TRIALS)
    fixtures = fixture_rows(race, sim)
    baseline = [(t["slug"], t["canonical_name"], *v, BASELINE_TRIALS) for t, v in sim.standings(race)]
    return Schedule(name, fixtures, [_fixture_row(g) for g in fixtures], baseline, tuple(sorted(sim.reasons)))


def _picks(query, fixtures, favorites):
    picks = dict(favorites)
    for key, game_id, *_ in fixtures:
        side = query.get("pick_" + key, query.get(f"pick_{game_id}"))
        if side in ("home", "away"):
            picks[key] = side
        elif side == "open":
            picks.pop(key, None)
    return picks


def _odds(low, high):
    return f"{low:.1%}" if low == high else f"{low:.1%}–{high:.1%}"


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
    rules = rules_for(slug, year)
    rules_label = f" · {rules.label}" if rules.label else ""
    if schedules is None:
        schedules = prepare_schedules(con)
    conferences = schedules.get(season, {})
    conf = query.get("conf", "")
    path = f"/{slug}/simulator"
    bracket_link = ('<a href="/cfb/playoff">College Football Playoff simulator</a>' if slug == "cfb"
                    else basketball_bracket_link(year))
    body = [
        f"<h1>{year} conference race simulator</h1><p>{escape(sport['name'])}{rules_label} · Choose a conference to project its standings and postseason.</p>",
        f"<p>{bracket_link}</p>",
        form(
            path,
            [select("conf", "Conference", [("", "Choose conference"), *((k, s.name) for k, s in conferences.items())], conf)],
            "Open race",
        ),
    ]
    crumbs = sport_crumbs(slug, (path, "Conference race simulator"))
    if conf not in conferences:
        return _layout(
            con, "Conference race simulator | SportsRank", "".join(body), sport_slug=slug, active="simulator",
            canonical_path=path, breadcrumbs=crumbs,
            description=(f"Project {year} {sport['name'].lower()} conference races"
                         + (f" for {plural(len(conferences), 'conference')}" if conferences else "")
                         + ": standings, seeds and title odds from CORS, with your own picks."),
        )
    # The conference names the race being shown; picks and prediction toggles are view state.
    race_path = f"{path}?{urlencode({'conf': conf})}"
    race_description = (f"{year} {conferences[conf].name} race simulator: projected standings, seeds and title odds "
                        "from CORS for every remaining conference game, with your own picks.")
    crumbs.append((race_path, conferences[conf].name))
    schedule = conferences[conf]
    if schedule.legacy:
        schedule = _rebuild_schedule(con, slug, sid, year, conf, schedule.name)
    # Already-published releases can contain a simulated baseline for a final
    # that has since been played. Keep the regular-season seed information.
    final = None if schedule.fixtures else season_clock(con, slug, year).championships.get(schedule.name)
    if final and not final.winner:
        final = None
    favorites = {}
    if schedule.fixtures and query.get("predict") == "cors":
        race = _load_race(con, slug, sid, year, schedule.name)
        favorites = {g.key: side for g in race.pending if (side := g.cors_pick)}
    independent = query.get("sim_mode") == "independent"
    picks = _picks(query, schedule.fixtures, favorites)
    previews = {}
    if picks or (independent and not final and not schedule.independent_baseline):
        trials = LIVE_TRIALS if picks else BASELINE_TRIALS
        race = _load_race(con, slug, sid, year, schedule.name)
        sim = project(race, slug, picks, year, conf, trials, correlated=not independent, include_swings=bool(picks))
        previews = {g.key: _preview(race, g, picks[g.key]) for g in race.pending if g.key in picks}
        # Swings follow the chosen scenario. A picked game has none.
        live_rows = {row[0]: row for row in fixture_rows(race, sim)} if picks else {}
        reasons = sorted(sim.reasons)
        projections = [
            (team["slug"], team["canonical_name"], *values) for team, values in sim.standings(race)
        ]
    elif independent and not final:
        trials = schedule.independent_baseline[0][-1]
        projections = [row[:-1] for row in schedule.independent_baseline]
        reasons = schedule.independent_reasons
    else:
        if not schedule.baseline:
            return _layout(con, "Conference race simulator | SportsRank",
                           "".join(body) + "<p>This release has no baseline for this conference.</p>",
                           sport_slug=slug, active="simulator", canonical_path=race_path,
                           description=race_description, breadcrumbs=crumbs)
        trials = schedule.baseline[0][-1]
        projections = [row[:-1] for row in schedule.baseline]
        reasons = schedule.reasons
    divisions = rules.rules.divisions.get(conf, ())
    division_race = bool(divisions)
    policy = rules.policy(conf)
    first_label = "Win division" if division_race else "No. 1 seed"
    body.append(f"<h2>{escape(schedule.name)} {'standings' if final else 'projected standings'}</h2>")
    if final:
        body.append(f"<p><strong>{escape(final.winner)} won the {escape(schedule.name)} championship.</strong> "
                    f"{escape(final.home)} {final.home_score}–{final.away_score} {escape(final.away)}</p>")
    if schedule.fixtures:
        sim_mode_input = '<input type="hidden" name="sim_mode" value="independent">' if independent else ""
        body.append(form(path, [f'<input type="hidden" name="conf" value="{conf}">',
                                sim_mode_input,
                                '<input type="hidden" name="predict" value="cors">'],
                         "Predict all winners by CORS pick"))
    reset_url = f"{path}?conf={conf}&amp;sim_mode=independent" if independent else f"{path}?conf={conf}"
    controls = "" if final else f'{len(picks)} selected outcomes. <a href="{reset_url}">Reset picks</a> · '
    body.append(f'<p>{controls}<a href="/{slug}/conferences/{conf}/{year}">Conference record book</a></p>')
    if slug == "cfb" and picks:
        finalists = [row[1] for row in projections if row[11] == 1]
        if len(finalists) == 2 and all(row[11] == row[14] for row in projections):
            body.append(f"<p><strong>Projected final</strong> · {escape(finalists[0])} vs. {escape(finalists[1])}</p>")
    body += [
        (
            '<div class="table-scroll"><table id="race"><thead><tr><th>Team</th><th>Actual conference W–L</th>'
            "<th>Projected conference W–L</th><th>Actual overall W–L</th><th>Projected overall W–L</th>"
            f"<th>{first_label}</th><th>Reach final</th><th>Win title</th></tr></thead><tbody>"
        ),
    ]
    for (route, name, conf_wins, conf_games, overall_wins, overall_games, proj_conf, proj_conf_games,
         proj_overall, proj_overall_games, first, finalists, titles, first_high, final_high, title_high) in projections:
        division = next((f" · {label}" for label, schools in divisions if name in schools), "")
        body.append(
            f'<tr><th><a href="/{slug}/teams/{escape(route)}/{year}">{escape(name)}</a>{division}</th>'
            f"<td>{_record(conf_wins, conf_games)}</td><td>{proj_conf:.1f}–{proj_conf_games - proj_conf:.1f}</td>"
            f"<td>{_record(overall_wins, overall_games)}</td><td>{proj_overall:.1f}–{proj_overall_games - proj_overall:.1f}</td>"
        )
        if final:
            finalists = final_high = float(name in (final.home, final.away))
            titles = title_high = float(name == final.winner)
        odds = (_odds(first, first_high) if policy.seeding_verified else "—",
                _odds(finalists, final_high), _odds(titles, title_high))
        body.extend(f"<td>{value}</td>" for value in (odds if policy.seeding_verified or final else ("—",) * 3))
        body.append("</tr>")
    if final:
        body.append("</tbody></table></div><p>Regular-season records and seeds are shown above. "
                    "The finalists and champion reflect the final score.</p>")
        return _layout(con, "Conference race simulator | SportsRank", "".join(body), sport_slug=slug,
                       active="simulator", canonical_path=race_path, breadcrumbs=crumbs,
                       description=f"{year} {schedule.name} standings. {final.winner} won the conference championship.")
    if query.get("sim_mode") == "compare" and not picks:
        body.append(render_correlated_comparison_panel(con, slug, conference=schedule.name))
    bracket = tournament_for(slug, year, conf, len(projections))
    bracket_note = "The top two eligible teams reach the final."
    if division_race:
        bracket_note = "The East and West winners meet in the final."
    elif slug == "cbb":
        kind = "modeled" if bracket.provisional else "conference"
        bracket_note = f"The single-elimination {kind} tournament has {bracket.rounds[0]} places."
        for school in rules.exceptions.ineligible.get(conf, ()):
            bracket_note += f" {escape(school)} is ineligible for the tournament."
    rules_link = (f' <a href="{escape(policy.source)}">{escape(schedule.name)} rules</a>.' if policy.source else "")
    body.append("</tbody></table></div>")
    if policy.seeding_verified:
        if independent:
            mode_note = (f'Showing independent coin flips. '
                         f'<a href="{path}?conf={conf}">Switch back to One Season, One Team</a>.')
        else:
            mode_note = (
                "Projected with One Season, One Team (each team carries one consistent strength across all remaining games "
                "while every game keeps its CORS odds). "
                f'<a href="{path}?conf={conf}&amp;sim_mode=independent">Compare independent coin flips</a>.'
            )
        body.append(f"<p>{bracket_note} The {trials:,} repeatable trials apply conference seeding procedures to the "
                    "remaining schedule and simulate postseason games on a neutral site. "
                    f"{mode_note} "
                    f"At 50%, the approximate 95% sampling interval is ±{98 / trials**0.5:.1f} percentage points.{rules_link}</p>")
    else:
        source = f' <a href="{escape(policy.source)}">Conference standings</a>.' if policy.source else ""
        body.append(f"<p>Teams are ordered by projected conference winning percentage. The {year} tournament "
                    f"seeding procedure is unverified, so seeds and postseason odds are unavailable.{source}</p>")
    if reasons and policy.seeding_verified:
        body.append("<p>Some ties require " + escape(", ".join(reasons))
                    + ". Where those ties affect an outcome, the table shows the lower and upper modeled odds.</p>")
    form_mode = '<input type="hidden" name="sim_mode" value="independent">' if independent else ""
    body += [
        (
            f'<h2>Remaining games</h2><form method="get" action="{path}"><input type="hidden" name="conf" value="{conf}">{form_mode}'
            '<div class="table-scroll"><table><thead><tr><th>Date or week</th><th>Game</th><th>Home win chance</th>'
            "<th>Title swing</th><th>Your outcome</th><th>Estimated ΔCORS</th></tr></thead><tbody>"
        ),
    ]
    if picks:
        for fixture in schedule.fixtures:
            key = fixture[0]
            live = live_rows.get(key, fixture[:5])
            body.append(_fixture_row(live, picks[key], previews[key]) if key in picks else _fixture_row(live))
    elif independent:
        # Stored fixture swings come from correlated baseline trials; omit them in unpicked independent mode.
        body.extend(_fixture_row(fixture[:5]) for fixture in schedule.fixtures)
    else:
        body.extend(schedule.default_rows)
    body += [
        '</tbody></table></div><button type="submit">Recalculate standings</button></form>',
        (
            "<p>The CORS button selects the favorite in every remaining regular-season game. Exact pick’ems stay open. "
            "Change any pick and recalculate to try another outcome. Finished games are fixed. Open games use archived pregame probabilities or the latest "
            "ratings and venue when a spread is unavailable. Estimated rating changes average observed winner and loser "
            "Kalman changes in completed seasons with a similar pregame handicap (five-point bands). "
            "The preview leaves the ratings used for other games fixed. Title swing is the largest difference "
            "in one team’s chance to win the title between a home and an away win, shown when each result occurs "
            "in at least 100 trials.</p>"
        ),
    ]
    return _layout(
        con, "Conference race simulator | SportsRank", "".join(body), sport_slug=slug, active="simulator",
        canonical_path=race_path, description=race_description, breadcrumbs=crumbs,
    )
