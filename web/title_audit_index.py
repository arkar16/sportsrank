"""Chances that each football team was truly the best, and the national titles schools claim.

``export_uncertainty_tables`` stores CORS's joint rating estimates in the serving database.
Databases without them still work: ``season_certainty`` and ``best_team_chances`` then
estimate the same chances from the published ratings alone, and say so.

The serving container holds only ``web/`` and the standard library, so nothing outside the
export may import numpy or ``cfb``.
"""

from __future__ import annotations

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache
import json
import math
import os
from pathlib import Path
import random
import sqlite3
import struct
from urllib.parse import urlencode
import zlib

TITLE_AUDIT_PATH = "/cfb/title-audit"
DEAD_HEAT_PATH = "/cfb/dead-heat"
FIRST_SEASON = 1897

# Copies of the constants in cfb.uncertainty, which explains them. A test keeps the two equal.
CALIBRATED_SCALE, RAW_SCALE = 0.81, 1.0
CALIBRATED_SCALE_RANGE = (0.64, 1.04)
FIXED_NOISE_SCALE = 0.47
CALIBRATION_YEARS, CALIBRATION_FIRST_WEEK = (2017, 2025), 10
DRAWS = 20_000

# --- Claimed national championships -----------------------------------------------------------

CLAIMS_AS_OF = "December 24, 2026"
CLAIMS_SCOPE = (
    "Major-college football titles that a school itself claims. A claim is the school’s own count. "
    "The NCAA does not award this title, and several schools can claim the same season."
)
CLAIMS_SOURCES = (
    ("Claims by school, with each school’s media guide or website cited (Wikipedia)",
     "https://en.wikipedia.org/wiki/College_football_national_championships_in_NCAA_Division_I_FBS#Claims_by_school"),
    ("2021 NCAA FBS record book, major selections by season",
     "https://web.archive.org/web/2022/http://fs.ncaa.org/Docs/stats/football_records/2021/FBS.pdf"),
    ("Army’s 2024 media guide",
     "https://goarmywestpoint.com/documents/2024/8/19/Army_Football_2024_Media_Guide_FINAL.pdf"),
    ("Auburn’s August 2025 decision to recognize nine titles",
     "https://www.on3.com/teams/auburn-tigers/news/auburn-football-now-claims-nine-national-championships-15-conference-titles"),
    ("Missouri’s August 2026 recognition of its 1960 team",
     "https://mutigers.com/news/2026/08/28/mizzou-athletics-to-honor-1960-football-team-as-national-champions"),
)
# How the list was checked on CLAIMS_AS_OF. Of the 270 claims through 2020, the record book
# names a major selector for 262. CLAIM_NOTES covers the other eight.
CLAIMS_CHECK = (
    "The list was checked against a second table organized by season and against the 2021 NCAA record book, "
    "which names a major selector for 262 of the 270 claims through 2020. The other eight are noted. "
    "The five since then were won in the College Football Playoff."
)

