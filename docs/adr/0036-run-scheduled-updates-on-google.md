---
status: accepted
---

# Run scheduled archive updates and data publication on Google Cloud

The owner approved moving the basketball and football clocks, archive updates
and data publication to Google in December 2026. GitHub stores and reviews
the source, model changes and release tooling. A scheduled run must complete
with GitHub unavailable.

Cloud Scheduler delivers the existing three seasonal schedules to a Google
Workflow. Cloud Run Jobs do the metered sport update and the subsequent
publication under separate identities. Only the production update job may
receive the sports-data and football-contest credentials from Secret Manager.
The canonical acquisition, contest, archive promotion and historical edition
rules continue to apply. [ADR-0009](0009-meter-and-gate-every-cfbd-request.md)

The updater seals the tested serving database before archive promotion. The
publisher verifies its digest and the selected archive generations. Google
builds the public image, deploys its digest to the existing web service and
checks Firebase's live response. Keeping the stable rewrite and assets for
data-only releases avoids a second website build. Software and asset releases
require an explicit reviewed rollout. [Serving contract](0033-serve-dynamic-html-from-sqlite.md)

A generation-checked Google object coordinates both sports through publication.
A retained cycle can resume its verified promotion or publication after an
interruption. A bootstrap publication uses the existing published pair and a
separate receipt so both sports retain their day's normal delivery.
