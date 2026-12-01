#!/usr/bin/env bash
# Package tracked source, or install the read-only staging job from this checkout.
set -euo pipefail
root=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)
revision=$(git -C "$root" rev-parse HEAD)
project=sportsrank-837af
region=us-central1
job=sportsrank-archive-preview
account="$job@$project.iam.gserviceaccount.com"
image="$region-docker.pkg.dev/$project/sportsrank/archive-worker-preview"

package_worker() {
  mkdir "$1"
  git -C "$root" archive --format=tar.gz "$revision" > "$1/sportsrank.tar.gz"
  git -C "$root" show "$revision:ops/cloud-run-jobs/$2" > "$1/Dockerfile"
  printf '%s\n' "$revision" > "$1/revision"
  # Docker copies this root-owned marker for the unprivileged worker to read.
  chmod 0644 "$1/revision"
}

package_web_base() {
  mkdir "$1"
  python3 - "$root" "$revision" "$1" <<'PY'
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
from tempfile import TemporaryFile

root, revision, context = sys.argv[1:]
context = Path(context)
dockerfile = Path("ops/cloud-run-jobs/Dockerfile.web-base")
web = Path("web")
assets = (Path("website/cfb/assets"), Path("website/cbb/assets"))
source_dirs = (web, *assets)
suffixes = {".css", ".js", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico",
            ".woff", ".woff2", ".ttf", ".otf"}

with TemporaryFile() as source:
    subprocess.run(["git", "-C", root, "archive", "--format=tar", revision, "--",
                    str(dockerfile), *map(str, source_dirs)], stdout=source, check=True)
    source.seek(0)
    with tarfile.open(fileobj=source, mode="r:") as archive:
        for member in archive:
            path = Path(member.name)
            if path.is_absolute() or ".." in path.parts:
                raise SystemExit("Unsafe path in web base archive")
            if any(part.startswith(".") or part == "__pycache__" for part in path.parts):
                continue
            if path.is_relative_to(web) and (member.issym() or member.islnk()):
                raise SystemExit("Symlinks are forbidden in web base source")
            if path in source_dirs and member.isdir():
                (context / path).mkdir(parents=True, exist_ok=True)
            if not member.isfile():
                continue
            if path == dockerfile:
                path = Path("Dockerfile")
            elif not ((path.parent == web and path.suffix == ".py") or
                      (any(path.is_relative_to(directory) for directory in assets) and
                       (path.suffix.lower() in suffixes or path.name == "pt-serif-license.txt"))):
                continue
            target = context / path
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.extractfile(member) as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst)
            target.chmod(0o644)
            os.utime(target, (member.mtime, member.mtime))

if not (context / "Dockerfile").is_file() or not all((context / path).is_dir() for path in source_dirs):
    raise SystemExit("Incomplete web base build context")
PY
}

case "${1:-}" in
  package) [[ $# == 2 ]] || exit 2; package_worker "$2" Dockerfile; exit ;;
  package-preview) [[ $# == 2 ]] || exit 2; package_worker "$2" Dockerfile.preview; exit ;;
  package-web-base) [[ $# == 2 ]] || exit 2; package_web_base "$2"; exit ;;
  deploy) [[ $# == 1 ]] || exit 2 ;;
  *) echo "Usage: bash ops/cloud-run-jobs/stage.sh {package|package-preview|package-web-base} NEW_DIRECTORY | deploy" >&2; exit 2 ;;
esac

cloud() { env -u CFBD_API -u CFBD_API_KEY -u CFBD_PRED_API gcloud --quiet --project="$project" "$@"; }
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
package_worker "$scratch/context" Dockerfile.preview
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
            env:
            - {name: SPORTSRANK_PARALLEL_VERIFY, value: '1'}
            - {name: SPORTSRANK_PARITY_WORKERS, value: '2'}
            resources:
              limits: {cpu: '2', memory: 4Gi}
            volumeMounts:
            - {name: workspace, mountPath: /work}
YAML
cloud run jobs replace "$scratch/job.yaml" --region="$region"
echo "Staged $job at $revision ($digest)."
