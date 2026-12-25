#!/usr/bin/env bash
#
# Guided setup, status check, and rollback for the Cloud Scheduler timer relay.

set -euo pipefail

if [[ -t 1 ]] && command -v tput >/dev/null 2>&1 && [[ "$(tput colors 2>/dev/null || echo 0)" -ge 8 ]]; then
  BOLD=$(tput bold); RESET=$(tput sgr0)
  BLUE=$(tput setaf 4); GREEN=$(tput setaf 2); YELLOW=$(tput setaf 3)
else
  BOLD=""; RESET=""; BLUE=""; GREEN=""; YELLOW=""
fi

TOTAL_STAGES=4
_STAGE_INDEX=0

_clear() {
  [[ -t 1 ]] || return 0
  if command -v tput >/dev/null 2>&1; then tput clear; else printf '\033[2J\033[3J\033[H'; fi
}

stage() {
  _clear
  _STAGE_INDEX=$((_STAGE_INDEX + 1))
  printf '\n%s%s▸ Stage %s/%s · %s%s\n' \
    "$BOLD" "$BLUE" "$_STAGE_INDEX" "$TOTAL_STAGES" "$1" "$RESET"
}

say()  { printf '  %s\n' "$1"; }
step() { printf '  %s•%s %s\n' "$BLUE" "$RESET" "$1"; }
warn() { printf '  %s⚠ %s%s\n' "$YELLOW" "$1" "$RESET"; }

open_url() {
  local url="$1"
  printf '  %s↗ opening%s %s\n' "$GREEN" "$RESET" "$url"
  { if   command -v wslview     >/dev/null 2>&1; then wslview "$url"
    elif command -v explorer.exe >/dev/null 2>&1; then explorer.exe "$url"
    elif command -v xdg-open    >/dev/null 2>&1; then xdg-open "$url"
    elif command -v open        >/dev/null 2>&1; then open "$url"
    else warn "couldn't open a browser — visit it manually: $url"; fi
  } >/dev/null 2>&1 || warn "couldn't open a browser — visit it manually: $url"
}

confirm() {
  local reply=""
  printf '  %s? %s [y/N] ' "$YELLOW" "$1"
  read -r reply || true
  [[ "$reply" =~ ^[Yy] ]]
}

ask_secret() {
  local key="$1" prompt="$2" input
  printf '  %s%s%s ' "$BOLD" "$prompt" "$RESET"
  read -rs input || true
  printf '\n'
  printf -v "$key" '%s' "$input"
}

set +x
unset TIMER_GITHUB_CREDENTIAL
project=sportsrank-837af
repo=arkar16/sportsrank
region=us-central1
relay=sportsrank-timer-dispatch
invoker=sportsrank-timer-invoke
secret=sportsrank-timer-github
role=sportsrankTimerStart
here=$(cd "$(dirname "$0")" && pwd)
export CLOUDSDK_CORE_LOG_HTTP=false
export CLOUDSDK_CORE_SHOULD_PROMPT_TO_ENABLE_API=false
export GH_HOST=github.com

cloud() { gcloud --quiet --project="$project" "$@"; }
scheduler_enabled() {
  local enabled
  enabled=$(cloud services list --enabled --filter='config.name=cloudscheduler.googleapis.com' --format='value(config.name)') || exit 1
  [[ "$enabled" == cloudscheduler.googleapis.com ]]
}
source_setting() {
  gh api --paginate "repos/$repo/actions/variables?per_page=100" \
    --jq '.variables[] | select(.name == "SPORTSRANK_TIMER_SOURCE") | .value'
}
require_account() {
  local name=$1 label=$2 email="$1@$project.iam.gserviceaccount.com" existing
  existing=$(cloud iam service-accounts list --filter="email=$email" --format='value(displayName)')
  if [[ -z "$existing" ]]; then
    cloud iam service-accounts create "$name" --display-name="$label"
  elif [[ "$existing" != "$label" ]]; then
    say "A different service account already uses $email. Inspect it before continuing."
    return 1
  fi
}
has_resource() {
  local wanted=$1 names
  shift
  names=$(cloud "$@" --format='value(name.basename())') || exit 1
  grep -Fxq "$wanted" <<< "$names"
}

case "${1:-setup}" in
  rollback)
    selected=$(source_setting)
    if [[ "$selected" == cloud-run ]]; then
      say "The native Cloud Run updater owns publication. Use the matching saved native cutover backup for rollback."
      exit 1
    fi
    gh variable set SPORTSRANK_TIMER_SOURCE --repo "$repo" --body github
    say "GitHub now supplies the update timers. Pausing the three Google jobs."
    if scheduler_enabled; then python3 "$here/jobs.py" pause; fi
    exit ;;
  status)
    selected=$(source_setting)
    say "Effective timer source: ${selected:-github}"
    if [[ "$selected" == cloud-run ]]; then
      bash "$here/../cloud-run-jobs/native.sh" status
    elif [[ "$selected" == gcp ]]; then
      python3 "$here/jobs.py" status
    elif scheduler_enabled; then
      python3 "$here/jobs.py" list
    else
      say "The Cloud Scheduler API is disabled in $project."
    fi
    exit ;;
  setup) ;;
  *) echo "Usage: bash ops/scheduler/setup.sh [setup|status|rollback]" >&2; exit 2 ;;
esac

stage "Check the SportsRank accounts and workflow"
for tool in gh gcloud python3; do
  command -v "$tool" >/dev/null || { say "Install $tool on this Mac, then rerun setup."; exit 1; }
