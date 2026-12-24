"""Crawler discovery for the published SQLite release."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timezone
import importlib
import re
import sqlite3
import sys
from xml.etree.ElementTree import Element, SubElement, tostring

from .legacy import PUBLIC_ORIGIN, checkpoint_url, season_url
from .schema import has_cbb_net, has_rating_sources

SITEMAP_PATH = "/sitemap.xml"
SITEMAP_INDEX_PATH = "/sitemaps/index.xml"
SITEMAP_SHARDS = ("core", "cfb-seasons", "cbb-seasons", "conferences")
SITEMAP_MAX_URLS = 50_000
INFO_PATHS = ("/about", "/methodology")
_SITEMAP_NS = "http://www.sitemaps.org/schemas/sitemap/0.9"
_NON_SLUG = re.compile(r"[^a-z0-9]+")

# AI-training and bulk-scraper crawlers. Each is disallowed in robots.txt and, because
# robots.txt is advisory and cached by crawlers, also refused with 403 by the app.
# Search engines and user-initiated fetchers (Claude-User, ChatGPT-User,
# Perplexity-User) are deliberately absent.
BLOCKED_CRAWLERS = (
    "ClaudeBot", "Claude-SearchBot", "Claude-Web", "anthropic-ai",
    "GPTBot", "OAI-SearchBot",
    "CCBot", "Bytespider", "Amazonbot", "meta-externalagent", "meta-webindexer", "FacebookBot",
    "PerplexityBot", "Diffbot", "ImagesiftBot", "Omgilibot", "omgili",
    "cohere-ai", "cohere-training-data-crawler", "AI2Bot", "Ai2Bot-Dolma",
    "Timpibot", "YouBot", "PanguBot", "img2dataset",
    "AhrefsBot", "SemrushBot", "MJ12bot", "DotBot", "DataForSeoBot", "PetalBot",
    "BLEXBot", "barkrowler", "Reflectionbot",
)
# Opt-out tokens that appear only in robots.txt. Googlebot and Applebot do the actual
# fetching, so the request check must never match these.
ROBOTS_ONLY_CRAWLERS = ("Google-Extended", "Applebot-Extended")

_BLOCKED_USER_AGENT = re.compile(
    r"(?<![a-z0-9])(?:" + "|".join(map(re.escape, BLOCKED_CRAWLERS)) + r")(?![a-z0-9])",
    re.IGNORECASE,
)


def is_blocked_crawler(user_agent: str) -> bool:
    return _BLOCKED_USER_AGENT.search(user_agent) is not None


ROBOTS_TXT = (
    "".join(f"User-agent: {name}\n" for name in BLOCKED_CRAWLERS + ROBOTS_ONLY_CRAWLERS)
    + "Disallow: /\n\nUser-agent: *\nAllow: /\n\n"
    + f"Sitemap: {PUBLIC_ORIGIN}{SITEMAP_PATH}\n"
).encode("ascii")


def _hub_paths(con: sqlite3.Connection) -> set[str]:
    """Index pages for each sport, listed only when the data their renderer needs is present."""
    paths = {"/excitement/grades"}
    sports = con.execute(
        "SELECT s.sport_id, s.slug, EXISTS(SELECT 1 FROM seasons sn WHERE sn.sport_id = s.sport_id "
        "AND sn.year = s.current_season) AS has_current FROM sports s WHERE s.slug IN ('cfb', 'cbb')"
    ).fetchall()
    for sport_id, sport, has_current in sports:
        paths.update(f"/{sport}/{page}" for page in (
            "records", "games", "moral-victories", "how-it-aged", "chaos", "home-advantage",
            "resume", "schedule-swap", "victory-chain", "performance/explore",
            "couch-wins", "fluke-or-real", "cliche-court",
            "history/champions", "history/last-place",
        ))
        paths.add("/cfb/playoff" if sport == "cfb" else "/cbb/bracket")
        if sport == "cfb":
            paths.update((
                "/cfb/rewrite-history", "/cfb/rewrite-history/method",
                "/cfb/poll-mixer", "/cfb/why-above", "/cfb/title-audit", "/cfb/dead-heat",
            ))
            if has_rating_sources(con, sport_id):
                paths.add("/cfb/old-money")
        if has_current:
            paths.update((f"/{sport}/simulator", f"/{sport}/movers", f"/{sport}/remaining"))
        conferences = con.execute(
            """
            SELECT MAX(cp.code = sn.latest_checkpoint), MAX(cp.code = 'FINAL')
            FROM rankings r
            JOIN checkpoints cp ON cp.checkpoint_id = r.checkpoint_id
            JOIN seasons sn ON sn.season_id = cp.season_id
            WHERE sn.sport_id = ? AND sn.is_ranked = 1 AND r.conference NOT IN ('', '—')
              AND (cp.code = sn.latest_checkpoint OR cp.code = 'FINAL')
            """,
            (sport_id,),
        ).fetchone()
        if conferences[0]:
            paths.add(f"/{sport}/conferences")
        if conferences[1]:
            paths.add(f"/{sport}/history/conference-honors")

    for sport, metric in con.execute(
        "SELECT DISTINCT s.slug, el.metric FROM excitement_leaders el JOIN sports s ON s.sport_id = el.sport_id "
        "WHERE s.slug IN ('cfb', 'cbb') AND el.metric IN ('AEV', 'BEV')"
    ):
        paths.update((f"/{sport}/excitement/{metric.lower()}", f"/excitement/{metric.lower()}"))

    if sports:
        paths.add("/cliche-court")
    if any(slug == "cbb" for _, slug, _ in sports):
        paths.add("/cbb/thank-you-cards")
    if con.execute(
        "SELECT 1 FROM tournaments t JOIN sports s ON s.sport_id = t.sport_id WHERE s.slug = 'cbb' LIMIT 1"
    ).fetchone():
        paths.add("/cbb/tournaments")
    if con.execute(
        "SELECT 1 FROM ncaa_champions n JOIN sports s ON s.sport_id = n.sport_id WHERE s.slug = 'cbb' LIMIT 1"
    ).fetchone():
        paths.add("/cbb/history/ncaa-champions")
    return paths


def _conference_slug(name: str) -> str:
    return _NON_SLUG.sub("-", name.lower()).strip("-")


def _imported_pages(con: sqlite3.Connection) -> set[str]:
    """Imported HTML is a compatibility fallback and may carry its own metadata."""
    return {row[0] for row in con.execute("SELECT canonical_path FROM pages")}


def _info_routes_wired() -> bool:
    """Only emit /about and /methodology in /sitemap.xml once web.app routes them."""
    app_mod = sys.modules.get("web.app")
    if app_mod is None:
        try:
            app_mod = importlib.import_module("web.app")
        except ImportError:
            return True
    return hasattr(app_mod, "render_about")


def _core_paths(con: sqlite3.Connection, *, include_info_pages: bool = True) -> set[str]:
    paths = {"/", "/changelog"}
    if include_info_pages:
        paths.update(INFO_PATHS)
    sports = {sport for (sport,) in con.execute("SELECT slug FROM sports WHERE slug IN ('cfb', 'cbb')")}
    for sport in sports:
        paths.update((f"/{sport}/teams", "/watch"))
        if sport == "cbb":
            paths.add("/cbb/bubble")
            if has_cbb_net(con):
                paths.add("/cbb/net")
    if {"cfb", "cbb"} <= sports:
        paths.add("/double")

    for sport, year, has_final in con.execute(
        """
        SELECT s.slug, sn.year, MAX(cp.code = 'FINAL')
        FROM seasons sn
        JOIN sports s ON s.sport_id = sn.sport_id
        JOIN checkpoints cp ON cp.season_id = sn.season_id
        WHERE sn.is_ranked = 1 AND s.slug IN ('cfb', 'cbb')
        GROUP BY s.slug, sn.year
        """
    ):
        paths.update((f"/{sport}", season_url(sport, year)))
        if sport == "cbb":
            paths.add("/cbb/seasons")
        if has_final:
            paths.add(checkpoint_url(sport, year, "FINAL"))

    for sport, slug in con.execute(
        """
        SELECT s.slug, p.slug FROM programs p JOIN sports s ON s.sport_id = p.sport_id
        WHERE s.slug IN ('cfb', 'cbb')
          AND EXISTS (SELECT 1 FROM rankings r WHERE r.program_id = p.program_id)
        """
    ):
        paths.add(f"/{sport}/teams/{slug}")

    for sport, year in con.execute(
        """
        SELECT s.slug, ps.year
        FROM performance_seasons ps JOIN sports s ON s.sport_id = ps.sport_id
        LEFT JOIN seasons sn ON sn.sport_id = ps.sport_id AND sn.year = ps.year
        WHERE (s.slug = 'cfb' AND LENGTH(ps.report_json_zlib) > 0)
           OR (s.slug = 'cbb' AND sn.is_ranked = 1)
        """
    ):
        paths.update((f"/{sport}/performance", f"/{sport}/performance/{year}"))

    paths.update(_hub_paths(con))
    from .render_bowls import bowl_years
    paths.update(f"/cfb/{year}/bowls" for year in bowl_years(con))
    return paths


def _team_season_paths(con: sqlite3.Connection, sport_slug: str | None = None) -> list[tuple[int, str]]:
    """Ranked team-season paths (/{sport}/teams/{slug}/{year}) paired with season year."""
    if sport_slug is not None:
        rows = con.execute(
            """
            SELECT DISTINCT s.slug, p.slug, sn.year
            FROM rankings r
            JOIN programs p ON p.program_id = r.program_id
            JOIN checkpoints cp ON cp.checkpoint_id = r.checkpoint_id
            JOIN seasons sn ON sn.season_id = cp.season_id
            JOIN sports s ON s.sport_id = sn.sport_id
            WHERE sn.is_ranked = 1 AND s.slug = ? AND cp.code = sn.latest_checkpoint
            """,
            (sport_slug,),
        ).fetchall()
    else:
        rows = con.execute(
            """
            SELECT DISTINCT s.slug, p.slug, sn.year
            FROM rankings r
            JOIN programs p ON p.program_id = r.program_id
            JOIN checkpoints cp ON cp.checkpoint_id = r.checkpoint_id
            JOIN seasons sn ON sn.season_id = cp.season_id
            JOIN sports s ON s.sport_id = sn.sport_id
            WHERE sn.is_ranked = 1 AND s.slug IN ('cfb', 'cbb') AND cp.code = sn.latest_checkpoint
            """
        ).fetchall()
    return [(int(year), f"/{sport}/teams/{slug}/{int(year)}") for sport, slug, year in rows if slug]


def _conference_season_paths(con: sqlite3.Connection, sport_slug: str | None = None) -> list[tuple[int, str]]:
    """Ranked conference-season paths (/{sport}/conferences/{conf_slug}/{year}) paired with season year."""
    if sport_slug is not None:
        rows = con.execute(
            """
            SELECT DISTINCT s.slug, r.conference, sn.year
            FROM rankings r
            JOIN checkpoints cp ON cp.checkpoint_id = r.checkpoint_id
            JOIN seasons sn ON sn.season_id = cp.season_id
            JOIN sports s ON s.sport_id = sn.sport_id
            WHERE sn.is_ranked = 1 AND s.slug = ? AND cp.code = sn.latest_checkpoint
              AND r.conference NOT IN ('', '—')
            """,
            (sport_slug,),
        ).fetchall()
    else:
        rows = con.execute(
            """
            SELECT DISTINCT s.slug, r.conference, sn.year
            FROM rankings r
            JOIN checkpoints cp ON cp.checkpoint_id = r.checkpoint_id
            JOIN seasons sn ON sn.season_id = cp.season_id
            JOIN sports s ON s.sport_id = sn.sport_id
            WHERE sn.is_ranked = 1 AND s.slug IN ('cfb', 'cbb') AND cp.code = sn.latest_checkpoint
              AND r.conference NOT IN ('', '—')
            """
        ).fetchall()
    seen: set[str] = set()
    out: list[tuple[int, str]] = []
    for sport, conf_name, year in rows:
        cslug = _conference_slug(conf_name)
        if not cslug:
            continue
        path = f"/{sport}/conferences/{cslug}/{int(year)}"
        if path not in seen:
            seen.add(path)
            out.append((int(year), path))
    return out


def _cap_paths(core: set[str], prioritized_extras: list[tuple[int, str]], max_urls: int) -> list[str]:
    """Combine core paths and newest-first extra paths without exceeding Google's 50,000-URL limit."""
    limit = max(0, min(int(max_urls), SITEMAP_MAX_URLS))
    if len(core) >= limit:
        return sorted(core)[:limit]
    selected = set(core)
    for _, path in sorted(prioritized_extras, key=lambda item: (-item[0], item[1])):
        if len(selected) >= limit:
            break
        selected.add(path)
    return sorted(selected)


