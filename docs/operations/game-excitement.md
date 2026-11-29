# Game excitement scores

The public site renders scores and their evidence labels from the serving
database. `web export --data data --site website` projects BEV and AEV from
the sport archives into the release. Use the
[local serving steps](../../README.md#run-the-site-locally) to inspect a
game's schedule, result and guide using the same archive copy.

The hosted football writer preserves existing appeal values and records BEV
for new fixtures from the preceding checkpoint. For a newly verified final
it uses the approved evidence tier. Validated period totals can support a
quarter-score estimate. When only the final score qualifies, the guide labels
the final-score estimate. [Hosted archive runbook](../plans/hosted-weekly-archive-pipeline.md)

The all-time rankings live at `/excitement/aev` and `/excitement/bev`.
Each page links to both sports and to individual games in their season
guides. Games tied at the displayed tenth-place score all appear. AEV
requires a verified final, while scheduled games can earn BEV. A corrected
final requires requalifying its scoring evidence.

The public cutoff table lives at `/excitement/grades`. The offline
`tests.test_excitement_grades` check reproduces its four scales from the
reference seasons' API-backed guides. Each rebuild applies the frozen cutoffs.

## Retained evidence preparation

The following commands reproduce evidence and static migration inputs in a
private working copy. `web.archive build-cfb` and `build-cbb` import them into
sport archives. Apply current updates to writable archive copies and verify
the resulting serving release before promotion.
[Archive commands](../../README.md#update-a-weekly-archive)

## Build and verify football pages

```sh
env -u CFBD_API -u CFBD_PRED_API uv run --locked python -m cfb.record_book \
  --site /path/to/private/static-site-copy
```

In the retained site each season guide lives under `cfb/years/YEAR/excitement/`.
The static build reads pregame CORS checkpoints and the reviewed evidence
in `cfb/cfbd_excitement`. Its ledger captures ranks and the spread at the
preceding checkpoint. An early game
whose schools lack both CORS ranks uses a labeled pregame baseline. The active
season also uses the dated CollegeFootballData game inventory for newly
announced matchups and recent finals.

## Acquire and prepare football evidence

Live calls require an authorized allowance. Games, weekly plays and historical
rosters cross the Season Snapshot request meter. Keep the returned game and
play responses in the private working directory. The earlier official Starter
Pack supplies inputs for original measurements through 2024.

```sh
uv run --locked python -m scripts.cache_cfbd_excitement \
  --output .sportsrank/cfbd-api.sqlite3 --max-requests 48 2026 2025
uv run --locked python -m scripts.prepare_cfbd_excitement \
  --export /path/to/official/starter-pack/data --private .sportsrank/cfbd-reduced
uv run --locked python -m scripts.prepare_cfbd_live_excitement \
  --database .sportsrank/cfbd-api.sqlite3 --private .sportsrank/cfbd-reduced
uv run --locked python -m scripts.freeze_cfbd_excitement \
  --private .sportsrank/cfbd-reduced --output cfb/cfbd_excitement
uv run --locked python -m scripts.prepare_cfbd_schedule \
  --database .sportsrank/cfbd-api.sqlite3 \
  --output /path/to/private/static-site-copy/cfb/years/2026/excitement/cfbd-schedule-v1.json 2026
```

Early game guides use the direct official games and team rosters. The cache
command supports `--games-only` and `--rosters` for selected seasons.
`scripts.prepare_early_cfbd_games` writes the reviewed early inventory.

## Comparable game estimates

The frozen comparison sample uses 2024 and 2026. The held-out 2025 season tests
quarter AEV against measured AEV. A quarter estimate qualifies if its mean
absolute error is at most 5 points, its absolute bias is at most 2 points and
Spearman rank correlation reaches 0.90. The policy records the achieved errors
and reference identity. Final-only scores have their own error measurements.
[Scoring method](../plans/2026-game-excitement-scoring-v1.md)

## Reconcile football results with the provider

Run the inventory check on the rendered guides, supplying the official
games CSV and each retained games cache. The latest response takes precedence
for a season. The check distinguishes rematches by date and reconciles
duplicated source records for the same fixture.

```sh
uv run --locked python -m scripts.verify_cfbd_excitement_inventory \
  --export /path/to/official/starter-pack/data/games.csv \
  --cache .sportsrank/cfbd-api.sqlite3 --cache .sportsrank/cfbd-inventory-corrections.sqlite3 \
  --site /path/to/private/static-site-copy
```

Use the optional `--inventory` argument to `scripts.prepare_cfbd_excitement`
to reconcile older and current provider team names by stable team ID. Spring
2021 football games belong to the 2020 season. Their pregame baselines use
the last available CORS checkpoint before kickoff.

The public export keeps sealed historical correction receipts and season
metadata outside the public release. Retain those files with the historical
evidence. [Public data policy](../adr/0033-serve-dynamic-html-from-sqlite.md#public-data-distribution-amendment-november-28-2026)

## Build and verify basketball pages

The basketball build accepts retained CollegeBasketballData responses. It
checks the provider host, query ranges, response lengths and stable game IDs
before replaying CORS from the earliest available roster. The dated edition,
team pages and season guides are rebuilt together.

```sh
env -u CFBD_API -u CFBD_PRED_API uv run --locked python -m cbb.site \
  --database .sportsrank/cbbd-history.sqlite3 --season 2027 \
  --as-of 2026-11-26T16:47:00+00:00 --output .sportsrank/cbb-review
```

Use `scripts.cache_basketball_history` for authorized games and roster requests.
It records each attempt and splits queries that reach the provider’s row limit.
Use `scripts.cache_basketball_plays` for scoring plays. The date, team and
tournament endpoints return both sides of each matchup. Historical acquisitions
can use `--cover` to group source requests. The shared account's rate and
monthly limits apply to both sports. Historical play acquisition accepts
`--reserve` to preserve the balance needed for scheduled work.

```sh
uv run --locked python -m cbb.api_history --database .sportsrank/cbbd-history.sqlite3 \
  --season 2027 --output .sportsrank/cbbd-normalized.sqlite3
uv run --locked python -m scripts.prepare_cbbd_excitement \
  --database .sportsrank/cbbd-normalized.sqlite3 --plays .sportsrank/cbbd-plays.sqlite3 \
  --output cbb/cbbd_excitement
```

The first build freezes the 2023–24 and 2025–26 comparison games before
evaluating 2024–25. `--extend` adds other seasons from a separate play cache
using the existing reference. Every clock-based measurement must reconcile
the scoring team, score changes, halftime, final and overtime boundaries.

Check the rendered guides against every eligible game ID, game status and final score in the normalized API inventory. The check also verifies each AEV evidence label.

```sh
uv run --locked python -m scripts.verify_cbbd_excitement_inventory \
  --database .sportsrank/cbbd-normalized.sqlite3 --site .sportsrank/cbb-review
```
