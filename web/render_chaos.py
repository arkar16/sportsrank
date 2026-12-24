"""Chaos Index: the weeks and seasons whose results strayed furthest from the pregame CORS win chances."""

from __future__ import annotations

from html import escape
from math import ceil, floor, log2
from urllib.parse import urlencode

from .archive_forms import era_bounds, form, game_link, select
from .chaos_index import FAVORITE_RANK_SQL, RANKED_THROUGH, chaos_score, has_chaos
from .forecast_cards import recap_path
from .legacy import PUBLIC_ORIGIN
from .render import _layout, plural, sport_crumbs
from .render_moral import _panel, _table
from .share_card import feature_card_head_html, share_card_controls

SCOPE_NAMES = {"all": "All games", "ranked": "Ranked favorites"}
# One upset can swing a week of a few games, so the all-time lists need a real slate behind them.
MIN_GAMES = {"all": 20, "ranked": 10}
MIN_SEASON_GAMES = {"all": 100, "ranked": 50}
WEEK_ROWS, SEASON_ROWS, UPSET_ROWS = 25, 15, 25
# A percentage of all weeks means little until there are this many.
_MIN_COMPARED = 100
_NOUNS = {"cfb": "football", "cbb": "basketball"}


def _score(value: float | None) -> str:
    if value is None:
        return "—"
    return "0.00" if round(value, 2) == 0 else f"{value:+.2f}".replace("-", "−")


def _chance(value: float) -> str:
    return "&gt;99.9%" if value > 0.9995 else f"{value:.1%}"


def _href(sport: str, year: int, week: int | None = None, *, scope: str = "all", era: str = "") -> str:
    query = {"season": year}
    if week is not None:
        query["week"] = week
    if scope != "all":
        query["scope"] = scope
    if era:
        query["era"] = era
    return f"/{sport}/chaos?{urlencode(query)}" + ("#week" if week is not None else "#season")


def _in_progress(con, season_id: int, week: int) -> bool:
    """Whether the newest scored week of an open season still has games to play."""
    return con.execute(
        "SELECT 1 FROM seasons s WHERE s.season_id=? AND s.is_final=0 "
        "AND ?=(SELECT MAX(week) FROM chaos_weeks cw WHERE cw.sport_id=s.sport_id AND cw.year=s.year) "
        "AND EXISTS(SELECT 1 FROM games g WHERE g.season_id=s.season_id AND g.week=? AND g.status!='cancelled' "
        "AND (g.home_score IS NULL OR g.away_score IS NULL))",
        (season_id, week, week),
    ).fetchone() is not None


def _standing(con, sport_id: int, sport: str, scope: str, score: float) -> str:
    """Where a score falls among finished seasons' full weeks, or '' when there are too few to compare."""
    total, below, above = con.execute(
        "SELECT COUNT(*),SUM(score<?),SUM(score>?) FROM chaos_weeks "
        "WHERE sport_id=? AND scope=? AND closed=1 AND games>=? AND score IS NOT NULL",
        (score, score, sport_id, scope, MIN_GAMES[scope]),
    ).fetchone()
    if total < _MIN_COMPARED:
        return ""
    # Rounding down keeps the wildest week from claiming to beat 100% of them.
    word, count = ("wilder", below) if below >= above else ("calmer", above)
    return f"{word} than {100 * count // total}% of {_NOUNS[sport]} weeks"


