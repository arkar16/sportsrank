# Operate the SportsRank Cloud Run jobs

The read-only staging job reads the private archive pair and retained sport inputs in
`sportsrank-837af/us-central1`. Its image contains the reviewed source, assets and
dependencies. Each execution can run while GitHub Actions is unavailable. The
production upgrade and cutover are tracked in [#242](https://github.com/arkar16/sportsrank/issues/242).

## Install staging

From a checkout of the reviewed commit, use the Mac signed in to the SportsRank
project. The installer uses the existing regional Artifact Registry repository
`sportsrank`. The operator needs permission to submit Cloud Builds, use a build
identity that can push the image, deploy a Cloud Run Job and grant the dedicated
runtime identity read access on the private bucket. The bucket must support
conditional IAM bindings. The build context is produced by `git archive HEAD`.
The installer builds `sportsrank/archive-worker-preview` with Node and Chromium
and pins the resulting digest in the preview job. GitHub Actions stages the web
service in the separate `sportsrank/web-dev` package.

```bash
bash ops/cloud-run-jobs/stage.sh deploy
gcloud run jobs execute sportsrank-archive-preview \
  --project=sportsrank-837af --region=us-central1 --wait
```

The default execution downloads and checks the selected generations and hashes,
exports the public SQLite release, and runs the full private tests, hosting
checks and 84,341-URL sweep. A successful
execution reports the source commit, archive pair, verified release ID, public
database size and elapsed seconds. A verification failure exits nonzero. The
runtime identity needs object reads under `archives/` and `state/snapshots/`.
The installer creates a staging job with one task, zero automatic retries, a
one-hour timeout, 2 vCPUs, 4 GiB of memory and 10 GiB of temporary disk.

## Preview a scheduled sport

Select a retained Eastern date to exercise a sport through the existing updater.
Set `--sport=cfb` for football. Preview uses temporary archive copies. If the
requested cycle has no retained data, the updater reports whether acquisition
would be needed. A cached data conflict still fails the execution. The source
and contest credentials are excluded from the rehearsal.

```bash
gcloud run jobs execute sportsrank-archive-preview \
  --project=sportsrank-837af --region=us-central1 --wait \
  --args=preview,--sport=cbb,--date=2026-11-30
```

Use the Cloud Run execution start and completion times to size the job, including
startup. The application timer measures archive processing inside the container.
Use Cloud Billing to check job compute, ephemeral disk, Cloud Build, Artifact
Registry, storage and traffic after allowances and credits. Google AI Pro grants
$10 per month for eligible Google Cloud services on the billing account that
claimed it. [Job pricing](https://cloud.google.com/run/pricing) ·
[Credit eligibility](https://developers.google.com/profile/help/benefits)

The operator records execution IDs, outcomes and cost evidence in
[#243](https://github.com/arkar16/sportsrank/issues/243). Production scheduling,
promotion, contest submission and publication remain with their existing
owner during this rehearsal.

## Production ownership

Cloud Scheduler uses the three sport schedules in `ops/scheduler/jobs.tsv`.
The Google Workflow invokes `sportsrank-archive-update` and, when a release is
due, `sportsrank-archive-publish`. The updater uses the two SportsRank Secret
Manager entries. The builder, web service, publisher and clock have no sports
credentials. Google holds the complete daily dependency chain. GitHub hosts
models, source, assets, tests and reviewed software changes.

The updater has 2 vCPUs and 4 GiB of memory. Before sealing a changed archive it
compares prior seasons with the generation-checked published predecessor and checks
the serving database and active-season routes. The preview job runs the full private
suite for a software revision. Its default `verify-release` command checks the
published pair. For the basketball repair use the candidate verification below.
A quiet football check can finish before verification or publication. The publisher
has 1 vCPU and 2 GiB of memory.
It streams the verified database into a build context containing only the
database, its release binding and a Dockerfile that references the reviewed web
base digest. Estimate compute from each job's actual duration and allocation. [Job pricing](https://cloud.google.com/run/pricing)

A signed-in release operator stages the reviewed production commit with
`bash ops/cloud-run-jobs/native.sh stage FULL_MAIN_SHA` while native ownership is
inactive and both jobs are idle. Stage builds the lean `sportsrank/archive-worker`
and `sportsrank/web-base` images with `prod-FULL_MAIN_SHA` tags and verifies
their digests. The web base contains the reviewed Python web runtime and
allowlisted static assets. The publisher uses that base for each data release
until the next code rollout. The production cutover
command is `bash ops/cloud-run-jobs/native.sh cutover FULL_MAIN_SHA NEW_BACKUP_JSON`.
The operator retains the backup for `bash ops/cloud-run-jobs/native.sh rollback BACKUP_JSON`.
The installer checks the project, digest, identities and both enabled secret
versions. Cutover gates the previous writer and waits for existing publication
to finish. It reuses the named schedules and creates any missing ones.
`bash ops/cloud-run-jobs/native.sh status` reports timer ownership and job state.

Stage and cutover replace the Cloud Run image only. Firebase Hosting answers
for every static file it holds before Cloud Run is asked, so an edited
stylesheet, script or font reaches readers only after a Hosting deploy. Run the
[static asset workflow](../../.github/workflows/hosting-assets.yml) from `main`
with the staged commit as `revision`. Deploy before the cutover when the release
only adds files, and immediately after it when the release edits an existing
file. The workflow compares each live stylesheet, script and font with the
commit. Each deploy clears Hosting's cached pages, and it is production
publication that needs the owner's authorization.

To prove the Google publication path immediately after a cutover, run the
workflow with the approved existing archive pair. The bootstrap owns a separate
receipt and uses zero sport requests. Its result must agree with the live health
release and Cloud Run's traffic-serving revision.

```bash
gcloud workflows run sportsrank-native-dispatch --project=sportsrank-837af \
  --location=us-central1 --data='{"sport":"cbb","publish_current":true}'
```

Each scheduled cycle records its selected source revision, Eastern date and
final release under `state/native/cycles/`. A verified candidate can resume an
interrupted promotion. A ready cycle can resume publication with the same
serving bytes. A live failure stops the workflow. Inspect the Cloud Run
execution and the publisher's build record before reconciling an ambiguous
image build or deployment. A provider-data conflict requires the separate
sports-data decision. [Serving and scheduling decision](../adr/0036-run-scheduled-updates-on-google.md)

## Correct finished football seasons

The scheduled updater preserves every finished season, and its verification rejects
a candidate that changes one. A reviewed correction to old seasons uses the manual
promotion path below and needs the owner's authorization. Stage and cut over the
merged revision first: `publish_current` publishes once per revision. Then run the
correction with the timers paused, control inactive and no job running.

[The neutral-site correction](../../scripts/correct_football_sites.py) marks the 222
games from 2001 to 2007 in [the reviewed list](../../cfb/neutral_site_corrections.csv)
as neutral, then replays the ratings, impacts, past spreads and model reports that
depend on them. The first command downloads the current pair and prepares a local
candidate. It does not write to the bucket.

Before the second command promotes the candidate, keep a private copy of the current
football archive, because the bucket may not retain it. Run the full private checks on
the exact candidate, and compare it with the old archive to confirm that only the
intended seasons differ. Promotion checks generations and hashes, not content, and
later checks use the promoted pair as their own baseline. If either archive changed in
between, promotion stops: repeat the correction on the new pair.

```bash
python -m scripts.correct_football_sites --data data
python scripts/hosted_update.py --data data --upload-archives
```

Publish the promoted pair with the `publish_current` workflow above. The
[Rewrite History](../../scripts/rewrite_history.py) page is a static snapshot, so
its data has to be rebuilt from an archive with the same correction.

## Correct finished basketball seasons

[The historical basketball repair](../../scripts/correct_basketball_history.py) applies
the manifest-pinned duplicate game aliases (`scripts/cbb_repair_manifest.json`), flips
the 315 NCAA-round-tagged 2003–2007 tournament games to neutral, binds the 1950 champion
City College of New York (`provider_id=393`), restores the 1,342 missing pre-1997 D-I
team-seasons using verified affiliations from
[`cbb/historical_conferences.csv`](../../cbb/historical_conferences.csv), clears stale
cached finished-season conference tables, and replays all seasons with frozen `CORS v1.1.0`
while preserving active-season issued spreads, picks, editions, NET snapshots, and timestamps.

Run it with timers paused, control inactive, and no job running, keeping a backup copy of
the pre-repair archive and passing `scripts/verify_data_release.py --run-archive-doctor`
before promoting:

```bash
python -m scripts.correct_basketball_history --data data
python scripts/hosted_update.py --data data --upload-archives
```

Publish the promoted pair with the `publish_current` workflow above.

## Review basketball opponent changes

In [Logs Explorer](https://console.cloud.google.com/logs/query?project=sportsrank-837af),
select the update date and all severities, then run this query:

```text
resource.type="cloud_run_job"
resource.labels.job_name="sportsrank-archive-update"
jsonPayload.event="basketball_fixture_review"
```

Each entry lists the provider game ID and the previous and incoming participants
in home, away order. A `staged` decision records a TBD slot filled on the archive
candidate (including an unissued placeholder first identified after tipoff) or an
unscored, unissued non-Division I opponent correction where the Division I side is
unchanged. Check the workflow completion and public release to confirm
publication. A `blocked` decision identifies a participant change requiring
review. Compare the retained snapshot with the archived fixture and any issued
edition before deciding how to reconcile it.

## Replay a retained cycle

Before passing `replay_date` to the native workflow, check `sportsrank-native-dispatch`
(`labels.source_revision`), `sportsrank-archive-update`, `sportsrank-archive-publish`,
and `state/native/control.json` to confirm the deployed workflow and jobs come from
a reviewed revision that supports `replay_date` **and** includes any required repair
merged/rebased into that same deployment (for example, `#241` must be integrated with
this control-plane revision before sending `replay_date: "2026-11-30"` for `cbb`).
**Do not send `replay_date` to an earlier workflow revision** (such as `0b141d9b`):
earlier workflow definitions ignore unknown `replay_date` fields, assign today's
Eastern date, and start an ordinary metered acquisition.

For an approved recovery, pass the retained Eastern date (`YYYY-MM-DD`) to the
native workflow. Invalid calendar dates, future dates, and combining `replay_date`
with `publish_current` are rejected in `validate_replay` before reading locks or
starting jobs. The replay uses cached inputs (`timer_date=None`), makes zero sports
or contest requests, and preserves `ifGenerationMatch` archive pair promotion so
replaying one sport cannot roll the other sport back. Its receipt lives at
`state/native/cycles/<sport>/replay-YYYY-MM-DD.json`, separate from scheduled
deliveries and bootstrap publication. Use the same date on a retry even if the
calendar day has changed. The workflow carries the replay date through recovery
of a verified or ready lock, including when a hard stop stranded the lock at
`updating` or `publishing` after writing its durable cycle receipt.

```bash
gcloud workflows run sportsrank-native-dispatch --project=sportsrank-837af \
  --location=us-central1 --data='{"sport":"cfb","replay_date":"2026-11-29"}'
```

### Verify the retained basketball updates

Run the read-only preview from the same code revision that will process the
recovery. It reads the published pair and the two saved basketball inputs.
It applies each day to a temporary archive, compares issued spreads, picks, dated
editions and earlier official rankings, then runs the full private release
checks, including Chromium and every legacy destination. Its result lists
the expected checkpoint and a `verified_candidate` for each day. For the missed
Week 8, verify December 20 (LIVE) and December 21 (W8 at 11:00 UTC) together,
starting from the last published archive pair.

```bash
gcloud run jobs execute sportsrank-archive-preview \
  --project=sportsrank-837af --account=arya.b.karnik@gmail.com --region=us-central1 --wait \
  --args=verify-cbb-recovery,--date=2026-12-20,--date=2026-12-21
```

The [December repair](../../scripts/hosted_cbb_repair.py) checks both capture
digests and the Week 7 boundary. It records the old courts for cold rebuilds
through Week 7 and applies the verified sites to subsequent fits. Eight
unissued previews move to confirmed times. The postponed Troy–Georgia State
preview keeps its private history while awaiting a new date.

The manual **Deploy Cloud Run staging preview** workflow also offers
`verify-cbb-recovery` for December 20–21. That operation reads the five private objects with a
read-only Storage scope, then runs the candidate verification offline. The
GitHub run summary reports both candidate IDs.

After owner release approval, run the native workflow once per day, in order.
Pass `sport=cbb`, the corresponding `replay_date` and its `verified_candidate`
in the JSON request. The updater compares both archive hashes and its exact code
revision with that candidate before promotion. A new football generation with
different bytes, a changed basketball input or a different source revision
requires a fresh check. Confirm each workflow completes, the expected pair
appears at `/health`, and the basketball site shows the corresponding checkpoint.

## Maintain alerts and retention

Use `ops_hardening.py` with operator authentication. `--dry-run` reads current
resource metadata and reports the intended change. Run the same command without
`--dry-run` to apply it. Use an existing Monitoring notification channel ID or
resource name in `sportsrank-837af`.

```bash
python3 ops/cloud-run-jobs/ops_hardening.py alerts --channel "$MONITORING_CHANNEL_ID" --dry-run
python3 ops/cloud-run-jobs/ops_hardening.py bucket-lifecycle --days 30 --dry-run
python3 ops/cloud-run-jobs/ops_hardening.py artifact-policy --dry-run
python3 ops/cloud-run-jobs/ops_hardening.py cleanup-legacy-secret --dry-run
```

- `alerts` configures failure notifications for `sportsrank-native-dispatch`,
  `sportsrank-archive-update` and `sportsrank-archive-publish`. A successful
  Cloud Scheduler dispatch only confirms that the workflow started. [Workflows metrics](https://docs.cloud.google.com/workflows/docs/monitor) · [Cloud Run metrics](https://docs.cloud.google.com/run/docs/monitoring)
- `bucket-lifecycle` sets noncurrent version expiration when bucket versioning
  is enabled. The default is 30 days. It preserves other lifecycle rules and
  leaves live objects alone.
- `artifact-policy` configures deletion after seven days, retention of the
  three latest versions per package, and retention of versions tagged `prod-`.
  That tag protects the staged worker and web base digests. Regular production
  data images use release tags in the isolated `web` package.
- `cleanup-legacy-secret` checks GitHub's `SPORTSRANK_TIMER_SOURCE` and the
  enabled Scheduler targets in `us-central1` before deleting `sportsrank-timer-github`.
  Apply it when the release owner has retired rollback to the legacy workflow.
