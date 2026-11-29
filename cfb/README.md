# CFB recovery and rankings

The current football model replays a writable copy of the CFB sport archive
with `python -m cfb.cors_v1 --archive <copy>`. Use the
[archive commands](../README.md#update-a-weekly-archive) to stage updates and
[local serving steps](../README.md#run-the-site-locally) to view the exported
SQLite release. The [publication runbook](../docs/operations/direct-publication.md)
owns staging and production.

The commands below describe the retained `cfb.recovery` CLI for metered
source work and local reconstruction of earlier static releases. Use a
retained static baseline and a private output path. The current `website/`
tree contains the public assets and historical source sheets.

## Local setup

From the repository root:

```sh
uv sync --locked
export SPORTSRANK_DATA_DIR="$PWD/.sportsrank"
```

An explicit request allowance governs live acquisition. Use T3-injected
`CFBD_API` for authorized local fetches. T3 supplies it to the
process environment; the adapter reads it
as a bearer token without a dotenv file or legacy-variable fallback. The
request meter stores credential-free
audit rows in `$SPORTSRANK_DATA_DIR/cfbd_requests.sqlite3`.

## Supported commands

```sh
uv run python -m cfb.recovery --help
uv run python -m cfb.recovery prime 2026 --category scheduled
uv run python -m cfb.recovery fetch YEAR --classification FBS
uv run python -m cfb.recovery refresh YEAR --classification FBS
uv run python -m cfb.recovery build YEAR --classification FBS \
  --phase preseason --release-id RELEASE_ID \
  --published-site /path/to/retained/static-site --output-root "$PWD/.sportsrank/releases"
uv run python -m cfb.recovery validate CANDIDATE_PATH \
  --published-site /path/to/retained/static-site --json
# Local promotion for a reviewed historical candidate.
uv run python -m cfb.recovery promote CANDIDATE_PATH /path/to/private/static-site-copy
```

The original approved P0 sequence is recorded below as a contract only. It has
already run and must not be rerun:

```sh
uv run python -m cfb.recovery backfill \
  --published-site "$PWD/website" \
  --output-root "$PWD/.sportsrank/releases"
```

`backfill` primes 2026 teams, fetches historical 2024 and 2025 teams/games,
fetches only 2026 games using the cached teams, and requires the shared audit
ledger to contain exactly those six successful calls. That six-call ledger and
its cache/audit bytes are preserved evidence; do not rerun it for the current
metadata repair. Its output is superseded by the metadata-repair continuation;
do not run it again.

The metadata-repair allowance is spent. It used a new task data root seeded from
the original ledger and cache, reused all cached teams, and made exactly these
three explicit metered GAMES-only requests. The commands are shown for audit
identity only; do not rerun them:

```sh
uv run python -m cfb.recovery refresh 2024 --classification FBS \
  --category historical \
  --cache-dir "$PWD/.sportsrank/gate1-recovery-20260908/metadata-refresh-data"
uv run python -m cfb.recovery refresh 2025 --classification FBS \
  --category historical \
  --cache-dir "$PWD/.sportsrank/gate1-recovery-20260908/metadata-refresh-data"
uv run python -m cfb.recovery refresh 2026 --classification FBS \
  --category scheduled \
  --cache-dir "$PWD/.sportsrank/gate1-recovery-20260908/metadata-refresh-data"
```

The refreshed root records nine cumulative successful rows. Preserve the
original six-call bytes and issue no further CFBD requests. Authentication,
schema, quota, transport, or unexpected call-count failures stop the operation;
there is no automatic retry, silent refresh, or automatic fallback. Continue
with cache-only rebuild, verification, validation, and promotion preparation.

Week normalization is an explicit SportsRank policy, not a CFBD-provided
conversion. Classify each Game's phase before assigning its Week. Regular
provider Week 1 games before the midnight America/New_York boundaries
2024-08-26, 2025-08-25, and 2026-08-31 map to Week 0; later regular provider
weeks remain unchanged. Positively classified postseason games use
`canonical_week = 1 + floor((local_date - week1_boundary_date).days / 7)` on
the same Season lattice. Mixed regular/postseason Weeks and gaps are valid;
public Week URLs do not change, and there is no separate W17 lattice. The
regular and postseason policy IDs are `cfb-provider-week-v1` and
`cfb-postseason-week-lattice-v1`. The inclusive 2026 America/New_York postseason
window is 2026-12-12 through 2027-01-25; December 12 is the FCS Celebration Bowl
and December 15 is the first FBS bowl. Schema 3 remains the immutable source;
Schema 4 carries raw provider week, ID, date, completion, `season_type`, and
`playoff` fields plus migration provenance. Newly provider-backed missing or
unknown phase, unsupported seasons, and deficient legacy metadata fail closed.
Fresh provider-backed postseason IDs do not require membership in the historical
92-row recovery registry, but raw provider phase mismatches fail at cache and
Release validation. Historical recovery rows continue to use
`phase_source=recovery_registry`.
Each Release independently rederives the mapping and binds its policy identity,
Season, boundary, timezone, primary source URLs, registry version, and checksum.

The historical V5 candidate was built from the refreshed root and independently
validated before its publication step. V6 remains the frozen comparison
candidate, and V7 reuses it after verified byte equivalence. Real W0 counts are
4, 5, and 8 for 2024, 2025, and 2026. Ordinary offline verification uses
portable Schema 2/3 fixtures and does not depend on private or ignored caches.

`build` requires an explicit `--phase` of `preseason`, `week`, or `final`.
Numbered weeks also require `--through-week`; there is no ambiguous weekly
default or clone flag.

`smoke`/`prime` performs one metered teams request when teams are missing and
persists them in the normal snapshot cache; a repeated prime is a zero-call
cache hit. A first `fetch` normally uses one teams request and one games
request; cached `build`, `validate`, and `promote` operations do not call CFBD.
`refresh` reuses cached teams and refreshes games only. A failed request is
recorded without exposing the API key.

The historical Gate 1 fetch allowance is spent. Use its retained inputs for
reconstruction. A new acquisition requires its own authorization.

## Postseason calendar migration

The P1 repair uses the cache-only migration entry point below. `--source-root`
must be the directory containing `cfb-fbs-YEAR.json`, not the parent audit root;
`--destination-root` must be new and empty:

```sh
uv run python -m cfb.recovery migrate-postseason \
  --source-root "$PWD/.sportsrank/gate1-recovery-20260908/metadata-refresh-data/snapshots" \
  --destination-root "$PWD/.sportsrank/postseason-calendar-repair-20260909/data"
```

It defaults to seasons 2024, 2025, and 2026; repeat `--season` for a subset.
The command makes zero CFBD calls and leaves the Schema 3 inputs unchanged. It
writes derived Schema 4 snapshots with raw provider `season_type` and
`playoff` when available, plus source schema/checksum, target schema, calendar,
and registry provenance. Regular data uses `cfb-provider-week-v1`; postseason
data uses `cfb-postseason-week-lattice-v1` and the pinned `postseason-recovery-v2`
registry checksum `244b5ed82b7d0add35cae95cf48ce664639f17a9243fbda8acc83e6720467549`.
The 92 recovery rows use `phase_source=recovery_registry`; missing or stripped
origin provenance fails closed, and their provider phase metadata remains null.
The P1 roots are separate:
`.sportsrank/postseason-calendar-repair-20260909/{data,releases-v6,evidence}`.
Deep validation reverses the migration to the full Schema 3 checksum.
## Retained static publication evidence

The V5/V6/V7 comparisons and the old sealed Firebase baseline belong to the
[historical recovery contract](../docs/plans/2026-p0-recovery-and-backfill.md)
and [Gate 1 evidence](../docs/evidence/2026-gate1.md). In a local reconstruction,
validate the candidate against the original Published Site. Keep versioned
Schema 3/4 inputs, exact source checksums and private receipts with that evidence.

The [historical publication runbook](../docs/operations/2026-season-recovery-morning.md)
describes preparation, sealing, successor baselines and independent live
verification for the retired workflow. `cfb.publication_cli --help` describes
the retained CLI interfaces. Current production uses the
[Cloud Run publication runbook](../docs/operations/direct-publication.md).

The older `cfb/main.py` script and batch launcher remain available for
historical compatibility.

## Preserved 2026 forecasts

These options reproduce the original static recovery forecast ledger. The
current [forecast policy](../docs/adr/0019-evaluate-predictions-against-market-lines.md)
also covers archived market comparisons and reconstructed picks.

The cached `build` command writes natural two-decimal CORS forecasts with a
Predicted Winner, immutable candidate JSON, a retained ledger, and weekly/season
evaluation on the existing spread-result pages. An unpublished candidate is
not an issued prediction. Missing publication or actual-start evidence produces
an explicit omission, never a reconstructed historical win/loss record.
Missing or invalid rating inputs fail the build rather than becoming a zero
forecast. The current builder stops before publication instead of emitting
per-game invalid-rating omissions.

`build`, `validate`, `promote`, and `cfb.public_site export` accept:

- `--forecast-history FILE`: a `forecast-history-locators/v1` JSON object with a
  `publications` array. Each entry contains exact ArchiveReference objects named
  `intent`, `package`, `package_record`, `validation`, `provider_result`,
  `provider_source`, `verification`, and `verification_source`, taken from the
  retained publication attempt and its sealed evidence. Every invocation
  revalidates immutable GitHub archive bytes and bindings; this performs archive
  reads, never CFBD calls or Firebase observations/writes. Supply the complete
  issued history represented by the inherited ledger, not only the newest entry.
  A preserved `forecast-ledger/v1` file can also be supplied directly: its
  publication locators are revalidated and the remaining references are resolved
  from each immutable intent. Durable current-tree attempts additionally require
  authenticated GitHub preparation-provenance access. Historical Git-bundle
  intents require reviewed offline evidence migration and fail explicitly here;
  their original records remain readable and unchanged.
- `--forecast-timing FILE --forecast-timing-sha256 HASH`: a separately reviewed
  `reviewed-forecast-timing/v1` object with `evidence` (GameTimingEvidence objects)
  and `sources` (evidence digest to relative retained source filename). The hash
  comes from the review record, independently of the candidate. Source documents
  must remain alongside the supplement and match the declared digests. Review
  must establish an actual start or an authoritative not-started observation;
  scheduled kickoff, a local build time, or a checksum alone proves neither.

Only `build` also accepts `--forecast-corrections FILE`, a JSON object mapping
an exact predecessor forecast version digest to a nonempty correction reason.
This requests a retained child candidate; qualification still requires its own
verified pregame publication. Ordinary rebuilds preserve earlier issued values.
Score corrections create a separate timestamped revision and regrade the saved
forecast. Keep staging output outside `website/` until reviewed.

A same-checkpoint upgrade from legacy artifact contract 2 preserves existing
forecast HTML and PRESEASON pages byte-for-byte. New evaluation replaces the old
ATS result tables and reports only qualified issued forecasts. Natural candidate
JSON created from that stale checkpoint is preparation output: the retained
legacy forecast page does not display it, and it establishes no historical
issuance. The next ordinary eligible checkpoint displays its new natural
forecast with the matching immutable candidate.

Current Release preparation requires artifact contract 3 independently of the
candidate's own version marker. New public manifests and local receipts use
schema 2 to carry that expectation. Legacy schema-1 public evidence and receipt
bytes remain parseable for inspection; they cannot authorize current
preparation. Regenerate receipts through complete private validation/export,
never by changing their hashes. ADR-0020 will use a later artifact contract;
contract 3 does not retroactively acquire progression requirements.
