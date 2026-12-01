#!/usr/bin/env bash
# Operator-only provisioning and timer ownership transitions. Never reads secrets.
set -euo pipefail
set +x
export CLOUDSDK_CORE_LOG_HTTP=false
export CLOUDSDK_CORE_SHOULD_PROMPT_TO_ENABLE_API=false
export GH_HOST=github.com
exec python3 "$(dirname "$0")/native_setup.py" "$@"
