"""How It Aged: wins measured by what the beaten team did afterwards."""

from __future__ import annotations

from html import escape
from urllib.parse import urlencode

from .archive_forms import (
    conferences, field, form, game_link, lookup_program, program_list, season_choices, select,
)
from .forecast_cards import recap_path
from .legacy import PUBLIC_ORIGIN
from .render import _conference_slug, _layout, sport_crumbs
from .render_moral import MIN_GAMES, _panel, _record, _table, _team
from .share_card import feature_card_head_html, share_card_controls

PAGE = "how-it-aged"
SEASON_ROWS, GAME_ROWS, NOW_ROWS = 15, 25, 10
# An average of one or two wins says little, so an all-time season needs this many as well as MIN_GAMES.
MIN_WINS = {"cfb": 5, "cbb": 10}
_BEST = "wins.average DESC,wins.counted DESC,p.canonical_name"
_WORST = "wins.average,wins.counted DESC,p.canonical_name"


def _signed(value: float) -> str:
    text = f"{value:+.2f}"
    return "0.00" if text in ("+0.00", "-0.00") else text.replace("-", "−")


def _trend(value: float) -> str:
    return " rise" if value >= 0.005 else " fall" if value <= -0.005 else ""


def has_aging(con) -> bool:
    """An older release has no aging table until its next export."""
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='game_aging'").fetchone() is not None


def _criteria(sport_id, *, year=None, program_id=None, conference=None, closed=None):
    criteria, args = ["sport_id=?"], [sport_id]
    for column, value in (("year", year), ("winner_id", program_id), ("winner_conf", conference), ("closed", closed)):
        if value is not None:
            criteria.append(f"{column}=?")
            args.append(value)
    return " AND ".join(criteria), args


def team_seasons(con, sport_id, *, order=_BEST, min_wins=1, min_games=0, limit=-1, **filters):
    """Average aging of each team season's counted wins, from the stored games."""
    where, args = _criteria(sport_id, **filters)
    gate = ("AND (SELECT games FROM moral_seasons ms WHERE ms.sport_id=s.sport_id AND ms.year=s.year "
            "AND ms.program_id=wins.winner_id)>=? " if min_games else "")
    return con.execute(
        "SELECT wins.*,s.label,s.is_final,m.record_text,m.rank,p.slug,p.canonical_name,p.mark_path FROM ("
        "SELECT sport_id,year,winner_id,COUNT(*) AS counted,AVG(aged) AS average,SUM(aged>0) AS rose,SUM(aged<0) AS fell "
        f"FROM game_aging WHERE {where} AND aged IS NOT NULL AND winner_id IS NOT NULL "
        "GROUP BY sport_id,winner_id,year HAVING COUNT(*)>=?) wins JOIN seasons s USING(sport_id,year) "
        "JOIN season_members m ON m.season_id=s.season_id AND m.program_id=wins.winner_id "
        f"JOIN programs p ON p.program_id=wins.winner_id WHERE 1 {gate}ORDER BY {order} LIMIT ?",
        (*args, min_wins, *([min_games] if min_games else []), limit),
    ).fetchall()


def aged_games(con, sport_id, *, rose: bool, limit=GAME_ROWS, **filters):
    """Wins over the teams that rose or fell the most afterwards."""
    where, args = _criteria(sport_id, **filters)
    test, order = ("aged>0", "aged DESC") if rose else ("aged<0", "aged")
    return con.execute(
        "SELECT g.*,ga.year,ga.closed,ga.pre_rank,ga.pre_rating,ga.close_rank,ga.close_rating,ga.aged,s.label FROM ("
        f"SELECT * FROM game_aging WHERE {where} AND {test} ORDER BY {order},game_id LIMIT ?) ga "
        f"JOIN games g USING(game_id) JOIN seasons s USING(season_id) ORDER BY ga.{order},g.game_id",
        (*args, limit),
    ).fetchall()


def aging_link(con, sport: str, slug: str, program_id: int, year: int) -> tuple[str, str] | None:
    if not has_aging(con):
        return None
    counted, average = con.execute(
        "SELECT COUNT(*),AVG(aged) FROM game_aging JOIN sports USING(sport_id) "
        "WHERE sports.slug=? AND winner_id=? AND year=? AND aged IS NOT NULL", (sport, program_id, year)).fetchone()
    if not counted:
        return None
    return f"/{sport}/{PAGE}?" + urlencode({"season": year, "team": slug}), f"How its wins aged {_signed(average)}"


