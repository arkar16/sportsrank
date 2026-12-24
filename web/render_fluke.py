"""Fluke or For Real pages, and the share-card bar this group of pages uses."""

from __future__ import annotations

from html import escape
import json
import re

from .archive_forms import field, form, lookup_program, program_list, season_choices, select
from .fluke_index import (
    BIG_GAP, BIG_LUCK, CLOSE_MARGIN, MIN_HISTORY, VERDICTS, Board, Team, carryover, explain, fluke_href, season_board, signed,
)
from .legacy import PUBLIC_ORIGIN
from .render import _layout, _team_label, sport_crumbs
from .render_moral import _panel, _table

ROWS = 10
_NOUNS = {"cfb": "college football", "cbb": "men’s college basketball"}
_STYLE = """<style>
.fluke-plot { width: min(100%, 48rem); overflow-x: auto; }
.fluke-plot svg { width: 100%; min-width: 34rem; height: auto; }
.fluke-plot text { font-size: 13px; }
.fluke-plot .quadrant { font: 700 18px var(--headline); fill: var(--muted); }
.fluke-plot circle { fill: currentColor; stroke: var(--paper); stroke-width: 1; }
.fluke-plot .plain { color: var(--scroll-thumb); }
.fluke-plot .picked circle { stroke: var(--ink); stroke-width: 2.5; }
.fluke-plot .name { paint-order: stroke; stroke: var(--paper); stroke-width: 3px; }
</style>"""


def share_card(con, key: str, path: str, *, eyebrow: str, title: str, headline: str, subtitle: str = "", rows=()):
    """(bar, head) for one receipt card. Shells without web.share_card still get the spec and a plain link."""
    url = PUBLIC_ORIGIN + path
    try:
        from .share_card import feature_card_head_html, share_card_controls
    except ModuleNotFoundError as error:
        if error.name != f"{__package__}.share_card":
            raise
        spec = {"id": key, "filename": f"{key}.png", "url": url, "eyebrow": eyebrow, "title": title, "headline": headline,
                "subtitle": subtitle, "rows": [dict(zip(("label", "value", "tone"), row)) for row in rows],
                "footer": "sportsrank.top", "markPath": ""}
        return (f'<div class="share-card-bar" id="{escape(key)}" data-card-spec="{escape(json.dumps(spec, ensure_ascii=False))}">'
                f'<a data-share-link href="{escape(url)}">Link to this view</a></div>'), ()
    return share_card_controls(key, filename=f"{key}.png", canonical_url=url, eyebrow=eyebrow, title=title, headline=headline,
                               subtitle=subtitle, rows=rows), (feature_card_head_html(con),)


def _record(text: str) -> str:
    return re.sub(r"(?<=\d)-(?=\d)", "–", text)


