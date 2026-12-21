"""Prepare Estimated NET in a staging copy of the private basketball archive."""

import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cbb.source import EASTERN
from web.archive import _edit_archive
from web.archive_net import record_game_sources, ingest_box_scores, recompute_cbb_net
from web.archive_weekly import instant


def backfill(con, year, history=None, games_json=(), teams_json=None):
    teams, rows = {}, {}
    if history:
        with closing(sqlite3.connect(history.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='teams'").fetchone():
                teams.update((tid, json.loads(raw).get("sourceId")) for tid, raw in db.execute(
                    "SELECT id,raw_json FROM teams WHERE season=?", (year,)))
            rows.update((gid, json.loads(raw)) for gid, raw in db.execute(
                "SELECT id,raw_json FROM games WHERE season=?", (year,)))
    if teams_json:
        teams.update((r["id"], r.get("sourceId")) for r in json.loads(teams_json.read_bytes()))
    for path in games_json:
        rows.update((r["id"], r) for r in json.loads(path.read_bytes()) if r["season"] == year)
    return record_game_sources(con, year, [
        dict(provider_game_id=r["id"], source_game_id=r.get("sourceId"),
             home_source_team_id=r.get("homeTeamSourceId") or teams.get(r["homeTeamId"]),
             away_source_team_id=r.get("awayTeamSourceId") or teams.get(r["awayTeamId"]))
        for r in rows.values()])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path, help="Writable staging cbb-archive.sqlite3")
    parser.add_argument("--year", required=True, type=int, help="Season ending year")
    parser.add_argument("--history", type=Path, help="Retained read-only CBBD history.sqlite3")
    parser.add_argument("--games-json", action="append", type=Path, default=[])
    parser.add_argument("--teams-json", type=Path)
    parser.add_argument("--csv", type=Path, help="Local sportsdataverse team_box_YEAR.csv")
    parser.add_argument("--fetch-espn", action="store_true", help="Fetch missing boxes only")
    parser.add_argument("--cutoff-utc",
                        help="Defaults to the FINAL cutoff for completed seasons, otherwise the season update timestamp")
    parser.add_argument("--as-of-date", help="Defaults to the Eastern date of the cutoff")
    args = parser.parse_args(argv)
    now = datetime.now(timezone.utc).isoformat()
    with _edit_archive(args.db, "cbb") as con:
        season = con.execute("""SELECT coalesce(nullif(c.cutoff_utc,''),s.updated_at)
            FROM seasons s LEFT JOIN checkpoints c ON s.is_final AND c.year=s.year AND c.code='FINAL'
            WHERE s.year=?""", (args.year,)).fetchone()
        if not season:
            parser.error("Season missing from archive")
        cutoff = args.cutoff_utc or season[0]
        if not cutoff:
            parser.error("Season has no cutoff or update timestamp. Supply --cutoff-utc")
        day = args.as_of_date or instant(cutoff).astimezone(EASTERN).date().isoformat()
        sources = backfill(con, args.year, args.history, args.games_json, args.teams_json)
        boxes = ingest_box_scores(con, args.year, cutoff_utc=cutoff, retrieved_at=now, csv_path=args.csv,
                                  fetch_espn=args.fetch_espn)
        result = recompute_cbb_net(con, args.year, as_of_date=day, cutoff_utc=cutoff, updated_at=now)
    print(json.dumps(dict(sources=sources, **boxes, **result)))


if __name__ == "__main__":
    main()
