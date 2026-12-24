"""Old Money: how much of each CORS rating is left from the preseason, and how much this season's results earned."""

from __future__ import annotations

from html import escape
from math import ceil, floor

from .archive_forms import form, season_choices, select
from .legacy import PUBLIC_ORIGIN
from .render import _layout, _team_label, sport_crumbs
from .schema import has_rating_sources
from .share_card import feature_card_head_html, share_card_controls

PATHS = {"cfb": "/cfb/old-money"}
LIST_ROWS = 10
CLARITY = (
    "Inherited includes opponents' preseason ratings carried through the schedule; "
    "Earned is not a claim about what CORS would say with no prior."
)
# Earned points are published ratings minus inherited points. Below this, only rounding is left.
_ROUNDING = 0.01


def _points(value: float, *, sign: bool = True) -> str:
    text = f"{value:+.2f}" if sign else f"{value:.2f}"
    return "0.00" if float(text) == 0 else text.replace("-", "−")


def _split(row) -> tuple[float, float]:
    """Inherited and earned points at two decimals, so the shown values add up to the shown rating."""
    inherited = round(row["inherited"], 2)
    return inherited, round(row["rating_num"] - inherited, 2)


def _standings(con, checkpoint_id: int):
    return con.execute(
        "SELECT r.rank,r.rating_num,o.inherited,o.own_prior_weight,p.slug,p.canonical_name,p.mark_path,"
        "r.rating_num-o.inherited AS earned,"
        "RANK() OVER (ORDER BY ROUND(r.rating_num-o.inherited,4) DESC) AS earned_rank "
        "FROM rankings r JOIN rating_sources o USING(checkpoint_id,program_id) JOIN programs p USING(program_id) "
        "WHERE r.checkpoint_id=? ORDER BY r.rank", (checkpoint_id,)
    ).fetchall()


def _gap(row) -> int:
    return row["rank"] - row["earned_rank"]


# Column key -> heading and cell. Sort fields named "... change" start from the highest value.
_COLUMNS = {
    "rank": ("CORS rank", "", lambda r: (str(r["rank"]), "", "")),
    "earned_rank": ("Earned rank", "", lambda r: (str(r["earned_rank"]), "", "")),
    "rating": ("CORS rating", "", lambda r: (_points(r["rating_num"], sign=False), "", "")),
    "inherited": ("Inherited", "rating change", lambda r: (_points(_split(r)[0]), "", "")),
    "earned": ("Earned", "rating change", lambda r: (_points(_split(r)[1]), "", "")),
    "gap": ("Rank gap", "rank change",
            lambda r: (f"{_gap(r):+d}".replace("-", "−") if _gap(r) else "0",
                       "rise" if _gap(r) > 0 else "fall" if _gap(r) < 0 else "", "")),
    "weight": ("Own prior weight", "rating change",
               lambda r: (f'{r["own_prior_weight"]:.0%}', "", f'{r["own_prior_weight"]:.4f}')),
}
_NEEDS_RESULTS = {"earned_rank", "gap"}


def _table(sport: str, year: int, label: str, rows, columns, *, played: bool = True, sortable: bool = False) -> str:
    if not rows:
        return "<p>No qualifying teams.</p>"
    heads, body = [], []
    for key in columns:
        text, field, _ = _COLUMNS[key]
        sort = f' data-sort-field="{field}"' if sortable and field else ""
        start = ' aria-sort="ascending"' if sortable and key == "rank" else ""
        heads.append(f'<th scope="col" class="num"{sort}{start}>{text}</th>')
    heads.insert(1, '<th scope="col">Team</th>')
    for r in rows:
        cells = []
        for key in columns:
            text, tone, value = _COLUMNS[key][2](r)
            if key in _NEEDS_RESULTS and not played:
                text, tone = "—", ""
            sort = f' data-sort-value="{value}"' if sortable and value else ""
            cells.append(f'<td class="{f"num {tone}".strip()}"{sort}>{text}</td>')
        team = _team_label(r["canonical_name"], f'/{sport}/teams/{r["slug"]}/{year}', r["mark_path"])
        cells.insert(1, f'<th scope="row">{team}</th>')
        body.append(f'<tr>{"".join(cells)}</tr>')
    mode = ' data-sortable="rankings"' if sortable else ""
    return (
        f'<div class="table-scroll" role="region" aria-label="{escape(label)}" tabindex="0">'
        f'<table class="movers-table"{mode}>'
        f'<thead><tr>{"".join(heads)}</tr></thead><tbody>{"".join(body)}</tbody></table></div>'
    )


