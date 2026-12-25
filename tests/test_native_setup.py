"""Offline operator-boundary proof: no cloud calls, provider calls or credentials.

The fake implements external gcloud/GH state, including initially enabled new
Scheduler jobs and GCS generation preconditions. The real CLI state machine is
used for cutover/rollback, including partial failure and absent prior resources.
"""
import base64
from contextlib import ExitStack
import copy
import gzip
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

PATH = Path(__file__).resolve().parents[1] / "ops/cloud-run-jobs/native_setup.py"
spec = importlib.util.spec_from_file_location("native_setup", PATH)
native = importlib.util.module_from_spec(spec)
spec.loader.exec_module(native)
SHA = "a" * 40
DIGEST = "sha256:" + "b" * 64
BASE_DIGEST = "sha256:" + "c" * 64
BASE_IMAGE = native.WEB_BASE_IMAGE + "@" + BASE_DIGEST


def missing():
    raise subprocess.CalledProcessError(1, ["gcloud"], stderr="NOT_FOUND: absent resource")


class Provider:
    def __init__(self, source="gcp", present=3):
        self.source = source
        self.objects = {}
        self.events = []
        self.enabled = True
        self.fail_timer = None
        self.fail_resume = None
        self.secret_disabled = None
        self.active = False
        self.queued_old_run = False
        self.calls = []
        self.bindings = []
        self.bucket_bindings = []
        self.accounts = {}
        self.roles = {}
        self.secrets = {}
        self.packages = []
        self.replaced_jobs = []
        self.web_base_digest = BASE_DIGEST
        self.unreviewed = None
        self.timers = {}
        for name, sport, schedule, zone in native.schedules()[:present]:
            body = {"argument": json.dumps({"sport": sport}), "callLogLevel": "LOG_NONE",
                    "executionHistoryLevel": "EXECUTION_HISTORY_BASIC"}
            self.timers[name] = {"name": name, "state": "ENABLED", "description": native.DESCRIPTION,
                "schedule": schedule, "timeZone": zone, "retryConfig": {"retryCount": 0},
                "httpTarget": {"uri": native.scheduler_url(native.LEGACY_WORKFLOW), "httpMethod": "POST",
                    "headers": {"Content-Type": "application/json"},
                    "body": base64.b64encode(json.dumps(body).encode()).decode(),
                    "oauthToken": {"serviceAccountEmail": native.account("sportsrank-timer-invoke"),
                                   "scope": "https://www.googleapis.com/auth/cloud-platform"}}}
        self.jobs = {name: native.job_document(name, SHA, native.IMAGE + "@" + DIGEST, web_base_image=BASE_IMAGE)
                     for name in native.JOBS}

    def put(self, key, value):
        generation = str(int(self.objects.get(key, ("0", None))[0]) + 1)
        self.objects[key] = generation, copy.deepcopy(value)

    def cloud(self, *args, output="json"):
        self.calls.append(args)
        group = args[:2]
        if "add-iam-policy-binding" in args:
            if args[:2] == ("run", "jobs") and any(a.startswith("--condition") for a in args):
                raise AssertionError("gcloud run jobs add-iam-policy-binding accepts only unconditional bindings")
            condition = next((a.split("=", 1)[1] for a in args if a.startswith("--condition-from-file=")), None)
            self.bindings.append((args, json.loads(Path(condition).read_text()) if condition else None))
            return {}
        if group == ("projects", "describe"):
            return {"projectId": "sportsrank-837af", "projectNumber": "123456"}
        if group == ("projects", "get-iam-policy"):
            return {"bindings": []}
        if group == ("services", "enable"):
            self.events.append("enable-services")
            return {}
        if group == ("services", "list"):
            return [{"config": {"name": "cloudscheduler.googleapis.com"}}] if self.enabled else []
        if args[:3] == ("storage", "buckets", "describe"):
            if "--raw" in args:
                return {"projectNumber": "123456", "iamConfiguration": {"uniformBucketLevelAccess": {"enabled": True}}}
            return {"uniform_bucket_level_access": True}
        if args[:3] == ("storage", "buckets", "get-iam-policy"):
            return {"bindings": self.bucket_bindings}
        if args[:3] == ("storage", "objects", "describe"):
            key = args[3].removeprefix(native.BUCKET + "/")
            if key not in self.objects:
                return missing()
            return {"generation": self.objects[key][0]}
        if group == ("storage", "cat"):
            key, generation = args[2].removeprefix(native.BUCKET + "/").rsplit("#", 1)
            assert self.objects[key][0] == generation
            return json.dumps(self.objects[key][1])
        if group in {("storage", "cp"), ("storage", "rm")}:
            url = args[3] if args[1] == "cp" else args[2]
            key = url.removeprefix(native.BUCKET + "/")
            expected = next(a.split("=", 1)[1] for a in args if a.startswith("--if-generation-match="))
            assert self.objects.get(key, ("0", None))[0] == expected, "412 generation mismatch"
            assert key == "state/native/control.json", "Only operator control may be changed"
            if args[1] == "rm":
                self.objects.pop(key)
                self.events.append("control-absent")
            else:
                value = json.loads(Path(args[2]).read_text())
                self.put(key, value)
                self.events.append("control-" + value["owner"])
            return {}
        if group == ("scheduler", "jobs"):
            operation = args[2]
            if operation == "list":
                return copy.deepcopy(list(self.timers.values()))
            name = args[3] if operation not in {"create", "update"} else args[4]
            if operation == "describe":
                return copy.deepcopy(self.timers[name])
            self.events.append(operation + " " + name)
            if operation in {"pause", "resume"}:
                if operation == "resume" and name == self.fail_resume:
                    self.fail_resume = None
                    raise native.SetupError("injected resume failure")
                if operation == "resume":
                    # Never enable clocks before all current targets verify, or
                    # before old ownership is restored during rollback.
                    if self.timers[name]["httpTarget"]["uri"] == native.scheduler_url():
                        assert self.objects[native.CONTROL][1] == {"owner": "cloud-run", "revision": SHA}
                self.timers[name]["state"] = "PAUSED" if operation == "pause" else "ENABLED"
                return {}
            if operation == "delete":
                del self.timers[name]
                return {}
            flags = dict(zip(args[5:-1:2], args[6:-1:2]))
            assert not ("--clear-headers" in args and "--update-headers" in args)
            assert flags["--max-retry-attempts"] == "0"
            assert flags["--max-retry-duration"] == "0s"
            if operation == "create":
                assert self.objects[native.CONTROL][1]["owner"] == "inactive"
                assert name not in self.timers
                self.timers[name] = {"name": name, "state": "ENABLED", "description": flags["--description"],
                                     "schedule": flags["--schedule"], "timeZone": flags["--time-zone"]}
            job = self.timers[name]
            job["httpTarget"] = {"uri": flags["--uri"], "httpMethod": "POST",
                "body": base64.b64encode(flags["--message-body"].encode()).decode(),
                "headers": {"Content-Type": "application/json"},
                "oauthToken": {"serviceAccountEmail": flags["--oauth-service-account-email"],
                               "scope": flags["--oauth-token-scope"]}}
            job["retryConfig"] = {"retryCount": 0, "maxRetryDuration": "0s"}
            if name == self.fail_timer:
                self.fail_timer = None
                raise native.SetupError("injected timer update failure")
            return {}
        if group == ("builds", "submit"):
            digest = self.web_base_digest if f"--tag={native.WEB_BASE_IMAGE}:prod-{SHA}" in args else DIGEST
            return {"results": {"images": [{"digest": digest}]}}
        if group == ("secrets", "list"):
            return [{"name": name} for name in ("sportsrank-cfbd-api", "sportsrank-cfbd-pred-api", "sportsrank-timer-github")]
        if group == ("secrets", "get-iam-policy"):
            return {"bindings": []}
        if group == ("secrets", "describe"):
            return {"labels": {"managed_by": "sportsrank-native"}}
        if args[:3] == ("secrets", "versions", "describe"):
            return {"state": "DISABLED" if f"--secret={self.secret_disabled}" in args else "ENABLED"}
        if group == ("run", "jobs"):
            if args[2] == "describe":
                return copy.deepcopy(self.jobs[args[3]])
            if args[2:4] == ("executions", "list"):
                return [{"metadata": {"name": "native-running"}, "status": {}}] if self.active else []
            if args[2] == "replace":
                job = json.loads(Path(args[3]).read_text())
                self.jobs[job["metadata"]["name"]] = job
                self.replaced_jobs.append(job["metadata"]["name"])
                self.events.append("replace-job")
                return job
        if group == ("run", "services"):
            return {"spec": {"template": {"spec": {"serviceAccountName": native.account("sportsrank-web")}}}}
        if group == ("workflows", "describe"):
            return {"name": native.resource(), "labels": {"managed_by": "sportsrank-native", "source_revision": SHA},
                    "serviceAccount": f"projects/{native.PROJECT}/serviceAccounts/{native.account(native.WORKFLOW)}"}
        if group == ("workflows", "list"):
            return [{"name": native.resource()}]
        if args[:3] == ("workflows", "executions", "list"):
            return []
        if group == ("workflows", "deploy"):
            return {}
        if args[:2] == ("iam", "service-accounts"):
            name = args[3]
            if args[2] == "describe":
                if name not in self.accounts:
                    return missing()
                return self.accounts[name]
            if args[2] == "create":
                label = next(a.split("=", 1)[1] for a in args if a.startswith("--display-name="))
                self.accounts[native.account(name)] = {"displayName": label}
                return {}
        if group == ("iam", "roles"):
            name = args[3]
            if args[2] == "describe":
                return self.roles[name] if name in self.roles else missing()
            flags = dict(a[2:].split("=", 1) for a in args[4:])
            self.roles[name] = {"title": flags["title"], "description": flags["description"],
                                "includedPermissions": flags["permissions"].split(",")}
            return {}
        if args[:3] == ("artifacts", "repositories", "describe"):
            return {"format": "DOCKER"}
        if args[:4] == ("artifacts", "docker", "images", "describe"):
            return {"image_summary": {"digest": DIGEST}}
        raise AssertionError(f"Unimplemented external command: {args}")

    def gh(self, *args, output="json"):
        if args[0] == "variable":
            self.source = None if args[1] == "delete" else args[-1]
            self.events.append("source " + str(self.source))
            return ""
        path = next(a for a in args if a.startswith("repos/"))
        if "/actions/variables?" in path:
            return json.dumps({"value": self.source}) if self.source is not None else ""
        if "/git/ref/heads/main" in path:
            return {"object": {"sha": SHA}}
        if "/contents/" in path:
            return {"content": base64.b64encode(b"if: vars.SPORTSRANK_TIMER_SOURCE != 'cloud-run'").decode()}
        if "/runs?" in path:
            pages = [{"workflow_runs": []}]
            if self.queued_old_run and "status=queued" in path:
                pages.append({"workflow_runs": [{"status": "queued", "html_url": "https://github.com/arkar16/sportsrank/actions/runs/old"}]})
            assert "--slurp" not in args and "--paginate" in args and output == "text"
            return "".join(map(json.dumps, pages))
        raise AssertionError(args)

    def command(self, *args, **kwargs):
        if args[0] == "git":
            if args[-2:] == ("rev-parse", "HEAD"):
                return SHA
            name = str(args[-1]).split("/")[-1]
            return "differs from checkout" if name == self.unreviewed else (native.HERE / name).read_text().strip()
        if args[0] == "bash":
            assert str(args[1]).endswith("/stage.sh") and args[2] in {"package", "package-web-base"}
            self.packages.append(args[2])
            Path(args[3]).mkdir()
            return ""
        raise AssertionError(args)


