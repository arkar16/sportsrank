"""Cross-sport watch guide at /watch.

Every window is measured from the data's own clock, never the wall clock, so the
same database always renders the same bytes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from html import escape
import sqlite3
from zoneinfo import ZoneInfo

from .render import (
    _MONTHS,
    _excitement_url,
    _game_bev_aev_cells,
    _game_score,
    _layout,
    _provisional_lines,
    _season_team_directory,
    _team_label,
    _updated_time,
    _win_probability,
    football_next_week,
    game_card_path,
)
from .render_chaos import week_chaos_badge

_EASTERN = ZoneInfo("America/New_York")
# Each list shows at most this many games; a basketball Saturday alone can have 150.
LIST_LIMIT = 15
# Bowl and playoff games this many days past football's update join the upcoming list, and a
# finished season keeps its last finals on the page for this many days past its newest one.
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
    season_label: str = ""
    # The season has its FINAL ranking and nothing left to play.
    complete: bool = False
    upcoming: list[sqlite3.Row] = field(default_factory=list)
    upcoming_label: str = ""
    recent: list[sqlite3.Row] = field(default_factory=list)
    recent_label: str = ""
    chaos: str = ""
    ranks: dict[str, int] = field(default_factory=dict)
    links: dict[str, str] = field(default_factory=dict)
    marks: dict[str, str] = field(default_factory=dict)
    provisional: dict[int, str] = field(default_factory=dict)

    def card_path(self, game: sqlite3.Row) -> str:
        return game_card_path(game, self.slug, self.year, provisional=game["game_id"] in self.provisional)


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


def _list_days(games: list[sqlite3.Row]) -> str:
    """The dates a list covers, or '' unless every game in it has one: a few dated rows would misstate the rest."""
    days = [_eastern_day(g) for g in games]
    return _days_text(days) if days and all(days) else ""


def _sentence_case(text: str) -> str:
    return text[:1].upper() + text[1:]


def _reference_time(sports: list[sqlite3.Row]) -> datetime | None:
    """The database's own clock: the newest valid update across the sports."""
    return max(filter(None, (_parse_utc(row["updated_at"]) for row in sports)), default=None)


def _retire_finished_season(
    con: sqlite3.Connection, guide: _Guide, season_id: int, cp: sqlite3.Row | None, reference: datetime | None,
) -> None:
    """A season with its FINAL ranking and nothing left to play keeps its last finals only for a while."""
    if cp is None or cp["code"] != "FINAL" or guide.upcoming:
        return
    guide.complete = True
    if reference is None or not guide.recent:
        return
    days = [_eastern_day(g) for g in con.execute(
        f"SELECT start_utc, game_date, date_only FROM games WHERE season_id = ? AND {_FINAL}", (season_id,),
    )]
    newest = max(filter(None, days), default="")
    if not newest:
        # No final carries a date, so the FINAL ranking's own time stands in.
        stamp = next(filter(None, (_parse_utc(cp["cutoff_utc"]), _parse_utc(cp["updated_at"]))), None)
        newest = stamp.astimezone(_EASTERN).date().isoformat() if stamp else ""
    if newest and (reference.astimezone(_EASTERN).date() - date.fromisoformat(newest)).days > POSTSEASON_WINDOW_DAYS:
        guide.recent, guide.recent_label = [], ""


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


def _football_guide(con: sqlite3.Connection, sport: sqlite3.Row, reference: datetime | None) -> _Guide | None:
    season = con.execute(
        "SELECT * FROM seasons WHERE sport_id = ? AND is_ranked = 1 ORDER BY year DESC LIMIT 1", (sport["sport_id"],)
    ).fetchone()
    if season is None:
        return None
    season_id = int(season["season_id"])
    cp = con.execute(
        "SELECT checkpoint_id, code, cutoff_utc, updated_at FROM checkpoints WHERE season_id = ? "
        "ORDER BY sort_order DESC LIMIT 1",
        (season_id,),
    ).fetchone()
    now = sport["updated_at"] or season["updated_at"]
    guide = _Guide("cfb", int(season["year"]), bool(season["has_excitement"]), _updated_time(now, "Updated") if now else "",
                   season_label=season["label"])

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
    if any(g["home_handicap"] is None for g in guide.upcoming):
        guide.provisional = _provisional_lines(con, season_id)
    parts = [f"Week {next_week}"] if next_week is not None and any(g["week"] == next_week for g in guide.upcoming) else []
    if window_added:
        parts.append(f"bowl and playoff games through {_day_text(last)}")
    guide.upcoming_label = _sentence_case(" · ".join(filter(None, [" plus ".join(parts), _list_days(guide.upcoming)])))

    row = con.execute(f"SELECT MAX(week) FROM games WHERE season_id = ? AND {_FINAL}", (season_id,)).fetchone()
    if row[0] is not None:
        week = int(row[0])
        guide.recent = _ranked(
            con.execute(f"SELECT * FROM games WHERE season_id = ? AND week = ? AND {_FINAL}", (season_id, week)).fetchall(),
            "aev",
        )
        guide.recent_label = " · ".join(filter(None, [f"Week {week}", _list_days(guide.recent)]))
    _retire_finished_season(con, guide, season_id, cp, reference)
    guide.ranks = _ranks_at(con, cp["checkpoint_id"] if cp else None)
    guide.links, guide.marks = _season_team_directory(con, season_id)
    return guide


