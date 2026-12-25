"""Stateless WSGI application serving dynamic HTML from read-only SQLite."""

from __future__ import annotations

from contextlib import closing
import gzip
import hashlib
import json
import mimetypes
import os
from pathlib import Path
import re
from socketserver import ThreadingMixIn
import sqlite3
import threading
from urllib.parse import parse_qsl
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server
import zlib

from .card_image import preview_png
from .forecast_cards import card_fields, forecast_game
from .release_binding import bind_if_packaged
from .legacy import HISTORICAL_SOURCE_SHEETS, is_data_download, resolve_legacy_redirect
from .render import (
    render_cbb_performance_index,
    render_cbb_performance_season,
    render_edition,
    render_games_view,
    render_home,
    render_honors,
    render_masthead,
    render_not_found,
    render_performance_index,
    render_performance_season,
    render_program_history,
    render_program_season,
    render_season_or_checkpoint,
    render_sport_home,
    render_teams_index,
)
from .render_cbb import (
    render_cbb_current,
    render_cbb_ncaa_champions,
    render_cbb_progression,
    render_cbb_seasons_index,
    render_cbb_tournament_year,
    render_cbb_tournaments_index,
)
from .render_conferences import (
    render_conference_comparison,
    render_conference_history,
    render_conference_honors,
    render_conference_index,
    render_conference_matchups,
    render_conference_season,
)
from .render_excitement import (
    pick_card_html,
    render_cbb_season_excitement,
    render_cfb_season_excitement,
    render_excitement_grades,
    render_excitement_leaders,
    render_pick_card,
)
from .render_simulator import load_schedules, render_simulator
from .render_brackets import render_bracket
from .render_bubble import render_bubble
from .render_net import render_net
from .render_changelog import render_changelog
from .render_search import render_search
from .render_compare import render_compare
from .render_matchup import render_matchup
from .render_impact import render_impact
from .render_records import render_records
from .render_rewrite import METHOD_PATH, PATH as REWRITE_PATH, render_rewrite_history, render_rewrite_method
from .render_watch import render_watch
from .render_bowls import render_bowls
from .render_aging import render_aging
from .render_chaos import render_chaos
from .render_double import render_double
from .render_eval import render_eval
from .render_home_advantage import render_home_advantage
from .render_moral import render_moral
from .render_resume import render_resume, render_schedule_swap
from .render_movers import render_movers
from .render_old_money import render_old_money
from .render_remaining import render_remaining
from .feeds import FEED_PATH, combined_feed_xml, sport_weekly_feed_xml
from .health import health_payload
from .og_image import render_og_feature, render_og_program, render_og_team_season, stored_og_image
from .render_about import ABOUT_PATH, METHODOLOGY_PATH, render_about, render_methodology
from .render_cliche import render_cliche
from .render_couch_wins import render_couch_wins
from .render_fluke import render_fluke
from .render_poll_mixer import PATH as POLL_MIXER_PATH, render_poll_mixer
from .render_thank_you import render_thank_you
from .render_title_audit import render_dead_heat, render_title_audit
from .render_victory_chain import render_victory_chain
from .render_why_above import render_why_above
from .schema import connect_readonly
from .seo import (
    ROBOTS_TXT,
    SITEMAP_INDEX_PATH,
    SITEMAP_PATH,
    is_blocked_crawler,
    sitemap_index_xml,
    sitemap_shard_xml,
    sitemap_xml,
)

