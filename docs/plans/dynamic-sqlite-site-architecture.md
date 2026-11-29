# SQLite serving migration

The migration is implemented on `main`. The current decision is
[ADR-0033](../adr/0033-serve-dynamic-html-from-sqlite.md). Use the
[architecture overview](../architecture/overview.md) for code boundaries and
the [publication runbook](../operations/direct-publication.md) for current
release steps.

| Milestone | Evidence |
| --- | --- |
| Offline export, server rendering and first Cloud Run staging | [#199](https://github.com/arkar16/sportsrank/pull/199), [#200](https://github.com/arkar16/sportsrank/pull/200) and [#201](https://github.com/arkar16/sportsrank/pull/201) |
| Production through Firebase Hosting and Cloud Run | [#202](https://github.com/arkar16/sportsrank/pull/202) and [#203](https://github.com/arkar16/sportsrank/pull/203) |
| Generated HTML retirement and legacy route sweep | [#205](https://github.com/arkar16/sportsrank/pull/205) |
| Private archive distribution, automated updates and HTML data delivery | [#206](https://github.com/arkar16/sportsrank/pull/206) |

The local Git tag `archive/final-static-html-2026-11` identifies the final
generated tree at `4ff6e98570a78a065c2db87c67f641bf027a2cf0`. The
[frozen redirect inventory](../../tests/fixtures/legacy_html_paths.txt.gz)
records the 84,341 public HTML paths checked at retirement. Use the retained
tree for static migration tooling and the current export for new serving work.

The reviewed architecture uses Python WSGI on Cloud Run. The
[original migration proposal](https://github.com/arkar16/sportsrank/blob/2c98378011/docs/plans/dynamic-sqlite-site-architecture.md)
records the hosting options and intermediate schema explored before cutover.