def week_chaos_badge(con, sport: str, year: int, week: int, *, hide_results: bool = False) -> str | None:
    """One line on a week's Chaos Index, or None when this release has no score for it.

    hide_results drops the upset count and skips small weeks, where the score alone would give a result away.
    """
    if not has_chaos(con):
        return None
    row = con.execute(
        "SELECT cw.sport_id,cw.games,cw.upsets,cw.score,s.season_id FROM chaos_weeks cw "
        "JOIN sports sp USING(sport_id) JOIN seasons s USING(sport_id,year) "
        "WHERE sp.slug=? AND cw.year=? AND cw.week=? AND cw.scope='all'",
        (sport, year, week),
    ).fetchone()
    if row is None:
        return None
    sport_id, games, upsets, score, season_id = row
    full = games >= MIN_GAMES["all"]
    if score is None or (hide_results and not full):
        return None
    so_far = " so far" if _in_progress(con, season_id, week) else ""
    href = escape(_href(sport, year, week))
    label = f"Week {week} Chaos Index {_score(score)}{so_far}"
    parts = [label if hide_results else f'<a href="{href}">{label}</a>']
    if not hide_results:
        parts.append(f'{plural(upsets, "upset")} in {plural(games, "game")}')
    if full and (standing := _standing(con, sport_id, sport, "all", score)):
        parts.append(standing)
    if hide_results:
        parts.append(f'<a href="{href}">See the upsets</a> (shows results)')
    return f'<p class="watch-window">{" · ".join(parts)}</p>'


def _upsets(con, sport_id: int, year: int, week: int, scope: str, limit: int = -1):
    """Favorites that lost, the surest first. Only a pregame top-25 rank is shown or counted."""
    ranked = "WHERE favorite_rank IS NOT NULL" if scope == "ranked" else ""
    return con.execute(
        f"SELECT * FROM (SELECT g.*,s.year,f.pred_win_prob,f.home_favored,"
        f"(SELECT rank FROM (SELECT {FAVORITE_RANK_SQL} AS rank) WHERE rank<={RANKED_THROUGH}) AS favorite_rank "
        "FROM seasons s JOIN sports sp USING(sport_id) JOIN games g USING(season_id) JOIN eval_game_facts f USING(game_id) "
        "WHERE s.sport_id=? AND s.year=? AND g.week=? AND f.fav_won=0 AND f.home_favored IS NOT NULL) "
        f"{ranked} ORDER BY pred_win_prob DESC,game_id LIMIT ?",
        (sport_id, year, week, limit),
    ).fetchall()


def _upset_text(game) -> str:
    winner, loser = ("away", "home") if game["home_favored"] else ("home", "away")
    rank = f'#{game["favorite_rank"]} ' if game["favorite_rank"] is not None else ""
    return f'<strong>{escape(game[f"{winner}_school"])}</strong> beat {rank}{escape(game[f"{loser}_school"])}'


def _upset_table(con, sport: str, label: str, rows) -> str:
    body = []
    for g in rows:
        href = recap_path(con, sport, g["year"], g) or game_link(sport, g["year"], g)
        high, low = max(g["home_score"], g["away_score"]), min(g["home_score"], g["away_score"])
        site = "neutral site" if g["neutral_site"] else f'at {g["home_school"]}'
        chance = g["pred_win_prob"]
        surprise = f"{-log2(1 - chance):.1f}" if chance < 1 else "—"
        body.append(
            f'<tr><th scope="row">{_upset_text(g)}</th><td class="num"><a href="{escape(href)}">{high}–{low}</a></td>'
            f'<td class="num"><strong>{_chance(chance)}</strong></td><td class="num">{surprise}</td>'
            f"<td>{escape(site)}</td></tr>"
        )
    heads = [("Upset", False), ("Score", True), ("Loser’s CORS win chance", True), ("Surprise", True), ("Site", False)]
    return _table(label, heads, body)


