"""Offline contract for operator metadata and policy changes through gcloud and gh."""
from contextlib import redirect_stderr, redirect_stdout
import copy
import importlib.util
import io
import json
from pathlib import Path
import subprocess
from unittest import TestCase, mock

PATH = Path(__file__).resolve().parents[1] / "ops/cloud-run-jobs/ops_hardening.py"
spec = importlib.util.spec_from_file_location("ops_hardening", PATH)
ops = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ops)

PROJECT = "sportsrank-837af"
REGION = "us-central1"
BUCKET = "gs://sportsrank-private-inputs"
SECRET = "sportsrank-timer-github"
LEGACY = f"https://workflowexecutions.googleapis.com/v1/projects/{PROJECT}/locations/{REGION}/" \
         "workflows/sportsrank-timer-dispatch/executions"


class Provider:
    def __init__(self):
        self.commands = []
        self.writes = []
        self.alerts = []
        self.artifacts = []
        self.artifacts_dry_run = False
        self.bucket = {"versioning": {"enabled": True}}
        self.source = "cloud-run"
        self.jobs = []
        self.has_secret = True

    def run(self, args, **kwargs):
        args = tuple(args)
        self.commands.append(args)
        assert kwargs["check"] and kwargs["capture_output"] and kwargs["text"]
        assert kwargs["env"]["CLOUDSDK_CORE_LOG_HTTP"] == "false"
        for secret_key in ("CFBD_API", "CFBD_API_KEY", "CFBD_PRED_API"):
            assert secret_key not in kwargs["env"]
        if args[0] == "gh":
            assert args == ("gh", "api", "repos/arkar16/sportsrank/actions/variables/SPORTSRANK_TIMER_SOURCE",
                            "--jq", ".value")
            return subprocess.CompletedProcess(args, 0, stdout=self.source + "\n")
        assert args[:3] == ("gcloud", "--quiet", f"--project={PROJECT}")
        assert args[-1] == "--format=json"
        operation = args[3:-1]
        response = self.cloud(operation)
        return subprocess.CompletedProcess(args, 0, stdout=json.dumps(response))

    def cloud(self, args):
        if args == ("monitoring", "policies", "list"):
            return self.alerts
        if args[:2] == ("monitoring", "policies") and args[2] in ("create", "update"):
            policy = self.payload(args[-1], "--policy-from-file")
            if args[2] == "create":
                policy["name"] = f"projects/{PROJECT}/alertPolicies/{len(self.alerts) + 1}"
                policy["conditions"][0]["name"] = policy["name"] + "/conditions/1"
                self.alerts.append(policy)
            else:
                index = next(i for i, old in enumerate(self.alerts) if old["name"] == args[3])
                assert policy["name"] == args[3]
                self.alerts[index] = policy
            self.writes.append((args[2], policy["name"]))
            return policy
        if args == ("storage", "buckets", "describe", BUCKET, "--raw"):
            return self.bucket
        if args[:4] == ("storage", "buckets", "update", BUCKET):
            self.bucket["lifecycle"] = self.payload(args[-1], "--lifecycle-file")
            self.writes.append("bucket lifecycle")
            return self.bucket
        if args == ("scheduler", "jobs", "list", f"--location={REGION}"):
            return self.jobs
        if args == ("secrets", "describe", SECRET):
            if not self.has_secret:
                raise subprocess.CalledProcessError(1, args, stderr="NOT_FOUND: Secret was not found")
            return {"name": f"projects/{PROJECT}/secrets/{SECRET}"}
        if args == ("secrets", "delete", SECRET):
            assert self.has_secret
            self.has_secret = False
            self.writes.append("legacy secret")
            return None
        repository = ("sportsrank", f"--location={REGION}")
        if args == ("artifacts", "repositories", "describe", *repository):
            return {"name": f"projects/{PROJECT}/locations/{REGION}/repositories/sportsrank",
                    "cleanupPolicyDryRun": self.artifacts_dry_run}
        if args == ("artifacts", "repositories", "list-cleanup-policies", *repository):
            return self.artifacts
        if args[:-1] == ("artifacts", "repositories", "set-cleanup-policies", *repository, "--no-dry-run"):
            self.artifacts = self.payload(args[-1], "--policy")
            self.artifacts_dry_run = False
            self.writes.append("artifact policy")
            return self.artifacts
        raise AssertionError(f"Unexpected command: {args}")

    @staticmethod
    def payload(argument, flag):
        name, file = argument.split("=", 1)
        assert name == flag
        return json.loads(Path(file).read_text())


