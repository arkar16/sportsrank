#!/usr/bin/env bash
# Fast data-only verification gate for scheduled archive updates with unchanged code.
set -euo pipefail
export SPORTSRANK_REQUIRE_ARCHIVES=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONPATH=.
baseline_data=${SPORTSRANK_BASELINE_DATA:?Pinned predecessor archive directory required}
test -s data/cfb-archive.sqlite3
test -s data/cbb-archive.sqlite3
test -s .sportsrank/web/sportsrank.sqlite3
test -s website/cfb/assets/record-book.css
test -d website/cbb/assets/team-logos
test -n "$(ls -A website/cbb/assets/team-logos)"
.venv/bin/python -m compileall -q web scripts
args=(
  --db .sportsrank/web/sportsrank.sqlite3
  --data data
  --assets website
  --manifest tests/fixtures/legacy_html_paths.txt.gz
  --baseline-data "$baseline_data"
)
if [[ -n "${SPORTSRANK_EXPECTED_RELEASE_ID:-}" ]]; then
  args+=(--expected-release-id "$SPORTSRANK_EXPECTED_RELEASE_ID")
fi
.venv/bin/python scripts/verify_data_release.py "${args[@]}"
