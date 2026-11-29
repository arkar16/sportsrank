# Publish the SportsRank release

Review the archive, serving code and asset changes together. Run the offline
checks in the [README](../../README.md), including a fresh database export and
the frozen legacy-URL sweep. Historical season pages, issued forecasts, and
private receipt exclusions are release contracts.

The production workflow publishes code changes from `main` and accepts an
authorized manual dispatch there. The hosted update workflow also invokes it
after promoting a verified private archive pair. The `sportsrank` environment
supplies the Google identity for staging, production and acquisition. The
publisher reads the release receipt from `gs://sportsrank-private-inputs/archives/`,
downloads each database at its selected generation, and verifies its hash.
A hosted invocation also checks the expected code SHA and archive pair.
The job exports the serving release, runs the full offline suite and legacy
destination checks, then deploys Cloud Run and the Firebase rewrites. Its
release ID combines the code SHA with both GCS generations.
[Private archive cutover](../plans/hosted-weekly-archive-pipeline.md)

Verify the live release ID, both sport homepages, historical redirects,
representative program/conference pages, downloads and receipt exclusions.
Record the workflow run and destination evidence in the delivery issue. A failed
smoke check can follow a successful deployment. Inspect the live revision and
obtain owner direction for any rollback or republish.

[Production workflow](../../.github/workflows/firebase-hosting-publish.yml) ·
[Serving decision](../adr/0033-serve-dynamic-html-from-sqlite.md)
