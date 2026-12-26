"""The Wire at /wire and its compact homepage preview strip."""

from __future__ import annotations

from datetime import date
from html import escape
import sqlite3

from .render import _MONTHS, _layout
from .wire_index import load_homepage_wire, load_wire_stories

WIRE_PATH = "/wire"
_SPORT_BADGES = {"cfb": "CFB", "cbb": "CBB", "all": "Both"}
_FILTER_OPTIONS = (
    ("all", "All sports", WIRE_PATH),
    ("cfb", "College football", f"{WIRE_PATH}?sport=cfb"),
    ("cbb", "Men’s basketball", f"{WIRE_PATH}?sport=cbb"),
)


def _format_story_date(raw: str) -> str:
    try:
        d = date.fromisoformat(raw[:10])
    except ValueError:
        return raw
    return f"{_MONTHS[d.month - 1]} {d.day}, {d.year}"


def _story_card_html(row: sqlite3.Row, *, compact: bool = False) -> str:
    sport = str(row["sport"])
    badge = _SPORT_BADGES.get(sport, sport.upper())
    day_label = _format_story_date(str(row["story_date"]))
    sid = escape(str(row["story_id"]))
    kicker = escape(str(row["kicker"]))
    headline = escape(str(row["headline"]))
    dek = escape(str(row["dek"]))
    ev_label = escape(str(row["evidence_label"]))
    ev_href = escape(str(row["evidence_href"]), quote=True)
    cls = "wire-card wire-card-compact" if compact else "wire-card"
    heading_tag = "h3" if compact else "h2"
    return (
        f'<article class="{cls}" id="{sid}" data-wire-sport="{escape(sport)}" data-wire-category="{escape(str(row["category"]))}">'
        '<div class="wire-meta">'
        f'<span class="wire-sport wire-sport-{escape(sport)}">{escape(badge)}</span>'
        f'<span class="wire-kicker">{kicker}</span>'
        f'<time datetime="{escape(str(row["story_date"]))}">{escape(day_label)}</time>'
        "</div>"
        f'<{heading_tag} class="wire-headline"><a href="{ev_href}">{headline}</a></{heading_tag}>'
        f'<p class="wire-dek">{dek}</p>'
        f'<p class="wire-evidence"><a href="{ev_href}">{ev_label}</a></p>'
        "</article>"
    )


def wire_home_strip(con: sqlite3.Connection, *, limit: int = 4) -> str:
    """Compact Wire preview strip for / using a single bounded SQL query."""
    stories = load_homepage_wire(con, limit=limit)
    if not stories:
        return ""
    cards = "".join(_story_card_html(row, compact=True) for row in stories)
    return (
        '<section class="front-wire" aria-labelledby="front-wire-heading">'
        '<div class="front-wire-head">'
        f'<h2 id="front-wire-heading"><a href="{WIRE_PATH}">The Wire</a></h2>'
        f'<p><a href="{WIRE_PATH}">All daily stories</a> &middot; <a href="/feed.xml">Atom feed</a></p>'
        "</div>"
        f'<div class="wire-grid wire-grid-home">{cards}</div>'
        "</section>"
    )


def render_wire(con: sqlite3.Connection, query: dict[str, str] | None = None) -> str:
    """Render the full /wire feed with optional sport filtering."""
    params = query or {}
    raw_sport = (params.get("sport") or "all").strip().lower()
    sport = raw_sport if raw_sport in ("cfb", "cbb") else "all"
    stories = load_wire_stories(con, sport=sport)

    nav_bits = []
    for key, label, href in _FILTER_OPTIONS:
        if key == sport:
            nav_bits.append(f'<strong aria-current="page">{escape(label)}</strong>')
        else:
            nav_bits.append(f'<a href="{escape(href, quote=True)}">{escape(label)}</a>')
    filter_bar = (
        '<nav class="wire-filters" aria-label="Filter stories by sport">'
        + " &middot; ".join(nav_bits)
        + "</nav>"
    )

    if stories:
        cards = '<div class="wire-grid">' + "".join(_story_card_html(row) for row in stories) + "</div>"
    else:
        cards = (
            '<div class="wire-empty">'
            "<p>It is a quiet day on the schedule — there are no new daily stories to highlight right now.</p>"
            '<p>Explore <a href="/cfb">football rankings</a>, <a href="/cbb">basketball rankings</a>, '
            'or the <a href="/watch">watch guide</a>.</p>'
            "</div>"
        )

    body = (
        "<h1>The Wire</h1>"
        '<p class="wire-deck">Notable games, upsets, bubble swings, ranking jumps and rating ripples '
        "across college football and men’s basketball, each linked directly to its supporting page.</p>"
        f"{filter_bar}"
        f"{cards}"
    )

    title_suffix = (
        "College Football" if sport == "cfb" else "Men’s Basketball" if sport == "cbb" else "Daily Stories"
    )
    return _layout(
        con,
        f"The Wire · {title_suffix} | SportsRank",
        body,
        active="wire",
        sport_slug=sport if sport in ("cfb", "cbb") else "",
        canonical_path=WIRE_PATH,
        noindex=(sport != "all"),
        description=(
            "Daily college football and men’s basketball statistical stories from SportsRank: "
            "marquee matchups, bubble swings, upsets, biggest movers and rating ripples."
        ),
        breadcrumbs=[("/", "Home"), (WIRE_PATH, "The Wire")],
    )