def _render_urlset(paths: Iterable[str]) -> bytes:
    root = Element("urlset", xmlns=_SITEMAP_NS)
    for path in paths:
        entry = SubElement(root, "url")
        SubElement(entry, "loc").text = PUBLIC_ORIGIN + path
    return tostring(root, encoding="utf-8", xml_declaration=True)


def _lastmod_iso(con: sqlite3.Connection, sport_slug: str | None = None) -> str | None:
    """Return an RFC 3339 UTC timestamp for sitemapindex <lastmod>, or None when unavailable."""
    raw_values: list[str] = []
    if sport_slug is not None:
        row = con.execute("SELECT updated_at FROM sports WHERE slug = ?", (sport_slug,)).fetchone()
        if row and row[0]:
            raw_values.append(str(row[0]))
    else:
        raw_values.extend(
            str(r[0]) for r in con.execute("SELECT updated_at FROM sports WHERE updated_at != ''")
        )
        meta_row = con.execute("SELECT value FROM meta WHERE key = 'built_at_utc'").fetchone()
        if meta_row and meta_row[0]:
            raw_values.append(str(meta_row[0]))
    stamps: list[str] = []
    for val in raw_values:
        text = val.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            continue
        dt = dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        stamps.append(dt.strftime("%Y-%m-%dT%H:%M:%SZ"))
    return max(stamps) if stamps else None


