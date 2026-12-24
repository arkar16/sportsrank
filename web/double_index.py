"""Cross-sport football + basketball academic-year index ("The Double").

Academic-year pairing convention
--------------------------------
Each row in ``double_years`` pairs one college football fall season ``Y`` with
the immediately following men's college basketball season ``Y + 1``:

* ``academic_year`` stores the fall year ``Y`` (equal to ``cfb_year``).
* ``cbb_year`` equals ``Y + 1``.
* Display labels use ``academic_year_label(Y)`` -> ``"2006–07"`` (matching
  basketball season labels, including century rollovers such as ``"1999–00"``).

Within-season standardization
-----------------------------
For each ranked season in ``season_members``, ratings are standardized across
all rated teams in that sport and season using the population standard
deviation (``ddof=0``):

    z = (rating - mean) / std   (or 0.0 when fewer than 2 teams or std == 0)

A school's combined Double score for an academic year is ``(cfb_z + cbb_z) / 2``.
Rows are marked ``closed = 1`` only when both the CFB and CBB seasons have
``seasons.is_final = 1``; otherwise ``closed = 0`` (provisional).
"""

from __future__ import annotations

from functools import lru_cache
import json
import math
from pathlib import Path
import re
import sqlite3

DEFAULT_ALIASES_PATH = Path(__file__).resolve().parents[1] / "config" / "school_sport_aliases.json"


def academic_year_label(academic_year: int) -> str:
    """Format fall year Y as an academic year label, e.g. 2006 -> '2006–07'."""
    return f"{academic_year}–{(academic_year + 1) % 100:02d}"


def _school_slug(name: str) -> str:
    text = name.strip().casefold().replace("&", " and ")
    text = text.replace("'", "").replace("’", "").replace(".", "")
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")


def has_double_table(con: sqlite3.Connection) -> bool:
    """Return True when the SQLite database includes the double_years table."""
    return (
        con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='double_years'").fetchone()
        is not None
    )


def has_double_rows(con: sqlite3.Connection) -> bool:
    """Return True when double_years exists and contains at least one row."""
    if not has_double_table(con):
        return False
    return con.execute("SELECT 1 FROM double_years LIMIT 1").fetchone() is not None


@lru_cache(maxsize=4)
def _load_aliases_cached(path_str: str) -> tuple[tuple[str, str], ...]:
    path = Path(path_str)
    if not path.is_file():
        return ()
    data = json.loads(path.read_text(encoding="utf-8"))
    raw = data.get("cfb_to_cbb", data) if isinstance(data, dict) else {}
    pairs: list[tuple[str, str]] = []
    for cfb_name, cbb_name in raw.items():
        if not isinstance(cfb_name, str) or not isinstance(cbb_name, str):
            continue
        k, v = cfb_name.strip().casefold(), cbb_name.strip().casefold()
        if k and v:
            pairs.append((k, v))
    return tuple(sorted(pairs))


def load_school_sport_aliases(aliases_path: Path | None = None) -> dict[str, str]:
    """Load casefolded CFB -> CBB canonical-name aliases from JSON config."""
    path = DEFAULT_ALIASES_PATH if aliases_path is None else aliases_path
    return dict(_load_aliases_cached(str(path.resolve())))


