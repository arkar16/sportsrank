"""ESPN-style animated front-page scoreboard ticker for / (pure HTML + CSS).

Every window is measured from the database's own clock (reusing web.render_watch
guides) so the same database always renders the same bytes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from html import escape
import sqlite3

from .render import _MONTHS
from .render_excitement import LETTERS, graded_number, letter_grade
from .render_watch import (
    _EASTERN,
    _FINAL,
    _Guide,
    _basketball_guide,
    _eastern_day,
    _football_guide,
    _parse_utc,
    _ranked,
    _reference_time,
    _site,
    _when,
    format_issued_spread,
)

_TAB_LIMIT = 16
_PER_SPORT_LIMIT = 8
_MIN_MARQUEE_CARDS = 6
_SPORT_TAGS = {"cfb": "CFB", "cbb": "CBB"}
_GRADE_RANK = {letter: idx for idx, letter in enumerate(LETTERS)}
_TOP_DIVISIONS = {"cfb": frozenset({"", "fbs"}), "cbb": frozenset({"", "d1"})}
_BLOWOUT_SPREAD = 25.0
_LOW_BEV_CUTOFF = 25.0


@dataclass(frozen=True)
class _TickerCard:
    slug: str
    year: int
    game_id: int
    kind: str  # "upcoming" | "final"
    site: str  # "at" | "vs"
    day: str
    grade_index: int
    metric_value: float
    ranked_game: bool
    href: str
    status: str
    away_html: str
    home_html: str
    context_html: str


def _grade_index(slug: str, metric: str, value: float | None) -> int:
    if value is None:
        return -1
    try:
        return _GRADE_RANK[letter_grade(slug, metric, f"{float(value):.1f}")]
    except ValueError:
        return -1


def _format_grade(slug: str, metric: str, value: float | None) -> str:
    if value is None:
        return ""
    try:
        return f"{metric} {graded_number(slug, metric, f'{float(value):.1f}')}"
    except ValueError:
        return ""


def _team_with_rank(name: str, ranks: dict[str, int]) -> str:
    prefix = f'<span class="ticker-rank">#{ranks[name]}</span> ' if name in ranks else ""
    return f"{prefix}{escape(name)}"


def _filter_upcoming(rows: list[sqlite3.Row], reference: datetime | None) -> list[sqlite3.Row]:
    """Drop scheduled games whose known start time is already before the page's reference clock."""
    if reference is None:
        return list(rows)
    kept: list[sqlite3.Row] = []
    for g in rows:
        start = _parse_utc(g["start_utc"])
        if start is not None and not g["date_only"] and start < reference:
            continue
        kept.append(g)
    return kept


def _is_non_top_division(slug: str, game: sqlite3.Row) -> bool:
    """Return True when either team carries a lower-division/non-D1 marker."""
    allowed = _TOP_DIVISIONS.get(slug, frozenset({""}))
    home_div = (game["home_division"] or "").strip().casefold()
    away_div = (game["away_division"] or "").strip().casefold()
    return home_div not in allowed or away_div not in allowed


def _abs_spread(game: sqlite3.Row) -> float | None:
    raw = game["home_handicap"]
    if raw is None:
        return None
    try:
        val = abs(float(raw))
    except (TypeError, ValueError):
        return None
    return val if val == val else None


def _is_lopsided_low_bev(game: sqlite3.Row) -> bool:
    """Flag extreme lopsided blowouts (spread > 25 pts) paired with low pregame excitement."""
    spread = _abs_spread(game)
    if spread is None or spread <= _BLOWOUT_SPREAD:
        return False
    bev = game["bev"]
    return bev is None or float(bev) < _LOW_BEV_CUTOFF


def _filter_quality_upcoming(slug: str, rows: list[sqlite3.Row]) -> list[sqlite3.Row]:
    """Deprioritize non-D1/FCS opponents and lopsided low-BEV blowouts when better matchups exist.

    Falls back gracefully (competitive D-I -> all D-I -> all rows) so tiny fixtures
    with only non-D1 or lopsided games still render cleanly.
    """
    if not rows:
        return []
    top_div = [g for g in rows if not _is_non_top_division(slug, g)]
    if not top_div:
        return list(rows)
    competitive = [g for g in top_div if not _is_lopsided_low_bev(g)]
    return competitive if competitive else top_div


