"""The CI check reports on each PR without gating direct publication."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]


def _parse_jobs(workflow: str) -> dict[str, tuple[str, list[str]]]:
    """Split a GitHub Actions workflow into {job_id: (job_header, [step_blocks])}."""
    jobs_match = re.search(r"(?m)^jobs:\s*$", workflow)
    if not jobs_match:
        raise AssertionError("Workflow has no jobs: section")
    body = workflow[jobs_match.end():]
    job_starts = list(re.finditer(r"(?m)^  ([A-Za-z0-9_-]+):\s*$", body))
    jobs: dict[str, tuple[str, list[str]]] = {}
    for idx, match in enumerate(job_starts):
        name = match.group(1)
        end = job_starts[idx + 1].start() if idx + 1 < len(job_starts) else len(body)
        block = body[match.end():end]
        steps_match = re.search(r"(?m)^    steps:\s*$", block)
        if not steps_match:
            jobs[name] = (block, [])
            continue
        header = block[:steps_match.start()]
        steps_body = block[steps_match.end():]
        step_starts = list(re.finditer(r"(?m)^      - ", steps_body))
        steps = [
            steps_body[s.start():(step_starts[i + 1].start() if i + 1 < len(step_starts) else len(steps_body))]
            for i, s in enumerate(step_starts)
        ]
        jobs[name] = (header, steps)
    return jobs


def _assert_unconditional_test_steps(test: unittest.TestCase, workflow: str) -> None:
    jobs = _parse_jobs(workflow)
    test.assertIn("checks", jobs)
    test.assertIn("public-assets", jobs)
    test.assertNotRegex(workflow, r"(?m)^    if:")

    for job_name, (header, steps) in jobs.items():
        test.assertNotRegex(header, r"(?m)^\s+if:", f"Job {job_name!r} must not be conditional")
        test.assertNotRegex(header, r"(?m)^\s+continue-on-error:\s*true\b", f"Job {job_name!r} must not ignore errors")
        for step in steps:
            if any(token in step for token in ("-m unittest", "-m scripts.run_tests", "check_checkout.py", "verify:hosting", "compileall")):
                test.assertNotRegex(step, r"(?m)^\s+if:", f"Check step in {job_name!r} must not be conditional")
                test.assertNotRegex(step, r"(?m)^\s+continue-on-error:\s*true\b", f"Check step in {job_name!r} must not ignore errors")

    _, check_steps = jobs["checks"]
    run_tests_steps = [s for s in check_steps if "-m scripts.run_tests" in s]
    test.assertEqual(len(run_tests_steps), 1, "Expected exactly one unconditional scripts.run_tests step in checks")
    test.assertIn('--shard "${{ matrix.shard }}"', run_tests_steps[0])

    _, asset_steps = jobs["public-assets"]
    for required in (
        "-m compileall -q cfb cbb web tools scripts tests",
        "scripts/check_checkout.py --tree-only",
        "npm run verify:hosting",
        "-m unittest tests.test_web_site.WebSiteTests.test_frozen_legacy_manifest_resolves_every_historical_html_path",
    ):
        matches = [s for s in asset_steps if required in s]
        test.assertEqual(len(matches), 1, f"Expected unconditional step containing {required!r} in public-assets")


class CIRoutingTests(unittest.TestCase):
    def test_workflow_reports_every_pr_without_duplicate_branch_pushes(self):
        workflow = (ROOT / ".github/workflows/portable-checks.yml").read_text()
        self.assertRegex(workflow, r"push:\s+branches: \[main\]\s+pull_request:")
        self.assertNotIn("paths-ignore:", workflow)
        self.assertNotIn("paths:", workflow)
        self.assertIn("name: Run locked offline checks", workflow)
        self.assertIn("cancel-in-progress: true", workflow)
        self.assertIn("github.event.pull_request.number || github.ref", workflow)
        self.assertNotIn("cfb.public_site verify", workflow)
        self.assertNotIn("scripts.ci_scope", workflow)
        self.assertNotIn("npm ci", workflow)
        self.assertNotIn("setup-node", workflow)
        shards = re.search(r"shard: \[(.+)\]", workflow)[1].replace('"', "").split(", ")
        self.assertEqual(shards, [f"{index}/{len(shards)}" for index in range(1, len(shards) + 1)])
        self.assertIn("fail-fast: false", workflow)
        _assert_unconditional_test_steps(self, workflow)

    def test_guard_catches_conditional_or_deleted_test_steps(self):
        workflow = (ROOT / ".github/workflows/portable-checks.yml").read_text()
        mutations = {
            "conditional_run_tests_step": workflow.replace(
                "      - name: Run the offline Python suite\n",
                "      - name: Run the offline Python suite\n        if: false\n",
            ),
            "deleted_run_tests_step": workflow.replace("-m scripts.run_tests", "-m true"),
            "conditional_unittest_step": workflow.replace(
                "      - name: Verify public assets and the full historical redirect manifest\n",
                "      - name: Verify public assets and the full historical redirect manifest\n        if: github.ref == 'refs/heads/main'\n",
            ),
            "deleted_unittest_step": workflow.replace(
                "          uv run --locked python -m unittest tests.test_web_site.WebSiteTests.test_frozen_legacy_manifest_resolves_every_historical_html_path -v\n",
                "",
            ),
            "conditional_job": workflow.replace(
                "  public-assets:\n",
                "  public-assets:\n    if: false\n",
            ),
        }
        for label, mutated in mutations.items():
            with self.subTest(mutation=label):
                self.assertNotEqual(mutated, workflow, label)
                with self.assertRaises(AssertionError, msg=f"Guard failed to catch {label}"):
                    _assert_unconditional_test_steps(self, mutated)
