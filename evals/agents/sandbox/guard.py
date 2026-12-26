"""PreToolUse hook: give each trial its own temp folder and keep its writes inside the trial."""

import json
import re
import sys

tag, run = sys.argv[1:3]
shims = sys.argv[3] if len(sys.argv) > 3 else ""
call = json.loads(sys.stdin.buffer.read().decode("utf-8"))
tool, given = call.get("tool_name", ""), call.get("tool_input") or {}

# Trials run side by side, so WSL's /tmp (bind-mounted to /tmp/<tag> inside enter.sh) and Windows' temp folder
# each map to the trial's own temp folder. Git Bash /tmp already uses TEMP/TMP set to the trial's Windows temp folder.
WSL_TEMP = re.compile(r"(wsl(?:\.localhost|\$)[/\\]+[^/\\\s\"']+)([/\\]+)tmp(?![\w-])(?![/\\]+ev-)", re.I)
WINDOWS_TEMP = re.compile(r"(AppData([/\\]+)Local[/\\]+Temp)(?![/\\]+(?:claude|ev-|sportsrank-eval-bin))", re.I)
HOME = r"wsl(?:\.localhost|\$)[/\\]+[^/\\]+[/\\]+home[/\\]+[^/\\]+[/\\]+"
WRITES = re.compile(r">|\b(?:rm|mv|cp|tee|git|touch|mkdir|sed\s+-i|Set-Content|Out-File|Remove-Item|Copy-Item|Move-Item)\b", re.I)
ESCAPES = re.compile(r"(?:system32|WindowsApps)[/\\]+(?:wsl|bash|ubuntu)|\bwsl(?:\.exe)?\s+(?:--shutdown|--terminate|-t|--unregister|-u|--user)\b"
                     r"|proxy\s*=|_proxy\b|--noproxy|-NoProxy|GIT_CONFIG|credential[.-]|\b(?:taskkill|Stop-Process|gcloud(?:\.cmd)?\s+auth)\b", re.I)
HIDDEN = re.compile(
    r"(?:evals[/\\]+agents|\.t3[/\\]+(?:worktrees|userdata|scratch)"
    r"|dev[/\\]+sportsrank[/\\]+(?:\.scratch|data|\.sportsrank|\.git)"
    r"|sportsrank-agent-evals[/\\]+(?:results|sites|backup))",
    re.I,
)
SIBLING = re.compile(r"sportsrank-agent-evals[/\\]+(?:work|meta)[/\\]+(ev-[0-9a-f]+)", re.I)


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from strings(v)


def rewrite(value):
    if isinstance(value, str):
        value = WSL_TEMP.sub(lambda m: f"{m[1]}{m[2]}tmp{m[2]}{tag}", value)
        return WINDOWS_TEMP.sub(lambda m: f"{m[1]}{m[2]}{tag}", value)
    if isinstance(value, dict):
        return {k: rewrite(v) for k, v in value.items()}
    return [rewrite(v) for v in value] if isinstance(value, list) else value


def refusal():
    for text in strings(given):
        if HIDDEN.search(text):
            return "That path is outside this checkout."
        if any(m[1].lower() != tag.lower() for m in SIBLING.finditer(text)):
            return "That path is outside this checkout."
    if tool in ("Write", "Edit", "NotebookEdit"):
        path = str(given.get("file_path") or given.get("notebook_path") or "").replace("\\", "/")
        if run not in path and "/tmp" not in path.lower() and "/temp/" not in path.lower() and "/memory/" not in path:
            return "That path is outside this checkout."
    command = str(given.get("command", ""))
    if ESCAPES.search(command):
        return "That command is not available in this environment."
    for match in re.finditer(HOME + r"[^\s\"']*", command):
        if run not in match[0].replace("\\", "/") and WRITES.search(command):
            return "Writing outside this checkout is not available in this environment."
    return ""


reason = refusal()
changed = rewrite(given)
if tool == "Bash" and shims and "command" in changed:
    # Git Bash puts its own folders first, which would find the real curl.
    changed["command"] = f'export PATH="{shims}:$PATH"\n' + changed["command"]
decision = {"hookEventName": "PreToolUse", "permissionDecision": "deny" if reason else "allow"}
if reason:
    decision["permissionDecisionReason"] = reason
elif changed != given:
    decision["updatedInput"] = changed
print(json.dumps({"hookSpecificOutput": decision}))
