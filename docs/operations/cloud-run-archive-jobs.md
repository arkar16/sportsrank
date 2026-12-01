# Rehearse the SportsRank archive workload on Google

The staging Cloud Run Job reads the private archive pair and retained sport inputs in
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