def _strip(sport: str, label: str, rows, selected: int | None, *, scope: str, era: str) -> str:
    """One bar a week: up when results were wilder than expected, down when they were calmer."""
    scored = [r for r in rows if r["score"] is not None]
    if not scored:
        return ""
    left, right, top, bottom = 40, 664, 30, 182
    # The extra room keeps a bar's value label off the outer grid lines.
    low = min(-2, floor(min(r["score"] for r in scored) - .8))
    high = max(2, ceil(max(r["score"] for r in scored) + .8))
    first, last = rows[0]["week"], rows[-1]["week"]
    slot = (right - left) / (last - first + 1)
    width = min(24, slot - 4)

    def y(value):
        return bottom - (bottom - top) * (value - low) / (high - low)

    wildest = max(scored, key=lambda r: r["score"])["week"]
    grid = [
        f'<path class="chart-grid" d="M{left} {y(v):.1f} H{right}"/>'
        f'<text x="{left - 6}" y="{y(v) + 5:.1f}" text-anchor="end">{f"{v:+d}".replace("-", "−") if v else 0}</text>'
        for v in sorted({low, 0, high})
    ]
    weeks = []
    for week in range(first, last + 1):
        weight = ' font-weight="700"' if week == selected else ""
        weeks.append(f'<text x="{left + slot * (week - first + .5):.1f}" y="{bottom + 20}" text-anchor="middle"{weight}>{week}</text>')
    bars, values = [], []
    small = False
    for r in scored:
        week, score = r["week"], r["score"]
        x = left + slot * (week - first + .5)
        y0, y1 = sorted((y(0), y(score)))
        thin = r["games"] < MIN_GAMES[scope]
        small = small or thin
        name = f'Week {week}: {_score(score)}, {plural(r["upsets"], "upset")} in {plural(r["games"], "game")}'
        current = ' aria-current="true"' if week == selected else ""
        paint = 'fill="none" stroke="currentColor" stroke-width="1.5"' if thin else 'fill="currentColor"'
        bars.append(
            f'<a class="series-{2 if score > 0 else 3}" href="{escape(_href(sport, r["year"], week, scope=scope, era=era))}" '
            f'aria-label="{name}"{current}><title>{name}</title>'
            f'<rect x="{x - slot / 2:.1f}" y="{top}" width="{slot:.1f}" height="{bottom - top}" fill="transparent"/>'
            f'<rect x="{x - width / 2:.1f}" y="{y0:.1f}" width="{width:.1f}" height="{max(1, y1 - y0):.1f}" {paint}/></a>'
        )
        if week in (wildest, selected):
            values.append(f'<text x="{x:.1f}" y="{y0 - 5 if score > 0 else y1 + 15:.1f}" text-anchor="middle">{_score(score)}</text>')
    key = "Up is wilder than CORS expected, down is calmer."
    if small:
        key += f" Outlined weeks have fewer than {MIN_GAMES[scope]} games."
    return (
        '<figure class="rank-trend"><svg width="680" viewBox="0 0 680 222" style="max-width:100%;height:auto" role="group" '
        f'aria-label="{escape(label)} Chaos Index by week"><desc>One bar a week. The table below has the numbers.</desc>'
        f'<g aria-hidden="true">{"".join(grid)}</g>{"".join(bars)}'
        f'<g aria-hidden="true"><path d="M{left} {y(0):.1f} H{right}" stroke="currentColor" fill="none"/>'
        f'{"".join(weeks)}{"".join(values)}<text x="{left}" y="16">Chaos Index</text>'
        f'<text x="{(left + right) / 2:.0f}" y="220" text-anchor="middle">Week</text></g></svg></figure>'
        f'<p class="watch-window">{key}</p>'
    )


def _season_table(sport: str, label: str, rows, *, scope: str, era: str) -> str:
    body = [
        f'<tr><th scope="row"><a href="{escape(_href(sport, r["year"], r["week"], scope=scope, era=era))}">Week {r["week"]}</a></th>'
        f'<td class="num">{r["games"]:,}</td><td class="num">{r["upsets"]:,}</td>'
        f'<td class="num"><strong>{_score(r["score"])}</strong></td></tr>'
        for r in rows
    ]
    heads = [("Week", False), ("Games", True), ("Upsets", True), ("Chaos Index", True)]
    return _table(f"{label} Chaos Index by week", heads, body)


def _wildest(rows, scope: str):
    full = [r for r in rows if r["score"] is not None and r["games"] >= MIN_GAMES[scope]]
    return max(full, key=lambda r: r["score"], default=None)


