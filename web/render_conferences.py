"""Dynamic server-side HTML renderer for CFB & CBB conference pages."""

from __future__ import annotations

from collections import OrderedDict, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from html import escape
import re
import sqlite3
from statistics import mean, median
import threading
from zoneinfo import ZoneInfo

from .render import (
    _game_score, _layout, _provisional_lines, _schedule_line, _season_team_directory, _win_probability, plural, sport_crumbs,
)
from .render_net import has_cbb_net_wab, net_href
from .schema import has_cbb_net
from .team_sheets import format_wab

_EASTERN = ZoneInfo("America/New_York")
_INDEPENDENTS = {"Independents", "FBS Independents", "Indep."}
_UNAFFILIATED = _INDEPENDENTS | {"", "—"}
_DASH = "—"
_RECORD_RE = re.compile(r"^(\d+)\s*[-–]\s*(\d+)(?:\s*[-–]\s*(\d+))?$")
_CONFERENCE_HONORS = "Best and worst conferences by year"


def conference_slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def _conference_season_description(label: str, name: str, summary: dict, checkpoint: str) -> str:
    facts = [plural(summary["team_count"], "team"), f"mean CORS {summary['mean_cors']:.2f}"]
    if summary["rank"] is not None:
        facts.insert(0, f"#{summary['rank']} of {summary['ranked_count']} conferences")
    if summary["overall"] is not None:
        facts.append(f"{summary['overall']} overall")
    if summary["ooc"] is not None:
        facts.append(f"{summary['ooc']} out of conference")
    return f"{label} {name} ({_edition_label(checkpoint)}): " + ", ".join(facts) + ". Standings and game results."


def _conference_pair(first: str, second: str) -> tuple[str, str]:
    return (first, second) if first <= second else (second, first)


def _season_url(sport_slug: str, year: int) -> str:
    return f"/cbb/seasons/{year}" if sport_slug == "cbb" else f"/cfb/{year}"


def _year_label(sport_slug: str, year: int) -> str:
    return f"{year - 1}–{str(year)[-2:]}" if sport_slug == "cbb" else str(year)


def _edition_label(checkpoint: str) -> str:
    if checkpoint == "FINAL":
        return "Final"
    if checkpoint == "PRESEASON":
        return "Preseason"
    if checkpoint.startswith("W"):
        wk = int(checkpoint[1:])
        return "Preseason" if wk == 0 else f"Through Week {wk}"
    return checkpoint.title()


@dataclass
class _Record:
    wins: int = 0
    losses: int = 0
    ties: int = 0
    margin: int = 0

    @classmethod
    def from_text(cls, text: str | None) -> _Record | None:
        if not text:
            return None
        m = _RECORD_RE.fullmatch(text.strip())
        return cls(*(int(part or 0) for part in m.groups())) if m else None

    def __add__(self, other: _Record) -> _Record:
        return _Record(
            self.wins + other.wins,
            self.losses + other.losses,
            self.ties + other.ties,
            self.margin + other.margin,
        )

    def add_game(self, margin: int) -> None:
        self.wins += int(margin > 0)
        self.losses += int(margin < 0)
        self.ties += int(margin == 0)
        self.margin += margin

    @property
    def games(self) -> int:
        return self.wins + self.losses + self.ties

    @property
    def win_pct(self) -> float | None:
        return (self.wins + self.ties / 2) / self.games if self.games else None

    def __str__(self) -> str:
        parts = (self.wins, self.losses, self.ties) if self.ties else (self.wins, self.losses)
        return "–".join(map(str, parts))


def _percentage(rec: _Record) -> str:
    return f"{rec.win_pct:.1%}" if rec.win_pct is not None else _DASH


def _record_with_pct(rec: _Record | None) -> str:
    if rec is None:
        return _DASH
    return f"{rec} ({_percentage(rec)})" if rec.games else str(rec)


def _project(rec: _Record | None, probs: list[float]) -> str:
    if rec is None:
        return _DASH
    wins = rec.wins + rec.ties / 2 + sum(probs)
    losses = rec.losses + rec.ties / 2 + sum(1.0 - p for p in probs)
    return f"{wins:.1f}–{losses:.1f}"


def _is_conference_game(game: sqlite3.Row, home_conf: str, away_conf: str) -> bool:
    cg = game["conference_game"]
    return (
        not game["postseason"]
        and home_conf not in _UNAFFILIATED
        and home_conf == away_conf
        and (cg is None or bool(cg))
    )


def _opponent_conference(
    standing: sqlite3.Row | None,
    division: str,
    sport_slug: str,
    groups: dict[str, list[sqlite3.Row]],
) -> str:
    if sport_slug == "cbb" and (division or "").lower() == "non-d1":
        return "Non-D-I"
    if standing is not None and standing["conference"] not in ("", _DASH):
        return standing["conference"]
    if sport_slug == "cbb" and standing is None:
        return "Non-D-I"
    if standing is None:
        return "FCS" if (division or "").lower() == "fcs" else "Other"
    return next((name for name in groups if name in _INDEPENDENTS), "Independents")


def _game_conferences(
    game: sqlite3.Row,
    standings: dict[str, sqlite3.Row],
    groups: dict[str, list[sqlite3.Row]],
    sport_slug: str,
) -> tuple[str, str]:
    return (
        _opponent_conference(standings.get(game["home_school"]), game["home_division"], sport_slug, groups),
        _opponent_conference(standings.get(game["away_school"]), game["away_division"], sport_slug, groups),
    )


def _build_matchup_log(
    games: list[sqlite3.Row],
    standings: dict[str, sqlite3.Row],
    groups: dict[str, list[sqlite3.Row]],
    sport_slug: str,
) -> dict[tuple[str, str], list[sqlite3.Row]]:
    """Group games by conference pair for the matchup pages.

    The log includes scheduled OOC games and explicitly designated
    nonconference games between members of the same league.
    """
    matchup_log = defaultdict(list)
    for game in games:
        if (
            game["home_score"] is None
            and game["away_score"] is None
            and (game["home_school"] == "TBD" or game["away_school"] == "TBD")
        ):
            continue
        hc, ac = _game_conferences(game, standings, groups, sport_slug)
        if _is_conference_game(game, hc, ac):
            continue
        if hc == ac and sport_slug == "cbb" and hc not in _UNAFFILIATED and game["postseason"]:
            continue
        matchup_log[_conference_pair(hc, ac)].append(game)
    return matchup_log


def _start_dt(start_utc: str) -> datetime | None:
    if not start_utc:
        return None
    try:
        dt = datetime.fromisoformat(start_utc)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_EASTERN if len(start_utc) == 10 else timezone.utc)
    return dt.astimezone(timezone.utc)


def _fixture_key(game: sqlite3.Row, sport_slug: str):
    home, away = (
        _conference_pair(game["home_school"], game["away_school"])
        if game["neutral_site"]
        else (game["home_school"], game["away_school"])
    )
    dt = _start_dt(game["start_utc"]) if sport_slug == "cbb" else None
    day_or_week = int(game["week"])
    if sport_slug == "cbb":
        day_or_week = dt.astimezone(_EASTERN).date().isoformat() if dt else game["game_date"] or day_or_week
    return day_or_week, home, away, bool(game["neutral_site"])


