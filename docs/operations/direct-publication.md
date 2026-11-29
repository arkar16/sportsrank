# Stage and publish the Cloud Run release

Production is [`https://sportsrank.top`](https://sportsrank.top/). Firebase
Hosting in `sportsrank-837af` serves assets and routes page requests to
`sportsrank-web` in `us-central1`. Staging uses the separate
`sportsrank-web-dev` Cloud Run service and its own service URL. See the
[serving architecture](../architecture/overview.md) for the request path.

## Choose a release workflow

| Purpose | Entry point |
| --- | --- |
| Preview branch code against the approved archive pair | Manually dispatch [Deploy Cloud Run staging preview](../../.github/workflows/cloud-run-staging.yml) on a ref permitted by the `sportsrank` environment. Read the preview URL and verification result in the run. The workflow deploys only `sportsrank-web-dev`. |
| Publish code or assets to production | An approved merge to `main` triggers [Publish SportsRank to Cloud Run and Firebase Hosting](../../.github/workflows/firebase-hosting-publish.yml) if the paths match its push filter. The filter covers the serving app, website assets, image inputs, publication checks and Hosting configuration. |
| Publish the current main and approved archives on demand | Use an owner-authorized manual dispatch of the production workflow on `main`. |
| Publish routine data updates | [Hosted live archive updates](../../.github/workflows/hosted-live-updates.yml) calls production after promoting a verified archive pair. The caller supplies the expected main SHA and pair. See the [hosted archive runbook](../plans/hosted-weekly-archive-pipeline.md). |

Standalone edits under `docs/` and to the root README use portable CI.
A change to modelling or acquisition code may need its own archive replay
or update before the results appear in the serving database.

Use the [offline developer checks](../../README.md#safe-offline-verification)
before review. The workflows download both private archive files identified
in `archives/release.json` by GCS object generation and verify each SHA-256.
A missing archive, pending promotion, digest mismatch or unexpected pair
stops the build. Hosted publication also checks the requested main SHA. The
publisher and stager use the Google identity supplied by the `sportsrank`
GitHub environment. The serving process uses only the bundled public release.

The release ID is `<git-sha>-<cfb-generation>-<cbb-generation>`. The workflows
export SQLite with that ID, run [private release verification](../../scripts/verify_private_release.sh),
and push the image to `us-central1-docker.pkg.dev/sportsrank-837af/sportsrank/web`.
Staging tags use a `dev-` prefix. Private verification covers both archives
and renders the destinations of the frozen legacy HTML manifest.

## Check production

Production deploys the Cloud Run revision first and publishes Firebase Hosting
assets and rewrites second. The workflow then checks the apex release ID,
the `www` redirect, both sports, team and conference pages, assets, a
historical text sheet, representative legacy redirects and excluded data.
The [workflow](../../.github/workflows/firebase-hosting-publish.yml) lists the
exact smoke checks.

For read-only investigation, check the live identity and a historical
redirect from the apex.

```sh
curl -fsS https://sportsrank.top/health
curl -sS -o /dev/null -w '%{http_code} %{redirect_url}\n' \
  https://sportsrank.top/cfb/years/2026/2026_CFB.html
```

Compare the returned `release_id` with the expected code and archive pair.
The legacy example should return HTTP 301 to `/cfb/2026`. Sample the changed
pages and their destination status. The site serves sports data as HTML.
The two historical football `.source.txt` sheets are public. Retired sports
data downloads and sealed metadata return HTTP 404. The health response
contains service status and release identity.

## Reconcile an interrupted release

Record the expected release ID, workflow run, observed live ID, and page and
redirect results in the delivery issue. A merged PR, a verified export, a
promoted private pair and a verified public release are separate milestones.
A pending or promoted pair can differ from the release visible on the apex.

Before another write, locate the failing step and compare the archive receipt,
Cloud Run revision, Hosting release and apex response. A failed pre-deployment
gate stops the publisher before changing the origin. A failure after the
Cloud Run step can leave a new origin serving behind the existing Hosting
configuration. Use the owner’s recovery decision for any rollback or
republish. Keep private archive and contest evidence in the hosted state.
