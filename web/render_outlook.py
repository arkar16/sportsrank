"""Read-only team outlooks from the published conference race and projected bracket."""

from functools import lru_cache
from html import escape
import sqlite3

from . import render_brackets
from .bracket_format import basketball_format
from .conference_policies import policy_for
from .render_bubble import _seeds, _status
from .render_simulator import _odds, prepare_schedules


@lru_cache(maxsize=8)
def _active(con, sport, season_id):
    season = con.execute(
        "SELECT 1 FROM seasons s JOIN sports p USING(sport_id) WHERE s.season_id=? "
        "AND s.year=p.current_season AND NOT s.is_final AND s.latest_checkpoint!='FINAL'", (season_id,),
    ).fetchone()
    if not season:
        return False
    # Bubble Watch retires its projected field when the NCAA field is set.
    return sport != "cbb" or con.execute(
        "SELECT 1 FROM games WHERE season_id=? AND ncaa_round!='' LIMIT 1", (season_id,),
    ).fetchone() is None


@lru_cache(maxsize=8)
def _conference_rows(con, season_id, year):
    """Use the simulator's displayed order and published baseline, never a fan's scenario."""
    rows = {}
    for conf, schedule in prepare_schedules(con).get(season_id, {}).items():
        if schedule.legacy:
            continue
        verified = policy_for("cbb", year, conf).seeding_verified
        for rank, baseline in enumerate(schedule.baseline, 1):
            (slug, _name, _cw, _cg, _ow, _og, wins, games, _overall, _total,
             first, _final, title, first_upper, _final_upper, title_upper, _trials) = baseline
            stats = [(f"{schedule.name} projection", f"#{rank} · {wins:.1f}–{games - wins:.1f}")]
            if verified:
                stats.extend([("Conference No. 1 seed", _odds(first, first_upper)),
                              ("Win conference tournament", _odds(title, title_upper))])
            rows[slug] = conf, stats
    return rows


@lru_cache(maxsize=8)
def _national_rows(con, sport, year):
    """Propagate title odds once per immutable release connection and projected field."""
    field = render_brackets.load_bracket(con, sport, year)
    if field is None or field.confirmed:
        return {}
    slug_to_id = dict(con.execute(
        "SELECT p.slug, p.program_id FROM programs p JOIN sports s ON s.sport_id=p.sport_id WHERE s.slug=?",
        (sport,),
    ))
    cov, _ = render_brackets.posterior_covariance(con, sport, year, [slug_to_id.get(t.slug) for t in field.teams])
    scenario = render_brackets.calculate_correlated(field, {}, covariance=cov)
    rows = {}
    if sport == "cbb":
        selection = field.selection
        seeds = _seeds(field, basketball_format(year))
        for i, row in enumerate(selection.at_large + selection.out):
            rows[row["slug"]] = [("Projected NCAA field", _status(i, len(selection.at_large)))]
    for i, entrant in enumerate(field.teams):
        if sport == "cbb":
            stats = rows.setdefault(entrant.slug, [("Projected NCAA field", "Automatic")])
            seed = seeds[entrant.slug]
        else:
            bid = "Conference champion" if entrant.bid == "Projected champion" else entrant.bid
            stats = rows[entrant.slug] = [("Projected CFP field", bid)]
            seed = f"#{entrant.seed}"
        stats.extend([("Seed", seed), ("National title", f"{scenario.odds[i][-1]:.1%}")])
    return rows


def _line(stats) -> str:
    return '<dl>' + "".join(
        f"<div><dt>{escape(label)}</dt><dd>{escape(value)}</dd></div>" for label, value in stats
    ) + "</dl>"


def team_outlook(con: sqlite3.Connection, sport: str, year: int, season_id: int, slug: str) -> str:
    """For a currently ranked team in the active season only."""
    if not _active(con, sport, season_id):
        return ""
    lines, links = [], []
    if sport == "cbb":
        race = _conference_rows(con, season_id, year).get(slug)
        if race:
            conf, stats = race
            lines.append(_line(stats))
            links.append(f'<a href="/cbb/simulator?conf={escape(conf)}">Conference race</a>')
    national = _national_rows(con, sport, year)
    if national:
        if sport == "cbb" and slug in national:
            lines.append(_line(national[slug]))
            links.extend(['<a href="/cbb/bubble">Bubble Watch</a>', '<a href="/cbb/bracket">Bracket</a>'])
        elif sport == "cfb":
            lines.append(_line(national.get(slug, [("Projected CFP field", "Out")])))
            links.append('<a href="/cfb/playoff">Playoff bracket</a>')
    if not lines:
        return ""
    return (
        '<section class="team-outlook" aria-labelledby="outlook-heading">'
        '<div><h2 id="outlook-heading">Team outlook</h2>'
        f'<p>{" · ".join(links)}</p></div>{"".join(lines)}</section>'
    )
