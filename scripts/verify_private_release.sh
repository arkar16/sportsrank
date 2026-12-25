#!/usr/bin/env bash
# Exercise the private archives and every published route against the candidate.
set -euo pipefail
export SPORTSRANK_REQUIRE_ARCHIVES=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONPATH=.
test -s data/cfb-archive.sqlite3
test -s data/cbb-archive.sqlite3
test -s .sportsrank/web/sportsrank.sqlite3
if ! command -v google-chrome >/dev/null && ! command -v chromium >/dev/null && ! command -v chrome-headless-shell >/dev/null; then
  echo "The full private release checks require Chromium." >&2
  exit 1
fi
npm run verify:hosting
.venv/bin/python -m compileall -q cfb cbb web tools scripts tests
test "$(gzip -dc tests/fixtures/legacy_html_paths.txt.gz | wc -l)" -eq 84341
# All readers use the same immutable candidate with process-local SQLite connections.
export SPORTSRANK_TEST_SERVING_DB="$PWD/.sportsrank/web/sportsrank.sqlite3"
if [[ "${SPORTSRANK_PARALLEL_VERIFY:-0}" == 1 ]]; then
  .venv/bin/python -m scripts.parallel_release_tests
  .venv/bin/python scripts/verify_web_parity.py --db .sportsrank/web/sportsrank.sqlite3 \
    --manifest tests/fixtures/legacy_html_paths.txt.gz \
    --workers "${SPORTSRANK_PARITY_WORKERS:-$(nproc 2>/dev/null || echo 4)}"
else
  .venv/bin/python -m unittest discover -s tests -v --durations 12
  .venv/bin/python scripts/verify_web_parity.py --db .sportsrank/web/sportsrank.sqlite3 \
    --manifest tests/fixtures/legacy_html_paths.txt.gz --workers 1
fi
