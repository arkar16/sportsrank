# SportsRank

SportsRank publishes football and men’s basketball CORS rankings, game forecasts
and historical records. An offline export compiles the public SQLite release.
Cloud Run serves complete HTML behind Firebase Hosting. Historical HTML links
permanently redirect to their corresponding archive views.

## Current work

Start with [current work](docs/work/current.md) for active tasks and their
acceptance records. Historical recovery evidence is indexed in
[Gate 1 evidence](docs/evidence/2026-gate1.md). The
[recovery contract](docs/plans/2026-p0-recovery-and-backfill.md) and
[publication runbook](docs/operations/direct-publication.md) describe the historical recovery and current release process.

## Repository navigation

| Area | Purpose |
| --- | --- |
| [CFB CLI/runtime](cfb/) | Supported college-football ranking command-line interface and runtime. See [cfb/README.md](cfb/README.md) for usage. |
| [Website](website/) | Static assets and historical source sheets. Sport archives live in private GCS. |
| `tests/` | Automated tests for the ranking runtime and published-site contracts. |
| [Docs](docs/) | ADRs (`docs/adr/`), plans (`docs/plans/`), and operational notes (`docs/operations/`). |
| [Architecture](docs/architecture/overview.md) | Current module boundaries and deferred architecture. |
| [Current work](docs/work/current.md) | Active tasks and acceptance records. |
| [Legacy NFL](legacy/nfl/) | Unsupported historical standalone NFL experiments and their preserved direct script entry point. |
| [Archive pipeline](web/archive.py) | Offline sport archive updates, model replay and historical import. |

The recovery contract above owns product requirements. Use
[CFB CLI documentation](cfb/README.md) for supported recovery interfaces.

## Local working files

Keep private inputs and generated review output in the ignored `.sportsrank/`
directory. The root `.scratch/` directory holds local investigation and release
evidence; the root `error.log` is a legacy runtime log. Both are ignored to keep
them out of accidental staging. Ignoring these paths does not delete or back up
their contents. Preserve evidence needed by active tasks and publication.

## Update a weekly archive

To activate the three Google Cloud timers or restore the GitHub schedule, use
the [timer setup and recovery guide](docs/operations/cloud-scheduler.md).

From an authorized environment with gcloud credentials, `bash scripts/download_release_archives.sh`
downloads the verified private pair to the ignored `data/` directory. Work in a
staging directory with writable copies of both archives. The football
command accepts a verified Season Snapshot cache directory or a game batch.
Basketball takes a game batch. Its default `--mode monday` freezes the next
official weekly edition. Use `--mode daily` for the provisional live rankings
and refreshed upcoming schedule between Mondays. The
[hosted update runbook](docs/plans/hosted-weekly-archive-pipeline.md) covers
acquisition, the shared request allowance, and cutover. Both commands update only the active season and roll back
the transaction on an invalid batch or failed integrity check. Use a timestamp
with a UTC offset to reproduce the edition boundary.

```sh
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
mkdir -p .sportsrank/weekly
archive_stage=$(mktemp -d .sportsrank/weekly/archive-XXXXXX)
cp data/*-archive.sqlite3 "$archive_stage/"
```