def _prefer_top_division(slug: str, rows: list[sqlite3.Row]) -> list[sqlite3.Row]:
    top_div = [g for g in rows if not _is_non_top_division(slug, g)]
    return top_div if top_div else list(rows)


def _upcoming_card(guide: _Guide, game: sqlite3.Row) -> _TickerCard:
    slug = guide.slug
    away = game["away_school"]
    home = game["home_school"]
    bev = game["bev"]
    grade_idx = _grade_index(slug, "BEV", bev)
    href = guide.card_path(game) or "/watch"
    parts = [p for p in (_format_grade(slug, "BEV", bev), format_issued_spread(game)) if p]
    return _TickerCard(
        slug=slug,
        year=guide.year,
        game_id=int(game["game_id"]),
        kind="upcoming",
        site=_site(game),
        day=_eastern_day(game),
        grade_index=grade_idx,
        metric_value=float(bev) if bev is not None else -1.0,
        ranked_game=(away in guide.ranks or home in guide.ranks),
        href=href,
        status=_when(game),
        away_html=_team_with_rank(away, guide.ranks),
        home_html=_team_with_rank(home, guide.ranks),
        context_html=" &middot; ".join(escape(p) for p in parts) if parts else escape("Watch guide"),
    )


def _final_context(
    slug: str,
    game: sqlite3.Row,
    upset_by_game: dict[int, float],
) -> str:
    parts: list[str] = []
    aev_text = _format_grade(slug, "AEV", game["aev"])
    if aev_text:
        parts.append(aev_text)

    away_score, home_score = int(game["away_score"]), int(game["home_score"])
    upset = upset_by_game.get(int(game["game_id"]))
    if upset is not None and upset >= 7.0:
        parts.append(f"Upset ({upset:.1f} pt dog)")
    else:
        if home_score > away_score and game["home_cors_delta"] is not None:
            delta = float(game["home_cors_delta"])
            if delta > 0:
                parts.append(f"{game['home_school']} +{delta:.2f} CORS")
        elif away_score > home_score and game["away_cors_delta"] is not None:
            delta = float(game["away_cors_delta"])
            if delta > 0:
                parts.append(f"{game['away_school']} +{delta:.2f} CORS")
    return " &middot; ".join(escape(p) for p in parts) if parts else "Final"


def _final_card(
    guide: _Guide,
    game: sqlite3.Row,
    upset_by_game: dict[int, float],
) -> _TickerCard:
    slug = guide.slug
    away = game["away_school"]
    home = game["home_school"]
    away_score, home_score = int(game["away_score"]), int(game["home_score"])
    aev = game["aev"]
    grade_idx = _grade_index(slug, "AEV", aev)
    href = guide.card_path(game) or f"/{slug}"
    away_win = away_score > home_score
    home_win = home_score > away_score
    away_name = _team_with_rank(away, guide.ranks)
    home_name = _team_with_rank(home, guide.ranks)
    away_html = f'<span class="ticker-team{" ticker-win" if away_win else ""}">{away_name} <strong class="num">{away_score}</strong></span>'
    home_html = f'<span class="ticker-team{" ticker-win" if home_win else ""}">{home_name} <strong class="num">{home_score}</strong></span>'
    context_html = _final_context(slug, game, upset_by_game)
    day = _eastern_day(game)
    if day:
        d = date.fromisoformat(day)
        status = f"Final · {_MONTHS[d.month - 1]} {d.day}"
    else:
        status = f"Final · Wk {game['week']}"
    return _TickerCard(
        slug=slug,
        year=guide.year,
        game_id=int(game["game_id"]),
        kind="final",
        site=_site(game),
        day=day,
        grade_index=grade_idx,
        metric_value=float(aev) if aev is not None else -1.0,
        ranked_game=(away in guide.ranks or home in guide.ranks),
        href=href,
        status=status,
        away_html=away_html,
        home_html=home_html,
        context_html=context_html,
    )


def _merge_balanced(
    cfb_cards: list[_TickerCard],
    cbb_cards: list[_TickerCard],
    *,
    prioritize_ranked: bool,
) -> list[_TickerCard]:
    def key(c: _TickerCard) -> tuple:
        return (
            not c.ranked_game if prioritize_ranked else False,
            c.grade_index < 0,
            -c.grade_index,
            -c.metric_value,
            c.slug,
            c.game_id,
        )

    cfb_sorted = sorted(cfb_cards, key=key)
    cbb_sorted = sorted(cbb_cards, key=key)
    if cfb_sorted and cbb_sorted:
        pool = cfb_sorted[:_PER_SPORT_LIMIT] + cbb_sorted[:_PER_SPORT_LIMIT]
        return sorted(pool, key=key)[:_TAB_LIMIT]
    return (cfb_sorted or cbb_sorted)[:_TAB_LIMIT]


