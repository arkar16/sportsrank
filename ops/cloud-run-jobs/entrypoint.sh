#!/usr/bin/env bash
set -euo pipefail
mkdir -p /work/tmp /work/source
cp -R /opt/source/. /work/source/
cd /work/source
export SPORTSRANK_CODE_SHA
read -r SPORTSRANK_CODE_SHA </opt/worker-revision
exec .venv/bin/python -m scripts.cloud_run_rehearsal "$@"