def match_cross_sport_programs(
    con: sqlite3.Connection,
    *,
    aliases_path: Path | None = None,
) -> list[dict[str, object]]:
    """Return 1-to-1 matched CFB and CBB program records without bogus merges.

    Matching rules:
    1. Exact case-insensitive match on ``programs.canonical_name``.
    2. Reviewed explicit alias from ``config/school_sport_aliases.json``
       mapping an unmatched CFB ``canonical_name`` to an unclaimed CBB
       ``canonical_name``.
    """
    cfb_rows = con.execute(
        """
        SELECT p.program_id, p.slug, p.canonical_name
        FROM programs p JOIN sports s ON s.sport_id = p.sport_id
        WHERE s.slug = 'cfb'
        ORDER BY p.program_id
        """
    ).fetchall()
    cbb_rows = con.execute(
        """
        SELECT p.program_id, p.slug, p.canonical_name
        FROM programs p JOIN sports s ON s.sport_id = p.sport_id
        WHERE s.slug = 'cbb'
        ORDER BY p.program_id
        """
    ).fetchall()
    if not cfb_rows or not cbb_rows:
        return []

    aliases = load_school_sport_aliases(aliases_path)
    cbb_by_cf = {row[2].casefold(): row for row in cbb_rows}
    claimed_cfb: set[int] = set()
    claimed_cbb: set[int] = set()
    used_slugs: set[str] = set()
    matches: list[dict[str, object]] = []

    def _add_match(cfb_row, cbb_row, *, via_alias: bool) -> None:
        cfb_id, cfb_slug, cfb_name = int(cfb_row[0]), str(cfb_row[1]), str(cfb_row[2])
        cbb_id, cbb_slug, cbb_name = int(cbb_row[0]), str(cbb_row[1]), str(cbb_row[2])
        display_name = cbb_name if via_alias else cfb_name
        slug = _school_slug(display_name) if via_alias else cfb_slug
        if not slug or slug in used_slugs:
            slug = cfb_slug
        if slug in used_slugs:
            slug = f"{slug}-{cfb_id}"
        claimed_cfb.add(cfb_id)
        claimed_cbb.add(cbb_id)
        used_slugs.add(slug)
        matches.append(
            {
                "school_slug": slug,
                "name": display_name,
                "cfb_program_id": cfb_id,
                "cbb_program_id": cbb_id,
                "cfb_slug": cfb_slug,
                "cbb_slug": cbb_slug,
                "via_alias": via_alias,
            }
        )

    # Pass 1: exact case-insensitive canonical_name matches.
    for cfb_row in cfb_rows:
        cf = str(cfb_row[2]).casefold()
        cbb_row = cbb_by_cf.get(cf)
        if cbb_row is not None and int(cbb_row[0]) not in claimed_cbb:
            _add_match(cfb_row, cbb_row, via_alias=False)

    # Pass 2: explicit reviewed aliases for unmatched CFB programs.
    for cfb_row in cfb_rows:
        if int(cfb_row[0]) in claimed_cfb:
            continue
        target_cf = aliases.get(str(cfb_row[2]).casefold())
        if not target_cf:
            continue
        cbb_row = cbb_by_cf.get(target_cf)
        if cbb_row is not None and int(cbb_row[0]) not in claimed_cbb:
            _add_match(cfb_row, cbb_row, via_alias=True)

    return matches


def _season_z_scores(
    con: sqlite3.Connection,
    sport_slug: str,
) -> dict[tuple[int, int], tuple[int, float, float, int]]:
    """Return {(program_id, year): (rank, rating, z, is_final)} for a sport."""
    rows = con.execute(
        """
        SELECT sn.season_id, sn.year, sn.is_final, m.program_id, m.rank, m.rating
        FROM season_members m
        JOIN seasons sn ON sn.season_id = m.season_id
        JOIN sports sp ON sp.sport_id = sn.sport_id
        WHERE sp.slug = ? AND sn.is_ranked = 1
        ORDER BY sn.season_id, m.program_id
        """,
        (sport_slug,),
    ).fetchall()

    by_season: dict[int, list[tuple[int, int, int, int, float]]] = {}
    for season_id, year, is_final, program_id, rank, rating in rows:
        by_season.setdefault(int(season_id), []).append(
            (int(year), int(is_final), int(program_id), int(rank), float(rating))
        )

    result: dict[tuple[int, int], tuple[int, float, float, int]] = {}
    for entries in by_season.values():
        n = len(entries)
        mean = sum(item[4] for item in entries) / n
        variance = sum((item[4] - mean) ** 2 for item in entries) / n
        std = math.sqrt(variance) if n >= 2 else 0.0
        for year, is_final, program_id, rank, rating in entries:
            z = (rating - mean) / std if std > 0.0 else 0.0
            result[(program_id, year)] = (rank, rating, z, is_final)
    return result