_THREAD_CACHE = threading.local()
_SEASON_CTX_CACHE_MAX = 16


def _load_season_conference_context(con: sqlite3.Connection, sport_slug: str, year: int):
    """Load standings, conference groups, and computed season records/OOC/projections."""
    cache = getattr(_THREAD_CACHE, "season_ctx", None)
    if cache is None:
        cache = OrderedDict()
        _THREAD_CACHE.season_ctx = cache
    cache_key = (con, sport_slug, year)
    if cache_key in cache:
        cache.move_to_end(cache_key)
        return cache[cache_key]
    ctx = _compute_season_conference_context(con, sport_slug, year)
    cache[cache_key] = ctx
    if len(cache) > _SEASON_CTX_CACHE_MAX:
        cache.popitem(last=False)
    return ctx


def _load_matchup_context(con: sqlite3.Connection, sport_slug: str, year: int):
    """Load only what a matchup page shows, reusing this thread's full season context when it has one."""
    cache = getattr(_THREAD_CACHE, "season_ctx", {})
    cache_key = (con, sport_slug, year)
    if cache_key in cache:
        cache.move_to_end(cache_key)
        return cache[cache_key]
    loaded = _load_season_standings(con, sport_slug, year)
    if loaded is None:
        return None
    season, cps, standings, groups = loaded
    games = con.execute(
        "SELECT week, home_school, away_school, home_score, away_score, neutral_site, start_utc, status, "
        "home_division, away_division, conference_game, postseason, tipoff_label "
        "FROM games WHERE season_id = ? ORDER BY week ASC, game_id ASC",
        (season["season_id"],),
    ).fetchall()
    return {
        "season": season,
        "checkpoint": cps[-1]["code"],
        "groups": groups,
        "team_routes": _season_team_directory(con, season["season_id"])[0],
        "matchup_log": _build_matchup_log(games, standings, groups, sport_slug),
    }


def _load_season_standings(con: sqlite3.Connection, sport_slug: str, year: int):
    """Load a ranked season, its checkpoints, and its latest standings by school and by conference."""
    season = con.execute(
        "SELECT sn.*, s.current_season, s.name AS sport_name FROM seasons sn "
        "JOIN sports s ON s.sport_id = sn.sport_id "
        "WHERE s.slug = ? AND sn.year = ? AND sn.is_ranked = 1",
        (sport_slug, year),
    ).fetchone()
    if season is None:
        return None

    cps = con.execute(
        "SELECT checkpoint_id, code, label, sort_order, cutoff_utc FROM checkpoints "
        "WHERE season_id = ? ORDER BY sort_order ASC",
        (season["season_id"],),
    ).fetchall()
    if not cps:
        return None

    standings_rows = con.execute(
        "SELECT r.rank, r.rating, r.rating_num, r.record_text, r.conference, "
        "p.program_id, p.slug, p.canonical_name, p.mark_path "
        "FROM rankings r JOIN programs p ON p.program_id = r.program_id "
        "WHERE r.checkpoint_id = ? ORDER BY r.rank ASC",
        (cps[-1]["checkpoint_id"],),
    ).fetchall()
    if not standings_rows:
        return None

    standings = {r["canonical_name"]: r for r in standings_rows}
    groups: dict[str, list[sqlite3.Row]] = defaultdict(list)
    for r in standings_rows:
        if r["conference"] and r["conference"] != _DASH:
            groups[r["conference"]].append(r)
    if not groups:
        return None
    return season, cps, standings, groups


