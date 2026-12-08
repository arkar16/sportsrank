"""Cross-sport watch guide at /watch and the two-sport strip on the home page.

Every window is measured from the data's own clock, never the wall clock, so the
same database always renders the same bytes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from html import escape
import sqlite3
from zoneinfo import ZoneInfo

from .ranking_movement import format_rating
from .render import (
    _MONTHS,
    _excitement_url,
    _game_bev_aev_cells,
    _game_score,
    _layout,
    _season_team_directory,
    _team_label,
    _updated_time,
    game_card_path,
)

_EASTERN = ZoneInfo("America/New_York")
# Each list shows at most this many games; a basketball Saturday alone can have 150.
LIST_LIMIT = 15
# Bowl and playoff games this many days past football's update join the upcoming list.
POSTSEASON_WINDOW_DAYS = 14
# Ranks beyond this add noise to a matchup line.
_RANK_SHOWN = 25
_SPORT_NAMES = {"cfb": "College football", "cbb": "Men’s basketball"}
_UNPLAYED = "(home_score IS NULL OR away_score IS NULL) AND status != 'cancelled'"
_FINAL = "home_score IS NOT NULL AND away_score IS NOT NULL"


@dataclass
class _Guide:
    slug: str
    year: int
    has_excitement: bool
    updated_html: str
    upcoming: list[sqlite3.Row] = field(default_factory=list)
    upcoming_label: str = ""
    recent: list[sqlite3.Row] = field(default_factory=list)
    recent_label: str = ""
    ranks: dict[str, int] = field(default_factory=dict)
    links: dict[str, str] = field(default_factory=dict)
    marks: dict[str, str] = field(default_factory=dict)


def _parse_utc(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def _eastern_day(game: sqlite3.Row) -> str:
    """The game's Eastern calendar date, or '' when the row carries no date at all."""
    start = _parse_utc(game["start_utc"])
    if start is not None and not game["date_only"]:
        return start.astimezone(_EASTERN).date().isoformat()
    stored = game["game_date"]
    if len(stored) == 10:
        return stored
    # Some football rows keep a UTC timestamp in game_date.
    stamp = _parse_utc(stored) or start
    return stamp.astimezone(_EASTERN).date().isoformat() if stamp else ""


def _day_text(day: str) -> str:
    d = date.fromisoformat(day)
    return f"{_MONTHS[d.month - 1]} {d.day}"


def _days_text(days: list[str]) -> str:
    days = sorted(set(d for d in days if d))
    if not days:
        return ""
    if len(days) == 1:
        return _day_text(days[0])
    if len(days) == 2:
        return f"{_day_text(days[0])} and {_day_text(days[1])}"
    return f"{_day_text(days[0])}–{_day_text(days[-1])}"


def _when(game: sqlite3.Row) -> str:
    if game["tipoff_label"]:
        return game["tipoff_label"]
    start = _parse_utc(game["start_utc"])
    if start is not None and not game["date_only"]:
        local = start.astimezone(_EASTERN)
        clock = f"{local.hour % 12 or 12}:{local.minute:02d} {'PM' if local.hour >= 12 else 'AM'}"
        return f"{_MONTHS[local.month - 1]} {local.day} · {clock} ET"
    day = _eastern_day(game)
    return _day_text(day) if day else f"Week {game['week']}"


def _ranked(rows: list[sqlite3.Row], metric: str) -> list[sqlite3.Row]:
    """Highest score first; games without one go last, then by date and id."""
    return sorted(
        rows,
        key=lambda g: (g[metric] is None, -(g[metric] or 0.0), _eastern_day(g) or "9999", g["start_utc"], g["game_id"]),
    )


def _ranks_at(con: sqlite3.Connection, checkpoint_id: int | None) -> dict[str, int]:
    if checkpoint_id is None:
        return {}
    return {
        name: rank for name, rank in con.execute(
            "SELECT p.canonical_name, r.rank FROM rankings r JOIN programs p USING(program_id) "
            "WHERE r.checkpoint_id = ? AND r.rank <= ?",
            (checkpoint_id, _RANK_SHOWN),
        )
    }


def football_next_week(con: sqlite3.Connection, season_id: int, code: str) -> int | None:
    """The open week the football home page forecasts: the week after the latest checkpoint."""
    if code == "PRESEASON":
        row = con.execute("SELECT MIN(week) FROM games WHERE season_id = ?", (season_id,)).fetchone()
        return int(row[0]) if row[0] is not None else None
    if code[:1] == "W" and code[1:].isdigit():
        return int(code[1:]) + 1
    return None


