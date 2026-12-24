"""Operator-only native job provisioning; explicit, reversible clock cutover.

No secret payload access and no worker executions during stage. All subprocesses
use argument arrays, fixed project/region and inherited operator authentication.
Backups are local 0600 JSON, never worker secrets. Do not run concurrently with
another operator. A failed or interrupted cutover can be recovered with rollback.
"""
from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PROJECT = "sportsrank-837af"
REGION = "us-central1"
REPO = "arkar16/sportsrank"
BUCKET = "gs://sportsrank-private-inputs"
OWNER = "sportsrank-native"
WORKFLOW = "sportsrank-native-dispatch"
LEGACY_WORKFLOW = "sportsrank-timer-dispatch"
INVOKER = "sportsrank-native-invoke"
BUILDER = "sportsrank-web-builder"
JOBS = ("sportsrank-archive-update", "sportsrank-archive-publish")
SECRETS = ("sportsrank-cfbd-api", "sportsrank-cfbd-pred-api")
SECRET_ENV = dict(zip(("CFBD_API", "CFBD_PRED_API"), SECRETS))
IMAGE = f"{REGION}-docker.pkg.dev/{PROJECT}/sportsrank/archive-worker"
PREVIEW_IMAGE = f"{REGION}-docker.pkg.dev/{PROJECT}/sportsrank/archive-worker-preview"
WEB_BASE_IMAGE = f"{REGION}-docker.pkg.dev/{PROJECT}/sportsrank/web-base"
DESCRIPTION = "SportsRank hosted archive timer (ops/scheduler)"
CONTROL = "state/native/control.json"
LOCK = "state/native/lock.json"
WORKFLOWS = ("hosted-live-updates.yml", "firebase-hosting-publish.yml")
ACTIVE_GH = {"queued", "in_progress", "waiting", "pending", "requested"}


class SetupError(RuntimeError):
    pass


def require(ok, message):
    if not ok:
        raise SetupError(message)


def command(*args, output="text"):
    env = {key: value for key, value in os.environ.items() if key not in ("CFBD_API", "CFBD_API_KEY", "CFBD_PRED_API")}
    env.update({"CLOUDSDK_CORE_LOG_HTTP": "false", "CLOUDSDK_CORE_SHOULD_PROMPT_TO_ENABLE_API": "false",
                "GH_HOST": "github.com"})
    result = subprocess.run(list(map(str, args)), check=True, capture_output=True, text=True, env=env,
                            timeout=1800 if "builds" in args and "submit" in args else 120)
    return json.loads(result.stdout or "null") if output == "json" else result.stdout.strip()


def cloud(*args, output="json"):
    return command("gcloud", "--quiet", f"--project={PROJECT}", *args,
                   f"--format={output}", output="json" if output.startswith("json") else "text")


def gh(*args, output="json"):
    return command("gh", *args, output=output)


def api(path):
    return gh("api", f"repos/{REPO}/{path}")


def account(name):
    return f"{name}@{PROJECT}.iam.gserviceaccount.com"


def resource(workflow=WORKFLOW):
    return f"projects/{PROJECT}/locations/{REGION}/workflows/{workflow}"


def scheduler_url(workflow=WORKFLOW):
    return f"https://workflowexecutions.googleapis.com/v1/{resource(workflow)}/executions"


def schedules():
    with (HERE.parent / "scheduler/jobs.tsv").open() as stream:
        rows = list(csv.reader(stream, delimiter="\t"))
    require([row[0] for row in rows] == ["sportsrank-cbb-daily", "sportsrank-cfb-sunday",
                                       "sportsrank-cfb-weekdays"], "Unexpected schedule IDs")
    return rows


def not_found(error):
    message = error.stderr or ""
    if re.search(r"PERMISSION_DENIED|forbidden|permission denied", message, re.IGNORECASE):
        return False
    return bool(re.search(r"\b(?:NOT_FOUND|404)\b|Cannot find job \[[a-z0-9-]+\]\.\s*$", message))


def optional(*args):
    try:
        return cloud(*args)
    except subprocess.CalledProcessError as error:
        if not_found(error):
            return None
        raise


def read_object(name):
    meta = optional("storage", "objects", "describe", f"{BUCKET}/{name}")
    if meta is None:
        return {"generation": "0", "value": None}
    generation = str(meta["generation"])
    value = json.loads(cloud("storage", "cat", f"{BUCKET}/{name}#{generation}", output="text"))
    return {"generation": generation, "value": value}


def write_control(value, generation):
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "control.json"
        path.write_text(json.dumps(value))
        cloud("storage", "cp", str(path), f"{BUCKET}/{CONTROL}",
              f"--if-generation-match={generation}", output="none")
    written = read_object(CONTROL)
    require(written["value"] == value, "Control changed concurrently; keep all clocks paused")
    return written


def restore_control(saved, current):
    if saved["value"] is None:
        if current["value"] is not None:
            cloud("storage", "rm", f"{BUCKET}/{CONTROL}",
                  f"--if-generation-match={current['generation']}", output="none")
    elif saved["value"] != current["value"]:
        write_control(saved["value"], current["generation"])


