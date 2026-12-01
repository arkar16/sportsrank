#!/usr/bin/env bash
# Package tracked source, or install the read-only staging job from this checkout.
set -euo pipefail
root=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)
revision=$(git -C "$root" rev-parse HEAD)
project=sportsrank-837af
region=us-central1
job=sportsrank-archive-preview
account="$job@$project.iam.gserviceaccount.com"
image="$region-docker.pkg.dev/$project/sportsrank/archive-worker"

package() {
  mkdir "$1"
  git -C "$root" archive --format=tar.gz "$revision" > "$1/sportsrank.tar.gz"
  git -C "$root" show "$revision:ops/cloud-run-jobs/Dockerfile" > "$1/Dockerfile"
  printf '%s\n' "$revision" > "$1/revision"
}

case "${1:-}" in
  package) [[ $# == 2 ]] || exit 2; package "$2"; exit ;;
  deploy) [[ $# == 1 ]] || exit 2 ;;
  *) echo "Usage: bash ops/cloud-run-jobs/stage.sh package NEW_DIRECTORY | deploy" >&2; exit 2 ;;
esac

cloud() { gcloud --quiet --project="$project" "$@"; }
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
package "$scratch/context"
cloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com iam.googleapis.com
jobs=$(cloud run jobs list --region="$region" --format='value(metadata.name)')
if grep -Fxq "$job" <<< "$jobs"; then
  owner=$(cloud run jobs describe "$job" --region="$region" --format='value(metadata.labels.managed_by)')
  [[ "$owner" == sportsrank-archive-preview ]] || { echo "Unexpected owner of $job" >&2; exit 1; }
fi
identity=$(cloud iam service-accounts list --filter="email=$account" --format='value(displayName)')
if [[ -z "$identity" ]]; then
  cloud iam service-accounts create "$job" --display-name="SportsRank read-only archive rehearsal"
elif [[ "$identity" != "SportsRank read-only archive rehearsal" ]]; then
  echo "Unexpected owner of $account" >&2; exit 1
fi
objects="projects/_/buckets/sportsrank-private-inputs/objects"
condition="resource.name.startsWith(\"$objects/archives/\") || resource.name.startsWith(\"$objects/state/snapshots/\")"
cloud storage buckets add-iam-policy-binding gs://sportsrank-private-inputs \
  --member="serviceAccount:$account" --role=roles/storage.objectViewer \
  --condition="title=sportsrank-archive-preview,expression=$condition" --format=none

digest=$(cloud builds submit "$scratch/context" --region="$region" --tag="$image:$revision" \
  --suppress-logs --format='value(results.images[0].digest)')
[[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]] || { echo "Missing build image digest" >&2; exit 1; }
cat > "$scratch/job.yaml" <<YAML
apiVersion: run.googleapis.com/v1
kind: Job
metadata:
  name: $job
  labels:
    cloud.googleapis.com/location: $region
    managed_by: sportsrank-archive-preview
    source_revision: $revision
spec:
  template:
    spec:
      taskCount: 1
      parallelism: 1
      template:
        spec:
          serviceAccountName: $account
          maxRetries: 0
          timeoutSeconds: '3600'
          volumes:
          - name: workspace
            emptyDir: {medium: Disk, sizeLimit: 10Gi}
          containers:
          - image: $image@$digest
            resources:
              limits: {cpu: '2', memory: 4Gi}
            volumeMounts:
            - {name: workspace, mountPath: /work}
YAML
cloud run jobs replace "$scratch/job.yaml" --region="$region"
echo "Staged $job at $revision ($digest)."