_RE_SPORT = re.compile(r"^/(cfb|cbb)$")
_RE_TEAMS = re.compile(r"^/(cfb|cbb)/teams$")
_RE_TEAM = re.compile(r"^/(cfb|cbb)/teams/([a-z0-9-]+)$")
_RE_TEAM_SEASON = re.compile(r"^/(cfb|cbb)/teams/([a-z0-9-]+)/([0-9]{4})$")
_RE_SEASON = re.compile(r"^/(cfb|cbb)/([0-9]{4})$")
_RE_CHECKPOINT = re.compile(r"^/(cfb|cbb)/([0-9]{4})/(preseason|final|w[0-9]+)$")
_RE_WEEK_VIEW = re.compile(r"^/(cfb|cbb)/([0-9]{4})/w([0-9]+)/(results|schedule|spreads)$")
_RE_SEASON_VIEW = re.compile(r"^/(cfb|cbb)/([0-9]{4})/(results|schedule|spreads)$")
_RE_BOWLS = re.compile(r"^/cfb/(?:([0-9]{4})/)?bowls$")
_RE_CFB_EXCITEMENT = re.compile(r"^/cfb/([0-9]{4})/excitement$")
_RE_CBB_SEASON = re.compile(r"^/cbb/seasons/([0-9]{4})$")
_RE_CBB_WEEK = re.compile(r"^/cbb/seasons/([0-9]{4})/weeks/(final|[0-9]+|w[0-9]+|week-[0-9]+)$")
_RE_CBB_PROGRESSION = re.compile(r"^/cbb/seasons/([0-9]{4})/progression$")
_RE_CBB_EXCITEMENT = re.compile(r"^/cbb/seasons/([0-9]{4})/excitement$")
_RE_CBB_TOURNAMENT = re.compile(r"^/cbb/tournaments/([0-9]{4})$")
_RE_CONF_INDEX = re.compile(r"^/(cfb|cbb)/conferences$")
_RE_CONF_YEAR = re.compile(r"^/(cfb|cbb)/conferences/([0-9]{4})$")
_RE_CONF_MATCHUP = re.compile(r"^/(cfb|cbb)/conferences/matchups/([0-9]{4})/([a-z0-9-]+)$")
_RE_CONF_HISTORY = re.compile(r"^/(cfb|cbb)/conferences/([a-z0-9-]+)$")
_RE_CONF_SEASON = re.compile(r"^/(cfb|cbb)/conferences/([a-z0-9-]+)/([0-9]{4})$")
_RE_CONF_HONORS = re.compile(r"^/(cfb|cbb)/history/conference-honors$")
_RE_HONORS = re.compile(r"^/(cfb|cbb)/history/(champions|last-place)$")
_RE_EXCITEMENT_GLOBAL = re.compile(r"^/excitement/(bev|aev)$")
_RE_EXCITEMENT_SPORT = re.compile(r"^/(cfb|cbb)/excitement/(bev|aev)$")
_RE_PICK_CFB = re.compile(r"^/cfb/picks/([0-9]{4})/([a-z0-9-]+)/([a-z0-9-]+)$")
_RE_SITEMAP_SHARD = re.compile(r"^/sitemaps/([a-z0-9-]+)\.xml$")
_RE_SPORT_FEED = re.compile(r"^/feeds/(cfb|cbb)/weekly\.xml$")
_RE_OG_TEAM = re.compile(r"^/og/team/(cfb|cbb)/([a-z0-9-]+)/([0-9]{4})\.png$")
_RE_OG_PROGRAM = re.compile(r"^/og/program/(cfb|cbb)/([a-z0-9-]+)\.png$")
_RE_OG_FEATURE = re.compile(r"^/og/feature/(cfb|cbb|all)/([a-z0-9-]+)\.png$")
_RE_PICK_CBB = re.compile(r"^/cbb/picks/([0-9]{4}-[0-9]{2}-[0-9]{2})/([a-z0-9-]+)$")
_RE_GAME_CARD = re.compile(r"^/(cfb|cbb)/picks/([0-9]{4})/game-(early-)?([1-9][0-9]{0,17})(/preview\.png)?$")
_RE_EDITION = re.compile(r"^/(cfb|cbb)/editions/([A-Za-z0-9._-]+)$")
_RE_PERF_SEASON = re.compile(r"^/(cfb|cbb)/performance/([0-9]{4})$")
_RE_ASSET = re.compile(r"^/(?:(cfb|cbb)/)?assets/(.+)$")
_ASSET_SUFFIXES = {".css", ".js", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".ico",
                   ".ttf", ".otf", ".woff", ".woff2"}
_IMMUTABLE_ASSET = re.compile(
    r"^replay/(?:[0-9]{4}|poll-mixer|rewrite-history)-[\w-]{43}\.js$|"
    r"^(?:program-marks(?:/(?:48|128))?|share-icons/[^/]+)/[0-9a-f]{64}\.png$|^team-logos/[0-9]+\.png$")
_ACTIVE_CACHE = "public, max-age=300, s-maxage=3600"
_HISTORICAL_CACHE = "public, max-age=3600, s-maxage=604800"
_SITE_ICONS = {"/favicon.ico": "favicon.ico", "/apple-touch-icon.png": "apple-touch-icon.png",
               "/apple-touch-icon-precomposed.png": "apple-touch-icon.png"}
_COMPRESSIBLE = re.compile(r"(?:text/|application/(?:json|xml|javascript)|image/svg\+xml)")
_COMPRESS_FROM = 1024

mimetypes.add_type("font/ttf", ".ttf")
mimetypes.add_type("font/woff2", ".woff2")
mimetypes.add_type("image/vnd.microsoft.icon", ".ico")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("application/javascript", ".js")


def _accepts_gzip(accept_encoding: str) -> bool:
    for offer in accept_encoding.split(","):
        coding, _, weight = offer.partition(";")
        if coding.strip().lower() == "gzip":
            name, _, value = weight.partition("=")
            if name.strip().lower() != "q":
                return True
            try:
                return float(value) > 0
            except ValueError:
                return False
    return False


