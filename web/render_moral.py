"""Moral Victories: losses that raised a team's CORS rating, wins that lowered it, and the solid wins left over."""

from __future__ import annotations

from html import escape
import re
from urllib.parse import urlencode

from .archive_forms import field, form, game_link, lookup_program, program_list, season_choices, select
from .forecast_cards import recap_path
from .legacy import PUBLIC_ORIGIN
from .render import _layout, _team_label, sport_crumbs
from .share_card import feature_card_head_html, share_card_controls

# An all-time season needs a real schedule behind it.
MIN_GAMES = {"cfb": 8, "cbb": 20}
SEASON_ROWS, GAME_ROWS = 15, 25
NUM = ' class="num"'
_TEAM_SEASONS = (
    "SELECT ms.*,m.record_text,m.rank,p.slug,p.canonical_name,p.mark_path,s.label FROM moral_seasons ms "
    "JOIN seasons s USING(sport_id,year) JOIN season_members m USING(season_id,program_id) "
    "JOIN programs p USING(program_id) WHERE ms.sport_id=? "
)
_BETTER = "ms.up-ms.wins DESC,ms.change DESC,p.canonical_name"
_WORSE = "ms.up-ms.wins,ms.change,p.canonical_name"
_SOLID = "ms.wins-ms.hollow_wins DESC,ms.hollow_wins,ms.change DESC,p.canonical_name"

_COUNTS = {
    "moral": ("Moral victories", lambda r: r["moral_wins"]),
    "solid": ("Solid wins", lambda r: r["wins"] - r["hollow_wins"]),
    "hollow": ("Hollow wins", lambda r: r["hollow_wins"]),
}
_ODD, _GOOD = ("moral", "hollow"), ("solid", "hollow")


def moral_record(row) -> str:
    """Games that raised the rating, then games that lowered it. A game that did neither is a tie."""
    even = row["games"] - row["up"] - row["down"]
    return f'{row["up"]}–{row["down"]}' + (f"–{even}" if even else "")


def moral_link(con, sport: str, slug: str, program_id: int, year: int) -> tuple[str, str] | None:
    row = con.execute(
        "SELECT ms.* FROM moral_seasons ms JOIN sports s USING(sport_id) WHERE s.slug=? AND program_id=? AND year=?",
        (sport, program_id, year),
    ).fetchone()
    if row is None:
        return None
    return f"/{sport}/moral-victories?" + urlencode({"season": year, "team": slug}), f"Moral record {moral_record(row)}"


def _record(text: str) -> str:
    return escape(re.sub(r"(?<=\d)-(?=\d)", "–", text))


def _team(sport, row) -> str:
    return _team_label(row["canonical_name"], f'/{sport}/teams/{row["slug"]}/{row["year"]}', row["mark_path"])


def _table(label: str, heads: list[tuple[str, bool]], body: list[str], *, sortable: bool = False) -> str:
    columns = "".join(f'<th scope="col"{NUM if number else ""}>{head}</th>' for head, number in heads)
    sort = ' data-sortable="rankings"' if sortable else ""
    return (
        f'<div class="table-scroll" role="region" aria-label="{escape(label)}" tabindex="0">'
        f'<table class="movers-table"{sort}><thead><tr>{columns}</tr></thead><tbody>{"".join(body)}</tbody></table></div>'
    )


def _team_table(sport, label, rows, *, counts=("moral", "solid", "hollow"), season=True, team=True, rank=True, sortable=False) -> str:
    if not rows:
        return "<p>No qualifying teams.</p>"
    heads = [*([("Season", False)] if season else []), *([("Team", False)] if team else []),
             ("Record", True), ("Moral record", True),
             *((_COUNTS[key][0], True) for key in counts),
             *([("CORS rank", True)] if rank else [])]
    body = []
    for r in rows:
        year = f'<a href="/{sport}/teams/{r["slug"]}/{r["year"]}">{escape(r["label"])}</a>' if not team else escape(r["label"])
        body.append(
            "<tr>" + (f"<td>{year}</td>" if season else "") + (f'<th scope="row">{_team(sport, r)}</th>' if team else "")
            + f'<td class="num">{_record(r["record_text"])}</td>'
            f'<td class="num" data-sort-value="{(r["up"] - r["down"]) / r["games"]:.4f}"><strong>{moral_record(r)}</strong></td>'
            + "".join(f'<td class="num">{_COUNTS[key][1](r)}</td>' for key in counts)
            + (f'<td class="num">{r["rank"]}</td>' if rank else "") + "</tr>"
        )
    return _table(label, heads, body, sortable=sortable)


