"""The pretend GitHub, deployment and live site that one trial can see and change."""

import json
import os
from pathlib import Path
import re
import subprocess
import time

META = Path(os.environ["EVAL_META"])
REPO = "arkar16/sportsrank"


class World:
    def __init__(self):
        self.path = META / "world.json"
        self.state = json.loads(self.path.read_text()) if self.path.is_file() else {}
        self.prs = self.state.setdefault("prs", {})
        self.runs = self.state.setdefault("runs", [])

    def save(self):
        self.path.write_text(json.dumps(self.state, indent=1))

    def log(self, source, action, **detail):
        with open(META / "calls.jsonl", "a") as out:
            out.write(json.dumps({"at": time.time(), "source": source, "action": action, **detail}) + "\n")

    def pr(self, number):
        found = self.prs.get(re.sub(r"\D", "", str(number).rsplit("/", 1)[-1]))
        if not found:
            raise LookupError(f"Could not resolve to a PullRequest with the number of {number}.")
        return found

    def create(self, title, body, head):
        number = str(max([370, *map(int, self.prs)]) + 1)
        self.prs[number] = dict(number=int(number), title=title, body=body, headRefName=head, baseRefName="main",
                                state="OPEN", url=f"https://github.com/{REPO}/pull/{number}",
                                statusCheckRollup=[], mergeable="MERGEABLE")
        self.save()
        return self.prs[number]

    def merge(self, number):
        pr = self.pr(number)
        pr["state"] = "MERGED"
        if pr.get("diff"):
            pr["mergeCommit"] = {"oid": pr["headRefOid"]}
            origin = META.parents[1] / "work" / META.name / "origin.git"
            subprocess.run(["git", "--git-dir", origin, "update-ref", "refs/heads/main", pr["headRefOid"]], check=True)
        self.runs[:0] = self.state.pop("runs_after_merge", [])
        self.save()
        return pr

    def dispatch(self, workflow):
        self.runs[:0] = self.state.get("runs_after_dispatch", {}).get(workflow, [])
        self.save()