# Program slug -> seasons the school claims. Every entry comes from CLAIMS_SOURCES.
CLAIMED_TITLES: dict[str, tuple[int, ...]] = {
    "alabama": (1925, 1926, 1930, 1934, 1941, 1961, 1964, 1965, 1973, 1978, 1979, 1992, 2009, 2011, 2012, 2015,
                2017, 2020),
    "arkansas": (1964,),
    "army": (1914, 1916, 1944, 1945, 1946),
    "auburn": (1910, 1913, 1914, 1957, 1958, 1983, 1993, 2004, 2010),
    "boston-college": (1940,),
    "byu": (1984,),
    "california": (1920, 1921, 1922, 1923, 1937),
    "centre-college-kentucky": (1919,),
    "chicago": (1905, 1913),
    "clemson": (1981, 2016, 2018),
    "colorado": (1990,),
    "columbia": (1875, 1933),
    "cornell": (1915, 1921, 1922, 1923, 1939),
    "dartmouth": (1925,),
    "detroit-mercy": (1928,),
    "florida": (1996, 2006, 2008),
    "florida-state": (1993, 1999, 2013),
    "georgia": (1942, 1980, 2021, 2022),
    "georgia-tech": (1917, 1928, 1952, 1990),
    "harvard": (1890, 1898, 1899, 1910, 1912, 1913, 1919),
    "illinois": (1914, 1919, 1923, 1927, 1951),
    "indiana": (2025,),
    "iowa": (1921, 1922, 1956, 1958, 1960),
    "kentucky": (1950,),
    "lafayette": (1896, 1921, 1926),
    "lsu": (1958, 2003, 2007, 2019),
    "maryland": (1953,),
    "miami": (1983, 1987, 1989, 1991, 2001),
    "michigan": (1901, 1902, 1903, 1904, 1918, 1923, 1932, 1933, 1947, 1948, 1997, 2023),
    "michigan-state": (1951, 1952, 1955, 1957, 1965, 1966),
    "minnesota": (1904, 1934, 1935, 1936, 1940, 1941, 1960),
    "missouri": (1960,),
    "navy": (1926,),
    "nebraska": (1970, 1971, 1994, 1995, 1997),
    "notre-dame": (1924, 1929, 1930, 1943, 1946, 1947, 1949, 1966, 1973, 1977, 1988),
    "ohio-state": (1942, 1954, 1957, 1961, 1968, 1970, 2002, 2014, 2024),
    "oklahoma": (1950, 1955, 1956, 1974, 1975, 1985, 2000),
    "oklahoma-state": (1945,),
    "ole-miss": (1959, 1960, 1962),
    "penn-state": (1982, 1986),
    "pennsylvania": (1894, 1895, 1897, 1904, 1907, 1908, 1924),
    "pittsburgh": (1915, 1916, 1918, 1929, 1931, 1934, 1936, 1937, 1976),
    "princeton": (1869, 1870, 1872, 1873, 1874, 1875, 1877, 1878, 1879, 1880, 1881, 1884, 1885, 1886, 1889, 1893,
                  1894, 1896, 1898, 1899, 1903, 1906, 1911, 1920, 1922, 1933, 1935, 1950),
    "rutgers": (1869,),
    "smu": (1935, 1981, 1982),
    "stanford": (1926, 1940),
    "syracuse": (1959,),
    "tcu": (1935, 1938),
    "tennessee": (1938, 1940, 1950, 1951, 1967, 1998),
    "texas": (1963, 1969, 1970, 2005),
    "texas-a-and-m": (1919, 1927, 1939),
    "ucf": (2017,),
    "ucla": (1954,),
    "usc": (1928, 1931, 1932, 1939, 1962, 1967, 1972, 1974, 1978, 2003, 2004),
    "washington": (1960, 1991),
    "yale": (1872, 1874, 1876, 1877, 1879, 1880, 1881, 1882, 1883, 1884, 1886, 1887, 1888, 1891, 1892, 1893, 1894,
             1895, 1897, 1900, 1901, 1902, 1905, 1906, 1907, 1909, 1927),
}
_NO_SELECTOR = "The 2021 NCAA record book lists no major selector for this claim."
CLAIM_NOTES: dict[tuple[str, int], str] = {
    **{("auburn", year): _NO_SELECTOR for year in (1910, 1914, 1958, 2004)},
    ("boston-college", 1940): _NO_SELECTOR,
    ("columbia", 1933): _NO_SELECTOR,
    ("pennsylvania", 1907): _NO_SELECTOR,
    ("pittsburgh", 1934): _NO_SELECTOR,
    ("usc", 2004): "The BCS vacated its 2004 title. USC keeps the Associated Press title and its claim.",
}

# --- Stored estimates -------------------------------------------------------------------------

UNCERTAINTY_SCHEMA_DDL = """
-- CORS's joint estimate of every FBS rating at one checkpoint. program_ids is a JSON list in matrix order,
-- snapshot is cfb.uncertainty.pack_posterior_snapshot, and scale is the calibration behind rank_certainty.
CREATE TABLE IF NOT EXISTS rating_posteriors (
    checkpoint_id INTEGER PRIMARY KEY REFERENCES checkpoints(checkpoint_id),
    scale REAL NOT NULL,
    program_ids TEXT NOT NULL,
    snapshot BLOB NOT NULL
);

-- Each team's chance of truly being #1 and the middle 80% of its ranks, calibrated and with the raw covariance.
CREATE TABLE IF NOT EXISTS rank_certainty (
    checkpoint_id INTEGER NOT NULL REFERENCES checkpoints(checkpoint_id),
    program_id INTEGER NOT NULL REFERENCES programs(program_id),
    p_first REAL NOT NULL, rank_p10 INTEGER NOT NULL, rank_p50 INTEGER NOT NULL, rank_p90 INTEGER NOT NULL,
    raw_p_first REAL NOT NULL, raw_p10 INTEGER NOT NULL, raw_p90 INTEGER NOT NULL,
    PRIMARY KEY(checkpoint_id, program_id)
) WITHOUT ROWID;
"""


