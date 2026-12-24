"""Head-to-head records and final-rank histories from the public release."""

from html import escape
from itertools import groupby

from .archive_forms import field, form, game_link, lookup_program, program_list, select
from urllib.parse import urlencode

from .render import _game_bev_aev_cells, _layout, sport_crumbs
from .render_victory_chain import victory_chain_link


def _trajectory(con, teams, span):
    histories = []
    for team in teams:
        histories.append(
            dict(
                con.execute(
                    "SELECT s.year,m.rank FROM season_members m JOIN seasons s USING(season_id) "
                    "WHERE m.program_id=? AND s.is_final=1 ORDER BY year",
                    (team["program_id"],),
                )
            )
        )
    a, b = histories
    years = sorted(a.keys() & b.keys() if span == "overlap" else a.keys() | b.keys())
    if not years:
        return "<p>No completed seasons in the selected span.</p>"
    first, last = years[0], years[-1]
    bottom = max(h[y] for h in histories for y in years if y in h)

    def point(y, r):
        return f"{38 + 650 * (y - first) / max(1, last - first):.1f},{18 + 132 * (r - 1) / max(1, bottom - 1):.1f}"

    svg = [
        (
            '<svg role="img" aria-labelledby="chart-title chart-description" viewBox="0 0 720 180" width="720" '
            'style="max-width:100%;height:auto"><title id="chart-title">Final CORS ranks by season</title>'
            '<desc id="chart-description">Rank one is at the top. Values for both lines are in the following table.</desc>'
            '<path d="M38 18 V150 H688" stroke="currentColor" fill="none"/>'
            f'<text x="2" y="22">1</text><text x="2" y="150">{bottom}</text>'
            f'<text x="38" y="174">{first}</text><text x="688" y="174" text-anchor="end">{last}</text>'
        )
    ]
    for n, history in enumerate(histories):
        svg.append(f'<g class="compare-{n + 1}">')
        present = [y for y in years if y in history]
        for _, group in groupby(enumerate(present), key=lambda item: item[1] - item[0]):
            segment = [y for _, y in group]
            coords = [point(y, history[y]) for y in segment]
            if len(coords) == 1:
                x, y = coords[0].split(",")
                svg.append(f'<circle cx="{x}" cy="{y}" r="2" fill="currentColor"/>')
            else:
                dash = ' stroke-dasharray="5 3"' if n else ""
                svg.append(
                    f'<polyline points="{" ".join(coords)}" fill="none" stroke="currentColor" stroke-width="2"{dash}/>'
                )
        svg.append("</g>")
    svg.append("</svg>")
    names = [escape(t["canonical_name"]) for t in teams]
    rows = "".join(
        f"<tr><th>{year}</th><td>{a.get(year, '—')}</td><td>{b.get(year, '—')}</td></tr>" for year in years
    )
    return (
        f"<figure>{''.join(svg)}<figcaption>{names[0]} (solid) · {names[1]} (dashed)</figcaption></figure>"
        "<details><summary>Final rank by season</summary><table><thead><tr><th>Season</th>"
        f"<th>{names[0]}</th><th>{names[1]}</th></tr></thead><tbody>{rows}</tbody></table></details>"
    )