def project_guard():
    project = cloud("projects", "describe", PROJECT)
    require(project.get("projectId") == PROJECT, "Wrong Google project")
    bucket = cloud("storage", "buckets", "describe", BUCKET, "--raw")
    require(str(bucket.get("projectNumber", "")) == str(project["projectNumber"]),
            "Private bucket belongs to another project")
    uniform = bucket.get("iamConfiguration", {}).get("uniformBucketLevelAccess", {})
    require(uniform.get("enabled") is True, "Private bucket must use uniform IAM")
    policy = cloud("storage", "buckets", "get-iam-policy", BUCKET)
    require(not any(member in {"allUsers", "allAuthenticatedUsers"}
                    for binding in policy.get("bindings", []) for member in binding["members"]),
            "Private inputs bucket has public IAM")
    return project


def scheduler_enabled():
    enabled = cloud("services", "list", "--enabled", output="json(config.name)")
    return any(service["config"]["name"] == "cloudscheduler.googleapis.com" for service in enabled)


def scheduler(*args):
    return cloud("scheduler", "jobs", *args, f"--location={REGION}")


def get_schedules():
    require(scheduler_enabled(), "Cloud Scheduler API disabled; no timers inspected or activated")
    jobs = {j["name"].split("/")[-1]: j for j in scheduler("list")}
    result = {}
    for name, sport, schedule, zone in schedules():
        if name not in jobs:
            result[name] = None
            continue
        job = scheduler("describe", name)
        target = job.get("httpTarget", {})
        require(job.get("description") == DESCRIPTION, f"Unexpected owner of timer {name}")
        require(job.get("schedule") == schedule and job.get("timeZone") == zone,
                f"Unexpected schedule of timer {name}")
        require(target.get("uri") in {scheduler_url(), scheduler_url(LEGACY_WORKFLOW)},
                f"Unexpected target of timer {name}")
        expected_account = account(INVOKER if target["uri"] == scheduler_url() else "sportsrank-timer-invoke")
        require(target.get("httpMethod") == "POST" and
                target.get("oauthToken", {}).get("serviceAccountEmail") == expected_account,
                f"Unexpected authentication of timer {name}")
        require(job.get("state") in {"ENABLED", "PAUSED"}, f"Timer {name} is not stable")
        result[name] = job
    return result


def timer_source():
    variables = gh("api", "--paginate", f"repos/{REPO}/actions/variables?per_page=100",
                   "--jq", '.variables[] | select(.name == "SPORTSRANK_TIMER_SOURCE")', output="text")
    return json.loads(variables)["value"] if variables else None


def set_source(value):
    if value is None:
        # Deleting only when it exists preserves the distinction between absent and github.
        if timer_source() is not None:
            gh("variable", "delete", "SPORTSRANK_TIMER_SOURCE", "--repo", REPO, output="text")
    else:
        gh("variable", "set", "SPORTSRANK_TIMER_SOURCE", "--repo", REPO, "--body", value, output="text")
    require(timer_source() == value, "GitHub timer ownership verification failed")


def merged_revision(revision):
    require(re.fullmatch(r"[0-9a-f]{40}", revision), "Require the full reviewed Git SHA")
    require(api("git/ref/heads/main")["object"]["sha"] == revision,
            "Reviewed revision must be the current merged main")
    for name in WORKFLOWS:
        source = api(f"contents/.github/workflows/{name}?ref={revision}")
        raw = base64.b64decode(source["content"]).decode()
        require("vars.SPORTSRANK_TIMER_SOURCE != 'cloud-run'" in raw,
                f"Missing merged native ownership guard in {name}")


def require_secrets():
    for name in SECRETS:
        secret = cloud("secrets", "describe", name)
        require(secret.get("labels", {}).get("managed_by") == OWNER,
                f"Unexpected owner of secret {name}")
        version = optional("secrets", "versions", "describe", "latest", f"--secret={name}")
        require(version is not None and version.get("state") == "ENABLED",
                f"Populate enabled latest version of {name} before cutover (payload is never read)")


def pinned_web_base(image):
    return isinstance(image, str) and re.fullmatch(re.escape(WEB_BASE_IMAGE) + r"@sha256:[0-9a-f]{64}", image)