class SportsRankApp:
    """Thread-safe WSGI application backed by a read-only SQLite database."""

    def __init__(self, db_path: Path, assets_dir: Path, *, immutable: bool = False):
        self.db_path = db_path.resolve()
        self.assets_dir = assets_dir.resolve()
        self.immutable = immutable
        self._local = threading.local()
        # Gunicorn preloads before fork. Keep this connection out of both
        # thread-local storage and the request-time schedule cache.
        with closing(connect_readonly(self.db_path, immutable=immutable)) as con:
            self._has_archive_cards = con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='card_preview_scores'"
            ).fetchone() is not None
            self._has_program_aliases = con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='program_aliases'"
            ).fetchone() is not None
            row = con.execute("SELECT value FROM meta WHERE key = 'release_id'").fetchone()
            self.release_id = row["value"] if row else "dev"
            self.simulator_schedules = load_schedules(con)

    def _db(self) -> sqlite3.Connection:
        con = getattr(self._local, "con", None)
        if con is None:
            con = connect_readonly(self.db_path, immutable=self.immutable)
            self._local.con = con
        return con

    def close(self) -> None:
        con = getattr(self._local, "con", None)
        if con is not None:
            con.close()
            self._local.con = None

    def _respond(
        self,
        environ: dict,
        start_response,
        status: str,
        body: bytes,
        *,
        content_type: str = "text/html; charset=utf-8",
        cache_control: str = _ACTIVE_CACHE,
        extra_headers: list[tuple[str, str]] | None = None,
        etag: str | None = None,
    ):
        headers = [
            ("Content-Type", content_type),
            ("Cache-Control", cache_control),
            ("X-Content-Type-Options", "nosniff"),
        ]
        if extra_headers:
            headers.extend(extra_headers)
        compress = False
        if len(body) >= _COMPRESS_FROM and _COMPRESSIBLE.match(content_type):
            # Every cache has to keep the two encodings apart, including for clients that receive the plain one.
            headers.append(("Vary", "Accept-Encoding"))
            compress = _accepts_gzip(environ.get("HTTP_ACCEPT_ENCODING", ""))
        if etag:
            if compress and not etag.startswith("W/"):
                # A strong validator names exact bytes, and these differ from the plain response.
                etag = "W/" + etag
            headers.append(("ETag", etag))
            validators = {tag.strip().removeprefix("W/") for tag in environ.get("HTTP_IF_NONE_MATCH", "").split(",")}
            if status == "200 OK" and ("*" in validators or etag.removeprefix("W/") in validators):
                start_response("304 Not Modified", headers)
                return [b""]
        if compress:
            body = gzip.compress(body, compresslevel=6, mtime=0)
            headers.append(("Content-Encoding", "gzip"))
        headers.append(("Content-Length", str(len(body))))
        start_response(status, headers)
        if environ.get("REQUEST_METHOD") == "HEAD":
            return [b""]
        return [body]

    def _content_etag(self, body: bytes) -> str:
        # Leave the release out, so a page that did not change stays valid in browsers across releases.
        return f'W/"{hashlib.sha256(body).hexdigest()[:16]}"'

    def _html(self, environ: dict, start_response, html: str, *, status: str = "200 OK", is_final: bool = False):
        body = html.encode("utf-8")
        return self._respond(
            environ, start_response, status, body,
            cache_control=_HISTORICAL_CACHE if is_final else _ACTIVE_CACHE, etag=self._content_etag(body),
        )

    def _redirect(self, environ: dict, start_response, location: str):
        return self._respond(
            environ,
            start_response,
            "301 Moved Permanently",
            b"",
            content_type="text/plain; charset=utf-8",
            cache_control="public, max-age=86400, s-maxage=604800",
            extra_headers=[("Location", location)],
        )

    def _resolve_team_alias(self, con: sqlite3.Connection, sport_slug: str, slug: str) -> str | None:
        if not self._has_program_aliases:
            return None
        row = con.execute(
            """
            SELECT p.slug
            FROM program_aliases a
            JOIN sports s ON s.sport_id = a.sport_id
            JOIN programs p ON p.program_id = a.program_id
            WHERE s.slug = ? AND a.alias_slug = ?
            LIMIT 1
            """,
            (sport_slug, slug),
        ).fetchone()
        if row is None or str(row["slug"]) == slug:
            return None
        return str(row["slug"])

    def _resolve_asset_file(self, sport: str | None, rel_path: str) -> Path | None:
        """Resolve asset under either a multi-sport root (website/) or a single-sport assets dir."""
        candidates = []
        if sport:
            candidates.append(self.assets_dir / sport / "assets" / rel_path)
        if sport in (None, "cfb"):
            candidates.append(self.assets_dir / rel_path)
            candidates.append(self.assets_dir / "cfb" / "assets" / rel_path)
        for cand in candidates:
            resolved = cand.resolve()
            if resolved.suffix.lower() not in _ASSET_SUFFIXES and resolved.name != "pt-serif-license.txt":
                continue
            if resolved.is_relative_to(self.assets_dir) and resolved.is_file():
                return resolved
        return None

    def _serve_asset(self, environ: dict, start_response, sport: str | None, rel_path: str):
        candidate = self._resolve_asset_file(sport, rel_path)
        if candidate is None:
            return self._not_found(environ, start_response)
        body = candidate.read_bytes()
        ctype, _ = mimetypes.guess_type(candidate.name)
        ctype = ctype or "application/octet-stream"
        if ctype.startswith("text/") or ctype == "application/javascript":
            ctype += "; charset=utf-8"
        digest = hashlib.sha256(body).hexdigest()
        etag = f'"{digest[:16]}"'
        parameter, _, version = environ.get("QUERY_STRING", "").partition("=")
        version_matches = candidate.suffix in (".css", ".js") and parameter == "v" and version.lower() == digest[:8]
        cc = (
            "public, max-age=31536000, immutable"
            if version_matches or _IMMUTABLE_ASSET.match(rel_path) or rel_path.endswith((".ttf", ".woff2"))
            else "public, max-age=86400, s-maxage=604800"
        )
        return self._respond(environ, start_response, "200 OK", body, content_type=ctype, cache_control=cc, etag=etag)

    def _serve_stored_page(self, environ: dict, start_response, con: sqlite3.Connection, path: str):
        row = con.execute(
            "SELECT sport_slug, active_nav, is_final, html_zlib FROM pages WHERE canonical_path = ?",
            (path,),
        ).fetchone()
        if row is None:
            return None
        html = zlib.decompress(row["html_zlib"]).decode("utf-8")
        if "<!--sr-masthead-->" in html:
            masthead = render_masthead(con, sport_slug=row["sport_slug"] or "cfb", active=row["active_nav"])
            html = html.replace("<!--sr-masthead-->", masthead, 1)
        return self._html(environ, start_response, html, is_final=bool(row["is_final"]))

    def _not_found(self, environ: dict, start_response):
        html = render_not_found(self._db())
        return self._respond(
            environ,
            start_response,
            "404 Not Found",
            html.encode("utf-8"),
            cache_control="public, max-age=60, s-maxage=3600",
        )

    def __call__(self, environ: dict, start_response):
        method = environ.get("REQUEST_METHOD", "GET")
        path = environ.get("PATH_INFO", "/") or "/"
        if path not in ("/robots.txt", "/health") and is_blocked_crawler(environ.get("HTTP_USER_AGENT", "")):
            # private/no-store keeps the CDN from serving this refusal to visitors at the same URL.
            return self._respond(
                environ, start_response, "403 Forbidden", b"Crawling is not permitted; see /robots.txt\n",
                content_type="text/plain; charset=utf-8", cache_control="private, no-store",
            )
        if is_data_download(path):
            return self._not_found(environ, start_response)
        if method not in ("GET", "HEAD"):
            return self._respond(
                environ,
                start_response,
                "405 Method Not Allowed",
                b"Method not allowed",
                content_type="text/plain; charset=utf-8",
                cache_control="no-store",
                extra_headers=[("Allow", "GET, HEAD")],
            )

        con = self._db()

        if path == "/health":
            payload = json.dumps(health_payload(con, self.release_id)).encode("utf-8")
            return self._respond(
                environ, start_response, "200 OK", payload,
                content_type="application/json; charset=utf-8", cache_control="no-store",
            )

        if path == "/robots.txt":
            return self._respond(
                environ, start_response, "200 OK", ROBOTS_TXT,
                content_type="text/plain; charset=utf-8", etag=self._content_etag(ROBOTS_TXT),
            )

        if path == SITEMAP_PATH:
            payload = sitemap_xml(con)
            return self._respond(
                environ, start_response, "200 OK", payload,
                content_type="application/xml; charset=utf-8", etag=self._content_etag(payload),
            )

        if path == SITEMAP_INDEX_PATH:
            payload = sitemap_index_xml(con)
            return self._respond(
                environ, start_response, "200 OK", payload,
                content_type="application/xml; charset=utf-8", etag=self._content_etag(payload),
            )

        if m := _RE_SITEMAP_SHARD.fullmatch(path):
            payload = sitemap_shard_xml(con, m[1])
            if payload is None:
                return self._not_found(environ, start_response)
            return self._respond(
                environ, start_response, "200 OK", payload,
                content_type="application/xml; charset=utf-8", etag=self._content_etag(payload),
            )

        if path == FEED_PATH:
            payload = combined_feed_xml(con)
            return self._respond(
                environ, start_response, "200 OK", payload,
                content_type="application/atom+xml; charset=utf-8", etag=self._content_etag(payload),
            )

        if m := _RE_SPORT_FEED.fullmatch(path):
            payload = sport_weekly_feed_xml(con, m[1])
            if payload is None:
                return self._not_found(environ, start_response)
            return self._respond(
                environ, start_response, "200 OK", payload,
                content_type="application/atom+xml; charset=utf-8", etag=self._content_etag(payload),
            )

        if m := _RE_OG_TEAM.fullmatch(path):
            image = stored_og_image(con, path)
            if image is not None:
                return self._respond(
                    environ, start_response, "200 OK", image,
                    content_type="image/png", cache_control=_HISTORICAL_CACHE, etag=self._content_etag(image),
                )
            canonical_slug = self._resolve_team_alias(con, m[1], m[2])
            if canonical_slug is not None:
                return self._redirect(environ, start_response, f"/og/team/{m[1]}/{canonical_slug}/{m[3]}.png")
            image = render_og_team_season(con, m[1], m[2], int(m[3]), assets_dir=self.assets_dir)
            if image is None:
                return self._not_found(environ, start_response)
            return self._respond(
                environ, start_response, "200 OK", image,
                content_type="image/png", cache_control=_HISTORICAL_CACHE, etag=self._content_etag(image),
            )

        if m := _RE_OG_PROGRAM.fullmatch(path):
            image = stored_og_image(con, path)
            if image is not None:
                return self._respond(
                    environ, start_response, "200 OK", image,
                    content_type="image/png", cache_control=_ACTIVE_CACHE, etag=self._content_etag(image),
                )
            canonical_slug = self._resolve_team_alias(con, m[1], m[2])
            if canonical_slug is not None:
                return self._redirect(environ, start_response, f"/og/program/{m[1]}/{canonical_slug}.png")
            image = render_og_program(con, m[1], m[2], assets_dir=self.assets_dir)
            if image is None:
                return self._not_found(environ, start_response)
            return self._respond(
                environ, start_response, "200 OK", image,
                content_type="image/png", cache_control=_ACTIVE_CACHE, etag=self._content_etag(image),
            )

        if m := _RE_OG_FEATURE.fullmatch(path):
            image = stored_og_image(con, path)
            if image is not None:
                return self._respond(
                    environ, start_response, "200 OK", image,
                    content_type="image/png", cache_control=_ACTIVE_CACHE, etag=self._content_etag(image),
                )
            image = render_og_feature(con, m[1], m[2], assets_dir=self.assets_dir)
            if image is None:
                return self._not_found(environ, start_response)
            return self._respond(
                environ, start_response, "200 OK", image,
                content_type="image/png", cache_control=_ACTIVE_CACHE, etag=self._content_etag(image),
            )

        if icon := _SITE_ICONS.get(path):
            return self._serve_asset(environ, start_response, "cfb", icon)

        # Static assets (/assets/*, /cfb/assets/*, /cbb/assets/*)
        if m := _RE_ASSET.match(path):
            return self._serve_asset(environ, start_response, m[1], m[2])

        # Legacy .html / trailing-slash redirects (resolve aliases inline for 1-hop 301)
        legacy_target = resolve_legacy_redirect(path)
        if legacy_target is None and path != "/" and path.endswith("/"):
            legacy_target = path.rstrip("/")
        if legacy_target is not None:
            if tm := _RE_TEAM_SEASON.match(legacy_target):
                canonical_slug = self._resolve_team_alias(con, tm[1], tm[2])
                if canonical_slug is not None:
                    legacy_target = f"/{tm[1]}/teams/{canonical_slug}/{tm[3]}"
            elif tm := _RE_TEAM.match(legacy_target):
                canonical_slug = self._resolve_team_alias(con, tm[1], tm[2])
                if canonical_slug is not None:
                    legacy_target = f"/{tm[1]}/teams/{canonical_slug}"
            return self._redirect(environ, start_response, legacy_target)

        # Check stored rich clean-URL pages first (conferences, excitement, picks, CBB full archive, rich landings)
        stored = self._serve_stored_page(environ, start_response, con, path)
        if stored is not None:
            return stored

        if path in HISTORICAL_SOURCE_SHEETS:
            sheet = con.execute("SELECT is_final,data_zlib FROM blobs WHERE path=?", (path,)).fetchone()
            if sheet is None:
                return self._not_found(environ, start_response)
            return self._respond(
                environ, start_response, "200 OK", zlib.decompress(sheet["data_zlib"]),
                content_type="text/plain; charset=utf-8",
                cache_control=_HISTORICAL_CACHE if sheet["is_final"] else _ACTIVE_CACHE,
            )

        try:
            query = dict(parse_qsl(environ.get("QUERY_STRING", ""), max_num_fields=2048))
        except ValueError:
            return self._respond(environ, start_response, "400 Bad Request", b"Too many query parameters",
                                 content_type="text/plain; charset=utf-8")
        if path == "/changelog":
            return self._html(environ, start_response, render_changelog(con))
        if path == ABOUT_PATH:
            return self._html(environ, start_response, render_about(con))
        if path == METHODOLOGY_PATH:
            return self._html(environ, start_response, render_methodology(con))
        if path == "/search":
            return self._html(environ, start_response, render_search(con, query))
        if m := re.fullmatch(r"/(cfb|cbb)/victory-chain", path):
            html = render_victory_chain(con, m[1], query)
            return self._html(environ, start_response, html) if html else self._not_found(environ, start_response)
        if path == REWRITE_PATH:
            return self._html(environ, start_response, render_rewrite_history(con))
        if path == METHOD_PATH:
            return self._html(environ, start_response, render_rewrite_method(con))
        if path == POLL_MIXER_PATH:
            return self._html(environ, start_response, render_poll_mixer(con, query))
        if path == "/cfb/why-above":
            html = render_why_above(con, "cfb", query)
            return self._html(environ, start_response, html) if html else self._not_found(environ, start_response)
        if path == "/cfb/title-audit":
            html = render_title_audit(con, query)
            return self._html(environ, start_response, html) if html else self._not_found(environ, start_response)
        if path == "/cfb/dead-heat":
            html = render_dead_heat(con, query)
            return self._html(environ, start_response, html) if html else self._not_found(environ, start_response)
        if path == "/cliche-court":
            html = render_cliche(con, "", query)
            return self._html(environ, start_response, html) if html else self._not_found(environ, start_response)
        if path == "/cbb/thank-you-cards":
            html = render_thank_you(con, query)
            return self._html(environ, start_response, html) if html else self._not_found(environ, start_response)
        if m := re.fullmatch(r"/(cfb|cbb)/(couch-wins|fluke-or-real|cliche-court)", path):
            html = {"couch-wins": render_couch_wins, "fluke-or-real": render_fluke,
                    "cliche-court": render_cliche}[m[2]](con, m[1], query)
            return self._html(environ, start_response, html) if html else self._not_found(environ, start_response)
        if path in ("/cfb/playoff", "/cbb/bracket"):
            html = render_bracket(con, path.split("/")[1], query)
            return self._html(environ, start_response, html) if html else self._not_found(environ, start_response)
        if path == "/cfb/old-money":
            html = render_old_money(con, "cfb", query)
            return self._html(environ, start_response, html) if html else self._not_found(environ, start_response)
        if path == "/cbb/net":
            html = render_net(con, query)
            return self._html(environ, start_response, html) if html else self._not_found(environ, start_response)
        if path == "/cbb/bubble":
            html = render_bubble(con, query.get("day", ""), query.get("team", ""), view=query.get("view", ""))
            return self._html(environ, start_response, html) if html else self._not_found(environ, start_response)
        if m := re.fullmatch(r"/(cfb|cbb)/simulator", path):
            html = render_simulator(con, m[1], query, self.simulator_schedules)
            return self._html(environ, start_response, html) if html else self._not_found(environ, start_response)
        if m := re.fullmatch(r"/(cfb|cbb)/(games|matchup|compare|records|performance/explore|moral-victories|"
                             r"how-it-aged|chaos|home-advantage|movers|remaining|resume|schedule-swap)", path):
            renderer = {"games": render_impact, "matchup": render_matchup, "compare": render_compare,
                        "resume": render_resume, "schedule-swap": render_schedule_swap,
                        "records": render_records, "performance/explore": render_eval,
                        "moral-victories": render_moral, "how-it-aged": render_aging,
                        "chaos": render_chaos, "home-advantage": render_home_advantage,
                        "movers": render_movers, "remaining": render_remaining}[m[2]]
            html = renderer(con, m[1], query)
            return self._html(environ, start_response, html) if html else self._not_found(environ, start_response)

        if path == "/watch":
            return self._html(environ, start_response, render_watch(con))
        if path == "/double":
            return self._html(environ, start_response, render_double(con, query))

        # Home fallback (when no rich landing page is stored in `pages`)
        if path == "/":
            return self._html(environ, start_response, render_home(con), is_final=False)

        # Sport landing fallback (/cfb, /cbb)
        if m := _RE_SPORT.match(path):
            html = render_sport_home(con, m[1])
            return self._html(environ, start_response, html) if html else self._not_found(environ, start_response)

        # Teams index (/cfb/teams, /cbb/teams)
        if m := _RE_TEAMS.match(path):
            html = render_teams_index(con, m[1], query.get("q",""))
            return self._html(environ, start_response, html) if html else self._not_found(environ, start_response)

        # Program history (/cfb/teams/{slug})
        if m := _RE_TEAM.match(path):
            canonical_slug = self._resolve_team_alias(con, m[1], m[2])
            if canonical_slug is not None:
                return self._redirect(environ, start_response, f"/{m[1]}/teams/{canonical_slug}")
            html = render_program_history(con, m[1], m[2])
            return self._html(environ, start_response, html) if html else self._not_found(environ, start_response)

        # Program season (/cfb/teams/{slug}/{year})
        if m := _RE_TEAM_SEASON.match(path):
            canonical_slug = self._resolve_team_alias(con, m[1], m[2])
            if canonical_slug is not None:
                return self._redirect(environ, start_response, f"/{m[1]}/teams/{canonical_slug}/{m[3]}")
            year = int(m[3])
            html = render_program_season(con, m[1], m[2], year)
            if html is None:
                return self._not_found(environ, start_response)
            sn = con.execute(
                "SELECT sn.is_final FROM seasons sn JOIN sports s ON s.sport_id = sn.sport_id "
                "WHERE s.slug = ? AND sn.year = ?",
                (m[1], year),
            ).fetchone()
            return self._html(environ, start_response, html, is_final=bool(sn["is_final"]) if sn else False)

        # Season landing (/cfb/{year})
        if m := _RE_SEASON.match(path):
            html, is_final = render_season_or_checkpoint(con, m[1], int(m[2]), conference=query.get("conference",""))
            return self._html(environ, start_response, html, is_final=is_final) if html else self._not_found(environ, start_response)

        # Checkpoint (/cfb/{year}/{checkpoint})
        if m := _RE_CHECKPOINT.match(path):
            sport_slug, year, cp_code = m[1], int(m[2]), m[3]
            html, is_final = render_season_or_checkpoint(con, sport_slug, year, cp_code)
            if html is not None:
                return self._html(environ, start_response, html, is_final=is_final)
            if cp_code.startswith("w"):
                week_num = int(cp_code[1:])
                season = con.execute(
                    "SELECT sn.season_id, sn.is_final FROM seasons sn JOIN sports s ON s.sport_id = sn.sport_id "
                    "WHERE s.slug = ? AND sn.year = ?",
                    (sport_slug, year),
                ).fetchone()
                if season is not None:
                    if week_num == 0:
                        has_pre = con.execute(
                            "SELECT 1 FROM checkpoints WHERE season_id = ? AND code = 'PRESEASON'",
                            (season["season_id"],),
                        ).fetchone()
                        return self._redirect(
                            environ, start_response,
                            f"/{sport_slug}/{year}/preseason" if has_pre else f"/{sport_slug}/{year}",
                        )
                    if season["is_final"] and 1 <= week_num <= 25:
                        max_wk_row = con.execute(
                            "SELECT MAX(sort_order) FROM checkpoints WHERE season_id = ? AND code LIKE 'W%'",
                            (season["season_id"],),
                        ).fetchone()
                        if max_wk_row and max_wk_row[0] is not None and week_num > int(max_wk_row[0]):
                            return self._redirect(environ, start_response, f"/{sport_slug}/{year}/final")
            return self._not_found(environ, start_response)

        # Weekly & full-season game views
        if m := _RE_WEEK_VIEW.match(path):
            html, is_final = render_games_view(con, m[1], int(m[2]), m[4], week=int(m[3]))
            return self._html(environ, start_response, html, is_final=is_final) if html else self._not_found(environ, start_response)

        if m := _RE_SEASON_VIEW.match(path):
            html, is_final = render_games_view(con, m[1], int(m[2]), m[3])
            return self._html(environ, start_response, html, is_final=is_final) if html else self._not_found(environ, start_response)

        if m := _RE_BOWLS.match(path):
            html, is_final = render_bowls(con, int(m[1]) if m[1] else None)
            # The undated path follows the season, so it never caches as final.
            is_final = is_final and m[1] is not None
            return self._html(environ, start_response, html, is_final=is_final) if html else self._not_found(environ, start_response)

        # Honors (/cfb/history/champions, /cfb/history/last-place, /cbb/history/...)
        if m := _RE_HONORS.match(path):
            html = render_honors(con, m[1], m[2])
            return self._html(environ, start_response, html) if html else self._not_found(environ, start_response)

        if m := _RE_CONF_HONORS.match(path):
            html = render_conference_honors(con, m[1])
            return self._html(environ, start_response, html) if html else self._not_found(environ, start_response)

        if path == "/cbb/history/ncaa-champions":
            html = render_cbb_ncaa_champions(con)
            return self._html(environ, start_response, html) if html else self._not_found(environ, start_response)

        # Conferences (CFB & CBB)
        if m := _RE_CONF_INDEX.match(path):
            html = render_conference_index(con, m[1])
            return self._html(environ, start_response, html) if html else self._not_found(environ, start_response)

        if m := _RE_CONF_YEAR.match(path):
            html, is_final = render_conference_comparison(con, m[1], int(m[2]))
            return self._html(environ, start_response, html, is_final=is_final) if html else self._not_found(environ, start_response)

        if m := _RE_CONF_MATCHUP.match(path):
            html, is_final = render_conference_matchups(con, m[1], int(m[2]), m[3])
            return self._html(environ, start_response, html, is_final=is_final) if html else self._not_found(environ, start_response)

        if m := _RE_CONF_SEASON.match(path):
            html, is_final = render_conference_season(con, m[1], m[2], int(m[3]))
            return self._html(environ, start_response, html, is_final=is_final) if html else self._not_found(environ, start_response)

        if m := _RE_CONF_HISTORY.match(path):
            html = render_conference_history(con, m[1], m[2])
            return self._html(environ, start_response, html) if html else self._not_found(environ, start_response)

        # Excitement guides, leaderboards, letter grades & shareable pick cards
        if path == "/excitement/grades":
            return self._html(environ, start_response, render_excitement_grades(con), is_final=True)

        if m := _RE_EXCITEMENT_GLOBAL.match(path):
            html = render_excitement_leaders(con, "", m[1].upper())
            return self._html(environ, start_response, html) if html else self._not_found(environ, start_response)

        if m := _RE_EXCITEMENT_SPORT.match(path):
            html = render_excitement_leaders(con, m[1], m[2].upper())
            return self._html(environ, start_response, html) if html else self._not_found(environ, start_response)

        if m := _RE_CFB_EXCITEMENT.match(path):
            html, is_final = render_cfb_season_excitement(con, int(m[1]))
            return self._html(environ, start_response, html, is_final=is_final) if html else self._not_found(environ, start_response)

        if self._has_archive_cards and (m := _RE_GAME_CARD.fullmatch(path)):
            sport, year, early, archive_id, preview = m.groups()
            game = forecast_game(con, sport, int(year), int(archive_id), early=bool(early))
            if game is None:
                return self._not_found(environ, start_response)
            if preview:
                bev = f'{game["bev"]:.1f}' if game["bev"] is not None else None
                image = preview_png(con, sport, game["home_mark"], bev)
                if image is None:
                    return self._not_found(environ, start_response)
                return self._respond(environ, start_response, "200 OK", image, content_type="image/png",
                                     etag=self._content_etag(image))
            html = pick_card_html(con, path, card_fields(con, game, path), result=game)
            return self._html(environ, start_response, html)

        if _RE_PICK_CFB.match(path) or _RE_PICK_CBB.match(path):
            html, is_final = render_pick_card(con, path)
            return self._html(environ, start_response, html, is_final=is_final) if html else self._not_found(environ, start_response)

        # CBB seasons, weeks, progression, excitement, current & tournaments
        if path == "/cbb/current":
            html = render_cbb_current(con)
            return self._html(environ, start_response, html, is_final=False) if html else self._not_found(environ, start_response)

        if path == "/cbb/seasons":
            html = render_cbb_seasons_index(con)
            return self._html(environ, start_response, html) if html else self._not_found(environ, start_response)

        if m := _RE_CBB_SEASON.match(path):
            html, is_final = render_season_or_checkpoint(con, "cbb", int(m[1]), conference=query.get("conference",""))
            return self._html(environ, start_response, html, is_final=is_final) if html else self._not_found(environ, start_response)

        if m := _RE_CBB_WEEK.match(path):
            year = int(m[1])
            raw_wk = m[2].lower()
            if raw_wk == "final":
                cp_code = "final"
            elif raw_wk.startswith("week-"):
                cp_code = f"w{int(raw_wk[5:])}"
            elif raw_wk.startswith("w"):
                cp_code = f"w{int(raw_wk[1:])}"
            else:
                cp_code = f"w{int(raw_wk)}"
            html, is_final = render_season_or_checkpoint(con, "cbb", year, cp_code)
            return self._html(environ, start_response, html, is_final=is_final) if html else self._not_found(environ, start_response)

        if m := _RE_CBB_PROGRESSION.match(path):
            html, is_final = render_cbb_progression(con, int(m[1]))
            return self._html(environ, start_response, html, is_final=is_final) if html else self._not_found(environ, start_response)

        if m := _RE_CBB_EXCITEMENT.match(path):
            html, is_final = render_cbb_season_excitement(con, int(m[1]))
            return self._html(environ, start_response, html, is_final=is_final) if html else self._not_found(environ, start_response)

        if path == "/cbb/tournaments":
            html = render_cbb_tournaments_index(con)
            return self._html(environ, start_response, html) if html else self._not_found(environ, start_response)

        if m := _RE_CBB_TOURNAMENT.match(path):
            html, is_final = render_cbb_tournament_year(con, int(m[1]))
            return self._html(environ, start_response, html, is_final=is_final) if html else self._not_found(environ, start_response)

        # Dated editions (/cbb/editions/{ts})
        if m := _RE_EDITION.match(path):
            html = render_edition(con, m[1], m[2])
            return self._html(environ, start_response, html, is_final=True) if html else self._not_found(environ, start_response)

        # Model performance reports (CFB & CBB)
        if path == "/cfb/performance":
            html = render_performance_index(con)
            return self._html(environ, start_response, html) if html else self._not_found(environ, start_response)

        if path == "/cbb/performance":
            html = render_cbb_performance_index(con)
            return self._html(environ, start_response, html) if html else self._not_found(environ, start_response)

        if m := _RE_PERF_SEASON.match(path):
            sport_slug, year = m[1], int(m[2])
            if sport_slug == "cfb":
                html, is_final = render_performance_season(con, year)
            else:
                html, is_final = render_cbb_performance_season(con, year)
            return self._html(environ, start_response, html, is_final=is_final) if html else self._not_found(environ, start_response)

        return self._not_found(environ, start_response)


