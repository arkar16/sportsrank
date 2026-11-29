# Current architecture

[SportsRank](https://sportsrank.top/) publishes CORS rankings, forecasts and
historical records for college football and men’s basketball. The
[serving decision](../adr/0033-serve-dynamic-html-from-sqlite.md) defines the
public format and URL contracts.

## Request path

```mermaid
flowchart LR
    reader["Reader"] --> hosting["Firebase Hosting · sportsrank.top"]
    hosting -->|Page requests| origin["Cloud Run · sportsrank-web"]
    hosting --> assets["Static assets and source sheets"]
    archives["Private GCS · sport archives"] --> export["GitHub Actions · offline export"]
    export -->|Release image via Artifact Registry| origin
```

Firebase Hosting terminates HTTPS for `sportsrank.top`. The `www` hostname
redirects to the apex. Hosting serves the tracked assets and historical text
sheets under `website/`. Its catch-all rewrite sends other application requests
to the `sportsrank-web` Cloud Run service in `us-central1` of project
`sportsrank-837af`. [Hosting configuration](../../firebase.json)

Cloud Run runs Gunicorn with `web.app:from_env()`. The image contains the WSGI
application, public assets and one SQLite release database. The application
opens that database read-only in immutable mode and renders complete HTML on
request. Rendering uses the standard library and `web/` modules. It has no
source API, archive-write or model-training dependency. [Runtime image](../../Dockerfile)

`web/app.py` owns routing and HTTP behavior. `web/legacy.py` maps historical
HTML paths to permanent redirects. The `web/render*.py` modules query rankings,
games, forecasts, program histories and derived views. Search, comparisons and
simulators operate on release data. A simulator selection changes only the
response to that request. `web/schema.py` defines the serving schema.

The app sends release-specific ETags for HTML and gives final and historical
views longer cache lifetimes than active views. Hosting sets cache headers on
its static assets. Rendered asset URLs carry content versions where configured.
`/health` returns the release ID with `Cache-Control: no-store`. Use the
[publication runbook](../operations/direct-publication.md) to verify a
candidate against the live site.

## Data and release path

| Boundary | Responsibility |
| --- | --- |
| [Hosted acquisition](../../scripts/hosted_update.py) | GitHub Actions retrieves metered source data and stages archive updates. It journals provider responses, request usage and contest attempts in private GCS. |
| [Sport archives](../../web/archive.py) | One SQLite database per sport retains normalized games, rankings, forecasts, editions and provenance. Update and replay operate on writable copies with integrity checks. |
| [Archive receipt](../../scripts/hosted_archives.py) | Private `archives/release.json` binds the two archive objects by GCS generation and SHA-256. The writer checks the base generations and candidate digests when promoting a verified pair. |
| [Serving export](../../web/export_db.py) | Offline export compiles one public read model, including indexes for game measures, search, comparisons, records and simulation. The archive-backed exporter produces zero stored HTML pages. |
| [Publication](../operations/direct-publication.md) | Staging and production export and verify the selected archive pair before building an image. Production deploys the image to Cloud Run and publishes Hosting assets and rewrites. |

Git holds application code, public assets and portable fixtures. Private GCS
holds the sport archives, raw acquisition responses and operational ledgers.
The public export restricts downloadable data to the two historical football
source sheets. Performance data and derived reports are available through HTML
views. [Hosted archive procedure](../plans/hosted-weekly-archive-pipeline.md)

## Ranking and archive boundaries

- `cfb/season_source.py`, `season_snapshot.py`, `snapshot_cache.py` and
  `request_meter.py` implement the CFBD v2 source boundary. Explicit source
  operations produce shared snapshots. Model evaluation, archive replay and
  release export reuse retained inputs.
- `cfb/week_calendar.py` normalizes provider weeks against source-backed
  season calendars. `postseason_registry.py` carries the bounded historical
  correction registry. Schema 4 separates provider phase and playoff evidence
  from calendar, registry and migration provenance.
- `cfb/cors_v1.py` and `cbb/cors_v1.py` replay the current CORS models from the
  sport archives. The writers retain issued forecasts and calculate new
  checkpoints from eligible results. Football advances through completed
  slates. Basketball keeps the provisional live checkpoint separate from the
  official Monday editions. [Model decisions](../adr/README.md)
- `cfb/market_lines.py` selects retained provider quotes and grades market
  comparisons. `scripts/hosted_performance.py` refreshes football evaluation
  data before export. [Forecast decision](../adr/0019-evaluate-predictions-against-market-lines.md)

Local development uses [archive copies and portable fixtures](../../README.md#run-the-site-locally).
Changes to the model or source evidence may require a replay of a writable
archive and new archive verification. Renderer changes use the existing
archive pair. HTML-only changes belong in the serving app or its assets.

## Historical tooling

The one-time `web.archive build-cfb --site <retained-site>` import reads the
historical score sheets and issued evidence. `web.archive build-cbb` also
accepts a retained normalized basketball database; use
`web.archive repair-cbb` for old v3 imports that lack time and venue fields.
Football game data extends back to 1869, before ranked seasons begin in 1897.
[Archive commands](../../README.md#update-a-weekly-archive)

The `cfb.recovery`, `cfb.release`, `cfb.public_site` and
`cfb.publication_cli` modules reproduce or inspect earlier static releases and
their evidence. `cfb/historical_rebuild.py` and `cfb/historical_correction.py`
support offline reconstruction and independent validation against the retained
inputs. The [historical recovery contract](../plans/2026-p0-recovery-and-backfill.md)
describes their original lifecycle. The [cleanup roadmap](../plans/repository-structure-cleanup.md)
tracks remaining legacy entry points. The standalone NFL experiments remain
under `legacy/nfl/`.