def owned_job(name, revision=None, *, web_base_image=None):
    job = cloud("run", "jobs", "describe", name, f"--region={REGION}")
    labels = job.get("metadata", {}).get("labels", {})
    require(labels.get("managed_by") == OWNER, f"Unexpected owner of job {name}")
    if revision:
        require(labels.get("source_revision") == revision, f"Wrong source revision in {name}")
    spec = job["spec"]["template"]["spec"]
    task = spec["template"]["spec"]
    containers = task["containers"]
    require(spec.get("taskCount", 1) == 1 and spec.get("parallelism", 1) == 1 and
            task.get("serviceAccountName") == account(name) and task.get("maxRetries") == 0 and
            str(task.get("timeoutSeconds")) == "3600", f"Unexpected execution settings in {name}")
    require(len(containers) == 1 and re.fullmatch(re.escape(IMAGE) + r"@sha256:[0-9a-f]{64}",
                                               containers[0]["image"]), f"Unpinned image in {name}")
    container = containers[0]
    require(not container.get("command") and container.get("args") == ["inactive"],
            f"Unexpected entrypoint override in {name}")
    require(container.get("resources", {}).get("limits") == job_limits(name),
            f"Unexpected resource limits in {name}")
    require(task.get("volumes") == [{"name": "workspace", "emptyDir": {"medium": "Disk", "sizeLimit": "10Gi"}}]
            and container.get("volumeMounts") == [{"name": "workspace", "mountPath": "/work"}],
            f"Missing disk workspace in {name}")
    entries = container.get("env", [])
    env = {entry["name"]: entry for entry in entries}
    require(len(env) == len(entries), f"Duplicate environment names in {name}")
    if name == JOBS[0]:
        require(env.get("SPORTSRANK_VERIFY_MODE", {}).get("value") == "data" and
                env.get("SPORTSRANK_PARALLEL_VERIFY", {}).get("value") == "1" and
                env.get("SPORTSRANK_DAILY_BOWLS", {}).get("value") == "1",
                "Updater must enable parallel data verification and daily bowls")
        refs = {key for key, value in env.items() if "secretKeyRef" in value.get("valueFrom", {})}
        require(refs == set(SECRET_ENV), "Updater has unexpected secret references")
        require(all(env.get(key, {}).get("valueFrom", {}).get("secretKeyRef") ==
                    {"name": secret, "key": "latest"} for key, secret in SECRET_ENV.items()),
                "Updater must reference both provider secrets at latest")
    else:
        require(not any("secretKeyRef" in e.get("valueFrom", {}) for e in env.values()),
                "Publisher must have no secret references")
        require(all(env.get(key, {}).get("value", "") == "" for key in (*SECRET_ENV, "CFBD_API_KEY")),
                "Publisher must have no sports credentials")
        base = env.get("SPORTSRANK_WEB_BASE_IMAGE", {}).get("value")
        require(pinned_web_base(base) and (web_base_image is None or base == web_base_image),
                "Publisher must use the expected immutable web base image")
    return job


def github_pages(raw):
    """gh 2.45 prints paginated object responses as consecutive JSON documents."""
    decoder = json.JSONDecoder()
    raw = raw.strip()
    require(raw, "Missing GitHub workflow response")
    pos = 0
    while pos < len(raw):
        page, pos = decoder.raw_decode(raw, pos)
        yield page
        while pos < len(raw) and raw[pos].isspace():
            pos += 1


def idle(timeout):
    deadline = time.monotonic() + timeout
    while True:
        pending = []
        for name in WORKFLOWS:
            # Query active statuses and paginate: an old queued run can be older
            # than the latest hundred completed runs and must still block cutover.
            for status in sorted(ACTIVE_GH):
                path = f"repos/{REPO}/actions/workflows/{name}/runs?branch=main&status={status}&per_page=100"
                pages = github_pages(gh("api", "--paginate", path, output="text"))
                pending.extend(run["html_url"] for page in pages for run in page["workflow_runs"]
                               if run["status"] in ACTIVE_GH)
        for name in JOBS:
            runs = cloud("run", "jobs", "executions", "list", f"--job={name}", f"--region={REGION}")
            pending.extend(r["metadata"]["name"] for r in runs if not r.get("status", {}).get("completionTime"))
        workflows = cloud("workflows", "list", f"--location={REGION}")
        for workflow in workflows:
            name = workflow["name"].split("/")[-1]
            if name in {WORKFLOW, LEGACY_WORKFLOW}:
                runs = cloud("workflows", "executions", "list", name, f"--location={REGION}")
                pending.extend(r["name"] for r in runs if r["state"] in {"ACTIVE", "QUEUED"})
        if not pending:
            return
        require(time.monotonic() < deadline, "Writers/publishers still active; clocks remain paused: " + ", ".join(pending))
        print(f"Waiting for {len(pending)} active writer/publisher executions", flush=True)
        time.sleep(min(10, max(0, deadline - time.monotonic())))


def pause_all(jobs):
    for name, saved in jobs.items():
        if saved is None:
            continue
        current = scheduler("describe", name)
        if current["state"] != "PAUSED":
            scheduler("pause", name)


def configure_schedule(name, target, create=False):
    # Updates preserve PAUSED; newly created timers are gated by inactive control.
    args = ["create" if create else "update", "http", name, "--uri", target["uri"], "--http-method", "POST",
            "--headers" if create else "--update-headers", "Content-Type=application/json", "--message-body",
            base64.b64decode(target["body"]).decode(), "--oauth-service-account-email",
            target["oauthToken"]["serviceAccountEmail"], "--oauth-token-scope",
            target["oauthToken"].get("scope", "https://www.googleapis.com/auth/cloud-platform"),
            "--max-retry-attempts", "0", "--max-retry-duration", "0s"]
    if create:
        row = next(row for row in schedules() if row[0] == name)
        args.extend(["--description", DESCRIPTION, "--schedule", row[2], "--time-zone", row[3]])
    scheduler(*args)
    if create:
        # New jobs are initially ENABLED by the API. The coordinator control is
        # inactive throughout creation, so even an immediate tick cannot write.
        scheduler("pause", name)
    actual = scheduler("describe", name)
    actual_target = actual["httpTarget"]
    require(actual["state"] == "PAUSED" and actual_target["uri"] == target["uri"] and
            json.loads(base64.b64decode(actual_target["body"])) == json.loads(base64.b64decode(target["body"])) and
            actual_target.get("oauthToken", {}) == target.get("oauthToken", {}) and
            actual.get("retryConfig", {}).get("retryCount", 0) == 0 and
            actual.get("retryConfig", {}).get("maxRetryDuration", "0s") == "0s",
            f"Timer {name} failed paused target verification")


