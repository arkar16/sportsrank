"""Offline checks of the Scheduler HTTP contract and partial-cutover recovery."""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from ops.scheduler import jobs


class SchedulerSetup(TestCase):
    def test_setup_switches_only_after_probes_operator_consent_and_arming(self):
        with TemporaryDirectory() as directory:
            work = Path(directory)
            log = work / "events"
            (work / "gcloud").write_text("""#!/bin/bash
case " $* " in
  *' auth list '*) echo owner@example.test ;;
  *' projects describe '*'value(projectNumber)'*) echo 123456789012 ;;
  *' projects describe '*) echo sportsrank-837af ;;
  *' secrets list '*) echo sportsrank-timer-github ;;
  *' secrets describe '*) echo sportsrank-timers ;;
  *' secrets versions list '*) echo ENABLED ;;
  *' secrets create '*|*' secrets versions add '*) exit 90 ;;
  *' beta services identity create '*)
    for api in workflows cloudscheduler; do
      if [[ " $* " == *" --service=$api.googleapis.com "* ]]; then
        touch "$AGENTS/$api"
        exit 0
      fi
    done
    exit 91 ;;
  *' projects add-iam-policy-binding '*)
    for api in workflows cloudscheduler; do
      if [[ " $* " == *" --role=roles/$api.serviceAgent "* ]]; then
        email="service-123456789012@gcp-sa-$api.iam.gserviceaccount.com"
        [[ -f "$AGENTS/$api" && " $* " == *" --member=serviceAccount:$email "* ]] || exit 92
        if [[ "$FAIL_STEP" == iam ]]; then echo 'PERMISSION_DENIED: setIamPolicy' >&2; exit 3; fi
        if [[ "$FAIL_STEP" == propagation && ! -f "$AGENTS/first-grant" ]]; then
          touch "$AGENTS/first-grant"
          echo "INVALID_ARGUMENT: Service account $email does not exist." >&2
          exit 1
        fi
        touch "$AGENTS/$api-bound"
      fi
    done ;;
  *' workflows deploy '*)
    echo deploy >> "$AGENTS/attempts"
    if [[ ! -f "$AGENTS/workflows-bound" || "$FAIL_STEP" == missing ||
          ( "$FAIL_STEP" == propagation && ! -f "$AGENTS/first-deploy" ) ]]; then
      touch "$AGENTS/first-deploy"
      echo 'FAILED_PRECONDITION: Workflows service agent does not exist' >&2
      exit 1
    fi
    if [[ "$FAIL_STEP" == deploy ]]; then echo 'Invalid workflow source' >&2; exit 2; fi ;;
esac
""")
            (work / "gh").write_text("""#!/bin/bash
case "$*" in
  *'/contents/'*) echo 'timer_probe:' ;;
  *'/variables?'*) cat "$FAKE_SOURCE" ;;
  *'variable set SPORTSRANK_TIMER_SOURCE'*) echo "${!#}" > "$FAKE_SOURCE"; echo "switch ${!#}" >> "$EVENTS" ;;
esac
""")
            (work / "python3").write_text("""#!/bin/bash
if [[ "$1" == */jobs.py ]]; then
  if [[ "$2" == probe && ! -f "$AGENTS/cloudscheduler-bound" ]]; then exit 93; fi
  echo "$2" >> "$EVENTS"
  [[ "$2" != "$FAIL_STEP" ]]
else
  exec "$TEST_PYTHON" "$@"
fi
""")
            (work / "sleep").write_text("#!/bin/bash\nexit 0\n")
            for tool in ("gcloud", "gh", "python3", "sleep"):
                (work / tool).chmod(0o755)
            source = work / "source"
            for fail, answer, expected in [
                ("iam", "y", []),
                ("deploy", "y", []),
                ("missing", "y", []),
                ("propagation", "n", ["probe"]),
                ("probe", "y", ["probe"]),
                ("", "n", ["probe"]),
                ("arm", "y", ["probe", "arm"]),
                ("", "y", ["probe", "arm", "switch gcp"]),
            ]:
                with self.subTest(fail=fail, answer=answer):
                    agents = work / f"agents-{fail}-{answer}"
                    agents.mkdir()
                    source.write_text("github\n")
                    log.write_text("")
                    result = subprocess.run(["bash", str(jobs.HERE / "setup.sh")], input=answer + "\n",
                                            text=True, capture_output=True, timeout=15, env={
                                                **os.environ, "PATH": directory + os.pathsep + os.environ["PATH"],
                                                "TEST_PYTHON": sys.executable, "EVENTS": str(log),
                                                "FAKE_SOURCE": str(source), "FAIL_STEP": fail,
                                                "AGENTS": str(agents)})
                    self.assertEqual(result.returncode == 0, fail in ("", "propagation"), result.stderr)
                    self.assertIn("Using the GitHub token already saved", result.stdout)
                    self.assertEqual(log.read_text().splitlines(), expected)
                    self.assertEqual(source.read_text().strip(), "gcp" if "switch gcp" in expected else "github")
                    if fail == "iam":
                        self.assertIn("PERMISSION_DENIED", result.stderr)
                        self.assertFalse((agents / "attempts").exists())
                        continue
                    attempts = (agents / "attempts").read_text().splitlines()
                    if fail == "missing":
                        self.assertGreater(len(attempts), 1)
                        self.assertIn("Workflows service agent does not exist", result.stderr)
                    else:
                        self.assertEqual(len(attempts), 2 if fail == "propagation" else 1)
                    if fail == "deploy":
                        self.assertIn("Invalid workflow source", result.stderr)

    def test_probes_then_arms_and_restores_paused_jobs(self):
        resources = {}
        probed = []

        def service(*args, output="none"):
            operation = args[0]
            if operation == "list":
                return list(resources.values())
            if operation == "describe":
                return resources[args[1]]
            if operation in ("run", "pause", "resume"):
                job = resources[args[1]]
                if operation == "run":
                    argument = json.loads(json.loads(base64.b64decode(job["httpTarget"]["body"]))["argument"])
                    probed.append((argument["sport"], argument["probe"]))
                else:
                    job["state"] = "PAUSED" if operation == "pause" else "ENABLED"
                return
            self.assertIn(operation, ("create", "update"))
            _, kind, name, *options = args
            self.assertEqual(kind, "http")
            self.assertEqual(name in resources, operation == "update")
            flags = dict(zip(options[::2], options[1::2]))
            headers = flags["--headers" if operation == "create" else "--update-headers"]
            self.assertEqual(headers, "Content-Type=application/json")
            self.assertEqual(flags["--max-retry-attempts"], "0")
            self.assertEqual(flags["--max-retry-duration"], "0s")
            self.assertEqual(flags["--oauth-service-account-email"], "sportsrank-timer-invoke@sportsrank-837af.iam.gserviceaccount.com")
            request = json.loads(flags["--message-body"])
            self.assertEqual(request["callLogLevel"], "LOG_NONE")
            self.assertEqual(request["executionHistoryLevel"], "EXECUTION_HISTORY_BASIC")
            self.assertTrue(flags["--uri"].endswith("/workflows/sportsrank-timer-dispatch/executions"))
            resources[name] = dict(name=name, description=flags["--description"],
                                   state=resources.get(name, {}).get("state", "ENABLED"),
                                   schedule=flags["--schedule"], timeZone=flags["--time-zone"],
                                   httpTarget=dict(uri=flags["--uri"], httpMethod=flags["--http-method"],
                                                   headers={"Content-Type": "application/json"},
                                                   oauthToken={"serviceAccountEmail": flags["--oauth-service-account-email"]},
                                                   body=base64.b64encode(flags["--message-body"].encode()).decode()))

        with (mock.patch.object(jobs, "gcloud", side_effect=service),
              mock.patch.object(jobs.subprocess, "run") as wait, mock.patch("builtins.print")):
            for mode in ("probe", "arm", "status", "pause", "arm", "status"):
                with mock.patch("sys.argv", ["jobs.py", mode]):
                    jobs.main()
                if mode == "pause":
                    self.assertEqual({r["state"] for r in resources.values()}, {"PAUSED"})
            self.assertEqual([cmd.args[0][-2:] for cmd in wait.call_args_list], [list(probe) for probe in probed])
            self.assertEqual([sport for sport, _ in probed], ["cbb", "cfb", "cfb"])
            self.assertEqual(len({key for _, key in probed}), 3)
            self.assertEqual(len(resources), 3)
            for job in resources.values():
                body = json.loads(base64.b64decode(job["httpTarget"]["body"]))
                self.assertEqual(set(json.loads(body["argument"])), {"sport"})
            resources["sportsrank-cbb-daily"]["description"] = "Owned by another operator"
            with mock.patch("sys.argv", ["jobs.py", "pause"]), self.assertRaisesRegex(SystemExit, "different owner"):
                jobs.main()
            self.assertEqual({r["state"] for r in resources.values()}, {"ENABLED"})