def game_aging_line(con, game_id) -> str:
    """One sentence on the beaten team for a game recap, or nothing when it was not ranked."""
    if game_id is None or not has_aging(con):
        return ""
    r = con.execute(
        "SELECT ga.*,g.home_school,g.away_school,g.home_score>g.away_score AS home_won,s.slug,p.slug AS winner "
        "FROM game_aging ga JOIN games g USING(game_id) JOIN sports s ON s.sport_id=ga.sport_id "
        "LEFT JOIN programs p ON p.program_id=ga.winner_id WHERE ga.game_id=?", (game_id,)).fetchone()
    if r is None:
        return ""
    loser = escape(r["away_school"] if r["home_won"] else r["home_school"])
    later = "finished" if r["closed"] else "is now"
    text = (f'{loser} was #{r["pre_rank"]} ({_signed(r["pre_rating"])}) before this game and '
            f'{later} #{r["close_rank"]} ({_signed(r["close_rating"])}).')
    if r["aged"] is not None:
        change, verb = f'{abs(r["aged"]):.2f}', "rose" if r["aged"] > 0 else "fell"
        text += (" Apart from this loss, its CORS rating did not change." if change == "0.00"
                 else f" Apart from this loss, its CORS rating {verb} {change}.")
    href = f'/{r["slug"]}/{PAGE}?' + urlencode({"season": r["year"], **({"team": r["winner"]} if r["winner"] else {})})
    return (f'<p class="game-details aging-line"><strong>Then → now</strong> {text} '
            f'<a href="{escape(href)}">How it aged</a></p>')


def _team_table(sport, label, rows, *, season=True, team=True, sortable=False) -> str:
    if not rows:
        return "<p>No qualifying teams.</p>"
    heads = [*([("Season", False)] if season else []), *([("Team", False)] if team else []), ("Record", True),
             ("Average aging", True), ("Wins counted", True), ("Rose–fell", True), ("CORS rank", True)]
    body = []
    for r in rows:
        year = escape(r["label"]) + ("" if r["is_final"] else " so far")
        if not team:
            year = f'<a href="/{sport}/teams/{r["slug"]}/{r["year"]}">{year}</a>'
        body.append(
            "<tr>" + (f"<td>{year}</td>" if season else "") + (f'<th scope="row">{_team(sport, r)}</th>' if team else "")
            + f'<td class="num">{_record(r["record_text"])}</td>'
            f'<td class="num{_trend(r["average"])}" data-sort-value="{r["average"]:.4f}"><strong>{_signed(r["average"])}</strong></td>'
            f'<td class="num">{r["counted"]}</td>'
            f'<td class="num" data-sort-value="{(r["rose"] - r["fell"]) / r["counted"]:.4f}">{r["rose"]}–{r["fell"]}</td>'
            f'<td class="num">{r["rank"]}</td></tr>'
        )
    return _table(label, heads, body, sortable=sortable)


def _game_table(con, sport, label, rows, *, season=True, live=False) -> str:
    if not rows:
        return "<p>No qualifying games.</p>"
    body = []
    for g in rows:
        winner, loser = ("home", "away") if g["home_score"] > g["away_score"] else ("away", "home")
        href = recap_path(con, sport, g["year"], g) or game_link(sport, g["year"], g)
        body.append(
            "<tr>" + (f'<td>{escape(g["label"])}</td>' if season else "") + f'<th scope="row"><strong>{escape(g[f"{winner}_school"])}</strong> beat '
            f'{escape(g[f"{loser}_school"])}</th>'
            f'<td class="num"><a href="{escape(href)}">{g[f"{winner}_score"]}–{g[f"{loser}_score"]}</a></td>'
            f'<td class="num">#{g["pre_rank"]}</td><td class="num">#{g["close_rank"]}</td>'
            f'<td class="num{_trend(g["aged"])}">{_signed(g["aged"])}</td></tr>'
        )
    heads = [*([("Season", False)] if season else []), ("Game", False), ("Score", True), ("Rank then", True),
             ("Rank now" if live else "Rank at close", True), ("Aging", True)]
    return _table(label, heads, body)


def _game_panels(con, sport_row, *, live=False, limit=GAME_ROWS, **filters) -> str:
    sport, sid = sport_row["slug"], sport_row["sport_id"]
    so_far = " so far" if live else ""
    panels = (
        ("fools-gold", "Fool’s gold", False, "Wins over the teams that collapsed the most afterwards. Ranks are the beaten team’s."),
        ("better-than-we-knew", "Better than we knew", True, "Wins over the teams that rose the most afterwards. Ranks are the beaten team’s."),
    )
    return "".join(
        _panel(key, title + so_far, _game_table(
            con, sport, title, aged_games(con, sid, rose=rose, limit=limit, **filters),
            season=filters.get("year") is None, live=live), note)
        for key, title, rose, note in panels
    )


