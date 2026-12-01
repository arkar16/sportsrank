"""Reconcile only SportsRank's three Scheduler jobs. Invoked by setup.sh."""
import argparse
import base64
import csv
import json
from pathlib import Path
import subprocess
import sys
import uuid

HERE = Path(__file__).resolve().parent
PROJECT = "sportsrank-837af"
LOCATION = "us-central1"
DESCRIPTION = "SportsRank hosted archive timer (ops/scheduler)"
WORKFLOW = f"projects/{PROJECT}/locations/{LOCATION}/workflows/sportsrank-timer-dispatch"
URL = f"https://workflowexecutions.googleapis.com/v1/{WORKFLOW}/executions"
ACCOUNT = f"sportsrank-timer-invoke@{PROJECT}.iam.gserviceaccount.com"


def gcloud(*arguments, output="none"):
    result = subprocess.run(["gcloud", "scheduler", "jobs", *arguments, "--quiet",
                             "--project", PROJECT, "--location", LOCATION, "--format", output],
                            check=True, stdout=subprocess.PIPE, text=True)
    return json.loads(result.stdout) if output.startswith("json") else None


def schedules():
    with (HERE / "jobs.tsv").open() as stream:
        return list(csv.reader(stream, delimiter="\t"))


def existing_jobs():
    resources = gcloud("list", output="json(name,description,state)")
    jobs = {resource["name"].split("/")[-1]: resource for resource in resources}
    for name, *_ in schedules():
        if name in jobs and jobs[name].get("description") != DESCRIPTION:
            raise SystemExit(f"{name} exists with a different owner description. Inspect it before continuing.")
    return jobs


def target_body(sport, probe=""):
    argument = {"sport": sport}
    if probe:
        argument["probe"] = probe
    return json.dumps({"argument": json.dumps(argument), "callLogLevel": "LOG_NONE",
                       "executionHistoryLevel": "EXECUTION_HISTORY_BASIC"})


def configure(name, sport, schedule, zone, existing, probe=""):
    mode = "update" if existing else "create"
    headers_flag = "--update-headers" if existing else "--headers"
    gcloud(mode, "http", name, "--description", DESCRIPTION, "--schedule", schedule,
           "--time-zone", zone, "--uri", URL, "--http-method", "POST", headers_flag,
           "Content-Type=application/json", "--message-body", target_body(sport, probe),
           "--oauth-service-account-email", ACCOUNT, "--oauth-token-scope", "https://www.googleapis.com/auth/cloud-platform",
           "--max-retry-attempts", "0",
           "--max-retry-duration", "0s")
    if existing and existing["state"] == "PAUSED":
        gcloud("resume", name)


def verify(name, sport, schedule, zone, probe=""):
    job = gcloud("describe", name, output="json(state,schedule,timeZone,httpTarget,retryConfig)")
    target = job.get("httpTarget", {})
    body = json.loads(base64.b64decode(target.get("body", "")) or "null")
    headers = {key.lower(): value for key, value in target.get("headers", {}).items()}
    valid = (job["state"] == "ENABLED" and job["schedule"] == schedule and job["timeZone"] == zone and
             target.get("uri") == URL and target.get("httpMethod") == "POST" and
             headers.get("content-type") == "application/json" and
             target.get("oauthToken", {}).get("serviceAccountEmail") == ACCOUNT and
             body == json.loads(target_body(sport, probe)) and not job.get("retryConfig", {}).get("retryCount", 0))
    if not valid:
        raise SystemExit(f"{name} does not match the expected enabled timer. Inspect the job before cutover.")
    print(f"{name}  {schedule}  {zone}  {'dry run' if probe else 'live'}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["probe", "arm", "status", "list", "pause"])
    mode = parser.parse_args().operation
    jobs = existing_jobs()
    for name, sport, schedule, zone in schedules():
        existing = jobs.get(name)
        if mode == "list":
            print(f"{name}  {existing['state'] if existing else 'absent'}")
            continue
        if mode == "pause":
            if existing and existing["state"] != "PAUSED":
                gcloud("pause", name)
            continue
        if mode == "status":
            verify(name, sport, schedule, zone)
            continue
        probe = uuid.uuid4().hex if mode == "probe" else ""
        configure(name, sport, schedule, zone, existing, probe)
        verify(name, sport, schedule, zone, probe)
        if probe:
            gcloud("run", name)
            subprocess.run([sys.executable, str(HERE.parents[1] / "scripts/check_hosted_timers.py"),
                            "--probe", sport, probe], check=True)


if __name__ == "__main__":
    main()
