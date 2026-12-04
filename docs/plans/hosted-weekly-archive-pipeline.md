# Hosted archive updates

Google Cloud runs the scheduled writer and publisher. GitHub retains the reviewed source. The owner selects the active timer and authorizes cutover. [Hosting decision](../adr/0036-run-scheduled-updates-on-google.md) · [Operate and recover the jobs](../operations/cloud-run-archive-jobs.md)

## Cadence and model editions

Football follows the regular-season, bowl and catch-up clocks. Basketball refreshes daily in season. The official Monday edition and the provisional daily view answer different questions. When interpreting a change, identify the edition and the results that were eligible at its cutoff. [Seasonal schedules](../../ops/scheduler/jobs.py) · [Model decision](../adr/0031-weight-basketball-outcomes-by-pregame-spread.md) · [Update and replay tests](../../tests/test_hosted_updates.py)

## Private state and cutover

Before the first seed, quiesce other writers and reconcile the shared credential's current-month usage with the authoritative private ledger. Use the verified archive pair. An unexpected object generation, outstanding source attempt or conflicting contest readback requires operator reconciliation. [Timer activation](../operations/cloud-scheduler.md) · [Job cutover and retained-cycle replay](../operations/cloud-run-archive-jobs.md) · [Contest reconciliation](../operations/monday-automation.md#submit-the-model-contest)

The original GitHub workflow, seed commands and November basketball recovery are dated records. [Migration procedure](https://github.com/arkar16/sportsrank/blob/1066999ae3f7d00527032b5b00b3f9d18368d422/docs/plans/hosted-weekly-archive-pipeline.md) · [November repair](https://github.com/arkar16/sportsrank/issues/240)
