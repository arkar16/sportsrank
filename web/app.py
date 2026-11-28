"""Stateless WSGI application serving dynamic HTML from read-only SQLite."""

from __future__ import annotations

import csv
import hashlib
import io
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

from .legacy import resolve_legacy_redirect
from .render_api import render_api
from .render import (
    build_cbb_performance_report,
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
    build_cbb_progression_json,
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
    render_cbb_season_excitement,
    render_cfb_season_excitement,
    render_excitement_grades,
    render_excitement_leaders,
    render_pick_card,
)
from .render_simulator import prepare_schedules, render_simulator
from .render_brackets import render_bracket
from .render_search import render_search
from .render_compare import render_compare
from .render_matchup import render_matchup
from .render_impact import render_impact
from .render_records import render_records
from .render_eval import render_eval
from .schema import connect_readonly

_RE_SPORT = re.compile(r"^/(cfb|cbb)$")
_RE_TEAMS = re.compile(r"^/(cfb|cbb)/teams$")
_RE_TEAM = re.compile(r"^/(cfb|cbb)/teams/([a-z0-9-]+)$")
_RE_TEAM_SEASON = re.compile(r"^/(cfb|cbb)/teams/([a-z0-9-]+)/([0-9]{4})$")
_RE_SEASON = re.compile(r"^/(cfb|cbb)/([0-9]{4})$")
_RE_CHECKPOINT = re.compile(r"^/(cfb|cbb)/([0-9]{4})/(preseason|final|w[0-9]+)$")
_RE_WEEK_VIEW = re.compile(r"^/(cfb|cbb)/([0-9]{4})/w([0-9]+)/(results|schedule|spreads)$")
_RE_SEASON_VIEW = re.compile(r"^/(cfb|cbb)/([0-9]{4})/(results|schedule|spreads)$")
_RE_CFB_EXCITEMENT = re.compile(r"^/cfb/([0-9]{4})/excitement$")
_RE_CBB_SEASON = re.compile(r"^/cbb/seasons/([0-9]{4})$")
_RE_CBB_WEEK = re.compile(r"^/cbb/seasons/([0-9]{4})/weeks/(final|[0-9]+|w[0-9]+|week-[0-9]+)$")
_RE_CBB_PROGRESSION = re.compile(r"^/cbb/seasons/([0-9]{4})/progression$")
_RE_CBB_PROGRESSION_JSON = re.compile(r"^/cbb/seasons/([0-9]{4})/progression\.json$")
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
_RE_PICK_CBB = re.compile(r"^/cbb/picks/([0-9]{4}-[0-9]{2}-[0-9]{2})/([a-z0-9-]+)$")
_RE_EDITION = re.compile(r"^/(cfb|cbb)/editions/([A-Za-z0-9._-]+)$")
_RE_PERF_SEASON = re.compile(r"^/(cfb|cbb)/performance/([0-9]{4})$")
_RE_PERF_FILE = re.compile(r"^/(cfb|cbb)/performance/([0-9]{4})/(report\.json|games\.csv|weekly\.csv)$")
_RE_ASSET = re.compile(r"^/(?:(cfb|cbb)/)?assets/(.+)$")
_IMMUTABLE_ASSET = re.compile(r"^(?:program-marks|share-icons/[^/]+)/[0-9a-f]{64}\.png$|^team-logos/[0-9]+\.png$")
_ACTIVE_CACHE = "public, max-age=300, s-maxage=3600"
_HISTORICAL_CACHE = "public, max-age=3600, s-maxage=604800"

mimetypes.add_type("font/ttf", ".ttf")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("application/javascript", ".js")


def _dicts_to_csv(rows: list[dict]) -> bytes:
    if not rows:
        return b""
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue().encode("utf-8")


