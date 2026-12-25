# SportsRank

SportsRank publishes college football and men's basketball CORS rankings, forecasts and historical records. An offline export builds the public SQLite database. Cloud Run serves HTML behind Firebase Hosting, including the historical URLs. [Serving decision](docs/adr/0033-serve-dynamic-html-from-sqlite.md)

## Safe offline verification

From a checkout with Python 3.12, uv and Node installed, run the locked checks.

```sh
env -u CFBD_API -u CFBD_API_KEY -u CFBD_PRED_API uv sync --locked
uv run --locked python -m scripts.run_tests
env -u CFBD_API -u CFBD_API_KEY -u CFBD_PRED_API uv run --locked python -m compileall -q cfb cbb web tools scripts tests
npm run verify:hosting
```

`scripts.run_tests` drops the provider keys, uses up to eight cores and keeps scratch databases in memory. Name test files to run only those, such as `python -m scripts.run_tests tests.test_web_site`. Use `python -m unittest` for one class or method.

With the verified private archive pair in `data/`, export the database, check its legacy destinations and start the local site.

```sh
uv run --locked python -m web export --data data --site website
PYTHONPATH=. uv run --locked python scripts/verify_web_parity.py --manifest tests/fixtures/legacy_html_paths.txt.gz
uv run --locked python -m web serve
```

## Update a weekly archive

Authorized operators can obtain the verified private pair using `bash scripts/download_release_archives.sh`. Work on copies. Retain the originals and the acquisition ledger for the cycle. [Archive job operations](docs/operations/cloud-run-archive-jobs.md) · [Schedules, private state and contest procedure](docs/plans/hosted-weekly-archive-pipeline.md) · [Offline research jobs](docs/operations/cloud-research.md)

```sh
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
mkdir -p .sportsrank/weekly
archive_stage=$(mktemp -d .sportsrank/weekly/archive-XXXXXX)
cp data/*-archive.sqlite3 "$archive_stage/"
uv run --locked python -m web.archive update-cfb --db "$archive_stage/cfb-archive.sqlite3" --snapshot-dir /path/to/retained/snapshots --updated-at 2026-11-30T13:00:00Z
uv run --locked python -m web.archive update-cbb --db "$archive_stage/cbb-archive.sqlite3" --games-json /path/to/basketball.json --updated-at 2026-11-30T13:00:00Z
uv run --locked python -m web export --data "$archive_stage" --site website --output "$archive_stage/serving.sqlite3"
```

Football also accepts `--games-json`. Its games use canonical week numbers. Basketball uses the season's ending year. Monday mode freezes the official weekly edition. Use `--mode daily` for provisional basketball rankings and scheduled games. A minimal scheduled basketball batch looks like this.

```json
{"season":2027,"games":[{"provider_game_id":900000001,"home_team":"Duke","away_team":"DePaul","neutral_site":true,"start_utc":"2026-12-03T18:00:00Z"}]}
```

Supply both scores for a final. Keep `date_only` when only the local date is known. Use `home_division` or `away_division` to distinguish a non-Division I opponent with the same name as a roster member. [Archive updater](web/archive.py) · [Archive acceptance cases](tests/test_archive_pipeline.py)

Both updates can resume from a private `*-archive.sqlite3-carryover.json` file beside the staging copy. Keep it with the working copy between updates. The writer checks the historical inputs, model and numeric runtime on every run. Missing or invalid state triggers a full replay, as does a new season. Use `--full-replay` with either update command to rebuild it explicitly. You can discard this file at any time.

Hosted jobs keep one such snapshot per sport under `state/snapshots/<sport>/carryover.json`. It stays outside the released archive pair. Before sealing a scheduled data release, the job independently replays each changed sport from the first season and compares the current ranks and ratings. This runs alongside the export. Retained recovery and dry runs always start from the full history.

### Replay basketball history

An original v3 basketball archive may need tipoff and neutral-court facts from its retained normalized import. Apply the repair to a staging copy, then replay.

```sh
uv run --locked python -m web.archive repair-cbb --db "$archive_stage/cbb-archive.sqlite3" --model-db /path/to/normalized-cbbd.sqlite3
uv run --locked python -m cbb.cors_v1 --archive "$archive_stage/cbb-archive.sqlite3"
```

For a football reconstruction, use `uv run --locked python -m cfb.cors_v1 --archive "$archive_stage/cfb-archive.sqlite3"`. [Football model](docs/adr/0029-adopt-kalman-two-scale-football-cors-v1.md) · [Basketball model](docs/adr/0031-weight-basketball-outcomes-by-pregame-spread.md)

## CORS model performance

The public reports are at `/cfb/performance` and `/cbb/performance`. To evaluate a retained football site, supply the original result and spread sheets. The evaluator can also read a private manifest of selected market lines. [Forecast evaluation decisions](docs/adr/0019-evaluate-predictions-against-market-lines.md)

```sh
uv run --locked python -m scripts.backforecast 2026 --website /path/to/retained/site --from-week 5 --through-week 5
```

## Historical postseason reconstruction

Use a local historical games CSV and a new review directory when reconstructing missing games. The retained source is the authority for later comparisons. [CFB recovery CLI](cfb/README.md) · [Historical recovery evidence](docs/evidence/2026-gate1.md)

```sh
uv run --locked python -m scripts.rebuild_history --games-csv /path/to/games.csv --output .sportsrank/historical-review
```

## Publication

The operating guides cover private archive verification, deployment and live readback. [Publication](docs/operations/direct-publication.md) · [Cloud scheduler](docs/operations/cloud-scheduler.md) · [Open work](https://github.com/arkar16/sportsrank/issues)

The public record book also links to the game excitement methodology and the original historical tables. [Game excitement](docs/plans/2026-game-excitement-scoring-v1.md) · [Source sheets](website/cfb/years/history/) · [Legacy NFL scripts](legacy/README.md)
