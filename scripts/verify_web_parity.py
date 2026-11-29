"""Verify full legacy URL coverage, data parity, and latency for the dynamic web app."""

from __future__ import annotations

import argparse
import gzip
from html import unescape
import io
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

from web.app import create_app


def _load_legacy_paths(site_dir: Path | None, manifest: Path | None) -> list[str]:
    if manifest is not None and manifest.is_file():
        opener = gzip.open if manifest.suffix == ".gz" else open
        with opener(manifest, "rt", encoding="utf-8") as stream:
            return [line.strip() for line in stream if line.strip()]
    if site_dir is None or not site_dir.is_dir():
        raise FileNotFoundError("Provide an existing --manifest or --site directory")
    return sorted(
        "/" + p.relative_to(site_dir).as_posix()
        for p in site_dir.rglob("*.html")
        if p.name != "404.html"
    )


_LINK_ATTR = re.compile(rb"""\b(?:href|src|action)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", re.IGNORECASE)


def has_retired_link(body: bytes) -> bool:
    lower = body.lower()
    if not any(marker in lower for marker in (b".html", b".json", b".csv", b"/api/")):
        return False
    for match in _LINK_ATTR.finditer(body):
        target = unescape(next(g for g in match.groups() if g is not None).decode("utf-8","replace"))
        uri = urlsplit(target)
        if uri.hostname in (None, "sportsrank.top", "www.sportsrank.top") and (
            uri.path.lower().endswith((".html", ".json", ".csv")) or uri.path.startswith("/api/")
        ):
            return True
    return False


def _call(app, path: str) -> tuple[int, dict[str, str], bytes]:
    captured = {}

    def start_response(status, headers):
        captured["status"] = int(status.split()[0])
        captured["headers"] = dict(headers)

    parts = urlsplit(path)
    environ = {
        "REQUEST_METHOD": "GET",
        "PATH_INFO": parts.path,
        "QUERY_STRING": parts.query,
        "SERVER_NAME": "localhost",
        "SERVER_PORT": "8080",
        "wsgi.url_scheme": "http",
        "wsgi.input": io.BytesIO(),
        "wsgi.errors": io.StringIO(),
    }
    body = b"".join(app(environ, start_response))
    return captured["status"], captured["headers"], body


def verify(
    site_dir: Path | None,
    db_path: Path,
    assets_dir: Path,
    *,
    manifest: Path | None = None,
) -> int:
    app = create_app(db_path, assets_dir)
    try:
        # 1. Sweep every single historical .html path (from frozen manifest or website/)
        html_paths = _load_legacy_paths(site_dir, manifest)
        if not html_paths:
            raise ValueError("No historical URLs found for the parity sweep")
        t0 = time.perf_counter()
        failures: list[tuple[str, str]] = []
        unique_destinations: set[str] = set()
        for legacy in html_paths:
            code, headers, _ = _call(app, legacy)
            if code != 301:
                failures.append((legacy, f"expected 301, got {code}"))
                continue
            dest = headers.get("Location", "")
            if not dest or dest.endswith(".html"):
                failures.append((legacy, f"bad redirect target {dest!r}"))
                continue
            unique_destinations.add(dest)

        # Follow every unique canonical destination once
        dest_failures: list[tuple[str, str]] = []
        retired_links = []
        for dest in sorted(unique_destinations):
            cur = dest
            for _ in range(2):
                code, headers, body = _call(app, cur)
                if code == 301:
                    cur = headers.get("Location", "")
                else:
                    break
            if has_retired_link(body):
                retired_links.append(dest)
            if code != 200:
                dest_failures.append((dest, f"final status {code} at {cur}"))

        sweep_s = time.perf_counter() - t0

        # 2. Benchmark representative hot pages
        hot_routes = [
            "/",
            "/cfb",
            "/cfb/2026",
            "/cfb/2025/final",
            "/cfb/teams",
            "/cfb/teams/alabama",
            "/cfb/teams/alabama/2025",
            "/cfb/conferences/sec/2026",
            "/cfb/conferences/matchups/2026/acc--sec",
            "/cfb/performance",
            "/cfb/performance/2025",
            "/excitement/grades",
            "/cbb",
            "/cbb/seasons/2026",
            "/cbb/tournaments/2025",
            "/cbb/teams",
            "/cfb/games", "/cbb/games?scope=current",
            "/cfb/matchup?a=lsu&year_a=2019&b=alabama&year_b=2020",
            "/cbb/matchup?a=72&year_a=2026&b=200&year_b=2026&site=home",
            "/cfb/compare?a=alabama&b=auburn", "/cbb/compare?a=72&b=200",
            "/search?q=2019+Clemson+vs+Ohio+State",
            "/cfb/simulator?conf=sec", "/cbb/simulator?conf=acc",
        ]
        timings = []
        for route in hot_routes:
            rt0 = time.perf_counter()
            code, _, body = _call(app, route)
            ms = (time.perf_counter() - rt0) * 1000
            timings.append((route, code, len(body), ms))
            if code != 200:
                dest_failures.append((route,f"representative route returned {code}"))
            if code == 200 and has_retired_link(body):
                retired_links.append(route)

        print(f"Legacy .html sweep: {len(html_paths)} files -> {len(unique_destinations)} unique canonical routes in {sweep_s:.2f}s")
        print(f"Redirect failures: {len(failures)} | Destination failures: {len(dest_failures)} | Retired HTML/API/download links: {len(retired_links)}")
        for path, reason in (failures + dest_failures)[:20]:
            print(f"  FAIL: {path} -> {reason}")
        if retired_links:
            print("  Pages linking to retired URLs:", retired_links)
        print("\nRepresentative page render timings:")
        for route, code, nbytes, ms in timings:
            print(f"  {code}  {ms:6.2f} ms  {nbytes/1024:6.1f} KB  {route}")

        return 0 if not failures and not dest_failures and not retired_links else 1
    finally:
        app.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", type=Path, default=Path("website"))
    parser.add_argument(
        "--manifest",
        type=Path,
        default=Path("tests/fixtures/legacy_html_paths.txt.gz"),
        help="Frozen list of historical .html paths (used automatically if present)",
    )
    parser.add_argument("--db", type=Path, default=Path(".sportsrank/web/sportsrank.sqlite3"))
    parser.add_argument("--assets", type=Path, default=Path("website"))
    args = parser.parse_args()
    manifest = args.manifest if args.manifest and args.manifest.is_file() else None
    raise SystemExit(verify(args.site, args.db, args.assets, manifest=manifest))


if __name__ == "__main__":
    main()
