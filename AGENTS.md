# SportsRank

SportsRank builds college football (CFB/FBS) and men's basketball (CBB/D-I) CORS
rankings and serves dynamic HTML from a read-only SQLite database on
**GCP Cloud Run** behind Firebase Hosting, with **zero tracked site `.html`
files under `website/`** (`website/` holds only static assets and the two
historical `.source.txt` sheets).

## Session pre-flight (mandatory)

Before reading source files or editing code, every agent must verify:

1. **Branch and freshness against `origin/main`:** refresh the remote ref
   (`git fetch origin main`) when writable/online — or when inspecting
   read-only, compare `git ls-remote origin refs/heads/main` against
   `git rev-parse origin/main` and confirm they match — before running
   `git rev-parse --abbrev-ref HEAD` and
   `git rev-list --left-right --count HEAD...origin/main`. Never build a feature
   on a stale local branch behind `origin/main` (for example, an old review
   branch parked in the repo root); switch or hand off to a fresh `origin/main`
   worktree first.
2. **Zero `.html` files in `website/`:** verify both the Git index and working
   tree are clean — `git ls-files 'website/*.html' 'website/**/*.html'` AND
   `find website -name '*.html' -print -quit` must both be empty. If `website/`
   contains tracked or untracked generated `.html` files, STOP — you are on a
   stale or contaminated pre-cutover checkout.
3. **Asset and output discipline:** never generate or commit `.html` files
   inside `website/`, and keep shared frontend assets (`sort-history.js`,
   `record-book.css`) mirrored identically between `cfb/assets/` and
   `website/cfb/assets/`.

## Start with the task

- For resuming project work or choosing the next design topic, read
  `docs/work/current.md`. For a specific ticket, start with that ticket.
- Read `CONTEXT.md` for domain work and the relevant ADRs using `docs/adr/README.md`.
  Read `docs/architecture/overview.md` when changing module boundaries.
- Before changing recovery or publication, read the applicable sections of
  `docs/plans/2026-p0-recovery-and-backfill.md` and the publication runbook linked
  from current work.
- For documentation changes or handoffs, use `docs/agents/project-memory.md`.

## Product and authority boundaries

- Preserve historical public URLs and the current CORS model unless explicitly
  authorized to change them. Keep core content in server-rendered static
  HTML/CSS (no client-side SPA/API dependency for core content; never commit
  pre-generated `.html` files under `website/`).
- Every CFBD request crosses the metered Season Snapshot boundary. Ordinary
  tests and cached rebuilds make zero live calls. Fetch allowances require
  explicit authorization; an old plan is not a fresh allowance.
- Use T3-injected `CFBD_API` for sports data and `CFBD_PRED_API` for the
  football contest. Only the dedicated production `sportsrank-archive-update`
  job may receive these names from Google Secret Manager. Keep both values out of
  source, arguments, fixtures, generated pages, logs, and messages.
- For every SportsRank `gcloud` CLI command, explicitly select project
  `sportsrank-837af` and account `arya.b.karnik@gmail.com` using command- or
  script-scoped settings. Before cloud operations, verify the effective account
  and project; stop and show any mismatch.
- Owner approval governs consequential product and
  architecture changes, merges, and production publication. Technical acceptance
  does not authorize those actions.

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