def _has_table(con: sqlite3.Connection, name: str) -> bool:
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def has_uncertainty_tables(con: sqlite3.Connection) -> bool:
    """False for databases exported before these tables, and for ones where they are empty."""
    return (_has_table(con, "rating_posteriors") and _has_table(con, "rank_certainty")
            and con.execute("SELECT 1 FROM rank_certainty LIMIT 1").fetchone() is not None)


def export_uncertainty_tables(
    con: sqlite3.Connection,
    archive: Path | None = None,
    *,
    season_inputs=None,
    draws: int = DRAWS,
) -> dict[str, int]:
    """Fill both tables from a replay of the football archive, after rankings are in place.

    Finished seasons keep their final ratings. The open season keeps every published week.
    A checkpoint whose published ratings differ from the replay is skipped, never approximated.
    """
    from cfb.cors_v1 import rounded
    from cfb.uncertainty import PRESEASON_WEEK, draw_rank_probabilities, iter_posteriors, pack_posterior_snapshot

    con.executescript(UNCERTAINTY_SCHEMA_DDL)
    con.execute("DELETE FROM rank_certainty")
    con.execute("DELETE FROM rating_posteriors")
    stats = {"cfb_posteriors": 0, "cfb_posteriors_skipped": 0}
    if season_inputs is None:
        if archive is None:
            raise ValueError("pass a football archive or its season inputs")
        from .archive import load_cfb_season_inputs
        season_inputs = load_cfb_season_inputs(Path(archive))
    wanted = defaultdict(list)
    for year, final, code, checkpoint_id in con.execute(
        "SELECT s.year,s.is_final,c.code,c.checkpoint_id FROM checkpoints c JOIN seasons s USING(season_id) "
        "JOIN sports sp USING(sport_id) WHERE sp.slug='cfb' AND s.is_ranked=1"
    ).fetchall():
        if not final or code == "FINAL":
            wanted[year].append((code, checkpoint_id))
    stored = {checkpoint_id for entries in wanted.values() for _, checkpoint_id in entries}
    published = defaultdict(dict)
    for checkpoint_id, program_id, name, rating in con.execute(
        "SELECT r.checkpoint_id,r.program_id,p.canonical_name,r.rating_num FROM rankings r "
        "JOIN programs p USING(program_id) JOIN sports sp USING(sport_id) WHERE sp.slug='cfb'"
    ):
        if checkpoint_id in stored:
            published[checkpoint_id][name] = program_id, rating
    open_years = [s.year for s in season_inputs if not s.is_final]
    found = []
    for replay, snapshots in iter_posteriors(season_inputs, weekly_years=open_years):
        for code, checkpoint_id in wanted.get(replay.year, ()):
            if code == "PRESEASON":
                week = PRESEASON_WEEK
            elif code == "FINAL":
                week = replay.max_completed_week
            else:
                week = min(int(code[1:]), replay.max_completed_week)  # Trailing idle weeks repeat the last one.
            snapshot, rows = snapshots.get(week), published[checkpoint_id]
            if snapshot is None or {name: rating for name, (_, rating) in rows.items()} != {
                    name: rounded(value) for name, value in zip(snapshot.teams, snapshot.mu)}:
                stats["cfb_posteriors_skipped"] += 1
            else:
                found.append((checkpoint_id, [rows[name][0] for name in snapshot.teams], snapshot))

    def chances(entry):
        return [draw_rank_probabilities(entry[2].mu, entry[2].cov, scale=scale, draws=draws)
                for scale in (CALIBRATED_SCALE, RAW_SCALE)]

    with ThreadPoolExecutor(max_workers=min(4, os.cpu_count() or 1)) as pool:
        for (checkpoint_id, ids, snapshot), (fitted, raw) in zip(found, pool.map(chances, found)):
            con.execute("INSERT INTO rating_posteriors VALUES (?,?,?,?)", (
                checkpoint_id, CALIBRATED_SCALE, json.dumps(ids, separators=(",", ":")),
                pack_posterior_snapshot(snapshot.mu, snapshot.cov)))
            con.executemany("INSERT INTO rank_certainty VALUES (?,?,?,?,?,?,?,?,?)", zip(
                [checkpoint_id] * len(ids), ids,
                fitted.p_first.tolist(), fitted.rank_p10.tolist(), fitted.rank_p50.tolist(), fitted.rank_p90.tolist(),
                raw.p_first.tolist(), raw.rank_p10.tolist(), raw.rank_p90.tolist()))
    stats["cfb_posteriors"] = len(found)
    return stats