def _spotlight_pick(guide: _Guide | None, upcoming_rows: list[sqlite3.Row]) -> _TickerCard | None:
    """Pick the highest-BEV quality upcoming game on the sport's closest slate.

    Non-D1/lower-division mismatches and lopsided low-BEV blowouts are filtered out
    before choosing the closest slate when better matchups exist (falling back cleanly
    if all games are non-D1 or lopsided). Football groups Friday/Saturday games into
    one week, so we pick the highest-BEV game in the earliest upcoming week. Basketball
    plays daily, so we pick the highest-BEV game on the closest upcoming Eastern date.
    """
    if guide is None or not upcoming_rows:
        return None
    candidates = _filter_quality_upcoming(guide.slug, upcoming_rows)
    if guide.slug == "cfb":
        earliest_week = min(int(g["week"]) for g in candidates)
        pool = [g for g in candidates if int(g["week"]) == earliest_week]
    else:
        dated = [g for g in candidates if _eastern_day(g)]
        if dated:
            closest = min(_eastern_day(g) for g in dated)
            pool = [g for g in dated if _eastern_day(g) == closest]
        else:
            pool = list(candidates)
    best = min(
        pool,
        key=lambda g: (
            g["bev"] is None,
            -(float(g["bev"]) if g["bev"] is not None else -1.0),
            not (g["away_school"] in guide.ranks or g["home_school"] in guide.ranks),
            g["start_utc"],
            int(g["game_id"]),
        ),
    )
    return _upcoming_card(guide, best)


def _prioritize_ranked(guide: _Guide, rows: list[sqlite3.Row]) -> list[sqlite3.Row]:
    preferred = _prefer_top_division(guide.slug, rows)
    ranked = [g for g in preferred if g["away_school"] in guide.ranks or g["home_school"] in guide.ranks]
    return ranked if ranked else preferred


def _cbb_past_week_finals(
    con: sqlite3.Connection,
    guide: _Guide,
    season_id: int,
    cutoff_day: str,
) -> list[sqlite3.Row]:
    start_day = (date.fromisoformat(cutoff_day) - timedelta(days=6)).isoformat()
    rows = con.execute(
        f"SELECT * FROM games WHERE season_id = ? AND {_FINAL} AND game_date >= ? AND game_date <= ?",
        (season_id, start_day, cutoff_day),
    ).fetchall()
    return _ranked(_prioritize_ranked(guide, rows), "aev")


def _load_upsets(con: sqlite3.Connection, game_ids: list[int]) -> dict[int, float]:
    if not game_ids:
        return {}
    placeholders = ",".join("?" for _ in game_ids)
    return {
        int(r["game_id"]): float(r["upset"])
        for r in con.execute(
            f"SELECT game_id, upset FROM game_impact WHERE game_id IN ({placeholders}) AND upset IS NOT NULL",
            game_ids,
        )
    }


def _card_html(card: _TickerCard, *, clone: bool = False) -> str:
    tag = _SPORT_TAGS[card.slug]
    if card.kind == "upcoming":
        line = f'{card.away_html} <span class="ticker-sep">{card.site}</span> {card.home_html}'
    else:
        line = f'{card.away_html} <span class="ticker-sep">&middot;</span> {card.home_html}'
    tabindex = ' tabindex="-1"' if clone else ""
    return (
        f'<a class="ticker-item" href="{escape(card.href, quote=True)}"{tabindex}>'
        f'<span class="ticker-head"><span class="ticker-sport ticker-sport-{card.slug}">{tag}</span>'
        f'<span class="ticker-status">{escape(card.status)}</span></span>'
        f'<span class="ticker-matchup">{line}</span>'
        f'<span class="ticker-sub">{card.context_html}</span>'
        "</a>"
    )


