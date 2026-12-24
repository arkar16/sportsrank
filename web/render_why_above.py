"""Two football ratings, their receipts, and the games behind the difference."""
from __future__ import annotations

from html import escape
import json
from urllib.parse import urlencode

from .archive_forms import form, select
from .attribution_index import has_attribution_tables, scoreline, why_above
from .legacy import PUBLIC_ORIGIN, checkpoint_url
from .render import _layout, sport_crumbs
from .render_moral import _panel, _table
from .render_old_money import _points

PATH = "/cfb/why-above"
PARTS = (("preseason", "Preseason"), ("one_team_games", "Games involving one team"),
         ("head_to_head", "Head-to-head"), ("neither_played", "Games involving neither"))
RECEIPT = (("own_preseason", "Own preseason"), ("opp_preseason", "Other preseason ratings"),
           ("own_games", "Own games"), ("non_played_games", "Games not played by this team"))


def feature_card(con, key, path, eyebrow, title, headline, rows):
    """Use the universal controls when installed. Older shells retain a permalink."""
    url = PUBLIC_ORIGIN + path
    try:
        from .share_card import feature_card_head_html, share_card_controls
    except ModuleNotFoundError as error:
        if error.name != "web.share_card":
            raise
        spec = dict(id=key, url=url, eyebrow=eyebrow, title=title, headline=headline, filename=key + ".png",
                    rows=[dict(label=k, value=v) for k, v in rows])
        return (f'<div class="share-card-bar" data-card-spec="{escape(json.dumps(spec))}">'
                f'<a data-share-link href="{escape(url)}">Link to this view</a></div>'), ()
    return share_card_controls(key, filename=key + ".png", canonical_url=url, eyebrow=eyebrow, title=title,
                               headline=headline, rows=rows), (feature_card_head_html(con),)


def _bar(data):
    """Diverging stacks share one scale. The table supplies the text alternative."""
    values = [data[key] for key, _ in PARTS]
    width = max(sum(max(v, 0) for v in values), sum(max(-v, 0) for v in values))
    scale = 297 / width if width else 0
    edges = {True: 300.0, False: 300.0}
    blocks = []
    for i, (key, label) in enumerate(PARTS, 1):
        v = data[key]
        start = edges[v > 0]
        end = start + scale * v
        edges[v > 0] = end
        if v:
            blocks.append(f'<rect class="series-{i}" x="{min(start, end):.3f}" y="6" '
                          f'width="{abs(end-start):.3f}" height="28" fill="currentColor" stroke="var(--paper)">'
                          f'<title>{label} {_points(v)}</title></rect>')
    left, right = escape(data["b"]["team"]), escape(data["a"]["team"])
    return (
        f'<p style="display:flex;justify-content:space-between;gap:1em"><span>← {left}</span><span>{right} →</span></p>'
        f'<svg viewBox="0 0 600 40" width="600" style="width:100%;height:auto" role="img" '
        f'aria-label="Contributions favoring {left} to the left and {right} to the right">'
        f'{"".join(blocks)}<path d="M300 1V39" stroke="var(--ink)" stroke-width="2"/></svg>'
    )


def _ledger(data, parts, total, label):
    rows = []
    for i, (key, name) in enumerate(parts, 1):
        mark = f'<span class="series-{i}" aria-hidden="true">■</span> ' if total == "gap" else ""
        rows.append(f'<tr><th scope="row">{mark}{name}</th>'
                    f'<td class="num" title="{data[key]:+.9f}">{_points(data[key])}</td></tr>')
    rows.append(f'<tr><th scope="row"><strong>{label}</strong></th>'
                f'<td class="num" title="{data[total]:+.9f}"><strong>{_points(data[total])}</strong></td></tr>')
    return _table(label, [("Source", False), ("CORS points", True)], rows)


def _games(label, arguments):
    rows = [
        f'<tr><th scope="row">{escape(scoreline(game))}</th><td class="num">{game.week}</td>'
        f'<td class="num {"rise" if v > 0 else "fall"}">{_points(v)}</td></tr>' for game, v in arguments
    ]
    return (_table(label, [("Result", False), ("Week", True), ("Points", True)], rows)
            if rows else "<p>No contributing games.</p>")


def _receipt(r, year, key):
    team = r["team"]
    path = "/cfb/couch-wins?" + urlencode({"season": year, "team": r["slug"]})
    return _panel(f"receipt-{key}", team, _ledger(r, RECEIPT, "rating", "CORS rating")
                  + "<h3>Biggest indirect contributions</h3>" + _games(team, r["top_indirect"])
                  + f'<p><a href="{escape(path)}">See {escape(team)}’s Couch Wins</a></p>')


