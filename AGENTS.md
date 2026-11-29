# SportsRank

Build college football and men’s basketball CORS rankings and a permanent
statistical-reference site.

## Start with the task

- For resuming project work or choosing the next design topic, read
  `docs/work/current.md`. For a specific ticket, start with that ticket.
- Read `CONTEXT.md` for domain work and the relevant ADRs using `docs/adr/README.md`.
  Read `docs/architecture/overview.md` when changing module boundaries.
- For staging, production or live verification, read
  `docs/operations/direct-publication.md`. For hosted acquisition or archive
  promotion, read `docs/plans/hosted-weekly-archive-pipeline.md`. For historical
  reconstruction, read the applicable recovery contract linked from current work.
- For documentation changes or handoffs, use `docs/agents/project-memory.md`.

## Product and authority boundaries

- Preserve historical public URLs and the current CORS model unless explicitly
  authorized to change them. Serve core content as complete HTML/CSS from the
  read-only release. Keep provider access in acquisition jobs.
- Every CFBD request crosses the metered Season Snapshot boundary. Ordinary
  tests and cached rebuilds make zero live calls. Fetch allowances require
  explicit authorization; an old plan is not a fresh allowance.
- Use `CFBD_API` for source acquisition and `CFBD_PRED_API` for the contest.
  Authorized local work uses T3 injection. Hosted acquisition uses the GitHub
  environment described in the hosted runbook. Keep both values out of source,
  arguments, fixtures, generated pages, logs and messages.
- Owner approval governs consequential product and architecture changes,
  merges and production publication. The publication and hosted runbooks
  describe the approved triggers for routine releases.

## Delivery and delegation

Use ask-matt skills for design and delivery. Resolve consequential choices in
ADRs, then define scope, acceptance, dependencies, and ownership in a spec/ticket.
Use T3's native orchestration for authorized delegation. Read the selected role
from `~/.codex/agents/` and the shared routing policy in
`~/.codex/coding-policy.md`; use `~/.codex/worker-handoff.md` for assignments.
Keep project constraints in the task brief; user-level files own role behavior
and model settings. Continue the current thread unless the owner requests another.
Run the offline checks in `README.md` for code/build changes; add focused
regressions for changed contracts. Keep acceptance independent of renderer
assumptions.

## Agent skills

### Issue tracker

Use GitHub issues for task management under the active tracker fallback;
see `docs/agents/issue-tracker.md`. BB CLI/Tasks requires an explicit owner request.

### Triage labels

Use the default five-role vocabulary when triaging incoming issues;
see `docs/agents/triage-labels.md`.

### Domain docs

Use the single-context glossary and ADR layout; see `docs/agents/domain.md`.

## Reconstructed picks

SportsRank is a fun project for exploring what CORS would have predicted. Generate and grade spreads for completed games whenever useful. Use only results available at the game's pregame rating checkpoint. The game's own result and later results cannot enter its prediction. Publication before tipoff is optional. Use preserved issued editions only when the question specifically asks what was published.