def _compute_season_conference_context(con: sqlite3.Connection, sport_slug: str, year: int):
    loaded = _load_season_standings(con, sport_slug, year)
    if loaded is None:
        return None
    season, cps, standings, groups = loaded
    cp_code = cps[-1]["code"]

    # Preseason & per-week pregame ranks for opponent-rank labels on Best Win / Worst Loss
    pre_code = "PRESEASON" if sport_slug == "cfb" else "W0"
    pre_cp = next((c for c in cps if c["code"] == pre_code), None)
    preseason: dict[str, sqlite3.Row] = {}
    if pre_cp is not None:
        preseason = {
            r["canonical_name"]: r
            for r in con.execute(
                "SELECT p.canonical_name, r.rank, r.rating, r.rating_num "
                "FROM rankings r JOIN programs p ON p.program_id = r.program_id "
                "WHERE r.checkpoint_id = ?",
                (pre_cp["checkpoint_id"],),
            ).fetchall()
        }

    # Pregame ranks and ratings share the same weekly boundary.
    ranks_by_code: dict[str, dict[str, int]] = defaultdict(dict)
    ratings_by_code = defaultdict(dict)
    for r in con.execute(
        "SELECT cp.code, p.canonical_name, r.rank, r.rating_num FROM rankings r "
        "JOIN checkpoints cp ON cp.checkpoint_id = r.checkpoint_id "
        "JOIN programs p ON p.program_id = r.program_id "
        "WHERE cp.season_id = ?",
        (season["season_id"],),
    ).fetchall():
        ranks_by_code[r["code"]][r["canonical_name"]] = int(r["rank"])
        ratings_by_code[r["code"]][r["canonical_name"]] = r["rating_num"]

    weeks = {int(c["code"][1:]): c for c in cps if c["code"].startswith("W")}
    pregame_codes = {}
    prior = "PRESEASON"
    for c in cps:
        code = c["code"]
        if code.startswith("W"):
            wk = int(code[1:])
            pregame_codes[wk] = prior if sport_slug == "cfb" else code
            prior = code

    team_routes, _ = _season_team_directory(con, season["season_id"])

    games = con.execute(
        "SELECT * FROM games WHERE season_id = ? ORDER BY week ASC, game_id ASC",
        (season["season_id"],),
    ).fetchall()

    football = sport_slug == "cfb"
    through_week = (
        int(cp_code[1:])
        if cp_code.startswith("W")
        else (max(weeks, default=-1) if cp_code == "LIVE" else -1)
    )
    finals = [g for g in games if g["home_score"] is not None and g["away_score"] is not None]
    completed = [g for g in finals if not football or cp_code == "FINAL" or int(g["week"]) <= through_week]

    # Remaining probabilities for active seasons
    ratings = {name: float(r["rating_num"]) for name, r in standings.items()}
    played_strength = defaultdict(list)
    remaining_strength = defaultdict(list)
    wins_vs_expected = defaultdict(float)
    missing_forecasts = set()

    def _is_rated(school: str, division: str) -> bool:
        return school in standings and not (sport_slug == "cbb" and (division or "").lower() == "non-d1")

    def record_opponents(game, strength):
        home, h_div = game["home_school"], game["home_division"]
        away, a_div = game["away_school"], game["away_division"]
        for team, t_div, opponent, o_div in ((home, h_div, away, a_div), (away, a_div, home, h_div)):
            if _is_rated(team, t_div):
                opponents = strength[team]
                if _is_rated(opponent, o_div):
                    opponents.append(ratings[opponent])

    def pregame_margin(game):
        if game["home_handicap_num"] is not None:
            return -game["home_handicap_num"]
        week = game["week"]
        if football:
            # Wn in football incorporates the outcomes of week n. Even if that
            # edition is absent, its games can still use the last prior edition.
            previous = max((w for w in weeks if w < week), default=None)
            code = "PRESEASON" if previous is None else weeks[previous]["code"]
        else:
            # The retained basketball home courts are season-ending or current.
            # A historical campus game needs its archived pregame handicap.
            if not game["neutral_site"]:
                return None
            code = pregame_codes.get(week)
            start = _start_dt(game["start_utc"])
            cutoff = _start_dt(weeks[week]["cutoff_utc"]) if week in weeks else None
            if start is None or cutoff is None or start <= cutoff:
                return None
        before = ratings_by_code.get(code, {})
        home, away = game["home_school"], game["away_school"]
        if home not in before or away not in before:
            return None
        return before[home] - before[away] + (0 if game["neutral_site"] else season["home_advantage"])

    remaining_probs_all: dict[str, list[float]] = defaultdict(list)
    remaining_probs_league: dict[str, list[float]] = defaultdict(list)
    if cp_code != "FINAL":
        provisional = _provisional_lines(con, season["season_id"]) if football else {}
        seen = {_fixture_key(g, sport_slug) for g in finals}
        for g in games:
            if g["status"] == "cancelled" or g["home_score"] is not None or g["away_score"] is not None:
                continue
            if int(g["week"]) < through_week or (football and int(g["week"]) == through_week):
                continue
            key = _fixture_key(g, sport_slug)
            if key in seen:
                continue
            seen.add(key)
            record_opponents(g, remaining_strength)
            if g["postseason"]:
                continue
            line = _schedule_line(g, provisional)
            if line is None:
                continue
            home_prob = _win_probability(-float(line), sport_slug=sport_slug)
            remaining_probs_all[g["home_school"]].append(home_prob)
            remaining_probs_all[g["away_school"]].append(1.0 - home_prob)
            h_conf = _opponent_conference(standings.get(g["home_school"]), g["home_division"], sport_slug, groups)
            a_conf = _opponent_conference(standings.get(g["away_school"]), g["away_division"], sport_slug, groups)
            if _is_conference_game(g, h_conf, a_conf):
                remaining_probs_league[g["home_school"]].append(home_prob)
                remaining_probs_league[g["away_school"]].append(1.0 - home_prob)

    league_records: dict[str, _Record] = defaultdict(_Record)
    ooc_records: dict[str, dict[str, _Record]] = defaultdict(lambda: defaultdict(_Record))
    ooc_matchups: dict[tuple[str, str], list[sqlite3.Row]] = defaultdict(list)
    played: set[str] = set()
    best: dict[str, tuple[float, sqlite3.Row, bool, int | None]] = {}
    worst: dict[str, tuple[float, sqlite3.Row, bool, int | None]] = {}

    def _confs(g: sqlite3.Row) -> tuple[str, str]:
        return _game_conferences(g, standings, groups, sport_slug)

    def _add_ooc(g: sqlite3.Row, hc: str, ac: str, margin: int | None = None) -> None:
        if hc == ac and hc not in _INDEPENDENTS:
            return
        if not _is_rated(g["home_school"], g["home_division"]) and not _is_rated(g["away_school"], g["away_division"]):
            return
        ooc_matchups[_conference_pair(hc, ac)].append(g)
        for school, division, conf, opp, sign in (
            (g["home_school"], g["home_division"], hc, ac, 1),
            (g["away_school"], g["away_division"], ac, hc, -1),
        ):
            if _is_rated(school, division):
                rec = ooc_records[conf][opp]
                if margin is not None:
                    rec.add_game(sign * margin)

    # A final can arrive after the latest football rankings checkpoint.
    for g in finals:
        record_opponents(g, played_strength)
        margin = pregame_margin(g)
        if margin is None:
            missing_forecasts.update((g["home_school"], g["away_school"]))
        else:
            hm = g["home_score"] - g["away_score"]
            home_result = 1 if hm > 0 else 0 if hm < 0 else 0.5
            difference = home_result - _win_probability(margin, sport_slug=sport_slug)
            wins_vs_expected[g["home_school"]] += difference
            wins_vs_expected[g["away_school"]] -= difference

    for g in completed:
        hc, ac = _confs(g)
        is_league = _is_conference_game(g, hc, ac)
        hm = int(g["home_score"]) - int(g["away_score"])
        if not is_league:
            _add_ooc(g, hc, ac, hm)
        for school, division, is_home in (
            (g["home_school"], g["home_division"], True),
            (g["away_school"], g["away_division"], False),
        ):
            if not _is_rated(school, division):
                continue
            played.add(school)
            m = hm if is_home else -hm
            if is_league:
                league_records[school].add_game(m)
            delta = g["home_cors_delta"] if is_home else g["away_cors_delta"]
            if delta is not None and m != 0:
                extremes = best if m > 0 else worst
                old = extremes.get(school)
                if old is None or (float(delta) - old[0]) * (1 if m > 0 else -1) > 0:
                    opp = g["away_school"] if is_home else g["home_school"]
                    opp_rank = ranks_by_code.get(pregame_codes.get(g["week"]), {}).get(opp)
                    extremes[school] = (float(delta), g, is_home, opp_rank)

    # Add upcoming OOC games to matchup logs
    if cp_code != "FINAL":
        played_keys = {_fixture_key(g, sport_slug) for g in completed}
        scheduled_ooc: dict[tuple, sqlite3.Row] = {}
        for g in games:
            if g["status"] == "cancelled" or g["home_score"] is not None or g["away_score"] is not None:
                continue
            if g["home_school"] == "TBD" or g["away_school"] == "TBD":
                continue
            if football and int(g["week"]) <= through_week:
                continue
            fkey = _fixture_key(g, sport_slug)
            if fkey in played_keys:
                continue
            prev = scheduled_ooc.get(fkey)
            if prev is None or (g["start_utc"] and not prev["start_utc"]):
                scheduled_ooc[fkey] = g
        for g in scheduled_ooc.values():
            _add_ooc(g, *_confs(g))

    # Build summaries & conference rankings
    averages = {name: mean(Decimal(r["rating"]) for r in members) for name, members in groups.items()}
    ranked_names = sorted(
        (name for name, members in groups.items() if name not in _INDEPENDENTS and len(members) > 1),
        key=lambda name: (-averages[name], name),
    )
    ranks = {name: i for i, name in enumerate(ranked_names, 1)}

    summaries: dict[str, dict] = {}
    for name, members in groups.items():
        recs = [_Record.from_text(r["record_text"]) for r in members]
        covered = any(r["canonical_name"] in played for r in members)
        rats = [Decimal(r["rating"]) for r in members]
        prior_rats = [Decimal(preseason[r["canonical_name"]]["rating"]) for r in members if r["canonical_name"] in preseason]
        summaries[name] = {
            "rank": ranks.get(name),
            "ranked_count": len(ranked_names),
            "team_count": len(members),
            "mean_cors": averages[name],
            "median_cors": median(rats),
            "cors_spread": max(rats) - min(rats),
            "top_25": sum(int(r["rank"]) <= 25 for r in members),
            "overall": sum(recs, _Record()) if all(x is not None for x in recs) else None,
            "ooc": sum(ooc_records[name].values(), _Record()) if covered else None,
            "preseason_mean": mean(prior_rats) if prior_rats else None,
            "covered": covered,
        }

    return {
        "season": season,
        "checkpoint": cp_code,
        "standings": standings,
        "groups": groups,
        "preseason": preseason,
        "team_routes": team_routes,
        "league_records": league_records,
        "ooc_records": ooc_records,
        "matchup_log": _build_matchup_log(games, standings, groups, sport_slug),
        "ooc_matchups": ooc_matchups,
        "best": best,
        "worst": worst,
        "remaining_all": remaining_probs_all,
        "remaining_league": remaining_probs_league,
        "played_sos": {name: sum(values) / len(values) for name, values in played_strength.items() if values},
        "remaining_sos": {name: sum(values) / len(values) if values else None for name, values in remaining_strength.items()},
        "wins_vs_expected": {k: v for k, v in wins_vs_expected.items() if k not in missing_forecasts},
        "summaries": summaries,
        "ranked_count": len(ranked_names),
    }


