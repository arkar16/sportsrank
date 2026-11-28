"""Version 1 of the public, read-only SportsRank data API."""

import csv
from dataclasses import dataclass
from html import escape
from http import HTTPStatus
import io
import json
import re
from urllib.parse import parse_qsl

from .archive_forms import game_link
from .render import _conference_slug, _layout, program_history_rows
from .render_impact import METRICS, era_bounds, impact_games
from .render_matchup import matchup_team, price_matchup, venue_adjustment


_JSON = "application/json; charset=utf-8"
_CSV = "text/csv; charset=utf-8"
_RANKING = ("rank", "slug", "team", "rating", "record", "conference", "mov", "sos")
_HISTORY = ("season", "label", "checkpoint", "rank", "rating", "record", "conference", "best_rank", "final_rank")
_GAME = (
    "season", "week", "date", "away_team", "home_team", "away_score", "home_score", "neutral_site", "value",
    "away_rank", "home_rank", "away_rating", "home_rating", "away_cors_delta", "home_cors_delta",
    "bev", "aev", "aev_estimated", "url",
)


@dataclass(frozen=True)
class ApiResponse:
    body: bytes
    content_type: str = _JSON
    historical: bool = False
    status: HTTPStatus = HTTPStatus.OK


class _RequestError(Exception):
    def __init__(self, message, status=HTTPStatus.BAD_REQUEST):
        super().__init__(message)
        self.status = status


