# Offline forecast research on Cloud Run

The research job evaluates home win probabilities for one football or basketball season.
It uses the archived game handicap (negative for a home favorite, in hundredths)
and the pinned probability function. It reports the mean squared probability error
(Brier score) and home wins versus expected home wins by ten-point probability band.
Ties, unplayed games and games without a handicap are excluded. This is a diagnostic
of archived margins, not proof that a particular model produced every forecast.
No acquisition, production writes, model promotion or scheduling is part of this job.
[Production ownership](../adr/0036-run-scheduled-updates-on-google.md) stays separate.

## Submit from the authenticated Mac

Run from the repository root with the installed worker source. Use the existing
owner login for the configured SportsRank project. Check status before submitting.

```sh
uv run --locked python -m scripts.cloud_research status
uv run --locked python -m scripts.cloud_research run cfb 2025
```

Use `cbb` with the season ending year for basketball. The CLI prints the UTC
month and slot before waiting, then returns the private JSON report. To retrieve
an existing result, substitute the original month and slot in this example.

```sh
uv run --locked python -m scripts.cloud_research result 2026-12 1
```

A local disconnect can leave the job running. Check the [execution history](https://console.cloud.google.com/run/jobs/details/us-central1/sportsrank-research/executions?project=sportsrank-837af)
and retrieve the original result before considering another submission. A failed
or ambiguous attempt still consumes a slot. Do not reset the ledger, invoke the
job directly, override resources or submit unrelated code through this identity.

## Credit and resource controls

The owner or operator verifies available eligible promotional balance after other
commitments in Cloud Billing before enabling each UTC month. Stop submissions
if remaining credits are in doubt. For example, after verifying at least USD 10
available for research in December 2026, run once:

```sh
uv run --locked python -m scripts.cloud_research enable-month --confirmed-credit-month 2026-12
```

The create-only month ledger cannot be reset by this command. Each submission
reserves USD 0.10 of a USD 10 target by generation-checked append before launch.
Each slot admits one worker claim. No automatic retries. At [Cloud Run job
rates](https://cloud.google.com/run/pricing) of USD 0.000018/vCPU-second and
0.000002/GiB-second, 900 seconds with 1 vCPU and 2 GiB costs about USD 0.0198
in runtime alone. The reservation leaves room for startup, storage and operations.
Status measures reservations. Check billing reports for actual charges, shared
credit consumption and price changes. This is a submission limit, not a billing
cap. Billing can lag and other workloads share the credit pool. No automatic
credit balance lookup or month renewal is performed.

## Install or update

From a clean checkout of the intended commit, run
`uv run --locked python -m scripts.cloud_research install`. The installer
uses the existing preview image pinned by digest for its Python environment,
archive verification and probability function. It passes the committed
standalone worker as Python's command argument, so no source archive or new
build is needed. Keep that entry point small and free of secrets. Check base
revision compatibility when updating the digest. Newly created IAM identities
can take time to propagate. If the bucket reports the new identity is missing,
verify its name and rerun install after propagation.

The dedicated service account reads archives and research ledgers. It can only
create claim and result objects under the research prefix. The operator's CLI
owns reservations and reads results. Storage is private under
`gs://sportsrank-private-inputs/research/v1/YYYY-MM/`. The job stops on pending
archive promotion, generation/hash mismatch, stale month or duplicate claim.
To suspend further work, stop submitting and remove the dedicated job if needed.
Leave ledgers intact. No changes to the production workflow are required.