def _sortable_table(label: str, headers: tuple[str, ...] | list[str], rows: list[str], *, footer: str = "") -> str:
    heads = "".join(f'<th scope="col">{escape(h)}</th>' for h in headers)
    return (
        f'<div class="table-scroll" role="region" aria-label="{escape(label)}" tabindex="0">'
        f'<table data-sortable aria-label="{escape(label)}"><thead><tr>{heads}</tr></thead>'
        f'<tbody>{"".join(rows)}</tbody>{footer}</table></div>'
    )


def _preseason_display(summary: dict) -> str:
    pm = summary["preseason_mean"]
    if pm is None:
        return _DASH
    return f"{pm:.2f} ({summary['mean_cors'] - pm:+.2f})"


def _record_cell(rec: _Record | None) -> str:
    return f'<td data-sort-value="{rec or _DASH}">{_record_with_pct(rec)}</td>'


def _strength_table(sport_slug: str, year: int, summaries: dict[str, dict]) -> str:
    ordered = sorted(summaries.items(), key=lambda item: (item[1]["rank"] or float("inf"), item[0]))
    rows = []
    for name, s in ordered:
        rank = f"#{s['rank']}" if s["rank"] else _DASH
        prior = s["preseason_mean"] if s["preseason_mean"] is not None else _DASH
        slug = conference_slug(name)
        rows.append(
            f'<tr><td class="num">{rank}</td>'
            f'<th scope="row"><a href="/{sport_slug}/conferences/{slug}/{year}">{escape(name)}</a></th>'
            f'<td class="num">{s["team_count"]}</td>'
            f'<td class="num">{s["mean_cors"]:.2f}</td>'
            f'<td class="num">{s["median_cors"]:.2f}</td>'
            f'<td class="num">{s["top_25"]}</td>'
            f'<td class="num">{s["cors_spread"]:.2f}</td>'
            f'{_record_cell(s["ooc"])}{_record_cell(s["overall"])}'
            f'<td class="num" data-sort-value="{prior}">{_preseason_display(s)}</td></tr>'
        )
    return _sortable_table(
        "Conference strength",
        (
            "Rank", "Conference", "Teams", "Mean CORS", "Median CORS", "Top 25",
            "CORS spread (high–low)", "OOC record", "Overall record", "Preseason Mean CORS",
        ),
        rows,
    )


def _net_section(con: sqlite3.Connection, sport_slug: str, year: int, ctx: dict) -> str:
    """Estimated NET by conference, kept apart from the CORS strength table."""
    season_id = ctx["season"]["season_id"]
    if sport_slug != "cbb" or not has_cbb_net(con, season_id):
        return ""
    net = {r["program_id"]: r for r in con.execute("SELECT * FROM cbb_net_rankings WHERE season_id=?", (season_id,))}
    show_wab = has_cbb_net_wab(con, season_id)
    conferences = []
    for name, members in ctx["groups"].items():
        teams = [net[r["program_id"]] for r in members if r["program_id"] in net]
        if teams:
            conferences.append((mean(t["rank"] for t in teams), name, teams))
    rows = []
    for average, name, teams in sorted(conferences, key=lambda c: c[:2]):
        ranks = [t["rank"] for t in teams]
        quad_one = _Record(sum(t["q1_w"] for t in teams), sum(t["q1_l"] for t in teams))
        row = (f'<tr><th scope="row"><a href="/cbb/conferences/{conference_slug(name)}/{year}">{escape(name)}</a></th>'
               f'<td class="num">{len(teams)}</td><td class="num">{average:.1f}</td><td class="num">{median(ranks):.1f}</td>'
               f'<td class="num">{sum(r <= 50 for r in ranks)}</td><td class="num">{sum(r <= 100 for r in ranks)}</td>'
               f'{_record_cell(quad_one)}')
        if show_wab:
            wab = [t["wab"] for t in teams if t["wab"] is not None]
            row += f'<td class="num">{format_wab(mean(wab)) if wab else _DASH}</td>'
        rows.append(row + "</tr>")
    if not rows:
        return ""
    through = con.execute("SELECT as_of_date FROM cbb_net_snapshots WHERE season_id=?", (season_id,)).fetchone()[0]
    headers = ["Conference", "Teams", "Avg. NET", "Median NET", "Top 50", "Top 100", "Q1 record"]
    if show_wab:
        headers.append("Avg. Est. WAB")
    return (
        f'<section aria-labelledby="net-conferences"><h2 id="net-conferences"><a href="{net_href(con, year)}">'
        f'Estimated NET</a> by conference</h2><p class="edition">Results through {escape(through)} · '
        f'Independent of CORS</p>{_sortable_table("Estimated NET by conference", headers, rows)}</section>'
    )


def _game_cell(selection: tuple[float, sqlite3.Row, bool, int | None] | None, team_routes: dict[str, str]) -> str:
    if selection is None:
        return f"<td>{_DASH}</td>"
    delta, g, is_home, opp_rank = selection
    opp = g["away_school"] if is_home else g["home_school"]
    ws, ls = (int(g["home_score"]), int(g["away_score"])) if is_home else (int(g["away_score"]), int(g["home_score"]))
    label = escape(opp)
    if opp in team_routes:
        label = f'<a href="{escape(team_routes[opp])}">{label}</a>'
    if opp_rank is not None:
        label = f"#{opp_rank} {label}"
    site = "vs (N)" if g["neutral_site"] else ("vs" if is_home else "@")
    res = "W" if ws > ls else "L"
    return f'<td data-sort-value="{delta}">{res} {ws}–{ls} {site} {label} ({delta:+.2f})</td>'


