# Hosted archive updates

The hosted writer downloads both sport archives from
`gs://sportsrank-private-inputs/archives/` and promotes verified updates there.
GitHub holds source, assets and tests. The Google-native jobs run packaged source and can finish while GitHub is unavailable.
Cloud Run reads the exported public SQLite release.
[Hosted migration #54](https://github.com/arkar16/sportsrank/issues/54)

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
checks the latest source identity and kickoff before submission. The owner
selects the effective timer source. Google Cloud Scheduler and the GitHub
fallback both dispatch the same hosted writer. [Timer setup and recovery](../operations/cloud-scheduler.md)

Basketball runs at 06:00 Eastern during standard time and 07:00 during daylight
time. Its official model cutoff stays Monday at 06:00 America/New_York.

Football refreshes the FBS season games and selected-provider lines, grades
the retained handicaps, updates the active performance report and prices the
next open slate. Basketball fetches games including D-I and other opponents.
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

## Private state and cutover

The private bucket is `gs://sportsrank-private-inputs` in
`sportsrank-837af`, region `us-central1`. Uniform bucket access and public
access prevention are enabled. For the Google production jobs, object permissions and sport credentials are scoped by the [native deployment](../operations/cloud-run-archive-jobs.md). The legacy GitHub publisher has bucket-scoped Storage Object Admin. The protected GitHub environment `sportsrank` supplies
`CFBD_API` for both sports, `CFBD_PRED_API` for the model contest, and
`FIREBASE_SERVICE_ACCOUNT_SPORTSRANK_837AF` for ADC. The authentication action
creates a temporary runner credential and removes it during job cleanup.

Before enabling the schedule on main, quiesce other acquisition writers,
reconcile the current month's usage for the shared Student credential, and
seed the complete authoritative audit and both local sport archives using an
authorized local ADC identity. Seed before merging the workflow change because
the merge itself can trigger a production export.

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
Restrict the production environment to trusted refs. Public checkout and PR
verification use synthetic fixtures, assets and the frozen redirect manifest.
The two local archive files are ignored by Git. Historical Git objects from
before this migration retain their original contents.

Every source attempt consumes one of three calls per sport/run and one of
3,000 calls per UTC month across the shared source token. Private objects are
written with generation preconditions. `state/cfbd_requests.sqlite3` and
`state/cbbd_requests.sqlite3` hold the sport audits. The shared
`state/quota/YYYY-MM.json` reservation and the sport's started row are durable
before source transport. Failed and interrupted attempts consume budget.

The Eastern date identifies `state/snapshots/{sport}/{year}/{date}.json.gz`.
It retains each query and its exact response body. Replaying a completed
acquisition on a fresh checkout spends zero source requests. A partial cycle
with an outstanding transport attempt requires reconciliation. Storage
generation conflicts stop the writer. Manual dispatch accepts a sport and
basketball mode. Dry run replays cached responses in temporary archive copies,
or reports that acquisition would be required. Force bypasses the calendar
gate and still enforces the request caps and active-season identity.

To recover a football update that stopped before archive promotion, dispatch
the hosted workflow on main with `sport=cfb` and `replay_date=YYYY-MM-DD`.
Use the Eastern date in the original acquisition summary. Recovery requires
the completed games and lines snapshot, uses its original timestamp, and
leaves the contest journal alone. The ordinary export, verification,
generation checks and production publication follow.

For the November 30, 2026 basketball recovery, select the hosted update on
`main` with `sport=cbb`, `replay_date=2026-11-30`, and the default basketball
mode. Select **Dry run** to check the archived input and the proposed Week 5
edition against the current release. A separate owner-authorized dispatch
with dry run off verifies, promotes and publishes the result. This replay
pins the saved snapshot, corrects Florida State’s final, resolves three
tournament opponents and records six December 14 tipoff times on the staged
archive. It retains the previously reported score so a cold rebuild reproduces
the rankings already issued. Week 5 uses the official final. An unexpected
predecessor stops recovery. [Repair #240](https://github.com/arkar16/sportsrank/issues/240)

## Contest and publication

The separate contest credential reads the authenticated slate. The coordinator
matches provider ID, season, phase, provider week, sides and a known future
kickoff before sending the signed home handicap. Identical existing picks
survive. The private season coordinator and
`state/contest/{year}/{date}.json` record the intended values before POST.
After an uncertain response, the only automatic recovery is an exact GET
readback. A later cycle also reconciles an outstanding attempt before making
another submission. The verified receipt preserves the returned identities
and values. [Contest protocol](../operations/monday-automation.md#submit-the-model-contest)

The update job exports the serving database, runs the full offline suite and
follows all 84,341 legacy URLs before calling `--upload-archives`. The private
promotion checks the downloaded generations and the SHA-256 of the tested
files. A conditional receipt journals the verified pair before either named
object changes. An interrupted promotion resumes from its private staged bytes.
Successful promotion clears the pending receipt and releases those temporary
bytes. A stale writer must reacquire the current pair and repeat verification.

Staging and production download the approved generations, validate both
hashes, and repeat export, full-archive tests and parity. A hosted update
chains directly to production with its expected generation pair. The image
and health check identify both the code SHA and archive generations. A failed
production check requires inspection of the deployed revision.
[Publication runbook](../operations/direct-publication.md)