# --- Reading, with an estimate for databases that lack the tables ------------------------------

# Without the covariance, treat ratings as independent. The variance of one rating follows the
# season's average count of rated opponents. Fitted to the top 12 of every season, 1897-2026.
# Against the exact figures, the #1 team's chance is off by one point on average and five at most since 1936.
_ESTIMATE_BASE, _ESTIMATE_PER_GAME = 23.4, 90.3
_ESTIMATE_DRAWS, _ESTIMATE_SEED = 2_000, 20261224


@dataclass(frozen=True)
class TeamChance:
    program_id: int
    slug: str
    school: str
    mark_path: str | None
    rank: int
    rating: float
    record: str
    p_first: float
    band: tuple[int, int]
    raw_p_first: float
    raw_band: tuple[int, int]


@dataclass(frozen=True)
class SeasonCertainty:
    year: int
    label: str
    checkpoint_id: int | None  # None when the chances are estimated from ratings alone.
    checkpoint: str
    is_final: bool
    variance: float | None
    teams: tuple[TeamChance, ...]  # In published rank order.

    @property
    def estimated(self) -> bool:
        return self.checkpoint_id is None


@dataclass(frozen=True)
class SeasonChance:
    """One team's chance of being the best in one finished season."""

    year: int
    program_id: int
    slug: str
    school: str
    mark_path: str | None
    rank: int
    record: str
    p_first: float
    raw_p_first: float

    @property
    def claimed(self) -> bool:
        return self.year in CLAIMED_TITLES.get(self.slug, ())


@dataclass(frozen=True)
class ProgramAudit:
    slug: str
    school: str
    mark_path: str | None
    claimed_total: int
    claimed: int  # Claims in finished seasons that CORS rates. Credits cover the same seasons.
    credits: float
    raw_credits: float
    strongest_unclaimed: SeasonChance | None
    weakest_claimed: SeasonChance | None

    @property
    def gap(self) -> float:
        return self.claimed - self.credits


@dataclass(frozen=True)
class PairChance:
    gap: float
    p_stronger: float
    p_wins_game: float


def _normal_cdf(z: float) -> float:
    return 0.5 * math.erfc(-z / math.sqrt(2.0))


def _estimated_first(ratings: list[float], sd: float) -> list[float]:
    """Chance that each of several independent normal strengths is the largest.

    Integrates over the best team's strength in steps of sd/4. Teams 7 sd behind the leader get zero.
    """
    top = max(ratings)
    near = [(i, (r - top) / sd) for i, r in enumerate(ratings) if r > top - 7 * sd]
    chances = [0.0] * len(ratings)
    for step in range(-20, 25):
        z = [(i, step / 4 - offset) for i, offset in near]
        below = [_normal_cdf(value) for _, value in z]
        everyone = math.prod(below)
        for (i, value), share in zip(z, below):
            if share:
                chances[i] += math.exp(-value * value / 2) * everyone / share
    total = sum(chances)
    return [c / total for c in chances]


def _estimated_bands(ratings: list[float], variance: float, scales) -> list[list[tuple[int, int]]]:
    """The middle 80% of each team's ranks at each scale, from seeded draws of independent strengths."""
    teams, rng = range(len(ratings)), random.Random(_ESTIMATE_SEED)
    spreads = [math.sqrt(scale * variance) for scale in scales]
    ranks = [[[] for _ in teams] for _ in scales]
    for _ in range(_ESTIMATE_DRAWS):
        noise = [rng.gauss(0.0, 1.0) for _ in teams]
        for sd, by_team in zip(spreads, ranks):
            strengths = [r + sd * z for r, z in zip(ratings, noise)]
            for place, i in enumerate(sorted(teams, key=strengths.__getitem__, reverse=True), 1):
                by_team[i].append(place)
    low, high = (math.ceil(share * _ESTIMATE_DRAWS) - 1 for share in (0.1, 0.9))
    return [[(places[low], places[high]) for places in map(sorted, by_team)] for by_team in ranks]