def _right_now(con, sport_row, year, label) -> str:
    """The active season's best and worst, among teams with at least half the leader's counted wins."""
    sport, sid, path = sport_row["slug"], sport_row["sport_id"], f'/{sport_row["slug"]}/{PAGE}'
    rows = team_seasons(con, sid, year=year)
    if not rows:
        return ""
    floor = (max(r["counted"] for r in rows) + 1) // 2
    rows = [r for r in rows if r["counted"] >= floor]
    best = [r for r in rows if r["average"] > 0][:NOW_ROWS]
    worst = sorted((r for r in rows if r["average"] < 0),
                   key=lambda r: (r["average"], -r["counted"], r["canonical_name"]))[:NOW_ROWS]
    through = con.execute(
        "SELECT cp.label FROM checkpoints cp JOIN seasons s USING(season_id) "
        "WHERE s.sport_id=? AND s.year=? AND cp.code=s.latest_checkpoint", (sid, year)).fetchone()
    return (
        f'<p class="edition">{escape(label)} so far{f" · {escape(through[0])}" if through else ""}. '
        f'Teams with at least {floor} counted {"win" if floor == 1 else "wins"}.</p><div class="movers-grid">'
        + _panel("best-now", f"{label} so far: wins that aged best",
                 _team_table(sport, "Wins that aged best this season so far", best, season=False))
        + _panel("worst-now", f"{label} so far: wins that aged worst",
                 _team_table(sport, "Wins that aged worst this season so far", worst, season=False))
        + f'</div><p><a href="{path}?season={year}">All {escape(label)} teams and games</a></p>'
    )


def _all_time_teams(con, sport_row, **filters) -> str:
    sport, sid = sport_row["slug"], sport_row["sport_id"]

    def seasons(order):
        return team_seasons(con, sid, order=order, min_wins=MIN_WINS[sport], min_games=MIN_GAMES[sport],
                            limit=SEASON_ROWS, closed=1, **filters)
    return (
        _panel("best", "Seasons whose wins aged best",
               _team_table(sport, "Seasons whose wins aged best", seasons(_BEST)),
               f"The highest average aging among finished seasons of at least {MIN_GAMES[sport]} rated games "
               f"and {MIN_WINS[sport]} counted wins.")
        + _panel("worst", "Seasons whose wins aged worst",
                 _team_table(sport, "Seasons whose wins aged worst", seasons(_WORST)),
                 "The other end, with the same minimums.")
    )


_METHOD = (
    '<section id="how"><h2>How it works</h2>'
    "<p>Each win is judged by the team it beat. <strong>Aging</strong> is how far that opponent’s CORS rating moved from "
    "its last ranking before the game to the end of the season, or to the latest ranking in the current season. "
    "Rose–fell counts the opponents that moved each way. The loss itself is taken out:</p>"
    "<p>Aging = closing rating − pregame rating − the change this game made to the loser’s rating</p>"
    "<p>The last step is an approximation. CORS stores the change each game made when it was rated, but later games build "
    "on that rating, so the loss’s lasting effect can be larger or smaller than the amount subtracted.</p>"
    "<p>{boundary} A late-season opponent has few games left, so those wins usually age close to zero.</p>"
    "<p>Ties, opponents CORS did not rank, and games without a stored rating change are left out. "
    "Aging does not change any CORS rating or ranking.</p></section>"
)
_BOUNDARY = {
    "cfb": "The pregame rating comes from the latest ranking before the game’s week, starting with the preseason. "
           "It never includes the game.",
    "cbb": "The pregame rating comes from the latest weekly ranking issued before tipoff, starting with the preseason. "
           "It never includes the game. Any other games the opponent played that week count as aging.",
}


