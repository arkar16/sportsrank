#!/usr/bin/env bash
set -euo pipefail
mkdir -p /work/tmp /work/source/data /work/source/.sportsrank
shopt -s dotglob nullglob
for entry in /opt/source/*; do
  case "${entry##*/}" in
    website|docs|legacy|.venv|data|.sportsrank|.git) continue ;;
  esac
  cp -R -- "$entry" /work/source/
done
shopt -u dotglob nullglob

ln -s /opt/worker-venv /work/source/.venv
ln -s /opt/source/docs /work/source/docs
ln -s /opt/source/legacy /work/source/legacy
if [[ ${1:-} == publish && ${SPORTSRANK_WEB_BASE_IMAGE:-} != *[![:space:]]* ]]; then
  # The legacy full build context rejects symlinks, including asset ancestors.
  cp -R /opt/source/website /work/source/website
else
  ln -s /opt/source/website /work/source/website
fi
cd /work/source
export SPORTSRANK_CODE_SHA
read -r SPORTSRANK_CODE_SHA </opt/worker-revision
case "${1:-}" in
  update|publish) exec .venv/bin/python -m scripts.native_sport_job "$@" ;;
  *) exec .venv/bin/python -m scripts.cloud_run_rehearsal "$@" ;;
esac