def sitemap_xml(
    con: sqlite3.Connection,
    *,
    include_info_pages: bool | None = None,
    max_urls: int = SITEMAP_MAX_URLS,
) -> bytes:
    """Return the primary /sitemap.xml <urlset>, including team-season & conference-season pages."""
    use_info = _info_routes_wired() if include_info_pages is None else bool(include_info_pages)
    excluded = _imported_pages(con)
    core = _core_paths(con, include_info_pages=use_info) - excluded
    confs = [(yr, p) for yr, p in _conference_season_paths(con) if p not in excluded]
    teams = [(yr, p) for yr, p in _team_season_paths(con) if p not in excluded]
    # Keep all core & conference-season pages ahead of older team-season pages if ever near 50,000.
    limit = max(0, min(int(max_urls), SITEMAP_MAX_URLS))
    if len(core) + len(confs) <= limit:
        base = core | {p for _, p in confs}
        paths = _cap_paths(base, teams, limit)
    else:
        paths = _cap_paths(core, confs + teams, limit)
    return _render_urlset(paths)


def sitemap_index_xml(con: sqlite3.Connection) -> bytes:
    """Return a <sitemapindex> document listing all sharded sitemaps under /sitemaps/*.xml."""
    root = Element("sitemapindex", xmlns=_SITEMAP_NS)
    shard_sports = {
        "core": None,
        "cfb-seasons": "cfb",
        "cbb-seasons": "cbb",
        "conferences": None,
    }
    for shard in SITEMAP_SHARDS:
        entry = SubElement(root, "sitemap")
        SubElement(entry, "loc").text = f"{PUBLIC_ORIGIN}/sitemaps/{shard}.xml"
        lastmod = _lastmod_iso(con, shard_sports[shard])
        if lastmod:
            SubElement(entry, "lastmod").text = lastmod
    return tostring(root, encoding="utf-8", xml_declaration=True)


def sitemap_shard_xml(
    con: sqlite3.Connection,
    shard: str,
    *,
    max_urls: int = SITEMAP_MAX_URLS,
) -> bytes | None:
    """Return a <urlset> shard for 'core', 'cfb-seasons', 'cbb-seasons', or 'conferences', else None."""
    if shard not in SITEMAP_SHARDS:
        return None
    excluded = _imported_pages(con)
    if shard == "core":
        core = _core_paths(con, include_info_pages=True) - excluded
        return _render_urlset(_cap_paths(core, [], max_urls))
    if shard == "cfb-seasons":
        entries = [(yr, p) for yr, p in _team_season_paths(con, "cfb") if p not in excluded]
        return _render_urlset(_cap_paths(set(), entries, max_urls))
    if shard == "cbb-seasons":
        entries = [(yr, p) for yr, p in _team_season_paths(con, "cbb") if p not in excluded]
        return _render_urlset(_cap_paths(set(), entries, max_urls))
    if shard == "conferences":
        entries = [(yr, p) for yr, p in _conference_season_paths(con) if p not in excluded]
        return _render_urlset(_cap_paths(set(), entries, max_urls))
    return None
