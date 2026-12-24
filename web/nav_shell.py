"""Shared responsive site masthead and collapsible mobile navigation shell.

Provides ``render_nav_shell``, a drop-in replacement for ``web.render.render_masthead``
with:
- Every existing sport and site link preserved (with sport-aware gating for
  ``old-money``, ``net``, ``cbb``, and ``/double``)
- Clear three-column hierarchy separating live rankings, interactive tools, and
  archival analysis inside each sport dropdown
- Opt-in slots for upcoming Pillar 2B/3A–3D features via ``include_features=True``
  or caller-supplied ``extra_links``
- Zero-JS progressive-enhancement mobile drawer (``<details class="mobile-nav-drawer">``)
  paired with the single ``<nav aria-label="Site">`` element so there are no
  duplicate links or ``aria-current="page"`` collisions.
"""

from __future__ import annotations

from html import escape
import sqlite3
from typing import Iterable, Mapping

from .schema import has_cbb_net, has_rating_sources

NavItem = tuple[str, str, str]  # (href, label, active_key)
NavGroup = tuple[str, list[NavItem]]

# Kept byte-for-byte identical to web.render.THEME_TOGGLE so existing tests
# verifying the single inline edition-switch script pass unchanged on integration.
THEME_TOGGLE = (
    '<button type="button" class="theme-toggle" hidden>'
    '<svg class="moon" viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">'
    '<path fill="currentColor" d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></svg>'
    '<svg class="sun" viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" fill="none" '
    'stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="4.5" fill="currentColor"/>'
    '<path d="M12 1.5v2.5M12 20v2.5M4.6 4.6l1.8 1.8M17.6 17.6l1.8 1.8M1.5 12H4M20 12h2.5M4.6 19.4l1.8-1.8M17.6 6.4l1.8-1.8"/>'
    "</svg></button>"
    "<script>(function(){"
    'var root=document.documentElement,button=document.currentScript.previousElementSibling,'
    'system=matchMedia("(prefers-color-scheme: dark)");'
    'function saved(){try{var v=localStorage.getItem("sr-theme");return v==="dark"||v==="light"?v:""}catch(e){return ""}}'
    'function show(theme){if(theme)root.setAttribute("data-theme",theme);else root.removeAttribute("data-theme");'
    'var next=(theme?theme==="dark":system.matches)?"light":"dark";button.dataset.next=next;'
    'button.title="Switch to "+next+" mode";button.setAttribute("aria-label",button.title);'
    # The moon offers the dark edition and the sun the light one.
    'button.children[0].style.display=next==="dark"?"":"none";button.children[1].style.display=next==="light"?"":"none"}'
    "function sync(){show(saved())}"
    'button.hidden=false;button.addEventListener("click",function(){var next=button.dataset.next;'
    'try{localStorage.setItem("sr-theme",next)}catch(e){}show(next)});'
    'if(system.addEventListener)system.addEventListener("change",sync);'
    'addEventListener("pageshow",sync);sync()'
    "})()</script>"
)

# Upcoming feature slots wired cleanly when include_features=True or selected
# individually through extra_links during central integration.
FEATURE_NAV_SLOTS: dict[str, tuple[NavItem, ...]] = {
    "cfb_tools": (
        ("/cfb/poll-mixer", "Poll Mixer", "poll-mixer"),
        ("/cfb/why-above", "Why Are They Above Us?", "why-above"),
        ("/cfb/couch-wins", "Couch Wins", "couch-wins"),
        ("/cfb/fluke", "Fluke or For Real", "fluke"),
    ),
    "cfb_archive": (
        ("/cfb/cliche-court", "Cliché Court", "cliche-court"),
        ("/cfb/title-audit", "Title Audit", "title-audit"),
        ("/cfb/dead-heat", "Dead Heat", "dead-heat"),
    ),
    "cbb_tools": (
        ("/cbb/why-above", "Why Are They Above Us?", "why-above"),
        ("/cbb/couch-wins", "Couch Wins", "couch-wins"),
        ("/cbb/fluke", "Fluke or For Real", "fluke"),
        ("/cbb/thank-you", "Thank-You Cards", "thank-you"),
    ),
    "cbb_archive": (
        ("/cbb/cliche-court", "Cliché Court", "cliche-court"),
        ("/cbb/title-audit", "Title Audit", "title-audit"),
        ("/cbb/dead-heat", "Dead Heat", "dead-heat"),
    ),
    "shared": (
        ("/about", "About", "about"),
        ("/methodology", "Methodology", "methodology"),
    ),
}

_BASE_SHARED_KEYS = frozenset({"", "watch", "search", "double", "changelog", "about", "methodology"})


def _sports_by_slug(con: sqlite3.Connection) -> dict[str, int]:
    rows = con.execute("SELECT sport_id, slug FROM sports ORDER BY sport_id").fetchall()
    return {str(r["slug"]): int(r["sport_id"]) for r in rows}