def build_double_index(
    con: sqlite3.Connection,
    *,
    aliases_path: Path | None = None,
) -> int:
    """Populate double_years from season_members across CFB (Y) and CBB (Y+1)."""
    if not has_double_table(con):
        return 0
    con.execute("DELETE FROM double_years")
    matches = match_cross_sport_programs(con, aliases_path=aliases_path)
    if not matches:
        return 0

    cfb_stats = _season_z_scores(con, "cfb")
    cbb_stats = _season_z_scores(con, "cbb")
    if not cfb_stats or not cbb_stats:
        return 0

    cfb_years_by_prog: dict[int, list[int]] = {}
    for prog_id, year in cfb_stats:
        cfb_years_by_prog.setdefault(prog_id, []).append(year)

    to_insert: list[tuple] = []
    for pair in matches:
        cfb_pid = int(pair["cfb_program_id"])
        cbb_pid = int(pair["cbb_program_id"])
        for cfb_year in sorted(cfb_years_by_prog.get(cfb_pid, ())):
            cbb_year = cfb_year + 1
            cbb_obs = cbb_stats.get((cbb_pid, cbb_year))
            if cbb_obs is None:
                continue
            cfb_rank, cfb_rating, cfb_z, cfb_final = cfb_stats[(cfb_pid, cfb_year)]
            cbb_rank, cbb_rating, cbb_z, cbb_final = cbb_obs
            score = (cfb_z + cbb_z) / 2.0
            closed = 1 if (cfb_final and cbb_final) else 0
            to_insert.append(
                (
                    pair["school_slug"],
                    pair["name"],
                    cfb_year,
                    cfb_year,
                    cbb_year,
                    cfb_pid,
                    cbb_pid,
                    pair["cfb_slug"],
                    pair["cbb_slug"],
                    cfb_rank,
                    cbb_rank,
                    cfb_rating,
                    cbb_rating,
                    cfb_z,
                    cbb_z,
                    score,
                    closed,
                )
            )

    if to_insert:
        con.executemany(
            """
            INSERT INTO double_years (
                school_slug, name, academic_year, cfb_year, cbb_year,
                cfb_program_id, cbb_program_id, cfb_slug, cbb_slug,
                cfb_rank, cbb_rank, cfb_rating, cbb_rating,
                cfb_z, cbb_z, score, closed
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            to_insert,
        )
    return len(to_insert)


def sister_program_link(
    con: sqlite3.Connection,
    sport_slug: str,
    program_id: int,
) -> tuple[str, str] | None:
    """Return ``(href, label)`` linking a program to its other-sport counterpart."""
    if sport_slug not in ("cfb", "cbb"):
        return None
    other_sport = "cbb" if sport_slug == "cfb" else "cfb"
    other_noun = "basketball" if other_sport == "cbb" else "football"

    # Fast indexed lookup in double_years when present.
    if has_double_table(con):
        id_col = "cfb_program_id" if sport_slug == "cfb" else "cbb_program_id"
        slug_col = "cbb_slug" if sport_slug == "cfb" else "cfb_slug"
        row = con.execute(
            f"SELECT name, {slug_col} FROM double_years WHERE {id_col} = ? LIMIT 1",
            (program_id,),
        ).fetchone()
        if row is not None:
            return f"/{other_sport}/teams/{row[1]}", f"{row[0]} {other_noun}"

    # Fallback: match via programs.canonical_name (+ reviewed aliases when available)
    # so matched schools without overlapping academic years still cross-link.
    prog = con.execute(
        "SELECT canonical_name FROM programs WHERE program_id = ?",
        (program_id,),
    ).fetchone()
    if prog is None:
        return None
    name = str(prog[0])
    target_names = [name]
    aliases = load_school_sport_aliases()
    if sport_slug == "cfb":
        if alias_target := aliases.get(name.casefold()):
            target_names.append(alias_target)
    else:
        cf = name.casefold()
        for cfb_cf, cbb_cf in aliases.items():
            if cbb_cf == cf:
                target_names.append(cfb_cf)

    for candidate in target_names:
        other = con.execute(
            """
            SELECT p.slug, p.canonical_name
            FROM programs p JOIN sports s ON s.sport_id = p.sport_id
            WHERE s.slug = ? AND LOWER(p.canonical_name) = LOWER(?)
            LIMIT 1
            """,
            (other_sport, candidate),
        ).fetchone()
        if other is not None:
            return f"/{other_sport}/teams/{other[0]}", f"{other[1]} {other_noun}"
    return None


def double_school_link(
    con: sqlite3.Connection,
    sport_slug: str,
    program_id: int,
) -> tuple[str, str] | None:
    """Return ``(href, label)`` to ``/double?school=...`` when the program has Double rows."""
    if sport_slug not in ("cfb", "cbb") or not has_double_table(con):
        return None
    id_col = "cfb_program_id" if sport_slug == "cfb" else "cbb_program_id"
    row = con.execute(
        f"SELECT school_slug, name FROM double_years WHERE {id_col} = ? LIMIT 1",
        (program_id,),
    ).fetchone()
    if row is None:
        return None
    return f"/double?school={row[0]}", f"{row[1]} in The Double"