def _basketball_guide(con: sqlite3.Connection, sport: sqlite3.Row, reference: datetime | None) -> _Guide | None:
    season = con.execute(
        "SELECT * FROM seasons WHERE sport_id = ? AND is_ranked = 1 ORDER BY year = ? DESC, year DESC LIMIT 1",
        (sport["sport_id"], sport["current_season"]),
    ).fetchone()
    if season is None:
        return None
    season_id = int(season["season_id"])
    # FINAL (9999) outranks LIVE (9990), so a finished season reaches its title game.
    cp = con.execute(
        "SELECT checkpoint_id, code, cutoff_utc, updated_at FROM checkpoints WHERE season_id = ? "
        "ORDER BY sort_order DESC LIMIT 1",
        (season_id,),
    ).fetchone()
    cutoff = next((v for v in ((cp["cutoff_utc"], cp["updated_at"]) if cp else ()) if _parse_utc(v)), None)
    cutoff = cutoff or next((v for v in (season["updated_at"], sport["updated_at"]) if _parse_utc(v)), "")
    guide = _Guide("cbb", int(season["year"]), bool(season["has_excitement"]), _updated_time(cutoff, "Updated") if cutoff else "",
                   season_label=season["label"])
    stamp = _parse_utc(cutoff)
    if stamp is None:
        return guide
    today = stamp.astimezone(_EASTERN).date().isoformat()

    # Two Eastern dates with games still to start; a holiday break simply pushes them later.
    unplayed = f"season_id = ? AND {_UNPLAYED} AND game_date >= ? AND (date_only OR julianday(start_utc) > julianday(?))"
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
    _retire_finished_season(con, guide, season_id, cp, reference)
    guide.ranks = _ranks_at(con, cp["checkpoint_id"] if cp else None)
    guide.links, guide.marks = _season_team_directory(con, season_id)
    return guide


def _site(game: sqlite3.Row) -> str:
    return "vs" if game["neutral_site"] else "at"


def _matchup_text(game: sqlite3.Row) -> str:
    """The matchup as plain words, for accessible names."""
    return f"{game['away_school']} {_site(game)} {game['home_school']}"


def _matchup(guide: _Guide, game: sqlite3.Row, *, ranks: dict[str, int]) -> str:
    def team(name: str) -> str:
        prefix = f"#{ranks[name]} " if name in ranks else ""
        label = _team_label(name, guide.links.get(name), guide.marks.get(name))
        return f'<span class="watch-team">{prefix}{label}</span>'

    return f'{team(game["away_school"])} <span class="watch-at">{_site(game)}</span> {team(game["home_school"])}'


def _card_cell(guide: _Guide, game: sqlite3.Row) -> str:
    path = guide.card_path(game)
    if not path:
        return "<td>&mdash;</td>"
    label = escape(f"Game card: {_matchup_text(game)}", quote=True)
    return f'<td><a href="{escape(path, quote=True)}" aria-label="{label}">Card</a></td>'


def _count_text(shown: int, total: int, metric: str) -> str:
    if total > shown:
        return f"Top {shown} of {total} games by {metric}"
    return f"{total} game{'s' if total != 1 else ''} by {metric}"


def _table_open(guide: _Guide, list_name: str) -> str:
    label = escape(f"{_SPORT_NAMES[guide.slug]}: {list_name}", quote=True)
    return f'<div class="table-scroll" role="region" aria-label="{label}" tabindex="0"><table class="watch-table">'


def _upcoming_html(guide: _Guide) -> str:
    rows = "".join(
        f"<tr><td>{escape(_when(g))}</td><th scope=\"row\">{_matchup(guide, g, ranks=guide.ranks)}</th>"
        f'<td class="num" data-label="BEV">{_game_bev_aev_cells(g, guide.slug)[0]}</td>{_card_cell(guide, g)}</tr>'
        for g in guide.upcoming[:LIST_LIMIT]
    )
    shown = min(len(guide.upcoming), LIST_LIMIT)
    return (
        f'<h3>Up next</h3><p class="watch-window">{escape(guide.upcoming_label)} · '
        f'{_count_text(shown, len(guide.upcoming), "BEV")}</p>'
        f'{_table_open(guide, "up next")}<thead><tr>'
        '<th scope="col">Start</th><th scope="col">Matchup</th><th scope="col">BEV</th><th scope="col">Card</th>'
        f"</tr></thead><tbody>{rows}</tbody></table></div>"
    )


