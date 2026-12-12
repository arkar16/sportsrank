"""Remaining schedule difficulty at /{sport}/remaining for active seasons."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from html import escape
import re
import sqlite3

from .archive_forms import form, select
from .render import (
    _MISSING,
    _conference_slug,
    _latest_cutoff_day,
    _layout,
    _project_record,
    _provisional_lines,
    _schedule_line,
    _schedule_order,
    _season_team_directory,
    _team_label,
    _win_probability,
    sport_crumbs,
)
from .team_sheets import quadrant

_SPORT_NAMES = {"cfb": "College football", "cbb": "Men’s college basketball"}
_HYPHEN_BETWEEN_DIGITS = re.compile(r"(?<=\d)-(?=\d)")


@dataclass(frozen=True)
class _RemainingRow:
    program_id: int
    slug: str
    school: str
    rank: int
    conference: str
    mark_path: str | None
    record: str
    projected: str
    remaining_games: int
    rated_games: int
    remaining_sos: float | None
    top25_left: int
    q1_left: int
    toughest_html: str


def _normalize_record(text: str) -> str:
    return _HYPHEN_BETWEEN_DIGITS.sub("–", text)


def _site_prefix(neutral: bool, is_home: bool) -> str:
    if neutral:
        return "vs"
    return "vs" if is_home else "at"


def render_remaining(con: sqlite3.Connection, sport_slug: str, query: dict[str, str]) -> str | None:
    """Render /{sport}/remaining: toughest and easiest remaining regular-season schedules."""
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
    sport_name = _SPORT_NAMES.get(sport_slug, sport["name"])
    canonical = f"/{sport_slug}/remaining"
    title = f"{season['label']} {sport_name.lower()} remaining schedule difficulty"

    cps = con.execute(
        "SELECT checkpoint_id, code, label, sort_order, cutoff_utc "
        "FROM checkpoints WHERE season_id = ? ORDER BY sort_order ASC",
        (season_id,),
    ).fetchall()
    if not cps:
        return None
    latest_cp = cps[-1]

    if season["is_final"] or latest_cp["code"] == "FINAL":
        body = (
            f'<h1>{escape(season["label"])} {escape(sport_name.lower())} remaining schedules</h1>'
            f'<p>The {escape(season["label"])} season is complete; no regular-season games remain. '
            f'<a href="/{sport_slug}">Final rankings</a> &middot; <a href="/{sport_slug}/records">Season records</a>.</p>'
        )
        return _layout(
            con,
            f"{title} | SportsRank",
            body,
            active="remaining",
            sport_slug=sport_slug,
            canonical_path=canonical,
            description=f"{season['label']} {sport_name.lower()} remaining schedule strength and projected records.",
            breadcrumbs=sport_crumbs(sport_slug, (canonical, "Remaining schedules")),
        )

    entries = con.execute(
        "SELECT r.rank, r.rating_num, r.record_text, r.conference, "
        "p.program_id, p.slug, p.canonical_name, p.mark_path "
        "FROM rankings r JOIN programs p ON p.program_id = r.program_id "
        "WHERE r.checkpoint_id = ? ORDER BY r.rank ASC, p.canonical_name ASC",
        (latest_cp["checkpoint_id"],),
    ).fetchall()
    if not entries:
        return None

    provisional = _provisional_lines(con, season_id) if sport_slug == "cfb" else {}
    by_pid = {int(e["program_id"]): e for e in entries}
    by_name = {e["canonical_name"]: e for e in entries}
    team_links, _ = _season_team_directory(con, season_id)

    default_hca = float(season["home_advantage"])
    courts = {
        int(pid): float(pts)
        for pid, pts in con.execute(
            "SELECT program_id, points FROM home_courts WHERE season_id = ?",
            (season_id,),
        )
    }

    w_nums = [int(c["code"][1:]) for c in cps if c["code"].startswith("W") and c["code"][1:].isdigit()]
    through_week = max(w_nums, default=-1)
    first_upcoming_week = through_week + (1 if sport_slug == "cfb" else 0)
    stale_before = _latest_cutoff_day(cps) if sport_slug == "cbb" else None

    upcoming_games = con.execute(
        "SELECT * FROM games WHERE season_id = ? AND postseason = 0 "
        "AND status != 'cancelled' AND home_score IS NULL AND away_score IS NULL "
        "AND week >= ? ORDER BY week ASC, game_id ASC",
        (season_id, first_upcoming_week),
    ).fetchall()

    per_team_games: dict[int, list[tuple[sqlite3.Row, bool]]] = defaultdict(list)
    for g in upcoming_games:
        if stale_before is not None:
            day = _schedule_order(g)[1]
            if day and day < stale_before:
                continue
        home_pid = g["home_program_id"]
        away_pid = g["away_program_id"]
        if home_pid is not None and int(home_pid) in by_pid:
            per_team_games[int(home_pid)].append((g, True))
        if away_pid is not None and int(away_pid) in by_pid:
            per_team_games[int(away_pid)].append((g, False))

    conf_slug = query.get("conference", "").strip().lower()
    order = query.get("order", "hardest")
    if order not in ("hardest", "easiest"):
        order = "hardest"

    confs = sorted({e["conference"] for e in entries if e["conference"] and e["conference"] != _MISSING})
    conf_choices = [("", "All conferences")] + [(_conference_slug(c), c) for c in confs]
    if conf_slug not in {c for c, _ in conf_choices}:
        conf_slug = ""

    rows: list[_RemainingRow] = []
    for entry in entries:
        if conf_slug and _conference_slug(entry["conference"] or "") != conf_slug:
            continue
        pid = int(entry["program_id"])
        team_games = per_team_games.get(pid, [])
        if not team_games:
            continue
        own_rating = float(entry["rating_num"])
        rem_probs: list[float] = []
        opp_strengths: list[float] = []
        top25_left = 0
        q1_left = 0
        toughest: tuple[float, int, str, bool, bool] | None = None  # (adj_opp_rating, opp_rank, opp_name, neutral, is_home)

        for g, is_home in team_games:
            opp_name = g["away_school"] if is_home else g["home_school"]
            opp_pid = g["away_program_id"] if is_home else g["home_program_id"]
            opp = by_pid.get(int(opp_pid)) if opp_pid is not None else by_name.get(opp_name)
            neutral = bool(g["neutral_site"])
            if opp is not None:
                opp_rating = float(opp["rating_num"])
                opp_rank = int(opp["rank"])
                if neutral:
                    venue = 0.0
                    site_key = "neutral"
                elif is_home:
                    venue = courts.get(pid, default_hca)
                    site_key = "home"
                else:
                    venue = -courts.get(int(opp["program_id"]), default_hca)
                    site_key = "away"
                # Venue-adjusted opponent strength: road games are harder than home games.
                adj_strength = opp_rating - venue
                opp_strengths.append(adj_strength)
                if opp_rank <= 25:
                    top25_left += 1
                if sport_slug == "cbb" and quadrant(opp_rank, site_key) == 1:
                    q1_left += 1
                if toughest is None or adj_strength > toughest[0]:
                    toughest = (adj_strength, opp_rank, opp["canonical_name"], neutral, is_home)

            line = _schedule_line(g, provisional)
            if line is not None:
                home_prob = _win_probability(-float(line), sport_slug=sport_slug)
                rem_probs.append(home_prob if is_home else 1.0 - home_prob)
            elif sport_slug == "cbb" and opp is not None:
                rem_probs.append(_win_probability(own_rating - opp_rating + venue, sport_slug=sport_slug))

        if not opp_strengths and not (sport_slug == "cfb" and rem_probs):
            continue
        rem_sos = sum(opp_strengths) / len(opp_strengths) if opp_strengths else None
        projected = _project_record(entry["record_text"], rem_probs) or _MISSING
        toughest_html = _MISSING
        if toughest is not None:
            _, t_rank, t_name, t_neutral, t_home = toughest
            prefix = _site_prefix(t_neutral, t_home)
            rk_str = f"#{t_rank} " if t_rank <= 25 else ""
            href = team_links.get(t_name)
            link = f'<a href="{escape(href)}">{escape(t_name)}</a>' if href else escape(t_name)
            toughest_html = f"{prefix} {rk_str}{link}"

        rows.append(
            _RemainingRow(
                program_id=pid,
                slug=entry["slug"],
                school=entry["canonical_name"],
                rank=int(entry["rank"]),
                conference=entry["conference"] or "",
                mark_path=entry["mark_path"],
                record=_normalize_record(entry["record_text"]),
                projected=_normalize_record(projected),
                remaining_games=len(team_games),
                rated_games=len(opp_strengths),
                remaining_sos=rem_sos,
                top25_left=top25_left,
                q1_left=q1_left,
                toughest_html=toughest_html,
            )
        )

    # Always assign SOS rank from hardest (1) to easiest (N), then display in requested order.
    rated = [r for r in rows if r.remaining_sos is not None]
    rated.sort(key=lambda r: (-r.remaining_sos, -r.top25_left, -r.q1_left, r.rank, r.school))
    ranked_rows = list(enumerate(rated, 1))
    if order == "easiest":
        ranked_rows.reverse()
    # An FCS-only slate still contributes expected wins, but has no ranked opponent for SOS.
    ranked_rows.extend((_MISSING, r) for r in rows if r.remaining_sos is None)

    controls = [
        select("order", "Order", [("hardest", "Toughest first"), ("easiest", "Easiest first")], order),
        select("conference", "Conference", conf_choices, conf_slug),
    ]
    filter_form = form(canonical, controls, "Apply")

    if not ranked_rows:
        body = (
            f'<h1>{escape(season["label"])} {escape(sport_name.lower())} remaining schedules</h1>'
            f"{filter_form}"
            f'<p>No unplayed regular-season games remain for this selection. '
            f'<a href="/{sport_slug}">Full rankings</a>.</p>'
        )
        return _layout(
            con,
            f"{title} | SportsRank",
            body,
            active="remaining",
            sport_slug=sport_slug,
            canonical_path=canonical,
            description=f"{season['label']} {sport_name.lower()} remaining schedule strength and projected records.",
            breadcrumbs=sport_crumbs(sport_slug, (canonical, "Remaining schedules")),
        )

    is_cbb = sport_slug == "cbb"
    trs = []
    for sos_rk, r in ranked_rows:
        team = _team_label(r.school, f"/{sport_slug}/teams/{r.slug}/{year}", r.mark_path)
        conf_html = (
            f'<a href="/{sport_slug}/conferences/{_conference_slug(r.conference)}/{year}">{escape(r.conference)}</a>'
            if r.conference and r.conference != _MISSING
            else _MISSING
        )
        sos_cell = (f'<td class="num" data-sort-value="{r.remaining_sos:.4f}">{r.remaining_sos:.2f}</td>'
                    if r.remaining_sos is not None else f'<td class="num">{_MISSING}</td>')
        q1_td = f'<td class="num">{r.q1_left}</td>' if is_cbb else ""
        trs.append(
            f'<tr><td class="num">{sos_rk}</td>'
            f'<th scope="row">{team}</th>'
            f'<td class="num">{r.rank}</td>'
            f'<td>{conf_html}</td>'
            f'<td class="num">{r.remaining_games}</td>'
            f'{sos_cell}'
            f'<td class="num">{r.top25_left}</td>'
            f'{q1_td}'
            f'<td class="num">{escape(r.record)}</td>'
            f'<td class="num">{escape(r.projected)}</td>'
            f'<td>{r.toughest_html}</td></tr>'
        )

    q1_th = '<th scope="col" class="num" data-sort-field="top 25">Q1 left</th>' if is_cbb else ""
    sort_dir = "ascending" if order == "hardest" else "descending"
    table = (
        '<div class="table-scroll" role="region" aria-label="Remaining schedule difficulty" tabindex="0">'
        '<table class="remaining-table" data-sortable="conference"><thead><tr>'
        f'<th scope="col" class="num" aria-sort="{sort_dir}">SOS Rk</th>'
        '<th scope="col">Team</th>'
        '<th scope="col" class="num">CORS Rk</th>'
        '<th scope="col">Conference</th>'
        '<th scope="col" class="num">Rem.</th>'
        '<th scope="col" class="num" data-sort-field="schedule strength">Rem. SOS</th>'
        '<th scope="col" class="num" data-sort-field="top 25">Top 25</th>'
        f'{q1_th}'
        '<th scope="col" class="num" data-sort-field="record">Current</th>'
        '<th scope="col" class="num" data-sort-field="proj overall">Projected</th>'
        '<th scope="col" data-unsortable>Toughest left</th>'
        f'</tr></thead><tbody>{"".join(trs)}</tbody></table></div>'
    )

    explanation = (
        "Remaining SOS is the average venue-adjusted CORS rating of a team’s unplayed regular-season opponents "
        "(road games add the opponent’s home-court advantage; higher is tougher). "
        "Projected records add expected remaining wins to each team’s current record."
    )
    if not is_cbb:
        explanation = (
            "Remaining SOS averages rated opponents’ CORS ratings adjusted for home field. Higher is tougher. "
            "Projected records add each remaining regular-season win probability to the team’s current wins. "
            f'<a href="/cfb/{year}/spreads">Provisional spreads</a> update with each football ranking.'
        )
        if any(r.rated_games < r.remaining_games for r in rows):
            explanation += " Lower-division opponents use a group estimate for projected wins and are excluded from SOS."
    body = (
        f'<h1>{escape(season["label"])} {escape(sport_name.lower())} remaining schedules</h1>'
        f'<p class="edition">{escape(latest_cp["label"])} &middot; {len(ranked_rows)} teams with unplayed regular-season games</p>'
        f"<p>{explanation}</p>"
        f"{filter_form}{table}"
    )
    related = [
        (f"/{sport_slug}", f"Full {sport_name.lower()} rankings"),
        (f"/{sport_slug}/movers", "Biggest movers"),
        (f"/{sport_slug}/simulator", "Conference simulator"),
        ("/watch", "Watch guide"),
    ]
    return _layout(
        con,
        f"{title} | SportsRank",
        body,
        active="remaining",
        sport_slug=sport_slug,
        related_nav=related,
        canonical_path=canonical,
        sortable=True,
        description=f"Toughest and easiest {season['label']} {sport_name.lower()} remaining schedules by venue-adjusted CORS SOS, Top-25 games left, and projected final records.",
        breadcrumbs=sport_crumbs(sport_slug, (canonical, "Remaining schedules")),
    )