def _season_panels(con, sport_row, label: str, year: int, requested: str | None, *, scope: str, era: str) -> str:
    """The bar strip for one season, then one week's upsets when the reader asked for a season or a week."""
    sport, sid = sport_row["slug"], sport_row["sport_id"]
    rows = con.execute("SELECT * FROM chaos_weeks WHERE sport_id=? AND year=? AND scope=? ORDER BY week",
                       (sid, year, scope)).fetchall()
    if not rows:
        return _panel("season", f"{label} week by week", "<p>No ranked favorites had a scored game this season.</p>")
    picked = None
    if requested is not None:
        picked = next((r for r in rows if str(r["week"]) == requested), None) or _wildest(rows, scope) or rows[-1]
    games, upsets = sum(r["games"] for r in rows), sum(r["upsets"] for r in rows)
    score = chaos_score(*(sum(r[key] for r in rows) for key in ("surprise", "expected", "variance")))
    so_far = "" if rows[0]["closed"] else " so far"
    content = _strip(sport, label, rows, picked["week"] if picked else None, scope=scope, era=era) + (
        f'<details class="bowl-dropdown"><summary>{escape(label)} by the numbers</summary>'
        f"{_season_table(sport, label, rows, scope=scope, era=era)}</details>"
    )
    note = (f'{plural(upsets, "upset")} in {plural(games, "game")}{so_far}, for a season Chaos Index of '
            f"<strong>{_score(score)}</strong>. Choose a bar to see that week’s upsets.")
    panels = _panel("season", f"{label} week by week", content, note)
    if picked is None:
        return panels

    week = picked["week"]
    season_id = con.execute("SELECT season_id FROM seasons WHERE sport_id=? AND year=?", (sid, year)).fetchone()[0]
    found = _upsets(con, sid, year, week, scope)
    title = f"{label} week {week}"
    favorites = "ranked favorites" if scope == "ranked" else "favorites"
    details = [f'Chaos Index <strong>{_score(picked["score"])}</strong>'
               + (" so far" if _in_progress(con, season_id, week) else ""),
               f'{picked["upsets"]:,} of {picked["games"]:,} {favorites} lost']
    if picked["score"] is not None and picked["games"] >= MIN_GAMES[scope] \
            and (standing := _standing(con, sid, sport, scope, picked["score"])):
        details.append(standing)
    details.append(f'<a href="/{sport}/{year}/w{week}/results">All week {week} scores</a>')
    if found:
        listing = _upset_table(con, sport, f"{title} upsets", found[:UPSET_ROWS])
        if rest := found[UPSET_ROWS:]:
            listing += (f'<details class="bowl-dropdown"><summary>{len(rest):,} more upsets</summary>'
                        f'{_upset_table(con, sport, f"More {title} upsets", rest)}</details>')
    else:
        listing = "<p>Every favorite won.</p>"
    return panels + _panel("week", f"{title} upsets", listing, " · ".join(details))


def _wildest_weeks(con, sport_row, years, *, scope: str, era: str) -> str:
    sport, sid = sport_row["slug"], sport_row["sport_id"]
    # The unary plus leaves the year range out of index choice, so chaos_score supplies the order.
    rows = con.execute(
        "SELECT w.*,s.label FROM (SELECT sport_id,year,week,games,upsets,score FROM chaos_weeks WHERE sport_id=? AND scope=? "
        "AND closed=1 AND score IS NOT NULL AND games>=? AND +year BETWEEN ? AND ? ORDER BY score DESC,year,week LIMIT ?) w "
        "JOIN seasons s USING(sport_id,year) ORDER BY w.score DESC,w.year,w.week",
        (sid, scope, MIN_GAMES[scope], *years, WEEK_ROWS),
    ).fetchall()
    if not rows:
        return "<p>No qualifying weeks.</p>"
    body = []
    for place, r in enumerate(rows, 1):
        top = _upsets(con, sid, r["year"], r["week"], scope, 1)
        biggest = f'{_upset_text(top[0])} ({_chance(top[0]["pred_win_prob"])})' if top else "—"
        body.append(
            f'<tr><td class="num">{place}</td><th scope="row">'
            f'<a href="{escape(_href(sport, r["year"], r["week"], scope=scope, era=era))}">{escape(r["label"])} week {r["week"]}</a></th>'
            f'<td class="num">{r["games"]:,}</td><td class="num">{r["upsets"]:,}</td>'
            f'<td class="num"><strong>{_score(r["score"])}</strong></td><td>{biggest}</td></tr>'
        )
    heads = [("Rank", True), ("Week", False), ("Games", True), ("Upsets", True), ("Chaos Index", True),
             ("Biggest upset (loser’s win chance)", False)]
    return _table("Wildest weeks", heads, body)