class SportsRankApp:
    """Thread-safe WSGI application backed by a read-only SQLite database."""

    def __init__(self, db_path: Path, assets_dir: Path, *, immutable: bool = False):
        self.db_path = db_path.resolve()
        self.assets_dir = assets_dir.resolve()
        self.immutable = immutable
        self._local = threading.local()
        con = self._db()
        row = con.execute("SELECT value FROM meta WHERE key = 'release_id'").fetchone()
        self.release_id = row["value"] if row else "dev"
        self.simulator_schedules = prepare_schedules(con)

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
        if etag:
            headers.append(("ETag", etag))
            validators = {tag.strip().removeprefix("W/") for tag in environ.get("HTTP_IF_NONE_MATCH", "").split(",")}
            if status == "200 OK" and ("*" in validators or etag.removeprefix("W/") in validators):
                start_response("304 Not Modified", headers)
                return [b""]
        headers.append(("Content-Length", str(len(body))))
        start_response(status, headers)
        if environ.get("REQUEST_METHOD") == "HEAD":
            return [b""]
        return [body]

    def _release_etag(self, body: bytes) -> str:
        digest = hashlib.sha256(body).hexdigest()[:16]
        return f'W/"{self.release_id}-{digest}"'

    def _html(self, environ: dict, start_response, html: str, *, status: str = "200 OK", is_final: bool = False):
        body = html.encode("utf-8")
        return self._respond(
            environ, start_response, status, body,
            cache_control=_HISTORICAL_CACHE if is_final else _ACTIVE_CACHE, etag=self._release_etag(body),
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
            if version_matches or _IMMUTABLE_ASSET.match(rel_path) or rel_path.endswith(".ttf")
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
            cache_control="public, max-age=60",
        )

    def __call__(self, environ: dict, start_response):
        method = environ.get("REQUEST_METHOD", "GET")
        path = environ.get("PATH_INFO", "/") or "/"
        if path == "/api/v1" or path.startswith("/api/v1/"):
            api = render_api(self._db(), path, environ.get("QUERY_STRING", ""), method)
            headers = [("Access-Control-Allow-Origin", "*")]
            if api.status == 405:
                headers.append(("Allow", "GET, HEAD"))
            cache = _HISTORICAL_CACHE if api.historical else _ACTIVE_CACHE
            return self._respond(
                environ, start_response, f"{api.status.value} {api.status.phrase}", api.body,
                content_type=api.content_type, extra_headers=headers,
                cache_control=cache if api.status == 200 else "no-store",
                etag=self._release_etag(api.body) if api.status == 200 else None,
            )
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

        if path in ("/health", "/healthz"):
            payload = json.dumps({"status": "ok", "release_id": self.release_id}).encode("utf-8")
            return self._respond(
                environ, start_response, "200 OK", payload,
                content_type="application/json; charset=utf-8", cache_control="no-store",
            )

        # Static assets (/assets/*, /cfb/assets/*, /cbb/assets/*)
        if m := _RE_ASSET.match(path):
            return self._serve_asset(environ, start_response, m[1], m[2])

        # Legacy .html / trailing-slash redirects
        legacy_target = resolve_legacy_redirect(path)
        if legacy_target is not None:
            return self._redirect(environ, start_response, legacy_target)
        if path != "/" and path.endswith("/"):
            return self._redirect(environ, start_response, path.rstrip("/"))

        # Check stored rich clean-URL pages first (conferences, excitement, picks, CBB full archive, rich landings)
        stored = self._serve_stored_page(environ, start_response, con, path)
        if stored is not None:
            return stored

        # Check stored public JSON/CSV data blobs
        blob = con.execute(
            "SELECT content_type, is_final, data_zlib FROM blobs WHERE path = ?",
            (path,),
        ).fetchone()
        if blob is not None:
            cc = "public, max-age=3600, s-maxage=86400" if blob["is_final"] else "public, max-age=300, s-maxage=3600"
            return self._respond(
                environ, start_response, "200 OK", zlib.decompress(blob["data_zlib"]),
                content_type=blob["content_type"], cache_control=cc,
            )

        try:
            query = dict(parse_qsl(environ.get("QUERY_STRING", ""), max_num_fields=2048))
        except ValueError:
            return self._respond(environ, start_response, "400 Bad Request", b"Too many query parameters",
                                 content_type="text/plain; charset=utf-8")
        if path == "/search":
            return self._html(environ, start_response, render_search(con, query))
        if path in ("/cfb/playoff", "/cbb/bracket"):
            html = render_bracket(con, path.split("/")[1], query)
            return self._html(environ, start_response, html) if html else self._not_found(environ, start_response)
        if m := re.fullmatch(r"/(cfb|cbb)/simulator", path):
            html = render_simulator(con, m[1], query, self.simulator_schedules)
            return self._html(environ, start_response, html) if html else self._not_found(environ, start_response)
        if m := re.fullmatch(r"/(cfb|cbb)/(games|matchup|compare|records|performance/explore)", path):
            renderer = {"games": render_impact, "matchup": render_matchup, "compare": render_compare,
                        "records": render_records, "performance/explore": render_eval}[m[2]]
            html = renderer(con, m[1], query)
            return self._html(environ, start_response, html) if html else self._not_found(environ, start_response)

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
            html = render_program_history(con, m[1], m[2])
            return self._html(environ, start_response, html) if html else self._not_found(environ, start_response)

        # Program season (/cfb/teams/{slug}/{year})
        if m := _RE_TEAM_SEASON.match(path):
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

        if m := _RE_CBB_PROGRESSION_JSON.match(path):
            payload = build_cbb_progression_json(con, int(m[1]))
            if payload is None:
                return self._not_found(environ, start_response)
            raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
            return self._respond(
                environ, start_response, "200 OK", raw,
                content_type="application/json; charset=utf-8",
                cache_control="public, max-age=3600, s-maxage=86400",
            )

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

        # Model performance HTML & downloads (CFB & CBB)
        if path == "/cfb/performance":
            html = render_performance_index(con)
            return self._html(environ, start_response, html) if html else self._not_found(environ, start_response)

        if path == "/cbb/performance":
            html = render_cbb_performance_index(con)
            return self._html(environ, start_response, html) if html else self._not_found(environ, start_response)

        if path in ("/cfb/performance/seasons.csv", "/cfb/performance/market-lines.json", "/cbb/performance/seasons.csv"):
            sport_slug = path.split("/")[1]
            name = path.rsplit("/", 1)[1]
            pblob = con.execute(
                "SELECT pb.content_type, pb.data_zlib FROM performance_blobs pb "
                "JOIN sports s ON s.sport_id = pb.sport_id WHERE s.slug = ? AND pb.name = ?",
                (sport_slug, name),
            ).fetchone()
            if pblob is None:
                return self._not_found(environ, start_response)
            raw = zlib.decompress(pblob["data_zlib"])
            return self._respond(
                environ, start_response, "200 OK", raw,
                content_type=pblob["content_type"], cache_control="public, max-age=300, s-maxage=3600",
            )

        if m := _RE_PERF_SEASON.match(path):
            sport_slug, year = m[1], int(m[2])
            if sport_slug == "cfb":
                html, is_final = render_performance_season(con, year)
            else:
                html, is_final = render_cbb_performance_season(con, year)
            return self._html(environ, start_response, html, is_final=is_final) if html else self._not_found(environ, start_response)

        if m := _RE_PERF_FILE.match(path):
            sport_slug, year, filename = m[1], int(m[2]), m[3]
            if sport_slug == "cfb":
                row = con.execute(
                    "SELECT ps.report_json_zlib FROM performance_seasons ps "
                    "JOIN sports s ON s.sport_id = ps.sport_id WHERE s.slug = 'cfb' AND ps.year = ?",
                    (year,),
                ).fetchone()
                if row is None or not row["report_json_zlib"]:
                    return self._not_found(environ, start_response)
                raw_json = zlib.decompress(row["report_json_zlib"])
                if filename == "report.json":
                    return self._respond(
                        environ, start_response, "200 OK", raw_json,
                        content_type="application/json; charset=utf-8",
                        cache_control="public, max-age=3600, s-maxage=86400",
                    )
                data = json.loads(raw_json)
            else:
                data = build_cbb_performance_report(con, year)
                if data is None:
                    return self._not_found(environ, start_response)
                if filename == "report.json":
                    raw_json = json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
                    return self._respond(
                        environ, start_response, "200 OK", raw_json,
                        content_type="application/json; charset=utf-8",
                        cache_control="public, max-age=3600, s-maxage=86400",
                    )
            key = "games" if filename == "games.csv" else "weekly"
            return self._respond(
                environ, start_response, "200 OK", _dicts_to_csv(data.get(key, [])),
                content_type="text/csv; charset=utf-8",
                cache_control="public, max-age=3600, s-maxage=86400",
            )

        return self._not_found(environ, start_response)


def create_app(db_path: Path, assets_dir: Path, *, immutable: bool = False) -> SportsRankApp:
    return SportsRankApp(db_path, assets_dir, immutable=immutable)


def from_env() -> SportsRankApp:
    """WSGI entrypoint factory for Gunicorn / Cloud Run containers."""
    db_path = Path(os.environ.get("SPORTSRANK_DB", ".sportsrank/web/sportsrank.sqlite3"))
    assets_dir = Path(os.environ.get("SPORTSRANK_ASSETS", "website"))
    immutable = os.environ.get("SPORTSRANK_DB_IMMUTABLE", "0") in ("1", "true", "yes")
    return create_app(db_path, assets_dir, immutable=immutable)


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
