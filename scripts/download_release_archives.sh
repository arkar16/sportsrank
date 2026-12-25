#!/usr/bin/env bash
# Download one approved pair using generation-specific URLs.
set -euo pipefail
prefix=gs://sportsrank-private-inputs/archives
mkdir -p data
stage=$(mktemp -d data/.download-XXXXXXXX)
trap 'rm -rf -- "$stage"' EXIT
gcloud storage cp "$prefix/release.json" "$stage/release.json"
python3 - "$stage/release.json" > "$stage/objects" <<'PY'
import json
import re
import sys

with open(sys.argv[1]) as stream:
    release = json.load(stream)
if "pending" in release:
    raise SystemExit("Private archive promotion is pending")
for sport in ("cfb", "cbb"):
    entry = release["archives"][sport]
    generation, digest = str(entry["generation"]), entry["sha256"]
    if not re.fullmatch(r"[1-9][0-9]*", generation) or not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise SystemExit("Invalid private archive receipt")
    print(sport, generation, digest)
PY
# Compare digests directly: the macOS sha256sum cannot read a checklist from stdin, and older macOS has only shasum.
if command -v sha256sum > /dev/null; then sha256=(sha256sum); else sha256=(shasum -a 256); fi
generations=()
while read -r sport generation digest; do
  filename="$sport-archive.sqlite3"
  gcloud storage cp "$prefix/$filename#$generation" "$stage/$filename"
  actual=$("${sha256[@]}" < "$stage/$filename")
  test "${actual%% *}" = "$digest"
  generations+=("$generation")
done < "$stage/objects"
pair="${generations[0]}-${generations[1]}"
if [[ -n "${EXPECTED_ARCHIVE_PAIR:-}" ]]; then test "$pair" = "$EXPECTED_ARCHIVE_PAIR"; fi
for sport in cfb cbb; do mv -- "$stage/$sport-archive.sqlite3" "data/$sport-archive.sqlite3"; done
if [[ -n "${GITHUB_OUTPUT:-}" ]]; then echo "archive_pair=$pair" >> "$GITHUB_OUTPUT"; fi
