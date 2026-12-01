# Current architecture

Football and men’s basketball share a read-only SQLite serving database. The offline
exporter compiles it from private copies in `data/` and the marks under
`website/`. Cloud Run renders complete HTML and Firebase Hosting serves assets
and forwards page requests. Readers can follow every historical HTML URL through
a permanent redirect. [ADR-0033](../adr/0033-serve-dynamic-html-from-sqlite.md)

The archive retains original editions, reports and private receipts. The web
application presents sports data in HTML. Only the two historical football
source sheets enter the downloadable blob table. Performance report data stays
internal to the serving database. The `/health` endpoint returns release status.
The WSGI application imports only standard-library and `web` modules. Ranking
replay, source import and release export run outside the web process.

The exporter indexes individual game measures and the closing or latest team
standings once per release. Early football guides supply scored meetings and
available pregame spreads back to 1869. They precede the ranked football archive.
The games, matchup, comparison, search and simulator routes render from these
relations. Simulation changes only the selected reader’s GET response.
[Game measures and eligibility](../adr/0034-most-impactful-cors-games.md)

### Historical import

The one-time `python -m web.archive build-cfb --site <retained-site>` import
reads historical score sheets and issued provenance. Basketball uses
`python -m web.archive build-cbb --site <retained-site> --model-db <normalized-cache>`.
For large numerical replays, setting `OPENBLAS_NUM_THREADS=1` avoids parallel
overhead on the many small weekly matrices. Ordinary release exports read the
two SQLite objects in `gs://sportsrank-private-inputs/archives/` at the
generations recorded together in its release receipt. The public Git tree
contains the renderer, source code, assets, and offline test fixtures.
Provider payloads, source ledgers, and the bulk sport databases live in
private storage.

### Hosted scheduling

The Google runtime uses separate Cloud Run Jobs for private updates and public
release deployment. Its persistent cycle receipts span both stages. GitHub
hosts reviewed software and the migration fallback. [Scheduling decision](../adr/0036-run-scheduled-updates-on-google.md)

### Weekly updates and replay

`web.archive update-cfb` and `update-cbb` accept retained inputs and hold
one SQLite write transaction through replay, row-count checks and
`PRAGMA quick_check`. Historical seasons provide chronological CORS carryover.
The writers change the active season. Football counts each known final for
game impacts, closes a ranking week after its known slate finishes, and
calculates the next open slate from its pre-week ratings. Existing football
handicaps and spread-sheet digests retain their issued values.

Basketball rebuilds weekly records from D-I games, classifies opponents
against each preseason roster and resolves historical same-name opponents
using provider IDs in the archived supplemental ledgers. The frozen filter
applies the six-hour result buffer, including the end-of-date rule for unknown
tipoffs, and incorporates eligible non-D-I results in the shared tier rating.
The weekly writer exposes checkpoints through its supplied edition timestamp.
A scheduled game's long-range projection can acquire its own Monday handicap
when that checkpoint arrives. The archive retains the preceding displayed value
in `retained_projections`. Dated editions, pick cards and completed-game lines
retain their original bytes or values.

Historical v3 imports need a one-time factual basketball repair to supply
missing tipoff and venue fields. The repaired archive replays directly with
`python -m cbb.cors_v1 --archive <copy>`. Football also accepts
`python -m cfb.cors_v1 --archive <copy>` for a full reconstruction. See the
[operator commands](../../README.md#update-a-weekly-archive) and the
[hosted update and cutover procedure](../plans/hosted-weekly-archive-pipeline.md).

## Boundaries

- `cfb/season_source.py`, `season_snapshot.py`, `snapshot_cache.py`, and
  `request_meter.py` form the CFBD v2 source boundary. Explicit fetch/refresh
  operations create shared snapshots; calculation and release operations reuse
  them. SQLite currently holds the local request audit.
- `cfb/market_lines.py` projects selected provider quotes from privately retained
  seasonal line responses, applies the season-based provider policy, and grades
  Market ATS and paired margin error. Explicit acquisition goes through
  `SeasonSnapshotService.fetch_market_snapshot` and the metered source adapter;
  ordinary calculation/export never acquires data. `cfb/performance.py` adds the
  comparison and pending retained forecasts to the static reports. Public export
  binds selected observations and derived reports into its existing receipt.
- `cfb/week_calendar.py` normalizes provider weeks using source-backed season
  calendars. `postseason_registry.py` holds the bounded historical correction
  registry; it is not an allowlist for future games. Schema 4 retains provider
  phase/playoff fields and separates calendar, registry, and migration provenance.
- `cfb/ranking_engine.py` owns CORS, records, spreads, and Season Carryover.
  `cfb/recovery.py` exposes explicit PRESEASON, numbered Week, and FINAL stages.
- `cfb/release.py` builds full-site overlays and validates independently derived
  artifact requirements. Promotion and remote publication are separate actions.
- `cfb/publication_cli.py` and the publication coordinator separate preparation,
  immutable sealing, single-use execution, reconciliation and verification.
  `cfb/firebase.py` implements the provider boundary. The protected workflow
  carries the reviewed package through separate sealing and execution dispatches;
  ADR-0016's live predecessor and separate deployment/verification states are
  implemented. Current operational acceptance belongs to the linked task records.
- `cfb/successor.py` authenticates existing immutable sealed package/audit evidence
  into a distinct successor baseline without reading Firebase. Local export keeps
  the historical capture as independent preservation authority and binds both in
  the reviewed receipt. Fresh protected reconciliation and execution remain in
  the publication coordinator.

Use [CFB CLI documentation](../../cfb/README.md) for commands and
[ADRs](../adr/README.md) for the reasoning and domain contracts. Current approval
and continuation state belongs in [current work](../work/current.md).

`cfb/historical_rebuild.py` is a separate offline archive adapter and reconstruction
runner under ADR-0024. It combines retained regular scores/membership with a
supplied historical games CSV into Season Snapshots, calls the existing ranking
engine, and writes an isolated retrospective review site. It does not fetch,
promote, create publication receipts, or weaken production carryover/Release
validation. Corrected-history performance is an explicit optional policy;
ordinary saved-forecast reporting is unchanged. `cfb/historical_correction.py`
independently checks that reconstruction against original inputs and the ranking
engine before public export may bind it as a correction. Original source
provenance remains intact; versioned coverage identifies corrected progression.
`scripts/prepare_site.py` composes the existing export boundary from one private
path/hash configuration, without adding a fetch or publication action.

## Compatibility and deferred architecture

The modern source/ranking boundary coexists with legacy pandas/static-HTML
generators and Polars/Parquet/JSON paths. Trace callers and verify the affected
output paths before consolidating them. The legacy Windows football launcher
invokes the football calculator directly. The WSGI application serves the
homepage. The unsupported NFL experiments remain in `legacy/nfl/`.

ADR-0033 describes the serving release. The proposed hosted weekly writer
awaits infrastructure approval. The
[cleanup roadmap](../plans/repository-structure-cleanup.md) records the legacy
entry points and remaining module moves. Comparable Scale calibration,
classification expansion, and a replacement for provisional Season Carryover
require their own design and validation.

The [history/storage proposal](../plans/history-storage-and-performance.md)
preserves the earlier design work. Proposed ADRs 0022/0023 extend the accepted
SQLite direction with provenance and reuse choices that remain unapproved.