def native_target(sport):
    body = {"argument": json.dumps({"sport": sport}), "callLogLevel": "LOG_NONE",
            "executionHistoryLevel": "EXECUTION_HISTORY_BASIC"}
    return {"uri": scheduler_url(), "body": base64.b64encode(json.dumps(body).encode()).decode(),
            "oauthToken": {"serviceAccountEmail": account(INVOKER),
                           "scope": "https://www.googleapis.com/auth/cloud-platform"}}


def save_backup(path, backup):
    # Exclusive create: never overwrite the original rollback record on retry.
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as stream:
        json.dump(backup, stream, indent=2)


def validate_backup(backup):
    require(backup.get("project") == PROJECT and backup.get("owner") == OWNER and
            set(backup.get("jobs", {})) == {row[0] for row in schedules()}, "Wrong rollback record")
    require(backup.get("source") in {None, "", "github", "gcp", "cloud-run"}, "Unknown prior timer owner")
    for name, job in backup["jobs"].items():
        if job is None:
            continue
        target = job.get("httpTarget", {})
        require(job.get("description") == DESCRIPTION and
                target.get("uri") in {scheduler_url(), scheduler_url(LEGACY_WORKFLOW)},
                f"Unsafe rollback target for {name}")


def rollback(backup, timeout):
    validate_backup(backup)
    jobs = get_schedules()
    pause_all(jobs)
    # Never permit GH fallback until all native writers have finished. A ready or
    # failed lock is deliberately preserved; operator must recover publication.
    set_source("cloud-run")
    idle(timeout)
    held = read_object(LOCK)["value"]
    require(held is None, "Outstanding native lock preserved; recover it before restoring another clock")
    current = read_object(CONTROL)
    require(current["value"] in [backup["control"]["value"],
                                 {"owner": "cloud-run", "revision": backup["revision"]},
                                 {"owner": "inactive", "revision": backup["revision"]}],
            "Control has another owner/revision; clocks remain paused")
    restore_control(backup["control"], current)
    for name, job in backup["jobs"].items():
        if job is None:
            if jobs[name] is not None:
                require(jobs[name]["httpTarget"]["uri"] == scheduler_url(), "Refusing to delete foreign timer")
                scheduler("delete", name)
        else:
            require(jobs[name] is not None, f"Original timer {name} disappeared; concurrent change")
            configure_schedule(name, job["httpTarget"])
    set_source(backup["source"])
    # If GH owned the clock, leave Google paused even when a stale Google job
    # happened to be enabled before cutover. Absent variable means GH default.
    if backup["source"] in {"gcp", "cloud-run"}:
        for name, job in backup["jobs"].items():
            if job is not None and job["state"] == "ENABLED":
                scheduler("resume", name)
    print("Restored prior timer ownership; native lock was not deleted", flush=True)


def cutover(revision, path, timeout):
    project_guard()
    merged_revision(revision)
    require_secrets()
    images = [owned_job(name, revision)["spec"]["template"]["spec"]["template"]["spec"]["containers"][0]["image"]
              for name in JOBS]
    require(len(set(images)) == 1, "Updater/publisher images differ")
    flow = cloud("workflows", "describe", WORKFLOW, f"--location={REGION}")
    require(flow.get("labels", {}).get("managed_by") == OWNER and
            flow.get("labels", {}).get("source_revision") == revision and
            flow.get("serviceAccount") == f"projects/{PROJECT}/serviceAccounts/{account(WORKFLOW)}",
            "Unexpected native workflow owner/revision/identity")
    jobs = get_schedules()
    source = timer_source()
    require(source in {None, "", "github", "gcp", "cloud-run"}, "Unknown current timer owner")
    control = read_object(CONTROL)
    require(control["value"] is None or control["value"].get("owner") in {"cloud-run", "inactive"},
            "Unexpected native control owner")
    backup = {"owner": OWNER, "project": PROJECT, "revision": revision,
              "source": source, "control": control, "jobs": jobs}
    save_backup(path, backup)
    try:
        pause_all(jobs)
        set_source("cloud-run")
        idle(timeout)
        require(read_object(LOCK)["value"] is None, "Outstanding native lock; no takeover permitted")
        merged_revision(revision)
        # Keep new schedules harmless until every target is paused and verified.
        inactive = write_control({"owner": "inactive", "revision": revision}, control["generation"])
        for name, sport, *_ in schedules():
            configure_schedule(name, native_target(sport), create=jobs[name] is None)
        write_control({"owner": "cloud-run", "revision": revision}, inactive["generation"])
        # All three target changes must verify before any clock resumes.
        for name in jobs:
            scheduler("resume", name)
        actual = get_schedules()
        require(all(j["state"] == "ENABLED" and j["httpTarget"]["uri"] == scheduler_url()
                    for j in actual.values() if j is not None) and all(actual.values()), "Native timers did not all activate")
    except BaseException:
        try:
            rollback(backup, timeout)
        except Exception as error:
            # Fail closed if rollback cannot prove idle state. Do not delete locks
            # or enable old clocks to make a failed transition look successful.
            try:
                pause_all(jobs)
                set_source("cloud-run")
            finally:
                print(f"Rollback incomplete; all clocks gated. Reuse {path}: {error}", flush=True)
        raise
    print(f"Native clock active at {revision}; rollback record: {path}", flush=True)