def _wildest_seasons(con, sport_row, years, *, scope: str, era: str) -> str:
    sport, sid = sport_row["slug"], sport_row["sport_id"]
    seasons = [
        (chaos_score(r["surprise"], r["expected"], r["variance"]), r) for r in con.execute(
            "SELECT year,s.label,SUM(games) AS games,SUM(upsets) AS upsets,SUM(surprise) AS surprise,"
            "SUM(expected) AS expected,SUM(variance) AS variance FROM chaos_weeks JOIN seasons s USING(sport_id,year) "
            "WHERE sport_id=? AND scope=? AND closed=1 AND year BETWEEN ? AND ? GROUP BY year HAVING SUM(games)>=?",
            (sid, scope, *years, MIN_SEASON_GAMES[scope]),
        )
    ]
    seasons = sorted((s for s in seasons if s[0] is not None), key=lambda s: (-s[0], s[1]["year"]))[:SEASON_ROWS]
    if not seasons:
        return "<p>No qualifying seasons.</p>"
    body = []
    for place, (score, r) in enumerate(seasons, 1):
        top = _wildest(con.execute("SELECT * FROM chaos_weeks WHERE sport_id=? AND year=? AND scope=? ORDER BY week",
                                   (sid, r["year"], scope)).fetchall(), scope)
        wildest = (f'<a href="{escape(_href(sport, r["year"], top["week"], scope=scope, era=era))}">Week {top["week"]}</a> '
                   f'({_score(top["score"])})') if top else "—"
        body.append(
            f'<tr><td class="num">{place}</td><th scope="row">'
            f'<a href="{escape(_href(sport, r["year"], scope=scope, era=era))}">{escape(r["label"])}</a></th>'
            f'<td class="num">{r["games"]:,}</td><td class="num">{r["upsets"]:,}</td>'
            f'<td class="num"><strong>{_score(score)}</strong></td><td>{wildest}</td></tr>'
        )
    heads = [("Rank", True), ("Season", False), ("Games", True), ("Upsets", True), ("Chaos Index", True), ("Wildest week", False)]
    return _table("Wildest seasons", heads, body)


def _method(sport: str) -> str:
    rank_rule = (
        "The rank comes from the newest weekly ranking issued on or before the game’s week whose cutoff came before tipoff, "
        "so the game’s result cannot change it."
        if sport == "cbb"
        else "The rank comes from the newest ranking numbered below the game’s week, so that week’s results cannot change it."
    )
    return (
        '<section id="how"><h2>How it works</h2>'
        "<p>Every game starts with a CORS win chance for each team. The less likely the winner, the bigger the surprise: "
        "a 50% winner is worth 1, a 25% winner 2 and a 1% winner 6.6. The Chaos Index adds up a week’s surprise, subtracts "
        "the total those win chances led CORS to expect, and divides by the usual spread around that total. "
        "Zero is a normal week. About nine full weeks in ten land between −2 and +2.</p>"
        "<p><strong>What it does not say.</strong> The score measures how unusual the results were next to the pregame "
        "expectations. It is not a hidden trait of the teams, such as luck or nerve, and it does not predict the next week. "
        "A high score can also mean CORS was too sure of its favorites.</p>"
        f"<p><strong>Ranked favorites</strong> counts only games whose favorite was in the CORS top {RANKED_THROUGH} beforehand. "
        f"{rank_rule}</p>"
        "<p>Pick’ems, ties and games without a pregame CORS spread are left out. The all-time lists use finished seasons and need "
        f'at least {MIN_GAMES["all"]} games in a week or {MIN_SEASON_GAMES["all"]} in a season, or {MIN_GAMES["ranked"]} and '
        f'{MIN_SEASON_GAMES["ranked"]} for ranked favorites.</p></section>'
    )