def _read_pair(blob: bytes, count: int, i: int, j: int) -> tuple[float, float]:
    """The rating gap and its variance for two teams in a packed snapshot, without numpy."""
    magic, k = struct.unpack_from("<8sI", blob)
    planes = zlib.decompress(blob[12:])
    size = k + k * (k + 1) // 2
    if magic != b"CORSCOV1" or k != count or len(planes) != 4 * size:
        raise ValueError("not a rating posterior snapshot for these teams")

    def value(n):
        return struct.unpack("<f", bytes(planes[n + plane * size] for plane in range(4)))[0]

    def covariance(a, b):
        a, b = min(a, b), max(a, b)
        return value(k + a * k - a * (a - 1) // 2 + b - a)

    return value(i) - value(j), covariance(i, i) + covariance(j, j) - 2 * covariance(i, j)


def _sport_id(con) -> int | None:
    row = con.execute("SELECT sport_id FROM sports WHERE slug='cfb'").fetchone()
    return row[0] if row else None


def _summary_rows(con, year: int | None = None):
    """Closing ratings by season, best first. These carry the estimate when no covariance is stored."""
    if not _has_table(con, "season_records_summary"):
        return []
    return con.execute(
        "SELECT r.year,s.label,s.latest_checkpoint,r.is_final,r.program_id,p.slug,p.canonical_name,p.mark_path,"
        "r.closing_rank,r.closing_cors,r.record_text,r.rated_opponents "
        "FROM season_records_summary r JOIN programs p USING(program_id) "
        "JOIN seasons s ON s.sport_id=r.sport_id AND s.year=r.year "
        "WHERE r.sport_id=? AND (? IS NULL OR r.year=?) ORDER BY r.year,r.closing_rank",
        (_sport_id(con), year, year)).fetchall()


def _estimate_variance(rows) -> float:
    return _ESTIMATE_BASE + _ESTIMATE_PER_GAME / (1 + sum(r["rated_opponents"] for r in rows) / len(rows))


@lru_cache(maxsize=4)
def available_checkpoints(con: sqlite3.Connection) -> dict[int, tuple[tuple[int, str, str], ...]]:
    """Season -> stored checkpoints as (id, code, label), oldest first. Seasons to be estimated have none."""
    seasons = defaultdict(list)
    if has_uncertainty_tables(con):
        for r in con.execute(
            "SELECT s.year,c.checkpoint_id,c.code,c.label FROM rating_posteriors JOIN checkpoints c USING(checkpoint_id) "
            "JOIN seasons s USING(season_id) ORDER BY s.year,c.sort_order"
        ):
            seasons[r["year"]].append((r["checkpoint_id"], r["code"], r["label"]))
    if _has_table(con, "season_records_summary"):
        for (year,) in con.execute("SELECT DISTINCT year FROM season_records_summary WHERE sport_id=?", (_sport_id(con),)):
            seasons.setdefault(year, [])
    return {year: tuple(stored) for year, stored in sorted(seasons.items())}


@lru_cache(maxsize=32)
def season_certainty(con: sqlite3.Connection, year: int, code: str = "") -> SeasonCertainty | None:
    """Every team's chance of truly being #1 at one checkpoint, by default the season's latest."""
    stored = available_checkpoints(con).get(year)
    if stored is None:
        return None
    if stored:
        season = con.execute("SELECT label,is_final,latest_checkpoint FROM seasons WHERE sport_id=? AND year=?",
                             (_sport_id(con), year)).fetchone()
        by_code = {entry[1]: entry for entry in stored}
        checkpoint_id, _, label = by_code.get(code) or by_code.get(season["latest_checkpoint"]) or stored[-1]
        teams = tuple(
            TeamChance(r["program_id"], r["slug"], r["canonical_name"], r["mark_path"], r["rank"], r["rating_num"],
                       r["record_text"], r["p_first"], (r["rank_p10"], r["rank_p90"]),
                       r["raw_p_first"], (r["raw_p10"], r["raw_p90"]))
            for r in con.execute(
                "SELECT r.rank,r.rating_num,r.record_text,p.slug,p.canonical_name,p.mark_path,c.* FROM rank_certainty c "
                "JOIN rankings r USING(checkpoint_id,program_id) JOIN programs p USING(program_id) "
                "WHERE c.checkpoint_id=? ORDER BY r.rank", (checkpoint_id,)))
        return SeasonCertainty(year, season["label"], checkpoint_id, label, bool(season["is_final"]), None, teams)
    rows = _summary_rows(con, year)
    if not rows:
        return None
    ratings, variance = [r["closing_cors"] for r in rows], _estimate_variance(rows)
    scales, parts = (CALIBRATED_SCALE, RAW_SCALE), []
    for scale, bands in zip(scales, _estimated_bands(ratings, variance, scales)):
        parts += [_estimated_first(ratings, math.sqrt(scale * variance)), bands]
    label = "Final" if rows[0]["is_final"] else "Latest ratings"
    return SeasonCertainty(year, rows[0]["label"], None, label, bool(rows[0]["is_final"]), variance, tuple(
        TeamChance(r["program_id"], r["slug"], r["canonical_name"], r["mark_path"], r["closing_rank"],
                   r["closing_cors"], r["record_text"], *chances)
        for r, *chances in zip(rows, *parts)))


def pair_chances(con: sqlite3.Connection, season: SeasonCertainty, first: TeamChance, second: TeamChance,
                 ) -> tuple[PairChance, PairChance]:
    """How likely ``first`` is stronger than ``second``: calibrated, then with the raw covariance.

    The chance of winning a neutral-site game is the same in both. It uses the site's win-chance formula.
    """
    from .render import _win_probability

    if season.estimated:
        gap, variance = first.rating - second.rating, 2 * season.variance
    else:
        ids, blob = con.execute("SELECT program_ids,snapshot FROM rating_posteriors WHERE checkpoint_id=?",
                                (season.checkpoint_id,)).fetchone()
        ids = json.loads(ids)
        gap, variance = _read_pair(blob, len(ids), ids.index(first.program_id), ids.index(second.program_id))
    wins = _win_probability(gap, sport_slug="cfb")
    return tuple(PairChance(gap, _normal_cdf(gap / math.sqrt(scale * variance)), wins)
                 for scale in (CALIBRATED_SCALE, RAW_SCALE))


@lru_cache(maxsize=4)
def best_team_chances(con: sqlite3.Connection) -> tuple[tuple[SeasonChance, ...], frozenset[int]]:
    """Every team in every finished season, and the seasons whose chances are estimated from ratings alone."""
    chances, exact = [], set()
    if has_uncertainty_tables(con):
        for r in con.execute(
            "SELECT s.year,c.program_id,p.slug,p.canonical_name,p.mark_path,r.rank,r.record_text,c.p_first,c.raw_p_first "
            "FROM rank_certainty c JOIN rankings r USING(checkpoint_id,program_id) JOIN checkpoints cp USING(checkpoint_id) "
            "JOIN seasons s USING(season_id) JOIN programs p USING(program_id) "
            "WHERE s.is_final=1 AND cp.code='FINAL' ORDER BY s.year,r.rank"
        ):
            chances.append(SeasonChance(*r))
            exact.add(r["year"])
    seasons = defaultdict(list)
    for r in _summary_rows(con):
        if r["is_final"] and r["year"] not in exact:
            seasons[r["year"]].append(r)
    for year, rows in seasons.items():
        ratings, variance = [r["closing_cors"] for r in rows], _estimate_variance(rows)
        fitted, raw = (_estimated_first(ratings, math.sqrt(scale * variance))
                       for scale in (CALIBRATED_SCALE, RAW_SCALE))
        chances += [SeasonChance(year, r["program_id"], r["slug"], r["canonical_name"], r["mark_path"],
                                 r["closing_rank"], r["record_text"], p, q) for r, p, q in zip(rows, fitted, raw)]
    return tuple(sorted(chances, key=lambda c: (c.year, c.rank))), frozenset(seasons)


def _audit(seasons: list[SeasonChance]) -> ProgramAudit:
    latest = seasons[-1]
    claimed = [c for c in seasons if c.claimed]
    return ProgramAudit(
        latest.slug, latest.school, latest.mark_path, len(CLAIMED_TITLES.get(latest.slug, ())), len(claimed),
        sum(c.p_first for c in seasons), sum(c.raw_p_first for c in seasons),
        max((c for c in seasons if not c.claimed), key=lambda c: (c.p_first, c.year), default=None),
        min(claimed, key=lambda c: (c.p_first, c.year), default=None))


@lru_cache(maxsize=4)
def program_audits(con: sqlite3.Connection) -> dict[str, ProgramAudit]:
    """Claims and credits for every program with a finished CORS season, most credits first."""
    seasons = defaultdict(list)
    for chance in best_team_chances(con)[0]:
        seasons[chance.slug].append(chance)
    audits = [_audit(chances) for chances in seasons.values()]
    return {a.slug: a for a in sorted(audits, key=lambda a: (-a.credits, a.school))}


# --- Text shared by the pages and the File panels ----------------------------------------------


def percent(chance: float) -> str:
    """Whole percentages, with one decimal below 10%. Never a false 0% or 100%."""
    value = 100 * chance
    if value < 0.1:
        return "<0.1%"
    if value < 9.95:
        return f"{value:.1f}%"
    return ">99%" if value > 99 else f"{value:.0f}%"


def band_text(band: tuple[int, int]) -> str:
    return f"#{band[0]}" if band[0] == band[1] else f"#{band[0]}–#{band[1]}"


def dead_heat_season_panel(con, sport_slug, program_id, year) -> dict | None:
    """The Season File's answer to "how sure is this rank?"."""
    if sport_slug != "cfb" or (season := season_certainty(con, year)) is None:
        return None
    team = next((t for t in season.teams if t.program_id == program_id), None)
    if team is None:
        return None
    was = "was" if season.is_final else "is"
    note = "; estimated from ratings alone" if season.estimated else ""
    if team.p_first >= 0.01:
        headline = f"{percent(team.p_first)} best team"
        verdict = (f"CORS ranks {team.school} #{team.rank} with a {percent(team.p_first)} chance it truly "
                   f"{was} best (raw {percent(team.raw_p_first)}{note}).")
        accent = "true" if team.p_first >= 0.5 else "mixed"
    else:
        headline = f"Likely {band_text(team.band)}"
        verdict = (f"CORS ranks {team.school} #{team.rank}, with the middle 80% of likely true ranks "
                   f"from #{team.band[0]} to #{team.band[1]}{note.replace('; ', ' (') + ')' if note else ''}.")
        accent = ""
    return {
        "key": "dead-heat", "category": "ratings", "label": "How Sure Is It?", "headline": headline, "verdict": verdict,
        "href": f"{DEAD_HEAT_PATH}?" + urlencode({"season": year, "a": team.slug}), "accent": accent,
        "card_text": headline,
    }


def title_audit_history_panel(con, sport_slug, program_id) -> dict | None:
    """The Program History File's claimed titles against CORS credits."""
    if sport_slug != "cfb":
        return None
    program = con.execute("SELECT slug FROM programs WHERE program_id=?", (program_id,)).fetchone()
    audit = program_audits(con).get(program[0]) if program else None
    if audit is None or not (audit.claimed or audit.credits >= 0.5):
        return None
    claims = f"{audit.claimed} claimed"
    scope = f" since {FIRST_SEASON}" if audit.claimed_total != audit.claimed else ""
    titles = "title" if audit.claimed == 1 else "titles"
    extras = []
    best = audit.strongest_unclaimed
    if best and best.p_first >= 0.1:
        extras.append(f"strongest unclaimed {best.year} at {percent(best.p_first)}")
    if best_team_chances(con)[1]:
        extras.append("estimated from ratings alone")
    suffix = f" ({'; '.join(extras)})" if extras else ""
    verdict = (f"{audit.school} claims {audit.claimed or 'no'} national {titles}{scope}, and CORS credits "
               f"{audit.credits:.1f} seasons as best{suffix}.")
    return {
        "key": "title-audit", "category": "history", "label": "Title Audit",
        "headline": f"{claims}, {audit.credits:.1f} credited", "verdict": verdict,
        "href": f"{TITLE_AUDIT_PATH}?" + urlencode({"team": audit.slug}) + "#school",
        "accent": "rise" if audit.gap <= -0.5 else "fall" if audit.gap >= 0.5 else "",
        "card_text": f"{claims}, {audit.credits:.1f} credited",
    }
