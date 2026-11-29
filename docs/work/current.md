# Current work

Football CORS v1.1.0 and basketball CORS v1.1.0 are served from the compact
private GCS archives downloaded into `data/` for offline export. Football covers 1897–2026, with earlier game
guides back to 1869. To export a local release, run
`uv run --locked python -m web export --data data --site website`. For model
reconstruction on a writable football archive copy, run
`uv run --locked python -m cfb.cors_v1 --archive <copy.sqlite3>`.
The local release includes impact leaderboards, hypothetical matchups, program
comparisons, archive search and active conference race scenarios for both sports.
Owner review and release verification are pending.
[Serving architecture](../architecture/overview.md) · [Game record-book decision](../adr/0034-most-impactful-cors-games.md)

Men's basketball **CORS v1.1.0** weights the winner and final margin by the
pregame spread. The public record book uses the 79 seasons covered by retained
CollegeBasketballData responses, from 1948–49 through 2026–27.
[ADR-0031](../adr/0031-weight-basketball-outcomes-by-pregame-spread.md) ·
[Basketball release #195](https://github.com/arkar16/sportsrank/issues/195)

The CFB record-book redesign is tracked in [program histories #85](https://github.com/arkar16/sportsrank/issues/85),
[season progress #86](https://github.com/arkar16/sportsrank/issues/86),
[school marks #87](https://github.com/arkar16/sportsrank/issues/87),
[sitewide archive and report presentation #91](https://github.com/arkar16/sportsrank/issues/91), and
[record-book copy #93](https://github.com/arkar16/sportsrank/issues/93).
See the [reader experience](../plans/cfb-team-and-season-pages.md) and
[program history decision](../adr/0027-preserve-program-history-across-seasons.md).

Direct Firebase publication and publishing the retained Week 7/8 website are
tracked in [#68](https://github.com/arkar16/sportsrank/issues/68), under
[ADR-0026](../adr/0026-restore-direct-static-publication.md). Use the
[current publication runbook](../operations/direct-publication.md). The old
prepare/seal/execute release procedure is retired. Publication evidence belongs
to #68 and parent #64/#66; do not infer live success from a prepared package.

The October 26 weekly update is tracked in
[#77](https://github.com/arkar16/sportsrank/issues/77): Week 8 final results,
138 Week 8 ratings and 56 Week 9 forecasts. Contest readback verified all 56;
website publication and live verification follow the direct runbook. The task
owns acceptance and destination status. The private request ledger for that cycle was
`.sportsrank/weekly/2026-week9-20261026/acquisition/cfbd_requests.sqlite3` (82 rows,
including the two explicitly approved October 26 requests); preserve its history.

The [hosted update runbook](../plans/hosted-weekly-archive-pipeline.md) owns the active
football schedule, private request ledgers and contest submission procedure.

## Earlier work references

- Weekly data/publication: [#64](https://github.com/arkar16/sportsrank/issues/64),
  merged #65; credential repair [#66](https://github.com/arkar16/sportsrank/issues/66),
  merged #67. #68 replaces the pending sealed recovery with direct publication.
- Accepted season-page layout: #50 / merged #51; live acceptance follows #68.
- Weekly generation/contest: #48. Hosted migration: #54.
- Corrected historical baseline, performance and provider reporting: merged
  #34/#36/#38/#40; preserve those accepted values and original forecasts.

## Merged prerequisites and parked work

- Forecast preservation [#14](https://github.com/arkar16/sportsrank/pull/14),
  permanent 2025 ranking progression [#15](https://github.com/arkar16/sportsrank/pull/15),
  and retained published-spread grading [#22](https://github.com/arkar16/sportsrank/pull/22)
  are merged. ADR-0019 and ADR-0020 remain their domain authorities.
- The SR-24 native Firebase audit parser [#24](https://github.com/arkar16/sportsrank/pull/24)
  and exact public-workbook transport repair [#25](https://github.com/arkar16/sportsrank/pull/25)
  are merged. Read the current audit/publication evidence before asserting that
  deployed state is fully verified; a merge alone does not establish that.
- Football game excitement for current and historical games is tracked in
  [#179](https://github.com/arkar16/sportsrank/issues/179) under ADR-0021.
  The [historical football extension](https://github.com/arkar16/sportsrank/issues/182) covers the earlier archive.
  [Men’s basketball excitement](https://github.com/arkar16/sportsrank/issues/181) uses basketball possession scales.
  Conference projections remain parked. Preserve their branches and evidence.
  The selected forecast-comparison providers are recorded in
  [#23](https://github.com/arkar16/sportsrank/pull/23) and now reconciled into
  ADR-0019 with the October 11 implementation direction. Excitement’s separate
  market policy remains outside this delivery.

## Current-season source and publication boundaries

The October 7 allowance of one metered 2026 games refresh is spent. It reused
cached teams and completed successfully; subsequent builds are offline. Retain
the original source versions and new snapshot privately on the owner’s computer.
The full historical chain is reconstructed under the expanded source bundle,
as required by the current-season extension procedure. Preserve issued forecasts;
reconstructed performance values do not overwrite authenticated pregame forecasts.

On October 11 the owner approved needed API requests after a bounded search for
the provider-survey cache. The selected-line refresh and private retention are
tracked in #37. Reporting/export still make zero live calls; do not infer another
allowance from completed acquisition evidence.

The owner explicitly selected T3-injected `CFBD_API` for this continuation and
prohibited BB CLI/Tasks use. Keep task evidence in the delivery PR/local fallback;
do not infer live tracker status from historical exports. Production approvals follow ADR-0026 and the explicit authority
recorded in each delivery.

## Operational and historical sources

- [Recovery contract](../plans/2026-p0-recovery-and-backfill.md)
- [Publication runbook](../operations/direct-publication.md)
- [ADR index](../adr/README.md): 0026 for current publication; earlier records retain historical context
- [Historical Gate 1 evidence](../evidence/2026-gate1.md)
- [Frozen postseason repair handoff](../archive/postseason-repair/2026-09-09/README.md)
- [Tracker configuration](../agents/issue-tracker.md)

Tasks own current status, verification and residual risk. These pointers do not
authorize a new fetch, deployment, rollback or claim replay.
