"""Mark 2001-2007 neutral-site football games as neutral and replay what depends on them.

CollegeFootballData lists almost every bowl from these seasons as a home game, so
CORS credited one side with a home advantage it did not have. The reviewed list in
``cfb/neutral_site_corrections.csv`` covers bowls, conference title games and
Army–Navy. Bowls the listed host played in its own stadium stay home games:
Hawai'i in 2002, 2003 and 2006, Boise State in 2002 and New Mexico in 2007.

``--db`` corrects one local archive in place. Without it, the current private pair
is downloaded to ``--data``, corrected there, and described in a manifest that
``scripts/hosted_update.py --upload-archives`` can promote after review. This
script never writes to the private store.

Ratings, impacts, home advantages, past spreads and the model report are replayed.
Issued 2026 spreads, frozen excitement scores and update times keep their values.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import closing
import csv
from decimal import Decimal
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import zlib

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cfb import market_lines, performance
from cfb.cors_v1 import replay_seasons
from cfb.forecast_record import ForecastSelection, GameIdentity, grade_margin
from scripts import hosted_archives
from scripts.hosted_performance import _store_blob
from scripts.hosted_state import DirectoryStore, GcsStore
from web.archive import _scaled, load_cfb_season_inputs, reconstruct_cfb_archive

ROOT = Path(__file__).resolve().parents[1]
CORRECTIONS = ROOT / "cfb/neutral_site_corrections.csv"


def corrections(path: Path = CORRECTIONS) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def mark_neutral(db, rows) -> int:
    """Set the flag on exactly the reviewed games. Any mismatch stops the correction."""
    changed = 0
    for r in rows:
        found = db.execute("""
            SELECT g.game_id,g.neutral_site FROM games g
            JOIN schools h ON h.school_id=g.home_school_id JOIN schools a ON a.school_id=g.away_school_id
            WHERE g.year=? AND g.provider_game_id=? AND h.canonical_name=? AND a.canonical_name=?
            AND g.home_score=? AND g.away_score=?
        """, (int(r["season"]), r["provider_game_id"], r["home"], r["away"],
              int(r["home_score"]), int(r["away_score"]))).fetchall()
        if len(found) != 1:
            raise ValueError(f"Expected one archived game for the {r['season']} {r['event']}, found {len(found)}")
        game_id, neutral = found[0]
        if not neutral:
            db.execute("UPDATE games SET neutral_site=1 WHERE game_id=?", (game_id,))
            changed += 1
    return changed


def replay_ratings(path: Path) -> None:
    """Replay every season's ratings and impacts.

    Update times stay, because no game was added or graded. So does ``home_advantage``,
    which the site reads from ``spread_digests`` instead. See ``replay_spreads``.
    """
    with closing(sqlite3.connect(path)) as db:
        seasons = db.execute("SELECT updated_at,home_advantage,year FROM seasons").fetchall()
        stamp = db.execute("SELECT value FROM meta WHERE key='updated_at'").fetchone()[0]
    reconstruct_cfb_archive(path, updated_at=stamp)
    with closing(sqlite3.connect(path)) as db, db:
        db.executemany("UPDATE seasons SET updated_at=?,home_advantage=? WHERE year=?", seasons)


def replay_spreads(db, replays, current: int) -> int:
    """Store each finished season's replayed lines and home edge. The open season's were issued."""
    changed = 0
    for replay in replays:
        if replay.year >= current:
            continue
        db.execute("UPDATE spread_digests SET hfa_used=? WHERE year=? AND hfa_used IS NOT NULL",
                   (round(replay.hfa_used, 2), replay.year))
        lines = {}
        for week, rows in replay.weekly_spreads.items():
            for r in rows:
                key = week, r["home_team"], r["away_team"], r["neutral_site"] == "True"
                line = _scaled(r["home_handicap"], 100)
                if lines.setdefault(key, line) != line:
                    raise ValueError(f"Conflicting {replay.year} spreads for {key}")
        for game_id, week, home, away, neutral, old in db.execute("""
            SELECT g.game_id,g.week,h.canonical_name,a.canonical_name,g.neutral_site,g.home_handicap FROM games g
            JOIN schools h ON h.school_id=g.home_school_id JOIN schools a ON a.school_id=g.away_school_id
            WHERE g.year=? AND g.home_handicap IS NOT NULL AND g.home_score IS NOT NULL
        """, (replay.year,)).fetchall():
            line = lines.get((week, home, away, bool(neutral)))
            if line is not None and line != old:
                db.execute("UPDATE games SET home_handicap=? WHERE game_id=?", (line, game_id))
                changed += 1
    return changed


def _regrade(row: dict, year: int, game, identifier: str) -> tuple[dict, object]:
    """Grade one archived report row again from the archive's line and court."""
    margin = -Decimal(game["home_handicap"]).scaleb(-2)
    row = dict(row, neutral_site=bool(game["neutral_site"]))
    if margin != -Decimal(row["home_handicap"]):
        row.update(home_handicap=str(-margin),
                   predicted_winner=row["home"] if margin > 0 else row["away"] if margin < 0 else "Pick'em")
    selection = (ForecastSelection.HOME if margin > 0 else ForecastSelection.AWAY if margin < 0
                 else ForecastSelection.LEGACY_UNKNOWN if row["predicted_winner"] == "Unknown (zero line)"
                 else ForecastSelection.PICKEM)
    identity = GameIdentity(identifier, year, row["week"], row["home"], row["away"], "fbs", "fbs",
                            row["neutral_site"])
    actual = Decimal(row["home_score"] - row["away_score"])
    grade = grade_margin(identity, margin, actual, selection)
    row.update(absolute_error=str(grade.absolute_error), straight_up=grade.straight_up.value,
               cors_line_coverage=grade.coverage.value)
    if row["market_status"] == "Compared":
        row.update(market_lines.compare(row, {"home_handicap": row["market_home_handicap"]}, year))
    return row, grade