def _football_guide(con: sqlite3.Connection, sport: sqlite3.Row) -> _Guide | None:
    season = con.execute(
        "SELECT * FROM seasons WHERE sport_id = ? AND is_ranked = 1 ORDER BY year DESC LIMIT 1", (sport["sport_id"],)
    ).fetchone()
    if season is None:
        return None
    season_id = int(season["season_id"])
    cp = con.execute(
        "SELECT checkpoint_id, code FROM checkpoints WHERE season_id = ? ORDER BY sort_order DESC LIMIT 1", (season_id,)
    ).fetchone()
    now = sport["updated_at"] or season["updated_at"]
    guide = _Guide("cfb", int(season["year"]), bool(season["has_excitement"]), _updated_time(now, "Updated") if now else "")

    next_week = football_next_week(con, season_id, cp["code"]) if cp else None
    upcoming: dict[int, sqlite3.Row] = {}
    if next_week is not None:
        for g in con.execute(f"SELECT * FROM games WHERE season_id = ? AND week = ? AND {_UNPLAYED}", (season_id, next_week)):
            upcoming[g["game_id"]] = g
    # Bowl and playoff weeks sit apart, so a dated postseason game counts while it is close to football's clock.
    window_start = _parse_utc(now)
    window_added = False
    if window_start is not None:
        first = window_start.astimezone(_EASTERN).date()
        last = (first + timedelta(days=POSTSEASON_WINDOW_DAYS)).isoformat()
        for g in con.execute(f"SELECT * FROM games WHERE season_id = ? AND postseason = 1 AND {_UNPLAYED}", (season_id,)):
            day = _eastern_day(g)
            if g["game_id"] not in upcoming and day and first.isoformat() <= day <= last:
                upcoming[g["game_id"]] = g
                window_added = True
    guide.upcoming = _ranked(list(upcoming.values()), "bev")
    parts = [f"Week {next_week}"] if next_week is not None and any(g["week"] == next_week for g in guide.upcoming) else []
    if window_added:
        parts.append(f"bowl and playoff games through {_day_text(last)}")
    dates = _days_text([_eastern_day(g) for g in guide.upcoming])
    guide.upcoming_label = " · ".join(filter(None, [" plus ".join(parts), dates]))

    row = con.execute(f"SELECT MAX(week) FROM games WHERE season_id = ? AND {_FINAL}", (season_id,)).fetchone()
    if row[0] is not None:
        week = int(row[0])
        guide.recent = _ranked(
            con.execute(f"SELECT * FROM games WHERE season_id = ? AND week = ? AND {_FINAL}", (season_id, week)).fetchall(),
            "aev",
        )
        guide.recent_label = " · ".join(filter(None, [f"Week {week}", _days_text([_eastern_day(g) for g in guide.recent])]))
    guide.ranks = _ranks_at(con, cp["checkpoint_id"] if cp else None)
    guide.links, guide.marks = _season_team_directory(con, season_id)
    return guide


def _basketball_guide(con: sqlite3.Connection, sport: sqlite3.Row) -> _Guide | None:
    season = con.execute(
        "SELECT * FROM seasons WHERE sport_id = ? AND is_ranked = 1 ORDER BY year = ? DESC, year DESC LIMIT 1",
        (sport["sport_id"], sport["current_season"]),
    ).fetchone()
    if season is None:
        return None
    season_id = int(season["season_id"])
    cp = con.execute(
        "SELECT checkpoint_id, cutoff_utc, updated_at FROM checkpoints WHERE season_id = ? "
        "ORDER BY code = 'LIVE' DESC, sort_order DESC LIMIT 1",
        (season_id,),
    ).fetchone()
    cutoff = next((v for v in ((cp["cutoff_utc"], cp["updated_at"]) if cp else ()) if _parse_utc(v)), None)
    cutoff = cutoff or next((v for v in (season["updated_at"], sport["updated_at"]) if _parse_utc(v)), "")
    guide = _Guide("cbb", int(season["year"]), bool(season["has_excitement"]), _updated_time(cutoff, "Updated") if cutoff else "")
    stamp = _parse_utc(cutoff)
    if stamp is None:
        return guide
    today = stamp.astimezone(_EASTERN).date().isoformat()

    # Two Eastern dates with games still to start; a holiday break simply pushes them later.
    unplayed = f"season_id = ? AND {_UNPLAYED} AND game_date >= ? AND (date_only OR start_utc > ?)"
    days = [r[0] for r in con.execute(
        f"SELECT DISTINCT game_date FROM games WHERE {unplayed} ORDER BY game_date LIMIT 2", (season_id, today, cutoff),
    )]
    if days:
        guide.upcoming = _ranked(con.execute(
            f"SELECT * FROM games WHERE {unplayed} AND game_date IN ({','.join('?' * len(days))})",
            (season_id, today, cutoff, *days),
        ).fetchall(), "bev")
        guide.upcoming_label = _days_text(days)

    finished = [r[0] for r in con.execute(
        f"SELECT DISTINCT game_date FROM games WHERE season_id = ? AND {_FINAL} AND game_date != '' AND game_date <= ? "
        "ORDER BY game_date DESC LIMIT 2",
        (season_id, today),
    )]
    if finished:
        guide.recent = _ranked(con.execute(
            f"SELECT * FROM games WHERE season_id = ? AND {_FINAL} AND game_date IN ({','.join('?' * len(finished))})",
            (season_id, *finished),
        ).fetchall(), "aev")
        guide.recent_label = _days_text(finished) + (" (so far)" if today in finished and today in days else "")
    guide.ranks = _ranks_at(con, cp["checkpoint_id"] if cp else None)
    guide.links, guide.marks = _season_team_directory(con, season_id)
    return guide


