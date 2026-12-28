"""One offline calibration study per prepaid research slot. No publication path."""
from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from cfb.win_probability import win_probability
from scripts.hosted_archives import download_archives, name
from scripts.hosted_state import GcsStore

BUCKET = "gs://sportsrank-private-inputs"
ROOT = "research/v1"
SLOTS = 100
SPORTS = {"cfb": "football", "cbb": "basketball"}


def validate(sport, year):
    if sport not in SPORTS or type(year) is not int or not 1900 <= year <= 2100:
        raise ValueError("Expected cfb or cbb and a season year")


def study(db, sport, year):
    validate(sport, year)
    rows = db.execute("""
        SELECT home_handicap, home_score, away_score FROM games
        WHERE year=? AND home_handicap IS NOT NULL AND home_score != away_score
        ORDER BY game_id
    """, (year,))
    bins = {}
    error = 0.0
    count = 0
    for handicap, home, away in rows:
        probability = win_probability(-handicap / 100, sport=SPORTS[sport])
        outcome = int(home > away)
        band = min(int(probability * 10), 9) * 10
        group = bins.setdefault(band, dict(games=0, home_wins=0, expected_home_wins=0.0))
        group["games"] += 1
        group["home_wins"] += outcome
        group["expected_home_wins"] += probability
        error += (probability - outcome) ** 2
        count += 1
    if not count:
        raise ValueError("No eligible archived finals")
    return dict(games=count, brier=error / count, home_probability_bins=bins)


def claim(store, month, slot, execution):
    if not 1 <= slot <= SLOTS:
        raise ValueError("Invalid research slot")
    prefix = f"{ROOT}/{month}"
    ledger = json.loads(store.read(f"{prefix}/ledger.json").body)
    if not slot <= len(ledger) <= SLOTS:
        raise ValueError("Unreserved slot")
    spec = ledger[slot - 1]
    validate(**spec)
    store.write(f"{prefix}/runs/{slot}/claim", execution.encode(), 0)
    return spec


def main():
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    if os.environ["MONTH"] != month or os.environ["CLOUD_RUN_TASK_COUNT"] != "1":
        raise ValueError("Expired reservation or extra tasks")
    slot = int(os.environ["SLOT"])
    execution = os.environ["CLOUD_RUN_EXECUTION"]
    store = GcsStore(BUCKET)
    spec = claim(store, month, slot, execution)
    sport = spec["sport"]
    with TemporaryDirectory(dir="/tmp") as tmp:
        data = Path(tmp)
        manifest = download_archives(store, data, sports=[sport])
        uri = (data / name(sport)).as_uri() + "?mode=ro&immutable=1"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            result = study(db, **spec)
    result.update(spec, execution=execution, archive=manifest["archives"][sport],
                  base=Path("/opt/worker-revision").read_text().strip(),
                  revision=os.environ["RESEARCH_REVISION"])
    key = f"{ROOT}/{month}/runs/{slot}/result.json"
    store.write(key, json.dumps(result, allow_nan=False).encode(), 0)
    print(json.dumps(dict(execution=execution, result=key, games=result["games"])))


if __name__ == "__main__":
    main()