For an original v3 basketball copy with missing tipoffs, apply the
[one-time repair](#replay-basketball-history) before updating basketball.
Run each sport's command with its retained inputs.

```sh
uv run --locked python -m web.archive update-cfb --db "$archive_stage/cfb-archive.sqlite3" --snapshot-dir /path/to/retained/snapshots --updated-at 2026-11-30T13:00:00Z
uv run --locked python -m web.archive update-cbb --db "$archive_stage/cbb-archive.sqlite3" --games-json /path/to/basketball.json --updated-at 2026-11-30T13:00:00Z
uv run --locked python -m web export --data "$archive_stage" --site website --output "$archive_stage/serving.sqlite3"
```

For either sport the JSON object contains the integer `season` and a `games`
array. Use archive school names for `home_team` and `away_team`. Supply both
nonnegative integer fields `home_score` and `away_score` for a final. Leave
both absent or null for a scheduled game. Each new game needs a boolean
`neutral_site`. Optional boolean fields include `conference_game` and
`postseason`. Repeating a batch preserves the existing game IDs and final
scores. Conflicting final scores require a separate correction.

- Football batches use `--games-json` in place of `--snapshot-dir`. Each row
  needs a canonical integer `week`. Include `provider_game_id` when available.
  For a non-FBS opponent, specify its `home_division` or `away_division`.
- Basketball uses the season's ending year. Each row needs a numeric
  `provider_game_id`. Supply an offset-qualified `start_utc` for a new fixture.
  `date_only: true` indicates an unknown tipoff on the named local date.
  Specify `home_division` or `away_division` as `non-d1` for an opponent that
  shares a roster member's name. Basketball derives the week from the tipoff.

For example, this synthetic basketball batch describes a neutral-site fixture.

```json
{"season":2027,"games":[{"provider_game_id":900000001,"home_team":"Duke","away_team":"DePaul","neutral_site":true,"start_utc":"2026-12-03T18:00:00Z"}]}
```

### Replay basketball history

The original v3 basketball archive imported supplemental games with a calendar
date and omitted their tipoff precision and neutral-court facts. For an archive
with empty `games.start_utc` values, run the one-time repair on the staging
copy **before** a basketball update or replay. Supply the normalized CBBD
database used for that archive's historical import. Repair checks game IDs,
teams, dates and existing scores, then fills time and venue fields. Repeating
the command on a repaired archive changes zero rows. Archive builds from
complete historical inputs include this repair.

```sh
uv run --locked python -m web.archive repair-cbb --db "$archive_stage/cbb-archive.sqlite3" --model-db /path/to/normalized-cbbd.sqlite3
```

Replay directly from the repaired copy.

```sh
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 uv run --locked python -m cbb.cors_v1 --archive "$archive_stage/cbb-archive.sqlite3"
```

After repair, the sport archive supplies all replay inputs from 1949 onward.
`python -m web.archive reconstruct-cbb --db <copy>` runs the same replay. For a test
checkout whose private archive still needs the repair, set
`SPORTSRANK_TEST_CBB_MODEL_DB` to the normalized source path to exercise
the 79-season integration tests.

## Safe offline verification

Python 3.12 and the locked dependencies are required:

```sh
env -u CFBD_API -u CFBD_API_KEY -u CFBD_PRED_API uv sync --locked
env -u CFBD_API -u CFBD_API_KEY -u CFBD_PRED_API uv run --locked python -m unittest discover -s tests -v
env -u CFBD_API -u CFBD_API_KEY -u CFBD_PRED_API uv run --locked python -m compileall -q cfb cbb web tools scripts tests
npm run verify:hosting
```

With the private pair in `data/`, validate the complete release as well.

```sh
uv run --locked python -m web export --data data --site website
PYTHONPATH=. uv run --locked python scripts/verify_web_parity.py --manifest tests/fixtures/legacy_html_paths.txt.gz
```

Portable CI runs the offline suite on every pull request and main push, with
superseded runs cancelled. Feature-branch pushes do not duplicate PR checks.
CI verifies public assets and resolves every frozen legacy URL. Archive-backed
checks run when the private files are available. Staging, production and hosted
updates require both archives and test every legacy destination. See
[Publication](#publication). Node dependencies are needed for deployment and the
local Firebase emulator.

These commands do not require a CFBD key and must not publish. Ordinary
verification uses portable Schema 2/3 fixtures and does not depend on private
or ignored caches. Static hosting build success does not establish strict
Release, link, or HTML acceptance. The production adapter reads the project-
only bearer token from `CFBD_API`, injected by T3 for authorized local fetches.
The adapter does not fall back to `CFBD_API_KEY` or load a dotenv file.
The value must never enter source,
command arguments, tracked environment files, generated artifacts, logs,
issues, or chat.

## Historical postseason reconstruction

Saved forecasts/results cannot reveal games absent from both. To restore
available postseason games from a local CFBD historical games CSV and rebuild
the affected carryover chain through the latest completed archived checkpoint:

```sh
env -u CFBD_API -u CFBD_API_KEY uv run --locked python -m scripts.rebuild_history \
  --games-csv /path/to/games.csv --output .sportsrank/historical-review
open .sportsrank/historical-review/cfb/performance/index.html
```

The output must be a new directory separate from the source website and CSV.
The command detects the earliest missing or relocated postseason season; `--from-season`
can select an explicit chain start. It writes corrected rankings, results,
records, progression, historical summaries, separate reconstructed predictions,
and retrospective performance. Original input and saved spread/issued-forecast
bytes remain unchanged. [ADR-0024](docs/adr/0024-reconstruct-history-with-archived-membership.md)
owns historical membership and calendar compatibility. No API request occurs.

This output is an **unsealed local review site**, not a production release.
Inherited release metadata does not validate its corrections; do not deploy it.
The delivery task owns acceptance and subsequent authenticated release integration.

For a complete release candidate, use the public export boundary with
`--historical-games-csv /private/path/games.csv --historical-games-sha256 SHA256`
and `--market-inputs /private/path/inputs.json`. It first validates the ordinary
private release, then independently checks restored results, rankings, records,
carryover, progression, original forecast preservation and complete reports.
The resulting correction and its input identities are bound into the reviewed
public receipt. Passing local validation does not authorize publication.

To keep those inputs together, retain one **private** JSON configuration (no
credentials) and run:

```sh
env -u CFBD_API -u CFBD_API_KEY uv run --locked python -m scripts.prepare_site \
  --config /private/path/site-preparation.json --output /new/preparation
```

The configuration's `schema` is `sportsrank-site-preparation/v1`. Required path
fields are `private_candidate`, `baseline_archive`, `source_input_root`,
`source_archive`, `trusted_input_manifest`, `firebase_json`, `code_root`,
`historical_games_csv` and `market_inputs`; relative paths resolve beside the
configuration. Required digest fields are `baseline_sha256`,
`source_archive_sha256` and `historical_games_sha256`. Select the authenticated
current predecessor with `successor_baseline` for successor publication.
Omitting it supports an initial-baseline draft, not a replacement for current
live-predecessor reconciliation. Calculations and tests use cached inputs and
make zero CFBD requests. Successor authentication retrieves existing immutable
GitHub evidence using `GITHUB_TOKEN`, `GH_TOKEN`, or the existing `gh` login,
without printing or saving the credential; it does not read or
write Firebase. Results are `site/` and `receipt.json` under a new output folder.

## College football CORS v1.1.0

College football uses a two-timescale Bayesian state-space Kalman model. When
an FBS favorite beats an FCS opponent, its rating credit levels off at a margin
of 35 points or seven above the pregame expectation, whichever is higher. The
full score informs the shared FCS rating.
[Football CORS decision](docs/adr/0032-limit-football-credit-for-fcs-blowouts.md)
Ratings are zero-centered expected neutral-field points above or below an
average FBS team (`0.00`). To replay archived rankings and per-game Kalman
changes, copy the football archive to a writable local review path.

```sh
mkdir -p .sportsrank/replay
cp data/cfb-archive.sqlite3 .sportsrank/replay/cfb-archive.sqlite3
uv run --locked python -m cfb.cors_v1 --archive .sportsrank/replay/cfb-archive.sqlite3
```

## Football game excitement

The offline record-book build adds BEV to matchups and AEV to verified finals.
CollegeFootballData supplies the season rosters, results, scoring plays and the
comparison sample. The earliest game guides begin in 1869. A star identifies an
estimate and the adjacent label identifies the evidence.

The metered acquisition command requires a current request allowance. Cached
page generation reads the versioned CORS evidence in `cfb/cfbd_excitement`.
[Scoring method](docs/plans/2026-game-excitement-scoring-v1.md)

## College football record book

The public record book links each ranked program to its season history and
weekly game logs. To read it locally, export the database using the offline
verification command above, then run `uv run --locked python -m web serve`.
Both sports have game leaderboards, a hypothetical matchup calculator,
head-to-head comparisons, archive search and an active conference race simulator.

The CORS champion and last-place lists use the first and last ranked teams
from each season's published FBS FINAL standings. The separately labeled
historical sheets retain their original tables as `.source.txt` downloads
in `website/cfb/years/history/`.
The [program and season page spec](docs/plans/cfb-team-and-season-pages.md)
describes what each page shows.

## Football game excitement

The current and archived FBS forecasts show Before Excitement Value (BEV).
Results and team game logs also show After Excitement Value (AEV) when the
scoring history qualifies. Open **Game excitement** from a season page for the
pregame watch guide and completed games ordered by AEV. Initial coverage is
2024–2026. Both values use a 0–100 scale.

The public web release renders these tables from the football archive. The
[game evidence runbook](docs/operations/game-excitement.md) covers inputs,
quarter-score estimates and subsequent season updates.

## CORS model performance

The serving release presents the archived metrics and game results as HTML
tables at `/cfb/performance` and `/cbb/performance`. To rerun
the legacy backforecast evaluator, point it at a retained acquisition or
recovery site with its original spread sheets.

```sh
uv run --locked python -m scripts.backforecast --website /path/to/retained/site
open .sportsrank/backforecasts/all/cfb/performance/index.html
```

For one season or week:

```sh
uv run --locked python -m scripts.backforecast 2023 --website /path/to/retained/site
uv run --locked python -m scripts.backforecast 2026 --website /path/to/retained/site --from-week 5 --through-week 5
open .sportsrank/backforecasts/2026/report.html
```

Saved spreads keep their original rounding. Where a scored FBS matchup has no
saved prediction, the command uses preceding-checkpoint ratings with the current
unchanged CORS arithmetic (PRESEASON for Week 0). Missing predictions/ratings,
pending scores and non-FBS games are counted explicitly. Legacy HTML encodings
are supported. No ranking rerun, historical-source validation or API request is
needed. Reports show winner accuracy, CORS line coverage/pushes, MAE, RMSE,
weekly summaries and game-level results. The offline evaluator also writes
local CSV and JSON files.

Historical sealed exports bind the evaluated records into their public
manifest and receipt. The current exporter includes the archived performance
reports in the read-only serving release.

### Provider comparison

The same reports can include provider spreads, Market ATS, and paired CORS/provider
MAE and RMSE. Upcoming retained forecasts appear on the current-season report,
linked from the all-season index. Original spread files are preserved. The
selection policy is teamrankings in 2013–2020 and Bovada from 2021; equal lines
produce no pick, every nonzero difference selects a side, and pushes are separate.
Missing quotes remain unavailable; comparisons never substitute another provider.

Reuse a private manifest of retained API responses for both preview and release
preparation:

```sh
env -u CFBD_API -u CFBD_API_KEY uv run --locked python -m scripts.backforecast \
  --market-inputs /private/path/market-inputs.json
```

`market-inputs/v1` contains `responses`, each with `season`, local `path`
(relative to the manifest or absolute), exact `sha256`, and timezone-bearing
`retrieved_at`. Each response is the unchanged CFBD `/lines` JSON array. Raw
responses stay private. The HTML reports show selected-line observations and
the offline evaluator records their provenance. Retrieval time is not a
claim that the line was quoted then or was the closing line.

Pass the same `--market-inputs` option to `cfb.public_site export` to bind the
comparison pages and selected observations into the validated manifest/receipt.
Pass it to `scripts.rebuild_history` to include provider comparison in the
corrected-history review. To refresh reports on an existing corrected review,
use `scripts.backforecast --website /path/to/review --reconstruct-history
--market-inputs /path/to/inputs.json --output /new/preview`. That review remains
unsealed until historical-correction publication integration is accepted.

Acquisition is a separate, explicitly authorized operation:

```sh
uv run --locked python -m scripts.fetch_market_lines --seasons 2026 \
  --meter /private/path/cfbd_requests.sqlite3 --output /private/new-observation
```

Use the existing accounted request audit, never an empty replacement ledger.
Each selected season consumes one metered request through the Season Snapshot
boundary. A new directory is claimed before transport; interrupted/failed
observations are retained and cannot be replayed by rerunning the same command.
There is no automatic retry or fetch during reporting/export. An explicit
`--historical-reserve N` conservatively accounts for known current-month
historical attempts absent from the selected audit. A previous allowance or
example command does not authorize another fetch.

## Postseason calendar repair

Historical Schema 3 snapshots are migrated offline into new Schema 4
snapshots with exact source-checksum, calendar, and correction-registry
provenance. The migration makes no provider calls:

```sh
uv run python -m cfb.recovery migrate-postseason \
  --source-root <directory-containing-cfb-fbs-YEAR.json> \
  --destination-root <new-empty-directory>
```

The pinned registry is only for the 92 historical recovery rows. Fresh
provider-backed postseason games use the provider's explicit phase plus the
fixed local-date window; missing, unsupported, or contradictory phase metadata
fails closed.

## Publication

An owner-approved merge to `main` that changes release inputs, serving code or hosting
configuration triggers the production workflow. It exports a public database, deploys
the image to Cloud Run, publishes Firebase assets and rewrites, and checks the
release identity, sample pages, legacy redirects and private-receipt exclusions.
The same workflow supports manual dispatch on `main`. Source acquisition and
contest submission are separate operations.

See [the publication runbook](docs/operations/direct-publication.md) and
[ADR-0033](docs/adr/0033-serve-dynamic-html-from-sqlite.md). The recovery CLI
and old evidence remain available for historical inspection, not routine release.

## Working with agents

[AGENTS.md](AGENTS.md) is the portable repository entry point.
[Project memory](docs/agents/project-memory.md) assigns one home to each kind
of information. Installed ask-matt skills guide design and delivery; T3 owns
thread and execution state. [GitHub issues](docs/agents/issue-tracker.md) own
current task scope, dependencies, and acceptance. Historical workflow records are retained in the
[frozen archive](docs/archive/codex-workflow/2026-09-10/README.md).

## Basketball record book

Men's basketball uses **CORS v1.1.0**. The larger the pregame spread, the more
the weekly rating update weights the winner and the less it weights the exact
margin. At 20 points the weights are equal. Conference pages select each
team's best win and worst loss by the points that game added to or cost its
rating in the first eligible weekly update.
[Basketball model decision](docs/adr/0031-weight-basketball-outcomes-by-pregame-spread.md)

Public games, rosters, schedules, tournament results and CORS comparison data
come from CollegeBasketballData. Each season uses its ending year. The
basketball release reads `data/cbb-archive.sqlite3`. The one-time historical
import also requires the retained normalized basketball cache for exact
Kalman changes and per-team home-court advantages.
[Serving architecture](docs/architecture/overview.md)

A weekly forecast uses the preceding Monday at 06:00 Eastern. A date-only
fixture uses the earliest possible tipoff for selecting its checkpoint and
the end of the local date for admitting its result. Scheduled games show
BEV. Every verified final also shows AEV and its scoring basis.
[CollegeBasketballData coverage](https://api.collegebasketballdata.com/data-availability)

With an authorized request allowance, `scripts.cache_basketball_history`
retains official games and rosters and splits saturated queries into smaller
date windows. `scripts.cache_basketball_plays` retains scoring-play responses.
`scripts.prepare_cbbd_excitement` freezes the training reference and tests
the halftime estimate on the held-out season.
[Scoring method](docs/plans/2026-game-excitement-scoring-v1.md)