def _series(con, slug, a, b, order):
    gms = con.execute(
        "SELECT g.*,s.year FROM games g JOIN seasons s USING(season_id) WHERE "
        "((home_program_id=? AND away_program_id=?) OR (home_program_id=? AND away_program_id=?)) "
        "AND home_score IS NOT NULL AND away_score IS NOT NULL ORDER BY s.year,g.week,g.game_date,g.game_id",
        (a["program_id"], b["program_id"], b["program_id"], a["program_id"]),
    ).fetchall()
    if not gms:
        return "<h2>Series record</h2><p>No completed meetings in the archive.</p>"
    records = {label: [0, 0, 0] for label in ("Overall", "Home", "Away", "Neutral")}
    biggest = {1: None, -1: None}
    total = 0
    rows = []
    for g in gms:
        home = g["home_program_id"] == a["program_id"]
        venue = "Neutral" if g["neutral_site"] else "Home" if home else "Away"
        sign = 1 if home else -1
        margin = sign * (g["home_score"] - g["away_score"])
        total += margin
        result = (margin > 0) - (margin < 0)
        for record in (records["Overall"], records[venue]):
            record[{1: 0, -1: 1, 0: 2}[result]] += 1
        score = f"{escape(g['away_school'])} {g['away_score']} – {escape(g['home_school'])} {g['home_score']}"
        link = f'<a href="{escape(game_link(slug, g["year"], g))}">{score}</a>'
        if result and (biggest[result] is None or abs(margin) > biggest[result][0]):
            biggest[result] = abs(margin), f"{g['year']} · {link}"
        spread = g["home_handicap_num"]
        if spread is None:
            pick, upset = "—", "—"
        else:
            pick = (
                "Pick’em"
                if spread == 0
                else f"{escape(g['away_school'] if spread > 0 else g['home_school'])} by {abs(spread):.2f}"
            )
            upset = "Yes" if (g["home_score"] - g["away_score"]) * spread > 0 else "No"
        bev, aev = _game_bev_aev_cells(g, slug)
        deltas = ["—" if g[k] is None else f"{g[k]:+.4f}" for k in ("away_cors_delta", "home_cors_delta")]
        date = g["game_date"][:10] or f"Week {g['week']}"
        rows.append(
            f'<tr><td>{g["year"]}</td><td>{escape(date)}</td><th scope="row">{link}</th><td>{venue}</td>'
            f"<td>{pick}</td><td>{upset}</td><td>{deltas[0]} / {deltas[1]}</td><td>{bev}</td><td>{aev}</td></tr>"
        )
    summaries = "".join(
        f"<tr><th>{k}</th><td>{w}</td><td>{l}</td><td>{t}</td></tr>" for k, (w, l, t) in records.items()
    )
    wins = []
    for side, team in [(1, a), (-1, b)]:
        best = biggest[side]
        wins.append(
            f"<li>{escape(team['canonical_name'])} biggest win · "
            + (f"{best[0]} points, {best[1]}" if best else "No wins")
            + "</li>"
        )
    if order == "desc":
        rows.reverse()
    return (
        f"<h2>Series record</h2><p>{len(gms)} completed meetings. Records and sites from "
        f"{escape(a['canonical_name'])}’s perspective. Average margin {total / len(gms):+.2f} points.</p>"
        f"<table><thead><tr><th>Site</th><th>Wins</th><th>Losses</th><th>Ties</th></tr></thead><tbody>{summaries}</tbody></table>"
        f'<ul>{"".join(wins)}</ul><h2>Historical meetings</h2><div class="table-scroll"><table id="meetings"><thead><tr>'
        "<th>Season</th><th>Date or week</th><th>Game (away – home)</th><th>Site for A</th><th>Pregame CORS favorite</th>"
        "<th>Upset</th><th>ΔCORS (away / home)</th><th>BEV</th><th>AEV</th></tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table></div>"
    )


def render_compare(con, slug, query):
    sport = con.execute("SELECT * FROM sports WHERE slug=?", (slug,)).fetchone()
    if not sport:
        return None
    sid = sport["sport_id"]
    a, b = (lookup_program(con, sid, query.get(k, "")) for k in ("a", "b"))
    order = "asc" if query.get("order") == "asc" else "desc"
    span = "overlap" if query.get("span") == "overlap" else "all"
    controls = [
        field("a", "Team A", query.get("a", ""), listing="programs"),
        field("b", "Team B", query.get("b", ""), listing="programs"),
        select("span", "Rank history", [("all", "Full eras"), ("overlap", "Overlapping seasons")], span),
        select("order", "Games", [("desc", "Newest first"), ("asc", "Oldest first")], order),
    ]
    body = [
        f"<h1>Head-to-head program comparison</h1><p>{escape(sport['name'])}</p>",
        form(f"/{slug}/compare", controls, "Compare programs"),
        program_list(con, sid),
    ]
    if a and b and a["program_id"] != b["program_id"]:
        body += [
            f"<h2>{escape(a['canonical_name'])} and {escape(b['canonical_name'])}</h2>",
            victory_chain_link(con, slug, a, b, query.get("year", "")),
            _series(con, slug, a, b, order),
            "<h2>Final rank trajectory</h2>",
            _trajectory(con, (a, b), span),
        ]
    elif query.get("a") or query.get("b"):
        body.append("<p>Choose two different ranked programs.</p>")
    path = f"/{slug}/compare"
    description = (f"Compare any two {sport['name'].lower()} programs: every head-to-head game, upsets, "
                   "excitement scores and final CORS rank histories.")
    if a and b and a["program_id"] != b["program_id"]:
        # The two programs name the comparison; game order and rank span are view state.
        path += "?" + urlencode({"a": a["slug"], "b": b["slug"]})
        description = (f"{a['canonical_name']} vs. {b['canonical_name']} in {sport['name'].lower()}: every head-to-head "
                       "game, upsets, excitement scores and both programs’ final CORS rank histories.")
    return _layout(
        con, "Head-to-head program comparison | SportsRank", "".join(body), sport_slug=slug, active="compare",
        canonical_path=path, description=description,
        breadcrumbs=sport_crumbs(slug, (f"/{slug}/compare", "Head-to-head")),
    )