def _conf_layout(
    con: sqlite3.Connection,
    sport_slug: str,
    title: str,
    body: str,
    *,
    related_nav: list[tuple[str, str]] | None = None,
    sortable: bool = True,
    canonical_path: str,
    description: str,
    crumbs: tuple[tuple[str, str], ...] = (),
) -> str:
    return _layout(
        con,
        f"{title} | SportsRank",
        f"<h1>{escape(title)}</h1>{body}",
        active="conferences",
        related_nav=related_nav,
        sport_slug=sport_slug,
        sortable=sortable,
        canonical_path=canonical_path,
        description=description,
        breadcrumbs=sport_crumbs(sport_slug, (f"/{sport_slug}/conferences", "Conferences"), *crumbs),
    )


def _leader_phrase(summaries: dict[str, dict]) -> str:
    """The top-ranked conference by mean CORS, or nothing when none qualify."""
    ranked = sorted((s["rank"], name, s["mean_cors"]) for name, s in summaries.items() if s["rank"])
    if not ranked:
        return ""
    _, name, mean_cors = ranked[0]
    return f" {name} leads with a mean CORS of {mean_cors:.2f}."


def render_conference_index(con: sqlite3.Connection, sport_slug: str) -> str | None:
    sport = con.execute("SELECT * FROM sports WHERE slug = ?", (sport_slug,)).fetchone()
    if sport is None:
        return None
    # Find all conferences that appear in latest checkpoint of any ranked season
    rows = con.execute(
        """
        SELECT DISTINCT r.conference, sn.year
        FROM rankings r
        JOIN checkpoints cp ON cp.checkpoint_id = r.checkpoint_id
        JOIN seasons sn ON sn.season_id = cp.season_id
        WHERE sn.sport_id = ? AND sn.is_ranked = 1
          AND cp.code = sn.latest_checkpoint
          AND r.conference != '' AND r.conference != '—'
        ORDER BY r.conference ASC, sn.year DESC
        """,
        (sport["sport_id"],),
    ).fetchall()
    if not rows:
        return None
    confs = sorted({r["conference"] for r in rows})
    latest_year = max(int(r["year"]) for r in rows)

    ctx = _load_season_conference_context(con, sport_slug, latest_year)
    strength_html = ""
    nav_links: list[tuple[str, str]] = [(f"/{sport_slug}/history/conference-honors", _CONFERENCE_HONORS)]
    if ctx is not None:
        nav_links.insert(0, (f"/{sport_slug}/conferences/{latest_year}", f"{_year_label(sport_slug, latest_year)} comparison"))
        strength_html = (
            f'<h2>{escape(_year_label(sport_slug, latest_year))} conference strength</h2>'
            + _strength_table(sport_slug, latest_year, ctx["summaries"])
            + _net_section(con, sport_slug, latest_year, ctx)
        )

    items = "".join(
        f'<li><a href="/{sport_slug}/conferences/{conference_slug(name)}">{escape(name)}</a></li>'
        for name in confs
    )
    body = strength_html + f'<h2>All conferences</h2><ul class="program-list">{items}</ul>'
    sport_word = "football" if sport_slug == "cfb" else "basketball"
    sport_name = "college football" if sport_slug == "cfb" else "men’s college basketball"
    description = f"Histories of {plural(len(confs), sport_name + ' conference')} by season."
    if ctx is not None:
        description += f" {_year_label(sport_slug, latest_year)} strength:" + (_leader_phrase(ctx["summaries"]) or " no ranked conferences.")
    return _conf_layout(con, sport_slug, f"College {sport_word} conferences", body, related_nav=nav_links,
                        canonical_path=f"/{sport_slug}/conferences", description=description)


def render_conference_comparison(con: sqlite3.Connection, sport_slug: str, year: int) -> tuple[str | None, bool]:
    ctx = _load_season_conference_context(con, sport_slug, year)
    if ctx is None:
        return None, False
    label = _year_label(sport_slug, year)
    has_ranks = ctx["ranked_count"] > 0
    note = (
        "A conference needs at least two ranked teams to qualify. "
        "Rank follows mean CORS, with equal means ordered by conference name. Independents are unranked."
    )
    if not has_ranks:
        note = "No conferences qualify for a rank this season. " + note
    body = (
        f'<p class="edition">{escape(_edition_label(ctx["checkpoint"]))}</p>'
        f'<p class="conference-note">{note}</p>'
        + _strength_table(sport_slug, year, ctx["summaries"])
        + _net_section(con, sport_slug, year, ctx)
    )
    related = [
        (f"/{sport_slug}/conferences", "Conferences"),
        (_season_url(sport_slug, year), f"{label} national rankings"),
    ]
    return (
        _conf_layout(
            con, sport_slug, f"{label} conference comparison", body, related_nav=related,
            canonical_path=f"/{sport_slug}/conferences/{year}",
            description=(f"{label} conferences ranked by mean CORS, with median, top-25 teams and out-of-conference records "
                         f"({_edition_label(ctx['checkpoint'])}).{_leader_phrase(ctx['summaries'])}"),
            crumbs=((f"/{sport_slug}/conferences/{year}", label),),
        ),
        bool(ctx["season"]["is_final"]),
    )


def render_conference_history(con: sqlite3.Connection, sport_slug: str, conf_slug: str) -> str | None:
    sport = con.execute("SELECT * FROM sports WHERE slug = ?", (sport_slug,)).fetchone()
    if sport is None:
        return None
    rows = con.execute(
        """
        SELECT DISTINCT r.conference, sn.year
        FROM rankings r
        JOIN checkpoints cp ON cp.checkpoint_id = r.checkpoint_id
        JOIN seasons sn ON sn.season_id = cp.season_id
        WHERE sn.sport_id = ? AND sn.is_ranked = 1
          AND cp.code = sn.latest_checkpoint
          AND r.conference != '' AND r.conference != '—'
        ORDER BY sn.year DESC
        """,
        (sport["sport_id"],),
    ).fetchall()
    matched_name = None
    years: list[int] = []
    for r in rows:
        if conference_slug(r["conference"]) == conf_slug:
            matched_name = r["conference"]
            years.append(int(r["year"]))
    if not matched_name or not years:
        return None

    decades: dict[int, list[str]] = defaultdict(list)
    for yr in sorted(set(years), reverse=True):
        decades[yr // 10 * 10].append(
            f'<a href="/{sport_slug}/conferences/{conf_slug}/{yr}">{escape(_year_label(sport_slug, yr))}</a>'
        )
    links = "".join(
        f'<div><h3>{decade}s</h3><p>{" ".join(entries)}</p></div>'
        for decade, entries in decades.items()
    )
    body = f'<h2>Seasons</h2><div class="year-archive">{links}</div>'
    seasons = sorted(set(years))
    return _conf_layout(
        con,
        sport_slug,
        matched_name,
        body,
        related_nav=[(f"/{sport_slug}/conferences", "Conferences")],
        sortable=False,
        canonical_path=f"/{sport_slug}/conferences/{conf_slug}",
        description=(f"{matched_name} {'football' if sport_slug == 'cfb' else 'men’s basketball'} standings, CORS ratings "
                     f"and records for {plural(len(seasons), 'season')}, {_year_label(sport_slug, seasons[0])}"
                     + (f" to {_year_label(sport_slug, seasons[-1])}." if len(seasons) > 1 else ".")),
        crumbs=((f"/{sport_slug}/conferences/{conf_slug}", matched_name),),
    )