def _ticks(low: float, high: float) -> list[int]:
    return list(range(int(-(-low // 10)) * 10, int(high) + 1, 10))


def quadrant_chart(board: Board, picked: Team | None = None) -> str:
    """Program baseline across, this season's CORS up. Position and the corner names carry the meaning, not color."""
    left, right, top, bottom = 56, 706, 14, 500
    xs, ys = [t.baseline for t in board.teams], [t.rating for t in board.teams]
    # Extra height keeps the corner names clear of the best and worst teams.
    room = 2 + (max(ys) - min(ys)) / 10
    x_low, x_high, y_low, y_high = min(xs) - 2, max(xs) + 2, min(ys) - room, max(ys) + room

    def x(value):
        return left + (right - left) * (value - x_low) / (x_high - x_low)

    def y(value):
        return bottom - (bottom - top) * (value - y_low) / (y_high - y_low)

    grid = [f'<path class="chart-grid" d="M{left} {y(v):.1f}H{right}"/><text x="{left - 6}" y="{y(v) + 4:.1f}" text-anchor="end">'
            f'{signed(v)[:-2]}</text>' for v in _ticks(y_low, y_high)]
    grid += [f'<path class="chart-grid" d="M{x(v):.1f} {top}V{bottom}"/><text x="{x(v):.1f}" y="{bottom + 17}" '
             f'text-anchor="middle">{signed(v)[:-2]}</text>' for v in _ticks(x_low, x_high)]
    cut_x, cut_y = x(board.baseline_line), y(board.rating_line)
    corners = [
        (left + 8, top + 20, "start", "Breakouts"), (right - 6, top + 20, "end", "Powerhouses / Sustaining"),
        (left + 8, bottom - 10, "start", "Rebuilding"), (right - 6, bottom - 10, "end", "Paper Dynasties / Slumping"),
    ]
    names = "".join(f'<text class="quadrant" x="{cx}" y="{cy}" text-anchor="{anchor}">{name}</text>' for cx, cy, anchor, name in corners)

    top_rated = sorted(board.teams, key=lambda t: t.rank)[:4]
    labelled = ([picked] if picked else []) + board.breakouts()[:5] + board.paper_dynasties()[:5] + top_rated
    # Corner names take their space first, then each label is drawn only if it is clear of the ones before it.
    taken = [(cx - (0 if a == "start" else 250), cy - 18, cx + (250 if a == "start" else 0), cy + 4) for cx, cy, a, _ in corners]
    text, keyboard = [], set()
    for t in labelled:
        width, cx, cy = 7.2 * len(t.name) + 4, x(t.baseline), y(t.rating)
        for x0, anchor in ((cx + 7, "start"), (cx - 7 - width, "end")):
            box = (x0, cy - 9, x0 + width, cy + 6)
            clear = all(box[2] < b[0] or box[0] > b[2] or box[3] < b[1] or box[1] > b[3] for b in taken)
            if t.program_id not in keyboard and box[0] >= left and box[2] <= right and clear:
                taken.append(box)
                keyboard.add(t.program_id)
                text.append(f'<text class="name" x="{cx + (7 if anchor == "start" else -7):.1f}" y="{cy + 4:.1f}" '
                            f'text-anchor="{anchor}">{escape(t.name)}</text>')
                break

    dots = []
    for t in sorted(board.teams, key=lambda t: (t is picked, t.program_id in keyboard, -t.rank)):
        corner = board.quadrant(t)
        tone = {"Breakouts": "series-1", "Paper Dynasties": "series-2"}.get(corner, "plain") + (" picked" if t is picked else "")
        name = escape(f"{t.name}: CORS {signed(t.rating)}, baseline {signed(t.baseline)}, {VERDICTS[t.verdict]}")
        # The table below lists every team, so only labelled dots are keyboard stops.
        focus = "" if t.program_id in keyboard or t is picked else ' tabindex="-1"'
        dots.append(f'<a class="{tone}" href="{escape(fluke_href(board.sport, board.year, t.slug))}" aria-label="{name}"{focus}>'
                    f'<title>{name}</title><circle cx="{x(t.baseline):.1f}" cy="{y(t.rating):.1f}" r="{7 if t is picked else 4.5}"/></a>')
    return (
        '<figure class="rank-trend fluke-plot"><svg viewBox="0 0 720 540" role="group" '
        f'aria-label="{escape(board.label)} CORS rating against program baseline"><desc>One dot a team. The table below has the numbers.</desc>'
        f'<g aria-hidden="true">{"".join(grid)}<path d="M{cut_x:.1f} {top}V{bottom}M{left} {cut_y:.1f}H{right}" stroke="currentColor" '
        f'stroke-dasharray="5 4" fill="none"/>{names}</g>{"".join(dots)}<g aria-hidden="true" pointer-events="none">{"".join(text)}'
        f'<text x="{(left + right) / 2:.0f}" y="535" text-anchor="middle">Program baseline (long-run CORS)</text>'
        f'<text x="14" y="{(top + bottom) / 2:.0f}" text-anchor="middle" transform="rotate(-90 14 {(top + bottom) / 2:.0f})">'
        f'{escape(board.label)} CORS</text></g></svg></figure>'
        '<p class="watch-window">Dashed lines mark the top quarter of teams on each scale. Select a dot for that team.</p>'
    )


_ORDER = {key: i for i, key in enumerate(("fluke", "lucky", "real", "steady", "unlucky", "slide"))}


def _team_table(board: Board, label: str, teams, *, sortable: bool = False) -> str:
    if not teams:
        return "<p>No teams qualify.</p>"
    body = []
    for t in teams:
        close = t.close_wins + t.close_losses
        team = _team_label(t.name, f"/{board.sport}/teams/{t.slug}/{board.year}", t.mark)
        body.append(
            f'<tr><th scope="row">{team}</th><td class="num">{escape(_record(t.record))}</td>'
            f'<td class="num" data-sort-value="{t.rating:.2f}">{signed(t.rating)}</td>'
            f'<td class="num" data-sort-value="{t.baseline:.2f}">{signed(t.baseline)}{"" if t.history >= MIN_HISTORY else "*"}</td>'
            f'<td class="num {"rise" if t.gap >= 0 else "fall"}" data-sort-value="{t.gap:.2f}"><strong>{signed(t.gap)}</strong></td>'
            f'<td class="num" data-sort-value="{t.luck:.3f}">{signed(t.luck) if t.games else "—"}</td>'
            f'<td class="num" data-sort-value="{t.close_luck:.1f}">{f"{t.close_wins}–{t.close_losses}" if close else "—"}</td>'
            f'<td data-sort-value="{_ORDER[t.verdict]}"><a href="{escape(fluke_href(board.sport, board.year, t.slug))}">'
            f'{VERDICTS[t.verdict]}</a></td></tr>'
        )
    heads = [("Team", False), ("Record", True), ("CORS", True), ("Baseline", True), ("Gap", True),
             ("Wins vs. expected", True), ("Close games", True), ("Verdict", False)]
    return _table(label, heads, body, sortable=sortable)


def _receipt(con, board: Board, picked: Team | None):
    lead = picked or next(iter(board.breakouts()), None) or max(board.teams, key=lambda t: t.gap)
    tone = "rise" if lead.gap >= 0 else "fall"
    return lead, share_card(
        con, "fluke-or-real", fluke_href(board.sport, board.year, lead.slug), eyebrow=f"Fluke or For Real · {board.label}",
        title=lead.name, headline=VERDICTS[lead.verdict], subtitle=explain(lead, board.sport),
        rows=[("CORS rating", signed(lead.rating), ""), ("Program baseline", signed(lead.baseline), ""),
              ("Gap", signed(lead.gap), tone), ("Close games", f"{lead.close_wins}–{lead.close_losses}", "")],
    )


def render_fluke(con, slug: str, query: dict[str, str]) -> str | None:
    sport = con.execute("SELECT * FROM sports WHERE slug=?", (slug,)).fetchone()
    if sport is None:
        return None
    sid, path = sport["sport_id"], f"/{slug}/fluke-or-real"
    seasons = [(year, label) for year, label in season_choices(con, sid)]
    labels = {str(year): label for year, label in seasons}
    season, wanted = query.get("season", ""), query.get("team", "").strip()
    if season not in labels:
        season = str(sport["current_season"]) if str(sport["current_season"]) in labels else next(iter(labels), "")
    board = season_board(con, slug, int(season)) if season else None
    content = [
        "<h1>Fluke or For Real</h1>",
        "<p>Who is playing above the program’s usual level, who is living off the name, and whose record owes the most to close games.</p>",
        form(path, [select("season", "Season", seasons, season), field("team", "Team", wanted, listing="programs")], "Show"),
        program_list(con, sid),
    ]
    head: tuple[str, ...] = (_STYLE,)
    if board is None:
        content.append("<p>This season has no earlier ratings to compare against.</p>")
    else:
        program = lookup_program(con, sid, wanted) if wanted else None
        picked = next((t for t in board.teams if program and t.program_id == program["program_id"]), None)
        if wanted and program is None:
            content.append(f"<p>No team matches “{escape(wanted)}”.</p>")
        elif wanted and picked is None:
            content.append(f'<p>{escape(program["canonical_name"])} has no {escape(board.label)} rating to compare.</p>')
        lead, (bar, card_head) = _receipt(con, board, picked)
        head += card_head
        content.append(
            f'<section class="movers-panel" id="receipt"><h2>{escape(lead.name)}: {VERDICTS[lead.verdict]}</h2>'
            f'<p>CORS {signed(lead.rating)}, {escape(explain(lead, slug))}</p>{bar}</section>'
        )
        so_far = "" if board.is_final else " so far"
        content.append(f"<h2>{escape(board.label)}{so_far}</h2>" + quadrant_chart(board, picked))
        luck = board.by_luck()
        content += [
            _panel("breakouts", "Biggest breakouts", _team_table(board, "Biggest breakouts", board.breakouts()[:ROWS], sortable=True),
                   "Top-quarter teams from programs that usually are not, by how far they beat their baseline."),
            _panel("paper", "Paper dynasties", _team_table(board, "Paper dynasties", board.paper_dynasties()[:ROWS], sortable=True),
                   "Top-quarter programs playing outside the top quarter, by how far they fell."),
            _panel("lucky", "Luckiest records", _team_table(board, "Luckiest records", luck[:ROWS], sortable=True),
                   "The most wins above what the pregame CORS lines expected."),
            _panel("unlucky", "Unluckiest records", _team_table(board, "Unluckiest records", luck[::-1][:ROWS], sortable=True),
                   "The most wins below expected."),
            '<section class="movers-panel" id="teams"><h2>Every team</h2><details><summary>'
            f"{len(board.teams)} teams</summary>{_team_table(board, 'Every team', board.teams, sortable=True)}</details></section>",
        ]
        if any(t.history < MIN_HISTORY for t in board.teams):
            content.append(f"<p>* Fewer than {MIN_HISTORY} earlier seasons, so the baseline is the last one.</p>")

    kept = carryover(con, slug) if board else None
    sticks = (f" Over {kept[1]:,} finished team seasons, {kept[0]:.0%} of the gap was still there a year later, "
              "so most of a breakout or a slide lasts." if kept and kept[0] > 0.5 else "")
    content.append(
        '<section id="how"><h2>How it works</h2><p>The <strong>baseline</strong> is a slow average of the program’s closing '
        f"CORS ratings before this season, weighted toward recent years.{sticks}</p>"
        "<p><strong>Wins vs. expected</strong> compares wins with the sum of CORS win chances before each game. Only games with a CORS "
        f"line count. <strong>Close games</strong> were decided by {CLOSE_MARGIN[slug]} points or fewer. Winning them barely carries "
        "over from year to year, which makes them the best sign of luck.</p>"
        f"<p>A team at least {BIG_GAP[slug]:g} points above its baseline is <strong>for real</strong> unless it is at least {2 * BIG_LUCK:.0f} games over .500 in close "
        "games. Then it gets a <strong>fluke alert</strong>: the record may be ahead of the team. CORS already uses margins, so a lucky "
        "record moves the rating far less than it moves the standings. The same record in reverse is <strong>unlucky</strong>.</p></section>"
    )
    other = "cbb" if slug == "cfb" else "cfb"
    return _layout(
        con, f"Fluke or For Real in {_NOUNS[slug]} | SportsRank", "".join(content), sport_slug=slug, active="fluke-or-real",
        sortable=board is not None, canonical_path=path, extra_head=head,
        description=f"{_NOUNS[slug].capitalize()} breakouts and paper dynasties: each team’s CORS rating against its program’s "
                    "long-run level, plus the luckiest and unluckiest records.",
        breadcrumbs=sport_crumbs(slug, (path, "Fluke or For Real")),
        related_nav=[(f"/{slug}/moral-victories", "Moral Victories"), (f"/{slug}/cliche-court", "Cliché Court"),
                     (f"/{other}/fluke-or-real", "Basketball flukes" if other == "cbb" else "Football flukes")],
    )
