"""Check Actions completion, including publication when the update produced a release."""
import argparse
from datetime import date, datetime, time, timedelta, timezone
import json
import os
import subprocess
import sys
import time as clock
from zoneinfo import ZoneInfo

EASTERN = ZoneInfo("America/New_York")
REPO = "repos/arkar16/sportsrank"
WORKFLOW = REPO + "/actions/workflows/hosted-live-updates.yml"


def pages(path, **parameters):
    command = ["gh", "api", "--method", "GET", "--paginate", "--jq", "@json", path, "-f", "per_page=100"]
    for key, value in parameters.items():
        command.extend(["-f", f"{key}={value}"])
    return [json.loads(line) for line in subprocess.check_output(command, text=True).splitlines()]


def completed_runs(title, since):
    attempts = []
    for page in pages(WORKFLOW + "/runs", event="workflow_dispatch", branch="main", created=">=" + since):
        for run in page["workflow_runs"]:
            if run["display_title"] != title:
                continue
            if run["conclusion"] != "success":
                attempts.append(f"{run['html_url']} ({run['conclusion'] or run['status']})")
                continue
            for jobs in pages(f"{REPO}/actions/runs/{run['id']}/jobs"):
                if any(step["name"] == "Confirm timer handled" and step["conclusion"] == "success"
                       for job in jobs["jobs"] for step in job.get("steps", [])):
                    return True, run["html_url"]
            attempts.append(f"{run['html_url']} (updater skipped this delivery)")
    return False, ", ".join(attempts) or "no matching run"


def due_sports(day):
    sports = []
    if day.month <= 4 or day.month >= 11:
        sports.append("cbb")
    if day.month == 1 or day.month >= 8:
        sports.append("cfb")
    return sports


def last_deadline(now):
    local = now.astimezone(EASTERN)
    return local.date() if local.hour >= 20 else local.date() - timedelta(days=1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe", nargs=2, metavar=("SPORT", "ID"), help="Wait for a specific setup dry run")
    args = parser.parse_args()
    now = datetime.now(timezone.utc)
    if args.probe:
        title = "Timer probe " + " ".join(args.probe)
        since = (now - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        start = clock.monotonic()
        while True:
            ok, evidence = completed_runs(title, since)
            if ok:
                print(f"{title} completed: {evidence}")
                return 0
            elapsed = clock.monotonic() - start
            if elapsed >= 1800 or (elapsed >= 300 and evidence == "no matching run") or any(
                    f"({state})" in evidence for state in
                    ("failure", "cancelled", "timed_out", "action_required", "updater skipped this delivery")):
                print(f"{title}: {evidence}", file=sys.stderr)
                return 1
            clock.sleep(15)

    day = last_deadline(now)
    first = os.environ.get("MONITOR_FROM")
    if first and day < date.fromisoformat(first):
        print(f"The first full day on Google timers is {first}.")
        return 0
    since = datetime.combine(day, time.min, EASTERN).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    passed = True
    for sport in due_sports(day):
        ok, evidence = completed_runs(f"Google timer {sport} {day}", since)
        print(f"{sport} for {day}: {evidence}")
        passed = passed and ok
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