done
python3 -c 'from zoneinfo import ZoneInfo; ZoneInfo("America/New_York")'
account=$(gcloud auth list --filter='status:ACTIVE' --format='value(account)')
[[ -n "$account" ]] || { say "Run gcloud auth login on this Mac first."; exit 1; }
gh auth status --hostname github.com >/dev/null
project_id=$(cloud projects describe "$project" --format='value(projectId)')
[[ "$project_id" == "$project" ]] || exit 1
selected=$(source_setting)
say "Google account: $account. Project: $project. GitHub repository: $repo."
if [[ "$selected" == gcp ]]; then
  say "Google already supplies the timers. Verifying all three jobs."
  python3 "$here/jobs.py" status
  exit
fi
[[ -z "$selected" || "$selected" == github ]] || { say "Unknown SPORTSRANK_TIMER_SOURCE: $selected"; exit 1; }
workflow_source=$(gh api -H 'Accept: application/vnd.github.raw+json' "repos/$repo/contents/.github/workflows/hosted-live-updates.yml?ref=main")
if ! grep -q 'timer_probe:' <<< "$workflow_source"; then
  say "The timer workflow must be merged to main before setup. GitHub is still supplying the schedules."
  exit 1
fi

stage "Connect a repository-specific GitHub credential"
say "The relay can dispatch Actions in $repo. Your Google login stays on this Mac."
cloud services enable cloudscheduler.googleapis.com workflows.googleapis.com workflowexecutions.googleapis.com \
  secretmanager.googleapis.com iam.googleapis.com cloudresourcemanager.googleapis.com
if has_resource "$secret" secrets list; then
  [[ "$(cloud secrets describe "$secret" --format='value(labels.managed_by)')" == sportsrank-timers ]] || {
    say "An existing secret uses $secret without the SportsRank timer label."; exit 1; }
else
  cloud secrets create "$secret" --replication-policy=automatic --labels=managed_by=sportsrank-timers
fi
latest=$(cloud secrets versions list "$secret" --sort-by='~createTime' --limit=1 --format='value(state)')
if [[ "$latest" != ENABLED ]]; then
  step "Create a fine-grained personal access token. Select arkar16, Only select repositories, and sportsrank."
  step "Give it Actions: Read and write. Choose an expiry and keep the renewal date."
  open_url 'https://github.com/settings/personal-access-tokens/new?name=SportsRank+timer&actions=write'
  ask_secret TIMER_GITHUB_CREDENTIAL "Paste the fine-grained token here (hidden):"
  [[ "$TIMER_GITHUB_CREDENTIAL" == github_pat_* ]] || { say "Expected a fine-grained GitHub token."; exit 1; }
  printf '%s' "$TIMER_GITHUB_CREDENTIAL" | cloud secrets versions add "$secret" --data-file=-
  unset TIMER_GITHUB_CREDENTIAL
fi

stage "Deploy the relay and prove each timer with a dry run"
require_account "$invoker" "SportsRank timer invoker"
require_account "$relay" "SportsRank timer dispatcher"
if has_resource "$role" iam roles list; then
  [[ "$(cloud iam roles describe "$role" --format='value(includedPermissions)')" == workflows.executions.create ]] || {
    say "$role has unexpected permissions."; exit 1; }
else
  cloud iam roles create "$role" --title="Start SportsRank timer executions" --permissions=workflows.executions.create --stage=GA
fi
cloud projects add-iam-policy-binding "$project" --role="projects/$project/roles/$role" \
  --member="serviceAccount:$invoker@$project.iam.gserviceaccount.com" --condition=None --format=none
cloud secrets add-iam-policy-binding "$secret" --role=roles/secretmanager.secretAccessor \
  --member="serviceAccount:$relay@$project.iam.gserviceaccount.com" --condition=None --format=none
if has_resource "$relay" workflows list --location="$region"; then
  [[ "$(cloud workflows describe "$relay" --location="$region" --format='value(labels.managed_by)')" == sportsrank-timers ]] || {
    say "An existing workflow uses $relay without the SportsRank timer label."; exit 1; }
fi
cloud workflows deploy "$relay" --location="$region" --source="$here/dispatch.yaml" \
  --service-account="$relay@$project.iam.gserviceaccount.com" --labels=managed_by=sportsrank-timers \
  --call-log-level=log-none --execution-history-level=execution-history-basic --format='value(name)'
python3 "$here/jobs.py" probe

stage "Activate the verified Google schedules"
say "All three timers reached the updater in dry-run mode. GitHub still supplies the live schedules."
confirm "Switch the live CBB and CFB schedules to Google Cloud now?" || { say "GitHub remains active."; exit 0; }
python3 "$here/jobs.py" arm
first=$(python3 -c 'from datetime import datetime, timedelta; from zoneinfo import ZoneInfo; now=datetime.now(ZoneInfo("America/New_York")); print(now.date() + timedelta(days=int(now.hour >= 6)))')
gh variable set SPORTSRANK_TIMER_MONITOR_FROM --repo "$repo" --body "$first"
gh variable set SPORTSRANK_TIMER_SOURCE --repo "$repo" --body gcp
[[ "$(source_setting)" == gcp ]]
say "Google now supplies all three schedules. The first full day checked for completion is $first."
say "Follow runs at https://github.com/arkar16/sportsrank/actions/workflows/hosted-live-updates.yml"
