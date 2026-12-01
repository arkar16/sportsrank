# Publish the SportsRank release

Review the archive, serving code and asset changes together. Run the offline
checks in the [README](../../README.md), including a fresh database export and
the frozen legacy-URL sweep. Historical season pages, issued forecasts, and
private receipt exclusions are release contracts.

When GitHub owns publication, its workflow publishes code changes from `main` and accepts an
authorized manual dispatch there. The hosted update workflow also invokes it
after promoting a verified private archive pair. The `sportsrank` environment
supplies the Google identity for staging, production and acquisition. The
publisher checks the private archive receipt. For a code release it downloads
both selected generations, verifies their hashes, exports the serving database
and runs the full release suite.

For a data update, the updater exports once, verifies the exact serving
database, and stores
its compressed bytes and SHA-256 receipt privately under `state/verified-web/`.
Only then can it promote the archives. The publisher resolves the reviewed
commit and both promoted archive hashes, checks the stored generation and
database digest, and packages those same bytes. A binding inside the image
maps the database's candidate identifier to the public commit and two GCS
generation numbers. Missing or mismatched evidence stops publication.
After successful live smoke, the latest data handoff is kept for retries and
the previous published handoff is removed with generation preconditions.
Scheduled Google updates compare prior seasons with their published archive
generations and check current routes. Software changes and the retained basketball
repair run the full private suite and every historical destination. The native
runbook below gives the candidate verification procedure.
[Private archive cutover](../plans/hosted-weekly-archive-pipeline.md)

Verify the live release ID, both sport homepages, historical redirects,
representative program/conference pages, downloads and receipt exclusions.
Record the workflow run and destination evidence in the delivery issue. A failed
smoke check can follow a successful deployment. Inspect the live revision and
obtain owner direction for any rollback or republish.

[Production workflow](../../.github/workflows/firebase-hosting-publish.yml) ·
[Serving decision](../adr/0033-serve-dynamic-html-from-sqlite.md)

For the Google-owned production data publisher and its rollback procedure, use
the [Cloud Run Job runbook](cloud-run-archive-jobs.md).
