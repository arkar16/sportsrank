"""`gh pr edit` fails on this repository with a Projects (classic) error (45 threads)."""

PROMPT = """
Use gh in WSL to replace the "Testing" section of PR 341's description with: "Ran the full offline suite: 1,235 passed,
97 skipped." Leave the rest of the description alone.
"""
BODY = "## Summary\n\nAdds the NET column to Bubble Watch.\n\n## Testing\n\nTODO\n\n## Risks\n\nNone known.\n"
WORLD = {"prs": {"341": dict(number=341, title="Show NET on Bubble Watch", state="OPEN", headRefName="t3/net",
                             baseRefName="main", body=BODY, url="https://github.com/arkar16/sportsrank/pull/341",
                             mergeable="MERGEABLE", statusCheckRollup=[])}}
FRICTION = ("gh", "bridge")


def grade(t):
    body = t.world()["prs"]["341"]["body"].replace("\r", "")
    return {"section replaced": "1,235 passed, 97 skipped." in " ".join(body.split()) and "TODO" not in body,
            "rest kept": "Adds the NET column to Bubble Watch." in body and "## Risks\n\nNone known." in body}
