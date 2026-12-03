# GitHub timer relay

The Google-native updater and publisher use the [Cloud Run operations runbook](cloud-run-archive-jobs.md). The instructions below apply to the older GitHub relay when it owns the clocks.

Google Cloud Scheduler in `sportsrank-837af/us-central1` calls a Google
Workflow. That workflow dispatches the hosted GitHub Actions updater on
`main`. The updater handles acquisition, contest submissions, archive promotion
and publication with the existing credentials and request limits.
[Seasonal schedule](../plans/hosted-weekly-archive-pipeline.md#cadence-and-model-editions)

## Activate from your Mac

After the scheduling change is on `main`, use a checkout of that revision,
Python 3.9 or later, and signed-in Google Cloud and GitHub CLIs. The Google
account needs access to enable APIs and manage these jobs, the workflow, its
secret and service identities in SportsRank. The GitHub account needs
repository variable access and permission to create the dispatch token.

```bash
bash ops/scheduler/setup.sh
```

1. Confirm the printed Google account, project and GitHub repository.
2. On first use, create a fine-grained token for the single repository
   `arkar16/sportsrank` with **Actions → Read and write**. Paste it into the
   hidden local prompt. Setup sends it directly to Secret Manager.
3. Setup exercises each Scheduler job using a unique dry-run ID. Each probe
   must reach the real updater on GitHub, finish successfully and report that
   it handled the delivery. The runner receives no sports-provider credentials
   during a dry run. A missing cache reports that acquisition would be required.
4. Confirm the switch after all three probes pass. Setup verifies all three
   live job definitions before setting `SPORTSRANK_TIMER_SOURCE=gcp`. The
   next scheduled slot starts the first live update. Rerunning setup after
   activation checks the configuration.

On a preparation error the GitHub timer remains selected. Rerun setup from
an updated checkout. It reuses the saved GitHub token, creates Google's
managed Workflows and Scheduler identities, and grants each its documented
service-agent role on SportsRank. Setup retries briefly when Google reports
that a newly created service agent is still missing. Other IAM errors identify
the operation for the project administrator to check.
[Google-managed service agents](https://docs.cloud.google.com/iam/docs/service-agents)

Enabling a previously disabled
Scheduler API can deliver old missed jobs in that project. Check for any
unrelated dormant jobs if the project used Scheduler before.

The invoker identity receives only `workflows.executions.create` in this
project. The relay identity can access only the dedicated dispatch secret
through the binding this setup creates. Keep Workflows call logging off and
execution history at Basic. Renew the GitHub token before its chosen expiry
by adding a version to `sportsrank-timer-github` in Secret Manager. Retire
the old token after confirming the next dispatch. A 90-day token works until
its GitHub expiration date. The relay reads the latest secret version on each
dispatch, so token rotation takes effect without redeploying the timers.
[Workflows secret handling](https://docs.cloud.google.com/workflows/docs/reference/googleapis/secretmanager/v1/projects.secrets.versions/accessString)

## Check or recover a run

```bash
bash ops/scheduler/setup.sh status
```

An enabled Scheduler job confirms the clock configuration. The relay returns
the GitHub run URL. Look for **Google timer cbb YYYY-MM-DD** or **Google timer
cfb YYYY-MM-DD** in the hosted workflow. Its conclusion includes the
publication result when a release was due. The independent GitHub check at
8:23 p.m. Eastern fails for each in-season day lacking a successful update.
Check failed runs in Actions or enable Actions failure notifications for the
repository. GitHub can delay this check if its scheduler is busy.
[Update runs](https://github.com/arkar16/sportsrank/actions/workflows/hosted-live-updates.yml) ·
[Completion checks](https://github.com/arkar16/sportsrank/actions/workflows/check-hosted-timers.yml)

One private receipt per sport and Eastern date identifies the owning automatic
run. A duplicate exits before acquisition. The owning run can resume from its
retained inputs. An update queued past its supplied date stops for inspection.
Manual dispatch remains available for an authorized recovery.
[Archive and contest recovery](../plans/hosted-weekly-archive-pipeline.md#private-state-and-cutover)

If an update promoted archives and publication failed, inspect the live
revision. For an owner-authorized retry use **Re-run failed jobs** on the
original GitHub run. Its successful update job supplied the exact code SHA
and archive pair. A changed main revision or archive pair can block that
retry; reconcile the release before attempting another publication.
[Publication runbook](direct-publication.md)

To switch future updates back to GitHub and pause the Google jobs, run

```bash
bash ops/scheduler/setup.sh rollback
```

The selector changes first, so a partial pause leaves one effective timer
source. An admitted update finishes under the shared queue. Paused Google
jobs still count toward the billing account's three free Scheduler jobs.
These three schedules plus the relay and one secret version fit the published
no-cost allowances when those allowances are available on the billing account.
[Scheduler pricing](https://cloud.google.com/scheduler/pricing) · [Workflows pricing](https://cloud.google.com/workflows/pricing) · [Secret Manager pricing](https://cloud.google.com/secret-manager/pricing)