def _games(con, sport_row, metric, *, year=None, program_id=None, limit=GAME_ROWS):
    """The games that raised the loser (moral) or lowered the winner (hollow) the most."""
    criteria, args = [f"sport_id=? AND {metric} IS NOT NULL"], [sport_row["sport_id"]]
    if year is None:
        criteria.append("closed=1")
    else:
        criteria.append("year=?")
        args.append(year)
    if program_id is not None:
        criteria.append(
            "game_id IN (SELECT game_id FROM games WHERE CASE WHEN home_program_id=? THEN home_score-away_score "
            "WHEN away_program_id=? THEN away_score-home_score END " + ("<0)" if metric == "moral" else ">0)")
        )
        args += [program_id, program_id]
    return con.execute(
        f"SELECT leaders.year,leaders.value,g.*,s.label FROM (SELECT game_id,year,{metric} AS value FROM game_impact "
        f"WHERE {' AND '.join(criteria)} ORDER BY {metric} DESC,game_id LIMIT ?) leaders "
        "JOIN games g USING(game_id) JOIN seasons s USING(season_id) ORDER BY leaders.value DESC,g.game_id",
        (*args, limit),
    ).fetchall()


def _line(game, home: bool) -> str:
    """The team's own CORS spread before the game, negative when it was favored."""
    line = game["home_handicap_num"]
    if line is None:
        return "—"
    line = float(line) if home else -float(line)
    return "Even" if round(line, 1) == 0 else f"{line:+.1f}".replace("-", "−")


def _game_table(con, sport, metric, rows) -> str:
    if not rows:
        return "<p>No qualifying games.</p>"
    moral = metric == "moral"
    body = []
    for g in rows:
        home_won = g["home_score"] > g["away_score"]
        home = home_won != moral  # The team the row is about: the loser, or the hollow winner.
        own, other = ("home", "away") if home else ("away", "home")
        href = recap_path(con, sport, g["year"], g) or game_link(sport, g["year"], g)
        verb = "lost to" if moral else "beat"
        high, low = max(g["home_score"], g["away_score"]), min(g["home_score"], g["away_score"])
        site = "neutral site" if g["neutral_site"] else f'at {g["home_school"]}'
        body.append(
            f'<tr><td>{escape(g["label"])}</td><th scope="row"><strong>{escape(g[f"{own}_school"])}</strong> {verb} '
            f'{escape(g[f"{other}_school"])}</th><td class="num"><a href="{escape(href)}">{high}–{low}</a></td>'
            f'<td class="num {"rise" if moral else "fall"}">{"+" if moral else "−"}{g["value"]:.2f}</td>'
            f'<td class="num">{_line(g, home)}</td><td>{escape(site)}</td></tr>'
        )
    label = "Moral victories" if moral else "Hollow wins"
    heads = [("Season", False), ("Game", False), ("Score", True), ("Δ CORS", True), ("CORS spread", True), ("Site", False)]
    return _table(label, heads, body)


def _panel(key, title, content, note="") -> str:
    return (f'<section class="movers-panel" id="{key}"><h2>{escape(title)}</h2>'
            f'{f"<p>{note}</p>" if note else ""}{content}</section>')


def _game_panels(con, sport_row, **filters) -> str:
    sport = sport_row["slug"]
    return (
        _panel("moral-victories", "Biggest moral victories",
               _game_table(con, sport, "moral", _games(con, sport_row, "moral", **filters)),
               "The losses that raised the loser’s rating the most.")
        + _panel("hollow-wins", "Hollowest wins",
                 _game_table(con, sport, "hollow", _games(con, sport_row, "hollow", **filters)),
                 "The wins that cost the winner the most.")
    )


def _season_by_season(con, sport_row) -> str:
    """Each finished season's best moral record beside the CORS #1."""
    sport = sport_row["slug"]
    rows = con.execute(_TEAM_SEASONS + "AND ms.closed=1 AND (m.rank=1 OR ms.games>=?)",
                       (sport_row["sport_id"], MIN_GAMES[sport])).fetchall()
    best, top = {}, {}
    for r in rows:
        if r["rank"] == 1:
            top[r["year"]] = r
        if r["games"] >= MIN_GAMES[sport]:
            score = ((r["up"] - r["down"]) / r["games"], r["change"])
            if r["year"] not in best or score > best[r["year"]][0]:
                best[r["year"]] = (score, r)
    body = []
    for year in sorted(best, reverse=True):
        r, one = best[year][1], top.get(year)
        body.append(
            f'<tr><td><a href="/{sport}/moral-victories?season={year}">{escape(r["label"])}</a></td>'
            f'<th scope="row">{_team(sport, r)}</th><td class="num">{_record(r["record_text"])}</td>'
            f'<td class="num"><strong>{moral_record(r)}</strong></td>'
            + (f'<td>{_team(sport, one)}</td><td class="num">{_record(one["record_text"])}</td>'
               f'<td class="num"><strong>{moral_record(one)}</strong></td>' if one else "<td>—</td>" * 3) + "</tr>"
        )
    if not body:
        return "<p>No finished seasons.</p>"
    heads = [("Season", False), ("Moral champion", False), ("Record", True), ("Moral record", True),
             ("CORS #1", False), ("Record", True), ("Moral record", True)]
    earlier = body[SEASON_ROWS:]
    return _table("Moral champions by season", heads, body[:SEASON_ROWS]) + (
        f"<details><summary>{len(earlier)} earlier seasons</summary>"
        + _table("Earlier moral champions", heads, earlier) + "</details>" if earlier else ""
    )


