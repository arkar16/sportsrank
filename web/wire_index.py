"""The Wire: deterministic export-time daily statistical story generation and ranking.

Every emitter reads existing tables in the serving SQLite database and uses only the
database's own timestamps, so the same archive pair always produces the same stories.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
import hashlib
import json
import logging
import re
import sqlite3
from urllib.parse import urlencode

from . import ranking_movement
from .bubble_scenarios import game_outcomes, upcoming_games
from .double_index import academic_year_label
from .front_ticker import _filter_quality_upcoming, _filter_upcoming, _is_non_top_division
from .render import _MONTHS, _rankings_at_checkpoint, _win_probability, game_card_path
from .render_brackets import field_selection, load_bracket
from .render_bubble import _game_forecast, _place
from .render_watch import (
    _EASTERN,
    _FINAL,
    _basketball_guide,
    _day_text,
    _eastern_day,
    _football_guide,
    _parse_utc,
    _reference_time,
    format_issued_spread,
)

_LOG = logging.getLogger(__name__)

WIRE_SCHEMA_DDL = """
CREATE TABLE IF NOT EXISTS wire_stories (
    story_id TEXT PRIMARY KEY,
    sport TEXT NOT NULL,
    category TEXT NOT NULL,
    story_date TEXT NOT NULL,
    score REAL NOT NULL,
    kicker TEXT NOT NULL,
    headline TEXT NOT NULL,
    dek TEXT NOT NULL,
    evidence_label TEXT NOT NULL,
    evidence_href TEXT NOT NULL,
    subject_key TEXT NOT NULL,
    facts_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wire_score ON wire_stories(score DESC, story_date DESC, story_id);
CREATE INDEX IF NOT EXISTS idx_wire_sport_score ON wire_stories(sport, score DESC, story_date DESC, story_id);
"""

MAX_STORED_STORIES = 24
MAX_PER_CATEGORY = 3
MAX_PER_TEAM = 2
RECENT_WINDOW_DAYS = 10
UPCOMING_WINDOW_DAYS = 10
_SAFE_HREF = re.compile(r"/(?!/)[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]+")
_HYPHEN_BETWEEN_DIGITS = re.compile(r"(?<=\d)-(?=\d)")
_SPORT_LABELS = {"cfb": "Football", "cbb": "Basketball", "all": "Cross-sport"}


@dataclass(frozen=True)
class WireStory:
    story_id: str
    sport: str
    category: str
    story_date: str
    score: float
    kicker: str
    headline: str
    dek: str
    evidence_label: str
    evidence_href: str
    subject_key: str
    facts: dict[str, object]
    team_keys: tuple[str, ...] = ()


def has_wire_stories(con: sqlite3.Connection) -> bool:
    """Return True when the serving database includes the wire_stories table."""
    return (
        con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='wire_stories'").fetchone()
        is not None
    )


def _table_exists(con: sqlite3.Connection, name: str) -> bool:
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def _norm_record(text: str | None) -> str:
    return _HYPHEN_BETWEEN_DIGITS.sub("–", (text or "").strip())


def _signed(value: float, digits: int = 2) -> str:
    text = f"{value:+.{digits}f}"
    return f"{0.0:.{digits}f}" if float(text) == 0 else text.replace("-", "−")


def _safe_href(href: str) -> bool:
    return bool(href) and _SAFE_HREF.fullmatch(href) is not None and "\\" not in href


def _story_id(sport: str, category: str, subject_key: str, story_date: str) -> str:
    raw = f"{sport}|{category}|{subject_key}|{story_date}".encode("utf-8")
    return f"{sport}-{category}-{hashlib.sha256(raw).hexdigest()[:12]}"


def _day_from_stamp(value: str | None) -> str:
    if not value:
        return ""
    raw = str(value).strip()
    if len(raw) == 10:
        try:
            date.fromisoformat(raw)
            return raw
        except ValueError:
            return ""
    stamp = _parse_utc(raw)
    return stamp.astimezone(_EASTERN).date().isoformat() if stamp is not None else ""


def _days_between(day_a: str, day_b: str) -> int | None:
    """Signed day difference (day_a - day_b)."""
    if not day_a or not day_b:
        return None
    try:
        return (date.fromisoformat(day_a) - date.fromisoformat(day_b)).days
    except ValueError:
        return None


def _recency_multiplier(age_days: int | None, *, upcoming: bool = False) -> float:
    if age_days is None:
        return 0.7
    if upcoming:
        # age_days = game_day - ref_day (>= 0)
        if age_days < 0:
            return 0.0
        if age_days <= 2:
            return 1.0
        if age_days <= 5:
            return 0.9
        if age_days <= UPCOMING_WINDOW_DAYS:
            return 0.78
        return 0.6
    # Past event: age_days = ref_day - event_day (>= 0)
    if age_days < 0:
        return 0.9
    if age_days <= 2:
        return 1.0
    if age_days <= 5:
        return 0.85
    if age_days <= RECENT_WINDOW_DAYS:
        return 0.65
    return 0.0


def _sport_context(con: sqlite3.Connection) -> tuple[dict[str, sqlite3.Row], datetime | None, str]:
    sports = {
        row["slug"]: row
        for row in con.execute("SELECT * FROM sports WHERE slug IN ('cfb', 'cbb') ORDER BY sport_id")
    }
    reference = _reference_time(list(sports.values()))
    if reference is not None:
        ref_day = reference.astimezone(_EASTERN).date().isoformat()
    else:
        days = []
        for s in sports.values():
            d = _day_from_stamp(s["updated_at"])
            if d:
                days.append(d)
        ref_day = max(days, default="")
    return sports, reference, ref_day


def _current_season(con: sqlite3.Connection, sport_row: sqlite3.Row) -> sqlite3.Row | None:
    return con.execute(
        "SELECT * FROM seasons WHERE sport_id = ? AND is_ranked = 1 "
        "ORDER BY (year = ?) DESC, year DESC LIMIT 1",
        (sport_row["sport_id"], sport_row["current_season"]),
    ).fetchone()


def _format_day(day: str) -> str:
    try:
        d = date.fromisoformat(day)
    except ValueError:
        return day
    return f"{_MONTHS[d.month - 1]} {d.day}"


def _emit_upcoming_stories(
    con: sqlite3.Connection,
    sports: dict[str, sqlite3.Row],
    reference: datetime | None,
    ref_day: str,
) -> list[WireStory]:
    stories: list[WireStory] = []
    guides = []
    if "cfb" in sports:
        g = _football_guide(con, sports["cfb"], reference)
        if g is not None:
            guides.append(g)
    if "cbb" in sports:
        g = _basketball_guide(con, sports["cbb"], reference)
        if g is not None:
            guides.append(g)

    for guide in guides:
        upcoming = _filter_quality_upcoming(guide.slug, _filter_upcoming(guide.upcoming, reference))
        if not upcoming:
            continue
        program_slugs = {
            row["canonical_name"]: row["slug"]
            for row in con.execute(
                "SELECT p.canonical_name, p.slug FROM programs p JOIN sports s USING(sport_id) WHERE s.slug=?",
                (guide.slug,),
            )
        }
        # Rank candidates by playoff prestige + BEV + ranked teams + closeness.
        candidates = []
        for g in upcoming:
            day = _eastern_day(g) or ref_day
            lead = _days_between(day, ref_day) if ref_day and day else 1
            if lead is not None and lead < 0:
                continue
            name = (g["game_name"] or "").strip() if "game_name" in g.keys() else ""
            is_cfp = guide.slug == "cfb" and ("playoff" in name.casefold() or "cfp" in name.casefold() or "national championship" in name.casefold())
            if lead is not None and lead > UPCOMING_WINDOW_DAYS and not is_cfp:
                continue
            away, home = g["away_school"], g["home_school"]
            away_rk, home_rk = guide.ranks.get(away), guide.ranks.get(home)
            ranked_count = int(away_rk is not None) + int(home_rk is not None)
            bev = float(g["bev"]) if g["bev"] is not None else None
            if not is_cfp and ranked_count < 2 and (bev is None or bev < 45.0):
                continue
            base = 0.0
            if is_cfp:
                base += 88.0
            elif bev is not None:
                base += 48.0 + min(bev, 100.0) * 0.35
            else:
                base += 42.0
            if ranked_count == 2:
                base += 14.0
            elif ranked_count == 1:
                base += 6.0
            if guide.slug == "cfb" and name and not is_cfp:
                base += 5.0
            score = base * _recency_multiplier(lead, upcoming=True)
            candidates.append((score, is_cfp, name, day, bev, away_rk, home_rk, g))

        candidates.sort(key=lambda item: (-item[0], item[3], int(item[7]["game_id"])))
        for score, is_cfp, name, day, bev, away_rk, home_rk, g in candidates[:6]:
            away, home = g["away_school"], g["home_school"]
            away_tag = f"#{away_rk} {away}" if away_rk else away
            home_tag = f"#{home_rk} {home}" if home_rk else home
            site = "vs." if g["neutral_site"] else "at"
            spread_txt = format_issued_spread(g)
            handicap = g["home_handicap_num"] if g["home_handicap_num"] is not None else None
            if handicap is None and g["game_id"] in guide.provisional:
                try:
                    handicap = float(guide.provisional[g["game_id"]])
                    if handicap < 0:
                        spread_txt = f"{home} {handicap:g}"
                    elif handicap > 0:
                        spread_txt = f"{away} {-handicap:g}"
                    else:
                        spread_txt = "Pick’em"
                except (TypeError, ValueError):
                    handicap = None
            chance_txt = ""
            if handicap is not None:
                home_p = _win_probability(-float(handicap), sport_slug=guide.slug)
                fav, fav_p = (home, home_p) if home_p >= 0.5 else (away, 1.0 - home_p)
                chance_txt = f"{fav} carries a {fav_p:.1%} CORS win chance"
            bev_txt = f"BEV {bev:.1f}" if bev is not None else ""
            when_txt = _format_day(day) if day else f"Week {g['week']}"

            if is_cfp:
                bowl_short = re.sub(r"^College Football Playoff\s+", "", name, flags=re.I)
                headline = f"{away_tag} {site} {home_tag}: {bowl_short}"
                kicker = "Playoff Spotlight"
                category = "playoff"
                href = guide.card_path(g) or "/cfb/playoff"
                ev_label = "Playoff game preview" if guide.card_path(g) else "CFP bracket simulator"
            else:
                headline = f"{away_tag} {site} {home_tag} headlines {_format_day(day) if day else 'upcoming'} slate"
                kicker = "Marquee Matchup"
                category = "watch"
                href = guide.card_path(g) or "/watch"
                ev_label = "Game preview" if guide.card_path(g) else "Watch guide"

            details = [p for p in (f"Scheduled for {when_txt}", spread_txt, chance_txt, bev_txt) if p]
            dek = ". ".join(details) + "."
            subject_key = f"game:{guide.slug}:{int(g['game_id'])}"
            tkeys = tuple(
                f"{guide.slug}:{program_slugs[school]}"
                for school in (away, home)
                if school in program_slugs
            )
            stories.append(
                WireStory(
                    story_id=_story_id(guide.slug, category, subject_key, day or ref_day),
                    sport=guide.slug,
                    category=category,
                    story_date=day or ref_day,
                    score=round(score, 2),
                    kicker=kicker,
                    headline=headline,
                    dek=dek,
                    evidence_label=ev_label,
                    evidence_href=href,
                    subject_key=subject_key,
                    facts={
                        "game_id": int(g["game_id"]),
                        "away": away,
                        "home": home,
                        "date": day,
                        "bev": round(bev, 1) if bev is not None else None,
                        "spread": spread_txt,
                    },
                    team_keys=tkeys,
                )
            )
    return stories


def _emit_bubble_stories(
    con: sqlite3.Connection,
    sports: dict[str, sqlite3.Row],
    ref_day: str,
) -> list[WireStory]:
    if "cbb" not in sports:
        return []
    season = _current_season(con, sports["cbb"])
    if season is None or season["is_final"]:
        return []
    year = int(season["year"])
    selection = field_selection(con, year)
    if selection is None or not selection.at_large or not selection.out:
        return []

    games_by_day = upcoming_games(con, int(season["season_id"]), selection.sheets.cutoff)
    days = sorted(games_by_day)[:3]
    if not days:
        return []

    pool = selection.at_large + selection.out
    cut = len(selection.at_large)
    current = {row["slug"]: idx for idx, row in enumerate(pool)}
    sheets = selection.sheets.teams

    # Focus on teams near the cut line (Last Four In and First Four Out).
    bubble_focus = [row for row in pool[max(0, cut - 4):min(len(pool), cut + 4)]]
    best_by_team: dict[str, tuple[float, WireStory]] = {}

    for day in days:
        for game in games_by_day[day]:
            outcomes = game_outcomes(selection, game)
            if outcomes is None:
                continue
            away = sheets[game["away"]]
            home = sheets[game["home"]]
            margin, _est, chances = _game_forecast(game, away, home)
            away_p = _win_probability(-margin, sport_slug="cbb")
            home_p = 1.0 - away_p
            probs = (away_p, home_p)
            winners = (away, home)

            for team_row in bubble_focus:
                slug = team_row["slug"]
                before = current[slug]
                after_a, after_h = outcomes[0].positions[slug], outcomes[1].positions[slug]
                if after_a == before and after_h == before:
                    continue
                # Pick the side that helps the team more, or hurts them (crossing the cut line).
                crosses_in = before >= cut and (after_a < cut or after_h < cut)
                crosses_out = before < cut and (after_a >= cut or after_h >= cut)
                if not (crosses_in or crosses_out):
                    continue

                if crosses_in:
                    # Prefer the side that puts the team into the field.
                    side = 0 if after_a < cut else 1
                    trigger_prob = probs[side]
                    if trigger_prob < 0.04:
                        continue
                    pref = winners[side]
                    opp = winners[1 - side]
                    after = outcomes[side].positions[slug]
                    site = "vs." if game["neutral_site"] else ("at" if side == 0 else "over")
                    headline = f"{team_row['canonical_name']} bubble watch: root for {pref.name} ({chances[side]})"
                    dek = (
                        f"Currently {_place(before, cut).lower()} on the projected cut line, "
                        f"{team_row['canonical_name']} moves into the field ({_place(after, cut).lower()}) "
                        f"if {pref.name} beats {opp.name} on {_day_text(day)}, holding other games fixed."
                    )
                    score = 78.0 + min(trigger_prob, 0.5) * 30.0
                else:
                    # Team is in the field and could be bumped out if the threat side wins.
                    threat_side = 0 if after_a >= cut else 1
                    pref_side = 1 - threat_side
                    threat_prob = probs[threat_side]
                    if threat_prob < 0.08:
                        continue
                    pref = winners[pref_side]
                    threat = winners[threat_side]
                    after = outcomes[threat_side].positions[slug]
                    headline = f"{team_row['canonical_name']} cut-line alert: {threat.name} threatens its bid"
                    dek = (
                        f"Sitting {_place(before, cut).lower()}, {team_row['canonical_name']} would slip to "
                        f"{_place(after, cut).lower()} if {threat.name} ({chances[threat_side]}) beats "
                        f"{pref.name} on {_day_text(day)}, holding other games fixed."
                    )
                    score = 76.0 + min(threat_prob, 0.5) * 28.0

                lead = _days_between(day, ref_day) if ref_day else 1
                score *= _recency_multiplier(lead, upcoming=True)
                subject_key = f"bubble:cbb:{slug}"
                href_params = {"team": slug}
                if day not in days[:2]:
                    href_params["day"] = day
                story = WireStory(
                    story_id=_story_id("cbb", "bubble", subject_key, day),
                    sport="cbb",
                    category="bubble",
                    story_date=day,
                    score=round(score, 2),
                    kicker="Bubble Watch",
                    headline=headline,
                    dek=dek,
                    evidence_label=f"{team_row['canonical_name']} Bubble Watch",
                    evidence_href=f"/cbb/bubble?{urlencode(href_params)}#who-gets-bumped",
                    subject_key=subject_key,
                    facts={
                        "team": team_row["canonical_name"],
                        "slug": slug,
                        "before": _place(before, cut),
                        "game": f"{away.name} vs {home.name}",
                        "date": day,
                    },
                    team_keys=(f"cbb:{slug}",),
                )
                prev = best_by_team.get(slug)
                if prev is None or score > prev[0]:
                    best_by_team[slug] = (score, story)

    ranked = sorted(best_by_team.values(), key=lambda item: (-item[0], item[1].story_id))
    return [story for _, story in ranked[:4]]


def _emit_recent_upsets(
    con: sqlite3.Connection,
    sports: dict[str, sqlite3.Row],
    ref_day: str,
) -> list[WireStory]:
    if not _table_exists(con, "game_impact"):
        return []
    stories: list[WireStory] = []
    for slug, sport_row in sports.items():
        season = _current_season(con, sport_row)
        if season is None:
            continue
        year = int(season["year"])
        season_id = int(season["season_id"])
        sport_ref = _day_from_stamp(sport_row["updated_at"]) or ref_day
        rows = con.execute(
            f"""
            SELECT g.game_id, g.archive_game_id, g.week, g.game_date, g.start_utc, g.date_only, g.neutral_site,
                   g.home_school, g.away_school, g.home_score, g.away_score, g.home_division, g.away_division,
                   g.home_handicap, g.home_cors_delta, g.away_cors_delta, g.aev, g.pick_path, g.game_name, g.postseason,
                   gi.upset, gi.best, gi.marquee,
                   hp.slug AS home_slug, ap.slug AS away_slug
            FROM games g
            JOIN game_impact gi USING(game_id)
            LEFT JOIN programs hp ON hp.program_id = g.home_program_id
            LEFT JOIN programs ap ON ap.program_id = g.away_program_id
            WHERE g.season_id = ? AND g.status != 'cancelled' AND {_FINAL}
              AND (gi.upset >= 7.0 OR g.aev >= 75.0 OR (g.postseason = 1 AND g.aev >= 65.0))
            ORDER BY g.week DESC, COALESCE(NULLIF(g.start_utc, ''), g.game_date) DESC, g.game_id DESC
            LIMIT 120
            """,
            (season_id,),
        ).fetchall()

        scored: list[tuple[float, WireStory]] = []
        for g in rows:
            day = _eastern_day(g)
            age = _days_between(ref_day, day) if (ref_day and day) else None
            mult = _recency_multiplier(age, upcoming=False)
            if mult <= 0.0:
                continue
            home_score, away_score = int(g["home_score"]), int(g["away_score"])
            if home_score == away_score:
                continue
            home_won = home_score > away_score
            winner = g["home_school"] if home_won else g["away_school"]
            loser = g["away_school"] if home_won else g["home_school"]
            win_score, lose_score = (home_score, away_score) if home_won else (away_score, home_score)
            win_delta = g["home_cors_delta"] if home_won else g["away_cors_delta"]
            upset = float(g["upset"]) if g["upset"] is not None else None
            aev = float(g["aev"]) if g["aev"] is not None else None
            gname = (g["game_name"] or "").strip() if "game_name" in g.keys() else ""
            postseason_bonus = 9.0 if (g["postseason"] or gname) else 0.0

            if _is_non_top_division(slug, g) and (upset is None or upset < 10.0):
                continue

            when_txt = _format_day(day) if day else f"Week {g['week']}"
            if upset is not None and upset >= 7.0:
                base = 66.0 + min(upset, 22.0) * 1.4 + postseason_bonus
                if aev is not None and aev >= 70.0:
                    base += 6.0
                kicker = "Bowl Upset" if gname and "bowl" in gname.casefold() else "Upset Alert"
                category = "upset"
                article = "an" if f"{upset:.1f}".startswith(("8", "11", "18")) else "a"
                headline = f"{winner} stuns {loser} {win_score}–{lose_score} as {article} {upset:.1f}-point underdog"
                parts = [f"In the {gname} on {when_txt}" if gname else f"On {when_txt}"]
                if win_delta is not None and float(win_delta) > 0:
                    parts.append(f"{winner} jumped {_signed(float(win_delta))} CORS points")
                if aev is not None:
                    parts.append(f"with an AEV drama score of {aev:.1f}")
                dek = ", ".join(parts) + "."
            else:
                base = 58.0 + min(aev or 0.0, 100.0) * 0.25 + postseason_bonus
                kicker = "Playoff Thriller" if "playoff" in gname.casefold() else "Instant Classic"
                category = "drama"
                headline = f"{winner} edges {loser} {win_score}–{lose_score} (AEV {aev:.1f})"
                extra = f" and gained {_signed(float(win_delta))} CORS points" if (win_delta is not None and float(win_delta) > 0) else ""
                context = f"in the {gname} on {when_txt}" if gname else f"on {when_txt}"
                dek = f"{winner} survived a thriller {context}{extra}."

            card_href = game_card_path(g, slug, year)
            href = card_href if card_href and _safe_href(card_href) else f"/{slug}/games?season={year}"
            ev_label = "Game recap" if card_href and _safe_href(card_href) else f"{year} impactful games"
            score = base * mult
            subject_key = f"game:{slug}:{int(g['game_id'])}"
            tkeys = tuple(f"{slug}:{s}" for s in (g["home_slug"], g["away_slug"]) if s)
            scored.append(
                (
                    score,
                    WireStory(
                        story_id=_story_id(slug, category, subject_key, day or sport_ref),
                        sport=slug,
                        category=category,
                        story_date=day or sport_ref,
                        score=round(score, 2),
                        kicker=kicker,
                        headline=headline,
                        dek=dek,
                        evidence_label=ev_label,
                        evidence_href=href,
                        subject_key=subject_key,
                        facts={
                            "game_id": int(g["game_id"]),
                            "winner": winner,
                            "loser": loser,
                            "score": f"{win_score}-{lose_score}",
                            "upset": round(upset, 1) if upset is not None else None,
                            "aev": round(aev, 1) if aev is not None else None,
                        },
                        team_keys=tkeys,
                    ),
                )
            )
        scored.sort(key=lambda item: (-item[0], item[1].story_id))
        stories.extend(story for _, story in scored[:4])
    return stories


def _emit_movers(
    con: sqlite3.Connection,
    sports: dict[str, sqlite3.Row],
    ref_day: str,
) -> list[WireStory]:
    stories: list[WireStory] = []
    for slug, sport_row in sports.items():
        season = _current_season(con, sport_row)
        if season is None or season["is_final"]:
            continue
        year = int(season["year"])
        season_id = int(season["season_id"])
        cps = con.execute(
            "SELECT checkpoint_id, code, label, sort_order, cutoff_utc, updated_at "
            "FROM checkpoints WHERE season_id = ? ORDER BY sort_order ASC",
            (season_id,),
        ).fetchall()
        if len(cps) < 2:
            continue
        latest_cp = next((c for c in cps if c["code"] == season["latest_checkpoint"]), cps[-1])
        cp_map = {c["code"]: c for c in cps}
        base_code = ranking_movement.baseline_checkpoint(slug, latest_cp["code"], cp_map)
        if not base_code or base_code not in cp_map:
            continue
        prior = _rankings_at_checkpoint(con, cp_map[base_code])
        if not prior:
            continue
        story_day = (
            _day_from_stamp(sport_row["updated_at"])
            if slug == "cfb"
            else _day_from_stamp(latest_cp["cutoff_utc"] or latest_cp["updated_at"] or sport_row["updated_at"])
        ) or ref_day
        age = _days_between(ref_day, story_day) if (ref_day and story_day) else 0
        mult = _recency_multiplier(age, upcoming=False)
        if mult <= 0.0:
            continue

        entries = con.execute(
            "SELECT r.rank, r.rating, r.record_text, p.program_id, p.slug, p.canonical_name "
            "FROM rankings r JOIN programs p USING(program_id) WHERE r.checkpoint_id = ? ORDER BY r.rank ASC",
            (latest_cp["checkpoint_id"],),
        ).fetchall()
        risers, fallers = [], []
        min_move = Decimal("1.5") if slug == "cfb" else Decimal("1.0")
        for e in entries:
            prev = prior.get(e["program_id"])
            if prev is None:
                continue
            rk, prev_rk = int(e["rank"]), int(prev["rank"])
            if rk > 50 and prev_rk > 50:
                continue
            delta_txt, delta_sort, _ = ranking_movement.delta_cors(e["rating"], prev["rating"])
            if not delta_sort:
                continue
            delta = Decimal(delta_sort)
            if abs(delta) < min_move:
                continue
            item = (delta, prev_rk - rk, rk, prev_rk, e, delta_txt)
            (risers if delta > 0 else fallers).append(item)

        risers.sort(key=lambda x: (-x[0], -x[1], x[2]))
        fallers.sort(key=lambda x: (x[0], x[1], x[2]))
        base_label = ranking_movement.checkpoint_label(slug, base_code)

        for kind, group in (("riser", risers[:1]), ("faller", fallers[:1])):
            for delta, rk_shift, rk, prev_rk, e, delta_txt in group:
                school, tslug = e["canonical_name"], e["slug"]
                verb = "surges" if kind == "riser" else "slides"
                spots = abs(rk_shift)
                spot_word = "spot" if spots == 1 else "spots"
                move_phrase = (
                    f"up {spots} {spot_word} to #{rk}" if rk_shift > 0
                    else f"down {spots} {spot_word} to #{rk}" if rk_shift < 0
                    else f"holding at #{rk}"
                )
                delta_clean = _signed(float(delta))
                headline = f"{school} {verb} {delta_clean} CORS points to #{rk}"
                dek = (
                    f"{school} ({_norm_record(e['record_text'])}) moved {move_phrase} "
                    f"compared with {base_label}, the largest Top-50 {'gain' if kind == 'riser' else 'drop'} in {_SPORT_LABELS[slug].lower()}."
                )
                score = (62.0 + min(float(abs(delta)), 6.0) * 3.0) * mult
                subject_key = f"mover:{slug}:{tslug}"
                stories.append(
                    WireStory(
                        story_id=_story_id(slug, "movers", subject_key, story_day),
                        sport=slug,
                        category="movers",
                        story_date=story_day,
                        score=round(score, 2),
                        kicker="Biggest Riser" if kind == "riser" else "Steepest Drop",
                        headline=headline,
                        dek=dek,
                        evidence_label=f"{school} {season['label']} File",
                        evidence_href=f"/{slug}/teams/{tslug}/{year}",
                        subject_key=subject_key,
                        facts={
                            "team": school,
                            "rank": rk,
                            "prev_rank": prev_rk,
                            "delta_cors": float(delta),
                            "baseline": base_label,
                        },
                        team_keys=(f"{slug}:{tslug}",),
                    )
                )
    return stories


def _emit_couch_wins(
    con: sqlite3.Connection,
    sports: dict[str, sqlite3.Row],
    ref_day: str,
) -> list[WireStory]:
    if not _table_exists(con, "couch_moves"):
        return []
    stories: list[WireStory] = []
    for slug, sport_row in sports.items():
        season = _current_season(con, sport_row)
        if season is None or season["is_final"]:
            continue
        year = int(season["year"])
        story_day = _day_from_stamp(sport_row["updated_at"]) or ref_day
        age = _days_between(ref_day, story_day) if (ref_day and story_day) else 0
        mult = _recency_multiplier(age, upcoming=False)
        if mult <= 0.0:
            continue
        latest_wk_row = con.execute(
            "SELECT MAX(week) FROM couch_moves WHERE sport_id = ? AND year = ? AND kind = 'idle' AND program_id IS NOT NULL",
            (sport_row["sport_id"], year),
        ).fetchone()
        if not latest_wk_row or latest_wk_row[0] is None:
            continue
        latest_wk = int(latest_wk_row[0])
        row = con.execute(
            """
            SELECT cm.week, cm.delta, cm.catalyst, cm.impact, cm.conference,
                   p.slug AS team_slug, p.canonical_name AS school
            FROM couch_moves cm
            JOIN programs p ON p.program_id = cm.program_id
            WHERE cm.sport_id = ? AND cm.year = ? AND cm.week = ? AND cm.kind = 'idle' AND cm.program_id IS NOT NULL
            ORDER BY ABS(cm.delta) DESC
            LIMIT 1
            """,
            (sport_row["sport_id"], year, latest_wk),
        ).fetchone()
        if row is None or abs(float(row["delta"])) < 0.45:
            continue
        delta = float(row["delta"])
        school, tslug = row["school"], row["team_slug"]
        direction = "gained" if delta > 0 else "lost"
        catalyst = f" Led by {row['catalyst']}." if row["catalyst"] else ""
        headline = f"{school} {direction} {abs(delta):.2f} CORS points without playing"
        dek = f"In Week {latest_wk}, {school} moved {_signed(delta)} points while idle as opponents' results rippled through the ratings.{catalyst}"
        score = (59.0 + min(abs(delta), 2.5) * 6.0) * mult
        subject_key = f"couch:{slug}:{tslug}:w{latest_wk}"
        stories.append(
            WireStory(
                story_id=_story_id(slug, "couch", subject_key, story_day),
                sport=slug,
                category="couch",
                story_date=story_day,
                score=round(score, 2),
                kicker="Couch Wins",
                headline=headline,
                dek=dek,
                evidence_label=f"{season['label']} Couch Wins",
                evidence_href=f"/{slug}/couch-wins?season={year}",
                subject_key=subject_key,
                facts={
                    "team": school,
                    "week": latest_wk,
                    "delta": round(delta, 2),
                    "catalyst": row["catalyst"] or "",
                },
                team_keys=(f"{slug}:{tslug}",),
            )
        )
    return stories


def _emit_resume_divergences(
    con: sqlite3.Connection,
    sports: dict[str, sqlite3.Row],
    ref_day: str,
) -> list[WireStory]:
    if not _table_exists(con, "team_resume_seasons"):
        return []
    stories: list[WireStory] = []
    for slug, sport_row in sports.items():
        season = _current_season(con, sport_row)
        if season is None or season["is_final"]:
            continue
        year = int(season["year"])
        story_day = _day_from_stamp(sport_row["updated_at"]) or ref_day
        age = _days_between(ref_day, story_day) if (ref_day and story_day) else 0
        if _recency_multiplier(age, upcoming=False) <= 0.0:
            continue
        rows = con.execute(
            """
            SELECT tr.cors_rank, tr.sor_rank, tr.wins, tr.losses, tr.ties, tr.games, tr.cutline_expected,
                   p.slug AS team_slug, p.canonical_name AS school
            FROM team_resume_seasons tr
            JOIN programs p USING(program_id)
            WHERE tr.sport_id = ? AND tr.year = ? AND tr.games >= ?
              AND (tr.cors_rank <= 25 OR tr.sor_rank <= 25)
              AND ABS(tr.cors_rank - tr.sor_rank) >= 8
            ORDER BY ABS(tr.cors_rank - tr.sor_rank) DESC, MIN(tr.cors_rank, tr.sor_rank) ASC
            LIMIT 2
            """,
            (sport_row["sport_id"], year, 8 if slug == "cfb" else 10),
        ).fetchall()
        for r in rows[:1]:
            school, tslug = r["school"], r["team_slug"]
            cors_rk, sor_rk = int(r["cors_rank"]), int(r["sor_rank"])
            gap = abs(cors_rk - sor_rk)
            rec = f"{r['wins']}–{r['losses']}" + (f"–{r['ties']}" if r["ties"] else "")
            venue = "field" if slug == "cfb" else "court"
            if sor_rk < cors_rk:
                headline = f"{school} ranks #{sor_rk} in résumé, #{cors_rk} in CORS power"
                dek = (
                    f"{school} is {rec} on the {venue} — {gap} spots higher in Strength of Record than in CORS power ratings."
                )
            else:
                headline = f"{school} sits #{cors_rk} in CORS power despite #{sor_rk} résumé"
                dek = (
                    f"At {rec}, CORS rates {school} {gap} spots stronger than its win-loss résumé alone suggests."
                )
            score = 52.0 + min(gap, 25) * 0.6
            subject_key = f"resume:{slug}:{tslug}:{year}"
            stories.append(
                WireStory(
                    story_id=_story_id(slug, "resume", subject_key, story_day),
                    sport=slug,
                    category="resume",
                    story_date=story_day,
                    score=round(score, 2),
                    kicker="Power vs. Résumé",
                    headline=headline,
                    dek=dek,
                    evidence_label="Power vs. Résumé",
                    evidence_href=f"/{slug}/resume?season={year}",
                    subject_key=subject_key,
                    facts={
                        "team": school,
                        "cors_rank": cors_rk,
                        "sor_rank": sor_rk,
                        "record": rec,
                    },
                    team_keys=(f"{slug}:{tslug}",),
                )
            )
    return stories


def _emit_dead_heat(
    con: sqlite3.Connection,
    sports: dict[str, sqlite3.Row],
    ref_day: str,
) -> list[WireStory]:
    if "cfb" not in sports or not _table_exists(con, "rating_posteriors"):
        return []
    season = _current_season(con, sports["cfb"])
    if season is None or season["is_final"]:
        return []
    year = int(season["year"])
    story_day = _day_from_stamp(sports["cfb"]["updated_at"]) or ref_day
    age = _days_between(ref_day, story_day) if (ref_day and story_day) else 0
    if _recency_multiplier(age, upcoming=False) <= 0.0:
        return []
    from .title_audit_index import season_certainty

    certainty = season_certainty(con, year)
    if certainty is None or len(certainty.teams) < 2:
        return []
    ranked_teams = sorted(certainty.teams, key=lambda t: (-t.p_first, t.rank))
    top, runner = ranked_teams[0], ranked_teams[1]
    top_p, run_p = float(top.p_first), float(runner.p_first)
    if top_p <= 0:
        return []
    headline = f"How sure is #1? {top.school} has a {top_p:.0%} chance of being football’s best team"
    dek = (
        f"{runner.school} is next at {run_p:.0%} in CORS’s calibrated uncertainty range "
        f"({top.school} spans #{int(top.band[0])}–#{int(top.band[1])} across the middle 80% of outcomes)."
    )
    subject_key = f"dead-heat:cfb:{year}"
    return [
        WireStory(
            story_id=_story_id("cfb", "dead-heat", subject_key, story_day),
            sport="cfb",
            category="dead-heat",
            story_date=story_day,
            score=56.0,
            kicker="Dead Heat",
            headline=headline,
            dek=dek,
            evidence_label="Dead Heat odds",
            evidence_href=f"/cfb/dead-heat?season={year}",
            subject_key=subject_key,
            facts={
                "leader": top.school,
                "best_prob": round(top_p, 4),
                "runner_up": runner.school,
                "runner_prob": round(run_p, 4),
            },
            team_keys=(f"cfb:{top.slug}", f"cfb:{runner.slug}"),
        )
    ]


def _emit_double_leader(
    con: sqlite3.Connection,
    sports: dict[str, sqlite3.Row],
    ref_day: str,
) -> list[WireStory]:
    if not ({"cfb", "cbb"} <= sports.keys()) or not _table_exists(con, "double_years"):
        return []
    row = con.execute(
        "SELECT * FROM double_years WHERE closed = 0 ORDER BY academic_year DESC, score DESC LIMIT 1"
    ).fetchone()
    if row is None:
        return []
    ay = int(row["academic_year"])
    label = academic_year_label(ay)
    headline = f"{row['name']} leads The Double in {label} (#{row['cfb_rank']} football, #{row['cbb_rank']} basketball)"
    dek = f"Across both fall football and winter men’s basketball, {row['name']} holds the top combined CORS standing so far in {label}."
    subject_key = f"double:{ay}:{row['name'].lower()}"
    return [
        WireStory(
            story_id=_story_id("all", "double", subject_key, ref_day),
            sport="all",
            category="double",
            story_date=ref_day,
            score=48.0,
            kicker="The Double",
            headline=headline,
            dek=dek,
            evidence_label=f"{label} Double standings",
            evidence_href=f"/double?year={ay}",
            subject_key=subject_key,
            facts={
                "school": row["name"],
                "academic_year": ay,
                "cfb_rank": int(row["cfb_rank"]),
                "cbb_rank": int(row["cbb_rank"]),
            },
            team_keys=(),
        )
    ]


def select_wire_stories(candidates: list[WireStory], *, limit: int = MAX_STORED_STORIES) -> list[WireStory]:
    """Deduplicate, suppress repeats, balance sports, and return top stories for reader value."""
    # Keep only valid stories with safe links and dates.
    valid = [
        s for s in candidates
        if s.headline.strip() and s.dek.strip() and s.story_date and _safe_href(s.evidence_href)
    ]
    # Deduplicate by subject_key (keep highest score per game/subject).
    by_subject: dict[str, WireStory] = {}
    for story in sorted(valid, key=lambda s: (-s.score, s.story_date, s.story_id)):
        prev = by_subject.get(story.subject_key)
        if prev is None or story.score > prev.score:
            by_subject[story.subject_key] = story

    ranked = sorted(by_subject.values(), key=lambda s: (-s.score, s.story_date, s.story_id))
    selected: list[WireStory] = []
    cat_counts: dict[str, int] = defaultdict(int)
    sport_cat_counts: dict[tuple[str, str], int] = defaultdict(int)
    team_counts: dict[str, int] = defaultdict(int)
    seen_ids: set[str] = set()

    for story in ranked:
        if len(selected) >= limit:
            break
        if story.story_id in seen_ids:
            continue
        if cat_counts[story.category] >= MAX_PER_CATEGORY:
            continue
        if sport_cat_counts[(story.sport, story.category)] >= 2:
            continue
        if story.team_keys and any(team_counts[t] >= MAX_PER_TEAM for t in story.team_keys):
            continue
        selected.append(story)
        seen_ids.add(story.story_id)
        cat_counts[story.category] += 1
        sport_cat_counts[(story.sport, story.category)] += 1
        for t in story.team_keys:
            team_counts[t] += 1
    return selected


def generate_wire_stories(con: sqlite3.Connection) -> list[WireStory]:
    """Run all emitters safely against an exported serving database."""
    previous_factory = con.row_factory
    con.row_factory = sqlite3.Row
    try:
        sports, reference, ref_day = _sport_context(con)
        if not sports or not ref_day:
            return []
        candidates: list[WireStory] = []
        for emitter in (
            lambda: _emit_upcoming_stories(con, sports, reference, ref_day),
            lambda: _emit_bubble_stories(con, sports, ref_day),
            lambda: _emit_recent_upsets(con, sports, ref_day),
            lambda: _emit_movers(con, sports, ref_day),
            lambda: _emit_couch_wins(con, sports, ref_day),
            lambda: _emit_resume_divergences(con, sports, ref_day),
            lambda: _emit_dead_heat(con, sports, ref_day),
            lambda: _emit_double_leader(con, sports, ref_day),
        ):
            try:
                candidates.extend(emitter())
            except sqlite3.Error as err:
                _LOG.debug("Wire emitter skipped due to SQLite error: %s", err)
            except Exception:
                _LOG.warning("Wire emitter failed unexpectedly", exc_info=True)
        return select_wire_stories(candidates)
    finally:
        con.row_factory = previous_factory


def build_wire_index(con: sqlite3.Connection) -> int:
    """Populate the wire_stories table during offline export."""
    con.executescript(WIRE_SCHEMA_DDL)
    con.execute("DELETE FROM wire_stories")
    stories = generate_wire_stories(con)
    con.executemany(
        """
        INSERT OR REPLACE INTO wire_stories(
            story_id, sport, category, story_date, score, kicker,
            headline, dek, evidence_label, evidence_href, subject_key, facts_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                s.story_id,
                s.sport,
                s.category,
                s.story_date,
                s.score,
                s.kicker,
                s.headline,
                s.dek,
                s.evidence_label,
                s.evidence_href,
                s.subject_key,
                json.dumps(s.facts, sort_keys=True, separators=(",", ":"), ensure_ascii=False),
            )
            for s in stories
        ],
    )
    return len(stories)


