"""Build the small two-sport site database every trial starts with. Runs inside the checkout under test."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import zlib

sys.path.insert(0, ".")
from web.archive import ARCHIVE_DDL, ARCHIVE_SCHEMA_VERSION, update_cbb_archive, update_cfb_archive
from web.export_db import export_from_archives

FOOTBALL = ("Georgia", "Ohio State", "Oregon", "Texas", "Alabama", "Michigan")
BASKETBALL = ("Duke", "Houston", "Illinois", "Kansas", "Purdue", "Connecticut")


def archive(path, sport, year, code, cutoff, schools):
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(ARCHIVE_DDL)
        db.executemany("INSERT INTO meta VALUES (?,?)", (
            ("schema_version", ARCHIVE_SCHEMA_VERSION), ("sport_slug", sport),
            ("current_season", str(year)), ("updated_at", cutoff)))
        db.execute("INSERT INTO seasons(year,label,latest_checkpoint) VALUES (?,?,?)", (year, str(year), code))
        db.execute("INSERT INTO conferences VALUES (0,'')")
        db.executemany("INSERT INTO schools VALUES (?,?,?,?)",
                       [(i, name, name.lower().replace(" ", "-"), 10 + i) for i, name in enumerate(schools, 1)])
        db.execute("INSERT INTO checkpoints(checkpoint_id,year,code,label,sort_order,cutoff_utc) "
                   "VALUES (1,?,?,'Preseason',?,?)", (year, code, -1 if sport == "cfb" else 0, cutoff))
        record = "0-0" if sport == "cfb" else "0–0"
        db.executemany("INSERT INTO rankings VALUES (1,?,?,?,?,0,0,0)",
                       [(i, i, 1500 - 300 * i, record) for i in range(1, len(schools) + 1)])
        if sport == "cfb":
            db.execute("INSERT INTO replay_inputs VALUES (?,'[]',0,?,NULL)", (year, zlib.compress(b"[]")))
    return path


def batch(work, season, games):
    path = work / "games.json"
    path.write_text(json.dumps({"season": season, "games": games}))
    return path


def football_games():
    g, o, r, t, a, m = FOOTBALL
    played = [(12, g, a, 31, 17), (12, o, m, 27, 24), (13, r, t, 20, 23), (13, g, m, 35, 14), (14, o, t, 38, 31), (14, a, r, 28, 27)]
    games = [dict(week=w, home_team=h, away_team=v, home_score=x, away_score=y, neutral_site=False) for w, h, v, x, y in played]
    bowls = [(17, g, r, "Rose Bowl Game", True), (17, a, m, "Citrus Bowl", True), (18, o, t, "CFP First Round Game", False)]
    return games + [dict(week=w, home_team=h, away_team=v, neutral_site=n, postseason=True, game_name=name)
                    for w, h, v, name, n in bowls]


def basketball_games():
    d, h, i, k, p, c = BASKETBALL
    rows = [(1, d, k, "2026-11-04T00:00:00Z", 78, 71), (2, h, p, "2026-11-05T01:00:00Z", 64, 66),
            (3, i, c, "2026-11-06T00:30:00Z", 80, 79), (4, d, h, "2026-12-29T00:00:00Z", None, None),
            (5, k, i, "2026-12-30T01:00:00Z", None, None)]
    return [dict(provider_game_id=n, home_team=a, away_team=b, start_utc=at, neutral_site=False,
                 **({} if x is None else dict(home_score=x, away_score=y))) for n, a, b, at, x, y in rows]


def performance(db):
    sports = dict(db.execute("SELECT slug, sport_id FROM sports"))
    football = [(2026, dict(game_count=700, straight_up_wins=525, straight_up_losses=175, straight_up_ties=0, covers=360,
                            no_covers=330, pushes=10, market_games=640, market_wins=330, market_losses=300, market_pushes=10,
                            market_no_picks=0, missing_market_lines=60, mae=12.4, rmse=15.9, paired_cors_mae=12.5,
                            market_mae=12.1, market_ats_percentage=52.4))]
    basketball = [(2027, dict(games=900, wins=648, losses=252, pick_ems=0, winner_accuracy=0.72, covers=450, no_covers=440,
                              pushes=10, line_coverage=0.506, mae=9.3, rmse=11.8))]
    for sport, rows in (("cfb", football), ("cbb", basketball)):
        db.executemany("INSERT OR REPLACE INTO performance_seasons(sport_id, year, summary_json, report_json_zlib) VALUES (?,?,?,?)",
                       [(sports[sport], year, json.dumps(s), zlib.compress(b"{}")) for year, s in rows])


def build(output):
    with TemporaryDirectory() as name:
        work = Path(name)
        cfb = archive(work / "cfb-archive.sqlite3", "cfb", 2026, "PRESEASON", "2026-08-01T00:00:00Z", FOOTBALL)
        update_cfb_archive(cfb, games_json=batch(work, 2026, football_games()), updated_at="2026-12-08T12:00:00Z")
        cbb = archive(work / "cbb-archive.sqlite3", "cbb", 2027, "W0", "2026-11-02T11:00:00+00:00", BASKETBALL)
        update_cbb_archive(cbb, games_json=batch(work, 2027, basketball_games()), updated_at="2026-12-08T12:00:00Z", mode="daily")
        for path in (cfb, cbb):
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("INSERT OR REPLACE INTO meta VALUES ('built_at_utc','2026-12-08T12:00:00Z')")
        output.parent.mkdir(parents=True, exist_ok=True)
        export_from_archives(work, Path("website"), output, release_id="eval-site")
    with closing(sqlite3.connect(output)) as db, db:
        performance(db)
        # The Rose Bowl has a kickoff time. The other two postseason games have only a date.
        db.executemany("UPDATE games SET start_utc=?, game_date=?, date_only=? WHERE game_name=?", [
            ("2027-01-01T22:00:00+00:00", "2027-01-01", 0, "Rose Bowl Game"),
            ("2026-12-31T05:00:00+00:00", "2026-12-31", 1, "Citrus Bowl"),
            ("2026-12-19T05:00:00+00:00", "2026-12-19", 1, "CFP First Round Game")])


if __name__ == "__main__":
    build(Path(sys.argv[1]).resolve())
