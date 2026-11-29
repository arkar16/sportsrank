# Repository structure cleanup

## Preserved NFL relocation

Keep this pass conservative and byte preserving:

- retain the unsupported NFL experiments at `legacy/nfl/`;
- keep their direct script entry points and document them in `legacy/README.md`;
- keep repository navigation in `README.md` aligned with the supported CFB
  runtime, website, tests, docs, and legacy helpers.

This pass does not move CFB code, runtime or data, tests, website artifacts,
workflow files, or shared helpers, and does not refactor behavior. It does not
introduce a plugin framework.

## Acceptance

Integration acceptance requires verifying that the NFL relocation preserves
file bytes, references resolve from a repository-root checkout, and the
documented invocation `python legacy/nfl/nfl_spread.py` remains portable. Run
the locked test suite against the integrated recovery tree; its result remains
an acceptance check for integration. Preserve public website URLs throughout.

Gate1 correctness and review acceptance belong to the recovery task; this
structural plan cannot waive or supersede that acceptance.

## Generated HTML retirement

The [serving migration record](dynamic-sqlite-site-architecture.md) links
the completed retirement. Current page rendering lives in `web/` and assets
in `website/`. The [archive commands](../../README.md#update-a-weekly-archive)
cover local updates and replays for both sports.

A repository-wide caller audit found one executable reference to the obsolete
root homepage writer in `cfb/run_cfb_rankings.bat`. Its Windows launcher retains
the football calculation. The removed homepage step linked to retired generated
files. Its private configuration module had no other importer. The historical
workflow notes preserve their original directory listings.

## Sequenced roadmap

1. Inspect callers of the legacy CFB modules and root helpers before
   consolidation. Preserve observable contracts and retained import paths.
2. Introduce shallow `sportsrank/` shared operations and `sports/cfb/` sport
   rules only when verified callers and ownership justify each move; keep
   interfaces explicit and behavior stable.
3. Keep serving tests focused on public response behavior and preserve
   canonical URLs and legacy redirects when changing renderers or assets.
4. Keep the frozen legacy URL manifest and serving parity checks as acceptance
   evidence for the completed HTML retirement under
   [ADR-0033](../adr/0033-serve-dynamic-html-from-sqlite.md).