def ensure_account(name):
    label = f"SportsRank native {name.removeprefix('sportsrank-')}"
    existing = optional("iam", "service-accounts", "describe", account(name))
    if existing is None:
        cloud("iam", "service-accounts", "create", name, f"--display-name={label}")
    else:
        require(existing.get("displayName") == label and not existing.get("disabled"),
                f"Unexpected owner or disabled identity {account(name)}")


def ensure_role(name, permissions):
    title = f"SportsRank native {name}"
    description = "Managed by ops/cloud-run-jobs/native.sh (sportsrank-native)"
    existing = optional("iam", "roles", "describe", name)
    if existing is None:
        cloud("iam", "roles", "create", name, f"--title={title}", f"--description={description}",
              f"--permissions={','.join(sorted(permissions))}", "--stage=GA")
    else:
        require(existing.get("title") == title and existing.get("description") == description and
                set(existing.get("includedPermissions", [])) == set(permissions) and not existing.get("deleted"),
                f"Unexpected owner or permissions of custom role {name}")
    return f"projects/{PROJECT}/roles/{name}"


def bind(arguments, principal, role, condition=None):
    flags = [f"--member=serviceAccount:{account(principal)}", f"--role={role}"]
    if condition:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "condition.json"
            path.write_text(json.dumps({"title": OWNER + "-" + principal + "-" +
                                        hashlib.sha256(condition.encode()).hexdigest()[:10], "expression": condition}))
            cloud(*arguments, *flags, f"--condition-from-file={path}")
    elif arguments[:2] == ("run", "jobs"):
        cloud(*arguments, *flags)
    else:
        cloud(*arguments, *flags, "--condition=None")


def object_condition(*prefixes, exact=(), exclude=()):
    objects = "projects/_/buckets/sportsrank-private-inputs/objects/"
    terms = [f'resource.name.startsWith("{objects}{p}")' for p in prefixes]
    terms.extend(f'resource.name == "{objects}{p}"' for p in exact)
    expression = "(" + " || ".join(terms) + ")"
    for name in exclude:
        expression += f' && resource.name != "{objects}{name}"'
    return expression


def job_limits(name):
    if name == JOBS[0]:
        return {"cpu": "2", "memory": "4Gi"}
    return {"cpu": "1", "memory": "2Gi"}


def job_document(name, revision, image, *, web_base_image=None):
    # JSON is a valid YAML document accepted by `gcloud run jobs replace`.
    if name == JOBS[0]:
        env = [{"name": key, "valueFrom": {"secretKeyRef": {"name": secret, "key": "latest"}}}
               for key, secret in SECRET_ENV.items()]
        env.extend([{"name": "SPORTSRANK_VERIFY_MODE", "value": "data"},
                    {"name": "SPORTSRANK_PARALLEL_VERIFY", "value": "1"},
                    {"name": "SPORTSRANK_DAILY_BOWLS", "value": "1"}])
    else:
        require(pinned_web_base(web_base_image), "Publisher requires an immutable web base image")
        env = [{"name": key, "value": ""} for key in SECRET_ENV]
        env.append({"name": "SPORTSRANK_WEB_BASE_IMAGE", "value": web_base_image})
    return {"apiVersion": "run.googleapis.com/v1", "kind": "Job", "metadata": {
        "name": name, "labels": {"cloud.googleapis.com/location": REGION,
                                  "managed_by": OWNER, "source_revision": revision}},
        "spec": {"template": {"spec": {"taskCount": 1, "parallelism": 1, "template": {"spec": {
            "serviceAccountName": account(name), "maxRetries": 0, "timeoutSeconds": "3600",
            "volumes": [{"name": "workspace", "emptyDir": {"medium": "Disk", "sizeLimit": "10Gi"}}],
            "containers": [{"image": image, "args": ["inactive"], "env": env,
                            "resources": {"limits": job_limits(name)},
                            "volumeMounts": [{"name": "workspace", "mountPath": "/work"}]}]
        }}}}}}