def _spotlight_card_html(card: _TickerCard, extra_class: str = "") -> str:
    tag = _SPORT_TAGS[card.slug]
    cls = f"ticker-spotlight {extra_class}".strip()
    return (
        f'<a class="{cls}" href="{escape(card.href, quote=True)}">'
        f'<span class="ticker-spot-kicker">Up next &middot; {tag}</span>'
        f'<span class="ticker-spot-match">{card.away_html} <span class="ticker-sep">{card.site}</span> {card.home_html}</span>'
        f'<span class="ticker-spot-meta">{escape(card.status)} &middot; {card.context_html}</span>'
        "</a>"
    )


def _spotlights_html(spotlights: list[_TickerCard]) -> tuple[str, bool]:
    if not spotlights:
        return "", False
    if len(spotlights) == 1:
        return _spotlight_card_html(spotlights[0]), False
    slides = "".join(
        _spotlight_card_html(card, f"ticker-spot-slide ticker-spot-{idx}")
        for idx, card in enumerate(spotlights[:2], 1)
    )
    return f'<div class="ticker-spotlight-rotator" role="group" aria-label="Up next spotlight">{slides}</div>', True


def _track_html(cards: list[_TickerCard], panel_id: str) -> tuple[str, bool]:
    items = "".join(_card_html(c) for c in cards)
    if len(cards) < _MIN_MARQUEE_CARDS:
        return (
            f'<div class="ticker-panel ticker-panel-{panel_id} ticker-panel-static">'
            f'<div class="ticker-group">{items}</div>'
            "</div>"
        ), False
    clones = "".join(_card_html(c, clone=True) for c in cards)
    # Duration scales smoothly with card count so crawl speed stays legible across tab sizes.
    duration = max(24, len(cards) * 5)
    return (
        f'<div class="ticker-panel ticker-panel-{panel_id}" style="--ticker-duration:{duration}s">'
        f'<div class="ticker-track">'
        f'<div class="ticker-group">{items}</div>'
        f'<div class="ticker-group ticker-clone" aria-hidden="true" inert>{clones}</div>'
        "</div></div>"
    ), True


def _stamp_text(reference: datetime | None) -> str:
    if reference is None:
        return ""
    local = reference.astimezone(_EASTERN).date()
    return f"Through {_MONTHS[local.month - 1]} {local.day}, {local.year}"