def render_conference_season(
    con: sqlite3.Connection, sport_slug: str, conf_slug: str, year: int
) -> tuple[str | None, bool]:
    ctx = _load_season_conference_context(con, sport_slug, year)
    if ctx is None:
        return None, False

    matched_name = next((name for name in ctx["groups"] if conference_slug(name) == conf_slug), None)
    if matched_name is None:
        return None, False

    members = ctx["groups"][matched_name]
    summary = ctx["summaries"][matched_name]
    checkpoint = ctx["checkpoint"]
    active = checkpoint != "FINAL"
    independent = matched_name in _INDEPENDENTS
    covered = summary["covered"]
    label = _year_label(sport_slug, year)
    comparison = f"/{sport_slug}/conferences/{year}"

    # Summary <dl>
    if summary["rank"] is None:
        rank_html = _DASH
    else:
        rtxt = f"#{summary['rank']} of {summary['ranked_count']}"
        rank_html = (
            f'<a href="{comparison}" aria-label="{rtxt} in the {escape(label)} conference comparison">{rtxt}</a>'
        )
    metrics = [
        ("Conference rank", rank_html),
        ("Mean CORS", f"{summary['mean_cors']:.2f}"),
        ("Median CORS", f"{summary['median_cors']:.2f}"),
        ("Top-25 teams", str(summary["top_25"])),
        ("CORS spread (high–low)", f"{summary['cors_spread']:.2f}"),
        ("Combined overall", _record_with_pct(summary["overall"])),
        ("Combined OOC", _record_with_pct(summary["ooc"])),
        ("Preseason Mean CORS", _preseason_display(summary)),
    ]
    summary_html = (
        '<h2>Conference summary</h2><dl class="metrics conference-summary">'
        + "".join(f"<div><dt>{escape(k)}</dt><dd>{v}</dd></div>" for k, v in metrics)
        + "</dl>"
    )

    # Standings table (prefer authoritative conference_meta for finalized seasons, e.g. CBB conference tournaments excluded)
    use_meta = bool(ctx["season"]["is_final"])
    meta_rows = (
        {
            int(r["program_id"]): r
            for r in con.execute(
                "SELECT * FROM conference_meta WHERE sport_id = ? AND year = ? AND conf_slug = ?",
                (ctx["season"]["sport_id"], year, conf_slug),
            ).fetchall()
        }
        if use_meta
        else {}
    )
    ooc_meta_rows = (
        con.execute(
            "SELECT * FROM conference_ooc_meta WHERE sport_id = ? AND year = ? AND conf_slug = ? "
            "ORDER BY opponent_conf ASC",
            (ctx["season"]["sport_id"], year, conf_slug),
        ).fetchall()
        if use_meta
        else []
    )

    def _order(member: sqlite3.Row):
        mrow = meta_rows.get(int(member["program_id"]))
        if mrow is not None and mrow["conf_record"] and mrow["conf_record"] != _DASH:
            rec = _Record.from_text(mrow["conf_record"]) or _Record()
        else:
            rec = ctx["league_records"][member["canonical_name"]]
        pct = rec.win_pct if rec.win_pct is not None else -1.0
        return (-pct, -rec.wins, rec.losses, -Decimal(member["rating"]), int(member["rank"]))

    headers = [
        "National rank", "Team", "Overall", "Conf", "CORS rating", "Pre",
        "Best win (Δ CORS)", "Worst loss (Δ CORS)",
    ]
    if active:
        headers += ["Proj conf", "Proj overall"]
    new_metrics = [("Played SOS", "played_sos")]
    if active and any(m["canonical_name"] in ctx["remaining_sos"] for m in members):
        new_metrics.append(("Remaining SOS", "remaining_sos"))
    new_metrics.append(("Wins vs. Expected", "wins_vs_expected"))
    headers.extend(label for label, key in new_metrics)

    ordered_members = sorted(members, key=_order if (not independent and (covered or bool(meta_rows))) else (lambda m: int(m["rank"])))
    st_rows = []
    for m in ordered_members:
        school = m["canonical_name"]
        mrow = meta_rows.get(int(m["program_id"]))
        if mrow is not None:
            conf_str = mrow["conf_record"] or _DASH
            bw_td = (
                f'<td data-sort-value="{mrow["best_win_delta"]}">{mrow["best_win_html"]}</td>'
                if mrow["best_win_delta"] is not None
                else f"<td>{mrow['best_win_html'] or _DASH}</td>"
            )
            wl_td = (
                f'<td data-sort-value="{mrow["worst_loss_delta"]}">{mrow["worst_loss_html"]}</td>'
                if mrow["worst_loss_delta"] is not None
                else f"<td>{mrow['worst_loss_html'] or _DASH}</td>"
            )
        else:
            conf_rec = ctx["league_records"][school] if (not independent and covered) else None
            conf_str = str(conf_rec) if conf_rec is not None else _DASH
            bw_td = _game_cell(ctx["best"].get(school), ctx["team_routes"])
            wl_td = _game_cell(ctx["worst"].get(school), ctx["team_routes"])
        prior = ctx["preseason"].get(school)
        pre_rank = int(prior["rank"]) if prior is not None else _DASH
        movement = (int(prior["rank"]) - int(m["rank"])) if prior is not None else 0
        pre_s = f"{pre_rank} ({movement:+d})" if movement else str(pre_rank)
        team_href = ctx["team_routes"].get(school, f"/{sport_slug}/teams/{m['slug']}/{year}")
        row = (
            f'<td class="num">{m["rank"]}</td>'
            f'<th scope="row"><a href="{escape(team_href)}">{escape(school)}</a></th>'
            f'<td>{escape(m["record_text"])}</td>'
            f'<td>{escape(conf_str)}</td>'
            f'<td class="num">{float(m["rating_num"]):.2f}</td>'
            f'<td class="num" data-sort-value="{pre_rank}">{pre_s}</td>'
            + bw_td
            + wl_td
        )
        if active:
            if mrow is not None and (mrow["proj_conf"] or mrow["proj_overall"]):
                proj_conf = mrow["proj_conf"] or _DASH
                proj_overall = mrow["proj_overall"] or _DASH
            else:
                proj_conf = _project(
                    ctx["league_records"][school] if not independent else None,
                    ctx["remaining_league"][school],
                )
                proj_overall = _project(_Record.from_text(m["record_text"]), ctx["remaining_all"][school])
            row += f'<td class="num">{escape(proj_conf)}</td><td class="num">{escape(proj_overall)}</td>'
        for _, key in new_metrics:
            value = ctx[key].get(school)
            display = f"{value:+.2f}" if value is not None else _DASH
            row += f'<td class="num">{display}</td>'
        st_rows.append(f"<tr>{row}</tr>")
    standings_html = _sortable_table("Conference standings", headers, st_rows)

    notes = ""
    if covered:
        classification = (
            " Football seasons without game phase labels use the archived week or date."
            if sport_slug == "cfb"
            else " Historical game logs can include unmarked conference tournament games."
        )
        notes = (
            '<p class="conference-note">Conf counts regular-season games against league members. '
            "Opponent ranks are from before the game. Best wins and worst losses show the individual "
            "game’s impact on the team’s CORS rating at the first update after the game."
            f"{classification}</p>"
        )
        if ctx["season"]["conference_note"]:
            notes += f'<p class="conference-note">{escape(ctx["season"]["conference_note"])}</p>'
    notes += (
        '<p class="conference-note">SOS averages the closing or latest CORS of rated opponents, once per game. '
        'Wins vs. Expected subtracts the sum of pregame win probabilities from actual wins, with half a win '
        'for a tie. A dash indicates incomplete pregame coverage or no qualifying games.</p>'
    )
    if active:
        scope = " within Division I" if sport_slug == "cbb" else ""
        notes += f'<p class="conference-note">Projections use the available regular-season schedule{scope}.</p>'
        if year == ctx["season"]["current_season"] and not independent:
            standings_html = (
                f'<p><a href="/{sport_slug}/simulator?conf={conf_slug}">Simulate the {escape(matched_name)} race</a></p>'
                + standings_html
            )

    # OOC table (prefer authoritative conference_ooc_meta for finalized seasons when present)
    ooc_buckets = ctx["ooc_records"][matched_name]
    ooc_html = ""
    if ooc_meta_rows:
        ooc_rows = []
        tot_rec = _Record()
        for om in ooc_meta_rows:
            opp = om["opponent_conf"]
            opp_lbl = escape(opp)
            if opp in ctx["groups"]:
                opp_lbl = f'<a href="/{sport_slug}/conferences/{conference_slug(opp)}/{year}">{opp_lbl}</a>'
            mslug = om["matchup_slug"]
            if mslug:
                m_href = f"/{sport_slug}/conferences/matchups/{year}/{mslug}"
                desc = escape(f"{om['record_text']} against {opp} · game log")
                rec_link = f'<a href="{escape(m_href)}" aria-label="{desc}">{escape(om["record_text"])}</a>'
            else:
                rec_link = escape(om["record_text"])
            ooc_rows.append(
                f'<tr><th scope="row">{opp_lbl}</th><td>{rec_link}</td>'
                f'<td class="num">{escape(om["win_pct"])}</td>'
                f'<td class="num">{escape(om["avg_margin"])}</td></tr>'
            )
            parsed_r = _Record.from_text(om["record_text"])
            if parsed_r:
                tot_rec = tot_rec + parsed_r
        footer = ""
        if summary["ooc"] is not None:
            margin_s = f"{summary['ooc'].margin / summary['ooc'].games:+.1f}" if summary["ooc"].games else _DASH
            footer = (
                f'<tfoot><tr><th scope="row">Total OOC</th><td>{summary["ooc"]}</td>'
                f'<td class="num">{_percentage(summary["ooc"])}</td><td class="num">{margin_s}</td></tr></tfoot>'
            )
        elif tot_rec.games:
            footer = (
                f'<tfoot><tr><th scope="row">Total OOC</th><td>{tot_rec}</td>'
                f'<td class="num">{_percentage(tot_rec)}</td><td class="num">{_DASH}</td></tr></tfoot>'
            )
        ooc_html = (
            "<h2>Out-of-conference record</h2>"
            + _sortable_table(
                "Out-of-conference record",
                ("Opponent conference", "Record", "Win %", "Avg margin"),
                ooc_rows,
                footer=footer,
            )
        )
    elif covered or ooc_buckets:
        def _ooc_cells(rec: _Record, lbl: str) -> str:
            margin = f"{rec.margin / rec.games:+.1f}" if rec.games else _DASH
            return f'<td>{lbl}</td><td class="num">{_percentage(rec)}</td><td class="num">{margin}</td>'

        ooc_rows = []
        for opp, rec in sorted(ooc_buckets.items()):
            opp_lbl = escape(opp)
            if opp in ctx["groups"]:
                opp_lbl = f'<a href="/{sport_slug}/conferences/{conference_slug(opp)}/{year}">{opp_lbl}</a>'
            left, right = _conference_pair(matched_name, opp)
            m_href = f"/{sport_slug}/conferences/matchups/{year}/{conference_slug(left)}--{conference_slug(right)}"
            desc = escape(f"{rec} against {opp} · game log")
            rec_link = f'<a href="{escape(m_href)}" aria-label="{desc}">{rec}</a>'
            ooc_rows.append(f'<tr><th scope="row">{opp_lbl}</th>{_ooc_cells(rec, rec_link)}</tr>')
        footer = ""
        ooc_note = ""
        if summary["ooc"] is not None:
            footer = f'<tfoot><tr><th scope="row">Total OOC</th>{_ooc_cells(summary["ooc"], str(summary["ooc"]))}</tr></tfoot>'
        else:
            ooc_note = '<p class="conference-note">No completed games are available for this conference in this edition.</p>'
        ooc_html = (
            "<h2>Out-of-conference record</h2>"
            + ooc_note
            + _sortable_table(
                "Out-of-conference record",
                ("Opponent conference", "Record", "Win %", "Avg margin"),
                ooc_rows,
                footer=footer,
            )
        )

    related = [
        (f"/{sport_slug}/conferences/{conf_slug}", f"{matched_name} history"),
        (_season_url(sport_slug, year), f"{label} national rankings"),
    ]
    if summary["rank"] is None:
        related.append((comparison, "Conference comparison"))
    body = f'<p class="edition">{escape(_edition_label(checkpoint))}</p>{summary_html}{standings_html}{notes}{ooc_html}'
    return (
        _conf_layout(
            con, sport_slug, f"{label} {matched_name}", body, related_nav=related,
            canonical_path=f"/{sport_slug}/conferences/{conf_slug}/{year}",
            description=_conference_season_description(label, matched_name, summary, checkpoint),
            crumbs=((f"/{sport_slug}/conferences/{conf_slug}", matched_name),
                    (f"/{sport_slug}/conferences/{conf_slug}/{year}", label)),
        ),
        bool(ctx["season"]["is_final"]),
    )


