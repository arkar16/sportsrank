"""Most impactful games, ranked from the immutable offline release."""

import re
from html import escape

from .archive_forms import (
    conferences,
    field,
    form,
    game_link,
    lookup_program,
    program_list,
    season_choices,
    select,
)
from .render import _conference_slug, _game_bev_aev_cells, _layout

METRICS = {
    "best": ("Best wins", "Opponent’s end-of-season CORS plus 4 × log₁₀(1 + winning margin)."),
    "worst": ("Worst losses", "Losing team’s end-of-season CORS minus the winner’s, adjusted for venue."),
    "non_fbs": ("Non-FBS losses by highest-rated FBS teams", "Ranked by the FBS loser’s end-of-season CORS."),
    "upset": (
        "Biggest pregame CORS upsets",
        "Points the eventual winner was given in its pregame CORS spread.",
    ),
    "marquee": ("Marquee matchups", "Sum of the two teams’ end-of-season CORS ratings."),
    "swing": ("Biggest single-game rating swings", "Largest absolute individual Kalman change in one game."),
}


def era_bounds(value):
    decade = re.fullmatch(r"(\d{3}0)s", value)
    if decade:
        return int(decade[1]), int(decade[1]) + 9
    pair = re.fullmatch(r"(\d{4})[-–](\d{4})", value)
    return (int(pair[1]), int(pair[2])) if pair else None


def _records(con, sport, metric, criteria, args, limit):
    # The metric identifier is selected exclusively from METRICS. Load the wide
    # game row only after limiting the sorted IDs via the narrow record index.
    rows = con.execute(
        f"SELECT game_id,{metric} AS value,year FROM game_impact WHERE {metric} IS NOT NULL AND "
        + " AND ".join(criteria)
        + f" ORDER BY {metric} DESC,game_id LIMIT ?",
        (*args, limit),
    ).fetchall()
    if not rows:
        return "<p>No qualifying games.</p>"
    ids = [r["game_id"] for r in rows]
    games = {
        g["game_id"]: g
        for g in con.execute(
            "SELECT g.*,a.rank AS ar,a.rating AS av,h.rank AS hr,h.rating AS hv FROM games g "
            "LEFT JOIN season_members a ON a.season_id=g.season_id AND a.program_id=g.away_program_id "
            "LEFT JOIN season_members h ON h.season_id=g.season_id AND h.program_id=g.home_program_id "
            "WHERE g.game_id IN (" + ",".join("?" for _ in ids) + ")",
            ids,
        )
    }
    body = []
    for row in rows:
        g = games[row["game_id"]]
        yr = row["year"]
        href = escape(game_link(sport, yr, g))
        score = f"{escape(g['away_school'])} {g['away_score']} – {escape(g['home_school'])} {g['home_score']}"
        ratings = [
            f"#{g[r]} {g[v]:+.2f}" if g[r] is not None else "—" for r, v in (("ar", "av"), ("hr", "hv"))
        ]
        when = g["game_date"][:10] or f"Week {g['week']}"
        deltas = [
            "—" if g[key] is None else f"{g[key]:+.4f}" for key in ("away_cors_delta", "home_cors_delta")
        ]
        bev, aev = _game_bev_aev_cells(g, sport)
        body.append(
            f'<tr><td>{yr}</td><td>{escape(when)}</td><th scope="row"><a href="{href}">{score}</a></th>'
            f'<td class="num">{row["value"]:.{4 if metric == "swing" else 2}f}</td>'
            f"<td>{ratings[0]} / {ratings[1]}</td><td>{deltas[0]} / {deltas[1]}</td><td>{bev}</td><td>{aev}</td></tr>"
        )
    return (
        '<div class="table-scroll"><table><thead><tr><th>Season</th><th>Date or week</th><th>Game (away – home)</th>'
        "<th>Impact</th><th>Closing rank and CORS (away / home)</th><th>ΔCORS (away / home)</th><th>BEV</th><th>AEV</th></tr></thead><tbody>"
        + "".join(body)
        + "</tbody></table></div>"
    )


def render_impact(con, slug, query):
    sport = con.execute("SELECT * FROM sports WHERE slug=?", (slug,)).fetchone()
    if not sport:
        return None
    sid = sport["sport_id"]
    path = f"/{slug}/games"
    choices = [(m, n[0]) for m, n in METRICS.items() if slug == "cfb" or m != "non_fbs"]
    scope = "current" if query.get("scope") == "current" else "all"
    season, era = query.get("season", ""), query.get("era", "")
    team, conf = query.get("team", ""), _conference_slug(query.get("conference", ""))
    hide = query.get("exclude_entrants", "") in ("1", "on", "true")
    metric = query.get("metric", "")
    if metric not in dict(choices):
        metric = ""
    limit = int(query["limit"]) if query.get("limit") in ("25", "50", "100") else 25
    confs = conferences(con, sid)
    criteria, args = ["sport_id=?"], [sid]
    if scope == "current" or season:
        year = (
            sport["current_season"]
            if scope == "current"
            else int(season)
            if re.fullmatch(r"[0-9]{4}", season)
            else -1
        )
        criteria.append("year=?")
        args.append(year)
        if scope == "current" and season and season != str(year):
            criteria.append("0")
    else:
        criteria.append("closed=1")
    if era:
        criteria.append("year BETWEEN ? AND ?")
        args.extend(era_bounds(era) or (1, 0))
    if team:
        person = lookup_program(con, sid, team)
        key = person["program_id"] if person else -1
        criteria.append(
            "game_id IN (SELECT game_id FROM game_impact WHERE home_id=? "
            "UNION ALL SELECT game_id FROM game_impact WHERE away_id=?)"
        )
        args.extend((key, key))
    if conf:
        name = confs.get(conf, "?")
        criteria.append("(home_conf=? OR away_conf=?)")
        args.extend((name, name))
    if hide:
        criteria.append("entrant=0")
    controls = [
        select("scope", "Scope", [("all", "All-time"), ("current", "Current season")], scope),
        select(
            "season",
            "Season",
            [("", "All eligible seasons"), *season_choices(con, sid, ranked_only=False)],
            season,
        ),
        field("era", "Era (e.g. 2000–2025)", era),
        field("team", "Team", team, listing="programs"),
        select("conference", "Conference", [("", "All conferences"), *confs.items()], conf),
        select("metric", "Table", [("", "All tables"), *choices], metric),
        select("limit", "Rows per table", [(n, n) for n in (25, 50, 100)], limit),
        '<label><input type="checkbox" name="exclude_entrants" value="1"'
        + (" checked" if hide else "")
        + "> Exclude first-season entrants</label>",
    ]
    content = [
        (
            f"<h1>Most impactful CORS games</h1><p>{escape(sport['name'])} · Completed games. "
            "All-time uses FINAL ratings. The active season uses its latest checkpoint.</p>"
        ),
        form(path, controls, "Show games"),
        program_list(con, sid),
    ]
    for key, title in choices:
        if metric and metric != key:
            continue
        content += [
            f'<section id="{key}"><h2>{title}</h2><p>{METRICS[key][1]}</p>',
            _records(con, slug, key, criteria, args, limit),
            "</section>",
        ]
    other = "cfb" if slug == "cbb" else "cbb"
    return _layout(
        con,
        "Most impactful CORS games | SportsRank",
        "".join(content),
        sport_slug=slug,
        active="games",
        related_nav=[
            (f"/{other}/games", "Football games" if other == "cfb" else "Basketball games"),
            (f"/{slug}/excitement/bev", "BEV leaders"),
            (f"/{slug}/excitement/aev", "AEV leaders"),
        ],
    )