def _panel(key: str, title: str, note: str, table: str) -> str:
    return f'<section class="movers-panel" id="{key}"><h2>{title}</h2><p>{note}</p>{table}</section>'


def _highlights(sport: str, year: int, rows, played: bool) -> str:
    def by(value, test):
        return sorted(filter(test, rows), key=lambda r: (-value(r), r["rank"]))[:LIST_ROWS]

    def table(label, chosen, *columns):
        return _table(sport, year, label, chosen, ("rank", *columns), played=played)

    panels = [
        _panel("old-money", "Old money", "The most points left from preseason ratings.",
               table("Most inherited points", by(lambda r: r["inherited"], lambda r: _split(r)[0] > 0),
                     "rating", "inherited", "earned")),
    ]
    if played:
        panels.append(_panel(
            "self-made", "Self-made", "The biggest jumps from CORS rank to Earned rank, among teams with positive Earned points.",
            table("Biggest jumps on earned points", by(_gap, lambda r: _gap(r) > 0 and _split(r)[1] > 0),
                  "earned_rank", "gap", "earned")))
    panels.append(_panel(
        "living-down", "Living down last year", "The preseason ratings that still cost a team the most.",
        table("Most negative inheritance", by(lambda r: -r["inherited"], lambda r: _split(r)[0] < 0),
              "rating", "inherited", "earned")))
    if played:
        panels.append(_panel(
            "most-earned", "Most earned", "The most points from this season’s results.",
            table("Most earned points", by(lambda r: r["earned"], lambda r: _split(r)[1] > 0),
                  "rating", "inherited", "earned")))
    return f'<div class="movers-grid">{"".join(panels)}</div>'


_HOW = (
    '<section id="how"><h2>How it works</h2>'
    "<p>CORS starts each season with a preseason rating for every team, built from its earlier seasons. "
    "A team new to the FBS gets a standard starting rating, and opponents outside the FBS share one. "
    "Each week’s results then move the ratings. "
    "Old Money follows the preseason points through every one of those updates. "
    "What is left is <strong>Inherited</strong>, the rest is <strong>Earned</strong>, and the two add up to the CORS rating.</p>"
    f"<p>{CLARITY} The split keeps the weight CORS gave each result, and those weights depend on what CORS expected.</p>"
    "<p><strong>Earned rank</strong> orders teams by Earned points alone. <strong>Rank gap</strong> is CORS rank minus "
    "Earned rank, so a positive gap means a team ranks higher on Earned points. <strong>Own prior weight</strong> is how "
    "much one point of a team’s own preseason rating still counts. It starts just under 100% because ratings are measured "
    "from the FBS average.</p></section>"
)