def render_conference_matchups(
    con: sqlite3.Connection, sport_slug: str, year: int, pair_slug: str
) -> tuple[str | None, bool]:
    if "--" not in pair_slug:
        return None, False
    left_slug, right_slug = pair_slug.split("--", 1)
    ctx = _load_matchup_context(con, sport_slug, year)
    if ctx is None:
        return None, False
    season, groups = ctx["season"], ctx["groups"]

    slug_to_conf: dict[str, str] = {conference_slug(name): name for name in groups}
    if sport_slug == "cbb":
        slug_to_conf.setdefault("non-d-i", "Non-D-I")
    else:
        slug_to_conf.setdefault("fcs", "FCS")
        slug_to_conf.setdefault("other", "Other")
    slug_to_conf.setdefault("independents", "Independents")

    left = slug_to_conf.get(left_slug)
    right = slug_to_conf.get(right_slug)
    if left is None or right is None or _conference_pair(left, right) != (left, right):
        return None, False
    if left not in groups and right not in groups:
        return None, False

    matched_games = ctx["matchup_log"].get((left, right))
    if not matched_games:
        return None, False
    team_routes = ctx["team_routes"]
    related = [
        (f"/{sport_slug}/conferences/{conference_slug(name)}/{year}", f"{name} standings")
        for name in dict.fromkeys((left, right))
        if name in groups
    ]
    if not related:
        return None, False

    def _chronology(g: sqlite3.Row):
        dt = _start_dt(g["start_utc"])
        if sport_slug == "cfb":
            return (int(g["week"]), dt is None, dt or datetime.max.replace(tzinfo=timezone.utc))
        return (dt is None, dt or datetime.max.replace(tzinfo=timezone.utc), int(g["week"]))

    rows = []
    for g in sorted(matched_games, key=_chronology):
        dt = _start_dt(g["start_utc"])
        wk_lbl = f"Week {g['week']}"
        when = wk_lbl
        if dt is not None:
            day = dt.astimezone(_EASTERN).date()
            lbl = g["tipoff_label"] if (sport_slug == "cbb" and g["tipoff_label"]) else f"{day:%b %d, %Y}"
            when = f'<time datetime="{day.isoformat()}">{escape(lbl)}</time>'
            if sport_slug == "cfb":
                when += f" · {wk_lbl}"

        def _team_cell(school: str) -> str:
            href = team_routes.get(school)
            return f'<a href="{escape(href)}">{escape(school)}</a>' if href else escape(school)

        site = "Neutral" if g["neutral_site"] else "Home"
        score = _game_score(g, missing="Scheduled")
        rows.append(
            f"<tr><td>{when}</td><td>{_team_cell(g['away_school'])}</td>"
            f"<td>{_team_cell(g['home_school'])}</td><td>{site}</td><td>{score}</td></tr>"
        )

    coverage = f'<p class="edition">{escape(_edition_label(ctx["checkpoint"]))}</p>'
    if left == right:
        coverage += "<p>Each completed game appears once and counts toward both teams’ records.</p>"
    table = (
        '<div class="table-scroll" role="region" aria-label="Out-of-conference games" tabindex="0">'
        '<table><thead><tr><th scope="col">Date / week</th><th scope="col">Away team</th>'
        '<th scope="col">Home team</th><th scope="col">Site</th><th scope="col">Score (away–home)</th>'
        f'</tr></thead><tbody>{"".join(rows)}</tbody></table></div>'
    )
    title = f"{_year_label(sport_slug, year)} {left} vs. {right}"
    return (
        _conf_layout(
            con, sport_slug, title, coverage + table, related_nav=related, sortable=False,
            canonical_path=f"/{sport_slug}/conferences/matchups/{year}/{pair_slug}",
            description=(f"Every {_year_label(sport_slug, year)} game between {left} and {right} teams: "
                         f"{plural(len(matched_games), 'game')} with dates, sites and scores."
                         if left != right else
                         f"Every {_year_label(sport_slug, year)} game between two {left} teams: "
                         f"{plural(len(matched_games), 'game')} with dates, sites and scores."),
            crumbs=((f"/{sport_slug}/conferences/{year}", _year_label(sport_slug, year)),
                    (f"/{sport_slug}/conferences/matchups/{year}/{pair_slug}", f"{left} vs. {right}")),
        ),
        bool(season["is_final"]),
    )


