# Hosted archive updates

[Hosted live archive updates](../../.github/workflows/hosted-live-updates.yml)
is the routine writer on `main`. It stages changes against the private archive
pair in `gs://sportsrank-private-inputs/archives/`, verifies them and promotes
changed archives. It uses read-only Git access. After promotion it invokes the
[production workflow](../operations/direct-publication.md) with the expected
pair. The October T3 timer is retired.
[Workflow delivery #206](https://github.com/arkar16/sportsrank/pull/206)

## Cadence and model editions

| Sport | Scheduled time | Operation |
| --- | --- | --- |
| CFB regular season | Sunday, noon Eastern | Grade Saturday's games, advance fully played weeks and submit eligible next-slate picks. |
| CFB bowl season | Monday and Thursday, 8 a.m. Eastern | Refresh bowl and CFP forecasts ahead of daytime kickoffs. |
| CFB catch-up | Other in-season days, 8 a.m. Eastern Monday–Saturday and noon Sunday | Check for a late final or a newly available Pick’em matchup. |
| CBB | Daily, 11:00 UTC | November–April, using the season's ending year and the Eastern weekday. |

Football uses `America/New_York` from August through January. The season's
[postseason start date](../../cfb/week_calendar.py) determines the switch to
bowl hours. A catch-up refreshes games and lines once the last known kickoff in
the oldest open week has passed, or when the contest lists a missing pick that
could still be issued. A quiet catch-up uses zero source requests. Each refresh
checks the latest source identity and kickoff before submission. GitHub Actions
can start a scheduled run late.

Basketball runs at 06:00 Eastern during standard time and 07:00 during daylight
time. Its official model cutoff stays Monday at 06:00 America/New_York.

Football refreshes the FBS season games and selected-provider lines, grades
the retained handicaps, updates the active performance report and prices the
next open slate. The archive writer also records pregame BEV and grades
newly verified finals under the
[excitement evidence rules](../operations/game-excitement.md).
Basketball fetches games including D-I and other opponents.
A large known slate uses three date ranges based on the archived fixture
distribution. A saturated range stops the update before publication.

Tuesday–Sunday basketball updates fit a single provisional `LIVE` checkpoint
from the last official Monday and the eligible results since then. The
six-hour completion buffer starts at the latest possible tipoff. A timestamped
provider response verifying a final can admit it earlier to the live fit. The current
rankings, schedule, BEV and final-score AEV use the refreshed archive.
Previously issued handicaps survive final grading. Future weeks can acquire
new projections, with the preceding values retained privately in the sport
archive. Monday replays the official weekly filter, removes `LIVE` and
freezes the numbered checkpoint and its dated edition. The archive stores the
edition's original HTML bytes and their SHA-256. [Basketball model](../adr/0031-weight-basketball-outcomes-by-pregame-spread.md)

The basketball refresh records a provider-confirmed cancellation against the
unplayed fixture and continues importing other games. An existing postponement,
a reversal of a cancellation, or conflicting identity or scoring evidence
requires reconciliation. [Forecast retention policy](../adr/0006-preserve-every-published-artifact.md)

## Private state and credentials

The archive pair, provider responses, request ledgers and contest journals
live in the private GCS bucket in `sportsrank-837af`. The `sportsrank` GitHub
environment supplies `FIREBASE_SERVICE_ACCOUNT_SPORTSRANK_837AF` to the
Google authentication action for a temporary runner credential. Routine
acquisition uses `CFBD_API` for both sports and `CFBD_PRED_API` for the
contest. Staging and production export use the Google credential
to read the approved archives and deploy. The Cloud Run image uses the
public read model and assets.

The per-sport `state/cfbd_requests.sqlite3` and `state/cbbd_requests.sqlite3`
audits and the shared `state/quota/YYYY-MM.json` reservation account for
source calls before transport. Failed and interrupted attempts retain their
charges. [ADR-0009](../adr/0009-meter-and-gate-every-cfbd-request.md) owns the
shared UTC monthly ceiling and the per-run limit.

The Eastern date identifies `state/snapshots/{sport}/{year}/{date}.json.gz`.
It retains each query and its exact response body. A replay can reuse a
completed acquisition on a fresh checkout without additional source requests.
An outstanding transport attempt or a generation conflict requires
reconciliation. Keep all of these records private.

## Dispatch and recover a cycle

An authorized manual dispatch on `main` accepts `sport` and `cbb_mode`.
`dry_run` replays retained responses in temporary copies or reports that
acquisition would be needed. It makes zero provider requests, contest
submissions, archive-promotion writes or deployments. `force` bypasses the
calendar gate while retaining the request caps and active-season checks.
An archive with the preceding season still active during the new season
stops before acquisition until the new roster is ready.

After a failure, check the recorded source attempts, contest receipt, archive
receipt and public release separately. Resolve any uncertain provider attempt
before another request. A verified contest entry can precede the offline website gate.
The [contest protocol](../operations/monday-automation.md#submit-the-model-contest)
describes the exact readback.

For an authorized football recovery after a pre-promotion failure, dispatch
the hosted workflow on `main` with `sport=cfb` and
`replay_date=YYYY-MM-DD`. Use the original cycle's Eastern date. The
writer requires completed games and lines responses with no pending source
attempt, and it uses the retained timestamp. Replay strips both sports
provider credentials and leaves the contest journal alone. With a changed
archive and `dry_run` off, the usual verification, generation-checked
promotion and production publication follow.
[Recovery delivery #225](https://github.com/arkar16/sportsrank/pull/225)

## Initial provisioning

The production pair and request audit were seeded in the hosted migration.
For an authorized new environment or restore, quiesce other acquisition
writers, reconcile the current month's usage and seed the authoritative audit
and both archive files using a local ADC identity with bucket access.

```sh
uv run --locked python -m scripts.hosted_update --sport cfb \
  --bucket gs://sportsrank-private-inputs --seed-ledger /private/path/cfbd_requests.sqlite3
uv run --locked python -m scripts.hosted_update --bucket gs://sportsrank-private-inputs \
  --seed-archives --data data
```

Archive seeding checks both databases, creates the two named objects and
records their SHA-256 hashes and generations together in `archives/release.json`.
An identical archive seed is resumable. A different existing object stops it.
Ledger seeding captures SQLite WAL contents. Use
`--sport cbb --seed-ledger <request-audit.sqlite3>` if basketball
has accounted usage to import. The first basketball reservation initializes
an empty sport ledger only when its object is absent. An existing object's
replacement requires an explicit `--force` and its observed generation.
The two archive files are ignored by Git. Earlier Git objects retain their
original contents.

## Verify and promote the archive pair

For a changed archive pair the update job exports the serving database,
runs the full offline suite and follows every URL in the frozen legacy
manifest before calling `--upload-archives`. The private promotion
checks the downloaded generations and the SHA-256 of the tested
files. A conditional receipt journals the verified pair before either named
object changes. An interrupted promotion resumes from its private staged bytes.
Successful promotion clears the pending receipt and releases those temporary
bytes. A stale writer must reacquire the current pair and repeat verification.

Staging and production readers reject a pending archive receipt. The hosted
writer can finish an interrupted promotion using the already verified bytes
during a routine update. A retained replay or dry run requires a settled receipt.
A hosted update with no archive change skips publication. After a verified
promotion, follow the [publication runbook](../operations/direct-publication.md)
to confirm the apex release. Record contest and website results separately.
