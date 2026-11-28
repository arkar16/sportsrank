#!/usr/bin/env bash
# Run the same private-archive acceptance gates for acquisition, staging and production.
set -euo pipefail
export SPORTSRANK_REQUIRE_ARCHIVES=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONPATH=.
test -s data/cfb-archive.sqlite3
test -s data/cbb-archive.sqlite3
npm run verify:hosting
.venv/bin/python -m compileall -q cfb cbb web tools scripts tests
.venv/bin/python -m unittest discover -s tests -v
test "$(gzip -dc tests/fixtures/legacy_html_paths.txt.gz | wc -l)" -eq 84341
.venv/bin/python scripts/verify_web_parity.py --db .sportsrank/web/sportsrank.sqlite3 --manifest tests/fixtures/legacy_html_paths.txt.gz