def render_conference_honors(con: sqlite3.Connection, sport_slug: str) -> str | None:
    sport = con.execute("SELECT * FROM sports WHERE slug = ?", (sport_slug,)).fetchone()
    if sport is None:
        return None
    # Query all FINAL rankings with conference across all completed seasons in one SQL query!
    rows = con.execute(
        """
        SELECT sn.year, r.conference, r.rating, r.record_text
        FROM rankings r
        JOIN checkpoints cp ON cp.checkpoint_id = r.checkpoint_id AND cp.code = 'FINAL'
        JOIN seasons sn ON sn.season_id = cp.season_id
        WHERE sn.sport_id = ? AND sn.is_ranked = 1
          AND r.conference != '' AND r.conference != '—'
        ORDER BY sn.year ASC
        """,
        (sport["sport_id"],),
    ).fetchall()
    if not rows:
        return None

    by_year_conf: dict[int, dict[str, list[tuple[Decimal, _Record | None]]]] = defaultdict(lambda: defaultdict(list))
    for r in rows:
        conf = r["conference"]
        if conf in _INDEPENDENTS:
            continue
        by_year_conf[int(r["year"])][conf].append((Decimal(r["rating"]), _Record.from_text(r["record_text"])))

    tr_list = []
    for year in sorted(by_year_conf, reverse=(sport_slug == "cbb")):
        ranked = []
        for conf, items in by_year_conf[year].items():
            if len(items) < 2:
                continue
            avg = mean(rat for rat, _ in items)
            recs = [rec for _, rec in items]
            overall = sum(recs, _Record()) if all(x is not None for x in recs) else None
            ranked.append((conf, avg, overall))
        if not ranked:
            continue
        ranked.sort(key=lambda x: (-x[1], x[0]))
        best_name, best_avg, best_rec = ranked[0]
        worst_name, worst_avg, worst_rec = ranked[-1]
        label = _year_label(sport_slug, year)
        comp = f"/{sport_slug}/conferences/{year}"
        tr_list.append(
            f'<tr><th scope="row"><a href="{_season_url(sport_slug, year)}">{escape(label)}</a></th>'
            f'<td><a href="/{sport_slug}/conferences/{conference_slug(best_name)}/{year}">{escape(best_name)}</a></td>'
            f'<td><a href="/{sport_slug}/conferences/{conference_slug(worst_name)}/{year}">{escape(worst_name)}</a></td>'
            f'<td class="num">{best_avg:.2f}</td><td class="num">{worst_avg:.2f}</td>'
            f'{_record_cell(best_rec)}{_record_cell(worst_rec)}'
            f'<td class="num"><a href="{comp}" aria-label="Compare all {len(ranked)} ranked conferences in {escape(label)}">{len(ranked)}</a></td></tr>'
        )

    if tr_list:
        body = (
            "<p>First and last among ranked conferences by final mean CORS. Records combine the member teams’ results.</p>"
            + _sortable_table(
                _CONFERENCE_HONORS,
                (
                    "Season", "Best conference", "Worst conference", "Best mean CORS",
                    "Worst mean CORS", "Best overall record", "Worst overall record", "Ranked conferences",
                ),
                tr_list,
            )
        )
    else:
        body = "<p>No completed seasons have ranked conferences.</p>"

    related = [
        (f"/{sport_slug}/conferences", "Conferences"),
        (f"/{sport_slug}/history/champions", "CORS national champions"),
        (f"/{sport_slug}/history/last-place", "Last-place CORS teams"),
    ]
    sport_name = "college football" if sport_slug == "cfb" else "men’s college basketball"
    return _conf_layout(
        con, sport_slug, _CONFERENCE_HONORS, body, related_nav=related,
        canonical_path=f"/{sport_slug}/history/conference-honors",
        description=(f"The best and worst {sport_name} conference in each of {plural(len(tr_list), 'season')} by final mean CORS, "
                     "with the member teams’ combined records."
                     if tr_list else f"The best and worst {sport_name} conference in each season by final mean CORS."),
        crumbs=((f"/{sport_slug}/history/conference-honors", _CONFERENCE_HONORS),),
    )
