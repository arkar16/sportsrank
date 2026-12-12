"""Operator CLI for the SportsRank research job. Run with uv run --locked python -m."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from google.auth.transport.requests import AuthorizedSession
from google.oauth2.credentials import Credentials

from scripts.hosted_state import GcsStore
from scripts.research_worker import BUCKET, ROOT, SLOTS, validate

PROJECT = "sportsrank-837af"
ACCOUNT = "arya.b.karnik@gmail.com"
REGION = "us-central1"
JOB = "sportsrank-research"
IDENTITY = f"{JOB}@{PROJECT}.iam.gserviceaccount.com"
IMAGE = (f"{REGION}-docker.pkg.dev/{PROJECT}/sportsrank/archive-worker-preview"
         "@sha256:2f2186be550c97e6de035dbd5e6b40f7503e4900f9ec9a9d5790bf251b39feb0")


def cloud(*args):
    return subprocess.check_output(["gcloud", "--quiet", f"--account={ACCOUNT}",
                                    f"--project={PROJECT}", *args], text=True).strip()


def job_config(revision, source):
    # Inject just the tracked entry point into a pinned, already built Python runtime.
    container = dict(image=IMAGE, command=["/opt/worker-venv/bin/python"], args=["-c", source],
                     env=[dict(name="RESEARCH_REVISION", value=revision)],
                     resources=dict(limits=dict(cpu="1", memory="2Gi")))
    task = dict(serviceAccountName=IDENTITY, maxRetries=0, timeoutSeconds="900", containers=[container])
    return dict(apiVersion="run.googleapis.com/v1", kind="Job",
                metadata=dict(name=JOB, labels={"cloud.googleapis.com/location": REGION,
                                                "managed_by": JOB, "source_revision": revision}),
                spec=dict(template=dict(spec=dict(taskCount=1, parallelism=1, template=dict(spec=task)))))


def verify_job(job):
    labels = job["metadata"]["labels"]
    revision = labels["source_revision"]
    source = Path(__file__).with_name("research_worker.py").read_text()
    expected = job_config(revision, source)
    if labels.get("managed_by") != JOB or job["spec"]["template"]["spec"] != expected["spec"]["template"]["spec"]:
        raise ValueError("Job drift detected. Check worker, identity and execution limits before submitting.")


def install():
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    source = subprocess.check_output(["git", "show", f"{revision}:scripts/research_worker.py"], text=True)
    jobs = cloud("run", "jobs", "list", f"--region={REGION}", "--format=value(metadata.name)")
    if JOB in jobs.splitlines():
        owner = cloud("run", "jobs", "describe", JOB, f"--region={REGION}",
                      "--format=value(metadata.labels.managed_by)")
        if owner != JOB:
            raise ValueError("Unexpected research job")
    label = "SportsRank isolated research"
    existing = cloud("iam", "service-accounts", "list", f"--filter=email={IDENTITY}",
                     "--format=value(displayName)")
    if not existing:
        cloud("iam", "service-accounts", "create", JOB, f"--display-name={label}")
    elif existing != label:
        raise ValueError("Unexpected research identity")
    objects = f'projects/_/buckets/{BUCKET[5:]}/objects/'
    for role, condition in [
        ("objectViewer", f'resource.name.startsWith("{objects}archives/") || '
                         f'resource.name.startsWith("{objects}{ROOT}/") && resource.name.endsWith("/ledger.json")'),
        ("objectCreator", f'resource.name.startsWith("{objects}{ROOT}/") && '
                          f'(resource.name.endsWith("/claim") || resource.name.endsWith("/result.json"))'),
    ]:
        cloud("storage", "buckets", "add-iam-policy-binding", BUCKET, f"--member=serviceAccount:{IDENTITY}",
              f"--role=roles/storage.{role}", f"--condition=title={JOB}-{role},expression={condition}",
              "--format=none")
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "job.yaml"
        path.write_text(json.dumps(job_config(revision, source)))
        cloud("run", "jobs", "replace", str(path), f"--region={REGION}")


def reserve(store, month, sport, year):
    validate(sport, year)
    key = f"{ROOT}/{month}/ledger.json"
    previous = store.read(key)
    if not previous.generation:
        raise ValueError("Verify promotional balance and enable this UTC month first")
    ledger = json.loads(previous.body)
    if not isinstance(ledger, list) or len(ledger) >= SLOTS:
        raise ValueError("Invalid or exhausted monthly research allowance")
    ledger.append(dict(sport=sport, year=year))
    # A race, timeout or ambiguous submit never authorizes an automatic retry.
    store.write(key, json.dumps(ledger).encode(), previous.generation)
    return len(ledger)


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("install", "status"):
        commands.add_parser(action)
    commands.add_parser("enable-month").add_argument("--confirmed-credit-month", required=True)
    run = commands.add_parser("run")
    run.add_argument("sport", choices=["cfb", "cbb"])
    run.add_argument("year", type=int)
    get = commands.add_parser("result")
    get.add_argument("month")
    get.add_argument("slot", type=int)
    args = parser.parse_args()
    if args.action == "install":
        return install()
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    store = GcsStore(BUCKET, AuthorizedSession(Credentials(cloud("auth", "print-access-token"))))
    key = f"{ROOT}/{month}/ledger.json"
    if args.action == "enable-month":
        if args.confirmed_credit_month != month:
            parser.error("Confirm the current UTC month")
        store.write(key, b"[]", 0)
    elif args.action == "status":
        obj = store.read(key)
        if not obj.generation:
            return print(month, "disabled")
        count = len(json.loads(obj.body))
        print(f"{month}: {count}/{SLOTS} slots, USD {count / 10:.2f} reserved of 10.00")
    elif args.action == "run":
        verify_job(json.loads(cloud("run", "jobs", "describe", JOB, f"--region={REGION}", "--format=json")))
        slot = reserve(store, month, args.sport, args.year)
        print(f"Reserved {month} slot {slot}", flush=True)
        cloud("run", "jobs", "execute", JOB, f"--region={REGION}", "--wait",
              f"--update-env-vars=MONTH={month},SLOT={slot}")
    else:
        month, slot = args.month, args.slot
    if args.action in ("run", "result"):
        result = store.read(f"{ROOT}/{month}/runs/{slot}/result.json").body
        if result is None:
            raise SystemExit("No completed result for this slot")
        print(json.dumps(json.loads(result), indent=2))


if __name__ == "__main__":
    main()