def _matchup(guide: _Guide, game: sqlite3.Row, *, ranks: dict[str, int]) -> str:
    def team(name: str) -> str:
        prefix = f"#{ranks[name]} " if name in ranks else ""
        return prefix + _team_label(name, guide.links.get(name), guide.marks.get(name))

    site = "vs" if game["neutral_site"] else "at"
    return f'{team(game["away_school"])} <span class="watch-at">{site}</span> {team(game["home_school"])}'


def _card_cell(guide: _Guide, game: sqlite3.Row) -> str:
    path = game_card_path(game, guide.slug, guide.year)
    if not path:
        return "<td>&mdash;</td>"
    label = escape(f"Game card: {game['away_school']} at {game['home_school']}", quote=True)
    return f'<td><a href="{escape(path, quote=True)}" aria-label="{label}">Card</a></td>'


def _count_text(shown: int, total: int, metric: str) -> str:
    if total > shown:
        return f"Top {shown} of {total} games by {metric}"
    return f"{total} game{'s' if total != 1 else ''} by {metric}"


def _upcoming_html(guide: _Guide) -> str:
    rows = "".join(
        f"<tr><td>{escape(_when(g))}</td><th scope=\"row\">{_matchup(guide, g, ranks=guide.ranks)}</th>"
        f'<td class="num">{_game_bev_aev_cells(g, guide.slug)[0]}</td>{_card_cell(guide, g)}</tr>'
        for g in guide.upcoming[:LIST_LIMIT]
    )
    shown = min(len(guide.upcoming), LIST_LIMIT)
    return (
        f'<h3>Up next</h3><p class="watch-window">{escape(guide.upcoming_label)} · '
        f'{_count_text(shown, len(guide.upcoming), "BEV")}</p>'
        '<div class="table-scroll" tabindex="0"><table class="watch-table"><thead><tr>'
        '<th scope="col">Start</th><th scope="col">Matchup</th><th scope="col">BEV</th><th scope="col">Card</th>'
        f"</tr></thead><tbody>{rows}</tbody></table></div>"
    )


def _recent_html(guide: _Guide) -> str:
    # Ranks after these games would hint at the results, so finals show none.
    rows = "".join(
        f"<tr><td>{escape(_when(g))}</td><th scope=\"row\">{_matchup(guide, g, ranks={})}</th>"
        f'<td class="num">{_game_bev_aev_cells(g, guide.slug)[1]}</td>'
        f'<td><details class="watch-score"><summary>Show</summary>{_game_score(g)}</details></td>'
        f"{_card_cell(guide, g)}</tr>"
        for g in guide.recent[:LIST_LIMIT]
    )
    shown = min(len(guide.recent), LIST_LIMIT)
    return (
        f'<h3>Recent finals</h3><p class="watch-window">{escape(guide.recent_label)} · '
        f'{_count_text(shown, len(guide.recent), "AEV")}</p>'
        '<div class="table-scroll" tabindex="0"><table class="watch-table"><thead><tr>'
        '<th scope="col">Start</th><th scope="col">Matchup</th><th scope="col">AEV</th>'
        '<th scope="col">Score <span class="watch-at">(away–home)</span></th><th scope="col">Card</th>'
        f"</tr></thead><tbody>{rows}</tbody></table></div>"
    )


_OFFSEASON = (
    '<p class="watch-note">No games are scheduled or recently final. Relive the best games instead: '
    '<a href="/excitement/aev">all-time AEV leaders</a> · <a href="/excitement/bev">all-time BEV leaders</a>.</p>'
)


def _sport_html(slug: str, guide: _Guide | None) -> str:
    heading = f'<h2 id="watch-{slug}"><a href="/{slug}">{_SPORT_NAMES[slug]}</a></h2>'
    if guide is None or not (guide.upcoming or guide.recent):
        updated = f'<p class="watch-window">{guide.updated_html}</p>' if guide and guide.updated_html else ""
        return f'<section class="watch-sport" aria-labelledby="watch-{slug}">{heading}{updated}{_OFFSEASON}</section>'
    parts = [heading, f'<p class="watch-window">{guide.updated_html}</p>' if guide.updated_html else ""]
    parts.append(_upcoming_html(guide) if guide.upcoming else '<h3>Up next</h3><p class="watch-note">No games scheduled yet.</p>')
    parts.append(_recent_html(guide) if guide.recent else '<h3>Recent finals</h3><p class="watch-note">No finals yet.</p>')
    if guide.has_excitement:
        parts.append(f'<p class="watch-more"><a href="{_excitement_url(slug, guide.year)}">Every game this season by BEV and AEV</a></p>')
    return f'<section class="watch-sport" aria-labelledby="watch-{slug}">{"".join(parts)}</section>'