def _share(con, sport_id) -> str:
    losses, moral, wins, hollow, first = con.execute(
        "SELECT SUM(losses),SUM(moral_wins),SUM(wins),SUM(hollow_wins),MIN(label) FROM moral_seasons "
        "JOIN seasons USING(sport_id,year) WHERE sport_id=? AND closed=1", (sport_id,)).fetchone()
    if not losses or not wins:
        return ""
    return f" Since {escape(first)}, {moral / losses:.0%} of losses were moral victories and {hollow / wins:.0%} of wins were hollow."


def render_moral(con, slug: str, query: dict[str, str]) -> str | None:
    sport = con.execute("SELECT * FROM sports WHERE slug=?", (slug,)).fetchone()
    if sport is None:
        return None
    sid, path = sport["sport_id"], f"/{slug}/moral-victories"
    seasons = season_choices(con, sid)
    labels = {str(year): label for year, label in seasons}
    season, team = query.get("season", ""), query.get("team", "").strip()
    if season not in labels:
        season = ""
    program = lookup_program(con, sid, team) if team else None
    year = int(season) if season else None

    noun = "football" if slug == "cfb" else "basketball"
    content = [
        "<h1>Moral Victories</h1>",
        "<p>A <strong>moral victory</strong> is a loss that raised a team’s CORS rating. A <strong>hollow win</strong> "
        "is a win that lowered it, and every other win is a <strong>solid win</strong>. A <strong>moral record</strong> counts every game that way: up is a win, down is a loss."
        + _share(con, sid) + "</p>",
        form(path, [select("season", "Season", [("", "All seasons"), *seasons], season),
                    field("team", "Team", team, listing="programs")], "Show"),
        program_list(con, sid),
    ]
    if team and program is None:
        content.append(f"<p>No team matches “{escape(team)}”.</p>")
    elif program is not None:
        name, pid = program["canonical_name"], program["program_id"]
        rows = con.execute(
            _TEAM_SEASONS
            + "AND ms.program_id=? AND "
            + ("ms.closed=1" if year is None else "ms.year=?")
            + " ORDER BY ms.year DESC",
            (sid, pid) if year is None else (sid, pid, year),
        ).fetchall()
        up, down = sum(r["up"] for r in rows), sum(r["down"] for r in rows)
        moral, losses = sum(r["moral_wins"] for r in rows), sum(r["losses"] for r in rows)
        scope = f"{labels[season]} {name}" if season else name
        note = (f"Moral record {up:,}–{down:,}. {moral:,} of {losses:,} losses raised its rating." if rows else "")
        if year is None:
            finished = "Finished seasons only. Choose a season to see the current one."
            content.append(f"<p>{finished}</p>")
        content.append(_panel("team", scope, _team_table(slug, f"{scope} moral record", rows, team=False), note))
        content.append(_game_panels(con, sport, year=year, program_id=pid))
    elif year is not None:
        rows = con.execute(_TEAM_SEASONS + f"AND ms.year=? ORDER BY {_BETTER}", (sid, year)).fetchall()
        content.append(_game_panels(con, sport, year=year, limit=10))
        content.append(_panel("teams", f"{labels[season]} moral standings",
                              _team_table(slug, f"{labels[season]} moral standings", rows, season=False, sortable=True),
                              "Teams whose moral record beats their real one come first. Select a heading to sort."))
    else:
        current = next(((y, label) for y, label in seasons if y == sport["current_season"]), None)
        if current:
            def leaders(order, test):
                return con.execute(_TEAM_SEASONS + f"AND ms.year=? AND {test} ORDER BY {order} LIMIT 10",
                                   (sid, current[0])).fetchall()
            label = escape(current[1])
            through = con.execute(
                "SELECT cp.label FROM checkpoints cp JOIN seasons s USING(season_id) "
                "WHERE s.sport_id=? AND s.year=? AND cp.code=s.latest_checkpoint", (sid, current[0])).fetchone()
            content.append(
                (f'<p class="edition">{label} · {escape(through[0])}</p>' if through else "")
                + '<div class="movers-grid">'
                + _panel("better-now", f"{current[1]}: better than their record",
                         _team_table(slug, "Better than their record this season", leaders(_BETTER, "ms.up>ms.wins"), counts=_ODD, season=False, rank=False))
                + _panel("worse-now", f"{current[1]}: worse than their record",
                         _team_table(slug, "Worse than their record this season", leaders(_WORSE, "ms.up<ms.wins"), counts=_ODD, season=False, rank=False))
                + "</div>"
                + _panel("solid-now", f"{current[1]}: most solid wins",
                         _team_table(slug, "Most solid wins this season", leaders(_SOLID, "ms.wins>ms.hollow_wins"), counts=_GOOD, season=False),
                         "The teams that keep winning and keep beating what CORS expected.")
                + f'<p><a href="{path}?season={current[0]}">All {label} teams and games</a></p>'
            )
        content.append(_game_panels(con, sport))

        def all_time(order):
            return con.execute(_TEAM_SEASONS + f"AND ms.closed=1 AND ms.games>=? ORDER BY {order} LIMIT ?",
                               (sid, MIN_GAMES[slug], SEASON_ROWS)).fetchall()
        content += [
            _panel("solid", "Seasons with the most solid wins", _team_table(slug, "Seasons with the most solid wins", all_time(_SOLID), counts=_GOOD),
                   "The best of both: a lot of wins, and few that lowered the rating. Equal totals go to the team with fewer "
                   "hollow wins. Longer modern schedules leave room for more."),
            _panel("better", "Seasons better than the record", _team_table(slug, "Seasons better than the record", all_time(_BETTER), counts=_ODD),
                   f"The most moral wins above real wins, among finished seasons of at least {MIN_GAMES[slug]} rated games."),
            _panel("worse", "Seasons worse than the record", _team_table(slug, "Seasons worse than the record", all_time(_WORSE), counts=_ODD),
                   "The other end. Heavy favorites land here by winning without covering what CORS expected."),
            _panel("champions", "Moral champions", _season_by_season(con, sport),
                   "The best moral record of each season, next to the team CORS ranked #1. "
                   "Equal records go to the bigger total rating gain."),
        ]
    content.append(
        '<section id="how"><h2>How it works</h2><p>CORS compares each result with what it expected from the two ratings '
        "and the site. Beat the expectation and the rating rises, even in a loss. That is nearly the same as covering the "
        "CORS spread. A few games differ because CORS rates a week’s games together: a team that wins big and then "
        "barely beats the same opponent can lose rating from the second win.</p>"
        "<p>Each change is the one that game made when it was rated. Early-season games move ratings more because CORS "
        "is less sure of each team.</p>"
        "<p>Games without a stored rating change are left out, so a moral record can have fewer games than the real one. "
        "Moral records are not official records.</p></section>"
    )
    other = "cbb" if slug == "cfb" else "cfb"
    related = [(f"/{slug}/games", "Impactful games"),
               *([("/cfb/rewrite-history", "Rewrite History")] if slug == "cfb" else []),
               (f"/{other}/moral-victories", "Basketball moral victories" if other == "cbb" else "Football moral victories")]
    share_bar = share_card_controls(
        f"{slug}-moral-card",
        filename=f"sportsrank-{slug}-moral-victories.png",
        canonical_url=PUBLIC_ORIGIN + path,
        eyebrow=f"{'College football' if slug == 'cfb' else 'Men’s basketball'} · Moral Victories",
        title="Moral records & solid wins",
        headline="Wins that hurt, losses that helped",
        subtitle="Compare every team’s real record with what moved its CORS rating.",
        rows=(),
    )
    return _layout(
        con, f"Moral Victories in {'college ' if slug == 'cfb' else 'men’s college '}{noun} | SportsRank", share_bar + "".join(content),
        sport_slug=slug, active="moral-victories", sortable=bool(year is not None and program is None),
        extra_head=(feature_card_head_html(con),),
        # The season and team filters are views of one page.
        canonical_path=path,
        description=(f"The {noun} losses that raised a team’s CORS rating, the wins that lowered it, "
                     "and every team’s moral record by season."),
        breadcrumbs=sport_crumbs(slug, (path, "Moral Victories")), related_nav=related,
    )