def _normalize_extra_links(
    extra_links: Mapping[str, Iterable[NavItem]] | Iterable[NavItem | tuple[str, str, str, str]] | None,
) -> dict[str, list[NavItem]]:
    """Accept either a slot->items mapping or an iterable of (href, label, key) / (slot, href, label, key)."""
    slots: dict[str, list[NavItem]] = {}
    if not extra_links:
        return slots
    if isinstance(extra_links, Mapping):
        for slot, items in extra_links.items():
            bucket = slots.setdefault(str(slot), [])
            for item in items:
                href, label, key = item
                bucket.append((str(href), str(label), str(key)))
        return slots
    for item in extra_links:
        if len(item) == 4:
            slot, href, label, key = item  # type: ignore[misc]
            slots.setdefault(str(slot), []).append((str(href), str(label), str(key)))
        else:
            href, label, key = item  # type: ignore[misc]
            slots.setdefault("shared", []).append((str(href), str(label), str(key)))
    return slots


def _dedupe_items(items: Iterable[NavItem]) -> list[NavItem]:
    seen: set[str] = set()
    out: list[NavItem] = []
    for href, label, key in items:
        if href in seen:
            continue
        seen.add(href)
        out.append((href, label, key))
    return out


def _nav_dropdown(
    label: str,
    groups: list[NavGroup],
    *,
    is_current_sport: bool,
    active: str,
) -> str:
    sections: list[str] = []
    has_active = False
    for heading, items in groups:
        if not items:
            continue
        links: list[str] = []
        for href, text, key in items:
            current = is_current_sport and key == active
            if current:
                has_active = True
            attr = ' aria-current="page"' if current else ""
            links.append(f'<a href="{escape(href, quote=True)}"{attr}>{escape(text)}</a>')
        sections.append(
            f'<div class="nav-group"><span class="nav-group-label">{escape(heading)}</span>'
            f'{"".join(links)}</div>'
        )
    trigger_cls = "nav-trigger is-active" if has_active else "nav-trigger"
    dropdown_cls = "nav-dropdown nav-dropdown-3" if len(sections) >= 3 else "nav-dropdown"
    return (
        '<details class="nav-menu" name="site-nav">'
        f'<summary class="{trigger_cls}">{escape(label)}</summary>'
        f'<div class="{dropdown_cls}">{"".join(sections)}</div>'
        "</details>"
    )


