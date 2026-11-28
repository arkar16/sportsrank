"""Read the public site through WSGI from one offline release per test process."""

import atexit
import gzip
from hashlib import sha256
import re
from functools import cache
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from lxml import html

from web.app import create_app
from web.export_db import export_from_archives
from web.legacy import resolve_legacy_redirect

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "website"


def asset_url(path):
    digest = sha256((ASSETS / path.lstrip("/")).read_bytes()).hexdigest()[:8]
    return f"{path}?v={digest}"


@cache
def app():
    directory = TemporaryDirectory(prefix="sportsrank-test-")
    atexit.register(directory.cleanup)
    database = Path(directory.name) / "release.sqlite3"
    export_from_archives(ROOT / "data", ASSETS, database)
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
    """Independent list of historical destinations exercised by the full WSGI sweep."""
    with gzip.open(ROOT / "tests/fixtures/legacy_html_paths.txt.gz", "rt") as stream:
        return frozenset(resolve_legacy_redirect(line.strip()) for line in stream)


def routes(pattern):
    matches = sorted(path for path in published_routes() if path and re.fullmatch(pattern, path))
    if not matches:
        raise AssertionError(f"No published routes matched {pattern}")
    return matches