def _recent_html(guide: _Guide) -> str:
    shown = guide.recent[:LIST_LIMIT]
    # Ranks after these games would hint at the results, so finals show none.
    rows = "".join(
        f"<tr><td>{escape(_when(g))}</td><th scope=\"row\">{_matchup(guide, g, ranks={})}</th>"
        f'<td class="num" data-label="AEV">{_game_bev_aev_cells(g, guide.slug)[1]}</td>'
        f'<td data-label="Score (away–home)"><details class="watch-score"><summary aria-label="{escape("Show score: " + _matchup_text(g), quote=True)}">'
        f"Show</summary>{_game_score(g)}</details></td>"
        f"{_card_cell(guide, g)}</tr>"
        for g in shown
    )
    return (
        f'<h3>Recent finals</h3><p class="watch-window">{escape(guide.recent_label)} · '
        f'{_count_text(len(shown), len(guide.recent), "AEV")}</p>{guide.chaos}'
        f'{_table_open(guide, "recent finals")}<thead><tr>'
        '<th scope="col">Start</th><th scope="col">Matchup</th><th scope="col">AEV</th>'
        '<th scope="col">Score <span class="watch-at">(away–home)</span></th><th scope="col">Card</th>'
        f"</tr></thead><tbody>{rows}</tbody></table></div>"
    )


_OFFSEASON = (
    '<p class="watch-note">No games are scheduled or recently final. Relive the best games instead: '
    '<a href="/excitement/aev">all-time AEV leaders</a> · <a href="/excitement/bev">all-time BEV leaders</a>.</p>'
)


_UPSET_WATCH_LIMIT = 5
_UPSET_MAX_WIN_PROB = 0.75
_UPSET_MIN_RANK_GAP = 15


def format_issued_spread(game: sqlite3.Row) -> str:
    """Format issued games.home_handicap only; never reads provisional_spreads."""
    raw = game["home_handicap"]
    if raw is None:
        return ""
    try:
        handicap = Decimal(str(raw))
    except Exception:
        return ""
    if not handicap.is_finite():
        return ""
    if handicap == 0:
        return "Pick’em"
    if handicap < 0:
        return f"{game['home_school']} {format(handicap.normalize(), '+f')}"
    return f"{game['away_school']} {format(handicap.copy_negate().normalize(), '+f')}"


def _upset_watch_html(guide: _Guide) -> str:
    """Upcoming games where a Top-25 team faces an unranked or much lower-ranked threat."""
    candidates: list[tuple[float, int, str, str, int, sqlite3.Row, str, str]] = []
    for g in guide.upcoming:
        line = format_issued_spread(g)
        if not line:
            continue
        handicap = Decimal(str(g["home_handicap"]))
        home, away = g["home_school"], g["away_school"]
        home_rank = guide.ranks.get(home)
        away_rank = guide.ranks.get(away)
        if home_rank is None and away_rank is None:
            continue
        if home_rank is not None and (away_rank is None or home_rank < away_rank):
            top_is_home, top_rank, opp_rank = True, home_rank, away_rank
        else:
            top_is_home, top_rank, opp_rank = False, int(away_rank), home_rank
        if opp_rank is not None and (opp_rank - top_rank) < _UPSET_MIN_RANK_GAP:
            continue
        top_margin = -float(handicap) if top_is_home else float(handicap)
        win_prob = _win_probability(top_margin, sport_slug=guide.slug)
        if win_prob > _UPSET_MAX_WIN_PROB:
            continue
        top_name = home if top_is_home else away
        prob_text = f"#{top_rank} {top_name} {win_prob * 100:.0f}%"
        candidates.append((
            win_prob, top_rank, _eastern_day(g) or "9999", g["start_utc"], int(g["game_id"]), g, line, prob_text,
        ))
    if not candidates:
        return ""
    candidates.sort(key=lambda c: (c[0], c[1], c[2], c[3], c[4]))
    shown = candidates[:_UPSET_WATCH_LIMIT]
    rows = "".join(
        f"<tr><td>{escape(_when(g))}</td><th scope=\"row\">{_matchup(guide, g, ranks=guide.ranks)}</th>"
        f'<td data-label="CORS line">{escape(line)}</td>'
        f'<td class="num" data-label="Win chance">{escape(prob_text)}</td>{_card_cell(guide, g)}</tr>'
        for _, _, _, _, _, g, line, prob_text in shown
    )
    return (
        '<h3>Upset watch</h3>'
        '<p class="watch-window">Top-25 teams facing unranked or lower-ranked opponents with &le;75% CORS win chance.</p>'
        f'{_table_open(guide, "upset watch")}<thead><tr>'
        '<th scope="col">Start</th><th scope="col">Matchup</th><th scope="col">CORS line</th>'
        '<th scope="col" class="num">Win chance</th><th scope="col">Card</th>'
        f"</tr></thead><tbody>{rows}</tbody></table></div>"
    )


