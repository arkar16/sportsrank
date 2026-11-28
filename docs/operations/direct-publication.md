# Publish the SportsRank release

Review the archive, serving code and asset changes together. Run the offline
checks in the [README](../../README.md), including a fresh database export and
the frozen legacy-URL sweep. Historical season pages, issued forecasts, and
private receipt exclusions are release contracts.

The production workflow uses the triggering SHA on `main`. Changes to
`data/`, `web/`, `website/`, or the listed hosting and deployment files start
the workflow after merge. An authorized manual dispatch on `main` republishes
that revision. The workflow installs locked dependencies, verifies inputs,
exports the public release, builds the container, deploys the Cloud Run service
and publishes the Firebase rewrites and assets. Its production environment owns
deployment credentials. All ranking inputs come from the offline release.

Verify the live release ID, both sport homepages, historical redirects,
representative program/conference pages, downloads and receipt exclusions.
Record the workflow run and destination evidence in the delivery issue. A failed
smoke check can follow a successful deployment. Inspect the live revision and
obtain owner direction for any rollback or republish.

[Production workflow](../../.github/workflows/firebase-hosting-publish.yml) ·
[Serving decision](../adr/0033-serve-dynamic-html-from-sqlite.md)
