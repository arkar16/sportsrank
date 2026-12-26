"""Valid Atom 1.0 XML feeds for SportsRank rankings, movers, chaos and changelog highlights."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
import re
import sqlite3
from xml.etree.ElementTree import Element, SubElement, tostring

from . import ranking_movement
from .legacy import PUBLIC_ORIGIN, checkpoint_url, season_url
from .render_changelog import UPDATES as CHANGELOG_UPDATES
from .wire_index import load_wire_stories

ATOM_NS = "http://www.w3.org/2005/Atom"
FEED_PATH = "/feed.xml"
SPORT_FEED_PATHS = {
    "cfb": "/feeds/cfb/weekly.xml",
    "cbb": "/feeds/cbb/weekly.xml",
}
_VALID_SPORTS = frozenset({"cfb", "cbb"})
_SPORT_LABELS = {"cfb": "College football", "cbb": "Men’s college basketball"}
_HTML_TAG = re.compile(r"<[^>]+>")
_HYPHEN_BETWEEN_DIGITS = re.compile(r"(?<=\d)-(?=\d)")
_FALLBACK_UPDATED = "2026-01-01T00:00:00Z"


@dataclass(frozen=True)
class _AtomEntry:
    entry_id: str
    title: str
    href: str
    updated: str
    summary: str


def _rfc3339(value: str | date | datetime | None, fallback: str = _FALLBACK_UPDATED) -> str:
    """Format a date/datetime/ISO string strictly as an RFC 3339 UTC timestamp."""
    if value is None:
        return fallback
    if isinstance(value, datetime):
        dt = value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    if isinstance(value, date):
        return f"{value.isoformat()}T00:00:00Z"
    raw = str(value).strip()
    if not raw:
        return fallback
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        if len(raw) == 10:
            d = date.fromisoformat(raw)
            return f"{d.isoformat()}T00:00:00Z"
        dt = datetime.fromisoformat(raw)
        dt = dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return fallback


def _strip_html(fragment: str) -> str:
    return " ".join(_HTML_TAG.sub("", fragment).split())


def _fmt_record(text: str | None) -> str:
    return _HYPHEN_BETWEEN_DIGITS.sub("–", (text or "").strip()) or "—"


def _year_label(sport_slug: str, year: int) -> str:
    return f"{year - 1}–{str(year)[-2:]}" if sport_slug == "cbb" else str(year)


def _checkpoint_label(sport_slug: str, code: str) -> str:
    return ranking_movement.checkpoint_label(sport_slug, code)


def _site_updated(con: sqlite3.Connection) -> str:
    candidates: list[str] = []
    try:
        for (val,) in con.execute("SELECT updated_at FROM sports WHERE updated_at != ''"):
            ts = _rfc3339(val, "")
            if ts:
                candidates.append(ts)
        row = con.execute("SELECT value FROM meta WHERE key = 'built_at_utc'").fetchone()
        if row:
            ts = _rfc3339(row[0], "")
            if ts:
                candidates.append(ts)
    except sqlite3.Error:
        pass
    if CHANGELOG_UPDATES:
        candidates.append(_rfc3339(CHANGELOG_UPDATES[0][0]))
    return max(candidates) if candidates else _FALLBACK_UPDATED


def _sport_entries(con: sqlite3.Connection, sport_slug: str) -> tuple[str, list[_AtomEntry]] | None:
    """Build Atom entries for one sport's current rankings, movers, chaos, and recent checkpoints."""
    sport = con.execute(
        "SELECT sport_id, slug, name, current_season, updated_at FROM sports WHERE slug = ?",
        (sport_slug,),
    ).fetchone()
    if sport is None:
        return None

    sport_id = int(sport["sport_id"])
    sport_name = _SPORT_LABELS.get(sport_slug, sport["name"])
    sport_updated = _rfc3339(sport["updated_at"], _site_updated(con))

    season = con.execute(
        """
        SELECT season_id, year, label, latest_checkpoint, updated_at, is_final
        FROM seasons
        WHERE sport_id = ? AND is_ranked = 1
        ORDER BY (year = ?) DESC, year DESC
        LIMIT 1
        """,
        (sport_id, sport["current_season"]),
    ).fetchone()
    if season is None:
        return sport_updated, []

    season_id = int(season["season_id"])
    year = int(season["year"])
    season_label = season["label"] or _year_label(sport_slug, year)
    season_updated = _rfc3339(season["updated_at"], sport_updated)

    cps = con.execute(
        "SELECT checkpoint_id, code, label, sort_order, cutoff_utc, updated_at "
        "FROM checkpoints WHERE season_id = ? ORDER BY sort_order ASC",
        (season_id,),
    ).fetchall()
    if not cps:
        return season_updated, []

    latest_cp = next((c for c in cps if c["code"] == season["latest_checkpoint"]), cps[-1])
    latest_code = latest_cp["code"]
    latest_label = _checkpoint_label(sport_slug, latest_code)
    latest_ts = _rfc3339(latest_cp["updated_at"] or latest_cp["cutoff_utc"], season_updated)

    entries: list[_AtomEntry] = []

    # 1. Current Top-10 rankings highlight
    top_rows = con.execute(
        """
        SELECT r.rank, p.canonical_name, r.rating, r.record_text, r.conference
        FROM rankings r JOIN programs p ON p.program_id = r.program_id
        WHERE r.checkpoint_id = ?
        ORDER BY r.rank ASC LIMIT 10
        """,
        (latest_cp["checkpoint_id"],),
    ).fetchall()
    if top_rows:
        leader = top_rows[0]
        top_text = "; ".join(
            f"#{r['rank']} {r['canonical_name']} ({_fmt_record(r['record_text'])}, {r['rating']})"
            for r in top_rows
        )
        entries.append(_AtomEntry(
            entry_id=f"{PUBLIC_ORIGIN}{season_url(sport_slug, year)}#rankings-{latest_code.lower()}",
            title=f"{season_label} {sport_name} CORS rankings ({latest_label}): #{leader['rank']} {leader['canonical_name']}",
            href=PUBLIC_ORIGIN + season_url(sport_slug, year),
            updated=latest_ts,
            summary=f"Top {len(top_rows)} in {season_label} {sport_name} ({latest_label}): {top_text}.",
        ))

    # 2. Biggest risers & fallers vs baseline checkpoint
    base_code = ranking_movement.baseline_checkpoint(sport_slug, latest_code, [c["code"] for c in cps])
    if base_code is not None:
        base_cp = next((c for c in cps if c["code"] == base_code), None)
        if base_cp is not None:
            curr_map = {
                int(r["program_id"]): r
                for r in con.execute(
                    "SELECT r.program_id, r.rank, r.rating_num, p.canonical_name "
                    "FROM rankings r JOIN programs p ON p.program_id = r.program_id "
                    "WHERE r.checkpoint_id = ?",
                    (latest_cp["checkpoint_id"],),
                )
            }
            prev_map = {
                int(r["program_id"]): r
                for r in con.execute(
                    "SELECT program_id, rank, rating_num FROM rankings WHERE checkpoint_id = ?",
                    (base_cp["checkpoint_id"],),
                )
            }
            deltas: list[tuple[Decimal, int, str, int]] = []
            for pid, cur in curr_map.items():
                prv = prev_map.get(pid)
                if prv is None:
                    continue
                d_cors = Decimal(str(cur["rating_num"])) - Decimal(str(prv["rating_num"]))
                d_rank = int(prv["rank"]) - int(cur["rank"])
                deltas.append((d_cors, d_rank, str(cur["canonical_name"]), int(cur["rank"])))
            if deltas:
                risers = sorted(deltas, key=lambda item: (-item[0], -item[1], item[2]))[:3]
                fallers = sorted(deltas, key=lambda item: (item[0], item[1], item[2]))[:3]
                risers_txt = ", ".join(f"{name} ({d:+.2f}, #{rk})" for d, _, name, rk in risers if d > 0)
                fallers_txt = ", ".join(f"{name} ({d:+.2f}, #{rk})" for d, _, name, rk in fallers if d < 0)
                parts = []
                if risers_txt:
                    parts.append(f"Top risers: {risers_txt}.")
                if fallers_txt:
                    parts.append(f"Steepest drops: {fallers_txt}.")
                if parts:
                    base_label = _checkpoint_label(sport_slug, base_code)
                    entries.append(_AtomEntry(
                        entry_id=f"{PUBLIC_ORIGIN}/{sport_slug}/movers#{year}-{latest_code.lower()}",
                        title=f"{season_label} {sport_name} biggest movers ({latest_label} vs. {base_label})",
                        href=f"{PUBLIC_ORIGIN}/{sport_slug}/movers",
                        updated=latest_ts,
                        summary=" ".join(parts),
                    ))

    # 3. Latest Chaos Index week highlight (degrades cleanly if chaos_weeks empty/absent)
    try:
        chaos = con.execute(
            """
            SELECT week, games, upsets, score
            FROM chaos_weeks
            WHERE sport_id = ? AND year = ? AND scope = 'all' AND score IS NOT NULL
            ORDER BY week DESC LIMIT 1
            """,
            (sport_id, year),
        ).fetchone()
    except sqlite3.Error:
        chaos = None
    if chaos is not None:
        wk = int(chaos["week"])
        score_val = float(chaos["score"])
        score_str = f"{score_val:+.2f}".replace("-", "−")
        entries.append(_AtomEntry(
            entry_id=f"{PUBLIC_ORIGIN}/{sport_slug}/chaos#season-{year}-w{wk}",
            title=f"{season_label} {sport_name} Chaos Index — Week {wk} ({score_str})",
            href=f"{PUBLIC_ORIGIN}/{sport_slug}/chaos?season={year}&week={wk}",
            updated=latest_ts,
            summary=(
                f"Week {wk} of {season_label} {sport_name} recorded a Chaos Index score of {score_str} "
                f"with {int(chaos['upsets']):,} upsets across {int(chaos['games']):,} graded games."
            ),
        ))

    # 4. Recent checkpoints (excluding latest if already covered above, up to 4 earlier editions)
    earlier_cps = [c for c in reversed(cps) if c["checkpoint_id"] != latest_cp["checkpoint_id"]][:4]
    for cp in earlier_cps:
        top3 = con.execute(
            """
            SELECT r.rank, p.canonical_name, r.rating
            FROM rankings r JOIN programs p ON p.program_id = r.program_id
            WHERE r.checkpoint_id = ?
            ORDER BY r.rank ASC LIMIT 3
            """,
            (cp["checkpoint_id"],),
        ).fetchall()
        if not top3:
            continue
        code = cp["code"]
        label = _checkpoint_label(sport_slug, code)
        cp_ts = _rfc3339(cp["updated_at"] or cp["cutoff_utc"], season_updated)
        top3_txt = ", ".join(f"#{r['rank']} {r['canonical_name']} ({r['rating']})" for r in top3)
        entries.append(_AtomEntry(
            entry_id=f"{PUBLIC_ORIGIN}{checkpoint_url(sport_slug, year, code)}",
            title=f"{season_label} {sport_name} — {label} rankings",
            href=PUBLIC_ORIGIN + checkpoint_url(sport_slug, year, code),
            updated=cp_ts,
            summary=f"CORS top 3 for {season_label} {sport_name} ({label}): {top3_txt}.",
        ))

    feed_updated = max((e.updated for e in entries), default=latest_ts)
    return feed_updated, entries


