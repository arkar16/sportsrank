# Current work

SportsRank runs on Firebase Hosting and Cloud Run with a serving database
exported from the private football and basketball archives. GitHub Actions
handles routine archive updates. `main` shows integrated code and
[`/health`](https://sportsrank.top/health) identifies the release serving the
apex. Delivery issues hold live verification and outstanding work.

## Active deliveries

- [#222 Week 13 football recovery](https://github.com/arkar16/sportsrank/issues/222).
  The November 29 run verified its nine contest picks. Its website checks
  stopped archive promotion. [#225](https://github.com/arkar16/sportsrank/pull/225)
  added the retained-cycle replay. The issue tracks production verification.
- [#221 Archive search discovery](https://github.com/arkar16/sportsrank/issues/221).
  The issue owns sitemap, canonical URL and search metadata acceptance.

## Start here

- [Run and verify the site locally](../../README.md#run-the-site-locally)
- [Serving architecture](../architecture/overview.md) and
  [ADR-0033](../adr/0033-serve-dynamic-html-from-sqlite.md)
- [Staging and production](../operations/direct-publication.md)
- [Hosted cadence, archive promotion and contest](../plans/hosted-weekly-archive-pipeline.md)
- [Historical recovery contract](../plans/2026-p0-recovery-and-backfill.md) and
  [Gate 1 evidence](../evidence/2026-gate1.md)