class NativeSetup(TestCase):
    def provider(self, source="gcp", present=3):
        provider = Provider(source, present)
        self.enterContext(mock.patch.object(native, "cloud", side_effect=provider.cloud))
        self.enterContext(mock.patch.object(native, "gh", side_effect=provider.gh))
        self.enterContext(mock.patch.object(native, "command", side_effect=provider.command))
        return provider

    def test_live_storage_metadata_keeps_project_and_uniform_iam_guards(self):
        project = {"projectId": native.PROJECT, "projectNumber": "42"}
        for owner, uniform, reason in [("43", True, "another project"), ("42", False, "uniform IAM")]:
            raw = {"projectNumber": owner, "iamConfiguration": {"uniformBucketLevelAccess": {"enabled": uniform}}}
            with self.subTest(owner=owner, uniform=uniform), mock.patch.object(native, "cloud", side_effect=[project, raw]) as get:
                with self.assertRaisesRegex(native.SetupError, reason):
                    native.project_guard()
                self.assertIn("--raw", get.call_args.args)

    def test_missing_cloud_run_job_is_optional_and_access_errors_still_fail(self):
        def cli_error(message):
            return subprocess.CalledProcessError(1, ["gcloud"], stderr=message)
        missing_job = cli_error("ERROR: (gcloud.run.jobs.describe) Cannot find job [sportsrank-archive-update].")
        denied = cli_error("PERMISSION_DENIED: get on job 404 is forbidden")
        with mock.patch.object(native, "cloud", side_effect=missing_job):
            self.assertIsNone(native.optional("run", "jobs", "describe", "sportsrank-archive-update"))
        with mock.patch.object(native, "cloud", side_effect=denied):
            with self.assertRaises(subprocess.CalledProcessError):
                native.optional("run", "jobs", "describe", "sportsrank-archive-update")

    def cli(self, *args):
        with mock.patch.object(sys, "argv", ["native_setup.py", *map(str, args)]), mock.patch("builtins.print"):
            native.main()

    def test_cutover_preserves_calendar_and_rolls_back_missing_timers_and_absent_gh_setting(self):
        provider = self.provider(source=None, present=1)
        original = copy.deepcopy(provider.timers)
        with TemporaryDirectory() as directory:
            backup = Path(directory) / "backup.json"
            self.cli("cutover", SHA, backup, "--idle-timeout", "0")
            self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
            self.assertIsNone(json.loads(backup.read_text())["source"])
            self.assertIsNone(json.loads(backup.read_text())["jobs"]["sportsrank-cfb-sunday"])
            self.assertEqual(len(provider.timers), 3)
            self.assertTrue(all(j["state"] == "ENABLED" for j in provider.timers.values()))
            self.assertEqual(provider.source, "cloud-run")
            # Inactive control protects Scheduler's unavoidable enabled-on-create window.
            self.assertLess(provider.events.index("control-inactive"), provider.events.index("create sportsrank-cfb-sunday"))
            self.assertGreater(provider.events.index("control-cloud-run"), provider.events.index("pause sportsrank-cfb-weekdays"))
            for name, sport, schedule, zone in native.schedules():
                job = provider.timers[name]
                self.assertEqual((job["schedule"], job["timeZone"]), (schedule, zone))
                body = json.loads(base64.b64decode(job["httpTarget"]["body"]))
                self.assertEqual(json.loads(body["argument"]), {"sport": sport})
                self.assertEqual(job["httpTarget"]["uri"], native.scheduler_url())
            self.cli("rollback", backup, "--idle-timeout", "0")
            self.assertIsNone(provider.source)
            self.assertNotIn(native.CONTROL, provider.objects)
            self.assertEqual(set(provider.timers), set(original))
            self.assertEqual(provider.timers["sportsrank-cbb-daily"]["state"], "PAUSED")
            self.assertEqual(provider.timers["sportsrank-cbb-daily"]["httpTarget"], original["sportsrank-cbb-daily"]["httpTarget"])

    def test_failure_after_one_target_or_one_resume_restores_previous_google_clock(self):
        for failure in ("fail_timer", "fail_resume"):
            with self.subTest(failure=failure), ExitStack() as stack:
                provider = Provider()
                stack.enter_context(mock.patch.object(native, "cloud", side_effect=provider.cloud))
                stack.enter_context(mock.patch.object(native, "gh", side_effect=provider.gh))
                original = copy.deepcopy(provider.timers)
                setattr(provider, failure, "sportsrank-cfb-sunday")
                with TemporaryDirectory() as directory, self.assertRaisesRegex(native.SetupError, "injected"):
                    self.cli("cutover", SHA, Path(directory) / "backup.json", "--idle-timeout", "0")
                self.assertEqual(provider.source, "gcp")
                self.assertNotIn(native.CONTROL, provider.objects)
                for name, job in provider.timers.items():
                    self.assertEqual(job["state"], "ENABLED")
                    self.assertEqual(job["httpTarget"], original[name]["httpTarget"])

    def test_partial_creation_failure_deletes_only_new_native_timers(self):
        provider = self.provider(source=None, present=1)
        provider.fail_timer = "sportsrank-cfb-sunday"
        with TemporaryDirectory() as directory, self.assertRaisesRegex(native.SetupError, "injected"):
            self.cli("cutover", SHA, Path(directory) / "backup.json", "--idle-timeout", "0")
        self.assertEqual(set(provider.timers), {"sportsrank-cbb-daily"})
        self.assertEqual(provider.timers["sportsrank-cbb-daily"]["state"], "PAUSED")
        self.assertIsNone(provider.source)
        self.assertNotIn(native.CONTROL, provider.objects)

    def test_lock_is_preserved_and_blocks_rollback_without_restoring_old_clock(self):
        provider = self.provider()
        with TemporaryDirectory() as directory:
            backup = Path(directory) / "backup.json"
            self.cli("cutover", SHA, backup, "--idle-timeout", "0")
            held = {"phase": "ready", "sport": "cbb", "date": "2026-12-01"}
            provider.put(native.LOCK, held)
            with self.assertRaisesRegex(native.SetupError, "Outstanding native lock"):
                self.cli("rollback", backup, "--idle-timeout", "0")
            self.assertEqual(provider.objects[native.LOCK][1], held)
            self.assertEqual(provider.source, "cloud-run")
            self.assertTrue(all(j["state"] == "PAUSED" for j in provider.timers.values()))

    def test_disabled_scheduler_status_never_calls_scheduler_or_enables_api(self):
        provider = self.provider()
        provider.enabled = False
        self.cli("status")
        self.assertFalse(any(c[:2] == ("scheduler", "jobs") or c[:2] == ("services", "enable") for c in provider.calls))
        with TemporaryDirectory() as directory, self.assertRaisesRegex(native.SetupError, "API disabled"):
            self.cli("cutover", SHA, Path(directory) / "backup.json")
        self.assertEqual(provider.events, [])

    def test_missing_secret_or_unfinished_writer_fails_closed(self):
        provider = self.provider()
        with TemporaryDirectory() as directory:
            provider.secret_disabled = "sportsrank-cfbd-pred-api"
            with self.assertRaisesRegex(native.SetupError, "Populate enabled latest"):
                self.cli("cutover", SHA, Path(directory) / "secret.json")
            self.assertEqual(provider.events, [])
            provider.secret_disabled = None
            provider.active = True
            with self.assertRaisesRegex(native.SetupError, "still active"):
                self.cli("cutover", SHA, Path(directory) / "active.json", "--idle-timeout", "0")
            self.assertEqual(provider.source, "cloud-run")
            self.assertTrue(all(j["state"] == "PAUSED" for j in provider.timers.values()))

    def test_paginated_github_objects_with_or_without_whitespace(self):
        pages = [{"workflow_runs": [{"name": "}{ inside a string"}]}, {"workflow_runs": []}]
        for separator in ("", "\n  "):
            self.assertEqual(list(native.github_pages(separator.join(map(json.dumps, pages)))), pages)
        with self.assertRaises(json.JSONDecodeError):
            list(native.github_pages('{"workflow_runs": []}{'))
        with self.assertRaises(native.SetupError):
            list(native.github_pages(" "))

    def test_queued_github_run_beyond_first_page_still_blocks_cutover(self):
        provider = self.provider()
        provider.queued_old_run = True
        with TemporaryDirectory() as directory, self.assertRaisesRegex(native.SetupError, "actions/runs/old"):
            self.cli("cutover", SHA, Path(directory) / "backup.json", "--idle-timeout", "0")
        self.assertEqual(provider.source, "cloud-run")
        self.assertTrue(all(job["state"] == "PAUSED" for job in provider.timers.values()))
        self.assertNotIn(native.CONTROL, provider.objects)

    def test_foreign_schedule_and_unreviewed_revision_rejected_before_mutation(self):
        provider = self.provider()
        provider.timers["sportsrank-cbb-daily"]["description"] = "Another owner"
        with TemporaryDirectory() as directory:
            with self.assertRaisesRegex(native.SetupError, "Unexpected owner"):
                self.cli("cutover", SHA, Path(directory) / "foreign.json")
            self.assertEqual(provider.events, [])
            with self.assertRaisesRegex(native.SetupError, "current merged main"):
                self.cli("cutover", "c" * 40, Path(directory) / "unmerged.json")
            self.assertEqual(provider.events, [])

    def test_stage_is_idempotent_inactive_and_grants_only_scoped_runtime_access(self):
        provider = self.provider()
        prior_sha = "0" * 40
        prior_image = native.IMAGE + "@sha256:" + "1" * 64
        prior_base = native.WEB_BASE_IMAGE + "@sha256:" + "2" * 64
        provider.jobs = {
            name: native.job_document(name, prior_sha, prior_image, web_base_image=prior_base)
            for name in native.JOBS
        }
        self.cli("stage", SHA)
        self.cli("stage", SHA)
        self.assertEqual(provider.packages, ["package", "package-web-base"] * 2)
        self.assertEqual(provider.replaced_jobs, list(native.JOBS) * 2)
        self.assertEqual(provider.events.count("replace-job"), len(native.JOBS) * 2)
        builds = [c for c in provider.calls if c[:2] == ("builds", "submit")]
        self.assertEqual([arg for c in builds for arg in c if arg.startswith("--tag=")],
                         [f"--tag={native.IMAGE}:prod-{SHA}", f"--tag={native.WEB_BASE_IMAGE}:prod-{SHA}"] * 2)
        self.assertFalse(any(c[:2] == ("scheduler", "jobs") for c in provider.calls))
        self.assertNotIn(native.CONTROL, provider.objects)
        self.assertFalse(any(c[:3] == ("secrets", "versions", "access") or "execute" in c for c in provider.calls))
        for name, job in provider.jobs.items():
            self.assertEqual(job["metadata"]["labels"]["source_revision"], SHA)
            task = job["spec"]["template"]["spec"]["template"]["spec"]
            self.assertEqual(task["serviceAccountName"], native.account(name))
            self.assertEqual(task["maxRetries"], 0)
            self.assertEqual(task["timeoutSeconds"], "3600")
            self.assertEqual(task["containers"][0]["image"], native.IMAGE + "@" + DIGEST)
            container = task["containers"][0]
            updater = name == "sportsrank-archive-update"
            self.assertEqual(container["resources"]["limits"],
                             {"cpu": "2", "memory": "4Gi"} if updater else {"cpu": "1", "memory": "2Gi"})
            env = {entry["name"]: entry for entry in container["env"]}
            if updater:
                self.assertEqual(env["SPORTSRANK_VERIFY_MODE"]["value"], "data")
                self.assertEqual(env["SPORTSRANK_PARALLEL_VERIFY"]["value"], "1")
                self.assertEqual(env["SPORTSRANK_DAILY_BOWLS"]["value"], "1")
                self.assertEqual({k: env[k]["valueFrom"]["secretKeyRef"] for k in native.SECRET_ENV},
                                 {k: {"name": secret, "key": "latest"} for k, secret in native.SECRET_ENV.items()})
                self.assertNotIn("SPORTSRANK_WEB_BASE_IMAGE", env)
            else:
                self.assertEqual(env["SPORTSRANK_WEB_BASE_IMAGE"]["value"], BASE_IMAGE)
                self.assertEqual([env[k]["value"] for k in native.SECRET_ENV], ["", ""])
                self.assertTrue(all("valueFrom" not in entry for entry in env.values()))
        accesses = [(args, condition) for args, condition in provider.bindings
                    if "--role=roles/secretmanager.secretAccessor" in args]
        self.assertEqual(len(accesses), 4)  # Two per-secret idempotent grants, twice.
        self.assertTrue(all(args[:2] == ("secrets", "add-iam-policy-binding") and
                            f"--member=serviceAccount:{native.account(native.JOBS[0])}" in args for args, _ in accesses))
        bucket = [(a, c) for a, c in provider.bindings if a[:2] == ("storage", "buckets")]
        for args, condition in bucket:
            self.assertIsNotNone(condition)
            expression = condition["expression"]
            if f"--member=serviceAccount:{native.account(native.JOBS[0])}" in args and "--role=projects/sportsrank-837af/roles/sportsrankNativeWrite" in args:
                self.assertNotIn("state/native/control.json", expression)
                self.assertNotIn("state/native-web-builds/", expression)
            if f"--member=serviceAccount:{native.account(native.BUILDER)}" in args:
                self.assertEqual(expression, '(resource.name.startsWith("projects/_/buckets/sportsrank-private-inputs/objects/state/native-web-builds/"))')
        publisher_writes = [condition["expression"] for args, condition in bucket
                            if f"--member=serviceAccount:{native.account(native.JOBS[1])}" in args
                            and "--role=projects/sportsrank-837af/roles/sportsrankNativeWrite" in args]
        self.assertTrue(publisher_writes)
        for expression in publisher_writes:
            self.assertNotIn('startsWith("projects/_/buckets/sportsrank-private-inputs/objects/state/verified-web/', expression)
            self.assertIn('state/verified-web/published.json', expression)
        permissions = {p for role in provider.roles.values() for p in role["includedPermissions"]}
        self.assertNotIn("run.services.create", permissions)
        self.assertNotIn("secretmanager.versions.access", permissions)
        self.assertNotIn("storage.objects.list", permissions)

    def test_stage_rejects_unreviewed_dockerfiles_and_invalid_web_base_digest(self):
        provider = self.provider()
        for file in ("Dockerfile.preview", "Dockerfile.web-base"):
            provider.unreviewed = file
            with self.subTest(file=file), self.assertRaisesRegex(native.SetupError, f"Unreviewed local {file}"):
                self.cli("stage", SHA)
        self.assertEqual(provider.calls, [])
        provider.unreviewed = None
        provider.web_base_digest = "sha256:untrusted"
        with self.assertRaisesRegex(native.SetupError, "immutable image digest.*web-base"):
            self.cli("stage", SHA)
        self.assertNotIn("replace-job", provider.events)

    def test_publisher_requires_digest_for_the_approved_base_package(self):
        worker = native.IMAGE + "@" + DIGEST
        for image in (None, "", native.WEB_BASE_IMAGE + ":latest", native.IMAGE + "@" + DIGEST,
                      native.WEB_BASE_IMAGE + "@sha256:" + "F" * 64, BASE_IMAGE + "\nCOPY unexpected /"):
            with self.subTest(image=image), self.assertRaisesRegex(native.SetupError, "immutable web base"):
                native.job_document(native.JOBS[1], SHA, worker, web_base_image=image)

    def test_owned_job_rejects_verification_and_publisher_environment_drift(self):
        provider = self.provider()
        update, publish = native.JOBS
        settings = [
            (update, "SPORTSRANK_VERIFY_MODE", "full", "parallel data verification"),
            (update, "SPORTSRANK_PARALLEL_VERIFY", "0", "parallel data verification"),
            (update, "SPORTSRANK_DAILY_BOWLS", "0", "daily bowls"),
            (publish, "SPORTSRANK_WEB_BASE_IMAGE", native.WEB_BASE_IMAGE + ":latest", "immutable web base"),
            (publish, "CFBD_API", "fixture", "no sports credentials"),
        ]
        for name, key, value, error in settings:
            with self.subTest(key=key):
                container = provider.jobs[name]["spec"]["template"]["spec"]["template"]["spec"]["containers"][0]
                entry = next(entry for entry in container["env"] if entry["name"] == key)
                with mock.patch.dict(entry, {"value": value}), self.assertRaisesRegex(native.SetupError, error):
                    native.owned_job(name, SHA)
        with self.assertRaisesRegex(native.SetupError, "expected immutable web base"):
            native.owned_job(publish, SHA, web_base_image=native.WEB_BASE_IMAGE + "@" + DIGEST)
        container = provider.jobs[publish]["spec"]["template"]["spec"]["template"]["spec"]["containers"][0]
        container["env"].append({"name": "UNEXPECTED", "valueFrom": {"secretKeyRef": {"name": "fixture", "key": "1"}}})
        with self.assertRaisesRegex(native.SetupError, "no secret references"):
            native.owned_job(publish, SHA)

    def test_probe_executes_only_the_digest_pinned_preview_package(self):
        def make_job(*, image=native.PREVIEW_IMAGE + "@" + DIGEST,
                     volumes=None, mounts=None, env=None):
            return {
                "metadata": {"labels": {"managed_by": "sportsrank-archive-preview", "source_revision": SHA}},
                "spec": {"template": {"spec": {"template": {"spec": {
                    "serviceAccountName": native.account("sportsrank-archive-preview"),
                    "volumes": [{"name": "workspace", "emptyDir": {"medium": "Disk", "sizeLimit": "10Gi"}}]
                    if volumes is None else volumes,
                    "containers": [{
                        "image": image,
                        "env": [{"name": "SPORTSRANK_PARALLEL_VERIFY", "value": "1"},
                                {"name": "SPORTSRANK_PARITY_WORKERS", "value": "2"}] if env is None else env,
                        "volumeMounts": [{"name": "workspace", "mountPath": "/work"}]
                        if mounts is None else mounts,
                    }],
                }}}}},
            }

        with mock.patch.object(native, "cloud", return_value=make_job()) as cloud:
            native.probe(SHA)
            cloud.assert_called_with("run", "jobs", "execute", "sportsrank-archive-preview",
                                     "--region=us-central1", "--args=verify-release", "--wait")

        bad_jobs = [
            ("Preview image", make_job(image=native.IMAGE + "@" + DIGEST)),
            ("Preview image", make_job(image=native.PREVIEW_IMAGE + ":latest")),
            ("ephemeral disk workspace", make_job(volumes=[{"name": "workspace", "secret": {"secretName": "s"}}])),
            ("ephemeral disk workspace", make_job(mounts=[{"name": "workspace", "mountPath": "/other"}])),
            ("read-only/no-secret", make_job(env=[{"name": "CFBD_API", "value": "leak"}])),
            ("read-only/no-secret", make_job(env=[
                {"name": "SPORTSRANK_PARALLEL_VERIFY", "valueFrom": {"secretKeyRef": {"name": "s", "key": "1"}}},
            ])),
            ("read-only/no-secret", make_job(env=[
                {"name": "SPORTSRANK_PARALLEL_VERIFY", "value": "1"},
                {"name": "SPORTSRANK_PARALLEL_VERIFY", "value": "0"},
            ])),
        ]
        for error, job in bad_jobs:
            with mock.patch.object(native, "cloud", return_value=job) as cloud:
                with self.subTest(error=error, job=job), self.assertRaisesRegex(native.SetupError, error):
                    native.probe(SHA)
                cloud.assert_called_once_with("run", "jobs", "describe", "sportsrank-archive-preview", "--region=us-central1")

    def test_workflow_never_retries_and_holds_no_secrets(self):
        # Workflow syntax/config contracts are independently specified by Google;
        # provider deployment validation remains a live acceptance obligation.
        source = (native.HERE / "native_dispatch.yaml").read_text()
        self.assertNotIn("retry:", source)
        self.assertIn('map.get(receipt, "phase") == "done"', source)
        self.assertIn('map.get(receipt, "phase") != "ready"', source)
        self.assertNotIn("secretmanager", source)
        self.assertNotIn("api.github.com", source)

    def test_workflow_routes_replays_to_their_receipts_and_recovers_held_replays(self):
        source = (native.HERE / "native_dispatch.yaml").read_text()
        self.assertIn('default(map.get(request, "replay_date"), null)', source)
        self.assertIn('get_type(replay_date) != "string" or current', source)
        self.assertIn("len(replay_date) != 10", source)
        self.assertIn('time.parse(replay_date + "T00:00:00Z")', source)
        self.assertIn("formatted_replay != replay_date or parsed_replay > parsed_today", source)
        self.assertLess(source.index("validate_replay:"), source.index("previous_publication:"))
        for var in ("parsed_replay: null", "formatted_replay: null", "parsed_today: null"):
            self.assertLess(source.index(var), source.index("validate_replay:"))
        self.assertIn("condition: ${true}", source)
        lines = source.splitlines()
        for idx, line in enumerate(lines):
            stripped = line.lstrip(" ")
            if stripped.startswith("- condition:"):
                indent = len(line) - len(stripped) + 2
                self.assertIn("${", stripped, line)
                nxt = next((item for item in lines[idx + 1 :] if item.strip()), "")
                self.assertFalse(
                    nxt.startswith(" " * indent + "assign:"),
                    f"Switch branch at line {idx + 1} has bare assign without steps",
                )
        self.assertIn('"replay-" + replay_date', source)
        self.assertIn('+ sport + "%2F" + receipt_date + ".json?alt=media"', source)
        self.assertIn('held_phase in ["updating", "publishing"]', source)
        self.assertIn('held_receipt_key:', source)
        self.assertIn('"state%2Fnative%2Fcycles%2Fbootstrap%2F" + held.revision + ".json"', source)
        self.assertIn('"state%2Fnative%2Fcycles%2F" + held.sport + "%2Freplay-" + held.replay_date + ".json"', source)
        self.assertIn('held != null and held_phase in ["verified", "ready"]', source)
        self.assertIn('held_phase == "verified"', source)
        for arguments in ("update_args", "publish_args"):
            self.assertIn(f'list.concat(list.concat({arguments}, "--replay-date"), replay_date)', source)
        for arguments in ("recovery_update_args", "recovery_args"):
            self.assertIn(f'list.concat(list.concat({arguments}, "--replay-date"), held.replay_date)', source)

    def test_workflow_requires_a_verified_candidate_for_cbb_replays_before_dispatch(self):
        source = (native.HERE / "native_dispatch.yaml").read_text()
        validation = source[source.index("validate_replay:"):source.index("previous_publication:")]
        self.assertIn('cbb_replay: ${sport == "cbb" and replay_date != null}', source)
        from scripts.hosted_update import CBB_REPLAY_CHECKPOINTS
        dates = json.dumps([day.isoformat() for day in CBB_REPLAY_CHECKPOINTS])
        self.assertIn(f"cbb_replay and not (replay_date in {dates})", validation)
        self.assertIn('cbb_replay and get_type(verified_candidate) != "string"', validation)
        self.assertIn('cbb_replay and not text.match_regex(verified_candidate, "^candidate-[a-f0-9]{64}$")', validation)
        self.assertIn('not cbb_replay and "verified_candidate" in request', validation)
        for args in ("update_args", "publish_args"):
            self.assertIn(f'list.concat(list.concat({args}, "--verified-candidate"), verified_candidate)', validation)
        for args in ("recovery_update_args", "recovery_args"):
            self.assertIn(f'list.concat(list.concat({args}, "--verified-candidate"), held.verified_candidate)', source)

    def test_publisher_can_pull_deployed_images_only_from_sportsrank_repository(self):
        provider = self.provider()
        self.cli("stage", SHA)
        reader = "--role=roles/artifactregistry.reader"
        grants = [(args, condition) for args, condition in provider.bindings if reader in args]
        self.assertEqual(len(grants), 1)
        args, condition = grants[0]
        self.assertEqual(args[:4], ("artifacts", "repositories", "add-iam-policy-binding", "sportsrank"))
        self.assertIn("--location=us-central1", args)
        self.assertIn("--member=serviceAccount:sportsrank-archive-publish@sportsrank-837af.iam.gserviceaccount.com",
                      args)
        self.assertIsNone(condition)

    def test_stage_accepts_deployed_workflow_reader_and_adds_only_bootstrap_receipt_access(self):
        provider = self.provider()
        member = f"serviceAccount:{native.account(native.WORKFLOW)}"
        deployed = native.object_condition("state/native/cycles/cbb/", "state/native/cycles/cfb/", exact=(native.LOCK,))
        provider.bucket_bindings = [{"members": [member], "role": f"projects/{native.PROJECT}/roles/sportsrankNativeRead",
                                     "condition": {"expression": deployed}}]
        self.cli("stage", SHA)
        workflow_bucket_grants = [
            condition["expression"] for b_args, condition in provider.bindings
            if b_args[:4] == ("storage", "buckets", "add-iam-policy-binding", native.BUCKET)
            and f"--member={member}" in b_args
        ]
        self.assertCountEqual(workflow_bucket_grants, [deployed, native.object_condition("state/native/cycles/bootstrap/")])

    def test_command_strips_sports_credentials_from_subprocess_env(self):
        with (
            mock.patch.dict("os.environ", {"CFBD_API": "a", "CFBD_API_KEY": "b", "CFBD_PRED_API": "c"}),
            mock.patch.object(native.subprocess, "run") as run_mock,
        ):
            run_mock.return_value = subprocess.CompletedProcess(["gcloud"], 0, stdout="ok")
            self.assertEqual(native.command("gcloud", "version"), "ok")
        cmd_env = run_mock.call_args.kwargs["env"]
        for key in ("CFBD_API", "CFBD_API_KEY", "CFBD_PRED_API"):
            self.assertNotIn(key, cmd_env)