def _changelog_entries(limit: int = 8) -> list[_AtomEntry]:
    entries: list[_AtomEntry] = []
    for idx, (day, title, bullets) in enumerate(CHANGELOG_UPDATES[:limit]):
        slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or f"update-{idx}"
        summary = " ".join(_strip_html(b) for b in bullets)
        entries.append(_AtomEntry(
            entry_id=f"{PUBLIC_ORIGIN}/changelog#{day.isoformat()}-{slug}",
            title=f"Site update: {title}",
            href=f"{PUBLIC_ORIGIN}/changelog",
            updated=_rfc3339(day),
            summary=summary,
        ))
    return entries


def _render_atom(
    *,
    feed_id: str,
    title: str,
    subtitle: str,
    self_href: str,
    alt_href: str,
    updated: str,
    entries: list[_AtomEntry],
) -> bytes:
    root = Element("feed", xmlns=ATOM_NS)
    SubElement(root, "id").text = feed_id
    SubElement(root, "title").text = title
    SubElement(root, "subtitle").text = subtitle
    SubElement(root, "updated").text = updated
    SubElement(root, "link", rel="self", type="application/atom+xml", href=self_href)
    SubElement(root, "link", rel="alternate", type="text/html", href=alt_href)
    author = SubElement(root, "author")
    SubElement(author, "name").text = "SportsRank"

    for item in entries:
        entry = SubElement(root, "entry")
        SubElement(entry, "id").text = item.entry_id
        SubElement(entry, "title").text = item.title
        SubElement(entry, "link", rel="alternate", type="text/html", href=item.href)
        SubElement(entry, "updated").text = item.updated
        SubElement(entry, "summary").text = item.summary

    return tostring(root, encoding="utf-8", xml_declaration=True)


