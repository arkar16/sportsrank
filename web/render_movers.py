"""Multi-window stock report at /{sport}/movers (week, month, and season windows)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from html import escape
import re
import sqlite3

from . import ranking_movement
from .archive_forms import form, select
from .render import (
    _MISSING,
    _MONTHS,
    _conference_href,
    _conference_slug,
    _layout,
    _movement_games,
    _rankings_at_checkpoint,
    _season_team_directory,
    _team_label,
    latest_week,
    sport_crumbs,
)
from .render_net import format_rank_delta, has_cbb_net_wab, wab_values
from .schema import has_cbb_net

MOVER_LIMIT = 15
TOP_POOL = 50
MONTH_WEEK_STEP = 4
_SPORT_NAMES = {"cfb": "College football", "cbb": "Men’s college basketball"}
_HYPHEN_BETWEEN_DIGITS = re.compile(r"(?<=\d)-(?=\d)")


@dataclass(frozen=True)
class _StockRow:
    rank: int
    program_id: int
    slug: str
    school: str
    conference: str
    record: str
    mark_path: str | None
    rating_text: str
    delta_value: Decimal
    delta_text: str
    delta_class: str
    rank_shift: int
    rank_shift_text: str
    rank_shift_class: str
    key_game_html: str


def _normalize_record(text: str) -> str:
    return _HYPHEN_BETWEEN_DIGITS.sub("–", text)


def _format_day(value: str | None) -> str:
    if not value:
        return ""
    try:
        if len(value) > 10:
            stamp = datetime.fromisoformat(value)
            d = (stamp.astimezone(timezone.utc) if stamp.tzinfo else stamp).date()
        else:
            d = date.fromisoformat(value)
        return f"{_MONTHS[d.month - 1]} {d.day}, {d.year}"
    except ValueError:
        return ""


def _pick_baseline(
    slug: str,
    window: str,
    cps: list[sqlite3.Row],
) -> sqlite3.Row | None:
    """Select the comparison checkpoint for week, month (~4 weeks), or season windows."""
    if len(cps) < 2:
        return None
    latest = cps[-1]
    latest_code = latest["code"]
    by_code = {c["code"]: c for c in cps}
    earlier = [c for c in cps[:-1] if c["code"] == "PRESEASON" or (c["code"].startswith("W") and c["code"][1:].isdigit())]
    if not earlier:
        return None

    if window == "season":
        pre = "W0" if slug == "cbb" else "PRESEASON"
        return by_code.get(pre) or earlier[0]

    if window == "month":
        if len(earlier) <= MONTH_WEEK_STEP:
            return earlier[0]
        return earlier[-MONTH_WEEK_STEP]

    # Default: week (exact same baseline rule as ranking_movement.baseline_checkpoint).
    code = ranking_movement.baseline_checkpoint(slug, latest_code, by_code)
    return by_code.get(code) if code else None


def _window_games(
    con: sqlite3.Connection,
    slug: str,
    season_id: int,
    baseline_cp: sqlite3.Row,
    latest_cp: sqlite3.Row,
) -> list[sqlite3.Row]:
    """Completed games with rating deltas inside (baseline_cp, latest_cp], matching site cutoff rules."""
    rows = con.execute(
        "SELECT * FROM games WHERE season_id = ? "
        "AND home_score IS NOT NULL AND away_score IS NOT NULL "
        "AND (home_cors_delta IS NOT NULL OR away_cors_delta IS NOT NULL) "
        "ORDER BY week DESC, game_id DESC",
        (season_id,),
    ).fetchall()
    live_wk = latest_week(con, season_id) if (slug == "cbb" and latest_cp["code"] == "LIVE") else 0
    return _movement_games(slug, rows, baseline_cp, latest_cp, live_wk)


def _key_game_by_program(
    games: list[sqlite3.Row],
    *,
    rising: bool,
    team_links: dict[str, str],
    ranks: dict[str, int],
) -> dict[int, str]:
    best: dict[int, tuple[float, sqlite3.Row, bool]] = {}
    for g in games:
        for is_home, pid, delta in (
            (True, g["home_program_id"], g["home_cors_delta"]),
            (False, g["away_program_id"], g["away_cors_delta"]),
        ):
            if pid is None or delta is None:
                continue
            val = float(delta)
            if (rising and val <= 0) or (not rising and val >= 0):
                continue
            prev = best.get(int(pid))
            if prev is None or (val > prev[0] if rising else val < prev[0]):
                best[int(pid)] = (val, g, is_home)

    rendered: dict[int, str] = {}
    for pid, (val, g, is_home) in best.items():
        opp = g["away_school"] if is_home else g["home_school"]
        own_score = int(g["home_score"] if is_home else g["away_score"])
        opp_score = int(g["away_score"] if is_home else g["home_score"])
        outcome = "W" if own_score > opp_score else "L" if own_score < opp_score else "T"
        site = "vs" if g["neutral_site"] else ("vs" if is_home else "at")
        opp_rank = f"#{ranks[opp]} " if opp in ranks and ranks[opp] <= 25 else ""
        href = team_links.get(opp)
        opp_html = f'<a href="{escape(href)}">{escape(opp)}</a>' if href else escape(opp)
        cls = "rise" if val > 0 else "fall"
        rendered[pid] = (
            f'{outcome} <span class="num">{own_score}–{opp_score}</span> '
            f'{site} {opp_rank}{opp_html} '
            f'<span class="num {cls}">({val:+.2f})</span>'
        )
    return rendered


def _table_html(title: str, rows: list[_StockRow], *, slug: str, year: int) -> str:
    if not rows:
        return f'<section class="movers-panel"><h2>{escape(title)}</h2><p>No qualifying teams in this window.</p></section>'
    trs = []
    for r in rows:
        shift = (
            f' <span class="front-mover-shift{r.rank_shift_class}">({escape(r.rank_shift_text)})</span>'
            if r.rank_shift_text not in ("—", "0", "")
            else ""
        )
        team = _team_label(r.school, f"/{slug}/teams/{r.slug}/{year}", r.mark_path)
        conf_html = (
            f'<a href="/{slug}/conferences/{_conference_slug(r.conference)}/{year}">{escape(r.conference)}</a>'
            if r.conference and r.conference != _MISSING
            else _MISSING
        )
        trs.append(
            f'<tr><td class="num" data-sort-value="{r.rank}">#{r.rank}{shift}</td>'
            f'<th scope="row">{team}</th>'
            f'<td>{conf_html}</td>'
            f'<td class="num{r.delta_class}" data-sort-value="{r.delta_value}">{escape(r.delta_text)}</td>'
            f'<td class="num">{escape(r.rating_text)}</td>'
            f'<td class="num">{escape(r.record)}</td>'
            f'<td>{r.key_game_html or _MISSING}</td></tr>'
        )
    return (
        f'<section class="movers-panel">'
        f'<h2>{escape(title)}</h2>'
        '<div class="table-scroll" tabindex="0">'
        '<table class="movers-table">'
        '<thead><tr>'
        '<th scope="col" class="num">Rk</th><th scope="col">Team</th><th scope="col">Conf</th>'
        '<th scope="col" class="num"><abbr title="Change in CORS rating">Δ CORS</abbr></th>'
        '<th scope="col" class="num">CORS</th><th scope="col" class="num">Rec</th>'
        '<th scope="col">Key game</th>'
        f'</tr></thead><tbody>{"".join(trs)}</tbody></table></div></section>'
    )


def _has_net_movers(con: sqlite3.Connection, season_id: int) -> bool:
    return has_cbb_net(con, season_id) and con.execute(
        "SELECT 1 FROM cbb_net_rankings WHERE season_id=? AND prev_rank IS NOT NULL LIMIT 1", (season_id,),
    ).fetchone() is not None


def _net_table(con: sqlite3.Connection, title: str, rows: list[sqlite3.Row], year: int, show_wab: bool) -> str:
    if not rows:
        return f'<section class="movers-panel"><h2>{title}</h2><p>No teams moved in this direction.</p></section>'
    heads = ["Team", "Conference", "Est. NET", "Prev.", "Δ NET", *(("Est. WAB", "Δ WAB") if show_wab else ()),
             "CORS", "D-I", "Q1"]
    num = ' class="num"'
    columns = "".join(f'<th scope="col"{num if i > 1 else ""}>{h}</th>' for i, h in enumerate(heads))
    body = []
    for r in rows:
        team = _team_label(r["canonical_name"], f'/cbb/teams/{r["slug"]}/{year}', r["mark_path"])
        conference = escape(r["conference"] or _MISSING)
        if href := _conference_href(con, "cbb", r["conference"], year):
            conference = f'<a href="{escape(href)}">{conference}</a>'
        numbers = (r["rank"], _MISSING if r["prev_rank"] is None else r["prev_rank"],
                   format_rank_delta(r["rank"], r["prev_rank"]), *(wab_values(r) if show_wab else ()),
                   r["cors"] or _MISSING, f'{r["wins"]}–{r["losses"]}', f'{r["q1_w"]}–{r["q1_l"]}')
        body.append(f'<tr><th scope="row">{team}</th><td>{conference}</td>'
                    + "".join(f'<td class="num">{value}</td>' for value in numbers) + "</tr>")
    return (f'<section class="movers-panel"><h2>{title}</h2>'
            f'<div class="table-scroll" role="region" aria-label="{title}" tabindex="0"><table class="movers-table">'
            f'<thead><tr>{columns}</tr></thead><tbody>{"".join(body)}</tbody></table></div></section>')


def _render_net_movers(
    con: sqlite3.Connection, season: sqlite3.Row, latest_cp: sqlite3.Row, query: dict[str, str], canonical: str,
) -> str:
    """Daily movement in Estimated NET, or in Estimated NCAA WAB where the release has it."""
    season_id, year = season["season_id"], season["year"]
    snapshot = con.execute("SELECT * FROM cbb_net_snapshots WHERE season_id=?", (season_id,)).fetchone()
    rows = con.execute(
        "SELECT n.*,p.slug,p.canonical_name,p.mark_path,r.rank AS cors,r.conference FROM cbb_net_rankings n "
        "JOIN programs p USING(program_id) LEFT JOIN rankings r ON r.checkpoint_id=? AND r.program_id=n.program_id "
        "WHERE n.season_id=? ORDER BY n.rank,p.canonical_name", (latest_cp["checkpoint_id"], season_id),
    ).fetchall()
    show_wab = has_cbb_net_wab(con, season_id)
    orders = [("net", "Δ NET")]
    if show_wab and any(r["prev_wab_rank"] is not None for r in rows):
        orders.append(("wab", "Δ WAB"))
    order = query.get("sort") if query.get("sort") in dict(orders) else "net"
    rank = "wab_rank" if order == "wab" else "rank"
    conferences = {_conference_slug(r["conference"]): r["conference"] for r in rows
                   if r["conference"] and r["conference"] != _MISSING}
    conf = query.get("conference", "").strip().lower()
    if conf not in conferences:
        conf = ""
    moves = [(r[f"prev_{rank}"] - r[rank], r) for r in rows if None not in (r[rank], r[f"prev_{rank}"])
             and (not conf or _conference_slug(r["conference"] or "") == conf)]
    risers = [r for _, r in sorted((m for m in moves if m[0] > 0), key=lambda m: (-m[0], m[1][rank]))]
    fallers = [r for _, r in sorted((m for m in moves if m[0] < 0), key=lambda m: (m[0], m[1][rank]))]

    controls = [select("sort", "Ranked by", orders, order)] if len(orders) > 1 else []
    controls.append(select("conference", "Conference", [("", "All conferences"), *sorted(conferences.items())], conf))
    controls.append('<input type="hidden" name="metric" value="net">')
    title = f"{season['label']} Estimated NET movers"
    since = f' · Change since {escape(snapshot["baseline_date"])}' if snapshot["baseline_date"] else ""
    body = (
        f'<h1>{escape(title)}</h1>{_views(net=True)}'
        f'<p class="edition">Results through {escape(snapshot["as_of_date"])}{since} · Ranked by {dict(orders)[order]}</p>'
        '<p>These daily moves are independent of CORS and are not the official NCAA NET.</p>'
        f'{form(canonical, controls, "Apply")}'
        f'{_net_table(con, "Biggest risers", risers[:MOVER_LIMIT], year, show_wab)}'
        f'{_net_table(con, "Biggest fallers", fallers[:MOVER_LIMIT], year, show_wab)}'
    )
    return _layout(
        con, f"{title} | SportsRank", body, active="movers", sport_slug="cbb",
        related_nav=[("/cbb/net", "Full Estimated NET rankings"), ("/cbb/bubble", "Bubble Watch")],
        canonical_path=canonical, description=f"Biggest daily risers and fallers in {season['label']} Estimated NET.",
        breadcrumbs=sport_crumbs("cbb", (canonical, "Movers")), noindex=True,
    )


def _views(*, net: bool) -> str:
    cors = '<a href="/cbb/movers">CORS movers</a>' if net else "<strong>CORS movers</strong>"
    link = "<strong>Estimated NET movers</strong>" if net else (
        '<a href="/cbb/movers?metric=net">Estimated NET movers</a>')
    return f'<p class="bubble-views">{cors} · {link}</p>'


def render_movers(con: sqlite3.Connection, sport_slug: str, query: dict[str, str]) -> str | None:
    """Render /{sport}/movers with week, month, and season-to-date risers & fallers."""
    sport = con.execute("SELECT * FROM sports WHERE slug = ?", (sport_slug,)).fetchone()
    if sport is None:
        return None
    season = con.execute(
        "SELECT * FROM seasons WHERE sport_id = ? AND is_ranked = 1 ORDER BY year DESC LIMIT 1",
        (sport["sport_id"],),
    ).fetchone()
    if season is None:
        return None

    season_id = int(season["season_id"])
    year = int(season["year"])
    cps = con.execute(
        "SELECT checkpoint_id, code, label, sort_order, cutoff_utc, updated_at "
        "FROM checkpoints WHERE season_id = ? ORDER BY sort_order ASC",
        (season_id,),
    ).fetchall()
    if not cps:
        return None

    window = query.get("window", "week")
    if window not in ("week", "month", "season"):
        window = "week"
    pool = query.get("pool", "top50")
    if pool not in ("top50", "all"):
        pool = "top50"
    conf_slug = query.get("conference", "").strip().lower()

    latest_cp = cps[-1]
    baseline_cp = _pick_baseline(sport_slug, window, cps)
    sport_name = _SPORT_NAMES.get(sport_slug, sport["name"])
    title = f"{season['label']} {sport_name.lower()} movers"
    canonical = f"/{sport_slug}/movers"
    has_net = sport_slug == "cbb" and _has_net_movers(con, season_id)
    if has_net and query.get("metric") == "net":
        return _render_net_movers(con, season, latest_cp, query, canonical)
    views = _views(net=False) if has_net else ""

    entries = con.execute(
        "SELECT r.rank, r.rating, r.record_text, r.conference, "
        "p.program_id, p.slug, p.canonical_name, p.mark_path "
        "FROM rankings r JOIN programs p ON p.program_id = r.program_id "
        "WHERE r.checkpoint_id = ? ORDER BY r.rank ASC, p.canonical_name ASC",
        (latest_cp["checkpoint_id"],),
    ).fetchall()
    confs = sorted({r["conference"] for r in entries if r["conference"] and r["conference"] != _MISSING})
    conf_choices = [("", "All conferences")] + [(_conference_slug(c), c) for c in confs]
    valid_confs = {slug_c for slug_c, _ in conf_choices}
    if conf_slug not in valid_confs:
        conf_slug = ""

    controls = [
        select("window", "Window", [("week", "This week"), ("month", "Past month"), ("season", "Season to date")], window),
        select("pool", "Pool", [("top50", "Top 50 pool"), ("all", "All ranked teams")], pool),
        select("conference", "Conference", conf_choices, conf_slug),
    ]
    filter_form = form(canonical, controls, "Apply")

    if baseline_cp is None:
        body = (
            f'<h1>{escape(season["label"])} {escape(sport_name.lower())} movers</h1>{views}'
            f"<p>No earlier checkpoint is available yet for {escape(season['label'])}. "
            f'Movement starts after Week 1 rankings are published. <a href="/{sport_slug}">Full rankings</a>.</p>'
        )
        return _layout(
            con,
            f"{title} | SportsRank",
            body,
            active="movers",
            sport_slug=sport_slug,
            canonical_path=canonical,
            description=f"Biggest {season['label']} {sport_name.lower()} CORS rating risers and fallers by week, month, and season.",
            breadcrumbs=sport_crumbs(sport_slug, (canonical, "Movers")),
        )

    prior = _rankings_at_checkpoint(con, baseline_cp)
    team_links, _ = _season_team_directory(con, season_id)
    current_ranks = {e["canonical_name"]: int(e["rank"]) for e in entries}
    win_games = _window_games(con, sport_slug, season_id, baseline_cp, latest_cp)
    riser_games = _key_game_by_program(win_games, rising=True, team_links=team_links, ranks=current_ranks)
    faller_games = _key_game_by_program(win_games, rising=False, team_links=team_links, ranks=current_ranks)

    risers: list[_StockRow] = []
    fallers: list[_StockRow] = []
    for entry in entries:
        if conf_slug and _conference_slug(entry["conference"] or "") != conf_slug:
            continue
        prev = prior.get(entry["program_id"])
        if prev is None:
            continue
        rank = int(entry["rank"])
        prior_rank = int(prev["rank"])
        if pool == "top50" and rank > TOP_POOL and prior_rank > TOP_POOL:
            continue
        delta_text, delta_sort, delta_cls = ranking_movement.delta_cors(entry["rating"], prev["rating"])
        if not delta_sort:
            continue
        delta_val = Decimal(delta_sort)
        if delta_val == 0:
            continue
        rk_text, rk_sort, rk_cls = ranking_movement.rank_change(rank, prior_rank)
        rk_shift = int(rk_sort) if rk_sort else 0
        pid = int(entry["program_id"])
        row = _StockRow(
            rank=rank,
            program_id=pid,
            slug=entry["slug"],
            school=entry["canonical_name"],
            conference=entry["conference"] or "",
            record=_normalize_record(entry["record_text"]),
            mark_path=entry["mark_path"],
            rating_text=ranking_movement.format_rating(entry["rating"]),
            delta_value=delta_val,
            delta_text=delta_text,
            delta_class=delta_cls,
            rank_shift=rk_shift,
            rank_shift_text=rk_text,
            rank_shift_class=rk_cls,
            key_game_html=(riser_games if delta_val > 0 else faller_games).get(pid, ""),
        )
        if delta_val > 0:
            risers.append(row)
        else:
            fallers.append(row)

    risers.sort(key=lambda r: (-r.delta_value, -r.rank_shift, r.rank, r.school))
    fallers.sort(key=lambda r: (r.delta_value, r.rank_shift, r.rank, r.school))

    base_label = ranking_movement.checkpoint_label(sport_slug, baseline_cp["code"])
    latest_label = ranking_movement.checkpoint_label(sport_slug, latest_cp["code"])
    base_date = _format_day(baseline_cp["cutoff_utc"]) if sport_slug == "cbb" else ""
    latest_date = _format_day(latest_cp["cutoff_utc"]) if sport_slug == "cbb" else ""
    span = f"{latest_label}" + (f" ({latest_date})" if latest_date else "") + f" vs {base_label}" + (f" ({base_date})" if base_date else "")
    pool_note = f"Teams in the Top {TOP_POOL} now or at {base_label}" if pool == "top50" else "All ranked teams"

    body = (
        f'<h1>{escape(season["label"])} {escape(sport_name.lower())} movers</h1>{views}'
        f'<p class="edition">{escape(span)} &middot; {escape(pool_note)} &middot; Ranked by Δ CORS</p>'
        f"{filter_form}"
        '<div class="movers-grid">'
        f'{_table_html("Biggest risers", risers[:MOVER_LIMIT], slug=sport_slug, year=year)}'
        f'{_table_html("Biggest fallers", fallers[:MOVER_LIMIT], slug=sport_slug, year=year)}'
        "</div>"
    )
    related = [
        (f"/{sport_slug}", f"Full {sport_name.lower()} rankings"),
        (f"/{sport_slug}/remaining", "Remaining schedule difficulty"),
        ("/watch", "Watch guide"),
    ]
    return _layout(
        con,
        f"{title} | SportsRank",
        body,
        active="movers",
        sport_slug=sport_slug,
        related_nav=related,
        canonical_path=canonical,
        description=f"Biggest {season['label']} {sport_name.lower()} CORS rating risers and fallers ({span}).",
        breadcrumbs=sport_crumbs(sport_slug, (canonical, "Movers")),
    )