def create_app(db_path: Path, assets_dir: Path, *, immutable: bool = False) -> SportsRankApp:
    return SportsRankApp(db_path, assets_dir, immutable=immutable)


def from_env() -> SportsRankApp:
    """WSGI entrypoint factory for Gunicorn / Cloud Run containers."""
    db_path = Path(os.environ.get("SPORTSRANK_DB", ".sportsrank/web/sportsrank.sqlite3"))
    assets_dir = Path(os.environ.get("SPORTSRANK_ASSETS", "website"))
    immutable = os.environ.get("SPORTSRANK_DB_IMMUTABLE", "0") in ("1", "true", "yes")
    app = create_app(db_path, assets_dir, immutable=immutable)
    return bind_if_packaged(app, Path(__file__).with_name("_release_binding.json"))


class _ThreadingWSGIServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True


class _QuietHandler(WSGIRequestHandler):
    def log_message(self, format: str, *args) -> None:  # noqa: A002
        super().log_message(format, *args)


def serve_local(db_path: Path, assets_dir: Path, *, host: str = "127.0.0.1", port: int = 8080) -> None:
    app = create_app(db_path, assets_dir)
    httpd = make_server(host, port, app, server_class=_ThreadingWSGIServer, handler_class=_QuietHandler)
    print(f"Serving SportsRank from {db_path} at http://{host}:{port}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        app.close()