def render_nav_shell(
    con: sqlite3.Connection,
    *,
    sport_slug: str = "cfb",
    active: str = "",
    extra_links: Mapping[str, Iterable[NavItem]] | Iterable[NavItem | tuple[str, str, str, str]] | None = None,
    include_features: bool = False,
) -> str:
    """Render the shared clean-URL site masthead with per-sport dropdowns and a zero-JS mobile drawer.

    Parameters
    ----------
    con:
        Open SQLite serving database connection.
    sport_slug:
        Active sport context (``"cfb"`` or ``"cbb"``).
    active:
        Active page key used to emit ``aria-current="page"`` and highlight its sport trigger.
    extra_links:
        Optional additional links to merge into slots. Pass either a dict keyed by
        ``"cfb_rankings"``, ``"cfb_tools"``, ``"cfb_archive"``, ``"cbb_rankings"``,
        ``"cbb_tools"``, ``"cbb_archive"``, ``"shared"`` or an iterable of
        ``(href, label, key)`` / ``(slot, href, label, key)`` tuples.
    include_features:
        When ``True``, merges all built-in ``FEATURE_NAV_SLOTS`` (Poll Mixer, Why Are They Above Us?,
        Couch Wins, Fluke or For Real, Cliché Court, Title Audit, Dead Heat, Thank-You Cards,
        About, Methodology). Defaults to ``False`` so drop-in integration never exposes
        unrouted links or breaks existing masthead tests before feature routes are mounted.
    """
    sports = _sports_by_slug(con)
    extras = _normalize_extra_links(extra_links)

    def slot_items(slot: str) -> list[NavItem]:
        combined: list[NavItem] = []
        if include_features:
            combined.extend(FEATURE_NAV_SLOTS.get(slot, ()))
        combined.extend(extras.get(slot, ()))
        return combined

    shared_links = _dedupe_items([
        *([("/double", "The Double", "double")] if {"cfb", "cbb"} <= sports.keys() else []),
        ("/watch", "Watch guide", "watch"),
        ("/search", "Search", "search"),
        ("/changelog", "Changelog", "changelog"),
        *slot_items("shared"),
    ])
    shared_keys = _BASE_SHARED_KEYS | {key for _, _, key in shared_links}

    old_money: list[NavItem] = (
        [("/cfb/old-money", "Old Money", "old-money")]
        if "cfb" in sports and has_rating_sources(con, sports["cfb"])
        else []
    )
    cfb_groups: list[NavGroup] = [
        ("Rankings", _dedupe_items([
            ("/cfb", "Rankings", "cfb"),
            ("/cfb/movers", "Biggest movers", "movers"),
            ("/cfb/resume", "Power vs. Résumé", "resume"),
            ("/cfb/remaining", "Remaining schedules", "remaining"),
            ("/cfb/bowls", "Bowl games", "bowls"),
            ("/cfb/teams", "Teams", "teams"),
            ("/cfb/conferences", "Conferences", "conferences"),
            *slot_items("cfb_rankings"),
        ])),
        ("Interactive tools", _dedupe_items([
            ("/cfb/playoff", "Playoff simulator", "bracket"),
            ("/cfb/simulator", "Conference simulator", "simulator"),
            ("/cfb/matchup", "Matchup calculator", "matchup"),
            ("/cfb/schedule-swap", "Schedule Swap", "schedule-swap"),
            ("/cfb/compare", "Head-to-head", "compare"),
            ("/cfb/rewrite-history", "Rewrite History", "rewrite-history"),
            *slot_items("cfb_tools"),
        ])),
        ("Archive & analysis", _dedupe_items([
            ("/cfb/games", "Impactful games", "games"),
            ("/cfb/victory-chain", "Six Degrees of Victory", "victory-chain"),
            ("/cfb/moral-victories", "Moral Victories", "moral-victories"),
            ("/cfb/how-it-aged", "How It Aged", "how-it-aged"),
            ("/cfb/chaos", "Chaos Index", "chaos"),
            ("/cfb/home-advantage", "Home advantage", "home-advantage"),
            *old_money,
            ("/cfb/records", "All-time records", "records"),
            ("/cfb/performance", "Model performance", "performance"),
            *slot_items("cfb_archive"),
        ])),
    ]

    nav_parts = [
        _nav_dropdown(
            "College football",
            cfb_groups,
            is_current_sport=(sport_slug == "cfb" and active not in shared_keys),
            active=active,
        )
    ]

    if "cbb" in sports:
        net_links: list[NavItem] = [("/cbb/net", "Estimated NET", "net")] if has_cbb_net(con) else []
        cbb_groups: list[NavGroup] = [
            ("Rankings", _dedupe_items([
                ("/cbb", "Rankings", "cbb"),
                *net_links,
                ("/cbb/bubble", "Bubble Watch", "bubble"),
                ("/cbb/movers", "Biggest movers", "movers"),
                ("/cbb/resume", "Power vs. Résumé", "resume"),
                ("/cbb/remaining", "Remaining schedules", "remaining"),
                ("/cbb/teams", "Teams", "teams"),
                ("/cbb/conferences", "Conferences", "conferences"),
                *slot_items("cbb_rankings"),
            ])),
            ("Interactive tools", _dedupe_items([
                ("/cbb/bracket", "Bracket simulator", "bracket"),
                ("/cbb/simulator", "Conference simulator", "simulator"),
                ("/cbb/matchup", "Matchup calculator", "matchup"),
                ("/cbb/schedule-swap", "Schedule Swap", "schedule-swap"),
                ("/cbb/compare", "Head-to-head", "compare"),
                *slot_items("cbb_tools"),
            ])),
            ("Archive & analysis", _dedupe_items([
                ("/cbb/tournaments", "Tournaments", "tournaments"),
                ("/cbb/games", "Impactful games", "games"),
                ("/cbb/victory-chain", "Six Degrees of Victory", "victory-chain"),
                ("/cbb/moral-victories", "Moral Victories", "moral-victories"),
                ("/cbb/how-it-aged", "How It Aged", "how-it-aged"),
                ("/cbb/chaos", "Chaos Index", "chaos"),
                ("/cbb/home-advantage", "Home advantage", "home-advantage"),
                ("/cbb/records", "All-time records", "records"),
                ("/cbb/performance", "Model performance", "performance"),
                *slot_items("cbb_archive"),
            ])),
        ]
        nav_parts.append(
            _nav_dropdown(
                "College basketball",
                cbb_groups,
                is_current_sport=(sport_slug == "cbb" and active not in shared_keys),
                active=active,
            )
        )

    for href, label, key in shared_links:
        attr = ' aria-current="page"' if key == active else ""
        nav_parts.append(f'<a href="{escape(href, quote=True)}"{attr}>{escape(label)}</a>')

    mobile_drawer = (
        '<details class="mobile-nav-drawer">'
        '<summary class="mobile-nav-toggle" aria-controls="site-nav-panel">'
        '<span class="mobile-nav-icon" aria-hidden="true"></span>'
        '<span class="mobile-nav-label">Menu</span>'
        "</summary>"
        "</details>"
    )

    return (
        '<header class="masthead"><a class="nameplate" href="/">SportsRank</a>'
        f"{mobile_drawer}"
        f'<nav id="site-nav-panel" aria-label="Site">{"".join(nav_parts)}</nav>'
        f"{THEME_TOGGLE}</header>"
    )
