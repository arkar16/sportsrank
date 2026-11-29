"""Crawler discovery for the published SQLite release."""

from __future__ import annotations

import sqlite3
from xml.etree.ElementTree import Element, SubElement, tostring

from .legacy import PUBLIC_ORIGIN, checkpoint_url, season_url

SITEMAP_PATH = "/sitemap.xml"
ROBOTS_TXT = f"User-agent: *\nAllow: /\n\nSitemap: {PUBLIC_ORIGIN}{SITEMAP_PATH}\n".encode("ascii")


def sitemap_xml(con: sqlite3.Connection) -> bytes:
    paths = {"/"}
    for (sport,) in con.execute("SELECT slug FROM sports WHERE slug IN ('cfb', 'cbb')"):
        paths.add(f"/{sport}/teams")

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
