# SportsRank

SportsRank publishes college football and men’s basketball CORS rankings,
game forecasts and historical records at [sportsrank.top](https://sportsrank.top/).
Firebase Hosting serves assets and forwards page requests to Cloud Run, which
renders complete HTML from a read-only SQLite release. GitHub Actions builds
that release from a verified pair of private Google Cloud Storage archives.
Historical `.html` bookmarks redirect to their corresponding archive views.

## Current work

Start with [current work](docs/work/current.md) for active tasks and the
[architecture overview](docs/architecture/overview.md) for module boundaries.
For release operations, use the [publication runbook](docs/operations/direct-publication.md).

## Repository navigation

| Area | Purpose |
| --- | --- |
| [Serving app](web/) | Route handling, SQLite export and rendering for both sports. |
| [CFB](cfb/) and [CBB](cbb/) | Sport models, source adapters and historical reconstruction. |
| [Website assets](website/) | CSS, fonts, school marks and the two historical football source sheets. |
| `tests/` | Automated tests for the ranking runtime and published-site contracts. |
| [Docs](docs/) | ADRs (`docs/adr/`), plans (`docs/plans/`), and operational notes (`docs/operations/`). |
| [Legacy NFL](legacy/nfl/) | Unsupported historical standalone NFL experiments and their preserved direct script entry point. |
| [Archive pipeline](web/archive.py) | Offline sport archive updates, model replay and historical import. |

## Run the site locally

Use Python 3.12 and `uv`. For a full local release, place an authorized copy
of `cfb-archive.sqlite3` and `cbb-archive.sqlite3` in `data/`. With authorized
`gcloud` access, `bash scripts/download_release_archives.sh` downloads the
current verified pair from private GCS. The following commands use local
copies and make zero live sports-provider calls.

```sh
uv sync --locked
uv run --locked python -m web export --data data --site website
uv run --locked python -m web serve
```

Open `http://127.0.0.1:8080/` for the site or `/health` for the exported release
ID. The default export is `.sportsrank/web/sportsrank.sqlite3`. If you set
`--output`, pass the same path to `web serve --db`. Re-export after changing
archive data or export logic and restart the local server to open the new file.
The portable test suite below uses synthetic fixtures in a public checkout.

## Local working files

Keep private inputs and generated review output in the ignored `.sportsrank/`
directory. The root `.scratch/` directory holds local investigation and release
evidence; the root `error.log` is a legacy runtime log. Both are ignored to keep
them out of accidental staging. Ignoring these paths does not delete or back up
their contents. Preserve evidence needed by active tasks and publication.

## Update a weekly archive

Use the archive pair from [local setup](#run-the-site-locally) and work in a
staging directory with writable copies of both archives. The football
command accepts a verified Season Snapshot cache directory or a game batch.
Basketball takes a game batch. Its default `--mode monday` freezes the next
official weekly edition. Use `--mode daily` for the provisional live rankings
and refreshed upcoming schedule between Mondays. The
[hosted update runbook](docs/plans/hosted-weekly-archive-pipeline.md) covers
scheduled acquisition, the shared request allowance, and archive promotion.
Both commands update only the active season and roll back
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

With the private pair in `data/`, export and run the same archive-backed
checks used by staging and production.

```sh
uv run --locked python -m web export --data data --site website
env -u CFBD_API -u CFBD_API_KEY -u CFBD_PRED_API bash scripts/verify_private_release.sh
```

Portable CI runs on pull requests and pushes to `main`, using offline fixtures
to check application behavior, assets and legacy route mappings. The private
suite exercises both archives and renders every frozen legacy destination.
`npm run verify:hosting` checks required assets. The Firebase CLI and Hosting
emulator use Node dependencies. Use `web serve` for the full local site.

## Historical postseason reconstruction

These commands rebuild a local review site from retained static inputs. For
current archive maintenance and publishing, use the [archive commands above](#update-a-weekly-archive)
and the [publication runbook](docs/operations/direct-publication.md).

Saved forecasts/results cannot reveal games absent from both. To restore
available postseason games from a local CFBD historical games CSV and rebuild
the affected carryover chain through the latest completed archived checkpoint:

```sh
env -u CFBD_API -u CFBD_API_KEY uv run --locked python -m scripts.rebuild_history \
  --website /path/to/retained/site --games-csv /path/to/games.csv \
  --output .sportsrank/historical-review
open .sportsrank/historical-review/cfb/performance/index.html
```

The output must be a new directory separate from the source website and CSV.
The command detects the earliest missing or relocated postseason season; `--from-season`
can select an explicit chain start. It writes corrected rankings, results,
records, progression, historical summaries, separate reconstructed predictions,
and retrospective performance. Original input and saved spread/issued-forecast
bytes remain unchanged. [ADR-0024](docs/adr/0024-reconstruct-history-with-archived-membership.md)
owns historical membership and calendar compatibility. No API request occurs.

The output is a local review site. The
[historical recovery contract](docs/plans/2026-p0-recovery-and-backfill.md)
and [Gate 1 evidence](docs/evidence/2026-gate1.md) preserve the earlier
static export, receipt and validation procedures.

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

## College football record book

The public record book links each ranked program to its season history and
weekly game logs. Use the [local serving steps](#run-the-site-locally) to
preview changes.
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
pregame watch guide and completed games ordered by AEV. The earliest game
guides begin in 1869. A star and adjacent label identify a score estimated
from retained evidence. Both values use a 0–100 scale.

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

To reproduce a historical comparison locally, use the retained site and a
private manifest of API responses.

```sh
env -u CFBD_API -u CFBD_API_KEY uv run --locked python -m scripts.backforecast \
  --website /path/to/retained/site --market-inputs /private/path/market-inputs.json
```

`market-inputs/v1` contains `responses`, each with `season`, local `path`
(relative to the manifest or absolute), exact `sha256`, and timezone-bearing
`retrieved_at`. Each response is the unchanged CFBD `/lines` JSON array. Raw
responses stay private. The HTML reports show selected-line observations and
the offline evaluator records their provenance. Retrieval time is not a
claim that the line was quoted then or was the closing line.

`scripts.rebuild_history` also accepts `--market-inputs` for a corrected-history
review. [ADR-0019](docs/adr/0019-evaluate-predictions-against-market-lines.md)
owns comparison semantics and original forecast retention.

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

Use the [publication runbook](docs/operations/direct-publication.md) for
the isolated Cloud Run preview, production entry points and live checks.
Use the [hosted archive runbook](docs/plans/hosted-weekly-archive-pipeline.md)
for acquisition, archive promotion and contest operations. The public site
identifies its serving release at [`/health`](https://sportsrank.top/health).
The [serving decision](docs/adr/0033-serve-dynamic-html-from-sqlite.md) owns
the compatibility and public data contracts.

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
