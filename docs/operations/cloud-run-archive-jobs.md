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
The installer pins the resulting image digest in the job.

```bash
bash ops/cloud-run-jobs/stage.sh deploy
gcloud run jobs execute sportsrank-archive-preview \
  --project=sportsrank-837af --region=us-central1 --wait
```

The default execution downloads and checks the selected generations and hashes,
exports the public SQLite release, and runs the same private tests, hosting
checks and 84,341-URL sweep used by the production publisher. A successful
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

The updater has 4 vCPUs and 4 GiB of memory. After one database export,
three processes run the discovered test modules while one checks all 84,341
historical URLs. Publication requires both checks to pass. The publisher uses
2 vCPUs and 4 GiB to restore the verified bytes and deploy them. A quiet
football check can finish before verification or publication. Estimate compute
from each job's actual duration and allocation, including the updater's extra
CPUs during acquisition and export. [Job pricing](https://cloud.google.com/run/pricing)

A signed-in release operator stages the reviewed production commit with
`bash ops/cloud-run-jobs/native.sh stage FULL_MAIN_SHA`. The production cutover
command is `bash ops/cloud-run-jobs/native.sh cutover FULL_MAIN_SHA NEW_BACKUP_JSON`.
The operator retains the backup for `bash ops/cloud-run-jobs/native.sh rollback BACKUP_JSON`.
The installer checks the project, digest, identities and both enabled secret
versions. Cutover gates the previous writer and waits for existing publication
to finish. It reuses the named schedules and creates any missing ones.
`bash ops/cloud-run-jobs/native.sh status` reports timer ownership and job state.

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
