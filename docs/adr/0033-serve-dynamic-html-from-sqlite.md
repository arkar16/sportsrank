---
status: accepted
---

# Serve dynamic HTML from a versioned SQLite release database

## Context

Firebase Hosting originally served a committed tree of generated HTML. Before
the November 2026 cutover, that tree held 84,342 HTML files across football,
men’s basketball and their archives. Changes to navigation or presentation
could rewrite tens of thousands of files. Historical importers still needed
original tables and forecast provenance. Additional sports, archives and
interactive views made the prebuilt file tree expensive to review and deploy.

## Decision

- **Serve one read-only SQLite release.** Build a self-contained public
  read model offline from the two verified sport archives. Render the current
  site from normalized release data and keep generated pages out of Git.
  Retain original issued values and migration evidence in the sport archives.
- **Use Firebase Hosting and Cloud Run.** Firebase Hosting keeps
  `sportsrank.top`, static assets and its edge cache. A Hosting rewrite sends
  application requests to the stateless Python WSGI service on Cloud Run.
  Cloud Run reads the SQLite database bundled into the image.
- **Keep complete HTML/CSS.** The initial response contains the core content.
  JavaScript can enhance that content. CORS rankings and forecasts retain
  their existing models, inputs and pregame boundaries.
- **Keep historical HTML bookmarks.** Use clean canonical routes such as
  `/cfb/2026`, `/cfb/teams/alabama/2026` and `/cbb/seasons/2027`. Preserve
  published HTML paths with HTTP 301 redirects to working archive views.
  Test both the mappings and their destinations against the frozen inventory.
- **Cache by content and release.** Use validators and cache headers for
  rendered pages and longer cache lifetimes for completed views. Verify
  the active release through the uncached `/health` status response.
- **Separate acquisition from serving.** Keep source responses, request
  journals and the sport archives in private GCS. Bind publication to the
  code revision and both verified GCS archive generations. Only authorized
  acquisition accesses sports providers. The web tier serves its bundled
  database and requires no provider credentials.

### Public data distribution amendment, November 28, 2026

The owner chose HTML tables as the public format for provider-derived sports
data. Retired API and JSON/CSV download routes return HTTP 404. The two
historical football source sheets remain available as text, and `/health`
returns operational JSON. Private receipts and raw acquisition inputs stay
outside the public data surface.

## Tradeoffs

Database-backed rendering lets one template change cover every archived
season. It reduces Git churn and gives filtered and interactive views access
to the same release data. The trade-off is a runtime service whose revision
and cache behavior need live verification. A full export must preserve the
historical URL graph and keep the public read model separate from source
evidence.

## Relationship to earlier decisions

- [ADR-0002](0002-static-html-with-progressive-enhancement.md) still governs
  complete HTML and progressive enhancement. This decision changes when HTML
  is rendered.
- [ADR-0003](0003-separate-generation-from-public-hosting.md) still separates
  generation and public serving. GitHub Actions and Cloud Run implement that
  separation.
- This decision replaces [ADR-0008](0008-use-sqlite-behind-static-releases.md),
  the full-site overlay transport in [ADR-0011](0011-build-releases-as-full-site-overlays.md),
  and the static publication procedure in
  [ADR-0026](0026-restore-direct-static-publication.md).
- [ADR-0006](0006-preserve-every-published-artifact.md),
  [ADR-0007](0007-use-a-statistical-reference-presentation.md) and
  [ADR-0009](0009-meter-and-gate-every-cfbd-request.md) continue to govern
  historical URLs, presentation and request accounting.

## Implementation and operations

The [migration record](../plans/dynamic-sqlite-site-architecture.md) links the
merged cutover, archive retirement and hosted update deliveries. The
[architecture overview](../architecture/overview.md) explains the code
boundaries. The [publication runbook](../operations/direct-publication.md) and
[hosted archive runbook](../plans/hosted-weekly-archive-pipeline.md) own the
current release procedure, staging target and update cadence.