class OpsHardeningTests(TestCase):
    def setUp(self):
        self.provider = Provider()
        self.enterContext(mock.patch.object(ops.subprocess, "run", side_effect=self.provider.run))

    def cli(self, *args):
        with redirect_stdout(io.StringIO()) as stdout:
            ops.main(args)
        return stdout.getvalue()

    def cli_error(self, args, message, status=1):
        with redirect_stderr(io.StringIO()) as stderr, self.assertRaises(SystemExit) as raised:
            self.cli(*args)
        self.assertEqual(raised.exception.code, status)
        self.assertIn(message, stderr.getvalue())

    def test_alerts_create_update_and_keep_stable_policy_and_condition_ids(self):
        channel = f"projects/{PROJECT}/notificationChannels/123"
        self.assertIn("Would create", self.cli("alerts", "--channel", channel, "--dry-run"))
        self.assertEqual(self.provider.writes, [])
        self.cli("alerts", "--channel", "123")
        workflow, jobs = self.provider.alerts
        for policy in (workflow, jobs):
            self.assertEqual(policy["notificationChannels"], [channel])
            self.assertTrue(policy["enabled"])
            self.assertEqual(policy["combiner"], "OR")
            threshold = policy["conditions"][0]["conditionThreshold"]
            self.assertIn(f'resource.labels.location = "{REGION}"', threshold["filter"])
            self.assertEqual((threshold["comparison"], threshold["thresholdValue"], threshold["duration"]),
                             ("COMPARISON_GT", 0, "0s"))
        workflow_filter = workflow["conditions"][0]["conditionThreshold"]["filter"]
        self.assertIn('metric.type = "workflows.googleapis.com/finished_execution_count"', workflow_filter)
        self.assertIn('resource.labels.workflow_id = "sportsrank-native-dispatch"', workflow_filter)
        self.assertIn('metric.labels.status != "SUCCEEDED"', workflow_filter)
        job_filter = jobs["conditions"][0]["conditionThreshold"]["filter"]
        self.assertIn('metric.type = "run.googleapis.com/job/completed_execution_count"', job_filter)
        self.assertIn('resource.labels.job_name = one_of("sportsrank-archive-update", "sportsrank-archive-publish")', job_filter)
        self.assertIn('metric.labels.result = "failed"', job_filter)
        del workflow["conditions"][0]["conditionThreshold"]["thresholdValue"]
        self.cli("alerts", "--channel", channel)
        self.assertEqual([action for action, _ in self.provider.writes], ["create", "create"])
        self.assertIn("Would update", self.cli("alerts", "--channel", "456", "--dry-run"))
        self.cli("alerts", "--channel", "456")
        self.assertEqual([action for action, _ in self.provider.writes], ["create", "create", "update", "update"])
        for previous, current in zip((workflow, jobs), self.provider.alerts):
            self.assertEqual((current["name"], current["conditions"][0]["name"]),
                             (previous["name"], previous["conditions"][0]["name"]))
            self.assertEqual(current["notificationChannels"], [f"projects/{PROJECT}/notificationChannels/456"])

    def test_alerts_reject_collision_and_foreign_channel_before_writes(self):
        self.cli_error(("alerts", "--channel", "projects/wrong/notificationChannels/123"),
                       "channel ID or resource name", status=2)
        self.assertEqual(self.provider.commands, [])
        self.provider.alerts = [{"displayName": "SportsRank native job failure"}] * 2
        self.cli_error(("alerts", "--channel", "123"), "Multiple Monitoring policies")
        self.assertEqual(self.provider.writes, [])

    def test_bucket_expiration_applies_only_to_noncurrent_and_preserves_other_rules(self):
        other = {"action": {"type": "SetStorageClass", "storageClass": "NEARLINE"},
                 "condition": {"age": 90, "isLive": True}}
        self.provider.bucket["lifecycle"] = {"rule": [other]}
        self.assertIn("Would expire noncurrent", self.cli("bucket-lifecycle", "--dry-run"))
        self.assertEqual(self.provider.writes, [])
        self.cli("bucket-lifecycle")
        self.cli("bucket-lifecycle")
        self.assertEqual(self.provider.writes, ["bucket lifecycle"])
        self.assertEqual(self.provider.bucket["lifecycle"]["rule"], [other, {
            "action": {"type": "Delete"}, "condition": {"isLive": False, "daysSinceNoncurrentTime": 30},
        }])
        self.cli("bucket-lifecycle", "--days", "45")
        self.assertEqual(self.provider.bucket["lifecycle"]["rule"], [other, {
            "action": {"type": "Delete"}, "condition": {"isLive": False, "daysSinceNoncurrentTime": 45},
        }])

    def test_bucket_disabled_and_invalid_retention_do_not_mutate_metadata(self):
        self.cli_error(("bucket-lifecycle", "--days", "0"), "at least one day", status=2)
        self.assertEqual(self.provider.commands, [])
        self.provider.bucket = {"versioning": {"enabled": False}}
        self.assertIn("versioning is disabled", self.cli("bucket-lifecycle"))
        self.assertEqual(self.provider.writes, [])

    def test_legacy_secret_requires_native_source_and_no_enabled_legacy_target(self):
        self.provider.source = "gcp"
        self.cli_error(("cleanup-legacy-secret",), "SPORTSRANK_TIMER_SOURCE must be cloud-run")
        self.assertEqual(len(self.provider.commands), 1)
        self.provider.source = "cloud-run"
        self.provider.jobs = [{"name": "any-legacy-timer", "state": "ENABLED", "httpTarget": {"uri": LEGACY}}]
        self.cli_error(("cleanup-legacy-secret", "--dry-run"), "any-legacy-timer")
        self.assertEqual(self.provider.writes, [])
        self.provider.jobs[0]["state"] = "PAUSED"
        self.provider.jobs.append({"name": "native-timer", "state": "ENABLED", "httpTarget": {
            "uri": LEGACY.replace("sportsrank-timer-dispatch", "sportsrank-native-dispatch"),
        }})
        self.assertIn("Would delete legacy secret", self.cli("cleanup-legacy-secret", "--dry-run"))
        self.assertTrue(self.provider.has_secret)
        self.cli("cleanup-legacy-secret")
        self.assertFalse(self.provider.has_secret)
        self.assertIn("already absent", self.cli("cleanup-legacy-secret"))
        self.assertEqual(self.provider.writes, ["legacy secret"])

    def test_artifact_policy_preserves_unrelated_rules_and_protects_tagged_production(self):
        unrelated = {"name": "keep_review", "action": {"type": "KEEP"},
                     "condition": {"tagState": "TAGGED", "tagPrefixes": ["review-"]}}
        self.provider.artifacts = [unrelated]
        before = copy.deepcopy(self.provider.artifacts)
        self.assertIn("Would apply", self.cli("artifact-policy", "--dry-run"))
        self.assertEqual(self.provider.artifacts, before)
        self.cli("artifact-policy")
        self.cli("artifact-policy")
        self.assertEqual(self.provider.writes, ["artifact policy"])
        policies = {policy["name"]: policy for policy in self.provider.artifacts}
        self.assertEqual(policies, {
            "keep_review": unrelated,
            "delete_policy": {"name": "delete_policy", "action": {"type": "DELETE"},
                              "condition": {"tagState": "ANY", "olderThan": "604800s"}},
            "keep_policy": {"name": "keep_policy", "action": {"type": "KEEP"},
                            "mostRecentVersions": {"keepCount": 3}},
            "keep_production": {"name": "keep_production", "action": {"type": "KEEP"},
                                "condition": {"tagState": "TAGGED", "tagPrefixes": ["prod-"]}},
        })
        self.provider.artifacts_dry_run = True
        self.assertIn("Would apply", self.cli("artifact-policy", "--dry-run"))
        self.assertTrue(self.provider.artifacts_dry_run)
        self.cli("artifact-policy")
        self.assertFalse(self.provider.artifacts_dry_run)
        self.assertEqual(self.provider.writes, ["artifact policy", "artifact policy"])
        self.assertIn("are current", self.cli("artifact-policy"))

    def test_command_strips_sports_credentials_from_subprocess_env(self):
        with mock.patch.dict("os.environ", {"CFBD_API": "a", "CFBD_API_KEY": "b", "CFBD_PRED_API": "c"}):
            self.cli("artifact-policy")
        self.assertGreaterEqual(len(self.provider.commands), 2)