def render_watch(con: sqlite3.Connection) -> str:
    """Render /watch: upcoming games by BEV and recent finals by AEV for each sport."""
    sports = {row["slug"]: row for row in con.execute("SELECT * FROM sports WHERE slug IN ('cfb', 'cbb')")}
    builders = {"cfb": _football_guide, "cbb": _basketball_guide}
    sections = "".join(_sport_html(slug, builders[slug](con, sports[slug])) for slug in ("cfb", "cbb") if slug in sports)
    if not sections:
        sections = _OFFSEASON
    body = (
        '<div class="watch-guide"><h1>Watch guide</h1>'
        "<p>What to watch next and what you missed. Upcoming games are ranked by BEV, the pregame excitement "
        "forecast. Recent finals are ranked by AEV, how exciting each game turned out. "
        '<a href="/excitement/grades">Letter grade scale</a>.</p>'
        f"<p>Scores stay hidden until you open them. Each list shows at most {LIST_LIMIT} games.</p>"
        '<label class="watch-reveal" hidden><input type="checkbox"> Show every score</label>'
        f'<div class="watch-sports">{sections}</div></div>'
    )
    return _layout(
        con, "Watch guide: games to watch and recent finals | SportsRank", body,
        active="watch", body_class="", canonical_path="/watch",
        description="The most exciting upcoming college football and men’s basketball games by BEV, "
                    "and the best recent finals by AEV, with scores hidden until you reveal them.",
    )


def _checkpoint_date(value: str) -> str:
    """The checkpoint's calendar date as the sport home pages print it."""
    stamp = _parse_utc(value)
    if stamp is None:
        return ""
    day = stamp.astimezone(timezone.utc).date() if len(value) > 10 else date.fromisoformat(value)
    return f'<time datetime="{day.isoformat()}">{_MONTHS[day.month - 1]} {day.day}, {day.year}</time>'


def _strip_card(con: sqlite3.Connection, sport: sqlite3.Row) -> str:
    slug = sport["slug"]
    season = con.execute(
        "SELECT * FROM seasons WHERE sport_id = ? AND is_ranked = 1 ORDER BY year DESC LIMIT 1", (sport["sport_id"],)
    ).fetchone()
    if season is None:
        return ""
    cp = con.execute(
        "SELECT checkpoint_id, label, cutoff_utc, updated_at FROM checkpoints WHERE season_id = ? "
        "ORDER BY sort_order DESC LIMIT 1",
        (season["season_id"],),
    ).fetchone()
    if cp is None:
        return ""
    year = int(season["year"])
    when = _checkpoint_date(cp["cutoff_utc"] or cp["updated_at"] or season["updated_at"])
    items = "".join(
        f'<li><span class="num">{r["rank"]}</span> '
        f'{_team_label(r["canonical_name"], f"/{slug}/teams/{r["slug"]}/{year}", r["mark_path"])} '
        f'<span class="num">{format_rating(r["rating"])}</span></li>'
        for r in con.execute(
            "SELECT r.rank, r.rating, p.slug, p.canonical_name, p.mark_path FROM rankings r "
            "JOIN programs p USING(program_id) WHERE r.checkpoint_id = ? ORDER BY r.rank, p.canonical_name LIMIT 3",
            (cp["checkpoint_id"],),
        )
    )
    edition = " · ".join(filter(None, [escape(season["label"]), escape(cp["label"]), when]))
    return (
        f'<section class="watch-card" aria-labelledby="strip-{slug}">'
        f'<h2 id="strip-{slug}"><a href="/{slug}">{_SPORT_NAMES[slug]}</a></h2>'
        f'<p class="watch-window">{edition}</p><ol>{items}</ol>'
        f'<p><a href="/{slug}">Full rankings</a> · <a href="/watch">What to watch</a></p></section>'
    )


def home_strip_html(con: sqlite3.Connection) -> str:
    """Each sport's current top three for the root page; empty unless both sports have rankings."""
    sports = con.execute("SELECT * FROM sports WHERE slug IN ('cfb', 'cbb') ORDER BY slug = 'cbb', slug").fetchall()
    cards = [card for card in (_strip_card(con, sport) for sport in sports) if card]
    if len(cards) < 2:
        return ""
    return f'<div class="watch-strip">{"".join(cards)}</div>'
