"""Server-side HTML renderer using the SportsRank newspaper record-book design."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from decimal import Decimal, ROUND_HALF_UP
from functools import lru_cache
from html import escape
import json
from math import atan, cos, sin, sqrt
import re
import sqlite3
import zlib

from . import ranking_movement
from .schema import has_cbb_net, has_rating_sources
from .season_snapshot import season_snapshot
from .bracket_format import basketball_bracket_link
from .home_rankings import home_rankings_table, next_game_cell_html, postseason_next_games
from .legacy import PUBLIC_ORIGIN, checkpoint_url as _checkpoint_url, season_url as _season_url
from .nav_shell import THEME_TOGGLE, render_nav_shell
from .og_image import OG_HEIGHT, OG_WIDTH, og_image_url_for_db

_MISSING = "—"
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_MARGIN_ERROR = {"cfb": 15.0, "cbb": 11.0}
_STAR_AFTER_DIGIT = re.compile(r"(?<=\d)\*")
_RECORD_RE = re.compile(r"^(\d+)\s*[-–]\s*(\d+)(?:\s*[-–]\s*(\d+))?$")


def _win_probability(margin: float, *, sport_slug: str) -> float:
    """Variance-matched t(14) win probability matching cfb/win_probability.py."""
    sigma = _MARGIN_ERROR.get(sport_slug, 15.0)
    theta = atan(float(margin) / (sigma * sqrt(12 / 14) * sqrt(14)))
    sine, cosine = sin(theta), cos(theta)
    integral, half_integral = sine, 1.0
    for power in range(3, 14, 2):
        integral = (sine * cosine ** (power - 1) + (power - 1) * integral) / power
        half_integral *= (power - 1) / power
    return min(1.0, max(0.0, 0.5 + integral / (2 * half_integral)))


def _has_game_excitement(g: sqlite3.Row) -> bool:
    return bool(g["bev_html"] or g["aev_html"]) or g["bev"] is not None or g["aev"] is not None


def _game_bev_aev_cells(g: sqlite3.Row, sport_slug: str) -> tuple[str, str]:
    bev_c = g["bev_html"]
    aev_c = g["aev_html"]
    if not bev_c and g["bev"] is not None:
        from .render_excitement import format_bev_html
        bev_c = format_bev_html(float(g["bev"]), g["bev_basis"], sport_slug=sport_slug)
    if aev_c:
        aev_c = _STAR_AFTER_DIGIT.sub("", aev_c)
    elif g["aev"] is not None:
        from .render_excitement import format_aev_html
        aev_c = format_aev_html(float(g["aev"]), bool(g["aev_estimated"]), g["aev_evidence"], sport_slug=sport_slug)
    return bev_c or "&mdash;", aev_c or "&mdash;"


def _format_win_chance(handicap: Decimal | None, *, sport_slug: str) -> str:
    """Format a team handicap (negative when favored) as a whole percentage."""
    return _MISSING if handicap is None else f"{_win_probability(-float(handicap), sport_slug=sport_slug):.0%}"


def _project_record(record_text: str | None, probs: list[float], games_left: int) -> str | None:
    # A partial slate would make the season appear shorter than its schedule.
    if not record_text or len(probs) != games_left:
        return None
    match = _RECORD_RE.fullmatch(record_text.strip())
    if not match:
        return None
    w, l, t = (int(part or 0) for part in match.groups())
    wins = w + t / 2 + sum(probs)
    losses = l + t / 2 + sum(1.0 - p for p in probs)
    return f"{wins:.1f}–{losses:.1f}"


def _conference_slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def _conference_href(con: sqlite3.Connection, sport_slug: str, conf_name: str | None, year: int) -> str | None:
    if not conf_name or conf_name == _MISSING:
        return None
    slug = _conference_slug(conf_name)
    if not slug:
        return None
    return f"/{sport_slug}/conferences/{slug}/{year}"


@lru_cache(maxsize=8)
def _conference_paths_for_sport(con: sqlite3.Connection, sport_slug: str) -> set[str]:
    rows = con.execute(
        """
        SELECT DISTINCT r.conference, sn.year
        FROM rankings r
        JOIN checkpoints cp ON cp.checkpoint_id = r.checkpoint_id
        JOIN seasons sn ON sn.season_id = cp.season_id
        JOIN sports s ON s.sport_id = sn.sport_id
        WHERE s.slug = ? AND sn.is_ranked = 1
          AND cp.code = sn.latest_checkpoint
          AND r.conference != '' AND r.conference != '—'
        """,
        (sport_slug,),
    ).fetchall()
    return {f"/{sport_slug}/conferences/{_conference_slug(r['conference'])}/{r['year']}" for r in rows}


def _updated_time(value: str, label: str = "Updated") -> str:
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        return ""
    zone = ""
    if stamp.tzinfo:
        stamp = stamp.astimezone(timezone.utc)
        zone = " UTC"
    clock = "" if len(value) == 10 else f" · {stamp:%H:%M}{zone}"
    return (
        f'<time class="archive-date" datetime="{escape(value.replace(" ", "T"))}" '
        f'title="{escape(value)}">{escape(label)} {_MONTHS[stamp.month - 1]} {stamp.day}, {stamp.year}{clock}</time>'
    )


_FOOTBALL_MARK = re.compile(r"^(/cfb/assets/program-marks/)([0-9a-f]{64}\.png)$")


def mark_src(path: str, size: int) -> str:
    """Link the stored thumbnail that stays sharp at this display size in place of a 500-pixel original."""
    return _FOOTBALL_MARK.sub(rf"\g<1>{48 if size <= 24 else 128}/\g<2>", path, count=1)


def _mark_img(path: str | None, *, large: bool = False) -> str:
    if not path:
        return ""
    cls = "school-mark large" if large else "school-mark"
    size = 54 if large else 20
    src = escape(mark_src(path, size), quote=True)
    return f'<img class="{cls}" src="{src}" alt="" width="{size}" height="{size}" loading="lazy">'


# Rounded-up advances in hundredths of an em for the record book's PT Serif Bold.
# Size the whole title before first paint, including the mark and its margin.
_TITLE_WIDTHS = {
    char: width
    for width, chars in (
        (30, " .'"), (35, "ijl"), (40, "ftIJ()"), (45, "rs-"), (50, "c"),
        (55, "evyz"), (60, "abdgkoqxEFLS0123456789"), (65, "hnpuBCPZ–"),
        (70, "RTY"), (75, "ADGKOQUVX"), (80, "wHN"), (90, "&"), (95, "mM"),
    )
    for char in chars
}


def _team_heading(name: str, mark: str | None, season: str = "") -> str:
    prefix = f"{season} " if season else ""
    width = sum(_TITLE_WIDTHS.get(c, 105) for c in prefix + name) + (164 if mark else 0)
    return (
        f'<span data-program="{escape(name)}" class="team-title" style="--title-em:{width / 100:.2f}">'
        f'{escape(prefix)}{_mark_img(mark, large=True)}{escape(name)}</span>'
    )


def _team_label(
    name: str,
    href: str | None,
    mark_path: str | None,
    *,
    show_mark: bool = True,
) -> str:
    img = _mark_img(mark_path) if show_mark else ""
    label = escape(name)
    if href:
        return f'<a href="{escape(href)}">{img}{label}</a>'
    return f"<span data-school>{img}{label}</span>"


def _sports_nav(con: sqlite3.Connection) -> list[dict]:
    rows = con.execute("SELECT sport_id, slug, name, classification, current_season, updated_at FROM sports ORDER BY sport_id").fetchall()
    return [dict(r) for r in rows]


# The switch sits first in the body so a stored choice applies before the page paints. Without
# scripting the button stays hidden and the edition follows the system setting.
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


def _nav_dropdown(
    label: str,
    groups: list[tuple[str, list[tuple[str, str, str]]]],
    *,
    is_current_sport: bool,
    active: str,
) -> str:
    sections = []
    has_active = False
    for heading, items in groups:
        links = []
        for href, text, key in items:
            current = is_current_sport and key == active
            if current:
                has_active = True
            attr = ' aria-current="page"' if current else ""
            links.append(f'<a href="{href}"{attr}>{escape(text)}</a>')
        sections.append(
            f'<div class="nav-group"><span class="nav-group-label">{escape(heading)}</span>'
            f'{"".join(links)}</div>'
        )
    trigger_cls = "nav-trigger is-active" if has_active else "nav-trigger"
    return (
        '<details class="nav-menu" name="site-nav">'
        f'<summary class="{trigger_cls}">{escape(label)}</summary>'
        f'<div class="nav-dropdown">{"".join(sections)}</div>'
        "</details>"
    )


def render_masthead(con: sqlite3.Connection, *, sport_slug: str = "cfb", active: str = "") -> str:
    """Render the single shared clean-URL site masthead with per-sport dropdowns and mobile drawer."""
    return render_nav_shell(con, sport_slug=sport_slug, active=active, include_features=True)


def _versioned_asset(con: sqlite3.Connection, path: str) -> str:
    """Use the exported content digest when available, including for legacy asset URLs."""
    base = path.partition("?")[0]
    row = con.execute("SELECT value FROM meta WHERE key = ?", ("asset_hash:" + base,)).fetchone()
    return f"{base}?v={row[0]}" if row else path


SITE_NAME = "SportsRank"
# The only square site image in the repository. It is served at this path by the app and is large
# enough (180 × 180) for a "summary" card. Share cards keep their own per-game icons.
SHARE_IMAGE_PATH = "/apple-touch-icon.png"
DESCRIPTION_LIMIT = 160
SPORT_NAMES = {"cfb": "College football", "cbb": "Men’s college basketball"}


def plural(count: int, noun: str, plural_form: str = "") -> str:
    return f"{count:,} {noun if count == 1 else (plural_form or noun + 's')}"


def clip_description(text: str, limit: int = DESCRIPTION_LIMIT) -> str:
    """One line of plain text, cut at a word boundary to fit search-result snippets."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    cut = text[: limit - 1].rsplit(" ", 1)[0].rstrip(" ,;:·–—-")
    return cut + "…"


def json_ld_script(data: dict) -> str:
    """Embed structured data so no value can close the script element or open markup."""
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    text = text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    text = text.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    return f'<script type="application/ld+json">{text}</script>'


def breadcrumb_ld(crumbs) -> dict:
    return {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": i, "name": name, "item": PUBLIC_ORIGIN + path}
            for i, (path, name) in enumerate(crumbs, 1)
        ],
    }


def sport_crumbs(sport_slug: str, *rest: tuple[str, str]) -> list[tuple[str, str]]:
    return [(f"/{sport_slug}", SPORT_NAMES.get(sport_slug, sport_slug.upper())), *rest]


def social_meta(
    title: str,
    description: str,
    canonical_url: str,
    *,
    og_type: str = "website",
    image_path: str | None = None,
) -> str:
    """Open Graph and Twitter tags that repeat the page's own title, description and canonical URL."""
    dynamic = bool(image_path)
    image = PUBLIC_ORIGIN + (image_path or SHARE_IMAGE_PATH)
    width, height = (OG_WIDTH, OG_HEIGHT) if dynamic else (180, 180)
    card = "summary_large_image" if dynamic else "summary"
    return (
        f'<meta property="og:title" content="{escape(title)}">'
        f'<meta property="og:description" content="{escape(description)}">'
        f'<meta property="og:url" content="{escape(canonical_url)}">'
        f'<meta property="og:type" content="{escape(og_type)}">'
        f'<meta property="og:site_name" content="{SITE_NAME}">'
        f'<meta property="og:image" content="{escape(image)}">'
        f'<meta property="og:image:width" content="{width}"><meta property="og:image:height" content="{height}">'
        f'<meta property="og:image:alt" content="{escape(title if dynamic else SITE_NAME)}">'
        f'<meta name="twitter:card" content="{card}">'
        f'<meta name="twitter:title" content="{escape(title)}">'
        f'<meta name="twitter:description" content="{escape(description)}">'
        f'<meta name="twitter:image" content="{escape(image)}">'
    )


def _layout(
    con: sqlite3.Connection,
    title: str,
    body: str,
    *,
    active: str = "",
    body_class: str = "record-book",
    description: str = "",
    canonical_path: str = "",
    extra_css: tuple[str, ...] = (),
    extra_head: tuple[str, ...] = (),
    sortable: bool = False,
    footer: str = "",
    related_nav: list[tuple[str, str]] | None = None,
    sport_slug: str = "cfb",
    breadcrumbs: list[tuple[str, str]] | None = None,
    json_ld: tuple[dict, ...] = (),
    noindex: bool = False,
) -> str:
    css_links = "".join(
        f'<link rel="stylesheet" href="{escape(_versioned_asset(con, href))}">'
        for href in (*extra_css, "/cfb/assets/record-book.css")
    )
    metadata = ""
    description = clip_description(description) if description else ""
    if noindex:
        metadata += '<meta name="robots" content="noindex">'
    if description:
        metadata += f'<meta name="description" content="{escape(description)}">'
    if canonical_path and not noindex:
        canonical_url = PUBLIC_ORIGIN + canonical_path
        metadata += f'<link rel="canonical" href="{escape(canonical_url)}">'
        metadata += social_meta(
            title,
            description,
            canonical_url,
            image_path=og_image_url_for_db(con, canonical_path),
        )
        structured = list(json_ld)
        if breadcrumbs and len(breadcrumbs) > 1:
            structured.append(breadcrumb_ld(breadcrumbs))
        metadata += "".join(json_ld_script(data) for data in structured)
    head_extra = "".join(extra_head)
    if sortable:
        sorter = _versioned_asset(con, "/cfb/assets/sort-history.js")
        head_extra += f'<script src="{escape(sorter)}" defer></script>'
    related_html = ""
    if related_nav:
        links = " · ".join(f'<a href="{escape(href)}">{escape(label)}</a>' for href, label in related_nav)
        related_html = f'<nav class="archive-nav" aria-label="Related records">{links}</nav>'
    footer_html = f"<footer>{footer}</footer>" if footer else ""
    cls_attr = f' class="{escape(body_class)}"' if body_class else ""
    return (
        "<!doctype html>\n"
        f'<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{escape(title)}</title>{metadata}{css_links}{head_extra}</head>"
        f"<body{cls_attr}>"
        f"{render_masthead(con, sport_slug=sport_slug, active=active)}"
        f"{related_html}<main>{body}</main>{footer_html}</body></html>\n"
    )


def _excitement_url(sport_slug: str, year: int) -> str:
    return f"/cbb/seasons/{year}/excitement" if sport_slug == "cbb" else f"/cfb/{year}/excitement"


