"""Price a hypothetical matchup from the selected team-season checkpoints."""

from html import escape
from math import exp

from .archive_forms import (
    field,
    form,
    lookup_program,
    program_list,
    season_choices,
    select,
)
from urllib.parse import urlencode

from .render import _layout, _win_probability, sport_crumbs
from .render_excitement import graded_number


def price_matchup(sport, rating_a, rating_b, rank_a, rank_b, adjustment):
    margin = rating_a - rating_b + adjustment
    close = 14.0 if sport == "cfb" else 6.0
    bev = 60 * exp(-(rank_a + rank_b - 2) / 100) + 40 * exp(-((margin / close) ** 2))
    return margin, _win_probability(margin, sport_slug=sport), bev


def matchup_team(con, sport_id, team, year):
    p = lookup_program(con, sport_id, team)
    if p is None:
        return None
    return con.execute(
        "SELECT m.*,s.year,s.label,s.latest_checkpoint,s.is_final,p.canonical_name,p.slug FROM season_members m "
        "JOIN seasons s USING(season_id) JOIN programs p USING(program_id) "
        "WHERE p.program_id=? AND s.year=?",
        (p["program_id"], year),
    ).fetchone()


def venue_adjustment(con, sport, a, b, site):
    """Use the host's court in the shared season, or the current season for cross-era games."""
    if site == "neutral":
        return None, 0.0
    year = a["year"] if a["year"] == b["year"] else sport["current_season"]
    host = a if site == "home" else b
    points = con.execute(
        "SELECT COALESCE(h.points,s.home_advantage) FROM seasons s LEFT JOIN home_courts h "
        "ON h.season_id=s.season_id AND h.program_id=? WHERE s.sport_id=? AND s.year=?",
        (host["program_id"], sport["sport_id"], year),
    ).fetchone()[0]
    return year, points if site == "home" else -points


def render_matchup(con, slug, query):
    sport = con.execute("SELECT * FROM sports WHERE slug=?", (slug,)).fetchone()
    if not sport:
        return None
    sid, current = sport["sport_id"], sport["current_season"]
    years = season_choices(con, sid)
    controls, teams = [], []
    for side in ("a", "b"):
        team = query.get(side, "")
        year = query.get("year_" + side, str(current))
        controls += [
            field(side, "Team " + side.upper(), team, listing="programs"),
            select("year_" + side, "Season " + side.upper(), years, year),
        ]
        teams.append(matchup_team(con, sid, team, year))
    site = query.get("site", "neutral")
    if site not in ("home", "away", "neutral"):
        site = "neutral"
    controls.append(
        select(
            "site", "Site", [("neutral", "Neutral"), ("home", "Team A hosts"), ("away", "Team B hosts")], site
        )
    )
    body = [
        (
            f"<h1>Hypothetical matchup</h1><p>{escape(sport['name'])} · Pair two team-seasons using "
            "FINAL ratings for completed seasons and the latest checkpoint for the active season.</p>"
        ),
        f'<p>Want a full tournament? Try the <a href="/{slug}/cross-era-bracket">Cross-Era Bracket Builder</a>.</p>',
        form(f"/{slug}/matchup", controls, "Calculate spread"),
        program_list(con, sid),
    ]
    a, b = teams
    if a and b:
        venue_year, adj = venue_adjustment(con, sport, a, b, site)
        margin, probability, bev = price_matchup(slug, a["rating"], b["rating"], a["rank"], b["rank"], adj)
        table = []
        for t in teams:
            href = f"/{slug}/teams/{t['slug']}/{t['year']}"
            table.append(
                f'<tr><th scope="row"><a href="{escape(href)}">{escape(t["label"])} {escape(t["canonical_name"])}</a></th>'
                f"<td>{escape(t['latest_checkpoint'])}</td><td>{t['rank']}</td><td>{t['rating']:+.2f}</td>"
                f"<td>{escape(t['record_text'])}</td></tr>"
            )
        pick = (
            "Pick’em"
            if abs(margin) < 0.005
            else f"{escape((a if margin > 0 else b)['canonical_name'])} by {abs(margin):.2f}"
        )
        body += [
            (
                f'<h2 id="spread">CORS spread · {pick}</h2><p>Team A win probability <strong>{probability:.1%}</strong>. '
                f"Team B win probability <strong>{1 - probability:.1%}</strong>. "
                f"Pregame appeal (BEV) <strong>{graded_number(slug, 'BEV', f'{bev:.1f}')}</strong>.</p>"
            ),
            (
                "<table><thead><tr><th>Team-season</th><th>Checkpoint</th><th>Rank</th><th>CORS</th><th>Record</th>"
                "</tr></thead><tbody>"
            ),
            "".join(table),
            "</tbody></table>",
            f"<p>Venue adjusts Team A’s margin by {adj:+.2f} points"
            + (f" using {venue_year} home advantage." if site != "neutral" else " on a neutral site.")
            + f" Win probability uses Student’s t (14 degrees of freedom, margin SD {15 if slug == 'cfb' else 11} points). "
            "BEV uses ranks and the projected margin. This is a hypothetical comparison.</p>",
        ]
    elif query.get("a") or query.get("b"):
        body.append("<p>Choose two programs with a ranking in their selected seasons.</p>")
    path = f"/{slug}/matchup"
    description = (f"Price a hypothetical {sport['name'].lower()} game between any two team-seasons: "
                   "CORS spread, win probability and pregame appeal (BEV).")
    if a and b:
        # The two team-seasons and the venue name the matchup, in one fixed order.
        params = {"a": a["slug"], "year_a": a["year"], "b": b["slug"], "year_b": b["year"]}
        if site != "neutral":
            params["site"] = site
        path += "?" + urlencode(params)
        favorite = "Pick’em" if abs(margin) < 0.005 else f"{(a if margin > 0 else b)['canonical_name']} by {abs(margin):.2f}"
        venue = {"neutral": "neutral site", "home": f"at {a['canonical_name']}", "away": f"at {b['canonical_name']}"}[site]
        description = (f"Hypothetical {a['label']} {a['canonical_name']} vs. {b['label']} {b['canonical_name']} "
                       f"({venue}): CORS spread {favorite}, {probability:.0%} win chance for {a['canonical_name']}.")
    return _layout(con, "Hypothetical matchup | SportsRank", "".join(body), sport_slug=slug, active="matchup",
                   canonical_path=path, description=description,
                   breadcrumbs=sport_crumbs(slug, (f"/{slug}/matchup", "Matchup calculator")))
