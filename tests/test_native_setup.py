"""Offline operator-boundary proof: no cloud calls, provider calls or credentials.

The fake implements external gcloud/GH state, including initially enabled new
Scheduler jobs and GCS generation preconditions. The real CLI state machine is
used for cutover/rollback, including partial failure and absent prior resources.
"""
import base64
from contextlib import ExitStack
import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

PATH = Path(__file__).resolve().parents[1] / "ops/cloud-run-jobs/native_setup.py"
spec = importlib.util.spec_from_file_location("native_setup", PATH)
native = importlib.util.module_from_spec(spec)
spec.loader.exec_module(native)
SHA = "a" * 40
DIGEST = "sha256:" + "b" * 64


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
        self.accounts = {}
        self.roles = {}
        self.secrets = {}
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
        self.jobs = {name: native.job_document(name, SHA, native.IMAGE + "@" + DIGEST) for name in native.JOBS}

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
            return {"bindings": []}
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
            return {"results": {"images": [{"digest": DIGEST}]}}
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
            return pages if "--slurp" in args else pages[0]
        raise AssertionError(args)

    def command(self, *args, **kwargs):
        if args[0] == "git":
            if args[-2:] == ("rev-parse", "HEAD"):
                return SHA
            return (native.HERE / str(args[-1]).split("/")[-1]).read_text().strip()
        if args[0] == "bash":
            assert str(args[1]).endswith("/stage.sh") and args[2] == "package"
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
        self.cli("stage", SHA)
        self.cli("stage", SHA)
        self.assertFalse(any(c[:2] == ("scheduler", "jobs") for c in provider.calls))
        self.assertNotIn(native.CONTROL, provider.objects)
        self.assertFalse(any(c[:3] == ("secrets", "versions", "access") or "execute" in c for c in provider.calls))
        for name, job in provider.jobs.items():
            task = job["spec"]["template"]["spec"]["template"]["spec"]
            self.assertEqual(task["serviceAccountName"], native.account(name))
            self.assertEqual(task["maxRetries"], 0)
            self.assertEqual(task["timeoutSeconds"], "3600")
            self.assertEqual(task["containers"][0]["image"], native.IMAGE + "@" + DIGEST)
            container = task["containers"][0]
            updater = name == "sportsrank-archive-update"
            self.assertEqual(container["resources"]["limits"], {"cpu": "4" if updater else "2", "memory": "4Gi"})
            self.assertEqual({"name": "SPORTSRANK_PARALLEL_VERIFY", "value": "1"} in container["env"], updater)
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

    def test_workflow_platform_contract_uses_completed_connectors_and_binary_lock_decode(self):
        # Workflow syntax/config contracts are independently specified by Google;
        # provider deployment validation remains a live acceptance obligation.
        source = (native.HERE / "native_dispatch.yaml").read_text()
        self.assertEqual(source.count("call: googleapis.run.v2.projects.locations.jobs.run"), 4)
        self.assertEqual(source.count("timeout: 3900"), 4)
        self.assertNotIn("retry:", source)
        self.assertIn('map.get(receipt, "phase") == "done"', source)
        self.assertIn('map.get(receipt, "phase") != "ready"', source)
        self.assertIn("update_execution: ${updated.name}", source)
        self.assertIn("json.decode(prior.body)", source)
        self.assertIn("GOOGLE_CLOUD_WORKFLOW_EXECUTION_ID", source)
        self.assertNotIn("secretmanager", source)
        self.assertNotIn("api.github.com", source)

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