def _season_archive_html(sport_slug: str, seasons: list[sqlite3.Row]) -> str:
    decades: dict[int, list[str]] = defaultdict(list)
    for s in seasons:
        year = int(s["year"])
        if s["is_ranked"]:
            href = _season_url(sport_slug, year)
        else:
            href = _excitement_url(sport_slug, year)
        decades[year // 10 * 10].append(f'<a href="{href}">{escape(s["label"])}</a>')
    rows = "".join(
        f'<div><h3>{decade}s</h3><p>{" ".join(links)}</p></div>'
        for decade, links in decades.items()
    )
    return f'<section><h2>Season archive</h2><div class="year-archive">{rows}</div></section>'


def _game_score(game: sqlite3.Row, *, home_first: bool = False, missing: str = _MISSING) -> str:
    if game["status"] == "cancelled":
        return "Cancelled"
    home, away = game["home_score"], game["away_score"]
    if home is None or away is None:
        return missing
    return f"{home}–{away}" if home_first else f"{away}–{home}"


def _provisional_lines(con: sqlite3.Connection, season_id: int) -> dict[int, str]:
    """Unissued football handicaps for display and expected wins, never for grading."""
    current = con.execute(
        "SELECT cp.checkpoint_id,cp.code,s.home_advantage FROM seasons s JOIN sports p USING(sport_id) "
        "JOIN checkpoints cp ON cp.season_id=s.season_id AND cp.code=s.latest_checkpoint "
        "WHERE s.season_id=? AND p.slug='cfb' AND s.year=p.current_season AND NOT s.is_final", (season_id,),
    ).fetchone()
    if not current or current["code"] == "FINAL":
        return {}
    code = current["code"]
    through = int(code[1:]) if code.startswith("W") else -1
    ratings = dict(con.execute(
        "SELECT p.canonical_name,r.rating_num FROM rankings r JOIN programs p USING(program_id) "
        "WHERE r.checkpoint_id=?", (current["checkpoint_id"],),
    ))

    def rating(school, division):
        if school in ratings:
            return ratings[school]
        # Use the existing group estimates only for classified lower-division teams.
        if not division or division.lower() == "fbs":
            return None
        return -26. if division.lower() == "fcs" else -22.

    lines = {}
    for g in con.execute(
        "SELECT g.game_id,g.home_school,g.away_school,g.home_division,g.away_division,g.neutral_site,"
        "p.home_handicap FROM games g LEFT JOIN provisional_spreads p USING(game_id) "
        "WHERE g.season_id=? AND g.week>? AND g.home_handicap IS NULL AND g.status!='cancelled' "
        "AND g.home_score IS NULL AND g.away_score IS NULL", (season_id, through),
    ):
        if g["home_handicap"] is not None:
            lines[g["game_id"]] = g["home_handicap"]
            continue
        if g["home_school"] not in ratings and g["away_school"] not in ratings:
            continue
        home = rating(g["home_school"], g["home_division"])
        away = rating(g["away_school"], g["away_division"])
        if home is None or away is None:
            continue
        venue = 0 if g["neutral_site"] else current["home_advantage"]
        handicap = Decimal(str(away)) - Decimal(str(home)) - Decimal(str(venue))
        lines[g["game_id"]] = str(handicap.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    return lines


def game_name(game) -> str:
    """The provider's bowl or playoff title; releases before v12 and stored picks have none."""
    return (game["game_name"] or "") if "game_name" in game.keys() else ""


def _schedule_line(game: sqlite3.Row, provisional: dict[int, str]) -> str | None:
    line = game["home_handicap"]
    return line if line is not None else provisional.get(game["game_id"])


def _venue_points(neutral: bool, is_home: bool, home_advantage: float) -> float:
    return 0.0 if neutral else (home_advantage if is_home else -home_advantage)


def _basketball_estimates(con: sqlite3.Connection, team: sqlite3.Row, checkpoint: sqlite3.Row,
                          games: list[sqlite3.Row]) -> list[float]:
    """Price unissued regular-season games with the same court adjustment as /remaining."""
    teams = con.execute(
        "SELECT r.program_id, p.canonical_name, r.rating_num, COALESCE(h.points, ?) AS advantage "
        "FROM rankings r JOIN programs p USING(program_id) "
        "LEFT JOIN home_courts h ON h.program_id=r.program_id AND h.season_id=? "
        "WHERE r.checkpoint_id=?",
        (team["home_advantage"], team["season_id"], checkpoint["checkpoint_id"]),
    ).fetchall()
    by_id = {entry["program_id"]: entry for entry in teams}
    by_name = {entry["canonical_name"]: entry for entry in teams}
    own = by_id[team["program_id"]]
    estimates = []
    for game in games:
        at_home = game["home_program_id"] == team["program_id"]
        side = "away" if at_home else "home"
        pid = game[f"{side}_program_id"]
        opp = by_id.get(pid) if pid is not None else by_name.get(game[f"{side}_school"])
        if opp is not None:
            venue = _venue_points(game["neutral_site"], at_home, (own if at_home else opp)["advantage"])
            estimates.append(_win_probability(own["rating_num"] - opp["rating_num"] + venue, sport_slug="cbb"))
    return estimates


def _tier_note(games, provisional) -> str:
    if not provisional:
        return ""
    if any(g["game_id"] in provisional and g[side].lower() not in ("", "fbs")
           for g in games for side in ("home_division", "away_division")):
        return "Lower-division opponents use a group estimate."
    return ""


def archive_card_path(game: sqlite3.Row, sport: str, year: int) -> str:
    if "archive_game_id" in game.keys() and game["archive_game_id"] is not None:
        return f"/{sport}/picks/{year}/game-{game['archive_game_id']}"
    return ""


def game_card_path(game: sqlite3.Row, sport: str, year: int, *, provisional: bool = False) -> str:
    if game["pick_path"]:
        return game["pick_path"]
    return archive_card_path(game, sport, year) if game["home_handicap"] is not None or provisional else ""


def _home_game_html(
    school: str,
    g: sqlite3.Row,
    ranks: dict[str, int],
    team_links: dict[str, str],
    marks: dict[str, str],
    *,
    forecast_path: str | None = None,
    provisional: str | None = None,
) -> str:
    at_home = school == g["home_school"]
    opp = g["away_school"] if at_home else g["home_school"]
    site = "vs" if (at_home or g["neutral_site"]) else "@"
    div = (g["away_division"] if at_home else g["home_division"]) or ""
    opp_prefix = f"#{ranks[opp]} " if opp in ranks else ""
    if div.strip().casefold() == "fcs":
        opp_prefix = "(FCS) "
    neutral = " (neutral)" if g["neutral_site"] else ""
    opp_lbl = _team_label(opp, team_links.get(opp), marks.get(opp))
    matchup = f'<span class="home-opponent">{opp_prefix}{opp_lbl}{neutral}</span>'
    if g["status"] == "cancelled":
        matchup += " · Cancelled"
    outcome = ""
    if forecast_path is not None:
        handicap = g["home_handicap"] if provisional is None else provisional
        if handicap is None:
            value = '<span class="home-game-score" title="Spread unavailable">--</span>'
        else:
            h = Decimal(handicap)
            spread = h if at_home else h.copy_negate()
            line = format(spread.normalize(), "+f") if spread else "Pick’em"
            if forecast_path:
                aria = escape(f"{school} {line} against {opp}, open game card")
                line = f'<a class="share-spread" href="{escape(forecast_path)}" aria-label="{aria}">{line}</a>'
            value = f'<strong class="home-game-score">{line}</strong>'
    else:
        scored, allowed = (
            (g["home_score"], g["away_score"]) if at_home else (g["away_score"], g["home_score"])
        )
        if scored is None or allowed is None:
            value = '<span class="home-game-score">No final score</span>'
        else:
            letter, meaning = ("W", "Win") if scored > allowed else ("L", "Loss") if scored < allowed else ("T", "Tie")
            outcome = f'<abbr title="{meaning}">{letter}</abbr> '
            value = f'<strong class="home-game-score">{scored}–{allowed}</strong>'
    return f'<div class="home-game"><span>{outcome}{site}</span> {matchup} {value}</div>'


def _live_slate(con, season_id, cutoff):
    """Upcoming fixtures for the next seven Eastern dates, including unknown tipoffs today."""
    day = datetime.fromisoformat(cutoff).astimezone(ZoneInfo("America/New_York")).date()
    return con.execute("""
        SELECT * FROM games WHERE season_id=? AND home_score IS NULL AND game_date>=? AND game_date<?
        AND (date_only OR start_utc>?) ORDER BY start_utc,game_id
    """, (season_id, day.isoformat(), (day + timedelta(days=7)).isoformat(), cutoff)).fetchall()


def latest_week(con, season_id):
    return con.execute("""SELECT coalesce(max(sort_order),0) FROM checkpoints
        WHERE season_id=? AND code LIKE 'W%'""", (season_id,)).fetchone()[0]


def football_next_week(con: sqlite3.Connection, season_id: int, code: str) -> int | None:
    """The football week still to play after checkpoint `code`: the first week at preseason, none at FINAL."""
    if code == "PRESEASON":
        row = con.execute("SELECT MIN(week) FROM games WHERE season_id = ?", (season_id,)).fetchone()
        return int(row[0]) if row[0] is not None else None
    if code[:1] == "W" and code[1:].isdigit():
        return int(code[1:]) + 1
    return None


def _rankings_at_checkpoint(con: sqlite3.Connection, checkpoint: sqlite3.Row | None) -> dict[int, sqlite3.Row]:
    if checkpoint is None:
        return {}
    return {
        row["program_id"]: row
        for row in con.execute(
            "SELECT p.program_id, p.canonical_name, r.rank, r.rating FROM rankings r "
            "JOIN programs p ON p.program_id = r.program_id WHERE r.checkpoint_id = ?",
            (checkpoint["checkpoint_id"],),
        )
    }


def _home_rankings_html(
    con: sqlite3.Connection,
    sport_slug: str,
    season: sqlite3.Row,
) -> tuple[str, str]:
    """Render the latest checkpoint and its rankings for either sport's homepage."""
    season_id = int(season["season_id"])
    year = int(season["year"])
    cps = con.execute(
        "SELECT checkpoint_id, code, label, sort_order, cutoff_utc FROM checkpoints "
        "WHERE season_id = ? ORDER BY sort_order ASC",
        (season_id,),
    ).fetchall()
    if not cps:
        return "", ""

    latest_cp = cps[-1]
    key = latest_cp["code"]
    checkpoints = {c["code"]: c for c in cps}
    baseline_code = ranking_movement.baseline_checkpoint(sport_slug, key, checkpoints)
    baseline = checkpoints.get(baseline_code)
    prior = _rankings_at_checkpoint(con, baseline)

    entries = con.execute(
        "SELECT r.rank, r.rating, r.record_text, r.conference, "
        "p.program_id, p.slug, p.canonical_name, p.mark_path "
        "FROM rankings r JOIN programs p ON p.program_id = r.program_id "
        "WHERE r.checkpoint_id = ? ORDER BY r.rank ASC",
        (latest_cp["checkpoint_id"],),
    ).fetchall()
    current_ranks = {r["canonical_name"]: int(r["rank"]) for r in entries}
    team_links, marks = _season_team_directory(con, season_id)

    provisional = _provisional_lines(con, season_id) if sport_slug == "cfb" else {}
    if sport_slug == "cfb":
        next_week = football_next_week(con, season_id, key)
        if key == "FINAL":
            max_wk_r = con.execute(
                "SELECT MAX(week) FROM games WHERE season_id = ? AND home_score IS NOT NULL AND away_score IS NOT NULL",
                (season_id,),
            ).fetchone()
            last_week = int(max_wk_r[0]) if (max_wk_r and max_wk_r[0] is not None) else None
        elif key == "PRESEASON":
            last_week = None
        else:
            last_week = int(key[1:])
        pregame_cp = next(
            (c for c in reversed(cps) if last_week is not None and (c["code"] == "PRESEASON" or (c["code"].startswith("W") and int(c["code"][1:]) < last_week))),
            None,
        )
        empty_result = "No games yet" if key == "PRESEASON" else "Bye"
        empty_forecast = "Season complete" if key == "FINAL" else "Bye"
        forecast_link = ""
        if next_week is not None:
            has_next = con.execute(
                "SELECT 1 FROM games WHERE season_id = ? AND week = ? AND status != 'cancelled' "
                "AND home_score IS NULL AND away_score IS NULL LIMIT 1",
                (season_id, next_week),
            ).fetchone()
            if has_next:
                forecast_link = f'<p><a href="/cfb/{year}/w{next_week}/spreads">Week {next_week} forecasts</a></p>'
        edition = (
            "Final" if key == "FINAL"
            else "Preseason" if key == "PRESEASON"
            else f"Through Week {key[1:]}"
        )
    else:
        # CBB: ratings are issued at the start of a slate (week N -> forecasts for week N, results from week N-1)
        if key == "FINAL":
            max_wk_r = con.execute(
                "SELECT MAX(week) FROM games WHERE season_id = ? AND home_score IS NOT NULL AND away_score IS NOT NULL",
                (season_id,),
            ).fetchone()
            last_week = int(max_wk_r[0]) if (max_wk_r and max_wk_r[0] is not None) else None
            next_week = None
            result_week = last_week
            empty_result = "No game listed"
            empty_forecast = "Season complete"
            forecast_link = ""
        else:
            wk_cur = latest_week(con, season_id) if key == "LIVE" else int(key[1:]) if key.startswith("W") else 0
            last_week = wk_cur - 1 if wk_cur > 0 else None
            next_week = wk_cur
            result_week = wk_cur if key == "LIVE" else last_week
            empty_result = "No game listed" if wk_cur > 0 else "No games yet"
            empty_forecast = "No game listed"
            forecast_link = f'<p><a href="/cbb/current#forecasts">Week {wk_cur} forecasts</a></p>'
        pregame_code = ranking_movement.cbb_pregame_checkpoint(key, [c["code"] for c in cps], result_week)
        pregame_cp = next((c for c in cps if c["code"] == pregame_code), None) if pregame_code is not None else None
        dt_str = latest_cp["cutoff_utc"] or season["updated_at"]
        try:
            dt = datetime.fromisoformat(dt_str)
            edition = f"{season['model_version'] or 'CORS v1.1.0'} &middot; Rankings for {_MONTHS[dt.month - 1]} {dt.day}, {dt.year}"
        except ValueError:
            edition = latest_cp["label"]

    # Opponent ranks follow the game's pregame checkpoint even for season-long movement.
    pregame = prior if pregame_cp is baseline else _rankings_at_checkpoint(con, pregame_cp)
    pregame_ranks = {r["canonical_name"]: int(r["rank"]) for r in pregame.values()}
    games_by_wk_team: dict[tuple[int | None, str], list[sqlite3.Row]] = defaultdict(list)
    target_weeks = [w for w in (last_week, next_week) if w is not None]
    if key == "LIVE":
        last_week, next_week = None, wk_cur
        forecast_link = '<p><a href="/cbb/current#forecasts">Upcoming forecasts</a></p>'
        edition = "Live · " + edition
        for g in _live_slate(con, season_id, latest_cp["cutoff_utc"]):
            for team in (g["home_school"], g["away_school"]):
                games_by_wk_team[next_week, team].append(g)
        for g in con.execute("""SELECT * FROM games WHERE season_id=? AND home_score IS NOT NULL
                AND week=? ORDER BY start_utc,game_id""", (season_id, wk_cur)):
            for team in (g["home_school"], g["away_school"]):
                games_by_wk_team[last_week, team].append(g)
    elif target_weeks:
        placeholders = ",".join("?" for _ in target_weeks)
        g_rows = con.execute(
            f"SELECT * FROM games WHERE season_id = ? AND week IN ({placeholders}) ORDER BY game_id ASC",
            (season_id, *target_weeks),
        ).fetchall()
        for g in g_rows:
            wk = int(g["week"])
            if sport_slug == "cfb":
                is_up = wk == next_week and (g["home_score"] is None or g["away_score"] is None)
                if wk == last_week or is_up:
                    games_by_wk_team[(wk, g["home_school"])].append(g)
                    games_by_wk_team[(wk, g["away_school"])].append(g)
            else:
                forecast = wk == next_week and (g["home_handicap"] is not None or g["status"] == "cancelled")
                if forecast or (wk == last_week and g["home_score"] is not None):
                    games_by_wk_team[(wk, g["home_school"])].append(g)
                    games_by_wk_team[(wk, g["away_school"])].append(g)

    bowls = postseason_next_games(con, season_id, next_week) if sport_slug == "cfb" else {}
    rows = []
    for entry in entries:
        school = entry["canonical_name"]
        conf = entry["conference"] or ""
        if conf and conf != _MISSING:
            conf_html = f'<a href="/{sport_slug}/conferences/{_conference_slug(conf)}/{year}">{escape(conf)}</a>'
        else:
            conf_html = _MISSING
        previous = prior.get(entry["program_id"])
        rank_delta = ranking_movement.rank_change(entry["rank"], previous["rank"] if previous is not None else None)
        rating_delta = ranking_movement.delta_cors(entry["rating"], previous["rating"] if previous is not None else None)
        last_html = "".join(
            _home_game_html(school, g, pregame_ranks, team_links, marks)
            for g in games_by_wk_team[(last_week, school)]
        )
        next_html = "".join(
            _home_game_html(school, g, current_ranks, team_links, marks,
                            forecast_path=game_card_path(g, sport_slug, year, provisional=g["game_id"] in provisional),
                            provisional=provisional.get(g["game_id"]))
            for g in games_by_wk_team[(next_week, school)]
        )
        if not next_html and school in bowls:
            next_html = next_game_cell_html(bowls[school], school, year, current_ranks, team_links, marks)
        rows.append(
            f'<tr><td class="num">{entry["rank"]}</td>'
            f'<th scope="row">{_team_label(school, f"/{sport_slug}/teams/{entry["slug"]}/{year}", entry["mark_path"])}</th>'
            f'<td>{conf_html}</td>'
            f'{ranking_movement.movement_td(*rank_delta)}{ranking_movement.movement_td(*rating_delta)}'
            f'<td class="num">{escape(entry["record_text"])}</td>'
            f'<td class="num">{ranking_movement.format_rating(entry["rating"])}</td>'
            f'<td class="home-result">{last_html or empty_result}</td>'
            f'<td class="home-result">{next_html or empty_forecast}</td></tr>'
        )

    prior_label = ranking_movement.checkpoint_label(sport_slug, baseline_code) if baseline_code else None
    return edition, home_rankings_table(rows, forecast_link, baseline_label=prior_label,
                                        last_week=last_week, next_week=next_week, live=key == "LIVE", postseason=bool(bowls))


def _render_cfb_landing(con: sqlite3.Connection, *, is_root: bool) -> str | None:
    sport = con.execute("SELECT * FROM sports WHERE slug = 'cfb'").fetchone()
    if sport is None:
        return None
    seasons = con.execute(
        "SELECT * FROM seasons WHERE sport_id = ? ORDER BY year DESC", (sport["sport_id"],)
    ).fetchall()
    ranked = [s for s in seasons if s["is_ranked"]]
    if not ranked:
        return None
    latest = ranked[0]
    edition, rankings_html = _home_rankings_html(con, "cfb", latest)
    program_count = con.execute("SELECT COUNT(*) FROM programs WHERE sport_id = ?", (sport["sport_id"],)).fetchone()[0]
    has_cbb = con.execute("SELECT 1 FROM sports WHERE slug = 'cbb'").fetchone() is not None
    exc_prefix = "" if is_root else "/cfb"
    record_links = (
        f'<p><a href="/cfb/{latest["year"]}/spreads">Full-season CORS spreads</a> · '
        f'<a href="/cfb/{latest["year"]}/schedule">Full schedule</a> · '
        '<a href="/cfb/bowls">Bowl games</a></p>'
        f'<p><a href="/cfb/teams">College football team histories</a> ({program_count} programs)</p>'
        '<p><a href="/cfb/records">All-time season records</a></p>'
        '<p><a href="/cfb/movers">Biggest movers</a> · <a href="/cfb/remaining">Remaining schedules and projected records</a></p>'
        '<p><a href="/cfb/conferences">Conference histories</a></p>'
        '<p><a href="/cfb/playoff">College Football Playoff simulator</a></p>'
        '<p><a href="/cfb/history/champions">National champions</a></p>'
        '<p><a href="/cfb/history/last-place">Last-place finishers</a></p>'
        '<p><a href="/cfb/history/conference-honors">Best and worst conferences by year</a></p>'
        f'<p>All-time game excitement · <a href="{exc_prefix}/excitement/aev">AEV leaders</a>'
        f' · <a href="{exc_prefix}/excitement/bev">BEV leaders</a></p>'
        '<p><a href="/cfb/performance">Model performance</a></p>'
        + ('<h2>Basketball</h2><p><a href="/cbb">Men’s college basketball rankings</a> · <a href="/cbb/records">All-time season records</a> · <a href="/cbb/games">Impactful games</a> · <a href="/cbb/matchup">Matchup calculator</a> · <a href="/cbb/compare">Head-to-head</a></p>' if (is_root and has_cbb) else "")
    )
    body = (
        "<h1>College football rankings</h1>"
        f'<p class="edition">{escape(latest["label"])} {escape(sport["classification"])} &middot; {edition}</p>'
        '<div class="home-columns">'
        f'<section>{rankings_html}<p><a href="/cfb/{latest["year"]}">{escape(latest["label"])} FBS rankings and season archive</a></p></section>'
        f'<section><h2>Record book</h2>{record_links}</section></div>'
        + _season_archive_html("cfb", seasons)
    )
    title = "College Football Rankings & History | SportsRank"
    description = (f"{latest['label']} FBS CORS rankings, plus college football season standings and "
                   f"records for {plural(program_count, 'program')} by year.")
    if is_root and has_cbb:
        title = "College Football & Men’s Basketball Rankings | SportsRank"
        description = (f"{latest['label']} college football and current men’s basketball CORS rankings, "
                       "game forecasts, excitement scores and team records by season.")
    return _layout(
        con, title, body, active="" if is_root else "cfb", body_class="",
        description=description, canonical_path="/" if is_root else "/cfb", sortable=True,
        json_ld=(website_ld(),) if is_root else (),
    )


def website_ld() -> dict:
    return {
        "@context": "https://schema.org",
        "@type": "WebSite",
        "name": SITE_NAME,
        "url": PUBLIC_ORIGIN + "/",
        "potentialAction": {
            "@type": "SearchAction",
            "target": PUBLIC_ORIGIN + "/search?q={search_term_string}",
            "query-input": "required name=search_term_string",
        },
    }


def render_home(con: sqlite3.Connection) -> str:
    from .render_home import render_front_page

    front = render_front_page(con)
    if front is not None:
        return front
    html = _render_cfb_landing(con, is_root=True)
    if html is not None:
        return html
    cbb_html = render_sport_home(con, "cbb", is_root=True)
    return cbb_html or _layout(
        con, "SportsRank", "<h1>SportsRank</h1>", body_class="", canonical_path="/",
        description="SportsRank publishes CORS rankings and season records for college sports.",
        json_ld=(website_ld(),),
    )


def render_sport_home(con: sqlite3.Connection, sport_slug: str, *, is_root: bool = False) -> str | None:
    if sport_slug == "cfb":
        return _render_cfb_landing(con, is_root=is_root)
    sport = con.execute("SELECT * FROM sports WHERE slug = ?", (sport_slug,)).fetchone()
    if sport is None:
        return None
    seasons = con.execute(
        "SELECT * FROM seasons WHERE sport_id = ? AND is_ranked = 1 ORDER BY year DESC", (sport["sport_id"],)
    ).fetchall()
    if not seasons:
        return None
    latest = seasons[0]
    program_count = con.execute("SELECT COUNT(*) FROM programs WHERE sport_id = ?", (sport["sport_id"],)).fetchone()[0]
    edition, rankings_html = _home_rankings_html(con, sport_slug, latest)
    latest_ed = con.execute(
        "SELECT slug FROM editions WHERE sport_id = ? ORDER BY slug DESC LIMIT 1", (sport["sport_id"],)
    ).fetchone()
    has_tournaments = con.execute(
        "SELECT 1 FROM tournaments WHERE sport_id = ? LIMIT 1", (sport["sport_id"],)
    ).fetchone() is not None
    net = any(s["year"] == sport["current_season"] and has_cbb_net(con, s["season_id"]) for s in seasons)
    record_links = (
        f'<p><a href="/cbb/teams">Men’s college basketball team histories</a> ({program_count} programs)</p>'
        '<p><a href="/cbb/records">All-time season records</a></p>'
        '<p><a href="/cbb/movers">Biggest movers</a> · <a href="/cbb/remaining">Remaining schedule difficulty</a></p>'
        '<p><a href="/cbb/seasons">Season summaries</a></p>'
        '<p><a href="/cbb/conferences">Conference histories</a></p>'
        f'<p>{basketball_bracket_link(sport["current_season"])}</p>'
        f'<p><a href="/cbb/bubble">{sport["current_season"]} Bubble Watch</a></p>'
        '<p><a href="/cbb/history/champions">CORS national champions</a></p>'
        '<p><a href="/cbb/history/last-place">Last-place finishers</a></p>'
        '<p><a href="/cbb/history/conference-honors">Best and worst conferences by year</a></p>'
        '<p><a href="/cbb/history/ncaa-champions">NCAA tournament champions</a></p>'
        '<p id="forecasts"><a href="/cbb/current#forecasts">Game forecasts</a></p>'
        + ('<p><a href="/cbb/net">Estimated NET and quadrant records</a></p>' if net else "")
        + (f'<p><a href="/cbb/editions/{escape(latest_ed["slug"])}">Dated edition</a></p>' if latest_ed else "")
        + '<p>All-time game excitement · <a href="/cbb/excitement/aev">AEV leaders</a> · <a href="/cbb/excitement/bev">BEV leaders</a></p>'
        + ('<p><a href="/cbb/tournaments">March Madness picks and results</a></p>' if has_tournaments else "")
    )
    body = (
        f'<h1>{escape(sport["name"])} rankings</h1>'
        f'<p class="edition">{escape(latest["label"])} {escape(sport["classification"])} &middot; {edition}</p>'
        '<div class="home-columns basketball-home">'
        f'<section>{rankings_html}<p><a href="/cbb/seasons/{latest["year"]}">{escape(latest["label"])} Division I rankings and season archive</a></p></section>'
        f'<section><h2>Record book</h2>{record_links}</section></div>'
        + _season_archive_html("cbb", seasons)
    )
    return _layout(
        con, "Men’s College Basketball Rankings & History | SportsRank", body,
        active="cbb", body_class="", sport_slug="cbb", canonical_path="/" if is_root else "/cbb", sortable=True,
        description=(f"{latest['label']} men’s Division I CORS rankings, plus season standings and records "
                     f"for {plural(program_count, 'college basketball program')} by year."),
        json_ld=(website_ld(),) if is_root else (),
    )


def render_teams_index(con: sqlite3.Connection, sport_slug: str, q: str = "") -> str | None:
    from .archive_forms import field, form
    sport = con.execute("SELECT * FROM sports WHERE slug = ?", (sport_slug,)).fetchone()
    if sport is None:
        return None
    programs = con.execute(
        "SELECT slug, canonical_name, mark_path FROM programs WHERE sport_id = ? "
        "ORDER BY canonical_name COLLATE NOCASE ASC",
        (sport["sport_id"],),
    ).fetchall()
    items = "".join(
        f'<li>{_team_label(p["canonical_name"], f"/{sport_slug}/teams/{p["slug"]}", p["mark_path"])}</li>'
        for p in programs if q.casefold() in p["canonical_name"].casefold() or q == p["slug"]
    )
    heading = f'{sport["name"]} teams'
    controls = form(f"/{sport_slug}/teams", [field("q", "Program name", q)], "Find teams")
    results = f'<ul class="program-list">{items}</ul>' if items else "<p>No matching programs.</p>"
    body = f"<h1>{escape(heading)}</h1>{controls}{results}"
    footer = _updated_time(sport["updated_at"], "Rankings updated") if sport["updated_at"] else ""
    active = "teams" if sport_slug == "cfb" else sport_slug
    return _layout(
        con, f"{heading} and season records | SportsRank", body, active=active,
        footer=footer, sport_slug=sport_slug, canonical_path=f"/{sport_slug}/teams",
        description=f"Find {plural(len(programs), sport['name'].lower() + ' program')} and browse their season records, CORS rankings, and game results.",
        breadcrumbs=sport_crumbs(sport_slug, (f"/{sport_slug}/teams", "Teams")),
    )


def _rank_trend_svg(sport_slug: str, team_slug: str, final_ranks: list[tuple[int, int]]) -> str:
    if not final_ranks:
        return ""
    left, right, top, bottom = 39, 452, 13, 116
    first, last = final_ranks[0][0], final_ranks[-1][0]
    last_rank = max(5, max(rank for _, rank in final_ranks))

    def x(year: int) -> float:
        return (left + right) / 2 if first == last else left + (right - left) * (year - first) / (last - first)

    def y(rank: int) -> float:
        return top + (bottom - top) * (rank - 1) / (last_rank - 1)

    grid = []
    for rank in (1, (last_rank + 1) // 2, last_rank):
        h = y(rank)
        grid.append(
            f'<line x1="{left}" y1="{h:.2f}" x2="{right}" y2="{h:.2f}" stroke="currentColor" opacity=".2"/>'
            f'<text x="{left - 7}" y="{h + 4:.2f}" text-anchor="end">{rank}</text>'
        )
    years = [f'<text x="{x(yr):.2f}" y="136" text-anchor="middle">{yr}</text>' for yr in dict.fromkeys((first, last))]
    segments = [
        f'<line x1="{x(yr):.2f}" y1="{y(r):.2f}" x2="{x(nyr):.2f}" y2="{y(nr):.2f}"/>'
        for (yr, r), (nyr, nr) in zip(final_ranks, final_ranks[1:])
        if nyr == yr + 1
    ]
    dots = []
    for i, (yr, rank) in enumerate(final_ranks):
        cx, cy = x(yr), y(rank)
        start = max(cx - 12, (cx + x(final_ranks[i - 1][0])) / 2) if i else cx - 12
        end = min(cx + 12, (cx + x(final_ranks[i + 1][0])) / 2) if i + 1 < len(final_ranks) else cx + 12
        label = f"{yr} season, final rank {rank}"
        dots.append(
            f'<a href="/{sport_slug}/teams/{escape(team_slug)}/{yr}" aria-label="{label}">'
            f"<title>{label}</title>"
            f'<rect x="{start:.2f}" y="{cy - 12:.2f}" width="{end - start:.2f}" height="24" fill="transparent"/>'
            f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="2.5"/></a>'
        )
    return (
        '<figure class="rank-trend"><figcaption id="rank-trend-title">Final national rank</figcaption>'
        '<svg viewBox="0 0 480 142" width="100%" role="group" aria-labelledby="rank-trend-title" '
        'aria-describedby="rank-trend-description">'
        '<desc id="rank-trend-description">Gaps mark seasons without a final rank. See Season history for each rank.</desc>'
        '<g aria-hidden="true" fill="currentColor" font-size="12">'
        + "".join(grid + years)
        + '</g><g aria-hidden="true" stroke="currentColor" stroke-width="1.5">'
        + "".join(segments)
        + '</g><g fill="currentColor">'
        + "".join(dots)
        + "</g></svg></figure>\n"
    )


def program_history_rows(con: sqlite3.Connection, program_id: int) -> list[sqlite3.Row]:
    return con.execute(
        """
        SELECT
            sn.year, sn.label AS season_label, sn.updated_at, sn.latest_checkpoint,
            MIN(r.rank) AS best_rank,
            MAX(CASE WHEN cp.code = sn.latest_checkpoint THEN r.rank END) AS latest_rank,
            MAX(CASE WHEN cp.code = sn.latest_checkpoint THEN r.rating END) AS latest_rating,
            MAX(CASE WHEN cp.code = sn.latest_checkpoint THEN r.rating_num END) AS latest_rating_num,
            MAX(CASE WHEN cp.code = sn.latest_checkpoint THEN r.record_text END) AS latest_record,
            MAX(CASE WHEN cp.code = sn.latest_checkpoint THEN r.conference END) AS latest_conf,
            MAX(CASE WHEN cp.code = sn.latest_checkpoint THEN cp.label END) AS latest_cp_label,
            MAX(CASE WHEN cp.code = 'FINAL' THEN r.rank END) AS final_rank
        FROM rankings r
        JOIN checkpoints cp ON cp.checkpoint_id = r.checkpoint_id
        JOIN seasons sn ON sn.season_id = cp.season_id
        WHERE r.program_id = ?
        GROUP BY sn.season_id
        ORDER BY sn.year DESC
        """,
        (program_id,),
    ).fetchall()


def render_program_history(con: sqlite3.Connection, sport_slug: str, team_slug: str) -> str | None:
    row = con.execute(
        "SELECT p.*, s.name AS sport_name FROM programs p "
        "JOIN sports s ON s.sport_id = p.sport_id WHERE s.slug = ? AND p.slug = ?",
        (sport_slug, team_slug),
    ).fetchone()
    if row is None:
        return None
    history_rows = program_history_rows(con, row["program_id"])
    final_ranks = [(int(h["year"]), int(h["final_rank"])) for h in reversed(history_rows) if h["final_rank"] is not None]
    svg = _rank_trend_svg(sport_slug, team_slug, final_ranks)

    best_cps_rows = con.execute(
        """
        SELECT sn.year, cp.code, cp.label, cp.sort_order, r.rank
        FROM rankings r
        JOIN checkpoints cp ON cp.checkpoint_id = r.checkpoint_id
        JOIN seasons sn ON sn.season_id = cp.season_id
        WHERE r.program_id = ?
        ORDER BY sn.year DESC, cp.sort_order ASC
        """,
        (row["program_id"],),
    ).fetchall()
    best_cps_by_year: dict[int, list[tuple[str, str]]] = defaultdict(list)
    best_rank_by_year = {int(h["year"]): int(h["best_rank"]) for h in history_rows}
    for b in best_cps_rows:
        yr = int(b["year"])
        if int(b["rank"]) == best_rank_by_year.get(yr):
            best_cps_by_year[yr].append((b["code"], b["label"]))

    conf_pages = _conference_paths_for_sport(con, sport_slug)

    tr_list = []
    for h in history_rows:
        yr = int(h["year"])
        cp_code = h["latest_checkpoint"] or ""
        cp_label = h["latest_cp_label"] or cp_code
        as_of = f"Through {cp_label}" if cp_code.startswith("W") else cp_label
        best_rank = h["best_rank"]
        best_cps = best_cps_by_year.get(yr, [])
        if best_cps:
            first_code, first_label = best_cps[0]
            best_href = _checkpoint_url(sport_slug, yr, first_code)
            rank_label = f'{h["season_label"]} best rank {best_rank}'
            if len(best_cps) == 1:
                b_title = first_label
                b_aria = f"{rank_label}, {first_label}"
            else:
                b_title = f"First reached {first_label}"
                b_aria = f"{rank_label}, first reached {first_label}"
            best_html = (
                f'<a href="{escape(best_href)}" title="{escape(b_title)}" '
                f'aria-label="{escape(b_aria)}">{best_rank}</a>'
            )
        else:
            best_html = str(best_rank)

        conf = h["latest_conf"] or ""
        if conf and conf != _MISSING:
            c_path = f"/{sport_slug}/conferences/{_conference_slug(conf)}/{yr}"
            conf_html = f'<a href="{escape(c_path)}">{escape(conf)}</a>' if c_path in conf_pages else escape(conf)
        else:
            conf_html = _MISSING

        tr_list.append(
            f'<tr><th scope="row"><a href="/{sport_slug}/teams/{escape(team_slug)}/{yr}">{escape(h["season_label"])}</a></th>'
            f"<td>{escape(as_of)}</td>"
            f'<td class="num">{h["latest_rank"] if h["latest_rank"] is not None else _MISSING}</td>'
            f'<td class="num">{escape(h["latest_rating"]) if h["latest_rating"] is not None else _MISSING}</td>'
            f'<td class="num">{best_html}</td>'
            f'<td class="num">{escape(h["latest_record"]) if h["latest_record"] is not None else _MISSING}</td>'
            f"<td>{conf_html}</td></tr>"
        )
    table = (
        '<div class="table-scroll" role="region" aria-label="Season history" tabindex="0">'
        "<table><caption>Season history</caption><thead><tr>"
        '<th scope="col">Season</th><th scope="col">As of</th><th scope="col">National rank</th>'
        '<th scope="col">CORS rating</th><th scope="col">Best rank</th>'
        '<th scope="col">Record</th><th scope="col">Conference</th>'
        f'</tr></thead><tbody>{"".join(tr_list)}</tbody></table></div>'
    )

    heading = _team_heading(row["canonical_name"], row["mark_path"])
    sport_noun = "football" if sport_slug == "cfb" else "basketball"
    footer = _updated_time(history_rows[0]["updated_at"], "Rankings updated") if history_rows and history_rows[0]["updated_at"] else ""
    active = "teams" if sport_slug == "cfb" else sport_slug
    from .render_home_advantage import career_venue_summary
    venue_summary = career_venue_summary(con, sport_slug, row["program_id"])
    from .double_index import double_school_link, sister_program_link
    related: list[tuple[str, str]] = []
    if sister := sister_program_link(con, sport_slug, int(row["program_id"])):
        related.append(sister)
    if double_link := double_school_link(con, sport_slug, int(row["program_id"])):
        related.append(double_link)
    from .team_file import render_history_file
    history_file = render_history_file(
        con, sport_slug, int(row["program_id"]), canonical_url=f"{PUBLIC_ORIGIN}/{sport_slug}/teams/{team_slug}",
        school_name=row["canonical_name"], mark_path=row["mark_path"] or "",
    )
    from .render_my_teams import follow_script, follow_team_button
    return _layout(
        con,
        f'{row["canonical_name"]} {sport_noun} record by year | SportsRank',
        f'<div class="team-heading"><h1>{heading} {sport_noun} season records</h1>'
        f'{follow_team_button(sport_slug, team_slug, row["canonical_name"])}</div>'
        f'<p><a href="/{sport_slug}/compare?a={escape(team_slug)}">Compare with another program</a></p>{history_file}{venue_summary}{svg}{table}',
        active="teams",
        footer=footer,
        extra_head=(*(_file_card_head(con) if history_file else ()), follow_script(con)),
        related_nav=related or None,
        sport_slug=sport_slug,
        sortable=True,
        canonical_path=f"/{sport_slug}/teams/{team_slug}",
        description=_program_history_description(row["canonical_name"], sport_noun, history_rows),
        breadcrumbs=sport_crumbs(
            sport_slug, (f"/{sport_slug}/teams", "Teams"), (f"/{sport_slug}/teams/{team_slug}", row["canonical_name"])
        ),
    )


def _program_history_description(school: str, sport_noun: str, history_rows: list[sqlite3.Row]) -> str:
    if not history_rows:
        return f"{school} {sport_noun} records, CORS ranks and links to individual seasons."
    years = [int(h["year"]) for h in history_rows]
    span = f"{min(years)}–{max(years)}" if min(years) != max(years) else str(years[0])
    count = len(years)
    text = f"{school} {sport_noun} season records and CORS ranks, {span} ({count} season{'s' if count != 1 else ''})."
    finals = [int(h["final_rank"]) for h in history_rows if h["final_rank"] is not None]
    if finals:
        best = min(finals)
        times = finals.count(best)
        text += f" Best final rank: #{best}" + (f" ({times} times)." if times > 1 else ".")
    return text


@lru_cache(maxsize=256)
def _season_team_directory(con: sqlite3.Connection, season_id: int):
    """Map schools to the most specific existing review, keeping unranked opponents' marks."""
    season = con.execute(
        "SELECT sport_id, slug, year FROM seasons JOIN sports USING(sport_id) WHERE season_id=?",
        (season_id,),
    ).fetchone()
    all_slugs, marks = _school_directory(con, season["sport_id"])
    ranked = {
        r[0] for r in con.execute(
            "SELECT DISTINCT p.canonical_name FROM rankings r JOIN checkpoints cp USING(checkpoint_id) "
            "JOIN programs p USING(program_id) WHERE cp.season_id=?",
            (season_id,),
        )
    }
    base = f"/{season['slug']}/teams/"
    suffix = f"/{season['year']}"
    links = {name: base + slug + (suffix if name in ranked else "") for name, slug in all_slugs.items()}
    return links, marks


@lru_cache(maxsize=8)
def _school_directory(con: sqlite3.Connection, sport_id: int):
    all_slugs = {
        r["canonical_name"]: r["slug"]
        for r in con.execute("SELECT canonical_name, slug FROM programs WHERE sport_id = ?", (sport_id,)).fetchall()
    }
    marks = {
        r["school_name"]: r["mark_path"]
        for r in con.execute("SELECT school_name, mark_path FROM school_marks WHERE sport_id = ?", (sport_id,)).fetchall()
    }

    return all_slugs, marks


def _schedule_order(game: sqlite3.Row) -> tuple[bool, str, bool, float, int]:
    """Order by Eastern day, putting unknown times after that day's timed games."""
    day = game["game_date"][:10]
    try:
        start = datetime.fromisoformat(game["start_utc"])
    except ValueError:
        start = None
    if start is not None and start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    if start is not None and (not day or not game["date_only"]):
        day = start.astimezone(ZoneInfo("America/New_York")).date().isoformat()
    timed = start is not None and not game["date_only"]
    return (not day, day, not timed, start.timestamp() if timed else 0, game["game_id"])


def _own_rating_change(game: sqlite3.Row, program_id: int) -> str:
    """The team's own CORS change from one completed game, rounded as the rankings show it."""
    delta = game["home_cors_delta"] if game["home_program_id"] == program_id else game["away_cors_delta"]
    return _MISSING if delta is None else ranking_movement.delta_cors(delta, 0)[0]


def _utc_time(value: str) -> datetime | None:
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _latest_cutoff_day(cps: list[sqlite3.Row]) -> str | None:
    """The Eastern date of the newest ranking's cutoff, or None when no checkpoint has one."""
    cutoffs = [
        moment for c in cps
        if c["code"] != "FINAL" and c["cutoff_utc"] and (moment := _utc_time(c["cutoff_utc"])) is not None
    ]
    return max(cutoffs).astimezone(ZoneInfo("America/New_York")).date().isoformat() if cutoffs else None


# A basketball weekly ranking takes in games that started at least six hours
# before its cutoff. The live ranking takes in every game that started before its cutoff.
_CBB_WEEKLY_LAG = timedelta(hours=6)


def _cbb_counted(game: sqlite3.Row, checkpoint: sqlite3.Row) -> bool | None:
    """Whether a basketball checkpoint has taken in a game, or None when either time is unknown."""
    if checkpoint["code"] == "FINAL":
        return True
    start = None if game["date_only"] else _utc_time(game["start_utc"])
    cutoff = _utc_time(checkpoint["cutoff_utc"])
    if start is None or cutoff is None:
        return None
    return start < cutoff if checkpoint["code"] == "LIVE" else start + _CBB_WEEKLY_LAG < cutoff


def _movement_games(
    sport_slug: str, games: list[sqlite3.Row], baseline: sqlite3.Row, latest: sqlite3.Row, live_week: int
) -> list[sqlite3.Row]:
    """Completed games that the latest checkpoint has taken in since the baseline.

    Football week N results enter Week N. Basketball goes by start time against
    each checkpoint's cutoff, since a late-night game can miss the next weekly
    ranking. Without those times, basketball Week N is taken as issued before
    week N is played, so its results enter Week N + 1, or Live for the current week.
    """
    first = -1 if baseline["code"] == "PRESEASON" else int(baseline["code"][1:])
    if latest["code"] == "FINAL":
        last = None
    elif latest["code"] == "LIVE":
        last = live_week + 1
    else:
        last = int(latest["code"][1:])

    def in_window(g: sqlite3.Row) -> bool:
        week = int(g["week"])
        if sport_slug == "cfb":
            return first < week and (last is None or week <= last)
        after, through = _cbb_counted(g, baseline), _cbb_counted(g, latest)
        if after is None or through is None:
            return first <= week and (last is None or week < last)
        return through and not after

    return sorted(
        (
            g for g in games
            if g["status"] != "cancelled" and g["home_score"] is not None and g["away_score"] is not None
            and in_window(g)
        ),
        key=_schedule_order,
    )


def _team_movement_html(
    sport_slug: str,
    school: str,
    program_id: int,
    cps: list[sqlite3.Row],
    games: list[sqlite3.Row],
) -> str:
    """Explain the move from the rankings' comparison checkpoint to the latest one."""
    if not cps:
        return ""
    latest = cps[-1]
    codes = [c["code"] for c in cps]
    baseline_code = ranking_movement.baseline_checkpoint(sport_slug, latest["code"], codes)
    if baseline_code is None or latest["rank"] is None or latest["code"] in ("PRESEASON", "FINAL"):
        return ""
    baseline = cps[codes.index(baseline_code)]
    weekly = [int(code[1:]) for code in codes if code.startswith("W") and code[1:].isdigit()]
    played = _movement_games(sport_slug, games, baseline, latest, max(weekly, default=0))

    name = escape(school)
    since = escape(baseline["label"])
    until = "the live ranking" if latest["code"] == "LIVE" else escape(latest["label"])
    rank, rating = latest["rank"], escape(latest["rating"])
    if baseline["rank"] is None:
        summary = (
            f"{name} entered the rankings at No. {rank} with a CORS rating of {rating}; "
            f"it was not ranked in {since}."
        )
    else:
        rank_text = ranking_movement.rank_change(rank, baseline["rank"])[0]
        total = ranking_movement.delta_cors(latest["rating"], baseline["rating"])[0]
        prior_rating = escape(baseline["rating"])
        if rank == baseline["rank"]:
            rank_part = f"held at No. {rank}"
        else:
            verb = "rose" if rank < baseline["rank"] else "fell"
            rank_part = f"{verb} from No. {baseline['rank']} to No. {rank} ({rank_text})"
        if total == "0.00":
            rating_part = (
                f"its CORS rating stayed at {rating}" if rating == prior_rating
                else f"its CORS rating went from {prior_rating} to {rating} (0.00)"
            )
        else:
            verb = "rose" if total.startswith("+") else "fell"
            rating_part = f"its CORS rating {verb} from {prior_rating} to {rating} ({total})"
        summary = f"From {since} to {until}, {name} {rank_part} and {rating_part}."

    # The part of the move that the team's own games do not explain. It covers
    # both the new ratings of past opponents and any shift of the whole scale.
    source = "updates to opponents’ ratings and the overall rating scale"
    parts = [f"<p>{summary}</p>"]
    if not played:
        if baseline["rank"] is not None and total != "0.00":
            parts.append(f"<p>{name} did not play in that time, so all of its rating change came from {source}.</p>")
        else:
            parts.append(f"<p>{name} did not play in that time.</p>")
    else:
        items = []
        explained = Decimal(0)
        recorded = 0
        for g in played:
            at_home = g["home_program_id"] == program_id
            team_score, opp_score = (g["home_score"], g["away_score"]) if at_home else (g["away_score"], g["home_score"])
            result = "Won" if team_score > opp_score else "Lost" if team_score < opp_score else "Tied"
            where = "at" if not at_home and not g["neutral_site"] else "vs"
            opponent = escape(g["away_school"] if at_home else g["home_school"])
            change = _own_rating_change(g, program_id)
            if change == _MISSING:
                value = "no rating change recorded"
            else:
                explained += Decimal(change)
                recorded += 1
                value = f'<span class="team-movement-change">{change}</span>'
            items.append(f"<li>{result} {team_score}–{opp_score} {where} {opponent}: {value}</li>")
        parts.append(f'<p>Rating change from each game since {since}:</p><ul>{"".join(items)}</ul>')
        if baseline["rank"] is not None:
            rest = Decimal(total) - explained
            if not recorded and rest:
                unrecorded = "That game has no" if len(played) == 1 else "None of these games has a"
                parts.append(f"<p>{unrecorded} recorded rating change, so all of the {rest:+.2f} came from {source}.</p>")
            elif rest and total == "0.00":
                changes = "The game’s change was" if recorded == 1 else "The game changes were"
                parts.append(f"<p>{changes} offset by {rest:+.2f} from {source}.</p>")
            elif rest:
                parts.append(f"<p>The other {rest:+.2f} came from {source}.</p>")
    if baseline["rank"] is not None and total == "0.00" and rank != baseline["rank"]:
        parts.append("<p>With its rating unchanged, the move in rank came from other teams’ ratings changing around it.</p>")

    return (
        '<section class="team-movement" aria-labelledby="latest-movement">'
        f'<h2 id="latest-movement">Latest movement</h2>{"".join(parts)}</section>'
    )


def render_program_season(con: sqlite3.Connection, sport_slug: str, team_slug: str, year: int) -> str | None:
    row = con.execute(
        "SELECT p.*, s.sport_id, sn.season_id, sn.label AS season_label, sn.updated_at, "
        "sn.is_final, sn.latest_checkpoint, sn.has_excitement, sn.home_advantage, s.current_season "
        "FROM programs p "
        "JOIN sports s ON s.sport_id = p.sport_id "
        "JOIN seasons sn ON sn.sport_id = s.sport_id AND sn.year = ? "
        "WHERE s.slug = ? AND p.slug = ?",
        (year, sport_slug, team_slug),
    ).fetchone()
    if row is None:
        return None

    school = row["canonical_name"]
    season_id = row["season_id"]
    program_id = row["program_id"]
    is_final = bool(row["is_final"])

    # Checkpoints and this team's standings
    cps = con.execute(
        "SELECT cp.checkpoint_id, cp.code, cp.label, cp.sort_order, cp.cutoff_utc, "
        "r.rank, r.rating, r.record_text, r.conference "
        "FROM checkpoints cp LEFT JOIN rankings r ON r.checkpoint_id = cp.checkpoint_id AND r.program_id = ? "
        "WHERE cp.season_id = ? ORDER BY cp.sort_order ASC",
        (program_id, season_id),
    ).fetchall()
    if not any(c["rank"] is not None for c in cps):
        return None

    team_links, marks = _season_team_directory(con, season_id)

    games = con.execute(
        "SELECT * FROM games WHERE season_id = ? AND (home_program_id = ? OR away_program_id = ?) "
        "ORDER BY week ASC, game_id ASC",
        (season_id, program_id, program_id),
    ).fetchall()
    games_by_week: dict[int, list[sqlite3.Row]] = defaultdict(list)
    for g in games:
        games_by_week[int(g["week"])].append(g)
    provisional = _provisional_lines(con, season_id) if sport_slug == "cfb" else {}

    cp_map = {c["code"]: c for c in cps}
    weeks = sorted({int(c["code"][1:]) for c in cps if c["code"].startswith("W")} | set(games_by_week.keys()))
    ordered_codes = []
    if "PRESEASON" in cp_map:
        ordered_codes.append("PRESEASON")
    ordered_codes.extend(f"W{w}" for w in weeks)
    if "LIVE" in cp_map:
        # Basketball's daily ranking follows the newest weekly ranking, or the
        # preseason before there is one, ahead of weeks still to come.
        ranked_weeks = [w for w in weeks if f"W{w}" in cp_map]
        after = ordered_codes.index(f"W{ranked_weeks[-1]}") + 1 if ranked_weeks else int("PRESEASON" in cp_map)
        ordered_codes.insert(after, "LIVE")
    if "FINAL" in cp_map:
        ordered_codes.append("FINAL")

    through_week: int | None = None
    if not is_final:
        w_nums = [int(c["code"][1:]) for c in cps if c["code"].startswith("W")]
        through_week = max(w_nums, default=-1)
    # Football Week N includes week N results. Basketball Week N is issued
    # before week N is played, so that week's unplayed games are still ahead.
    first_upcoming_week = (through_week if through_week is not None else 0) + (sport_slug == "cfb")
    # A basketball game dated before the newest ranking's day that still has no
    # score was not played as listed (a bracket placeholder or a postponement).
    stale_before = _latest_cutoff_day(cps) if sport_slug == "cbb" and not is_final else None

    def _unplayed(g: sqlite3.Row) -> bool:
        return g["status"] != "cancelled" and g["home_score"] is None and g["away_score"] is None

    def _is_stale(g: sqlite3.Row) -> bool:
        day = _schedule_order(g)[1]
        return stale_before is not None and _unplayed(g) and bool(day) and day < stale_before

    def _is_upcoming(g: sqlite3.Row) -> bool:
        return (
            through_week is not None
            and int(g["week"]) >= first_upcoming_week
            and _unplayed(g)
            and not _is_stale(g)
        )

    has_upcoming = any(_is_upcoming(g) for g in games)
    has_excitement = bool(row["has_excitement"]) or any(_has_game_excitement(g) for g in games)
    has_rating_change = any(g["home_cors_delta"] is not None or g["away_cors_delta"] is not None for g in games)

    net_quadrants, net_credits = None, {}
    if sport_slug == "cbb" and has_cbb_net(con, season_id):
        from .render_net import schedule_net
        from .team_sheets import format_wab
        net_quadrants, net_credits = schedule_net(con, season_id, program_id, games)

    # Projected season record (expected wins & losses) for active seasons
    latest_cp = cp_map.get(row["latest_checkpoint"])
    if latest_cp is None or latest_cp["rank"] is None:
        latest_cp = next((c for c in reversed(cps) if c["rank"] is not None), None)
    projection: str | None = None
    rem_probs: list[float] = []
    remaining = [g for g in games if not g["postseason"] and _is_upcoming(g)]
    active = (not is_final and year == row["current_season"] and latest_cp is not None
              and latest_cp["code"] == row["latest_checkpoint"] and latest_cp["code"] != "FINAL")
    if not is_final and latest_cp is not None:
        unissued = []
        for g in remaining:
            line = _schedule_line(g, provisional)
            at_home = g["home_program_id"] == program_id
            if line is not None:
                home_prob = _win_probability(-float(line), sport_slug=sport_slug)
                rem_probs.append(home_prob if at_home else 1.0 - home_prob)
            else:
                unissued.append(g)
        if active and sport_slug == "cbb" and unissued:
            rem_probs.extend(_basketball_estimates(con, row, latest_cp, unissued))
        projection = _project_record(latest_cp["record_text"], rem_probs, len(remaining))

    next_game = ""
    anchor = ' id="remaining-schedule"'

    def _row_start(upcoming: bool) -> str:
        nonlocal anchor
        if upcoming and anchor:
            start = f"<tr{anchor}>"
            anchor = ""
            return start
        return "<tr>"

    groups = []
    for code in ordered_codes:
        cp = cp_map.get(code)
        wk_games = games_by_week.get(int(code[1:]), []) if code.startswith("W") else []
        span = f' rowspan="{len(wk_games)}"' if len(wk_games) > 1 else ""
        cp_label = cp["label"] if cp else (f"Week {code[1:]}" if code.startswith("W") else code.title())
        rank_s = str(cp["rank"]) if (cp and cp["rank"] is not None) else _MISSING
        rating_s = escape(cp["rating"]) if (cp and cp["rating"] is not None) else _MISSING
        rec_s = escape(cp["record_text"]) if (cp and cp["record_text"] is not None) else _MISSING

        if wk_games:
            game_rows = []
            for g in sorted(wk_games, key=_schedule_order):
                upcoming = _is_upcoming(g)
                at_home = g["home_program_id"] == program_id
                opp = g["away_school"] if at_home else g["home_school"]
                side = "Neutral" if g["neutral_site"] else ("Home" if at_home else "Away")
                score_s = "No result" if _is_stale(g) else _game_score(g, home_first=at_home)
                handicap: Decimal | None = None
                spread_s = _MISSING
                line = _schedule_line(g, provisional)
                is_provisional = g["game_id"] in provisional
                if line is not None:
                    h = Decimal(line)
                    handicap = h if at_home else h.copy_negate()
                    spread_s = format(handicap, "+f") if handicap else format(handicap.copy_abs(), "f")
                    if path := game_card_path(g, sport_slug, year, provisional=is_provisional):
                        spread_s = f'<a class="share-spread" href="{escape(path)}">{spread_s}</a>'
                opp_html = _team_label(opp, team_links.get(opp), marks.get(opp))
                if g["tipoff_label"]:
                    opp_html += f' <br><small>{escape(g["tipoff_label"])}</small>'
                cells = f'<td>{opp_html}</td><td>{side}</td><td class="num">{spread_s}</td>'
                if has_upcoming:
                    chance = _format_win_chance(handicap, sport_slug=sport_slug) if upcoming else _MISSING
                    cells += f'<td class="num">{chance}</td>'
                    if sport_slug == "cfb" and upcoming and not next_game:
                        next_game = (
                            f'<p>Week {g["week"]} · {side}<strong>{opp_html}</strong></p>'
                            f'<p>CORS spread<strong>{spread_s}</strong></p>'
                            f'<p>Win chance<strong>{chance}</strong></p>'
                        )
                cells += f'<td class="num">{score_s}</td>'
                if net_quadrants is not None:
                    quad = net_quadrants.get(g["game_id"])
                    cells += f'<td class="num">{f"Q{quad}" if quad else _MISSING}</td>'
                if net_credits:
                    credit = net_credits.get(g["game_id"])
                    cells += f'<td class="num">{_MISSING if credit is None else format_wab(credit)}</td>'
                if has_rating_change:
                    cells += f'<td class="num">{_own_rating_change(g, program_id)}</td>'
                if has_excitement:
                    bev_cell, aev_cell = _game_bev_aev_cells(g, sport_slug)
                    cells += f'<td class="num">{bev_cell}</td><td class="num">{aev_cell}</td>'
                game_rows.append((_row_start(upcoming), cells))
        else:
            opp_label = "No game listed" if code.startswith("W") else _MISSING
            extra_dashes = (3 + has_upcoming + (net_quadrants is not None) + bool(net_credits) + has_rating_change
                            + (2 if has_excitement else 0))
            game_rows = [("<tr>", f"<td>{opp_label}</td>" + f"<td>{_MISSING}</td>" * extra_dashes)]

        groups.append(
            f'<tbody>{game_rows[0][0]}<th scope="rowgroup"{span}>{escape(cp_label)}</th>'
            f'<td class="num"{span}>{rank_s}</td><td class="num"{span}>{rating_s}</td>'
            f'<td{span}>{rec_s}</td>{game_rows[0][1]}</tr>'
            + "".join(f"{start}{cell}</tr>" for start, cell in game_rows[1:])
            + "</tbody>"
        )

    headers = [
        '<th scope="col">Week</th>',
        '<th scope="col">National rank</th>',
        '<th scope="col">CORS rating</th>',
        '<th scope="col">Record</th>',
        '<th scope="col">Opponent</th>',
        '<th scope="col">Site</th>',
        '<th scope="col">CORS spread <small>Negative if favored</small></th>',
    ]
    if has_upcoming:
        headers.append('<th scope="col">Win chance</th>')
    headers.append(f'<th scope="col">Score <small>{escape(school)} first</small></th>')
    if net_quadrants is not None:
        headers.append('<th scope="col">Quad <small>Estimated NET</small></th>')
    if net_credits:
        headers.append('<th scope="col">Est. WAB <small>From this game</small></th>')
    if has_rating_change:
        headers.append('<th scope="col">Rating change <small>CORS from this game</small></th>')
    if has_excitement:
        headers.append('<th scope="col">BEV <small>Pregame appeal</small></th>')
        headers.append('<th scope="col">AEV <small>Postgame drama</small></th>')

    log = (
        '<div class="table-scroll" role="region" aria-label="Rankings and games" tabindex="0">'
        '<table aria-label="Rankings and games"><thead><tr>'
        + "".join(headers)
        + f'</tr></thead>{"".join(groups)}</table></div>'
    )
    team_sheet = _cbb_team_sheet_html(con, team_slug, year) if (sport_slug == "cbb" and not is_final) else ""
    if sport_slug == "cbb" and has_cbb_net(con, season_id):
        from .render_net import team_net_html
        team_sheet += team_net_html(con, season_id, program_id, year)
    # Completed seasons compare the final ranking with the preseason; the log already tells that story.
    movement = "" if is_final else _team_movement_html(sport_slug, school, program_id, cps, games)
    if has_upcoming or movement or team_sheet:
        log = team_sheet + movement + "<h2>Weekly rankings and games</h2>" + log
    if has_upcoming:
        log = '<p><a href="#remaining-schedule">Remaining schedule</a></p>' + log
    snapshot_projection = ""
    if projection is not None or has_upcoming:
        projected = f'<p id="projected-season-record">Projected season record <strong>{escape(projection or _MISSING)}</strong></p>'
        if next_game:
            outlook = f'<div class="football-projection">{projected}{next_game}</div>'
            if tier := _tier_note(games, provisional):
                outlook += f'<p class="spread-hint">{tier}</p>'
            log = outlook + log
        elif active and remaining:
            snapshot_projection = projected
        else:
            log += projected
    card_head: tuple[str, ...] = ()
    if active:
        record = _RECORD_RE.fullmatch((latest_cp["record_text"] or "").strip())
        wins = int(record[1]) if record and not int(record[3] or 0) and projection else None
        ranked = [cp for cp in cps if cp["rank"] is not None and cp["sort_order"] <= latest_cp["sort_order"]]
        share = ""
        if sport_slug == "cbb":
            card_head, share = _team_card_html(con, team_slug, year, row, latest_cp)
        log = season_snapshot(sport_slug, year, school, ranked, wins, rem_probs, snapshot_projection) + share + log

    from .render_old_money import old_money_chart
    log += old_money_chart(con, sport_slug, program_id, season_id, school)

    heading = _team_heading(school, row["mark_path"], row["season_label"])
    sport_noun = "football" if sport_slug == "cfb" else "basketball"
    footer = _updated_time(row["updated_at"], "Rankings updated") if row["updated_at"] else ""
    related = [
        (f"/{sport_slug}/teams/{team_slug}", f"{school} history"),
        (_season_url(sport_slug, year), f'{row["season_label"]} season'),
    ]
    latest_conf = latest_cp["conference"] if latest_cp else None
    conf_href = _conference_href(con, sport_slug, latest_conf, year)
    if conf_href and latest_conf:
        related.append((conf_href, f'{row["season_label"]} {latest_conf}'))
    if has_excitement:
        related.append((_excitement_url(sport_slug, year), "Game excitement"))

    from .render_moral import moral_link
    if moral := moral_link(con, sport_slug, team_slug, program_id, year):
        related.append(moral)
    from .render_aging import aging_link
    if aging := aging_link(con, sport_slug, team_slug, program_id, year):
        related.append(aging)

    from .render_resume import resume_link
    if resume := resume_link(con, sport_slug, team_slug, program_id, year):
        related.append(resume)
    from .double_index import double_school_link, sister_program_link
    if sister := sister_program_link(con, sport_slug, program_id):
        related.append(sister)
    if double_link := double_school_link(con, sport_slug, program_id):
        related.append(double_link)

    outlook = ""
    if not is_final and latest_cp is not None and latest_cp["code"] == row["latest_checkpoint"]:
        from .render_outlook import team_outlook
        outlook = team_outlook(con, sport_slug, year, season_id, team_slug)

    from .render_home_advantage import home_court_badge
    court_badge = home_court_badge(con, sport_slug, team_slug, program_id, year) if sport_slug == "cbb" else ""

    from .team_file import render_season_file
    season_file = render_season_file(
        con, sport_slug, program_id, year, canonical_url=f"{PUBLIC_ORIGIN}/{sport_slug}/teams/{team_slug}/{year}",
        school_name=school, season_label=row["season_label"], mark_path=row["mark_path"] or "",
    )
    if season_file:
        card_head += _file_card_head(con, loaded=bool(card_head))

    from .render_my_teams import follow_script, follow_team_button
    return _layout(
        con,
        f'{row["season_label"]} {school} {sport_noun} schedule and results | SportsRank',
        f'<div class="team-heading"><h1>{heading}</h1>{follow_team_button(sport_slug, team_slug, school)}</div>'
        f"{outlook}{court_badge}{season_file}{log}",
        active="teams",
        footer=footer,
        extra_head=(*card_head, follow_script(con)),
        related_nav=related,
        sport_slug=sport_slug,
        canonical_path=f"/{sport_slug}/teams/{team_slug}/{year}",
        description=_program_season_description(row["season_label"], school, sport_noun, latest_cp, is_final),
        breadcrumbs=sport_crumbs(
            sport_slug,
            (f"/{sport_slug}/teams", "Teams"),
            (f"/{sport_slug}/teams/{team_slug}", school),
            (f"/{sport_slug}/teams/{team_slug}/{year}", row["season_label"]),
        ),
    )


# Load the common controls before the team script.
_TEAM_CARD_ASSETS = ("/cfb/assets/spread-card.css", "/cfb/assets/spread-card.js", "/cbb/assets/team-card.js?v=1")


def _file_card_head(con: sqlite3.Connection, *, loaded: bool = False) -> tuple[str, ...]:
    """Assets for a File image. A page with a team card already loads the shared library, which must not load twice."""
    from .share_card import FEATURE_CARD_ASSETS, feature_card_head_html
    if not loaded:
        return (feature_card_head_html(con),)
    return (f'<script src="{escape(_versioned_asset(con, FEATURE_CARD_ASSETS[-1]))}" defer></script>',)


def share_actions(kind: str, canonical: str) -> str:
    """Provide a normal link until the browser can enable copy and PNG actions."""
    return (
        f'<div class="share-actions"><a id="{kind}-link" href="{escape(canonical)}">{kind.title()} link</a>'
        '<button type="button" id="share-card" hidden>Share image</button>'
        '<button type="button" id="save-card" hidden>Save image</button>'
        '<span id="share-status" role="status"></span></div>'
    )


def _team_card_html(
    con: sqlite3.Connection, team_slug: str, year: int, row: sqlite3.Row, latest_cp: sqlite3.Row,
) -> tuple[tuple[str, ...], str]:
    """Head tags and share actions for an active basketball team-season snapshot.

    The canonical Team link keeps working without JavaScript. Season, conference and the ranking
    the snapshot reflects go in metadata. The image reads other facts from the rendered page.
    """
    css, library, script = (escape(_versioned_asset(con, path)) for path in _TEAM_CARD_ASSETS)
    as_of = f'{latest_cp["label"]} ranking'
    try:
        stamp = datetime.fromisoformat(latest_cp["cutoff_utc"] or row["updated_at"] or "")
    except ValueError:
        stamp = None
    if stamp is not None:
        if stamp.tzinfo:
            stamp = stamp.astimezone(timezone.utc)
        as_of += f" · {_MONTHS[stamp.month - 1]} {stamp.day}, {stamp.year}"
    facts = {"season": row["season_label"], "as-of": as_of}
    conference = latest_cp["conference"]
    if conference and conference != _MISSING:
        facts["conference"] = conference
    head = (
        "".join(f'<meta name="sportsrank:{name}" content="{escape(value)}">' for name, value in facts.items())
        + f'<link rel="stylesheet" href="{css}">'
        f'<script src="{library}" defer></script><script src="{script}" defer></script>'
    )
    canonical = f"{PUBLIC_ORIGIN}/cbb/teams/{team_slug}/{year}"
    return (head,), share_actions("team", canonical)


def _cbb_team_sheet_html(con: sqlite3.Connection, team_slug: str, year: int) -> str:
    """Compact CORS WAB & quadrant resume summary for an active basketball team-season page."""
    from .team_sheets import format_wab, team_sheets

    sheets = team_sheets(con, year)
    if sheets is None:
        return ""
    sheet = sheets.teams.get(team_slug)
    if sheet is None or (sheet.wins + sheet.losses) == 0:
        return ""
    wab_text = format_wab(sheet.wab)
    quads = "".join(f'<td class="num">{w}–{l}</td>' for w, l in sheet.quadrants)
    bubble_link = ""
    current = con.execute("SELECT current_season FROM sports WHERE slug = 'cbb'").fetchone()
    if current is not None and int(current["current_season"]) == year:
        bubble_link = f' <a href="/cbb/bubble">{year} Bubble Watch</a>'
    when = "the live ranking" if sheets.checkpoint == "LIVE" else f"the {escape(sheets.label)} ranking"
    return (
        '<section class="team-sheet" aria-labelledby="team-sheet-heading">'
        '<h2 id="team-sheet-heading">Tournament resume</h2>'
        '<div class="table-scroll" role="region" aria-labelledby="team-sheet-heading" tabindex="0">'
        '<table class="team-sheet-table" aria-labelledby="team-sheet-heading">'
        '<thead><tr><th scope="col" class="num">WAB</th><th scope="col" class="num">D-I record</th>'
        '<th scope="col" class="num">Q1</th><th scope="col" class="num">Q2</th>'
        '<th scope="col" class="num">Q3</th><th scope="col" class="num">Q4</th></tr></thead>'
        f'<tbody><tr><td class="num">{wab_text}</td><td class="num">{sheet.record}</td>{quads}</tr></tbody>'
        "</table></div>"
        f'<p class="team-sheet-note">CORS wins above bubble and quadrant records in {when}.{bubble_link}</p>'
        "</section>"
    )


def _program_season_description(season_label: str, school: str, sport_noun: str, latest_cp, is_final: bool) -> str:
    text = f"{season_label} {school} {sport_noun}"
    facts = []
    if latest_cp is not None:
        if latest_cp["record_text"]:
            facts.append(f'{latest_cp["record_text"]} record')
        if latest_cp["rank"] is not None:
            when = "final" if is_final and latest_cp["code"] == "FINAL" else f'{latest_cp["label"]}'
            facts.append(f'#{latest_cp["rank"]} in CORS ({when})')
        conf = latest_cp["conference"]
        if conf and conf != _MISSING:
            facts.append(conf)
    if facts:
        text += ": " + ", ".join(facts)
    return text + ". Schedule, results and weekly CORS rankings."


def _upsets_html(
    games: list[sqlite3.Row],
    team_links: dict[str, str],
    marks: dict[str, str],
) -> str:
    qualifying = []
    has_scored_forecast = False
    for g in games:
        if g["home_handicap"] is None or g["home_score"] is None or g["away_score"] is None:
            continue
        handicap = Decimal(g["home_handicap"])
        if not handicap.is_finite():
            continue
        has_scored_forecast = True
        deficit = handicap.copy_abs()
        if deficit < 7:
            continue
        if handicap < 0 and g["away_score"] > g["home_score"]:
            qualifying.append((deficit, g["week"], g["home_school"], g["away_school"], g["away_score"], g["home_score"]))
        elif handicap > 0 and g["home_score"] > g["away_score"]:
            qualifying.append((deficit, g["week"], g["away_school"], g["home_school"], g["home_score"], g["away_score"]))

    qualifying.sort(key=lambda u: u[0], reverse=True)
    title = "Biggest CORS upsets" if qualifying else "CORS upsets"
    heading = f'<section aria-labelledby="cors-upsets"><h2 id="cors-upsets">{title}</h2>'
    if not qualifying:
        note = "No wins by underdogs of 7+ points." if has_scored_forecast else "No final scores with a CORS spread."
        return heading + f"<p>{note}</p></section>"

    rows = []
    for deficit, wk, fav, winner, ws, ls in qualifying[:3]:
        fav_href = team_links.get(fav)
        win_href = team_links.get(winner)
        rows.append(
            f'<tr><td class="num">{wk}</td>'
            f'<td>{_team_label(fav, fav_href, marks.get(fav))} by <span class="num">{deficit:.2f}</span></td>'
            f'<td>{_team_label(winner, win_href, marks.get(winner))} <span class="num">{ws}–{ls}</span> {_team_label(fav, fav_href, marks.get(fav), show_mark=False)}</td></tr>'
        )
    return (
        heading
        + '<div class="table-scroll" role="region" aria-labelledby="cors-upsets" tabindex="0">'
        '<table aria-labelledby="cors-upsets"><thead><tr>'
        '<th scope="col" class="num">Week</th><th scope="col">CORS favorite</th><th scope="col">Final score</th>'
        f'</tr></thead><tbody>{"".join(rows)}</tbody></table></div></section>'
    )


def render_season_or_checkpoint(
    con: sqlite3.Connection,
    sport_slug: str,
    year: int,
    checkpoint_code: str | None = None,
    *, conference: str = "",
) -> tuple[str | None, bool]:
    """Return (html, is_final) for /{sport}/{year} or /{sport}/{year}/{checkpoint}."""
    season = con.execute(
        "SELECT sn.*, s.sport_id, s.name AS sport_name FROM seasons sn "
        "JOIN sports s ON s.sport_id = sn.sport_id WHERE s.slug = ? AND sn.year = ?",
        (sport_slug, year),
    ).fetchone()
    if season is None:
        return None, False

    cps = con.execute(
        "SELECT * FROM checkpoints WHERE season_id = ? ORDER BY sort_order ASC",
        (season["season_id"],),
    ).fetchall()
    if not cps:
        return None, bool(season["is_final"])

    if checkpoint_code is None:
        target = cps[-1]
        is_landing = True
    else:
        target_upper = checkpoint_code.upper()
        target = next((c for c in cps if c["code"].upper() == target_upper), None)
        if target is None:
            return None, bool(season["is_final"])
        is_landing = False

    checkpoints = {c["code"]: c for c in cps}
    baseline_code = ranking_movement.baseline_checkpoint(sport_slug, target["code"], checkpoints)
    prior_map = _rankings_at_checkpoint(con, checkpoints.get(baseline_code))
    delta_note = ranking_movement.comparison_note(sport_slug, target["code"], baseline_code)

    rows = con.execute(
        "SELECT r.rank, r.rating, r.record_text, r.conference, r.mov, r.sos, "
        "p.program_id, p.slug, p.canonical_name, p.mark_path "
        "FROM rankings r JOIN programs p ON p.program_id = r.program_id "
        "WHERE r.checkpoint_id = ? ORDER BY r.rank ASC",
        (target["checkpoint_id"],),
    ).fetchall()

    show_mov_sos = sport_slug == "cbb" and any(r["mov"] is not None for r in rows)
    conf_pages = _conference_paths_for_sport(con, sport_slug)
    conf_filter = _conference_slug(conference)
    controls = ""
    if is_landing:
        from .archive_forms import form, select
        names = sorted({r["conference"] for r in rows if r["conference"] not in ("",_MISSING)})
        choices = [("","All conferences"), *((_conference_slug(n),n) for n in names)]
        controls = form(_season_url(sport_slug,year), [select("conference","Conference",choices,conf_filter)], "Filter rankings")
    tr_html = []
    for r in rows:
        if conf_filter and _conference_slug(r["conference"]) != conf_filter:
            continue
        prev = prior_map.get(r["program_id"])
        rank_delta = ranking_movement.rank_change(r["rank"], prev["rank"] if prev is not None else None)
        rating_delta = ranking_movement.delta_cors(r["rating"], prev["rating"] if prev is not None else None)
        conf = r["conference"] or ""
        if conf and conf != _MISSING:
            c_path = f"/{sport_slug}/conferences/{_conference_slug(conf)}/{year}"
            conf_html = f'<a href="{escape(c_path)}">{escape(conf)}</a>' if c_path in conf_pages else escape(conf)
        else:
            conf_html = _MISSING
        extra_cols = ""
        if show_mov_sos:
            mov_s = f'{float(r["mov"]):+.2f}' if r["mov"] is not None else _MISSING
            sos_s = f'{float(r["sos"]):.2f}' if r["sos"] is not None else _MISSING
            extra_cols = f'<td class="num">{mov_s}</td><td class="num">{sos_s}</td>'
        tr_html.append(
            f'<tr><td class="num">{r["rank"]}</td>'
            f'<th scope="row">{_team_label(r["canonical_name"], f"/{sport_slug}/teams/{r["slug"]}/{year}", r["mark_path"])}</th>'
            f'{ranking_movement.movement_td(*rank_delta)}{ranking_movement.movement_td(*rating_delta)}'
            f'<td class="num">{ranking_movement.format_rating(r["rating"])}</td>'
            f'<td class="num">{escape(r["record_text"])}</td>'
            f"<td>{conf_html}</td>{extra_cols}</tr>"
        )

    rankings_table = (
        controls + (f"<p>{escape(delta_note)}</p>" if delta_note else "")
        + '<div class="table-scroll" role="region" aria-labelledby="cors-ranking" tabindex="0">'
        '<table aria-labelledby="cors-ranking" data-sortable="rankings"><thead><tr>'
        f'{ranking_movement.rank_th(bool(tr_html))}<th scope="col">Team</th>'
        f'{ranking_movement.rank_change_th()}{ranking_movement.delta_cors_th()}'
        '<th scope="col" class="num">CORS rating</th><th scope="col" class="num">Record</th>'
        '<th scope="col">Conference</th>'
        + ('<th scope="col" class="num">Average margin</th><th scope="col" class="num">Schedule strength</th>' if show_mov_sos else "")
        + f'</tr></thead><tbody>{"".join(tr_html)}</tbody></table></div>'
    )

    # Older SQLite exports can store "Week 0" for basketball's preseason.
    checkpoint_labels = {c["code"]: c["label"] for c in cps}
    if "W0" in checkpoint_labels:
        checkpoint_labels["W0"] = ranking_movement.checkpoint_label(sport_slug, "W0")
    target_label = checkpoint_labels[target["code"]]
    cp_nav_items = "".join(
        f'<li><a href="{_checkpoint_url(sport_slug, year, c["code"])}"'
        + (' aria-current="page"' if (not is_landing and c["checkpoint_id"] == target["checkpoint_id"]) else "")
        + f'>{escape(checkpoint_labels[c["code"]])}</a></li>'
        for c in cps
    )
    cp_nav = f'<nav aria-label="Ranking checkpoints"><ul class="week-links">{cp_nav_items}</ul></nav>'

    # Weekly games/spreads nav
    available_weeks = {
        int(w[0])
        for w in con.execute("SELECT DISTINCT week FROM games WHERE season_id = ?", (season["season_id"],)).fetchall()
    }
    matchup_links = []
    if sport_slug == "cfb":
        if target["code"] != "FINAL":
            wk = int(target["code"][1:]) if target["code"].startswith("W") else -1
            if wk >= 0 and wk in available_weeks:
                matchup_links.append((f"/cfb/{year}/w{wk}/results", f"Week {wk} scores"))
            if (wk + 1) in available_weeks:
                matchup_links.append((f"/cfb/{year}/w{wk + 1}/schedule", f"Week {wk + 1} schedule"))
                matchup_links.append((f"/cfb/{year}/w{wk + 1}/spreads", f"Week {wk + 1} spreads"))
        else:
            if available_weeks:
                matchup_links.append((f"/cfb/{year}/results", "All season scores"))
        has_perf = con.execute(
            "SELECT 1 FROM performance_seasons WHERE sport_id = ? AND year = ?",
            (season["sport_id"], year),
        ).fetchone()
        if has_perf:
            matchup_links.append((f"/cfb/performance/{year}", f"{year} model performance"))
    else:
        if not season["is_final"] and is_landing:
            last_wk = max((int(c["code"][1:]) for c in cps if c["code"].startswith("W")), default=0)
            if last_wk > 0:
                matchup_links.append((f"/cbb/seasons/{year}/weeks/{last_wk - 1}#games", f"Week {last_wk - 1} scores"))
            matchup_links.append((f"/cbb/seasons/{year}/weeks/{last_wk}#games", f"Week {last_wk} games"))
            sport_cur = con.execute("SELECT current_season FROM sports WHERE slug = 'cbb'").fetchone()
            if sport_cur and int(sport_cur["current_season"]) == year:
                matchup_links.append(("/cbb/current#forecasts", f"Week {last_wk} forecasts"))

    matchup_nav = (
        '<nav aria-label="Games and forecasts"><ul class="week-links">'
        + "".join(f'<li><a href="{href}">{escape(lbl)}</a></li>' for href, lbl in matchup_links)
        + "</ul></nav>"
        if matchup_links else ""
    )

    # Upsets
    upsets_html = ""
    team_links, marks = _season_team_directory(con, season["season_id"])
    week_games_rows: list[sqlite3.Row] = []
    if target["code"] in ("FINAL", "LIVE") or target["code"].startswith("W"):
        if target["code"] == "FINAL":
            upset_games = con.execute(
                "SELECT * FROM games WHERE season_id = ? ORDER BY week ASC, game_id ASC",
                (season["season_id"],),
            ).fetchall()
        else:
            wk = latest_week(con, season["season_id"]) if target["code"] == "LIVE" else int(target["code"][1:])
            upset_games = con.execute(
                "SELECT * FROM games WHERE season_id = ? AND week = ? ORDER BY game_id ASC",
                (season["season_id"], wk),
            ).fetchall()
            week_games_rows = upset_games
        upsets_html = _upsets_html(upset_games, team_links, marks)

    rank_heading = f'{target_label} CORS rankings' if is_landing else "CORS rankings"
    standings_block = (
        f'<div class="season-standings">'
        f'<section aria-labelledby="cors-ranking"><h2 id="cors-ranking">{escape(rank_heading)}</h2>{rankings_table}</section>'
        f"{upsets_html}</div>"
    )

    # CBB weekly games section on individual week checkpoint pages
    cbb_week_games_html = ""
    if sport_slug == "cbb" and not is_landing and target["code"].startswith("W"):
        from zoneinfo import ZoneInfo

        eastern = ZoneInfo("America/New_York")
        d1_wk = [g for g in week_games_rows if g["home_division"] in ("", "d1") and g["away_division"] in ("", "d1")]
        date_only_s = bool(season["date_only"])
        has_exc = bool(season["has_excitement"]) or any(_has_game_excitement(g) for g in d1_wk)
        g_trs = []
        for g in d1_wk:
            when = g["tipoff_label"] or g["game_date"] or _MISSING
            if g["start_utc"]:
                try:
                    dt = datetime.fromisoformat(g["start_utc"]).astimezone(eastern)
                    when = dt.strftime("%b %d, %Y") if (date_only_s or g["date_only"]) else dt.strftime("%b %d, %Y · %I:%M %p")
                except ValueError:
                    pass
            court = "Neutral" if g["neutral_site"] else "Home"
            pick_s = _MISSING
            if g["home_handicap"] is not None:
                m_val = -Decimal(g["home_handicap"])
                if m_val == 0:
                    pick_s = "Pick’em"
                else:
                    fav = g["home_school"] if m_val > 0 else g["away_school"]
                    pick_s = f"{escape(fav)} by {abs(m_val):.2f}"
                if path := game_card_path(g, sport_slug, year):
                    pick_s = f'<a class="share-spread" href="{escape(path)}">{pick_s}</a>'
            score_s = _game_score(g)
            a_href = team_links.get(g["away_school"])
            h_href = team_links.get(g["home_school"])
            extra_c = ""
            if has_exc:
                bc, ac = _game_bev_aev_cells(g, "cbb")
                extra_c = f'<td class="num">{bc}</td><td class="num">{ac}</td>'
            g_trs.append(
                f"<tr><td>{escape(when)}</td><td>{_team_label(g['away_school'], a_href, marks.get(g['away_school']))}</td>"
                f"<td>{_team_label(g['home_school'], h_href, marks.get(g['home_school']))}</td>"
                f"<td>{court}</td><td>{pick_s}</td><td class=\"num\">{score_s}</td>{extra_c}</tr>"
            )
        if g_trs:
            first_col = "Date" if date_only_s else "Tipoff (Eastern)"
            g_heads = (
                f'<th scope="col">{first_col}</th><th scope="col">Away</th><th scope="col">Home</th>'
                '<th scope="col">Court</th><th scope="col">Reconstructed pick</th><th scope="col">Final (away–home)</th>'
                + ('<th scope="col">BEV</th><th scope="col">AEV</th>' if has_exc else "")
            )
            cbb_week_games_html = (
                '<h2 id="games">Scores and reconstructed forecasts</h2>'
                f'<div class="table-scroll" tabindex="0"><table><thead><tr>{g_heads}</tr></thead>'
                f'<tbody>{"".join(g_trs)}</tbody></table></div>'
            )
        else:
            cbb_week_games_html = '<h2 id="games">Scores and reconstructed forecasts</h2><p>No Division I games in this period.</p>'
        if season["has_excitement"]:
            cbb_week_games_html += f'<p><a href="/cbb/seasons/{year}/excitement">Game excitement and scoring method</a></p>'

    # Compact weekly links section on landing page
    week_archive_html = ""
    if is_landing and available_weeks:
        if sport_slug == "cfb":
            wk_items = "".join(
                f'<li><strong>Week {w}:</strong> '
                f'<a href="/cfb/{year}/w{w}/results">Scores</a> · '
                f'<a href="/cfb/{year}/w{w}/spreads">Spreads</a> · '
                f'<a href="/cfb/{year}/w{w}/schedule">Schedule</a></li>'
                for w in sorted(available_weeks)
            )
            week_archive_html = f'<section id="season-archive"><h2>Weekly sheets</h2><ul class="week-links">{wk_items}</ul></section>'
        else:
            wk_nums = [int(c["code"][1:]) for c in cps if c["code"].startswith("W")]
            gen = [
                f'<li><a href="/cbb/seasons/{year}/progression">Ranking progression</a></li>',
                f'<li><a href="/cbb/performance/{year}">Model performance</a></li>',
            ]
            if season["is_final"]:
                gen.append(f'<li><a href="/cbb/seasons/{year}/weeks/final">Final rankings</a></li>')
            if 0 in wk_nums:
                gen.append(f'<li><a href="/cbb/seasons/{year}/weeks/0">Preseason rankings</a></li>')
            wk_blocks = "".join(
                f'<h3>{"Preseason" if w == 0 else f"Week {w}"}</h3><ul class="week-links">'
                f'<li><a href="/cbb/seasons/{year}/weeks/{w}">Rankings</a></li>'
                f'<li><a href="/cbb/seasons/{year}/weeks/{w}#games">Scores and forecasts</a></li></ul>'
                for w in reversed(wk_nums)
            )
            week_archive_html = f'<section id="season-archive"><h2>Season archive</h2><ul class="week-links">{"".join(gen)}</ul>{wk_blocks}</section>'

    jump_links = []
    if upsets_html:
        jump_links.append('<a href="#cors-upsets">Upsets</a>')
    if cbb_week_games_html:
        jump_links.append('<a href="#games">Scores and forecasts</a>')
    if week_archive_html:
        jump_links.append('<a href="#season-archive">Season archive</a>')
    if sport_slug == "cbb":
        jump_links.append(f'<a href="/cbb/seasons/{year}/progression">Ranking progression</a>')
        jump_links.append(f'<a href="/cbb/performance/{year}">Model performance</a>')
        has_tourn = con.execute(
            "SELECT 1 FROM tournaments WHERE sport_id = ? AND year = ?", (season["sport_id"], year)
        ).fetchone()
        if has_tourn:
            jump_links.append(f'<a href="/cbb/tournaments/{year}">March Madness</a>')
    if season["has_excitement"]:
        jump_links.append(f'<a href="{_excitement_url(sport_slug, year)}">Game excitement</a>')
    jump_html = f'<p>{" · ".join(jump_links)}</p>' if jump_links else ""

    stamp_src = target["cutoff_utc"] or target["updated_at"] or season["updated_at"]
    stamp = _updated_time(stamp_src, "Rankings updated" if sport_slug == "cbb" else "Updated") if stamp_src else ""
    meta_html = f'<div id="season-notes"><p>{stamp}</p></div>' if stamp else ""
    season_name = f'{season["label"]} {season["sport_name"].lower()}'
    season_path = _season_url(sport_slug, year)
    leader = (
        f' #1 {rows[0]["canonical_name"]}' + (f' ({rows[0]["record_text"]})' if rows[0]["record_text"] else "")
        + f" of {plural(len(rows), 'team')}."
        if rows else ""
    )
    crumbs = sport_crumbs(sport_slug, (season_path, f'{season["label"]} season'))
    if is_landing:
        heading = f"{season_name} rankings"
        description = f"{season_name} CORS standings ({target_label}):{leader} Team records and weekly rankings."
        canonical_path = season_path
        related = None
    else:
        phase = target_label
        heading = f"{season_name} CORS rankings · {phase}"
        canonical_path = _checkpoint_url(sport_slug, year, target["code"])
        description = f"{season_name} CORS rankings, {phase}:{leader} Ratings, records and rank changes."
        related = [(season_path, f'{season["label"]} season')]
        crumbs.append((canonical_path, phase))

    body = f"<header><h1>{escape(heading)}</h1>{meta_html}</header>{cp_nav}{matchup_nav}{jump_html}{standings_block}{cbb_week_games_html}{week_archive_html}"
    html = _layout(
        con,
        f"{heading} | SportsRank",
        body,
        active="",
        body_class="record-book season-page",
        related_nav=related,
        sport_slug=sport_slug,
        canonical_path=canonical_path,
        description=description,
        breadcrumbs=crumbs,
        sortable=True,
    )
    return html, bool(season["is_final"])


_CHUNK_SIZE = 50
_CHUNK_THRESHOLD = 80
_CHUNK_UNSPLIT_MAX = 65

_CHUNK_COLS: dict[str, tuple[str, float, float]] = {
    "wk": ("col-wk", 3.8, 3.2),
    "date": ("col-date", 6.8, 6.2),
    "cp": ("col-cp", 6.8, 5.8),
    "team": ("col-team", 13.0, 8.0),
    "team-m": ("col-team-m", 14.5, 9.5),
    "court": ("col-court", 5.5, 4.8),
    "site": ("col-site", 7.0, 5.8),
    "spread": ("col-spread", 14.0, 9.0),
    "line": ("col-line", 6.8, 5.5),
    "num": ("col-num", 5.2, 4.4),
    "score": ("col-score", 6.8, 5.8),
    "pct": ("col-pct", 6.0, 5.2),
    "status": ("col-status", 6.2, 5.4),
    "status-w": ("col-status-w", 8.0, 6.5),
    "ev": ("col-ev", 7.5, 6.8),
}


def _group_rows_by_week(
    items,
    rows_html: list[str],
    week_fn,
    *,
    preseason_zero: bool = False,
) -> list[tuple[str, list[str]]]:
    groups: list[tuple[str, list[str]]] = []
    last_key = object()
    for item, tr in zip(items, rows_html):
        wk = week_fn(item)
        if wk != last_key:
            label = "Preseason" if (preseason_zero and wk == 0) else f"Week {wk}"
            groups.append((label, [tr]))
            last_key = wk
        else:
            groups[-1][1].append(tr)
    return groups


def render_chunked_table(
    groups: list[tuple[str, list[str]]],
    thead_cells: str,
    col_tokens: tuple[str, ...],
    *,
    table_class: str = "",
    wrap_class: str = "table-scroll",
    wrap_tabindex: bool = True,
    chunk_size: int = _CHUNK_SIZE,
    threshold: int = _CHUNK_THRESHOLD,
    row_h_desk: str = "1.8rem",
    row_h_mob: str = "2.35rem",
) -> str:
    """Render a large table as labelled chunks with content-visibility: auto."""
    total = sum(len(rows) for _, rows in groups)
    tb_attr = f' class="{table_class}"' if table_class else ""
    tab_attr = ' tabindex="0"' if wrap_tabindex else ""
    if total <= threshold:
        all_rows = "".join(r for _, rows in groups for r in rows)
        return (
            f'<div class="{wrap_class}"{tab_attr}><table{tb_attr}>'
            f"<thead><tr>{thead_cells}</tr></thead><tbody>{all_rows}</tbody></table></div>"
        )

    specs = [_CHUNK_COLS[t] for t in col_tokens]
    colgroup = "<colgroup>" + "".join(f'<col class="{c}">' for c, _, _ in specs) + "</colgroup>"
    w_desk = f"{sum(d for _, d, _ in specs):.1f}rem"
    w_mob = f"{sum(m for _, _, m in specs):.1f}rem"
    t_cls = f"{table_class} sr-chunk-table" if table_class else "sr-chunk-table"

    chunks: list[tuple[str, list[str]]] = []
    unsplit_max = max(chunk_size, _CHUNK_UNSPLIT_MAX)
    for label, rows in groups:
        if not rows:
            continue
        n = len(rows)
        if n <= unsplit_max:
            cap = f"{label} ({n:,})" if label else f"Games 1–{n:,}"
            chunks.append((cap, rows))
        else:
            for start in range(0, n, chunk_size):
                sub = rows[start : start + chunk_size]
                end = start + len(sub)
                cap = (
                    f"{label} ({start + 1:,}–{end:,} of {n:,})"
                    if label
                    else f"Games {start + 1:,}–{end:,} of {n:,}"
                )
                chunks.append((cap, sub))

    thead = f"<thead><tr>{thead_cells}</tr></thead>"
    wrap_style = (
        f"--sr-w-desk:{w_desk};--sr-w-mob:{w_mob};"
        f"--sr-row-h:{row_h_desk};--sr-row-h-mob:{row_h_mob}"
    )
    wrap_cls = "sr-chunk-wrap sr-chunk-cards" if "football-schedule" in table_class.split() else "sr-chunk-wrap"
    parts = [f'<div class="{wrap_cls}" tabindex="0" style="{wrap_style}">']
    for idx, (cap, crows) in enumerate(chunks):
        if idx == 0:
            parts.append(
                f'<div class="sr-chunk-first"><table class="{t_cls}">'
                f'<caption>{escape(cap)}</caption>{colgroup}{thead}<tbody>{"".join(crows)}</tbody></table></div>'
            )
        else:
            parts.append(
                f'<div class="sr-chunk" style="--sr-rows:{len(crows)}"><table class="{t_cls}">'
                f'<caption>{escape(cap)}</caption>{colgroup}{thead}<tbody>{"".join(crows)}</tbody></table></div>'
            )
    parts.append("</div>")
    return "".join(parts)


def render_games_view(
    con: sqlite3.Connection,
    sport_slug: str,
    year: int,
    view: str,
    week: int | None = None,
) -> tuple[str | None, bool]:
    """Render results, schedule, or spreads for one week or a full season."""
    season = con.execute(
        "SELECT sn.*, s.sport_id, s.name AS sport_name FROM seasons sn "
        "JOIN sports s ON s.sport_id = sn.sport_id WHERE s.slug = ? AND sn.year = ?",
        (sport_slug, year),
    ).fetchone()
    if season is None:
        return None, False

    if week is not None:
        games = con.execute(
            "SELECT * FROM games WHERE season_id = ? AND week = ? ORDER BY game_id ASC",
            (season["season_id"], week),
        ).fetchall()
    else:
        games = con.execute(
            "SELECT * FROM games WHERE season_id = ? ORDER BY week ASC, game_id ASC",
            (season["season_id"],),
        ).fetchall()

    team_links, marks = _season_team_directory(con, season["season_id"])
    football_schedule = view == "schedule" and sport_slug == "cfb"
    provisional = _provisional_lines(con, season["season_id"]) if sport_slug == "cfb" and view != "results" else {}

    def team_cell(name: str) -> str:
        return _team_label(name, team_links.get(name), marks.get(name))

    show_excitement = view in ("spreads", "results") and (
        bool(season["has_excitement"]) or any(_has_game_excitement(g) for g in games)
    )
    show_drama = show_excitement and (view == "results" or any(g["status"] == "final" for g in games))
    has_picks = False
    has_upcoming = False

    rows_html = []
    for g in games:
        home = team_cell(g["home_school"])
        away = team_cell(g["away_school"])
        site = "Neutral" if g["neutral_site"] else "Home"
        hs = str(g["home_score"]) if g["home_score"] is not None else _MISSING
        as_ = str(g["away_score"]) if g["away_score"] is not None else _MISSING
        pick = _MISSING
        margin_s = _MISSING
        chance_s = _MISSING
        line = _schedule_line(g, provisional)
        is_provisional = g["game_id"] in provisional
        if line is not None:
            h = Decimal(line)
            if h == 0:
                pick = "Pick’em"
                margin_s = "0.00"
                chance_s = _format_win_chance(Decimal(0), sport_slug=sport_slug)
            elif h < 0:
                pick = escape(g["home_school"])
                margin_s = f"{abs(h):.2f}"
                chance_s = _format_win_chance(h, sport_slug=sport_slug)
            else:
                pick = escape(g["away_school"])
                margin_s = f"{abs(h):.2f}"
                chance_s = _format_win_chance(h.copy_negate(), sport_slug=sport_slug)

        if g["status"] == "cancelled":
            site += " · Cancelled"
            chance_s = _MISSING
        row_id = ""
        if football_schedule or view == "spreads":
            pick_cell = pick
            if football_schedule and line is not None and Decimal(line):
                pick_cell += f" −{margin_s}"
            if path := game_card_path(g, sport_slug, year, provisional=is_provisional):
                has_picks = True
                link = f'<a class="share-spread" href="{escape(path)}">'
                pick_cell = f'{link}{pick_cell}</a>'
                margin_s = f'{link}{margin_s}</a>'
            if (not has_upcoming and sport_slug == "cfb" and week is None and g["status"] != "cancelled"
                    and g["home_score"] is None and g["away_score"] is None and line is not None):
                has_upcoming = True
                row_id = ' id="upcoming"'
        if view == "schedule":
            spread = f"<td>{pick_cell}</td>" if football_schedule else ""
            host = ' class="schedule-host"' if football_schedule and not g["neutral_site"] else ""
            rows_html.append(f'<tr{row_id}><td class="num">{g["week"]}</td><td>{away}</td>'
                             f'<td{host}>{home}</td>{spread}<td>{site}</td></tr>')
        elif view == "spreads":
            score_s = _game_score(g)
            bev_c, aev_c = _game_bev_aev_cells(g, sport_slug)
            extra = f'<td class="num">{bev_c}</td>' if show_excitement else ""
            if show_drama:
                extra += f'<td class="num">{aev_c}</td>'
            rows_html.append(
                f'<tr{row_id}><td class="num">{g["week"]}</td><td>{away}</td><td>{home}</td>'
                f'<td>{pick_cell}</td><td class="num">{margin_s}</td>'
                f'<td class="num">{chance_s}</td><td class="num">{score_s}</td>{extra}</tr>'
            )
        else:  # results
            if (g["status"] == "final" and g["away_score"] is not None and g["home_score"] is not None
                    and not is_provisional and (path := game_card_path(g, sport_slug, year))):
                has_picks = True
                link = f'<a class="share-spread" href="{escape(path)}">'
                as_ = f'{link}{as_}</a>'
                hs = f'{link}{hs}</a>'
            extra = ""
            if show_excitement:
                bev_c, aev_c = _game_bev_aev_cells(g, sport_slug)
                extra = f'<td class="num">{bev_c}</td><td class="num">{aev_c}</td>'
            rows_html.append(
                f'<tr><td class="num">{g["week"]}</td><td>{away}</td><td class="num">{as_}</td>'
                f'<td>{home}</td><td class="num">{hs}</td><td>{site}</td>{extra}</tr>'
            )

    if view == "schedule":
        headers = '<th scope="col" class="num">Week</th><th scope="col">Away</th><th scope="col">Home</th>'
        if football_schedule:
            headers += '<th scope="col">CORS spread</th>'
        headers += '<th scope="col">Site</th>'
        kind_label = "schedule"
    elif view == "spreads":
        headers = (
            '<th scope="col" class="num">Week</th><th scope="col">Away</th><th scope="col">Home</th>'
            '<th scope="col">CORS pick</th><th scope="col" class="num">Margin</th>'
            '<th scope="col" class="num">Win chance</th><th scope="col" class="num">Score (A–H)</th>'
            + ('<th scope="col"><abbr title="Before Excitement Value">BEV</abbr></th>' if show_excitement else "")
            + ('<th scope="col"><abbr title="After Excitement Value">AEV</abbr></th>' if show_drama else "")
        )
        kind_label = "CORS spreads"
    else:
        headers = (
            '<th scope="col" class="num">Week</th><th scope="col">Away</th><th scope="col" class="num">Score</th>'
            '<th scope="col">Home</th><th scope="col" class="num">Score</th><th scope="col">Site</th>'
            + (
                '<th scope="col"><abbr title="Before Excitement Value">BEV</abbr></th>'
                '<th scope="col"><abbr title="After Excitement Value">AEV</abbr></th>'
                if show_excitement else ""
            )
        )
        kind_label = "scores"

    scope_label = f'Week {week} {kind_label}' if week is not None else f'All season {kind_label}'
    heading = f'{season["label"]} {sport_slug.upper()} · {scope_label}'
    intro = ""
    if has_upcoming:
        intro += '<p><a href="#upcoming">Jump to upcoming games</a></p>'
    if tier := _tier_note(games, provisional):
        intro += f'<p class="spread-hint">{tier}</p>'
    if view == "results" and week is not None:
        from .render_chaos import week_chaos_badge
        intro += week_chaos_badge(con, sport_slug, year, week) or ""
    if sport_slug == "cfb" and week is None and view in ("schedule", "spreads"):
        from .render_bowls import bowls_dropdown_html
        intro += bowls_dropdown_html(con, year)
    if has_picks:
        if view == "results":
            intro += '<p class="spread-hint">Select a linked score to see the pregame spread and share the result.</p>'
        elif football_schedule:
            intro += '<p class="spread-hint">Select a spread to open the game card.</p>'
        else:
            intro += '<p class="spread-hint">Select a CORS pick to open its shareable card.</p>'
    if show_excitement:
        exc_link = (
            f' <a href="{_excitement_url(sport_slug, year)}">{year} game excitement</a>'
            if season["has_excitement"]
            else ""
        )
        after = " AEV measures game drama." if show_drama else ""
        intro += f"<p>BEV rates pregame appeal on a 0&ndash;100 scale.{after}{exc_link}</p>"

    if rows_html:
        if week is None and len(rows_html) > _CHUNK_THRESHOLD:
            if view == "schedule":
                cols = ("wk", "team-m", "team-m", "spread", "site") if football_schedule else ("wk", "team-m", "team-m", "site")
            elif view == "spreads":
                cols = ("wk", "team-m", "team-m", "team", "num", "pct", "score") + (("ev",) if show_excitement else ()) + (("ev",) if show_drama else ())
            else:
                cols = ("wk", "team-m", "num", "team-m", "num", "site") + (("ev", "ev") if show_excitement else ())
            groups = _group_rows_by_week(
                games, rows_html, lambda g: int(g["week"]), preseason_zero=(sport_slug == "cbb")
            )
            table_html = render_chunked_table(
                groups,
                headers,
                cols,
                table_class="football-schedule" if football_schedule else "",
                wrap_tabindex=False,
                row_h_desk="2.0rem",
                row_h_mob="5.4rem" if football_schedule else "2.5rem",
            )
            content = f"{intro}{table_html}"
        else:
            table_attrs = ' class="football-schedule"' if football_schedule else ""
            content = (f'{intro}<div class="table-scroll"><table{table_attrs}><thead><tr>{headers}</tr></thead>'
                       f'<tbody>{"".join(rows_html)}</tbody></table></div>')
    else:
        content = "<p>No games recorded for this selection.</p>"

    related = [(f"/{sport_slug}/{year}", f'{season["label"]} season')]
    if sport_slug == "cfb" and week is None:
        if view != "schedule":
            related.append((f"/cfb/{year}/schedule", "Full schedule"))
        if view != "spreads":
            related.append((f"/cfb/{year}/spreads", "CORS spreads"))
        from .render_bowls import _has_bowls
        if _has_bowls(con, year):
            related.append((f"/cfb/{year}/bowls", "Bowl games"))
    if week is not None:
        if con.execute("SELECT 1 FROM checkpoints WHERE season_id=? AND code=?",
                       (season["season_id"], f"W{week}")).fetchone():
            related.append((f"/{sport_slug}/{year}/w{week}", f"Week {week} rankings"))
        for alt_view, alt_lbl in (("results", "Scores"), ("spreads", "Spreads"), ("schedule", "Schedule")):
            if alt_view != view:
                related.append((f"/{sport_slug}/{year}/w{week}/{alt_view}", f"Week {week} {alt_lbl.lower()}"))

    path = f"/{sport_slug}/{year}" + (f"/w{week}" if week is not None else "") + f"/{view}"
    finals = sum(1 for g in games if g["home_score"] is not None and g["away_score"] is not None)
    if view == "results":
        summary = f"{plural(finals, 'final score')} from {plural(len(games), 'game')}"
    elif view == "spreads":
        summary = f"CORS picks, margins and win chances for {plural(len(games), 'game')}"
    else:
        summary = f"{plural(len(games), 'scheduled game')} with sites"
    scope = f"Week {week}" if week is not None else "full-season"
    description = (f'{season["label"]} {season["sport_name"].lower()} {scope} {kind_label}: {summary}.'
                   if games else f'{season["label"]} {season["sport_name"].lower()} {scope} {kind_label}.')
    crumbs = sport_crumbs(sport_slug, (_season_url(sport_slug, year), f'{season["label"]} season'))
    crumbs.append((path, scope_label))
    return (
        _layout(con, f"{heading} | SportsRank", f"<h1>{escape(heading)}</h1>{content}",
                active=sport_slug, related_nav=related, sport_slug=sport_slug,
                canonical_path=path, description=description, breadcrumbs=crumbs),
        bool(season["is_final"]),
    )


def render_honors(con: sqlite3.Connection, sport_slug: str, kind: str) -> str | None:
    """Render champions (rank=1) or last-place finishers (max rank) from FINAL rankings."""
    sport = con.execute("SELECT * FROM sports WHERE slug = ?", (sport_slug,)).fetchone()
    if sport is None:
        return None
    if kind == "champions":
        title = "National champions" if sport_slug == "cfb" else "Season champions"
        rows = con.execute(
            """
            SELECT sn.year, sn.label AS season_label, p.slug, p.canonical_name, p.mark_path,
                   r.rank, r.conference, r.record_text, r.rating
            FROM rankings r
            JOIN checkpoints cp ON cp.checkpoint_id = r.checkpoint_id AND cp.code = 'FINAL'
            JOIN seasons sn ON sn.season_id = cp.season_id AND sn.sport_id = ?
            JOIN programs p ON p.program_id = r.program_id
            WHERE r.rank = 1
            ORDER BY sn.year DESC
            """,
            (sport["sport_id"],),
        ).fetchall()
    else:
        title = "Last-place finishers"
        rows = con.execute(
            """
            SELECT sn.year, sn.label AS season_label, p.slug, p.canonical_name, p.mark_path,
                   r.rank, r.conference, r.record_text, r.rating
            FROM rankings r
            JOIN checkpoints cp ON cp.checkpoint_id = r.checkpoint_id AND cp.code = 'FINAL'
            JOIN seasons sn ON sn.season_id = cp.season_id AND sn.sport_id = ?
            JOIN programs p ON p.program_id = r.program_id
            WHERE r.rank = (SELECT MAX(r2.rank) FROM rankings r2 WHERE r2.checkpoint_id = r.checkpoint_id)
            ORDER BY sn.year DESC
            """,
            (sport["sport_id"],),
        ).fetchall()

    conf_pages = _conference_paths_for_sport(con, sport_slug)
    tr_html = []
    for r in rows:
        conf = r["conference"] or ""
        if conf and conf != _MISSING:
            c_path = f"/{sport_slug}/conferences/{_conference_slug(conf)}/{r['year']}"
            conf_html = f'<a href="{escape(c_path)}">{escape(conf)}</a>' if c_path in conf_pages else escape(conf)
        else:
            conf_html = _MISSING
        tr_html.append(
            f'<tr><td><a href="{_season_url(sport_slug, r["year"])}">{escape(r["season_label"])}</a></td>'
            f'<td>{_team_label(r["canonical_name"], f"/{sport_slug}/teams/{r["slug"]}/{r["year"]}", r["mark_path"])}</td>'
            f'<td class="num">{r["rank"]}</td>'
            f"<td>{conf_html}</td>"
            f'<td class="num">{escape(r["record_text"])}</td>'
            f'<td class="num">{escape(r["rating"])}</td></tr>'
        )
    table = (
        '<div class="table-scroll"><table data-sortable><thead><tr>'
        '<th scope="col">Season</th><th scope="col">Team</th><th scope="col">Final rank</th><th scope="col">Conference</th>'
        '<th scope="col" class="num">Record</th><th scope="col" class="num">CORS rating</th>'
        f'</tr></thead><tbody>{"".join(tr_html)}</tbody></table></div>'
    )
    other = ("last-place", "Last-place finishers") if kind == "champions" else ("champions", "National champions")
    related = [(f"/{sport_slug}", sport["name"]), (f"/{sport_slug}/history/{other[0]}", other[1])]
    if sport_slug == "cbb":
        related.append(("/cbb/history/ncaa-champions", "NCAA tournament champions"))
    if conf_pages:
        related.append((f"/{sport_slug}/history/conference-honors", "Best and worst conferences by year"))
    sport_words = SPORT_NAMES.get(sport_slug, sport["name"]).lower()
    if rows:
        latest = rows[0]
        span = (latest["season_label"] if len(rows) == 1
                else f'{rows[-1]["season_label"]} to {latest["season_label"]}')
        if kind == "champions":
            lead = f'Every final CORS No. 1 in {sport_words}, {span}'
            latest_note = f'Latest: {latest["canonical_name"]} ({latest["record_text"]}).'
        else:
            lead = f'The lowest-ranked team in each final CORS ranking in {sport_words}, {span}'
            latest_note = f'Latest: {latest["canonical_name"]}.'
        description = f"{lead}. {latest_note}"
    else:
        description = f"{title} in {sport_words} by final CORS ranking."
    path = f"/{sport_slug}/history/{kind}"
    return _layout(
        con,
        f"{title} | SportsRank",
        f"<h1>{escape(title)}</h1>{table}",
        active=sport_slug,
        related_nav=related,
        sport_slug=sport_slug,
        sortable=True,
        canonical_path=path,
        description=description,
        breadcrumbs=sport_crumbs(sport_slug, (path, title)),
    )


def _fmt_pct(value) -> str:
    if value in (None, ""):
        return _MISSING
    return f"{float(value) * 100:.1f}%"


def _fmt_num(value) -> str:
    if value in (None, ""):
        return _MISSING
    return f"{float(value):.2f}"


def render_performance_index(con: sqlite3.Connection) -> str | None:
    sport = con.execute("SELECT * FROM sports WHERE slug = 'cfb'").fetchone()
    if sport is None:
        return None
    rows = con.execute(
        "SELECT year, summary_json FROM performance_seasons WHERE sport_id = ? ORDER BY year DESC",
        (sport["sport_id"],),
    ).fetchall()
    if not rows:
        return None

    tot_games = tot_su_w = tot_su_l = tot_su_t = 0
    tot_cov = tot_nocov = tot_push = 0
    tot_mkt_games = tot_mkt_w = tot_mkt_l = tot_mkt_p = tot_mkt_np = tot_missing_mkt = 0
    weighted_mae = weighted_sq = 0.0
    paired_cors_mae_sum = paired_mkt_mae_sum = 0.0

    tr_html = []
    for r in rows:
        s = json.loads(r["summary_json"])
        g = int(s.get("game_count", 0))
        su_w = int(s.get("straight_up_wins", 0))
        su_l = int(s.get("straight_up_losses", 0))
        su_t = int(s.get("straight_up_ties", 0))
        cov = int(s.get("covers", 0))
        nocov = int(s.get("no_covers", 0))
        push = int(s.get("pushes", 0))
        mg = int(s.get("market_games", 0))
        mw = int(s.get("market_wins", 0))
        ml = int(s.get("market_losses", 0))
        mp = int(s.get("market_pushes", 0))
        mnp = int(s.get("market_no_picks", 0))

        tot_games += g
        tot_su_w += su_w
        tot_su_l += su_l
        tot_su_t += su_t
        tot_cov += cov
        tot_nocov += nocov
        tot_push += push
        tot_mkt_games += mg
        tot_mkt_w += mw
        tot_mkt_l += ml
        tot_mkt_p += mp
        tot_mkt_np += mnp
        tot_missing_mkt += int(s.get("missing_market_lines", 0))
        if s.get("mae") is not None:
            weighted_mae += float(s["mae"]) * g
        if s.get("rmse") is not None:
            weighted_sq += (float(s["rmse"]) ** 2) * g
        if mg and s.get("paired_cors_mae") is not None:
            paired_cors_mae_sum += float(s["paired_cors_mae"]) * mg
        if mg and s.get("market_mae") is not None:
            paired_mkt_mae_sum += float(s["market_mae"]) * mg

        tr_html.append(
            f'<tr><td><a href="/cfb/performance/{r["year"]}">{r["year"]}</a></td>'
            f"<td>{g}</td><td>{su_w}</td><td>{su_l}</td><td>{su_t}</td>"
            f"<td>{cov}</td><td>{nocov}</td><td>{push}</td>"
            f'<td>{_fmt_num(s.get("mae"))}</td><td>{_fmt_num(s.get("rmse"))}</td>'
            f"<td>{mg}</td><td>{mw}</td><td>{ml}</td>"
            f'<td>{_fmt_pct(s.get("market_ats_percentage"))}</td>'
            f'<td>{_fmt_num(s.get("paired_cors_mae"))}</td><td>{_fmt_num(s.get("market_mae"))}</td></tr>'
        )

    su_pct = (100.0 * tot_su_w / (tot_su_w + tot_su_l)) if (tot_su_w + tot_su_l) else 0.0
    cov_pct = (100.0 * tot_cov / (tot_cov + tot_nocov)) if (tot_cov + tot_nocov) else 0.0
    mae_all = (weighted_mae / tot_games) if tot_games else 0.0
    rmse_all = ((weighted_sq / tot_games) ** 0.5) if tot_games else 0.0
    mkt_pct = (100.0 * tot_mkt_w / (tot_mkt_w + tot_mkt_l)) if (tot_mkt_w + tot_mkt_l) else 0.0
    p_cors_mae = (paired_cors_mae_sum / tot_mkt_games) if tot_mkt_games else 0.0
    p_mkt_mae = (paired_mkt_mae_sum / tot_mkt_games) if tot_mkt_games else 0.0

    latest_year = rows[0]["year"]
    body = (
        '<div class="sr-report sr-report-index">'
        "<h1>CORS model performance</h1>"
        '<div class="sr-report-comparison"><section><h2>Forecast accuracy</h2>'
        f'<p class="metrics"><strong>{tot_games:,} FBS matchups</strong> · '
        f"Winner accuracy {su_pct:.1f}% ({tot_su_w:,}–{tot_su_l:,}; {tot_su_t:,} ties)<br>"
        f"CORS line coverage {cov_pct:.1f}% ({tot_cov:,}–{tot_nocov:,}; {tot_push:,} pushes)<br>"
        f"MAE {mae_all:.2f} points · RMSE {rmse_all:.2f} points</p></section>"
        "<section><h2>Market comparison</h2>"
        f'<p class="metrics">Market ATS {mkt_pct:.1f}% ({tot_mkt_w:,}–{tot_mkt_l:,}; {tot_mkt_p:,} pushes; {tot_mkt_np:,} no picks)<br>'
        f"{tot_mkt_games:,} paired games · CORS MAE {p_cors_mae:.2f} / market MAE {p_mkt_mae:.2f} points<br>"
        f"{tot_missing_mkt:,} missing lines</p></section></div>"
        f'<p><a href="/cfb/performance/{latest_year}">Current forecasts and results</a> · '
        '<a href="/cfb/performance/explore">Explore model performance</a></p>'
        f"<h2>Season summaries ({len(rows)} seasons)</h2>"
        '<div class="scroll"><table><thead><tr>'
        "<th>Season</th><th>Games</th><th>Wins</th><th>Losses</th><th>Ties</th>"
        "<th>Covers</th><th>No covers</th><th>Pushes</th><th>MAE</th><th>RMSE</th>"
        "<th>Paired</th><th>Mkt W</th><th>Mkt L</th><th>ATS %</th><th>CORS MAE</th><th>Mkt MAE</th>"
        f'</tr></thead><tbody>{"".join(tr_html)}</tbody></table></div></div>'
    )
    return _layout(
        con,
        "College Football Forecast Accuracy | SportsRank",
        body,
        active="performance",
        extra_css=("/cfb/assets/report-pages.css",),
        canonical_path="/cfb/performance",
        description=(f"CORS college football forecasts over {plural(len(rows), 'season')}: {su_pct:.1f}% winner accuracy "
                     f"in {plural(tot_games, 'FBS matchup')}, {mae_all:.2f}-point MAE, and results against market spreads."),
        breadcrumbs=sport_crumbs("cfb", ("/cfb/performance", "Model performance")),
    )


def render_performance_season(con: sqlite3.Connection, year: int) -> tuple[str | None, bool]:
    sport = con.execute("SELECT * FROM sports WHERE slug = 'cfb'").fetchone()
    if sport is None:
        return None, False
    row = con.execute(
        "SELECT report_json_zlib FROM performance_seasons WHERE sport_id = ? AND year = ?",
        (sport["sport_id"], year),
    ).fetchone()
    if row is None:
        return None, False

    season = con.execute(
        "SELECT is_final FROM seasons WHERE sport_id = ? AND year = ?", (sport["sport_id"], year)
    ).fetchone()
    is_final = bool(season["is_final"]) if season else True

    report = json.loads(zlib.decompress(row["report_json_zlib"]).decode("utf-8"))
    s = report.get("summary", {})
    weekly = report.get("weekly", [])
    games = report.get("games", [])
    upcoming = report.get("upcoming", [])
    wins = int(s.get("straight_up_wins", 0))
    decided = wins + int(s.get("straight_up_losses", 0))
    accuracy = _fmt_pct(s.get("straight_up_percentage"))
    winner_summary = ""
    if decided:
        rate = f" ({accuracy})" if accuracy != _MISSING else ""
        winner_summary = f"CORS got {wins:,} of {decided:,} graded winner picks right in {year}{rate}."

    upcoming_html = ""
    if upcoming:
        up_rows = [
            f'<tr><td>W{u.get("week", "")}</td>'
            f'<td>{escape(str(u.get("away", "")))}</td>'
            f'<td>{escape(str(u.get("home", "")))}</td>'
            f'<td>{escape(str(u.get("home_handicap", _MISSING)))}</td>'
            f'<td>{escape(str(u.get("provider") or u.get("market_provider") or _MISSING))}</td>'
            f'<td>{escape(str(u.get("market_home_handicap") if u.get("market_home_handicap") is not None else _MISSING))}</td>'
            f'<td>{escape(str(u.get("market_pick") or _MISSING))}</td>'
            f'<td>{escape(str(u.get("status") or "Pending result"))}</td></tr>'
            for u in upcoming
        ]
        up_heads = (
            "<th>Week</th><th>Away</th><th>Home</th><th>CORS spread (home)</th>"
            "<th>Provider</th><th>Provider spread (home)</th><th>Market pick</th><th>Status</th>"
        )
        up_table = render_chunked_table(
            _group_rows_by_week(upcoming, up_rows, lambda u: u.get("week", "")),
            up_heads,
            ("wk", "team", "team", "line", "status-w", "line", "team", "status-w"),
            wrap_class="scroll",
            wrap_tabindex=False,
        )
        upcoming_html = f"<h2>Ungraded forecasts ({len(upcoming)})</h2>{up_table}"

    weekly_rows = "".join(
        f'<tr><td>Week {w["week"]}</td><td>{w.get("game_count", 0)}</td>'
        f'<td>{w.get("straight_up_wins", 0)}–{w.get("straight_up_losses", 0)}</td>'
        f'<td>{w.get("covers", 0)}–{w.get("no_covers", 0)}</td>'
        f'<td>{_fmt_num(w.get("mae"))}</td><td>{_fmt_num(w.get("rmse"))}</td>'
        f'<td>{w.get("market_wins", 0)}–{w.get("market_losses", 0)}</td>'
        f'<td>{_fmt_pct(w.get("market_ats_percentage"))}</td></tr>'
        for w in weekly
    )

    game_rows = [
        f'<tr><td>W{g["week"]}</td><td>{escape(str(g.get("away", "")))}</td>'
        f'<td>{escape(str(g.get("home", "")))}</td>'
        f'<td>{escape(str(g.get("home_handicap", _MISSING)))}</td>'
        f'<td>{escape(str(g.get("market_home_handicap") or _MISSING))}</td>'
        f'<td>{g.get("away_score", _MISSING)}–{g.get("home_score", _MISSING)}</td>'
        f'<td>{escape(str(g.get("straight_up") or _MISSING))}</td>'
        f'<td>{escape(str(g.get("market_ats") or _MISSING))}</td></tr>'
        for g in games
    ]
    game_heads = (
        "<th>Week</th><th>Away</th><th>Home</th><th>CORS line</th><th>Market line</th>"
        "<th>Score (A–H)</th><th>Winner</th><th>Market ATS</th>"
    )
    games_table = render_chunked_table(
        _group_rows_by_week(games, game_rows, lambda g: g["week"]),
        game_heads,
        ("wk", "team", "team", "line", "line", "score", "status", "status"),
        wrap_class="scroll",
        wrap_tabindex=False,
        row_h_mob="2.05rem",
    )

    body = (
        '<div class="sr-report sr-report-matchups">'
        f"<h1>{year} CORS model performance</h1>"
        f'<p class="metrics">{winner_summary or "Winner accuracy unavailable."}<br>'
        f'<strong>{s.get("game_count", 0):,} FBS matchups</strong> · {s.get("straight_up_ties", 0):,} ties<br>'
        f'MAE {_fmt_num(s.get("mae"))} · RMSE {_fmt_num(s.get("rmse"))}'
        + (
            f'<br>Market ATS {_fmt_pct(s.get("market_ats_percentage"))} '
            f'({s.get("market_wins", 0)}–{s.get("market_losses", 0)}; {s.get("market_games", 0)} paired games)'
            if s.get("market_games") else ""
        )
        + "</p>"
        f"{upcoming_html}"
        '<h2 id="weekly-performance">By week</h2><div class="scroll"><table><thead><tr>'
        "<th>Week</th><th>Games</th><th>Winner W–L</th><th>Cover W–L</th>"
        "<th>MAE</th><th>RMSE</th><th>Market ATS</th><th>ATS %</th>"
        f'</tr></thead><tbody>{weekly_rows}</tbody></table></div>'
        f'<h2 id="game-results">Matchups ({len(games)})</h2>{games_table}</div>'
    )
    related = [("/cfb/performance", "All seasons"), (f"/cfb/{year}", f"{year} standings")]
    return (
        _layout(
            con,
            f"{year} College Football Forecast Accuracy | SportsRank",
            body,
            active="performance",
            extra_css=("/cfb/assets/report-pages.css",),
            related_nav=related,
            canonical_path=f"/cfb/performance/{year}",
            description=f"{winner_summary} See {year} college football forecast results and scoring-margin errors by matchup.".strip(),
            breadcrumbs=sport_crumbs("cfb", ("/cfb/performance", "Model performance"), (f"/cfb/performance/{year}", str(year))),
        ),
        is_final,
    )


def _grade_cbb_game(home_margin: float, actual_margin: int) -> tuple[str, str, float]:
    err = abs(actual_margin - home_margin)
    if home_margin == 0.0:
        return "pick_em", "no_pick", err
    if (home_margin > 0 and actual_margin > 0) or (home_margin < 0 and actual_margin < 0):
        su = "correct"
    else:
        su = "incorrect"
    if abs(actual_margin - home_margin) < 1e-9:
        cov = "push"
    elif (home_margin > 0 and actual_margin > home_margin) or (home_margin < 0 and actual_margin < home_margin):
        cov = "cover"
    else:
        cov = "no_cover"
    return su, cov, err


def build_cbb_performance_report(con: sqlite3.Connection, year: int) -> dict | None:
    """Compute a CBB season performance report dynamically from normalized SQLite games."""
    season = con.execute(
        "SELECT sn.*, s.sport_id FROM seasons sn JOIN sports s ON s.sport_id = sn.sport_id "
        "WHERE s.slug = 'cbb' AND sn.year = ? AND sn.is_ranked = 1",
        (year,),
    ).fetchone()
    if season is None:
        return None
    rows = con.execute(
        "SELECT week, start_utc, home_school, away_school, neutral_site, home_handicap, home_score, away_score, "
        "home_division, away_division FROM games "
        "WHERE season_id = ? AND status != 'cancelled' AND (start_utc != '' OR home_score IS NOT NULL) "
        "AND home_handicap IS NOT NULL AND home_division IN ('', 'd1') AND away_division IN ('', 'd1') "
        "ORDER BY week ASC, start_utc ASC, game_id ASC",
        (season["season_id"],),
    ).fetchall()

    def _agg(items: list[tuple[float, int]]) -> dict:
        n = len(items)
        if not n:
            return {
                "games": 0, "wins": 0, "losses": 0, "pick_ems": 0, "winner_accuracy": None,
                "covers": 0, "no_covers": 0, "pushes": 0, "line_coverage": None, "mae": None, "rmse": None,
            }
        w = l = pe = cov = noc = pu = 0
        ae_sum = se_sum = 0.0
        for hm, act in items:
            su, cv, err = _grade_cbb_game(hm, act)
            ae_sum += err
            se_sum += err * err
            if su == "correct":
                w += 1
            elif su == "incorrect":
                l += 1
            else:
                pe += 1
            if cv == "cover":
                cov += 1
            elif cv == "no_cover":
                noc += 1
            elif cv == "push":
                pu += 1
        return {
            "games": n,
            "wins": w,
            "losses": l,
            "pick_ems": pe,
            "winner_accuracy": round(w / (w + l), 6) if (w + l) else None,
            "covers": cov,
            "no_covers": noc,
            "pushes": pu,
            "line_coverage": round(cov / (cov + noc), 6) if (cov + noc) else None,
            "mae": round(ae_sum / n, 4),
            "rmse": round((se_sum / n) ** 0.5, 4),
        }

    eval_pairs: list[tuple[float, int]] = []
    by_wk: dict[int, list[tuple[float, int]]] = defaultdict(list)
    games_out = []
    upcoming_out = []
    for g in rows:
        wk = int(g["week"])
        hc = float(g["home_handicap"])
        hm = -hc
        pred = "Pick’em" if hm == 0.0 else (g["home_school"] if hm > 0 else g["away_school"])
        cp_lbl = "Preseason" if wk == 0 else f"Week {wk}"
        if g["home_score"] is not None and g["away_score"] is not None:
            actual = int(g["home_score"]) - int(g["away_score"])
            su, cv, err = _grade_cbb_game(hm, actual)
            eval_pairs.append((hm, actual))
            by_wk[wk].append((hm, actual))
            games_out.append({
                "week": wk,
                "start_utc": g["start_utc"],
                "home": g["home_school"],
                "away": g["away_school"],
                "neutral_site": bool(g["neutral_site"]),
                "checkpoint": cp_lbl,
                "home_handicap": round(hc, 2),
                "predicted_winner": pred,
                "home_score": int(g["home_score"]),
                "away_score": int(g["away_score"]),
                "actual_home_margin": actual,
                "straight_up": su,
                "cors_line_coverage": cv,
                "absolute_error": round(err, 2),
                "status": "Evaluated",
            })
        else:
            upcoming_out.append({
                "week": wk,
                "start_utc": g["start_utc"],
                "home": g["home_school"],
                "away": g["away_school"],
                "neutral_site": bool(g["neutral_site"]),
                "home_handicap": round(hc, 2),
                "predicted_winner": pred,
                "status": "Pending",
            })

    weekly_out = [
        {"week": wk, "checkpoint": "Preseason" if wk == 0 else f"Week {wk}", **_agg(pairs)}
        for wk, pairs in sorted(by_wk.items())
    ]
    return {
        "schema_version": "cbb-cors-performance/v1",
        "season": year,
        "season_label": season["label"],
        "model": season["model_version"] or "CORS v1.1.0",
        "summary": _agg(eval_pairs),
        "weekly": weekly_out,
        "games": games_out,
        "upcoming": upcoming_out,
    }


def render_cbb_performance_index(con: sqlite3.Connection) -> str | None:
    sport = con.execute("SELECT * FROM sports WHERE slug = 'cbb'").fetchone()
    if sport is None:
        return None
    rows = con.execute(
        "SELECT ps.year, sn.label, ps.summary_json FROM performance_seasons ps "
        "JOIN seasons sn ON sn.sport_id = ps.sport_id AND sn.year = ps.year "
        "WHERE ps.sport_id = ? ORDER BY ps.year DESC",
        (sport["sport_id"],),
    ).fetchall()
    if not rows:
        return None

    tot_g = tot_w = tot_l = tot_pe = tot_cov = tot_noc = tot_pu = 0
    w_mae = w_sq = 0.0
    tr_list = []
    for r in rows:
        s = json.loads(r["summary_json"])
        g = int(s.get("games", 0))
        w = int(s.get("wins", 0))
        l = int(s.get("losses", 0))
        pe = int(s.get("pick_ems", 0))
        cov = int(s.get("covers", 0))
        noc = int(s.get("no_covers", 0))
        pu = int(s.get("pushes", 0))
        tot_g += g
        tot_w += w
        tot_l += l
        tot_pe += pe
        tot_cov += cov
        tot_noc += noc
        tot_pu += pu
        if s.get("mae") is not None:
            w_mae += float(s["mae"]) * g
        if s.get("rmse") is not None:
            w_sq += (float(s["rmse"]) ** 2) * g
        tr_list.append(
            f'<tr><td><a href="/cbb/performance/{r["year"]}">{escape(r["label"])}</a></td>'
            f'<td class="num">{g:,}</td><td class="num">{w:,}</td><td class="num">{l:,}</td>'
            f'<td class="num">{pe:,}</td><td class="num">{_fmt_pct(s.get("winner_accuracy"))}</td>'
            f'<td class="num">{cov:,}</td><td class="num">{noc:,}</td><td class="num">{pu:,}</td>'
            f'<td class="num">{_fmt_pct(s.get("line_coverage"))}</td>'
            f'<td class="num">{_fmt_num(s.get("mae"))}</td><td class="num">{_fmt_num(s.get("rmse"))}</td></tr>'
        )

    su_pct = (100.0 * tot_w / (tot_w + tot_l)) if (tot_w + tot_l) else 0.0
    cov_pct = (100.0 * tot_cov / (tot_cov + tot_noc)) if (tot_cov + tot_noc) else 0.0
    mae_all = (w_mae / tot_g) if tot_g else 0.0
    rmse_all = ((w_sq / tot_g) ** 0.5) if tot_g else 0.0
    editions = con.execute(
        "SELECT slug, title FROM editions WHERE sport_id = ? ORDER BY slug DESC",
        (sport["sport_id"],),
    ).fetchall()
    ed_html = ""
    if editions:
        ed_rows = "".join(
            f'<tr><td><a href="/cbb/editions/{escape(e["slug"])}">{escape(e["slug"])}</a></td>'
            f'<td>{escape(e["title"])}</td></tr>'
            for e in editions
        )
        ed_html = (
            '<h2>Dated pregame forecasts</h2><div class="table-scroll" tabindex="0"><table>'
            '<thead><tr><th scope="col">Edition</th><th scope="col">Title</th></tr></thead>'
            f"<tbody>{ed_rows}</tbody></table></div>"
        )

    body = (
        '<div class="sr-report sr-report-index">'
        "<h1>CORS model performance</h1>"
        '<nav class="sr-report-nav" aria-label="Performance"><a href="/cbb">Basketball record book</a> · '
        '<a href="/cbb/performance/explore">Explore model performance</a> · '
        '<a href="/cbb/tournaments">March Madness</a></nav>'
        f'<p class="metrics"><strong>{tot_g:,} Division I matchups</strong> · '
        f"Winner accuracy {su_pct:.1f}% ({tot_w:,}–{tot_l:,}; {tot_pe:,} pick’ems)<br>"
        f"CORS line coverage {cov_pct:.1f}% ({tot_cov:,}–{tot_noc:,}; {tot_pu:,} pushes)<br>"
        f"MAE {mae_all:.2f} points · RMSE {rmse_all:.2f} points</p>"
        f"<h2>Season summaries ({len(rows)} seasons)</h2>"
        '<div class="table-scroll" tabindex="0"><table><thead><tr>'
        '<th scope="col">Season</th><th scope="col" class="num">Games</th><th scope="col" class="num">Wins</th>'
        '<th scope="col" class="num">Losses</th><th scope="col" class="num">Pick’ems</th>'
        '<th scope="col" class="num">Winner accuracy</th><th scope="col" class="num">Covers</th>'
        '<th scope="col" class="num">No covers</th><th scope="col" class="num">Pushes</th>'
        '<th scope="col" class="num">Line coverage</th><th scope="col" class="num">MAE (pts)</th>'
        '<th scope="col" class="num">RMSE (pts)</th>'
        f'</tr></thead><tbody>{"".join(tr_list)}</tbody></table></div>{ed_html}</div>'
    )
    return _layout(
        con,
        "Men’s College Basketball Forecast Accuracy | SportsRank",
        body,
        active="performance",
        extra_css=("/cfb/assets/report-pages.css",),
        sport_slug="cbb",
        canonical_path="/cbb/performance",
        description=(f"CORS men’s Division I basketball forecasts over {plural(len(rows), 'season')}: {su_pct:.1f}% winner "
                     f"accuracy in {plural(tot_g, 'matchup')} and {mae_all:.2f}-point MAE, by season."),
        breadcrumbs=sport_crumbs("cbb", ("/cbb/performance", "Model performance")),
    )


def render_cbb_performance_season(con: sqlite3.Connection, year: int) -> tuple[str | None, bool]:
    report = build_cbb_performance_report(con, year)
    if report is None:
        return None, False
    season = con.execute(
        "SELECT is_final, label FROM seasons sn JOIN sports s ON s.sport_id = sn.sport_id "
        "WHERE s.slug = 'cbb' AND sn.year = ?",
        (year,),
    ).fetchone()
    is_final = bool(season["is_final"]) if season else True
    s = report["summary"]
    weekly = report["weekly"]
    games = report["games"]
    upcoming = report["upcoming"]

    weekly_rows = "".join(
        f'<tr><td><a href="/cbb/seasons/{year}/weeks/{w["week"]}">{escape(w["checkpoint"])}</a></td>'
        f'<td class="num">{w["games"]:,}</td><td class="num">{w["wins"]:,}</td><td class="num">{w["losses"]:,}</td>'
        f'<td class="num">{w["pick_ems"]:,}</td><td class="num">{_fmt_pct(w["winner_accuracy"])}</td>'
        f'<td class="num">{w["covers"]:,}</td><td class="num">{w["no_covers"]:,}</td>'
        f'<td class="num">{w["pushes"]:,}</td><td class="num">{_fmt_pct(w["line_coverage"])}</td>'
        f'<td class="num">{_fmt_num(w["mae"])}</td><td class="num">{_fmt_num(w["rmse"])}</td></tr>'
        for w in weekly
    )

    up_html = ""
    if upcoming:
        up_rows = [
            f'<tr><td><a href="/cbb/seasons/{year}/weeks/{u["week"]}">{u["week"]}</a></td>'
            f'<td>{escape(u["home"])}</td><td>{escape(u["away"])}</td>'
            f'<td>{"Neutral" if u["neutral_site"] else "Home"}</td>'
            f'<td class="num">{u["home_handicap"]:+.2f}</td><td>{escape(u["predicted_winner"])}</td></tr>'
            for u in upcoming
        ]
        up_heads = "<th>Week</th><th>Home</th><th>Away</th><th>Court</th><th>Home handicap</th><th>CORS pick</th>"
        up_table = render_chunked_table(
            _group_rows_by_week(upcoming, up_rows, lambda u: int(u["week"]), preseason_zero=True),
            up_heads,
            ("wk", "team", "team", "court", "line", "team"),
        )
        up_html = f"<h2>Pending forecasts ({len(upcoming)})</h2>{up_table}"

    game_rows = [
        f'<tr><td><a href="/cbb/seasons/{year}/weeks/{g["week"]}">{g["week"]}</a></td>'
        f'<td>{escape(g["home"])}</td><td>{escape(g["away"])}</td>'
        f'<td>{"Neutral" if g["neutral_site"] else "Home"}</td>'
        f'<td class="num">{g["home_handicap"]:+.2f}</td><td>{escape(g["predicted_winner"])}</td>'
        f'<td class="num">{g["home_score"]}–{g["away_score"]}</td>'
        f'<td>{escape(g["straight_up"])}</td><td>{escape(g["cors_line_coverage"])}</td>'
        f'<td class="num">{g["absolute_error"]:.2f}</td></tr>'
        for g in games
    ]
    game_heads = (
        '<th>Week</th><th>Home</th><th>Away</th><th>Court</th><th class="num">Home handicap</th>'
        '<th>CORS pick</th><th class="num">Score (H–A)</th><th>Winner</th><th>Coverage</th><th class="num">Error</th>'
    )
    games_table = render_chunked_table(
        _group_rows_by_week(games, game_rows, lambda g: int(g["week"]), preseason_zero=True),
        game_heads,
        ("wk", "team", "team", "court", "line", "team", "score", "status", "status", "num"),
    )
    label = report["season_label"]
    body = (
        '<div class="sr-report sr-report-matchups">'
        f"<h1>{escape(label)} CORS model performance</h1>"
        f'<p class="metrics"><strong>{s["games"]:,} Division I matchups</strong> · '
        f'Winner accuracy {_fmt_pct(s["winner_accuracy"])} ({s["wins"]:,}–{s["losses"]:,}; {s["pick_ems"]:,} pick’ems)<br>'
        f'CORS line coverage {_fmt_pct(s["line_coverage"])} ({s["covers"]:,}–{s["no_covers"]:,}; {s["pushes"]:,} pushes)<br>'
        f'MAE {_fmt_num(s["mae"])} points · RMSE {_fmt_num(s["rmse"])} points</p>'
        f"{up_html}"
        '<h2 id="weekly-performance">By week</h2><div class="table-scroll" tabindex="0"><table><thead><tr>'
        '<th>Week</th><th class="num">Games</th><th class="num">Wins</th><th class="num">Losses</th>'
        '<th class="num">Pick’ems</th><th class="num">Accuracy</th><th class="num">Covers</th>'
        '<th class="num">No covers</th><th class="num">Pushes</th><th class="num">Coverage</th>'
        '<th class="num">MAE</th><th class="num">RMSE</th>'
        f'</tr></thead><tbody>{weekly_rows}</tbody></table></div>'
        f'<h2 id="game-results">Matchups ({len(games):,})</h2>{games_table}</div>'
    )
    related = [("/cbb/performance", "All seasons"), (f"/cbb/seasons/{year}", f"{label} season")]
    return (
        _layout(
            con,
            f"{label} Men’s College Basketball Forecast Accuracy | SportsRank",
            body,
            active="performance",
            extra_css=("/cfb/assets/report-pages.css",),
            related_nav=related,
            sport_slug="cbb",
            canonical_path=f"/cbb/performance/{year}",
            description=(f"{label} CORS men’s basketball forecasts: {_fmt_pct(s['winner_accuracy'])} winner accuracy in "
                         f"{plural(s['games'], 'Division I matchup')}, {_fmt_num(s['mae'])}-point MAE, by week and matchup."
                         if s["games"] else
                         f"{label} CORS men’s basketball forecast accuracy and scoring-margin errors by week and matchup."),
            breadcrumbs=sport_crumbs("cbb", ("/cbb/performance", "Model performance"), (f"/cbb/performance/{year}", label)),
        ),
        is_final,
    )


def render_edition(con: sqlite3.Connection, sport_slug: str, edition_slug: str) -> str | None:
    row = con.execute(
        "SELECT e.*, s.name AS sport_name FROM editions e "
        "JOIN sports s ON s.sport_id = e.sport_id WHERE s.slug = ? AND e.slug = ?",
        (sport_slug, edition_slug),
    ).fetchone()
    if row is None:
        return None
    rankings = json.loads(zlib.decompress(row["rankings_json_zlib"]).decode("utf-8"))
    forecasts = json.loads(zlib.decompress(row["forecasts_json_zlib"]).decode("utf-8"))
    description = f'Dated {row["sport_name"].lower()} CORS edition'
    if rankings:
        description += f': #1 {rankings[0]["team"]} ({rankings[0]["record"]}) of {plural(len(rankings), "team")}'
    if forecasts:
        description += f", with {plural(len(forecasts), 'pregame forecast')}"
    path = f"/{sport_slug}/editions/{edition_slug}"
    return _layout(
        con,
        row["title"],
        edition_body(row, rankings, forecasts),
        active=sport_slug,
        related_nav=[(f"/{sport_slug}", f'Current {row["sport_name"].lower()}')],
        sport_slug=sport_slug,
        canonical_path=path,
        description=description + ".",
        breadcrumbs=sport_crumbs(sport_slug, (path, row["title"])),
    )


def edition_body(row, rankings, forecasts):
    rank_rows = "".join(
        f'<tr><td class="num">{r["rank"]}</td><th scope="row">{escape(str(r["team"]))}</th>'
        f'<td>{escape(str(r["record"]))}</td><td class="num">{escape(str(r["rating"]))}</td></tr>'
        for r in rankings
    )
    forecast_html = ""
    if forecasts:
        has_bev = any("bev" in f for f in forecasts)
        f_rows = "".join(
            f'<tr><td>{escape(str(f["tipoff"]))}</td><td>{escape(str(f["away"]))}</td>'
            f'<td>{escape(str(f["home"]))}</td><td>{escape(str(f["pick"]))}{" · Cancelled" if f.get("status") == "cancelled" else ""}</td>'
            f'<td class="num">{escape(str(f["margin"]))}</td>'
            + (f'<td class="num">{escape(str(f.get("bev", _MISSING)))}</td>' if has_bev else "")
            + "</tr>"
            for f in forecasts
        )
        prep = f'<p>{escape(row["prepared_at"])}</p>' if row["prepared_at"] else ""
        bev_th = '<th scope="col" class="num">BEV</th>' if has_bev else ""
        forecast_html = (
            f'<section><h2>Game forecasts</h2>{prep}<div class="table-scroll"><table>'
            f"<thead><tr><th>Tipoff (Eastern)</th><th>Away</th><th>Home</th><th>CORS pick</th><th>Margin</th>{bev_th}</tr></thead>"
            f"<tbody>{f_rows}</tbody></table></div></section>"
        )
    return (
        f'<h1>{escape(row["sport_name"])}</h1>'
        f'<p class="edition">{escape(row["cutoff_utc"])}</p>'
        '<section><h2>CORS rankings</h2><div class="table-scroll"><table>'
        '<thead><tr><th scope="col" class="num">Rank</th><th scope="col">Team</th>'
        '<th scope="col">Record</th><th scope="col" class="num">CORS rating</th></tr></thead>'
        f"<tbody>{rank_rows}</tbody></table></div></section>{forecast_html}"
    )


def render_not_found(con: sqlite3.Connection) -> str:
    cfb = con.execute("SELECT current_season FROM sports WHERE slug = 'cfb'").fetchone()
    year = cfb["current_season"] if cfb else 2026
    body = (
        '<div class="missing-page"><h1>Page not found</h1>'
        '<ul class="recovery-links">'
        f'<li><a href="/cfb/{year}">{year} college football standings</a></li>'
        '<li><a href="/cfb/teams">Find a team</a></li>'
        '<li><a href="/cfb">Season archive</a></li>'
        '<li><a href="/cbb">Men’s college basketball</a></li>'
        '<li><a href="/cbb/teams">Basketball programs</a></li>'
        '<li><a href="/cbb/seasons">Basketball seasons</a></li>'
        "</ul></div>"
    )
    return _layout(
        con, "404 · Page not found | SportsRank", body, noindex=True,
        description="This SportsRank page does not exist. Find a team, a season or the current rankings instead.",
    )
