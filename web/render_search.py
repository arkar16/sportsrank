"""Search public archive entities and the games that connect them."""

import re
from html import escape

from .archive_forms import conferences, field, form, game_link, programs, select
from .render import _layout, _season_url


def _links(items):
    return (
        "<ul>"
        + "".join(f'<li><a href="{escape(href)}">{escape(name)}</a></li>' for href, name in items)
        + "</ul>"
    )


def _matching_programs(directory, text):
    def key(p):
        name = p["canonical_name"].casefold()
        return name != text, not name.startswith(text), name

    return sorted(
        (p for p in directory if text in p["canonical_name"].casefold() or text == p["slug"]), key=key
    )


def _notable_games(con, sid, year, ids):
    if len(ids) >= 2:
        g1, g2 = ids[:2]
        where = "((home_id=? AND away_id=?) OR (home_id=? AND away_id=?))"
        args = [g1, g2, g2, g1]
    elif ids:
        where = "game_id IN (SELECT game_id FROM game_impact WHERE home_id=? UNION ALL SELECT game_id FROM game_impact WHERE away_id=?)"
        args = [ids[0], ids[0]]
    elif year:
        where = "1"
        args = []
    else:
        return []
    if year:
        where += " AND year=?"
        args.append(year)
    return con.execute(
        "WITH top AS MATERIALIZED (SELECT game_id,year,marquee FROM game_impact WHERE sport_id=? "
        "AND marquee IS NOT NULL AND " + where + " ORDER BY marquee DESC,game_id LIMIT 8) "
        "SELECT g.*,top.year FROM top JOIN games g USING(game_id) ORDER BY top.marquee DESC,g.game_id",
        (sid, *args),
    ).fetchall()


def render_search(con, query):
    raw = query.get("q", "").strip()[:160]
    text = raw.casefold()
    chosen = query.get("sport", "all")
    if chosen not in ("cfb", "cbb"):
        chosen = "all"
    controls = [
        field("q", "Search the archive", raw),
        select(
            "sport",
            "Sport",
            [("all", "Both sports"), ("cfb", "College football"), ("cbb", "Men’s basketball")],
            chosen,
        ),
    ]
    body = ["<h1>Archive search</h1>", form("/search", controls, "Search")]
    if not text:
        body.append(
            "<p>Enter a program, conference, season or two opponents. A year narrows a game search.</p>"
        )
    found = False
    for sport in con.execute(
        "SELECT * FROM sports WHERE ?='all' OR slug=? ORDER BY sport_id", (chosen, chosen)
    ):
        if not text:
            break
        slug, sid = sport["slug"], sport["sport_id"]
        directory = programs(con, sid)
        sections = []
        matches = _matching_programs(directory, text)
        if matches:
            sections += [
                "<h3>Programs</h3>",
                _links([(f"/{slug}/teams/{p['slug']}", p["canonical_name"]) for p in matches]),
            ]
        confs = [
            (f"/{slug}/conferences/{key}", name)
            for key, name in conferences(con, sid).items()
            if text in name.casefold() or text == key
        ]
        if confs:
            sections += ["<h3>Conferences</h3>", _links(confs)]
        seasons = []
        for s in con.execute(
            "SELECT year,label,is_ranked FROM seasons WHERE sport_id=? ORDER BY year DESC", (sid,)
        ):
            if text in str(s["year"]) or text in s["label"].casefold():
                href = _season_url(slug, s["year"])
                seasons.append((href if s["is_ranked"] else href + "/excitement", s["label"]))
        if seasons:
            sections += ["<h3>Seasons</h3>", _links(seasons)]
        year_match = re.search(r"\b(18\d{2}|19\d{2}|20\d{2})\b", text)
        year = int(year_match[1]) if year_match else None
        remaining = re.sub(r"\b(?:18\d{2}|19\d{2}|20\d{2}|vs\.?|versus|at)\b|@", " ", text)
        ids = []
        # Longest names first so a search for "Ohio State" does not select "Ohio".
        for p in sorted(directory, key=lambda p: -len(p["canonical_name"])):
            name = p["canonical_name"].casefold()
            if name in remaining:
                pattern = r"(?<!\w)" + re.escape(name) + r"(?!\w)"
                remaining, n = re.subn(pattern, " ", remaining)
                if n:
                    ids.append(p["program_id"])
            if len(ids) == 2:
                break
        if not ids and len(matches) == 1:
            ids.append(matches[0]["program_id"])
        if ids or (year and not remaining.strip()):
            games = _notable_games(con, sid, year, ids)
            if games:
                sections += [
                    "<h3>Notable games by combined CORS</h3>",
                    _links(
                        [
                            (
                                game_link(slug, g["year"], g),
                                f"{g['year']} · {g['away_school']} {g['away_score']} – {g['home_school']} {g['home_score']}",
                            )
                            for g in games
                        ]
                    ),
                ]
        if sections:
            found = True
            body += [f"<section><h2>{escape(sport['name'])}</h2>", *sections, "</section>"]
    if text and not found:
        body.append(f"<p>No archive matches for “{escape(raw)}”.</p>")
    # Search terms never reach the canonical URL or description.
    return _layout(
        con,
        "Archive search | SportsRank",
        "".join(body),
        sport_slug="cbb" if chosen == "cbb" else "cfb",
        active="search",
        canonical_path="/search",
        description=("Search the SportsRank archive for college football and men’s basketball programs, "
                     "conferences, seasons and games between two opponents."),
    )
