# Hosted weekly archive pipeline

**Draft / Awaiting Owner Infrastructure Approval (GCS bucket & workflow activation)**

The proposed Monday 08:00 America/Indiana/Indianapolis job would turn retained
football and basketball inputs into one reviewable weekly data PR. Cloud Run
would continue to read the public serving database compiled from the merged
sport archives. The owner controls the bucket, identity, activation, merge
authority and production release. [Hosted migration #54](https://github.com/arkar16/sportsrank/issues/54) · [Weekly contract #48](https://github.com/arkar16/sportsrank/issues/48)

## Private inputs and authority

Place the authoritative request ledger, raw seasonal snapshots, captured market
lines, issued forecast records and contest attempt/readback receipts in a private
GCS bucket in `sportsrank-837af`. Before cutover, restore the complete existing
ledger and its associated snapshots into staging and compare their hashes and
request totals. Record the approved opening object generations. The owner
selects retention, recovery, location and billing settings.

The hosted job would exchange a GitHub OIDC token for a short-lived Google
credential. Restrict trust to the intended repository, protected ref, workflow
and environment. Give that identity the object permissions needed for the
weekly prefixes, enforce bucket-level IAM and public-access prevention, and
keep deployment credentials separate. Untrusted PR code has no private input
access. Provision the approved provider and contest credentials in protected
runtime secret storage. Keep provider data and credentials out of public logs,
caches, Actions artifacts, PR descriptions and serving exports.

## One weekly cycle

1. Start from the current reviewed main commit. Use a per-season and per-slate
   cycle ID and one concurrency group. Check the persisted cycle journal and
   prior ledger generation before acquiring anything. Persist a metered request
   reservation with a generation precondition **before** sending each authorized
   request. On interruption or uncertain transport, reconcile the charged
   attempt from private evidence. Stop on competing writers, a missing ledger
   or an exhausted allowance. Active-season requests require an applicable
   allowance for that provider and cycle.
2. Save the acquisition input and its digest privately, then hand the offline
   job a verified CFB Season Snapshot or normalized games JSON for each sport.
   Copy both committed archives to staging. Require basketball's historical
   factual repair to have passed independent replay verification before hosted
   activation. Run `update-cfb` and `update-cbb` with the cycle's fixed edition
   time. Record games added and graded, old and new checkpoints, and receipts
   for the issued slate. An unchanged slate can finish without a data PR.
3. Export the public release from the staged pair. Run the offline unit and
   archive preservation checks, hosting checks, and the frozen historical URL
   parity verifier. Verify that sealed paths are absent from the public export,
   both new checkpoints render, prior issued handicaps survive, and dated
   editions retain their original SHA-256 digests. Keep private inputs in
   the staging job. [Offline verification](../../README.md#safe-offline-verification)
4. Open or update the weekly data PR against the pinned base using an identity
   that triggers the required PR checks. Include only approved archive deltas
   and reviewed public evidence. The hosted implementation also needs the
   active performance reports and provider-line grades regenerated from the
   retained forecasts and market lines. The weekly archive commands supply
   updated rankings, fixture results, pregame lines and impacts. Report archive
   hashes, check results, source
   coverage, pending games and the cycle ID. A new main baseline requires
   a fresh staging and verification pass against that baseline.
5. Keep production publication and contest submission as separately authorized
   steps. The existing release path publishes the reviewed serving artifact.
   The contest lane matches the future slate, verifies pick sign and identities,
   and saves the attempt before submission. After a timeout, compare remote
   picks and store the exact readback privately before any further write.
   [Publication runbook](../operations/direct-publication.md) ·
   [Contest and cycle reconciliation](../operations/monday-automation.md)

## Activation evidence

The owner would review an isolated replay from restored bucket objects, a
repeated-cycle run that consumes zero additional provider requests, recovery
from an interrupted attempt, and a generated PR with passing offline and route
checks. Confirm that the current writer is quiescent before enabling a schedule.
Bucket creation, OIDC trust, live acquisition allowances and enabling the GitHub
Actions schedule each belong to the infrastructure and activation decision.