def _json_bytes(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


def _table(query, metadata, collection, fields, rows, *, historical=False):
    if query.get("format") == "csv":
        out = io.StringIO(newline="")
        writer = csv.writer(out)
        writer.writerow((*metadata, *fields))
        for row in rows:
            writer.writerow((*metadata.values(), *(row[field] for field in fields)))
        return ApiResponse(out.getvalue().encode("utf-8"), _CSV, historical)
    return ApiResponse(_json_bytes({**metadata, collection: rows}), historical=historical)


def _parse_query(raw):
    try:
        pairs = parse_qsl(raw, keep_blank_values=True, strict_parsing=True, max_num_fields=16)
    except ValueError:
        raise _RequestError("Use a query string of name=value pairs (at most 16).") from None
    query = {}
    for key, value in pairs:
        if key in query:
            raise _RequestError(f"Supply {key} only once.")
        if not value.strip():
            raise _RequestError(f"Supply a value for {key}.")
        query[key] = value
    return query


def _parameters(query, *names, formats=("json", "csv")):
    unknown = query.keys() - {"format", *names}
    if unknown:
        raise _RequestError(f"Unknown parameter: {min(unknown)}.")
    if query.get("format", "json") not in formats:
        raise _RequestError("format must be " + " or ".join(formats) + ".")
    if "conference" in query and not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", query["conference"]):
        raise _RequestError("Use a lowercase conference slug, such as big-ten.")


def _rankings(con, sport, query, *, year=None):
    current = year is None
    _parameters(query, "conference", "limit" if current else "checkpoint")
    limit = None
    if "limit" in query:
        value = query["limit"]
        if not re.fullmatch(r"0*[1-9][0-9]*", value):
            raise _RequestError("limit must be a positive integer.")
        try:
            limit = int(value)
        except ValueError:
            raise _RequestError("limit is too large.") from None
    requested = query.get("checkpoint")
    if requested and not (requested == "live" and sport["slug"] == "cbb") and not re.fullmatch(
            r"preseason|final|w[0-9]+", requested):
        raise _RequestError("Use a numbered week, preseason, final, or an active basketball live checkpoint.")
    year = sport["current_season"] if current else year
    season = con.execute(
        "SELECT season_id,latest_checkpoint,is_final FROM seasons WHERE sport_id=? AND year=? AND is_ranked=1",
        (sport["sport_id"], year),
    ).fetchone()
    if season is None:
        raise _RequestError("No ranked season for this sport and year.", HTTPStatus.NOT_FOUND)
    code = requested.upper() if requested else season["latest_checkpoint"]
    if requested == "preseason" and sport["slug"] == "cbb":
        code = "W0"
    checkpoint = con.execute(
        "SELECT checkpoint_id FROM checkpoints WHERE season_id=? AND code=?", (season["season_id"], code)
    ).fetchone()
    if checkpoint is None:
        raise _RequestError("No ranking at that checkpoint.", HTTPStatus.NOT_FOUND)
    rows = con.execute(
        "SELECT r.rank,p.slug,p.canonical_name AS team,r.rating_num AS rating,r.record_text AS record,"
        "r.conference,r.mov,r.sos FROM rankings r JOIN programs p USING(program_id) "
        "WHERE checkpoint_id=? ORDER BY r.rank,p.slug",
        (checkpoint["checkpoint_id"],),
    )
    conf = query.get("conference")
    standings = [dict(r) for r in rows if not conf or _conference_slug(r["conference"]) == conf]
    metadata = {"sport": sport["slug"], "season": year, "checkpoint": code.lower()}
    historical = not current and bool(season["is_final"])
    return _table(query, metadata, "rankings", _RANKING, standings[:limit], historical=historical)


def _team_history(con, sport, slug, query):
    _parameters(query)
    p = con.execute(
        "SELECT program_id,canonical_name,mark_path FROM programs WHERE sport_id=? AND slug=?",
        (sport["sport_id"], slug),
    ).fetchone()
    if p is None:
        raise _RequestError("Unknown program in this sport.", HTTPStatus.NOT_FOUND)
    history = [
        {
            "season": r["year"], "label": r["season_label"], "checkpoint": r["latest_checkpoint"].lower(),
            "rank": r["latest_rank"], "rating": r["latest_rating_num"], "record": r["latest_record"],
            "conference": r["latest_conf"], "best_rank": r["best_rank"], "final_rank": r["final_rank"],
        }
        for r in program_history_rows(con, p["program_id"])
    ]
    metadata = {"sport": sport["slug"], "slug": slug, "team": p["canonical_name"], "mark_path": p["mark_path"]}
    return _table(query, metadata, "history", _HISTORY, history)


def _matchup(con, sport, query):
    required = ("a", "year_a", "b", "year_b", "site")
    _parameters(query, *required, formats=("json",))
    for field in required:
        if field not in query:
            raise _RequestError(f"Missing required parameter: {field}.")
    site = query["site"]
    if site not in ("home", "away", "neutral"):
        raise _RequestError("site must be home, away, or neutral.")
    teams = []
    selections = {}
    for side in ("a", "b"):
        year = query["year_" + side]
        if not re.fullmatch(r"[0-9]{4}", year):
            raise _RequestError(f"year_{side} must be a four-digit season.")
        t = matchup_team(con, sport["sport_id"], query[side], year)
        if t is None:
            raise _RequestError(f"Team {side.upper()} has no ranking for that sport and season.")
        teams.append(t)
        selections[side] = {
            "team": t["canonical_name"], "slug": t["slug"], "season": t["year"],
            "checkpoint": t["latest_checkpoint"].lower(), "rank": t["rank"], "rating": t["rating"],
            "record": t["record_text"], "conference": t["conference"],
        }
    a, b = teams
    venue_year, adjustment = venue_adjustment(con, sport, a, b, site)
    margin, probability, bev = price_matchup(sport["slug"], a["rating"], b["rating"], a["rank"], b["rank"], adjustment)
    payload = {
        "sport": sport["slug"], **selections, "site": site, "venue_year": venue_year,
        "venue_adjustment": adjustment, "margin_a": margin, "win_probability_a": probability,
        "win_probability_b": 1 - probability, "bev": bev,
    }
    historical = bool(a["is_final"] and b["is_final"]) and (site == "neutral" or a["year"] == b["year"])
    return ApiResponse(_json_bytes(payload), historical=historical)


def _impact(con, sport, query):
    _parameters(query, "metric", "scope", "season", "era", "team", "conference", "exclude_entrants", "limit")
    slug = sport["slug"]
    metric = query.get("metric", "best")
    if metric not in METRICS or (metric == "non_fbs" and slug != "cfb"):
        raise _RequestError("Unknown impact metric for this sport.")
    scope = query.get("scope", "all")
    if scope not in ("all", "current"):
        raise _RequestError("scope must be all or current.")
    season = query.get("season")
    if season:
        if not re.fullmatch(r"[0-9]{4}", season):
            raise _RequestError("season must be a four-digit year.")
        if scope == "current" and int(season) != sport["current_season"]:
            raise _RequestError("season must match the current season when scope=current.")
    if "era" in query:
        bounds = era_bounds(query["era"])
        if bounds is None or bounds[1] < bounds[0]:
            raise _RequestError("era must be a decade or an inclusive year range, such as 2000s or 2000-2025.")
    if query.get("exclude_entrants", "0") not in ("0", "1"):
        raise _RequestError("exclude_entrants must be 0 or 1.")
    limit = query.get("limit", "25")
    if limit not in ("25", "50", "100"):
        raise _RequestError("limit must be 25, 50, or 100.")
    rows = [
        {
            "season": g["year"], "week": g["week"], "date": g["game_date"] or None,
            "away_team": g["away_school"], "home_team": g["home_school"], "away_score": g["away_score"],
            "home_score": g["home_score"], "neutral_site": bool(g["neutral_site"]), "value": g["value"],
            "away_rank": g["away_rank"], "home_rank": g["home_rank"], "away_rating": g["away_rating"],
            "home_rating": g["home_rating"], "away_cors_delta": g["away_cors_delta"],
            "home_cors_delta": g["home_cors_delta"], "bev": g["bev"], "aev": g["aev"],
            "aev_estimated": bool(g["aev_estimated"]), "url": game_link(slug, g["year"], g),
        }
        for g in impact_games(con, sport, query, metric, int(limit))
    ]
    historical = scope == "all"
    if season and historical:
        closed = con.execute(
            "SELECT is_final FROM seasons WHERE sport_id=? AND year=?", (sport["sport_id"], season)
        ).fetchone()
        historical = bool(closed and closed[0])
    return _table(query, {"sport": slug, "metric": metric}, "games", _GAME, rows, historical=historical)


def _docs(con):
    endpoints = [
        ("rankings/current", "Current rankings",
         "The latest ranked checkpoint in the current season. Filter with conference (slug) and limit "
         "(positive integer, default all). National ranks are preserved.",
         "sport, season, checkpoint, rankings[]", _RANKING,
         "/api/v1/cfb/rankings/current?conference=big-ten&limit=10"),
        ("seasons/{year}", "Season standings",
         "Choose checkpoint=final, preseason, or wN (default latest). Basketball also accepts live when available. "
         "Basketball preseason is w0. "
         "Filter with conference (slug).",
         "sport, season, checkpoint, rankings[]", _RANKING,
         "/api/v1/cbb/seasons/2026?checkpoint=final&conference=acc&format=csv"),
        ("teams/{slug}", "Program history",
         "Use the program slug from the rankings. Includes every ranked season, newest first. "
         "Rank, rating, record and conference are from the season’s closing or latest checkpoint. "
         "best_rank is the best at any checkpoint that season.",
         "sport, slug, team, mark_path, history[]", _HISTORY, "/api/v1/cfb/teams/northern-arizona"),
        ("matchup", "Hypothetical matchup",
         "Supply a and b (program slugs or names), year_a and year_b (four digits), and site=home "
         "(A hosts), away (B hosts), or neutral. JSON only. Closed seasons use FINAL and active seasons "
         "use their latest checkpoint. The host’s court or league home advantage comes from the common "
         "season or, for cross-era matchups, the current season. Positive margin_a favors A. "
         "Win probabilities range from 0 to 1.",
         "sport, a, b, site, venue_year, venue_adjustment, margin_a, win_probability_a, win_probability_b, bev",
         ("team", "slug", "season", "checkpoint", "rank", "rating", "record", "conference"),
         "/api/v1/cbb/matchup?a=72&year_a=2026&b=200&year_b=2026&site=home"),
        ("games/impact", "Impactful games",
         "Choose metric=best (default), worst, non_fbs (football), upset, marquee, or swing. "
         "scope=all (default) selects closed seasons. scope=current selects the active season. "
         "An explicit season (four digits) selects that season, including an active one. "
         "Narrow by era (2000s or 2000–2025), team (slug or name), or conference (slug in the game’s season). "
         "exclude_entrants=1 skips games involving first-season entrants. The default is 0. "
         "limit accepts 25 (default), 50, or 100. Games sort by descending metric value, then archive order.",
         "sport, metric, games[]", _GAME, "/api/v1/cfb/games/impact?metric=upset&era=2000-2025"),
    ]
    body = [
        "<h1>SportsRank public API</h1><p>Read college football (cfb) and men’s basketball (cbb) records "
        "from the published release. <code>GET /api/v1</code> returns this HTML reference. "
        "Each endpoint accepts GET and HEAD without credentials. "
        "Use four-digit season years, including the ending year for basketball.</p>"
        "<p>Use format=json (default) or format=csv on tabular endpoints. CSV includes a header and "
        "repeats the top-level fields on each row. Missing values are null in JSON and empty in CSV. "
        "A filter with no matches returns an empty table. Use the ETag with If-None-Match to revalidate a response. "
        "Errors return a JSON object with an <code>error</code> message "
        "and status 400 (parameters), 404 (resource), or 405 (method).</p>"
    ]
    for path, title, help_text, envelope, fields, example in endpoints:
        body.append(
            f'<section><h2>{title}</h2><p><code>GET /api/v1/{{sport}}/{escape(path)}</code></p>'
            f'<p>{escape(help_text)}</p><p>JSON fields <code>{escape(envelope)}</code>. '
            f'{"Team" if path == "matchup" else "Row"} fields <code>{", ".join(fields)}</code>.</p>'
            f'<p><a href="{escape(example)}">{escape(example)}</a></p></section>'
        )
    page = _layout(con, "Public data API | SportsRank", "".join(body))
    return ApiResponse(page.encode("utf-8"), "text/html; charset=utf-8", historical=True)


def render_api(con, path, raw_query, method):
    """Dispatch only the documented resources, independently of stored pages and blobs."""
    try:
        if method not in ("GET", "HEAD"):
            raise _RequestError("Use GET or HEAD.", HTTPStatus.METHOD_NOT_ALLOWED)
        path = path.removesuffix("/")
        query = _parse_query(raw_query)
        if path == "/api/v1":
            if query:
                raise _RequestError("The API index takes no parameters.")
            return _docs(con)
        match = re.fullmatch(r"/api/v1/(cfb|cbb)/(.+)", path)
        if match:
            sport = con.execute(
                "SELECT sport_id,slug,current_season FROM sports WHERE slug=?", (match[1],)
            ).fetchone()
            if sport is not None:
                resource = match[2]
                if resource == "rankings/current":
                    return _rankings(con, sport, query)
                if season := re.fullmatch(r"seasons/([0-9]{4})", resource):
                    return _rankings(con, sport, query, year=int(season[1]))
                if team := re.fullmatch(r"teams/([a-z0-9-]+)", resource):
                    return _team_history(con, sport, team[1], query)
                if resource == "matchup":
                    return _matchup(con, sport, query)
                if resource == "games/impact":
                    return _impact(con, sport, query)
        raise _RequestError("Unknown API resource.", HTTPStatus.NOT_FOUND)
    except _RequestError as exc:
        return ApiResponse(_json_bytes({"error": str(exc)}), status=exc.status)
