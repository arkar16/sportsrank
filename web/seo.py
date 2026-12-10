"""Crawler discovery for the published SQLite release."""

from __future__ import annotations

import re
import sqlite3
from xml.etree.ElementTree import Element, SubElement, tostring

from .legacy import PUBLIC_ORIGIN, checkpoint_url, season_url

SITEMAP_PATH = "/sitemap.xml"

# AI-training and bulk-scraper crawlers. Each is disallowed in robots.txt and, because
# robots.txt is advisory and cached by crawlers, also refused with 403 by the app.
# Search engines and user-initiated fetchers (Claude-User, ChatGPT-User,
# Perplexity-User) are deliberately absent.
BLOCKED_CRAWLERS = (
    "ClaudeBot", "Claude-SearchBot", "Claude-Web", "anthropic-ai",
    "GPTBot", "OAI-SearchBot",
    "CCBot", "Bytespider", "Amazonbot", "meta-externalagent", "FacebookBot",
    "PerplexityBot", "Diffbot", "ImagesiftBot", "Omgilibot", "omgili",
    "cohere-ai", "cohere-training-data-crawler", "AI2Bot", "Ai2Bot-Dolma",
    "Timpibot", "YouBot", "PanguBot", "img2dataset",
    "AhrefsBot", "SemrushBot", "MJ12bot", "DotBot", "DataForSeoBot", "PetalBot",
    "BLEXBot", "barkrowler",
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


def sitemap_xml(con: sqlite3.Connection) -> bytes:
    paths = {"/"}
    for (sport,) in con.execute("SELECT slug FROM sports WHERE slug IN ('cfb', 'cbb')"):
        paths.update((f"/{sport}/teams", "/watch"))
        if sport == "cbb":
            paths.add("/cbb/bubble")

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

    # Imported HTML is a compatibility fallback and may carry its own metadata.
    paths.difference_update(row[0] for row in con.execute("SELECT canonical_path FROM pages"))
    root = Element("urlset", xmlns="http://www.sitemaps.org/schemas/sitemap/0.9")
    for path in sorted(paths):
        entry = SubElement(root, "url")
        SubElement(entry, "loc").text = PUBLIC_ORIGIN + path
    return tostring(root, encoding="utf-8", xml_declaration=True)
