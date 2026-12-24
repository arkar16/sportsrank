"""Idle CORS moves and one-game effects for teams and conferences."""
from __future__ import annotations

from html import escape
from urllib.parse import urlencode

from .archive_forms import form, lookup_program, programs, season_choices, select
from .attribution_index import couch_boards
from .render import _layout, sport_crumbs
from .render_moral import _panel, _table
from .render_old_money import _points
from .render_why_above import feature_card


def _change(value):
    if value and abs(value) < .005:
        return "+<0.01" if value > 0 else "−<0.01"
    return _points(value)


def _board(sport, kind, group, rows):
    subject = "Conference" if group else "Team"
    title = (f"{subject} idle weeks" if kind == "idle" else f"{subject} gains and losses from one game")
    key = f'{kind}-{"conferences" if group else "teams"}'
    heads = [(subject, False), ("Season", False), ("Week", True), ("Mean Δ" if group else "Δ CORS", True)]
    if sport == "cfb":
        heads.append(("Biggest catalyst" if kind == "idle" else "Result", False))
    body = []
    for r in rows:
        if group:
            name = f'{escape(r["conference"])} ({r["members"]})'
        else:
            name = f'<a href="/{sport}/teams/{escape(r["slug"])}/{r["year"]}">{escape(r["team"])}</a>'
        catalyst = ""
        if sport == "cfb":
            result = escape(r["catalyst"] or "—")
            if kind == "idle" and r["impact"] is not None:
                result += f' ({escape(_change(r["impact"]))})'
            catalyst = f"<td>{result}</td>"
        tone = "rise" if r["delta"] > 0 else "fall"
        body.append(f'<tr><th scope="row">{name}</th><td>{escape(r["label"])}</td><td class="num">{r["week"]}</td>'
                    f'<td class="num {tone}"><strong>{escape(_change(r["delta"]))}</strong></td>{catalyst}</tr>')
    return _panel(key, title, _table(title, heads, body) if body else "<p>No qualifying moves.</p>")


def _highlights(con, path, season, team, boards):
    idle = boards.get(("idle", False))
    games = boards.get(("game", False))
    choices = (games or idle) if team else (idle or games)
    if not choices:
        return "", ()
    r = choices[0]
    view = path + "?" + urlencode({"season": season, "team": team["slug"] if team else ""})
    caption = f'{r["label"]} · Week {r["week"]}'
    detail = "while idle" if r["kind"] == "idle" else "from another team’s game"
    change = _change(r["delta"])
    note = (f'{r["team"]} moved {change} CORS points while idle.' if r["kind"] == "idle"
            else f'{r["catalyst"]} was worth {change} CORS points to {r["team"]}.')
    rows = [("Biggest catalyst", r["catalyst"])] if r["catalyst"] else []
    bar, head = feature_card(con, "couch-wins", view, f"Couch Wins · {caption}", r["team"],
                             f"{change} {detail}", rows)
    return f'<p class="edition">{escape(caption)}</p><p><strong>{escape(note)}</strong></p>{bar}', head


def render_couch_wins(con, sport_slug, query):
    if sport_slug not in ("cfb", "cbb"):
        return None
    sport = con.execute("SELECT * FROM sports WHERE slug=?", (sport_slug,)).fetchone()
    if not sport:
        return None
    path = f"/{sport_slug}/couch-wins"
    sid = sport["sport_id"]
    seasons = season_choices(con, sid)
    current = sport["current_season"]
    selected = query.get("season", str(current))
    default = current if current in dict(seasons) else next((y for y, _ in seasons), None)
    year = None if selected == "all" else next((y for y, _ in seasons if selected == str(y)), default)
    team = lookup_program(con, sid, query.get("team", ""))
    controls = [
        select("season", "Season", [("all", "All time"), *seasons], year or "all"),
        select("team", "Team", [("", "All teams"), *((p["slug"], p["canonical_name"]) for p in programs(con, sid))],
               team["slug"] if team else ""),
    ]
    body = [
        "<h1>Couch Wins</h1><p>Who gained the most or lost the most without playing? "
        "An idle week counts the full change in CORS between weekly rankings.</p>",
        form(path, controls, "Show moves"),
    ]
    if team:
        body.append(f'<p>Showing {escape(team["canonical_name"])} and its conference each season.</p>')
    boards = couch_boards(con, sport_slug, year, team["program_id"] if team else None)
    head = ()
    if not any(boards.values()):
        body.append("<p>No qualifying Couch Wins are available for this selection. Try a different season or team.</p>")
    else:
        lead, head = _highlights(con, path, year or "all", team, boards)
        body += [lead, "<p>Conference averages include at least two idle members. Their count appears in parentheses.</p>"]
        if sport_slug == "cfb":
            body.append("<p>The catalyst is the game with the largest effect in either direction that week. "
                        "Other results can offset it.</p>")
        else:
            body.append("<p>Basketball uses published weekly ratings and completed games. "
                        "The week shown is the closing checkpoint. Individual game effects are unavailable.</p>")
        body += ['<div class="movers-grid">', *(_board(sport_slug, "idle", group, boards.get(("idle", group), []))
                                                for group in (False, True)), "</div>"]
        if sport_slug == "cfb" and any(boards.get(("game", group)) for group in (False, True)):
            body += [
                "<h2>One game somewhere else</h2>"
                "<p>A team can play that week and still benefit from someone else’s result. "
                "For each season, we measure the biggest boosts and setbacks by comparing the rating with and "
                "without one game, holding the other weights fixed. Conference averages exclude the teams in that game.</p>",
                '<div class="movers-grid">',
                *(_board(sport_slug, "game", group, boards.get(("game", group), [])) for group in (False, True)),
                "</div>",
            ]
    related = [(f"/{sport_slug}/movers", "Biggest movers")]
    if sport_slug == "cfb":
        related.append(("/cfb/why-above", "Why Are They Above Us?"))
    return _layout(
        con, f'Couch Wins | {sport["name"]} | SportsRank', "".join(body),
        sport_slug=sport_slug, active="couch-wins", canonical_path=path, extra_head=head,
        description="Which teams gained or lost the most CORS points on a week off? Compare teams and conferences by season.",
        breadcrumbs=sport_crumbs(sport_slug, (path, "Couch Wins")), related_nav=related,
    )