def sport_weekly_feed_xml(con: sqlite3.Connection, sport_slug: str) -> bytes | None:
    """Build the Atom 1.0 weekly digest feed for 'cfb' or 'cbb', or None if unknown/absent."""
    if sport_slug not in _VALID_SPORTS:
        return None
    result = _sport_entries(con, sport_slug)
    if result is None:
        return None
    updated, entries = result
    sport_name = _SPORT_LABELS[sport_slug]
    self_path = SPORT_FEED_PATHS[sport_slug]
    return _render_atom(
        feed_id=PUBLIC_ORIGIN + self_path,
        title=f"SportsRank — {sport_name} weekly digest",
        subtitle=f"CORS power rankings, biggest movers, and Chaos Index updates for {sport_name.lower()}.",
        self_href=PUBLIC_ORIGIN + self_path,
        alt_href=f"{PUBLIC_ORIGIN}/{sport_slug}",
        updated=updated,
        entries=entries,
    )


def _wire_entries(con: sqlite3.Connection, limit: int = 8) -> list[_AtomEntry]:
    entries: list[_AtomEntry] = []
    for row in load_wire_stories(con, sport="all", limit=limit):
        href = str(row["evidence_href"])
        full_href = PUBLIC_ORIGIN + href if href.startswith("/") else href
        entries.append(_AtomEntry(
            entry_id=f"{PUBLIC_ORIGIN}/wire#{row['story_id']}",
            title=f"{row['kicker']}: {row['headline']}",
            href=full_href,
            updated=_rfc3339(str(row["story_date"])),
            summary=str(row["dek"]),
        ))
    return entries