def render_old_money(con, slug: str, query: dict[str, str]) -> str | None:
    sport = con.execute("SELECT * FROM sports WHERE slug=?", (slug,)).fetchone()
    if sport is None or slug not in PATHS:
        return None
    path = PATHS[slug]
    content = [
        "<h1>Old Money</h1>",
        "<p>Every CORS rating is part reputation and part results. <strong>Inherited</strong> points are left over from "
        "preseason ratings. <strong>Earned</strong> points come from this season’s games.</p>",
    ]
    checkpoints, year = [], None
    if has_rating_sources(con, sport["sport_id"]):
        stored: dict[int, list] = {}
        for cp in con.execute(
            "SELECT s.year,s.latest_checkpoint,cp.checkpoint_id,cp.code,cp.label FROM checkpoints cp "
            "JOIN seasons s USING(season_id) WHERE s.sport_id=? AND EXISTS("
            "SELECT 1 FROM rating_sources r WHERE r.checkpoint_id=cp.checkpoint_id) ORDER BY cp.sort_order",
            (sport["sport_id"],),
        ):
            stored.setdefault(cp["year"], []).append(cp)
        labels = {y: label for y, label in season_choices(con, sport["sport_id"], ranked_only=False)}
        requested = query.get("season", "")
        year = next((y for y in labels if str(y) == requested), None)
        if year not in stored:
            if year is not None:
                content.append(f"<p>No rating breakdown is stored for {escape(labels[year])}.</p>")
            year = sport["current_season"] if sport["current_season"] in stored else max(stored)
        checkpoints = stored[year]

    if not checkpoints:
        content.append("<p>No rating breakdowns are stored yet. They will appear here after a ratings update that includes them.</p>")
    else:
        week = query.get("week", "").strip().upper()
        cp = (next((c for c in checkpoints if c["code"] == week), None)
              or next((c for c in checkpoints if c["code"] == c["latest_checkpoint"]), checkpoints[-1]))
        rows = _standings(con, cp["checkpoint_id"])
        played = any(abs(r["earned"]) >= _ROUNDING for r in rows)
        title = f'{labels[year]} · {cp["label"]}'
        average = sum(r["own_prior_weight"] for r in rows) / len(rows) if rows else 0.0
        note = (f"On average, one point of a team’s own preseason rating still counts for {average:.2f} points."
                if played else "No result has counted yet, so every point is Inherited.")
        content += [
            form(path, [select("season", "Season", [(y, label) for y, label in labels.items() if y in stored], year),
                        select("week", "Week", [(c["code"].lower(), c["label"]) for c in checkpoints], cp["code"].lower())],
                 "Show"),
            f'<p class="edition">{escape(title)}</p><p>{note}</p>',
            _highlights(slug, year, rows, played),
            '<section id="teams"><h2>Every team</h2>',
            _table(slug, year, f"{title} inherited and earned points", rows,
                   ("rank", "earned_rank", "rating", "inherited", "earned", "gap", "weight"),
                   played=played, sortable=True),
            "</section>",
        ]
    content.append(_HOW)
    share_bar = share_card_controls(
        "old-money-card",
        filename="sportsrank-cfb-old-money.png",
        canonical_url=PUBLIC_ORIGIN + path,
        eyebrow="College football · Old Money",
        title="Inherited vs. earned CORS",
        headline="Preseason hype vs. on-field proof",
        subtitle="See how much of every rating came from carryover vs. this season’s games.",
        rows=(),
    )
    return _layout(
        con, "Old Money: Inherited and Earned CORS Ratings in College Football | SportsRank", share_bar + "".join(content),
        sport_slug=slug, active="old-money", sortable=bool(checkpoints),
        extra_head=(feature_card_head_html(con),),
        # The season and week filters are views of one page.
        canonical_path=path,
        description="How much of each college football team’s CORS rating is left from the preseason, "
                    "and how much it has earned from this season’s results.",
        breadcrumbs=sport_crumbs(slug, (path, "Old Money")),
        related_nav=[(f"/{slug}/movers", "Biggest movers"), (f"/{slug}/moral-victories", "Moral Victories")],
    )


def _ticks(low: float, high: float) -> list[float]:
    step = next((s for s in (2, 5, 10, 20, 50) if (high - low) / s <= 5), 100)
    return [i * step for i in range(floor(low / step), ceil(high / step) + 1)]


def _chart_svg(title: str, points: list[tuple[str, str, float, float, float]]) -> str:
    """Stack inherited then earned points away from zero. The line joins the ratings they add up to."""
    left, right, top, bottom = 52, 648, 30, 180
    up = [max(i, 0) + max(e, 0) for *_, i, e in points]
    down = [min(i, 0) + min(e, 0) for *_, i, e in points]
    low = min(down)
    ticks = _ticks(low if low < -0.5 else 0.0, max(1.0, *up))  # A sliver below zero needs no gridline.
    slot = (right - left) / len(points)
    width = min(30.0, slot * 0.72)

    def y_at(value):
        return bottom + (top - bottom) * (value - ticks[0]) / (ticks[-1] - ticks[0])

    svg = [
        '<svg width="680" viewBox="0 0 680 228" style="max-width:100%;height:auto" role="img" '
        f'aria-label="{escape(title)}"><title>{escape(title)}</title>'
        "<desc>Stacked bars of inherited and earned points by week, with a line for the CORS rating. "
        "Values follow in the data table.</desc>"
    ]
    for value in ticks:
        svg.append(f'<path class="chart-grid" d="M{left} {y_at(value):.1f} H{right}"/>'
                   f'<text x="46" y="{y_at(value) + 4:.1f}" text-anchor="end">{f"{value:g}".replace("-", "−")}</text>')
    centers = []
    for n, (label, short, rating, inherited, earned) in enumerate(points):
        x = left + slot * (n + 0.5)
        centers.append((x, y_at(rating)))
        svg.append(f"<g><title>{escape(label)}: {_points(inherited)} inherited, {_points(earned)} earned, "
                   f"{_points(rating, sign=False)} CORS</title>")
        ends = {True: 0.0, False: 0.0}
        for part, value in (("compare-1", inherited), ("compare-2", earned)):
            base = ends[value > 0]
            ends[value > 0] = base + value
            high, low = sorted((y_at(base), y_at(base + value)))
            # Leave a gap where the second part continues from the first.
            if base:
                high, low = (high, low - 2) if value > 0 else (high + 2, low)
            if low > high:
                svg.append(f'<rect class="{part}" x="{x - width / 2:.1f}" y="{high:.1f}" width="{width:.1f}" '
                           f'height="{low - high:.1f}" fill="currentColor"/>')
        svg.append(f'</g><text x="{x:.1f}" y="199" text-anchor="middle">{escape(short)}</text>')
    svg.append(f'<path d="M{left} {y_at(0):.1f} H{right}" style="stroke:var(--ink)"/>')
    if len(centers) > 1:
        line = " ".join(f"{x:.1f},{y:.1f}" for x, y in centers)
        svg.append(f'<polyline points="{line}" fill="none" stroke-width="2" style="stroke:var(--ink)"/>')
    svg += [f'<circle cx="{x:.1f}" cy="{y:.1f}" r="4" stroke-width="1.5" style="fill:var(--ink);stroke:var(--paper)"/>'
            for x, y in centers]
    svg.append(f'<text x="{left}" y="18">Rating points</text><text x="350" y="220" text-anchor="middle">Week</text></svg>')
    return "".join(svg)