def render_aging(con, slug: str, query: dict[str, str]) -> str | None:
    sport = con.execute("SELECT * FROM sports WHERE slug=?", (slug,)).fetchone()
    if sport is None:
        return None
    sid, path = sport["sport_id"], f"/{slug}/{PAGE}"
    seasons = season_choices(con, sid)
    labels = {str(year): label for year, label in seasons}
    confs = conferences(con, sid)
    season, team = query.get("season", ""), query.get("team", "").strip()
    conf = _conference_slug(query.get("conference", ""))
    season = season if season in labels else ""
    conf = conf if conf in confs else ""
    program = lookup_program(con, sid, team) if team else None
    year = int(season) if season else None
    live = year is not None and not con.execute(
        "SELECT is_final FROM seasons WHERE sport_id=? AND year=?", (sid, year)).fetchone()[0]

    noun = "football" if slug == "cfb" else "basketball"
    content = [
        "<h1>How It Aged</h1>",
        "<p>A win looks different once the season is over. <strong>Fool’s gold</strong> is a win over a team that "
        "collapsed afterwards. A win that was <strong>better than we knew</strong> came against a team that kept rising.</p>",
        form(path, [select("season", "Season", [("", "All seasons"), *seasons], season),
                    field("team", "Team", team, listing="programs"),
                    select("conference", "Conference", [("", "All conferences"), *confs.items()], conf)], "Show"),
        program_list(con, sid),
    ]
    filters = {"year": year, "conference": confs.get(conf)}
    sortable = False
    if not has_aging(con):
        content.append("<p>No aging results are available yet.</p>")
    elif team and program is None:
        content.append(f"<p>No team matches “{escape(team)}”.</p>")
    else:
        scope = " ".join(filter(None, (labels.get(season), confs.get(conf))))
        finished = "<p>Finished seasons only. Choose a season to see the current one.</p>"
        if program is not None:
            name, filters["program_id"] = program["canonical_name"], program["program_id"]
            rows = team_seasons(con, sid, order="s.year DESC", **filters)
            title = " ".join(filter(None, (labels.get(season), name))) + (" so far" if live else "")
            note = ""
            if rows:
                counted = sum(r["counted"] for r in rows)
                average = sum(r["counted"] * r["average"] for r in rows) / counted
                note = (f"{counted:,} counted {'win' if counted == 1 else 'wins'}, "
                        f"with an average aging of {_signed(average)}.")
            if conf:
                note += f" Seasons in the {escape(confs[conf])} only."
            content.append(_panel("team", title, _team_table(slug, f"How {name}’s wins aged", rows, team=False), note.strip()))
            content.append((finished if year is None else "")
                           + _game_panels(con, sport, live=live, closed=1 if year is None else None, **filters))
        elif year is not None:
            sortable = True
            title = f"{scope} teams" + (" so far" if live else "")
            content.append(_game_panels(con, sport, live=live, limit=10, **filters))
            content.append(_panel(
                "teams", title, _team_table(slug, title, team_seasons(con, sid, **filters), season=False, sortable=True),
                "Teams whose wins aged best come first. Select a heading to sort."))
        else:
            current = next(((y, label) for y, label in seasons if y == sport["current_season"]), None)
            is_live = current and not con.execute(
                "SELECT is_final FROM seasons WHERE sport_id=? AND year=?", (sid, current[0])).fetchone()[0]
            if is_live and not conf:
                content.append(_right_now(con, sport, *current))
            if conf:
                content.append(f"<p>Wins by {escape(scope)} teams.</p>{finished}")
            content.append(_game_panels(con, sport, closed=1, **filters))
            content.append(_all_time_teams(con, sport, **filters))
    content.append(_METHOD.format(boundary=_BOUNDARY[slug]))
    other = "cbb" if slug == "cfb" else "cfb"
    share_bar = share_card_controls(
        f"{slug}-aging-card",
        filename=f"sportsrank-{slug}-how-it-aged.png",
        canonical_url=PUBLIC_ORIGIN + path,
        eyebrow=f"{'College football' if slug == 'cfb' else 'Men’s basketball'} · How It Aged",
        title="Wins judged by hindsight",
        headline="Which wins aged like gold or fool’s gold",
        subtitle="Measures how each beaten team’s CORS rating moved after the game.",
        rows=(),
    )
    return _layout(
        con, f"How It Aged: {'college' if slug == 'cfb' else 'men’s college'} {noun} wins | SportsRank", share_bar + "".join(content),
        sport_slug=slug, active=PAGE, sortable=sortable,
        extra_head=(feature_card_head_html(con),),
        # The season, team and conference filters are views of one page.
        canonical_path=path,
        description=(f"The {noun} wins that looked better or worse by season’s end, judged by how each beaten team’s "
                     "CORS rating moved after the game."),
        breadcrumbs=sport_crumbs(slug, (path, "How It Aged")),
        related_nav=[(f"/{slug}/moral-victories", "Moral Victories"), (f"/{slug}/games", "Impactful games"),
                     (f"/{other}/{PAGE}", f"How {'basketball' if other == 'cbb' else 'football'} wins aged")],
    )
