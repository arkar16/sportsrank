"""Read the public site through WSGI from one offline release per test process."""

import atexit
import gzip
from hashlib import sha256
import os
import re
from functools import cache
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import SkipTest, mock
from urllib.parse import urlsplit

from lxml import etree, html

from web.app import create_app
from web.export_db import export_from_archives
from web.legacy import resolve_legacy_redirect

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "website"
DATA = Path(os.environ.get("SPORTSRANK_TEST_ARCHIVES", ROOT / "data")).resolve()


def private_archive(sport, directory=None):
    path = (directory or DATA) / f"{sport}-archive.sqlite3"
    if not path.is_file():
        message = f"Private {sport.upper()} archive is absent from {path.parent}"
        if os.environ.get("SPORTSRANK_REQUIRE_ARCHIVES") == "1":
            raise AssertionError(message)
        raise SkipTest(message)
    return path


def skip_preview_cards(test):
    """Leave the social preview images out of this test's exports.

    Drawing them takes most of a small export. test_seo_og_and_feeds, test_social_tags and
    test_verify_data_release still export them.
    """
    patch = mock.patch("web.og_image.export_og_images", return_value={"og_images": 0})
    patch.start()
    test.addCleanup(patch.stop)


def asset_url(path):
    digest = sha256((ASSETS / path.lstrip("/")).read_bytes()).hexdigest()[:8]
    return f"{path}?v={digest}"


@cache
def app():
    for sport in ("cfb", "cbb"):
        private_archive(sport)
    candidate = os.environ.get("SPORTSRANK_TEST_SERVING_DB")
    if candidate:
        database = Path(candidate).resolve(strict=True)
    else:
        directory = TemporaryDirectory(prefix="sportsrank-test-")
        atexit.register(directory.cleanup)
        database = Path(directory.name) / "release.sqlite3"
        export_from_archives(DATA, ASSETS, database)
    result = create_app(database, ASSETS)
    atexit.register(result.close)
    return result


def get(url, expected=200):
    parts = urlsplit(url)
    status = []

    def start(line, headers):
        status.append(int(line.split()[0]))

    body = b"".join(
        app()({"PATH_INFO": parts.path, "QUERY_STRING": parts.query, "REQUEST_METHOD": "GET"}, start)
    )
    if status != [expected]:
        raise AssertionError(f"{url} returned {status}, expected {expected}")
    return body


def document(url):
    return html.fromstring(get(url), parser=html.HTMLParser(encoding="utf-8"))


@cache
def published_routes():
    """Every canonical page: where each historical path leads now, and every page added since.

    The frozen list keeps pages that disappear from the release in view. The sitemaps add pages
    that never had a historical path, such as conference seasons repaired after the list was made.
    """
    aliases = {
        (sport, alias): slug for sport, alias, slug in app()._db().execute("""
            SELECT s.slug, a.alias_slug, p.slug FROM program_aliases a
            JOIN sports s ON s.sport_id = a.sport_id JOIN programs p ON p.program_id = a.program_id
        """)
    }

    def canonical(path):
        parts = path.split("/")
        if parts[2:3] == ["teams"] and len(parts) > 3:  # Basketball team addresses once used numeric ids.
            parts[3] = aliases.get((parts[1], parts[3]), parts[3])
        return "/".join(parts)

    with gzip.open(ROOT / "tests/fixtures/legacy_html_paths.txt.gz", "rt") as stream:
        historical = {canonical(path) for line in stream if (path := resolve_legacy_redirect(line.strip()))}
    return frozenset(historical.union(*(_sitemap_paths(url) for url in _sitemap_paths("/sitemaps/index.xml"))))


def _sitemap_paths(url):
    return [urlsplit(loc).path for loc in etree.fromstring(get(url)).xpath("//*[local-name()='loc']/text()")]


def routes(pattern):
    matches = sorted(path for path in published_routes() if re.fullmatch(pattern, path))
    if not matches:
        raise AssertionError(f"No published routes matched {pattern}")
    return matches