def render_chaos(con, slug: str, query: dict[str, str]) -> str | None:
    sport = con.execute("SELECT * FROM sports WHERE slug=?", (slug,)).fetchone()
    if sport is None:
        return None
    path, noun = f"/{slug}/chaos", _NOUNS[slug]
    seasons = con.execute(
        "SELECT year,label FROM seasons s WHERE sport_id=? AND EXISTS(SELECT 1 FROM chaos_weeks cw "
        "WHERE cw.sport_id=s.sport_id AND cw.year=s.year) ORDER BY year DESC", (sport["sport_id"],)
    ).fetchall() if has_chaos(con) else []
    content = [
        "<h1>Chaos Index</h1>",
        "<p>How wild was the week? The <strong>Chaos Index</strong> compares each week’s results with the CORS win chances "
        "from before the games. Zero is a normal week, a positive score is a wilder one, and a negative score means the "
        'favorites mostly held. It measures how unusual the results were, not anything hidden about the teams. '
        '<a href="#how">How it works</a></p>',
    ]
    if seasons:
        labels = {str(r["year"]): r["label"] for r in seasons}
        scope = "ranked" if query.get("scope") == "ranked" else "all"
        season = query.get("season", "") if query.get("season", "") in labels else ""
        era = query.get("era", "").strip().replace("–", "-")
        years = era_bounds(era)
        if years is None or years[0] > years[1]:
            era, years = "", (0, 9999)
        decades = [f"{d}s" for d in range(seasons[0]["year"] // 10 * 10, seasons[-1]["year"] // 10 * 10 - 1, -10)]
        eras = [("", "All eras"), *((d, d) for d in decades)]
        if era and era not in decades:
            eras.append((era, era.replace("-", "–")))
        content.append(form(path, [
            select("season", "Season", [("", "Latest season"), *labels.items()], season),
            select("scope", "Games", SCOPE_NAMES.items(), scope),
            select("era", "Era for the all-time lists", eras, era),
        ], "Show"))
        year = int(season or seasons[0]["year"])
        requested = query.get("week", "") if season or query.get("week") else None
        view = {"scope": scope, "era": era}
        when = f", {era.replace('-', '–')}" if era else ""
        favorites = " for ranked favorites" if scope == "ranked" else ""
        lead = "Wildest" if era else "All-time wildest"
        content += [
            _season_panels(con, sport, labels[str(year)], year, requested, **view),
            _panel("weeks", f"{lead} weeks{favorites}{when}", _wildest_weeks(con, sport, years, **view),
                   "Finished seasons only. Choose a week to see its upsets."),
            _panel("seasons", f"{lead} seasons{favorites}{when}", _wildest_seasons(con, sport, years, **view),
                   "Every week of the season added together, then scored the same way."),
        ]
    else:
        content.append("<p>No weeks have been scored yet.</p>")
    content.append(_method(slug))
    other = "cbb" if slug == "cfb" else "cfb"
    share_bar = share_card_controls(
        f"{slug}-chaos-card",
        filename=f"sportsrank-{slug}-chaos-index.png",
        canonical_url=PUBLIC_ORIGIN + path,
        eyebrow=f"{'College football' if slug == 'cfb' else 'Men’s basketball'} · Chaos Index",
        title="Wildest weeks & seasons",
        headline="How badly upsets broke pregame odds",
        subtitle="Scores every week and season against pregame CORS win chances.",
        rows=(),
    )
    return _layout(
        con, f"Chaos Index: the wildest {'college ' if slug == 'cfb' else 'men’s college '}{noun} weeks | SportsRank",
        share_bar + "".join(content), sport_slug=slug, active="chaos",
        extra_head=(feature_card_head_html(con),),
        # The season, week, scope and era choices are views of one page.
        canonical_path=path,
        description=(f"The wildest weeks and seasons in {'college' if slug == 'cfb' else 'men’s college'} {noun}, scored by how far "
                     "results strayed from the pregame CORS win chances."),
        breadcrumbs=sport_crumbs(slug, (path, "Chaos Index")),
        related_nav=[(f"/{slug}/games", "Impactful games"), (f"/{slug}/moral-victories", "Moral Victories"),
                     (f"/{other}/chaos", f"{_NOUNS[other].capitalize()} Chaos Index")],
    )