def combined_feed_xml(con: sqlite3.Connection) -> bytes:
    """Build the combined Atom 1.0 feed at /feed.xml across available sports and changelog updates."""
    all_entries: list[_AtomEntry] = []
    updated_candidates: list[str] = [_site_updated(con)]

    all_entries.extend(_wire_entries(con, limit=8))

    for slug in ("cfb", "cbb"):
        result = _sport_entries(con, slug)
        if result is not None:
            sport_updated, entries = result
            updated_candidates.append(sport_updated)
            all_entries.extend(entries[:4])

    all_entries.extend(_changelog_entries(limit=8))
    all_entries.sort(key=lambda e: (e.updated, e.entry_id), reverse=True)
    all_entries = all_entries[:25]

    feed_updated = max(
        [*updated_candidates, *(e.updated for e in all_entries)],
        default=_FALLBACK_UPDATED,
    )
    return _render_atom(
        feed_id=PUBLIC_ORIGIN + FEED_PATH,
        title="SportsRank — College Football & Basketball Rankings",
        subtitle="CORS ratings, movers, Chaos Index highlights, and release notes from SportsRank.",
        self_href=PUBLIC_ORIGIN + FEED_PATH,
        alt_href=PUBLIC_ORIGIN + "/",
        updated=feed_updated,
        entries=all_entries,
    )
