"""Manage SportsRank alerting, retention and legacy timer cleanup as an operator."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from urllib.parse import unquote, urlsplit

PROJECT = "sportsrank-837af"
REGION = "us-central1"
BUCKET = "gs://sportsrank-private-inputs"
REPO = "arkar16/sportsrank"
LEGACY_SECRET = "sportsrank-timer-github"
ALERT_FILTERS = {
    "SportsRank native workflow failure": (
        'metric.type = "workflows.googleapis.com/finished_execution_count" AND '
        'resource.type = "workflows.googleapis.com/Workflow" AND '
        'resource.labels.workflow_id = "sportsrank-native-dispatch" AND '
        'metric.labels.status != "SUCCEEDED"'
    ),
    "SportsRank native job failure": (
        'metric.type = "run.googleapis.com/job/completed_execution_count" AND '
        'resource.type = "cloud_run_job" AND '
        'resource.labels.job_name = one_of("sportsrank-archive-update", "sportsrank-archive-publish") AND '
        'metric.labels.result = "failed"'
    ),
}
CLEANUP_POLICIES = [
    {"name": "delete_policy", "action": {"type": "DELETE"},
     "condition": {"tagState": "ANY", "olderThan": "604800s"}},
    {"name": "keep_policy", "action": {"type": "KEEP"}, "mostRecentVersions": {"keepCount": 3}},
    {"name": "keep_production", "action": {"type": "KEEP"},
     "condition": {"tagState": "TAGGED", "tagPrefixes": ["prod-"]}},
]


class OpsError(RuntimeError):
    pass


def command(*args):
    env = {key: value for key, value in os.environ.items() if key not in ("CFBD_API", "CFBD_API_KEY", "CFBD_PRED_API")}
    env.update({"CLOUDSDK_CORE_LOG_HTTP": "false", "CLOUDSDK_CORE_SHOULD_PROMPT_TO_ENABLE_API": "false",
                "GH_HOST": "github.com"})
    result = subprocess.run(args, check=True, capture_output=True, text=True, timeout=120, env=env)
    return result.stdout.strip()


def cloud(*args):
    return json.loads(command("gcloud", "--quiet", f"--project={PROJECT}", *args, "--format=json") or "null")


def apply_file(args, flag, payload):
    with TemporaryDirectory() as directory:
        path = Path(directory) / "policy.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        cloud(*args, f"{flag}={path}")


def channel_name(value):
    match = re.fullmatch(rf"(?:projects/{PROJECT}/notificationChannels/)?([A-Za-z0-9_-]+)", value)
    if not match:
        raise argparse.ArgumentTypeError(f"Use a notification channel ID or resource name in {PROJECT}")
    return f"projects/{PROJECT}/notificationChannels/{match[1]}"


def alerts(channel, dry_run):
    current = {}
    for policy in cloud("monitoring", "policies", "list"):
        name = policy["displayName"]
        if name in ALERT_FILTERS:
            if name in current:
                raise OpsError(f"Multiple Monitoring policies named {name}")
            current[name] = policy
    for name, selector in ALERT_FILTERS.items():
        existing = current.get(name)
        condition = {"displayName": name, "conditionThreshold": {
            "filter": f'{selector} AND resource.labels.location = "{REGION}"',
            "comparison": "COMPARISON_GT", "thresholdValue": 0, "duration": "0s",
            "aggregations": [{"alignmentPeriod": "60s", "perSeriesAligner": "ALIGN_SUM"}],
        }}
        policy = {"displayName": name, "combiner": "OR", "enabled": True,
                  "notificationChannels": [channel], "conditions": [condition]}
        if existing:
            conditions = existing.get("conditions", [])
            if len(conditions) == 1:
                if "name" in conditions[0]:
                    condition["name"] = conditions[0]["name"]
                if "conditionThreshold" in conditions[0]:
                    conditions[0]["conditionThreshold"].setdefault("thresholdValue", 0)
            if all(existing.get(key) == value for key, value in policy.items()):
                print(f"Monitoring policy is current: {name}")
                continue
            policy["name"] = existing["name"]
        action = ("update", existing["name"]) if existing else ("create",)
        if dry_run:
            print(f"Would {action[0]} Monitoring policy: {name}")
        else:
            apply_file(("monitoring", "policies", *action), "--policy-from-file", policy)
            print(f"Applied Monitoring policy: {name}")


def positive_days(value):
    days = int(value)
    if days < 1:
        raise argparse.ArgumentTypeError("Retention must be at least one day")
    return days


def bucket_lifecycle(days, dry_run):
    bucket = cloud("storage", "buckets", "describe", BUCKET, "--raw")
    if bucket.get("versioning", {}).get("enabled") is not True:
        print(f"Object versioning is disabled on {BUCKET}")
        return
    existing = bucket.get("lifecycle", {}).get("rule", [])
    condition = {"isLive": False, "daysSinceNoncurrentTime": days}
    expiration = {"action": {"type": "Delete"}, "condition": condition}
    managed = [rule for rule in existing if rule.get("action") == expiration["action"]
               and rule.get("condition", {}).keys() == condition.keys()
               and rule["condition"]["isLive"] is False]
    if managed == [expiration]:
        print(f"Noncurrent objects on {BUCKET} already expire after {days} days")
        return
    rules = [rule for rule in existing if rule not in managed] + [expiration]
    if dry_run:
        print(f"Would expire noncurrent objects on {BUCKET} after {days} days")
    else:
        apply_file(("storage", "buckets", "update", BUCKET), "--lifecycle-file", {"rule": rules})
        print(f"Set noncurrent object expiration on {BUCKET} to {days} days")


def cleanup_legacy_secret(dry_run):
    source = command("gh", "api", f"repos/{REPO}/actions/variables/SPORTSRANK_TIMER_SOURCE", "--jq", ".value")
    if source != "cloud-run":
        raise OpsError("SPORTSRANK_TIMER_SOURCE must be cloud-run before retiring the relay credential")
    jobs = cloud("scheduler", "jobs", "list", f"--location={REGION}")
    for job in jobs:
        path = unquote(urlsplit(job.get("httpTarget", {}).get("uri", "")).path)
        if job.get("state") == "ENABLED" and re.search(r"/workflows/sportsrank-timer-dispatch(?:/|$)", path):
            raise OpsError(f"Enabled Scheduler job still targets the legacy workflow: {job['name']}")
    try:
        cloud("secrets", "describe", LEGACY_SECRET)
    except subprocess.CalledProcessError as error:
        if not re.search(r"\bNOT_FOUND\b", error.stderr or ""):
            raise
        print(f"Legacy secret is already absent: {LEGACY_SECRET}")
        return
    if dry_run:
        print(f"Would delete legacy secret: {LEGACY_SECRET}")
    else:
        cloud("secrets", "delete", LEGACY_SECRET)
        print(f"Deleted legacy secret: {LEGACY_SECRET}")


def artifact_policy(dry_run):
    scope = ("sportsrank", f"--location={REGION}")
    repo = cloud("artifacts", "repositories", "describe", *scope) or {}
    dry_run_enabled = bool(repo.get("cleanupPolicyDryRun"))
    existing = {policy["name"]: policy for policy in
                cloud("artifacts", "repositories", "list-cleanup-policies", *scope)}
    desired = existing | {policy["name"]: policy for policy in CLEANUP_POLICIES}
    if existing == desired and not dry_run_enabled:
        print("Artifact Registry cleanup policies are current")
        return
    if dry_run:
        print(f"Would apply Artifact Registry cleanup policies: {json.dumps(CLEANUP_POLICIES)}")
    else:
        apply_file(("artifacts", "repositories", "set-cleanup-policies", *scope, "--no-dry-run"),
                   "--policy", list(desired.values()))
        print("Applied Artifact Registry cleanup policies")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(required=True)
    alert = sub.add_parser("alerts", help="Notify on native workflow or job failure")
    alert.add_argument("--channel", required=True, type=channel_name)
    alert.set_defaults(handler=alerts)
    bucket = sub.add_parser("bucket-lifecycle", help="Expire noncurrent versions on the private bucket")
    bucket.add_argument("--days", type=positive_days, default=30)
    bucket.set_defaults(handler=bucket_lifecycle)
    cleanup = sub.add_parser("cleanup-legacy-secret", help="Delete the retired timer relay credential")
    cleanup.set_defaults(handler=cleanup_legacy_secret)
    registry = sub.add_parser("artifact-policy", help="Retain recent and production-tagged images")
    registry.set_defaults(handler=artifact_policy)
    for operation in (alert, bucket, cleanup, registry):
        operation.add_argument("--dry-run", action="store_true", help="Inspect and report without applying changes")
    args = vars(parser.parse_args(argv))
    handler = args.pop("handler")
    try:
        handler(**args)
    except (OpsError, OSError, subprocess.SubprocessError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