def _comparison(con, season, a, b):
    year = season["year"]
    data = why_above(con, year, a["program_id"], b["program_id"])
    if not data:
        return "<p>No breakdown is available for this pair.</p>", ()
    first, second = data["a"]["team"], data["b"]["team"]
    title = f"{first} vs. {second}"
    view = PATH + "?" + urlencode({"season": year, "a": a["slug"], "b": b["slug"]})
    edition = f'{season["label"]} · {season["checkpoint"]}'
    card, head = feature_card(con, "why-above", view, edition, title, f'{_points(data["gap"])} CORS points',
                              [(label, _points(data[key])) for key, label in PARTS])
    left, right = escape(first), escape(second)
    board = escape(checkpoint_url("cfb", year, season["latest_checkpoint"]))
    return (
        f'<p class="edition"><a href="{board}">{escape(edition)}</a></p>'
        f'<h2>#{a["rank"]} {left} vs. #{b["rank"]} {right}</h2>'
        f'<p><strong>{_points(data["gap"])} points</strong> · {left} minus {right}. '
        f'Positive numbers favor {left}. Negative numbers favor {right}.</p>{card}'
        '<div class="movers-grid"><section class="movers-panel"><h3>Where the gap comes from</h3>'
        + _bar(data)
        + '<p>Each result gets the weight CORS gave it, including adjustments for home field and capped FCS margins. '
          'Totals use unrounded ratings. Displayed points may differ by a hundredth.</p></section>'
        + _ledger(data, PARTS, "gap", "Total gap") + "</div>"
        '<p>These are accounting contributions. Flipping a result can change the weights of later games. '
        '<a href="/cfb/rewrite-history">Try a different score in Rewrite History</a>.</p>'
        '<div class="movers-grid">'
        + _panel("for-a", f"The case for {first}", _games(first, data["for_a"]))
        + _panel("for-b", f"The case for {second}", _games(second, data["for_b"]))
        + '</div><section id="receipts"><h2>Rating’s Receipt</h2>'
          '<p>Preseason points include earlier seasons and shared ratings for lower divisions. '
          'Games elsewhere count when they change what CORS learns about your schedule.</p>'
          '<div class="movers-grid">'
        + _receipt(data["a"], year, "a") + _receipt(data["b"], year, "b") + "</div></section>"
    ), head


def render_why_above(con, sport_slug, query):
    if sport_slug != "cfb":
        return None
    sport = con.execute("SELECT sport_id,current_season FROM sports WHERE slug='cfb'").fetchone()
    if not sport:
        return None
    seasons = con.execute(
        "SELECT s.*,c.label AS checkpoint,c.checkpoint_id FROM seasons s JOIN attribution_seasons USING(season_id) "
        "JOIN checkpoints c ON c.season_id=s.season_id AND c.code=s.latest_checkpoint "
        "WHERE s.sport_id=? ORDER BY s.year DESC", (sport[0],)).fetchall() if has_attribution_tables(con) else []
    body, head = ["<h1>Why Are They Above Us?</h1>"], ()
    if not seasons:
        body.append("<p>No football rating receipts are available in this edition.</p>")
    else:
        year = query.get("season", str(sport[1]))
        season = next((s for s in seasons if str(s["year"]) == year), seasons[0])
        teams = con.execute(
            "SELECT p.program_id,p.canonical_name,p.slug,r.rank FROM rankings r JOIN programs p USING(program_id) "
            "WHERE r.checkpoint_id=? ORDER BY r.rank", (season["checkpoint_id"],)).fetchall()

        def pick(key):
            value = query.get(key, "").strip().casefold()
            return next((t for t in teams if value in (t["slug"], t["canonical_name"].casefold())), None)

        a = pick("a") or (teams[0] if teams else None)
        b = pick("b")
        duplicate = b is not None and a == b
        if b is None or duplicate:
            b = next((t for t in teams if t != a), None)
        options = sorted([(t["slug"], t["canonical_name"]) for t in teams], key=lambda item: item[1].casefold())
        body.append(form(PATH, [
            select("season", "Season", [(s["year"], s["label"]) for s in seasons], season["year"]),
            select("a", "Team A", options, a["slug"] if a else ""),
            select("b", "Team B", options, b["slug"] if b else ""),
        ], "Compare"))
        if b:
            if duplicate:
                body.append("<p>Both selections were the same. Team B is now the highest-ranked other team.</p>")
            comparison, head = _comparison(con, season, a, b)
            body.append(comparison)
        else:
            body.append("<p>Choose a season with at least two ranked teams.</p>")
    return _layout(
        con, "Why Are They Above Us? | College football CORS | SportsRank", "".join(body),
        sport_slug=sport_slug, active="why-above", canonical_path=PATH, extra_head=head,
        description="Compare two college football ratings and see which preseason points and games explain the gap.",
        breadcrumbs=sport_crumbs("cfb", (PATH, "Why Are They Above Us?")),
        related_nav=[("/cfb/couch-wins", "Couch Wins"), ("/cfb/old-money", "Old Money")],
    )