def build_image(revision, context, package, repository):
    command("bash", HERE / "stage.sh", package, context)
    result = cloud("builds", "submit", str(context), f"--region={REGION}",
                   f"--tag={repository}:prod-{revision}", "--suppress-logs")
    images = (result or {}).get("results", {}).get("images", [])
    digest = images[0].get("digest") if len(images) == 1 else None
    require(isinstance(digest, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", digest),
            f"Missing immutable image digest for {repository}")
    return f"{repository}@{digest}"


def stage(revision):
    require(re.fullmatch(r"[0-9a-f]{40}", revision), "Require the full reviewed Git SHA")
    head = command("git", "-C", ROOT, "rev-parse", "HEAD")
    require(head == revision, "Stage packages HEAD; checkout must match the reviewed revision")
    # Even the packaging program and workflow must be from reviewed source.
    for name in ("stage.sh", "native.sh", "native_setup.py", "native_dispatch.yaml", "entrypoint.sh",
                 "Dockerfile", "Dockerfile.preview", "Dockerfile.web-base"):
        reviewed = command("git", "-C", ROOT, "show", f"{revision}:ops/cloud-run-jobs/{name}")
        require(reviewed == (HERE / name).read_text().strip(), f"Unreviewed local {name}")
    dockerfile = command("git", "-C", ROOT, "show", f"{revision}:ops/cloud-run-jobs/Dockerfile")
    require(re.search(r"(?m)^USER sportsrank$", dockerfile) and "--uid 10001" in dockerfile,
            "Reviewed worker must run as unprivileged sportsrank UID 10001")
    project_guard()
    control = read_object(CONTROL)["value"]
    require(control is None or control.get("owner") == "inactive",
            "Disable native ownership and idle jobs before replacing production jobs")
    cloud("services", "enable", "run.googleapis.com", "cloudbuild.googleapis.com",
          "artifactregistry.googleapis.com", "iam.googleapis.com", "secretmanager.googleapis.com",
          "workflows.googleapis.com", "workflowexecutions.googleapis.com", "cloudscheduler.googleapis.com")
    # Scheduler API enablement is authorized; stage never creates/modifies/runs timers.
    for name in JOBS:
        if optional("run", "jobs", "describe", name, f"--region={REGION}") is not None:
            runs = cloud("run", "jobs", "executions", "list", f"--job={name}", f"--region={REGION}")
            require(all(run.get("status", {}).get("completionTime") for run in runs),
                    f"Native executions are not idle for {name}; do not replace running jobs")
    for name in (*JOBS, WORKFLOW, INVOKER, BUILDER):
        ensure_account(name)
    roles = {
        "sportsrankNativeRead": {"storage.objects.get"},
        "sportsrankNativeWrite": {"storage.objects.get", "storage.objects.create", "storage.objects.delete"},
        "sportsrankNativeDiscard": {"storage.objects.get", "storage.objects.delete"},
        "sportsrankNativeExecute": {"run.jobs.run", "run.jobs.runWithOverrides"},
        "sportsrankNativeExecutionRead": {"run.executions.get"},
        "sportsrankNativeOperationRead": {"run.operations.get"},
        "sportsrankNativeBuild": {"cloudbuild.builds.create", "cloudbuild.builds.get", "serviceusage.services.use"},
        "sportsrankNativeWebUpdate": {"run.services.get", "run.services.update"},
        "sportsrankNativeStart": {"workflows.executions.create"},
    }
    roles = {name: ensure_role(name, permissions) for name, permissions in roles.items()}
    # Fail rather than silently preserve accidentally broad project-level grants to
    # these dedicated identities. This does not edit other principals' settings.
    allowed_project_roles = {
        JOBS[0]: set(), JOBS[1]: {roles["sportsrankNativeBuild"], roles["sportsrankNativeOperationRead"]},
        WORKFLOW: {roles["sportsrankNativeOperationRead"]},
        INVOKER: {roles["sportsrankNativeStart"]}, BUILDER: {"roles/logging.logWriter"},
    }
    policy = cloud("projects", "get-iam-policy", PROJECT)
    for binding in policy.get("bindings", []):
        for name, allowed in allowed_project_roles.items():
            require(f"serviceAccount:{account(name)}" not in binding["members"] or binding["role"] in allowed,
                    f"Unexpected inherited project role {binding['role']} for {name}; inspect before staging")
    for name in SECRETS:
        existing = optional("secrets", "describe", name)
        if existing is None:
            cloud("secrets", "create", name, "--replication-policy=automatic", f"--labels=managed_by={OWNER}")
        else:
            require(existing.get("labels", {}).get("managed_by") == OWNER, f"Unexpected owner of secret {name}")
        bind(("secrets", "add-iam-policy-binding", name), JOBS[0], "roles/secretmanager.secretAccessor")
    identities = {f"serviceAccount:{account(name)}" for name in (*JOBS, WORKFLOW, INVOKER, BUILDER)}
    for secret in cloud("secrets", "list"):
        name = secret["name"].split("/")[-1]
        policy = cloud("secrets", "get-iam-policy", name)
        for binding in policy.get("bindings", []):
            native_members = identities.intersection(binding["members"])
            require(not native_members or (name in SECRETS and
                    binding["role"] == "roles/secretmanager.secretAccessor" and
                    native_members == {f"serviceAccount:{account(JOBS[0])}"}),
                    f"Unexpected secret IAM grant to native identity on {name}")
    grants = []
    # Split the updater's grant to keep each conditional expression below IAM's
    # size limits. The operator control and publisher build source are excluded.
    grants.append((JOBS[0], roles["sportsrankNativeWrite"],
         object_condition("archives/", "state/snapshots/", "state/timers/", "state/contest/", "state/quota/")))
    grants.append((JOBS[0], roles["sportsrankNativeWrite"],
         object_condition("state/archive-candidates/", "state/verified-web/", "state/native/cycles/",
                          exact=("state/cfbd_requests.sqlite3", "state/cbbd_requests.sqlite3", LOCK))))
    grants.append((JOBS[0], roles["sportsrankNativeRead"], object_condition(exact=(CONTROL,))))
    grants.append((JOBS[1], roles["sportsrankNativeRead"],
         object_condition("state/verified-web/", exact=("archives/release.json", CONTROL))))
    # Publisher may consume and remove old verified bytes, but cannot mint a
    # candidate receipt or upload a forged serving database.
    grants.append((JOBS[1], roles["sportsrankNativeDiscard"],
         object_condition("state/verified-web/objects/") +
         ' || (resource.name.startsWith("projects/_/buckets/sportsrank-private-inputs/objects/state/verified-web/candidate-")'
         ' && resource.name.endsWith(".json"))'))
    grants.append((JOBS[1], roles["sportsrankNativeWrite"],
         object_condition("state/native/cycles/", "state/native-web-builds/",
                          exact=(LOCK, "state/verified-web/published.json"))))
    # Preserve the deployed sport-reader condition when upgrading an active installation.
    grants.append((WORKFLOW, roles["sportsrankNativeRead"],
         object_condition("state/native/cycles/cbb/", "state/native/cycles/cfb/", exact=(LOCK,))))
    grants.append((WORKFLOW, roles["sportsrankNativeRead"], object_condition("state/native/cycles/bootstrap/")))
    grants.append((BUILDER, roles["sportsrankNativeRead"], object_condition("state/native-web-builds/")))
    allowed_bucket_grants = {(account(principal), role, condition) for principal, role, condition in grants}
    bucket_policy = cloud("storage", "buckets", "get-iam-policy", BUCKET)
    for binding in bucket_policy.get("bindings", []):
        for member in identities.intersection(binding["members"]):
            require((member.removeprefix("serviceAccount:"), binding["role"],
                     binding.get("condition", {}).get("expression")) in allowed_bucket_grants,
                    f"Unexpected bucket IAM grant for {member}; inspect before staging")
    for principal, role, condition in grants:
        bind(("storage", "buckets", "add-iam-policy-binding", BUCKET), principal, role, condition)
    repository = cloud("artifacts", "repositories", "describe", "sportsrank", f"--location={REGION}")
    require(repository.get("format") == "DOCKER", "Unexpected Artifact Registry repository")
    artifact_policy = ("artifacts", "repositories", "add-iam-policy-binding", "sportsrank", f"--location={REGION}")
    bind(artifact_policy, BUILDER, "roles/artifactregistry.writer")
    # Cloud Run validates the service updater's image download permission.
    bind(artifact_policy, JOBS[1], "roles/artifactregistry.reader")
    bind(("projects", "add-iam-policy-binding", PROJECT), BUILDER, "roles/logging.logWriter")
    for name in (WORKFLOW, JOBS[1]):
        bind(("projects", "add-iam-policy-binding", PROJECT), name, roles["sportsrankNativeOperationRead"])
    bind(("projects", "add-iam-policy-binding", PROJECT), JOBS[1], roles["sportsrankNativeBuild"])
    service = cloud("run", "services", "describe", "sportsrank-web", f"--region={REGION}")
    web_identity = service["spec"]["template"]["spec"]["serviceAccountName"]
    require(web_identity.endswith(f"@{PROJECT}.iam.gserviceaccount.com") or
            re.fullmatch(r"[0-9]+-compute@developer.gserviceaccount.com", web_identity), "Unexpected web runtime identity")
    bind(("run", "services", "add-iam-policy-binding", "sportsrank-web", f"--region={REGION}"),
         JOBS[1], roles["sportsrankNativeWebUpdate"])
    for identity in (account(BUILDER), web_identity):
        cloud("iam", "service-accounts", "add-iam-policy-binding", identity,
              f"--member=serviceAccount:{account(JOBS[1])}", "--role=roles/iam.serviceAccountUser", "--condition=None")
    with tempfile.TemporaryDirectory() as directory:
        directory = Path(directory)
        # Build both contexts from the reviewed git archive and install their returned digests.
        image = build_image(revision, directory / "worker", "package", IMAGE)
        web_base_image = build_image(revision, directory / "web-base", "package-web-base", WEB_BASE_IMAGE)
        for name in JOBS:
            existing = optional("run", "jobs", "describe", name, f"--region={REGION}")
            if existing:
                require(existing.get("metadata", {}).get("labels", {}).get("managed_by") == OWNER,
                        f"Unexpected owner of production job {name}")
            path = directory / f"{name}.json"
            path.write_text(json.dumps(job_document(name, revision, image, web_base_image=web_base_image)))
            cloud("run", "jobs", "replace", str(path), f"--region={REGION}")
            bind(("run", "jobs", "add-iam-policy-binding", name, f"--region={REGION}"),
                 WORKFLOW, roles["sportsrankNativeExecute"])
            for identity in JOBS:
                bind(("run", "jobs", "add-iam-policy-binding", name, f"--region={REGION}"),
                     identity, roles["sportsrankNativeExecutionRead"])
            owned_job(name, revision, web_base_image=web_base_image)
    existing = optional("workflows", "describe", WORKFLOW, f"--location={REGION}")
    if existing:
        require(existing.get("labels", {}).get("managed_by") == OWNER, "Unexpected owner of native workflow")
    cloud("workflows", "deploy", WORKFLOW, f"--location={REGION}", f"--source={HERE / 'native_dispatch.yaml'}",
          f"--service-account={account(WORKFLOW)}", f"--labels=managed_by={OWNER},source_revision={revision}",
          "--call-log-level=log-none", "--execution-history-level=execution-history-basic")
    # Workflows supports project IAM only, not resource.name conditions. This
    # dedicated identity can create executions, with no resource data permissions.
    bind(("projects", "add-iam-policy-binding", PROJECT), INVOKER, roles["sportsrankNativeStart"])
    print(f"Staged inactive native jobs at {revision}: {image}; web base {web_base_image}. No timers activated.",
          flush=True)


def status():
    print(json.dumps({"timer_source": timer_source(), "control": read_object(CONTROL),
                      "lock": read_object(LOCK)}, indent=2))
    if not scheduler_enabled():
        print("Cloud Scheduler API is disabled; no timer API calls made.")
        return
    print(json.dumps(get_schedules(), indent=2))


def probe(revision):
    # Parent stages this read-only job with stage.sh. This command does not run
    # production jobs, attach secrets, call providers or claim a sporting date.
    require(re.fullmatch(r"[0-9a-f]{40}", revision), "Require full reviewed revision")
    job = cloud("run", "jobs", "describe", "sportsrank-archive-preview", f"--region={REGION}")
    require(job["metadata"]["labels"].get("managed_by") == "sportsrank-archive-preview" and
            job["metadata"]["labels"].get("source_revision") == revision, "Unexpected preview job owner/revision")
    task = job["spec"]["template"]["spec"]["template"]["spec"]
    volumes = task.get("volumes", [])
    require(task["serviceAccountName"] == account("sportsrank-archive-preview") and len(task["containers"]) == 1,
            "Preview job is not read-only/no-secret")
    container = task["containers"][0]
    env = container.get("env", [])
    names = [entry.get("name") for entry in env]
    require(volumes == [{"name": "workspace", "emptyDir": {"medium": "Disk", "sizeLimit": "10Gi"}}] and
            container.get("volumeMounts", []) == [{"name": "workspace", "mountPath": "/work"}],
            "Preview job must use only an ephemeral disk workspace")
    require(len(names) == len(set(names)) and set(names) <= {"SPORTSRANK_PARALLEL_VERIFY", "SPORTSRANK_PARITY_WORKERS"} and
            all("valueFrom" not in entry and "secretKeyRef" not in entry.get("valueFrom", {}) for entry in env),
            "Preview job is not read-only/no-secret")
    require(re.fullmatch(re.escape(PREVIEW_IMAGE) + r"@sha256:[0-9a-f]{64}", container["image"]),
            "Preview image must be immutable")
    cloud("run", "jobs", "execute", "sportsrank-archive-preview", f"--region={REGION}", "--args=verify-release", "--wait")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    for mode in ("stage", "probe"):
        sub.add_parser(mode).add_argument("revision")
    p = sub.add_parser("cutover")
    p.add_argument("revision")
    p.add_argument("backup", type=Path)
    p.add_argument("--idle-timeout", type=int, default=600)
    p = sub.add_parser("rollback")
    p.add_argument("backup", type=Path)
    p.add_argument("--idle-timeout", type=int, default=600)
    sub.add_parser("status")
    args = parser.parse_args()
    if args.mode == "cutover":
        require(0 <= args.idle_timeout <= 3600, "Idle timeout must be between 0 and 3600 seconds")
        cutover(args.revision, args.backup, args.idle_timeout)
    elif args.mode == "rollback":
        require(0 <= args.idle_timeout <= 3600, "Idle timeout must be between 0 and 3600 seconds")
        project_guard()
        rollback(json.loads(args.backup.read_text()), args.idle_timeout)
    else:
        globals()[args.mode](*([args.revision] if hasattr(args, "revision") else []))


if __name__ == "__main__":
    try:
        main()
    except (SetupError, subprocess.CalledProcessError) as error:
        # gcloud errors only concern resource metadata. Never execute secret access.
        raise SystemExit(str(error)) from error