def old_money_chart(con, sport_slug: str, program_id: int, season_id: int, school: str) -> str:
    """One team season's inherited and earned points by week, or nothing when none are stored."""
    if sport_slug not in PATHS or not con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='rating_sources'"
    ).fetchone():
        return ""
    rows = con.execute(
        "SELECT cp.code,cp.label,r.rating_num,o.inherited,o.own_prior_weight,s.year,s.label AS season "
        "FROM checkpoints cp JOIN seasons s USING(season_id) JOIN rating_sources o USING(checkpoint_id) "
        "JOIN rankings r USING(checkpoint_id,program_id) WHERE cp.season_id=? AND o.program_id=? ORDER BY cp.sort_order",
        (season_id, program_id),
    ).fetchall()
    if any(r["code"].startswith("W") for r in rows):
        rows = [r for r in rows if r["code"] != "FINAL"]  # The final rankings repeat the last week.
    if not rows:
        return ""
    points, body = [], []
    for r in rows:
        inherited, earned = _split(r)
        short = r["code"][1:] if r["code"].startswith("W") else "Pre" if r["code"] == "PRESEASON" else r["label"]
        points.append((r["label"], short, r["rating_num"], inherited, earned))
        body.append(f'<tr><th scope="row">{escape(r["label"])}</th><td class="num">{_points(r["rating_num"], sign=False)}</td>'
                    f'<td class="num">{_points(inherited)}</td><td class="num">{_points(earned)}</td>'
                    f'<td class="num">{r["own_prior_weight"]:.0%}</td></tr>')
    last = rows[-1]
    label, _, rating, inherited, earned = points[-1]
    heads = "".join(f'<th scope="col" class="num">{h}</th>' for h in ("CORS rating", "Inherited", "Earned", "Own prior weight"))
    link = f'{PATHS[sport_slug]}?season={last["year"]}&amp;week={last["code"].lower()}'
    return (
        '<section id="inherited-and-earned"><h2>Inherited and earned rating</h2>'
        f"<p>{escape(label)}: {_points(inherited)} points inherited from preseason ratings and {_points(earned)} earned from "
        f'{escape(last["season"])} results make a CORS rating of {_points(rating, sign=False)}. '
        f'<a href="{link}">See every team on Old Money</a>.</p>'
        f'<figure class="rank-trend">{_chart_svg(f"{school} inherited and earned rating by week", points)}'
        '<figcaption><span class="compare-1" aria-hidden="true">■</span> Inherited · '
        '<span class="compare-2" aria-hidden="true">■</span> Earned · <span aria-hidden="true">●</span> CORS rating</figcaption></figure>'
        '<details><summary>Inherited and earned points by week</summary>'
        '<div class="table-scroll" role="region" aria-label="Inherited and earned points by week" tabindex="0">'
        f'<table class="movers-table"><thead><tr><th scope="col">Week</th>{heads}</tr></thead>'
        f'<tbody>{"".join(body)}</tbody></table></div></details></section>'
    )