def _sport_html(slug: str, guide: _Guide | None) -> str:
    heading = f'<h2 id="watch-{slug}"><a href="/{slug}">{_SPORT_NAMES[slug]}</a></h2>'
    if guide is None or not (guide.upcoming or guide.recent):
        updated = f'<p class="watch-window">{guide.updated_html}</p>' if guide and guide.updated_html else ""
        return f'<section class="watch-sport" aria-labelledby="watch-{slug}">{heading}{updated}{_OFFSEASON}</section>'
    parts = [heading, f'<p class="watch-window">{guide.updated_html}</p>' if guide.updated_html else ""]
    if guide.upcoming:
        parts.append(_upcoming_html(guide))
        upsets = _upset_watch_html(guide)
        if upsets:
            parts.append(upsets)
    else:
        empty = f"The {escape(guide.season_label)} season is complete." if guide.complete else "No games scheduled yet."
        parts.append(f'<h3>Up next</h3><p class="watch-note">{empty}</p>')
    parts.append(_recent_html(guide) if guide.recent else '<h3>Recent finals</h3><p class="watch-note">No finals yet.</p>')
    if guide.has_excitement:
        parts.append(f'<p class="watch-more"><a href="{_excitement_url(slug, guide.year)}">Every game this season by BEV and AEV</a></p>')
    if slug == "cbb" and not guide.complete:
        parts.append(f'<p class="watch-more"><a href="/cbb/bubble">{guide.year} Bubble Watch</a></p>')
    return f'<section class="watch-sport" aria-labelledby="watch-{slug}">{"".join(parts)}</section>'


def _watch_description(guides: dict) -> str:
    upcoming = sum(len(g.upcoming) for g in guides.values() if g)
    recent = sum(len(g.recent) for g in guides.values() if g)
    if not (upcoming or recent):
        return ("What to watch in college football and men’s basketball: upcoming games by pregame appeal (BEV) "
                "and recent finals by game drama (AEV).")
    parts = []
    if upcoming:
        parts.append(f"{upcoming} upcoming game{'s' if upcoming != 1 else ''} by pregame appeal (BEV)")
    if recent:
        parts.append(f"{recent} recent final{'s' if recent != 1 else ''} by game drama (AEV), scores hidden")
    return "What to watch in college football and men’s basketball: " + " and ".join(parts) + "."


def render_watch(con: sqlite3.Connection) -> str:
    """Render /watch: upcoming games by BEV and recent finals by AEV for each sport."""
    sports = {row["slug"]: row for row in con.execute("SELECT * FROM sports WHERE slug IN ('cfb', 'cbb')")}
    reference = _reference_time(list(sports.values()))
    builders = {"cfb": _football_guide, "cbb": _basketball_guide}
    guides = {slug: builders[slug](con, sports[slug], reference) for slug in ("cfb", "cbb") if slug in sports}
    for slug, guide in guides.items():
        # The newest week in the list with enough games to say something without giving a result away.
        weeks = sorted({g["week"] for g in guide.recent}, reverse=True) if guide else []
        guide_notes = (week_chaos_badge(con, slug, guide.year, week, hide_results=True) for week in weeks)
        if note := next(filter(None, guide_notes), None):
            guide.chaos = note
    sections = "".join(_sport_html(slug, guide) for slug, guide in guides.items()) or _OFFSEASON
    has_finals = any(guide and guide.recent for guide in guides.values())
    reveal = (
        "<p>Scores stay hidden until you open them. "
        if has_finals else "<p>"
    ) + f"Each list shows at most {LIST_LIMIT} games.</p>"
    if has_finals:
        reveal += '<label class="watch-reveal" hidden><input type="checkbox"> Show every score</label>'
    body = (
        '<div class="watch-guide"><h1>Watch guide</h1>'
        "<p>What to watch next and what you missed. Upcoming games are ranked by BEV, the pregame excitement "
        "forecast. Recent finals are ranked by AEV, how exciting each game turned out. "
        '<a href="/excitement/grades">Letter grade scale</a> · '
        '<a href="/excitement/hype-vs-reality">Hype vs. Reality</a>.</p>'
        f'{reveal}<div class="watch-sports">{sections}</div></div>'
    )
    return _layout(
        con, "Watch guide: games to watch and recent finals | SportsRank", body,
        active="watch", body_class="", canonical_path="/watch",
        # Counts only: this page hides results until a reader opens them.
        description=_watch_description(guides),
    )