def front_ticker_html(con: sqlite3.Connection) -> str:
    """Render the ESPN-style animated scoreboard ticker for /, or '' in the offseason."""
    sports = {row["slug"]: row for row in con.execute("SELECT * FROM sports WHERE slug IN ('cfb', 'cbb')")}
    if not sports:
        return ""
    reference = _reference_time(list(sports.values()))
    cfb_guide = _football_guide(con, sports["cfb"], reference) if "cfb" in sports else None
    cbb_guide = _basketball_guide(con, sports["cbb"], reference) if "cbb" in sports else None

    cfb_upcoming_rows = _filter_upcoming(cfb_guide.upcoming, reference) if cfb_guide else []
    cbb_upcoming_rows = _filter_upcoming(cbb_guide.upcoming, reference) if cbb_guide else []

    cfb_quality_rows = _filter_quality_upcoming("cfb", cfb_upcoming_rows)
    cbb_quality_rows = _filter_quality_upcoming("cbb", cbb_upcoming_rows)

    upcoming_cards = _merge_balanced(
        [_upcoming_card(cfb_guide, g) for g in cfb_quality_rows] if cfb_guide else [],
        [_upcoming_card(cbb_guide, g) for g in cbb_quality_rows] if cbb_guide else [],
        prioritize_ranked=False,
    )

    spotlights = [
        card
        for card in (_spotlight_pick(cfb_guide, cfb_upcoming_rows), _spotlight_pick(cbb_guide, cbb_upcoming_rows))
        if card is not None
    ]
    spotlights.sort(key=lambda c: (c.day or "9999", c.grade_index < 0, -c.grade_index, -c.metric_value, c.slug))

    # Recent finals: CFB latest completed week (many CFB finals are undated) + CBB guide recent dates.
    cfb_recent_rows = _prioritize_ranked(cfb_guide, cfb_guide.recent) if (cfb_guide and cfb_guide.recent) else []
    cbb_recent_rows = _prioritize_ranked(cbb_guide, cbb_guide.recent) if (cbb_guide and cbb_guide.recent) else []

    cbb_past_week_rows: list[sqlite3.Row] = []
    if cbb_guide and not cbb_guide.complete and "cbb" in sports:
        season = con.execute(
            "SELECT season_id, updated_at FROM seasons WHERE sport_id = ? AND year = ?",
            (sports["cbb"]["sport_id"], cbb_guide.year),
        ).fetchone()
        cp = con.execute(
            "SELECT cutoff_utc, updated_at FROM checkpoints WHERE season_id = ? ORDER BY sort_order DESC LIMIT 1",
            (season["season_id"],),
        ).fetchone() if season else None
        cutoff_str = (cp["cutoff_utc"] or cp["updated_at"]) if cp else ""
        cutoff_stamp = _parse_utc(cutoff_str) or _parse_utc(season["updated_at"] if season else "") or reference
        if season is not None and cutoff_stamp is not None:
            cutoff_day = cutoff_stamp.astimezone(_EASTERN).date().isoformat()
            cbb_past_week_rows = _cbb_past_week_finals(con, cbb_guide, int(season["season_id"]), cutoff_day)
    elif cbb_recent_rows:
        cbb_past_week_rows = list(cbb_recent_rows)

    final_ids = sorted({
        int(g["game_id"])
        for g in (*cfb_recent_rows, *cbb_recent_rows, *cbb_past_week_rows)
    })
    upsets = _load_upsets(con, final_ids)

    cfb_final_cards = [_final_card(cfb_guide, g, upsets) for g in cfb_recent_rows] if cfb_guide else []
    recent_cards = _merge_balanced(
        cfb_final_cards,
        [_final_card(cbb_guide, g, upsets) for g in cbb_recent_rows] if cbb_guide else [],
        prioritize_ranked=True,
    )
    week_cards = _merge_balanced(
        cfb_final_cards,
        [_final_card(cbb_guide, g, upsets) for g in cbb_past_week_rows] if cbb_guide else [],
        prioritize_ranked=True,
    )

    tabs: list[tuple[str, str, list[_TickerCard]]] = []
    if upcoming_cards:
        tabs.append(("upcoming", "Up next", upcoming_cards))
    if recent_cards:
        tabs.append(("recent", "Recent finals", recent_cards))
    if week_cards and (
        [(c.slug, c.game_id) for c in week_cards] != [(c.slug, c.game_id) for c in recent_cards]
        or not recent_cards
    ):
        tabs.append(("week", "Past week", week_cards))

    if not tabs:
        return ""

    labels = []
    panels = []
    has_animation = False
    radio_inputs = []
    for idx, (tab_id, tab_label, cards) in enumerate(tabs):
        checked = " checked" if idx == 0 else ""
        radio_inputs.append(f'<input type="radio" name="ticker-tab" id="ticker-tab-{tab_id}" class="ticker-ctrl"{checked}>')
        labels.append(f'<label for="ticker-tab-{tab_id}" class="ticker-tab-btn ticker-tab-{tab_id}">{escape(tab_label)}</label>')
        panel_html, animated = _track_html(cards, tab_id)
        panels.append(panel_html)
        has_animation = has_animation or animated

    spotlight_html, rotating_spotlight = _spotlights_html(spotlights)
    has_animation = has_animation or rotating_spotlight

    inputs = (['<input type="checkbox" id="ticker-pause" class="ticker-ctrl">'] if has_animation else []) + radio_inputs
    pause_btn = (
        '<label for="ticker-pause" class="ticker-pause-btn">'
        '<span class="ticker-pause-on">Pause</span><span class="ticker-pause-off">Play</span></label>'
        if has_animation
        else ""
    )

    stamp = _stamp_text(reference)
    stamp_html = f' <span class="ticker-stamp">&middot; {escape(stamp)}</span>' if stamp else ""

    return (
        '<section class="front-ticker" aria-label="Scoreboard and watch guide">'
        f'{"".join(inputs)}'
        '<div class="ticker-bar-head">'
        f'<span class="ticker-brand">Scoreboard{stamp_html}</span>'
        f'<div class="ticker-tabs" role="group" aria-label="Scoreboard view">{"".join(labels)}</div>'
        f'<div class="ticker-actions">{pause_btn}'
        '<a class="ticker-watch-link" href="/watch">Watch guide</a>'
        "</div></div>"
        '<div class="ticker-body">'
        f'<div class="ticker-viewport">{"".join(panels)}</div>'
        f"{spotlight_html}"
        "</div>"
        "</section>"
    )