def regrade_performance(db, current: int) -> int:
    """Bring each finished season's model report in line with its archived spreads."""
    changed = 0
    for year, raw_summary, blob in db.execute(
        "SELECT year,summary_json,report_json_zlib FROM performance_seasons WHERE year<? ORDER BY year", (current,)
    ).fetchall():
        report = json.loads(zlib.decompress(blob))
        archived = defaultdict(list)
        for g in db.execute("""
            SELECT g.week,h.canonical_name AS home,a.canonical_name AS away,g.home_score,g.away_score,
                   g.neutral_site,g.home_handicap FROM games g
            JOIN schools h ON h.school_id=g.home_school_id JOIN schools a ON a.school_id=g.away_school_id
            WHERE g.year=? AND g.home_handicap IS NOT NULL
        """, (year,)):
            archived[g["week"], g["home"], g["away"], g["home_score"], g["away_score"]].append(g)
        games, grades = [], defaultdict(list)
        for number, row in enumerate(report["games"]):
            if row["status"] == "Evaluated":
                key = tuple(row[k] for k in ("week", "home", "away", "home_score", "away_score"))
                if len(archived[key]) != 1:
                    raise ValueError(f"Expected one archived game for the {year} report row {key}")
                row, grade = _regrade(row, year, archived[key][0], f"row-{number}")
                grades[row["week"]].append(grade)
            games.append(row)
        if games == report["games"]:
            continue
        everything = [g for week in sorted(grades) for g in grades[week]]
        summary = {**json.loads(raw_summary), **performance._summary(everything), **market_lines.summarize(games)}
        weekly = [{**w, **performance._summary(grades[w["week"]]),
                   **market_lines.summarize([g for g in games if g["week"] == w["week"]])} for w in report["weekly"]]
        report.update(games=games, summary=summary, weekly=weekly)
        db.execute("UPDATE performance_seasons SET summary_json=?,report_json_zlib=? WHERE year=?",
                   (json.dumps(summary), zlib.compress(json.dumps(report, separators=(",", ":")).encode(), 9), year))
        changed += 1
    if changed:
        summaries = [dict(season=y, **json.loads(raw)) for y, raw in
                     db.execute("SELECT year,summary_json FROM performance_seasons ORDER BY year")]
        columns = ("season", *performance.WEEK_COLUMNS[1:], *market_lines.SUMMARY_COLUMNS)
        _store_blob(db, "seasons.csv", "text/csv; charset=utf-8", performance._csv(summaries, columns).encode())
    return changed


def correct(path: Path, rows: list[dict] | None = None) -> dict:
    """Correct one archive. The file is replaced only after every step succeeds."""
    rows = corrections() if rows is None else rows
    staged = path.with_name(path.name + ".correcting")
    shutil.copyfile(path, staged)
    try:
        with closing(sqlite3.connect(staged)) as db, db:
            marked = mark_neutral(db, rows)
        result = dict(reviewed=len(rows), marked=marked, spreads=0, reports=0)
        if marked:
            replay_ratings(staged)
            replays, _ = replay_seasons(load_cfb_season_inputs(staged), use_fcs=True, use_other=True)
            with closing(sqlite3.connect(staged)) as db, db:
                db.row_factory = sqlite3.Row
                current = int(db.execute("SELECT value FROM meta WHERE key='current_season'").fetchone()[0])
                result["spreads"] = replay_spreads(db, replays, current)
                result["reports"] = regrade_performance(db, current)
                if [tuple(r) for r in db.execute("PRAGMA quick_check")] != [("ok",)]:
                    raise ValueError("Corrected archive failed SQLite quick_check")
            os.replace(staged, path)
        return result
    finally:
        staged.unlink(missing_ok=True)


def prepare(store, data: Path, manifest_path: Path) -> dict:
    """Download the published pair, correct football and describe the candidate for promotion."""
    manifest = hosted_archives.download_archives(store, data)
    result = correct(data / hosted_archives.name("cfb"))
    manifest["candidates"] = {sport: hosted_archives.digest((data / hosted_archives.name(sport)).read_bytes())
                              for sport in hosted_archives.SPORTS}
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest))
    return dict(result, football=manifest["candidates"]["cfb"])


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--db", type=Path, help="correct this local football archive in place")
    source.add_argument("--bucket", default="gs://sportsrank-private-inputs")
    source.add_argument("--state-dir", type=Path, help="use a local object store instead of the bucket")
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--archive-manifest", type=Path, default=Path(".sportsrank/hosted/archives.json"))
    args = parser.parse_args(argv)
    if args.db:
        result = correct(args.db)
    else:
        store = DirectoryStore(args.state_dir) if args.state_dir else GcsStore(args.bucket)
        result = prepare(store, args.data, args.archive_manifest)
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
