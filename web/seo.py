"""Crawler discovery for the published SQLite release."""

from __future__ import annotations

import re
import sqlite3
from xml.etree.ElementTree import Element, SubElement, tostring

from .legacy import PUBLIC_ORIGIN, checkpoint_url, season_url
from .schema import has_cbb_net, has_rating_sources

SITEMAP_PATH = "/sitemap.xml"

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
            "history/champions", "history/last-place",
        ))
        paths.add("/cfb/playoff" if sport == "cfb" else "/cbb/bracket")
        if sport == "cfb":
            paths.update(("/cfb/rewrite-history", "/cfb/rewrite-history/method"))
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

    if con.execute(
        "SELECT 1 FROM tournaments t JOIN sports s ON s.sport_id = t.sport_id WHERE s.slug = 'cbb' LIMIT 1"
    ).fetchone():
        paths.add("/cbb/tournaments")
    if con.execute(
        "SELECT 1 FROM ncaa_champions n JOIN sports s ON s.sport_id = n.sport_id WHERE s.slug = 'cbb' LIMIT 1"
    ).fetchone():
        paths.add("/cbb/history/ncaa-champions")
    return paths


def sitemap_xml(con: sqlite3.Connection) -> bytes:
    paths = {"/", "/changelog"}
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

    # Imported HTML is a compatibility fallback and may carry its own metadata.
    paths.difference_update(row[0] for row in con.execute("SELECT canonical_path FROM pages"))
    root = Element("urlset", xmlns="http://www.sitemaps.org/schemas/sitemap/0.9")
    for path in sorted(paths):
        entry = SubElement(root, "url")
        SubElement(entry, "loc").text = PUBLIC_ORIGIN + path
    return tostring(root, encoding="utf-8", xml_declaration=True)