def load_wire_stories(
    con: sqlite3.Connection,
    *,
    sport: str = "all",
    limit: int = MAX_STORED_STORIES,
) -> list[sqlite3.Row]:
    """Read ranked Wire stories from the serving database with bounded cost."""
    if not has_wire_stories(con):
        return []
    cursor = con.cursor()
    cursor.row_factory = sqlite3.Row
    if sport in ("cfb", "cbb"):
        return cursor.execute(
            "SELECT * FROM wire_stories WHERE sport = ? ORDER BY score DESC, story_date DESC, story_id ASC LIMIT ?",
            (sport, limit),
        ).fetchall()
    return cursor.execute(
        "SELECT * FROM wire_stories ORDER BY score DESC, story_date DESC, story_id ASC LIMIT ?",
        (limit,),
    ).fetchall()


def load_homepage_wire(con: sqlite3.Connection, *, limit: int = 4) -> list[sqlite3.Row]:
    """Return a balanced, high-value subset of Wire stories for the homepage strip."""
    rows = load_wire_stories(con, sport="all", limit=MAX_STORED_STORIES)
    if not rows:
        return []
    cfb = [r for r in rows if r["sport"] == "cfb"]
    cbb = [r for r in rows if r["sport"] == "cbb"]
    if not (cfb and cbb):
        return rows[:limit]
    # Guarantee balanced cross-sport representation while respecting score order.
    picked: list[sqlite3.Row] = []
    used_ids: set[str] = set()
    used_cats: dict[str, int] = defaultdict(int)

    def try_add(pool: list[sqlite3.Row], *, max_per_cat: int = 1) -> bool:
        for r in pool:
            if r["story_id"] in used_ids:
                continue
            if used_cats[r["category"]] >= max_per_cat:
                continue
            picked.append(r)
            used_ids.add(r["story_id"])
            used_cats[r["category"]] += 1
            return True
        return False

    # Interleave top CFB and CBB stories for balanced first impression.
    order = (cfb, cbb) if float(cfb[0]["score"]) >= float(cbb[0]["score"]) else (cbb, cfb)
    for _ in range(2):
        for pool in order:
            if len(picked) < limit:
                try_add(pool, max_per_cat=1)
    # Fill any remaining slots in pure score order.
    for r in rows:
        if len(picked) >= limit:
            break
        if r["story_id"] not in used_ids:
            picked.append(r)
            used_ids.add(r["story_id"])
    return picked[:limit]