class WorkerPackagingTests(TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(TemporaryDirectory()))
        self.bin = self.work / "bin"
        self.bin.mkdir()
        self.env = {**os.environ, "PATH": os.pathsep.join((str(self.bin), str(Path(sys.executable).parent),
                                                         os.environ["PATH"])),
                    "PACKAGE_FIXTURE": str(self.work), "REVIEWED_SHA": SHA, "BUILD_DIGEST": DIGEST,
                    "CFBD_API": "", "CFBD_API_KEY": "", "CFBD_PRED_API": ""}
        self.fixtures = {
            "ops/cloud-run-jobs/Dockerfile.web-base": (native.HERE / "Dockerfile.web-base").read_bytes(),
            "web/app.py": b"# reviewed web code",
            "web/_release_binding.json": b"generated binding",
            "web/.hidden.py": b"hidden",
            "web/__pycache__/ignored.py": b"cache",
            "web/nested/ignored.py": b"outside web/*.py",
            "website/cfb/assets/site.css": b"body {}",
            "website/cfb/assets/replay/2002-example.js": b"[{}]",
            "website/cfb/assets/.hidden.css": b"hidden",
            "website/cfb/assets/marks/manifest.json": b"private metadata",
            "website/cfb/assets/fonts/pt-serif-license.txt": b"font license",
            "website/cbb/assets/teams/icon.PNG": b"team mark",
            "website/cbb/2025/index.html": b"unrelated historical source",
            ".sportsrank/web/sportsrank.sqlite3": b"generated data",
            "data/cfb-archive.sqlite3": b"private data",
        }
        for name in ("Dockerfile", "Dockerfile.preview"):
            (self.work / name).write_bytes((native.HERE / name).read_bytes())
        self.make_command("git", r"""
            set -euo pipefail
            [[ "$1" == -C ]]
            shift 2
            case "$*" in
              "rev-parse --show-toplevel") printf '%s\n' "$PACKAGE_FIXTURE" ;;
              "rev-parse HEAD") printf '%s\n' "$REVIEWED_SHA" ;;
              "show $REVIEWED_SHA:ops/cloud-run-jobs/Dockerfile") cat "$PACKAGE_FIXTURE/Dockerfile" ;;
              "show $REVIEWED_SHA:ops/cloud-run-jobs/Dockerfile.preview") cat "$PACKAGE_FIXTURE/Dockerfile.preview" ;;
              "archive --format=tar.gz $REVIEWED_SHA") cat "$PACKAGE_FIXTURE/worker.tar.gz" ;;
              "archive --format=tar $REVIEWED_SHA -- ops/cloud-run-jobs/Dockerfile.web-base web website/cfb/assets website/cbb/assets")
                cat "$PACKAGE_FIXTURE/reviewed.tar" ;;
              *) exit 9 ;;
            esac
        """)
        self.make_command("gcloud", r"""
            set -euo pipefail
            [[ -z "${CFBD_API-}" && -z "${CFBD_API_KEY-}" && -z "${CFBD_PRED_API-}" ]]
            [[ "$1 $2" == "--quiet --project=sportsrank-837af" ]]
            shift 2
            case "$1 $2 $3" in
              "services enable run.googleapis.com"|"run jobs list"|"storage buckets add-iam-policy-binding") ;;
              "iam service-accounts list") printf '%s\n' "SportsRank read-only archive rehearsal" ;;
              "run jobs replace") cp "$4" "$PACKAGE_FIXTURE/preview-job.yaml" ;;
              *)
                [[ "$1 $2" == "builds submit" ]]
                cmp "$3/Dockerfile" "$PACKAGE_FIXTURE/Dockerfile.preview"
                [[ " $* " == *" --tag=us-central1-docker.pkg.dev/sportsrank-837af/sportsrank/archive-worker-preview:$REVIEWED_SHA "* ]]
                printf '%s\n' "$BUILD_DIGEST" ;;
            esac
        """)

    def make_command(self, name, body):
        file = self.bin / name
        file.write_text("#!/usr/bin/env bash\n" + body)
        file.chmod(0o755)

    def archive(self, links):
        with tarfile.open(self.work / "reviewed.tar", mode="w") as tar:
            parents = {parent for name in self.fixtures.keys() | links.keys()
                       for parent in Path(name).parents if parent != Path(".")}
            for directory in sorted(parents):
                member = tarfile.TarInfo(directory.as_posix())
                member.type = tarfile.DIRTYPE
                tar.addfile(member)
            for name, body in self.fixtures.items():
                member = tarfile.TarInfo(name)
                member.size = len(body)
                member.mtime = 100
                tar.addfile(member, io.BytesIO(body))
            for name, target in links.items():
                member = tarfile.TarInfo(name)
                member.type = tarfile.SYMTYPE
                member.linkname = target
                tar.addfile(member)
        (self.work / "worker.tar.gz").write_bytes(gzip.compress((self.work / "reviewed.tar").read_bytes(), mtime=0))

    def stage(self, *args, check=True, umask=-1):
        return subprocess.run(["bash", native.HERE / "stage.sh", *args], env=self.env, check=check,
                              capture_output=True, text=True, umask=umask)

    def test_production_and_preview_package_distinct_workers_and_preview_uses_its_own_registry(self):
        self.archive({})
        tools = ("node:22-bookworm-slim", "/usr/local/bin/npm", "chromium", "fonts-liberation", "python3-yaml")
        for mode, dockerfile in (("package", "Dockerfile"), ("package-preview", "Dockerfile.preview")):
            with self.subTest(mode=mode):
                dest = self.work / mode
                self.stage(mode, dest, umask=0o077)
                self.assertEqual({file.name for file in dest.iterdir()}, {"Dockerfile", "revision", "sportsrank.tar.gz"})
                body = (dest / "Dockerfile").read_text()
                self.assertEqual(body, (native.HERE / dockerfile).read_text())
                self.assertEqual((dest / "revision").read_text(), SHA + "\n")
                self.assertEqual((dest / "revision").stat().st_mode & 0o777, 0o644)
                self.assertEqual(dest.stat().st_mode & 0o077, 0)
                self.assertEqual((dest / "sportsrank.tar.gz").read_bytes(), (self.work / "worker.tar.gz").read_bytes())
                for tool in tools:
                    self.assertEqual(tool in body, mode == "package-preview")
                for setting in ("FROM python:3.12-slim-bookworm", "uv==0.13.6", "uv sync --locked --no-dev",
                                "uv cache clean", "--uid 10001", "USER sportsrank", 'CMD ["verify-release"]'):
                    self.assertIn(setting, body)
        with mock.patch.dict(self.env, {"CFBD_API": "fixture", "CFBD_API_KEY": "fixture", "CFBD_PRED_API": "fixture"}):
            self.stage("deploy")
        preview = (self.work / "preview-job.yaml").read_text()
        self.assertIn(f"image: {native.PREVIEW_IMAGE}@{DIGEST}", preview)
        self.assertIn("name: SPORTSRANK_PARALLEL_VERIFY, value: '1'", preview)
        self.assertIn("name: SPORTSRANK_PARITY_WORKERS, value: '2'", preview)
        staging = (native.ROOT / ".github/workflows/cloud-run-staging.yml").read_text()
        self.assertIn("sportsrank/web-dev:dev-$release", staging)

    def test_web_base_packages_only_reviewed_runtime_and_allowlisted_assets(self):
        self.archive({"website/cfb/assets/linked.css": "/private/fixture"})
        first, second = (self.work / name for name in ("first", "second"))
        self.stage("package-web-base", first)
        self.stage("package-web-base", second)
        expected = {"Dockerfile": self.fixtures["ops/cloud-run-jobs/Dockerfile.web-base"]}
        expected.update({name: self.fixtures[name] for name in (
            "web/app.py", "website/cfb/assets/site.css", "website/cfb/assets/fonts/pt-serif-license.txt",
            "website/cfb/assets/replay/2002-example.js",
            "website/cbb/assets/teams/icon.PNG",
        )})
        for dest in (first, second):
            self.assertEqual({file.relative_to(dest).as_posix(): file.read_bytes()
                              for file in dest.rglob("*") if file.is_file()}, expected)
            self.assertFalse(any(file.is_symlink() for file in dest.rglob("*")))
            self.assertEqual((dest / "web/app.py").stat().st_mtime, 100)
        root_image = (native.ROOT / "Dockerfile").read_text().splitlines()
        self.assertEqual((first / "Dockerfile").read_text().splitlines(),
                         [line for line in root_image if not line.startswith("COPY .sportsrank/")])

    def test_web_base_rejects_symlinked_web_source(self):
        self.archive({"web/linked.py": "/private/fixture"})
        result = self.stage("package-web-base", self.work / "unsafe", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Symlinks are forbidden", result.stderr)


class WorkerStartupTests(TestCase):
    def test_only_fallback_publisher_copies_readonly_website(self):
        with TemporaryDirectory() as directory:
            work = Path(directory)
            image = work / "opt"
            source = image / "source"
            for folder in ("web", "scripts", "tests", "docs", "legacy", "website", "data", ".sportsrank", ".git"):
                (source / folder).mkdir(parents=True, exist_ok=True)
                (source / folder / "image-file").write_text(folder)
            (source / ".dockerignore").write_text("reviewed")
            (image / "worker-revision").write_text(SHA + "\n")
            python = image / "worker-venv/bin/python"
            python.parent.mkdir(parents=True)
            python.write_text('#!/usr/bin/env bash\nprintf "%s\\n" "$SPORTSRANK_CODE_SHA" "$PWD" "$@"\n')
            python.chmod(0o755)
            entrypoint = (native.HERE / "entrypoint.sh").read_text()
            for variant, args, base, module, linked in (
                ("update", ["update", "--sport=cfb"], "", "scripts.native_sport_job", True),
                ("preview", ["verify-release"], "", "scripts.cloud_run_rehearsal", True),
                ("layered", ["publish"], BASE_IMAGE, "scripts.native_sport_job", True),
                ("fallback", ["publish"], "", "scripts.native_sport_job", False),
                ("blank", ["publish"], " ", "scripts.native_sport_job", False),
            ):
                with self.subTest(variant=variant):
                    volume = work / variant
                    script = entrypoint.replace("/work/", f"{volume}/").replace("/opt/", f"{image}/")
                    env = {**os.environ, "SPORTSRANK_WEB_BASE_IMAGE": base,
                           "CFBD_API": "", "CFBD_API_KEY": "", "CFBD_PRED_API": ""}
                    result = subprocess.run(["bash", "-c", script, "entrypoint", *args], env=env, check=True,
                                            capture_output=True, text=True)
                    checkout = volume / "source"
                    self.assertEqual(result.stdout.splitlines(), [SHA, str(checkout), "-m", module, *args])
                    self.assertTrue((volume / "tmp").is_dir())
                    self.assertEqual((checkout / ".venv").readlink(), image / "worker-venv")
                    for folder in ("docs", "legacy"):
                        self.assertEqual((checkout / folder).readlink(), source / folder)
                    for folder in ("web", "scripts", "tests"):
                        self.assertFalse((checkout / folder).is_symlink())
                        self.assertEqual((checkout / folder / "image-file").read_text(), folder)
                    self.assertEqual((checkout / ".dockerignore").read_text(), "reviewed")
                    self.assertEqual((checkout / "website").is_symlink(), linked)
                    self.assertEqual((checkout / "website/image-file").read_text(), "website")
                    self.assertFalse((checkout / ".git").exists())
                    for folder in ("data", ".sportsrank"):
                        self.assertEqual(list((checkout / folder).iterdir()), [])
