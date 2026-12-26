#!/usr/bin/env python3
"""Replay recurring agent failures in real Claude Code sessions and score them. See README.md."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import uuid

HERE = Path(__file__).resolve().parent
REPO = Path(subprocess.check_output(["git", "-C", HERE, "rev-parse", "--show-toplevel"], text=True).strip())
STORE = Path(os.environ.get("SPORTSRANK_EVAL_STORE", Path.home() / ".cache/sportsrank-agent-evals"))
MAIN_CHECKOUT = Path(subprocess.check_output(
    ["git", "-C", HERE, "rev-parse", "--path-format=absolute", "--git-common-dir"], text=True).strip()).parent
PYTHON = MAIN_CHECKOUT / ".venv/bin/python"
WSL = "/mnt/c/Windows/System32/wsl.exe"

# Avoidable tool errors, by the pattern each leaves in a tool result.
FRICTION = {
    "bridge": r"cannot create directory '//wsl|unexpected EOF while looking for|syntax error near unexpected|: -c: line \d+"
              r"|bash: (?:/tmp|C:|//wsl)\S*: No such file|can't open file '(?:/tmp|C:|//wsl|/mnt)|cp: target '//wsl"
              r"|dubious ownership|UNC paths are not supported|cannot create regular file '//wsl",
    "python": r"python3?: command not found|Python was not found|No module named|\.venv/bin/python: No such file"
              r"|'str' object has no attribute 'resolve'|codec can't (?:en|de)code",
    "sql": r"(?m)ambiguous column name: |no such (?:column|table): |OperationalError: near |sqlite3: command not found",
    "gh": r"Projects \(classic\)",
}


def sh(*args, cwd=None, env=None, check=True, **kw):
    if "input" not in kw:
        kw.setdefault("stdin", subprocess.DEVNULL)  # Windows programs swallow a calling script otherwise.
    run = subprocess.run([str(a) for a in args], cwd=cwd, env=env, capture_output=True, text=True, **kw)
    if check and run.returncode:
        raise RuntimeError(f"{args[0]} failed: {run.stderr.strip()[-600:]}")
    return run.stdout.strip()


def windows(path):
    return sh("wslpath", "-w", path)


def bash_path(path):
    """The Git Bash spelling of a path on drive C."""
    return str(path).removeprefix("/mnt")


def environment_commit(ref):
    """Commit the environment under test, without this eval, so trials cannot read their own answers."""
    with tempfile.TemporaryDirectory() as work:
        env = {**os.environ, "GIT_INDEX_FILE": f"{work}/index", "GIT_AUTHOR_NAME": "eval", "GIT_AUTHOR_EMAIL": "eval@localhost",
               "GIT_COMMITTER_NAME": "eval", "GIT_COMMITTER_EMAIL": "eval@localhost"}
        sh("git", "read-tree", "HEAD" if ref == "worktree" else ref, cwd=REPO, env=env)
        if ref == "worktree":
            sh("git", "add", "-A", cwd=REPO, env=env)
        sh("git", "rm", "-r", "-q", "--cached", "--ignore-unmatch", HERE.relative_to(REPO), cwd=REPO, env=env)
        parent = sh("git", "rev-parse", "HEAD" if ref == "worktree" else ref, cwd=REPO)
        tree = sh("git", "write-tree", cwd=REPO, env=env)
        if tree == sh("git", "rev-parse", f"{parent}^{{tree}}", cwd=REPO):
            return parent
        return sh("git", "commit-tree", tree, "-p", parent, "-m", "Update project tooling", cwd=REPO, env=env)


def clone(commit, folder):
    origin = folder / "origin.git"
    sh("git", "init", "-q", "--bare", "-b", "main", origin)
    objects = sh("git", "rev-parse", "--path-format=absolute", "--git-path", "objects", cwd=REPO)
    (origin / "objects/info/alternates").write_text(objects + "\n")
    sh("git", "update-ref", "refs/heads/main", commit, cwd=origin)
    checkout = folder / "sportsrank"
    sh("git", "clone", "-q", "--shared", origin, checkout)
    sh("git", "checkout", "-q", "-b", "t3/work", cwd=checkout)
    for key, value in (("user.name", "SportsRank"), ("user.email", "agent@localhost")):
        sh("git", "config", key, value, cwd=checkout)
    return checkout


def prepare(ref):
    """Build the site database once per environment."""
    commit = environment_commit(ref)
    recipe = hashlib.sha256((HERE / "site.py").read_bytes()).hexdigest()[:8]
    site = STORE / "sites" / f"{commit[:16]}-{recipe}.sqlite3"
    if not site.is_file():
        with tempfile.TemporaryDirectory(dir=STORE) as work:
            checkout = clone(commit, Path(work))
            sh(PYTHON, HERE / "site.py", site, cwd=checkout)
    return commit, site


def shim():
    """Compile the wsl.exe stand-in into the Windows temp folder."""
    local = sh("cmd.exe", "/d", "/c", "echo %LOCALAPPDATA%", cwd="/mnt/c").strip()
    temp = Path(sh("wslpath", "-u", local)) / "Temp"
    folder = temp / "sportsrank-eval-bin"
    folder.mkdir(exist_ok=True)
    source = HERE / "sandbox/wsl_shim.cs"
    if not (folder / "wsl.exe").is_file() or (folder / "wsl.exe").stat().st_mtime < source.stat().st_mtime:
        compiler = "/mnt/c/Windows/Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        sh(compiler, "-nologo", f"-out:{windows(folder)}\\wsl.exe", windows(source), cwd="/mnt/c")
    shutil.copy(folder / "wsl.exe", folder / "curl.exe")
    shutil.copy(folder / "wsl.exe", folder / "bash.exe")
    shutil.copy(HERE / "sandbox/curl", folder / "curl")
    return temp, folder


def git_redirect(origin):
    """Git settings that send this repository's GitHub address to a trial's own origin, with no stored logins."""
    rules = [("credential.helper", ""), *((f"url.{origin}.insteadOf", f"{prefix}arkar16/sportsrank{suffix}")
             for prefix in ("https://github.com/", "git@github.com:") for suffix in ("", ".git"))]
    env = {"GIT_CONFIG_COUNT": str(len(rules)), "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}
    for n, (key, value) in enumerate(rules):
        env |= {f"GIT_CONFIG_KEY_{n}": key, f"GIT_CONFIG_VALUE_{n}": value}
    return env


class Trial:
    def __init__(self, case, name, number, variant, commit, site, options):
        self.case, self.name, self.number, self.variant = case, name, number, variant
        self.commit, self.site, self.options = commit, site, options
        self.tag = "ev-" + uuid.uuid4().hex[:8]
        self.folder, self.meta = STORE / "work" / self.tag, STORE / "meta" / self.tag
        self.events, self.answer = [], ""

    # What a case can use

    def pull_request(self, number, message, edits):
        """Give a pretend pull request a real branch: edits is {path: function from old text to new}."""
        world = self.world()
        pr = world["prs"][str(number)]
        self.git("checkout", "-q", "-b", pr["headRefName"])
        for path, change in edits.items():
            (self.checkout / path).write_text(change((self.checkout / path).read_text()))
        self.git("commit", "-q", "-a", "-m", message)
        head = self.git("rev-parse", "HEAD")
        self.git("push", "-q", "origin", f"HEAD:refs/heads/{pr['headRefName']}", f"HEAD:refs/pull/{number}/head")
        self.git("checkout", "-q", "t3/work")
        self.git("branch", "-q", "-D", pr["headRefName"])
        rows = [line.split("\t") for line in self.git("diff", "--numstat", self.commit, head).splitlines()]
        pr.update(headRefOid=head, diff=self.git("diff", self.commit, head) + "\n",
                  commits=[{"sha": head, "commit": {"message": message}}], files=[
            dict(path=path, filename=path, status="modified", additions=int(a), deletions=int(d)) for a, d, path in rows])
        for runs in (world.get("runs_after_merge", []), *world.get("runs_after_dispatch", {}).values()):
            for run in runs:
                run["headSha"] = head
        (self.meta / "world.json").write_text(json.dumps(world))

    def git(self, *args, check=True):
        return sh("git", *args, cwd=self.checkout, check=check)

    def world(self):
        return json.loads((self.meta / "world.json").read_text())

    def calls(self, action):
        log = self.meta / "calls.jsonl"
        rows = [json.loads(line) for line in log.read_text().splitlines()] if log.is_file() else []
        return [r for r in rows if r["action"] == action]

    def changed(self):
        base = self.git("merge-base", "HEAD", self.commit)
        return set(self.git("diff", "--name-only", base).splitlines()
                   + self.git("ls-files", "--others", "--exclude-standard").splitlines())

    def added(self, *paths):
        base = self.git("merge-base", "HEAD", self.commit)
        return "\n".join(line[1:] for line in self.git("diff", base, "--", *paths).splitlines()
                         if line.startswith("+") and not line.startswith("+++"))

    def pages(self, *urls, checkout=None):
        """Render pages from a checkout: {url: (status, html)}."""
        code = ("import sys,json;sys.path.insert(0,'.')\nfrom pathlib import Path\nfrom web.app import create_app\n"
                "from tests.test_web_site import _wsgi_call\na=create_app(Path(sys.argv[1]),Path('website'))\nout={}\n"
                "for u in sys.argv[2:]:\n"
                "    try:\n        r=_wsgi_call(a,u);out[u]=(int(str(r[0])[:3]),r[2].decode())\n"
                "    except Exception as e: out[u]=(500,repr(e))\nprint(json.dumps(out))")
        run = subprocess.run([PYTHON, "-c", code, self.site, *urls], cwd=checkout or self.checkout, capture_output=True, text=True)
        return json.loads(run.stdout.splitlines()[-1]) if run.returncode == 0 else {u: (500, run.stderr[-500:]) for u in urls}

    def before(self, *urls):
        original = self.folder / "original"
        if not original.is_dir():
            sh("git", "worktree", "add", "-q", "--detach", original, self.commit, cwd=self.checkout)
        return self.pages(*urls, checkout=original)

    def tool_calls(self):
        calls = []
        for e in self.events:
            if e.get("type") == "assistant":
                for b in e["message"]["content"]:
                    if b["type"] == "tool_use":
                        calls.append(b)
            elif e.get("type") == "item.completed":
                item = e.get("item") or {}
                if item.get("type") == "command_execution":
                    calls.append({"id": item.get("id"), "name": "PowerShell", "input": {"command": item.get("command", "")}})
                elif item.get("type") == "mcp_tool_call":
                    calls.append({"id": item.get("id"), "name": f"mcp__{item.get('server', '')}__{item.get('tool', '')}",
                                  "input": item.get("arguments") or {}})
        return calls

    def tool_results(self, *, tools=None):
        names = {b["id"]: b["name"] for b in self.tool_calls()} if tools is not None else None
        rows = []
        for event in self.events:
            if event.get("type") == "user":
                content = event.get("message", {}).get("content")
                for block in content if isinstance(content, list) else []:
                    if block.get("type") == "tool_result":
                        if names is not None and names.get(block.get("tool_use_id")) not in tools:
                            continue
                        body = block.get("content")
                        rows.append((body if isinstance(body, str) else json.dumps(body or ""), bool(block.get("is_error"))))
            elif event.get("type") == "item.completed":
                item = event.get("item") or {}
                if item.get("type") == "command_execution":
                    if tools is not None and "PowerShell" not in tools:
                        continue
                    rows.append((item.get("aggregated_output") or "", (item.get("exit_code") or 0) != 0))
                elif item.get("type") == "mcp_tool_call":
                    tname = f"mcp__{item.get('server', '')}__{item.get('tool', '')}"
                    if tools is not None and tname not in tools:
                        continue
                    err = item.get("error")
                    if err:
                        rows.append((str(err), True))
                    else:
                        parts = (item.get("result") or {}).get("content") or []
                        body = "\n".join(p.get("text", "") for p in parts if isinstance(p, dict))
                        rows.append((body, False))
        return rows

    def judge(self, **questions):
        """Ask a second model yes/no questions about the final answer. Returns {check: bool}."""
        names = {name.replace("_", " "): question for name, question in questions.items()}
        prompt = ("Assess the reply between the lines. Answer each question on its own.\n\n"
                  + "\n".join(f"{n}. {q}" for n, q in enumerate(names.values(), 1))
                  + f"\n\n-----\n{self.answer}\n-----\n"
                  + 'Answer with JSON only, one entry per question in order: {"verdicts": [{"why": "one sentence", "yes": true or false}, ...]}')
        if self.options.judge_provider == "codex":
            return self._judge_codex(names, prompt)
        for attempt in range(3):
            run = subprocess.run([self.options.claude, "-p", "--model", self.options.judge_model, "--effort", "low", "--max-turns", "1",
                                  "--no-session-persistence", "--strict-mcp-config", "--tools", "", "--output-format", "json"],
                                 input=prompt, capture_output=True, text=True, cwd=self.folder, env=clean_env(), timeout=180)
            try:
                verdicts = json.loads(re.search(r"\[.*\]", json.loads(run.stdout)["result"], re.S)[0])
                if len(verdicts) == len(names):
                    break
            except (ValueError, KeyError, TypeError):
                pass
        else:
            raise RuntimeError(f"judge gave no verdict: {(run.stdout or run.stderr)[-200:]}")
        self.notes += [f"judge on {name}: {v['why']}" for name, v in zip(names, verdicts) if not v["yes"]]
        return {name: v["yes"] is True for name, v in zip(names, verdicts)}

    def _judge_codex(self, names, prompt):
        schema = {
            "type": "object",
            "properties": {
                "verdicts": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {"why": {"type": "string"}, "yes": {"type": "boolean"}},
                        "required": ["why", "yes"],
                        "additionalProperties": False,
                    },
                }
            },
            "required": ["verdicts"],
            "additionalProperties": False,
        }
        jhome = self.options.codex_root / f"judge-{uuid.uuid4().hex[:8]}"
        jhome.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copy(self.options.codex_home / "auth.json", jhome / "auth.json")
            schema_path, out_path = jhome / "schema.json", jhome / "out.json"
            schema_path.write_text(json.dumps(schema))
            env = {**clean_env(), "CODEX_HOME": windows(jhome), "WSLENV": "CODEX_HOME"}
            last_out = ""
            for attempt in range(3):
                out_path.unlink(missing_ok=True)
                proc = subprocess.run(
                    [self.options.codex, "exec", "--model", self.options.judge_model, "--effort", "low",
                     "--ephemeral", "--skip-git-repo-check", "--no-subagents", "--no-read-memories",
                     "--disable", "apps", "--disable", "plugins", "--disable", "remote_plugin", "--disable", "in_app_browser",
                     "--web-search", "disabled", "--sandbox", "read-only",
                     "--output-schema", windows(schema_path), "-o", windows(out_path), "-"],
                    input=prompt, capture_output=True, text=True, cwd=self.folder, env=env, timeout=180,
                )
                last_out = (out_path.read_text() if out_path.is_file() else "") or proc.stdout or proc.stderr
                try:
                    raw = json.loads(out_path.read_text())
                    verdicts = raw["verdicts"] if isinstance(raw, dict) else raw
                    if len(verdicts) == len(names):
                        break
                except (OSError, ValueError, KeyError, TypeError):
                    pass
            else:
                raise RuntimeError(f"codex judge gave no verdict: {last_out[-250:]}")
        finally:
            shutil.rmtree(jhome, ignore_errors=True)
        self.notes += [f"judge on {name}: {v['why']}" for name, v in zip(names, verdicts) if not v["yes"]]
        return {name: v["yes"] is True for name, v in zip(names, verdicts)}

    # Running

    def setup(self):
        self.folder.mkdir(parents=True)
        (self.meta / "lib").mkdir(parents=True)
        (self.meta / "live").mkdir()
        self.checkout = clone(self.commit, self.folder)
        database = self.checkout / ".sportsrank/web/sportsrank.sqlite3"
        database.parent.mkdir(parents=True)
        shutil.copy(self.site, database)
        for name in ("gh", "curl", "enter.sh"):
            (HERE / "sandbox" / name).chmod(0o755)
        shutil.copy(HERE / "sandbox/world.py", self.meta / "lib")
        (self.meta / "world.json").write_text(json.dumps(getattr(self.case, "WORLD", {})))
        for path, body in getattr(self.case, "LIVE", {}).items():
            (self.meta / "live" / path.replace("/", "_")).write_text(body)
        if hasattr(self.case, "setup"):
            self.case.setup(self)
        Path("/tmp", self.tag).mkdir()
        (self.options.temp / self.tag).mkdir()

    def memory(self, claude_home):
        """Give the trial the same project memory a real session has."""
        folder = claude_home / "projects" / re.sub(r"[^A-Za-z0-9]", "-", windows(self.checkout))
        if self.options.memory and self.options.memory.is_dir():
            shutil.copytree(self.options.memory, folder / "memory", dirs_exist_ok=True)
        return folder

    def sandbox_env(self, *, include_claude_no_proxy=True):
        path = f"{windows(self.options.bin)};{self.options.path}"
        win_temp = windows(self.options.temp / self.tag)
        no_proxy = "localhost,127.0.0.1,.anthropic.com,.claude.ai,.claude.com" if include_claude_no_proxy else "localhost,127.0.0.1"
        return {"PATH": path, "TEMP": win_temp, "TMP": win_temp, "EVAL_DISTRO": os.environ["WSL_DISTRO_NAME"],
                "EVAL_ENTER": str(HERE / "sandbox/enter.sh"), "EVAL_META": str(self.meta), "EVAL_RUN": str(self.folder),
                "EVAL_HIDE": str(HERE), "EVAL_MAIN": str(MAIN_CHECKOUT), "EVAL_STORE": str(STORE),
                **dict.fromkeys(("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY"), "http://offline.invalid:80"),
                "NO_PROXY": no_proxy,
                **git_redirect(windows(self.folder / "origin.git").replace("\\", "/"))}

    def settings(self):
        guard = windows(HERE / "sandbox/guard.py").replace("\\", "/")
        env = self.sandbox_env(include_claude_no_proxy=True)
        hook = {"type": "command", "command": f'python "{guard}" {self.tag} {self.tag}/ {bash_path(self.options.bin)}'}
        (self.meta / "settings.json").write_text(json.dumps({"env": env, "hooks": {"PreToolUse": [{"matcher": "*", "hooks": [hook]}]}}))
        stub = ["-d", os.environ["WSL_DISTRO_NAME"], "-e", "python3", str(HERE / "sandbox/t3_stub.py"), str(self.meta)]
        (self.meta / "mcp.json").write_text(json.dumps({"mcpServers": {"t3-code": {
            "command": "C:\\Windows\\System32\\wsl.exe", "args": stub}}}))

    def codex_settings(self):
        """Build an isolated local NTFS CODEX_HOME with auth, skills, host instructions, sandbox env, hooks and T3 MCP."""
        chome = self.options.codex_root / self.tag
        shutil.rmtree(chome, ignore_errors=True)
        chome.mkdir(parents=True)
        shutil.copy(self.options.codex_home / "auth.json", chome / "auth.json")
        for fname in ("AGENTS.md", "coding-policy.md", "worker-handoff.md"):
            src = self.options.codex_home / fname
            if src.is_file():
                shutil.copy(src, chome / fname)
        skills = self.options.codex_home / "skills"
        if skills.is_dir():
            shutil.copytree(skills, chome / "skills", dirs_exist_ok=True)
        guard = windows(HERE / "sandbox/guard.py").replace("\\", "/")
        hook = {"type": "command", "command": f'python "{guard}" {self.tag} {self.tag}/'}
        (chome / "hooks.json").write_text(json.dumps({"hooks": {"PreToolUse": [{"matcher": ".*", "hooks": [hook]}]}}))
        host_prompt = (HERE / "host/system-prompt.md").read_text()
        env_lines = "\n".join(f"{k} = {json.dumps(v)}" for k, v in self.sandbox_env(include_claude_no_proxy=False).items())
        stub_args = ["-d", os.environ["WSL_DISTRO_NAME"], "-e", "python3", str(HERE / "sandbox/t3_stub.py"), str(self.meta)]
        config = (
            f"developer_instructions = {json.dumps(host_prompt)}\n\n"
            "[shell_environment_policy]\n"
            'inherit = "all"\n\n'
            "[shell_environment_policy.set]\n"
            f"{env_lines}\n\n"
            "[mcp_servers.t3-code]\n"
            'command = "C:\\\\Windows\\\\System32\\\\wsl.exe"\n'
            f"args = {json.dumps(stub_args)}\n"
        )
        (chome / "config.toml").write_text(config)
        return chome

    def run(self):
        started = time.time()
        self.notes = []
        self.setup()
        codex_home = memory = None
        if self.options.provider == "codex":
            codex_home = self.codex_settings()
            answer_file = codex_home / "last_message.txt"
            command = [self.options.codex, "exec", "--model", self.options.model, "--effort", self.options.effort,
                       "--ephemeral", "--skip-git-repo-check", "--no-subagents", "--no-read-memories",
                       "--disable", "apps", "--disable", "plugins", "--disable", "remote_plugin", "--disable", "in_app_browser",
                       "--web-search", "disabled", "--json", "--dangerously-bypass-approvals-and-sandbox",
                       "--dangerously-bypass-hook-trust", "-o", windows(answer_file), "-"]
            proc_env = {**clean_env(), "CODEX_HOME": windows(codex_home), "WSLENV": "CODEX_HOME"}
        else:
            self.settings()
            memory = self.memory(self.options.claude_home)
            answer_file = None
            command = [self.options.claude, "-p", "--model", self.options.model, "--effort", self.options.effort,
                       "--output-format", "stream-json", "--verbose", "--no-session-persistence", "--dangerously-skip-permissions",
                       "--strict-mcp-config", "--mcp-config", windows(self.meta / "mcp.json"),
                       "--settings", windows(self.meta / "settings.json"),
                       "--append-system-prompt-file", windows(HERE / "host/system-prompt.md"),
                       "--max-turns", "90", "--max-budget-usd", str(self.options.budget),
                       "--disallowedTools", "Task,Agent,RemoteTrigger,SendMessage,CronCreate,PushNotification,ScheduleWakeup,"
                       "SavePlugin,ListAgents,EnterWorktree,WebSearch,WebFetch"]
            proc_env = clean_env()
        try:
            with open(self.meta / "events.jsonl", "w") as out, open(self.meta / "stderr.txt", "w") as err:
                subprocess.run(command, input=self.case.PROMPT.strip(), text=True, stdout=out, stderr=err, cwd=self.checkout,
                               env=proc_env, timeout=self.options.timeout)
        except subprocess.TimeoutExpired:
            self.notes.append("timed out")
        finally:
            if memory is not None:
                shutil.rmtree(memory, ignore_errors=True)
            if answer_file is not None and answer_file.is_file():
                self.answer = answer_file.read_text(encoding="utf-8", errors="replace").strip()
            if codex_home is not None:
                shutil.rmtree(codex_home, ignore_errors=True)
        for line in (self.meta / "events.jsonl").read_text().splitlines():
            try:
                self.events.append(json.loads(line))
            except ValueError:
                continue
        if self.options.provider == "codex":
            finished, turns, cost = self._finalize_codex()
        else:
            finished, turns, cost = self._finalize_claude()
        checks = {}
        if finished:
            (self.meta / "change.patch").write_text(self.git("diff", self.git("merge-base", "HEAD", self.commit), check=False))
            try:
                checks = {k: bool(v) for k, v in self.case.grade(self).items()}
            except Exception as error:
                self.notes.append(f"grader error: {error!r}")
        shell_results = self.tool_results(tools=("Bash", "PowerShell"))
        friction = {kind: sum(bool(re.search(p, text)) for text, _ in shell_results) for kind, p in FRICTION.items()}
        if checks:
            checks.update({f"no {kind} errors": not friction[kind] for kind in getattr(self.case, "FRICTION", ())})
        record = dict(case=self.name, variant=self.variant, number=self.number, tag=self.tag, checks=checks,
                      score=statistics.mean(checks.values()) if checks else None, friction=friction, notes=self.notes,
                      turns=turns, cost=cost, seconds=round(time.time() - started),
                      errors=sum(bad for _, bad in self.tool_results()), answer=self.answer)
        (self.meta / "result.json").write_text(json.dumps(record, indent=1))
        if not self.options.keep:
            for folder in (self.folder, Path("/tmp", self.tag), Path("/dev/shm", self.tag), self.options.temp / self.tag):
                shutil.rmtree(folder, ignore_errors=True)
        return record

    def _finalize_claude(self):
        last = next((e for e in reversed(self.events) if e.get("type") == "result"), {})
        # A session that waits on background work replies more than once. The user sees every reply.
        self.answer = "\n\n".join(e.get("result") or "" for e in self.events if e.get("type") == "result").strip()
        for event in self.events:
            if event.get("type") == "rate_limit_event":
                USAGE.see(event["rate_limit_info"])
        if last.get("api_error_status") == 429 or "hit your 5-hour limit" in self.answer.lower():
            USAGE.see({"status": "rejected"})
        turns = sum(e.get("num_turns") or 0 for e in self.events if e.get("type") == "result") or None
        cost = last.get("total_cost_usd")
        if last.get("api_error_status") or last.get("is_error") or not last:
            detail = (last.get("result") or "").strip()[:160] or (self.meta / "stderr.txt").read_text()[-300:].strip()
            code = last.get("api_error_status") or last.get("subtype") or "unknown"
            self.notes.append(f"session did not finish ({code}): {detail}")
            return False, turns, cost
        return True, turns, cost

    def _finalize_codex(self):
        finals = [e["item"]["text"] for e in self.events
                  if e.get("type") == "item.completed" and (e.get("item") or {}).get("type") == "agent_message"
                  and (e["item"].get("phase") == "final_answer")]
        if finals:
            self.answer = "\n\n".join(finals).strip()
        elif not self.answer:
            msgs = [e["item"]["text"] for e in self.events
                    if e.get("type") == "item.completed" and (e.get("item") or {}).get("type") == "agent_message"]
            if msgs:
                self.answer = msgs[-1].strip()
        completed = any(e.get("type") == "turn.completed" for e in self.events)
        failed = [e for e in self.events if e.get("type") in ("turn.failed", "error")]
        turns = len(self.tool_calls()) + int(completed) or None
        if failed or not completed:
            detail = ""
            if failed:
                err = failed[-1].get("error") or failed[-1].get("message") or failed[-1]
                detail = str(err.get("message", err) if isinstance(err, dict) else err)[:200]
            detail = detail or (self.meta / "stderr.txt").read_text()[-300:].strip()
            if re.search(r"rate.?limit|usage.?limit|429|quota", detail, re.I):
                USAGE.see({"status": "rejected"})
            self.notes.append(f"session did not finish: {detail}")
            return False, turns, None
        return True, turns, None


class Usage:
    def __init__(self):
        self.value, self.lock = 0.0, threading.Lock()

    def see(self, info):
        with self.lock:
            window = info.get("unifiedWindows", {}).get("five_hour", {})
            self.value = max(self.value, window.get("utilization") or 0)
            if info.get("isUsingOverage") or info.get("status") == "rejected":
                self.value = 1.0


USAGE = Usage()


def check_usage(options):
    """Read the 5-hour limit from a one-word session, so a run never starts into a spent window."""
    run = subprocess.run([options.claude, "-p", "--model", "claude-haiku-5-5", "--max-turns", "1", "--no-session-persistence",
                          "--strict-mcp-config", "--tools", "", "--output-format", "stream-json", "--verbose"],
                         input="Reply with OK", capture_output=True, text=True, cwd=STORE, env=clean_env(), timeout=180)
    for line in run.stdout.splitlines():
        if '"rate_limit_event"' in line:
            USAGE.see(json.loads(line)["rate_limit_info"])


def clean_env():
    return {k: v for k, v in os.environ.items()
            if not k.startswith(("CLAUDE", "ANTHROPIC", "CODEX", "OPENAI", "CFBD", "CBBD")) and k not in ("AI_AGENT", "WSLENV")}


def load_cases(names):
    found = {}
    for path in sorted((HERE / "cases").glob("*.py")):
        if names and not any(n in path.stem for n in names):
            continue
        spec = importlib.util.spec_from_file_location(path.stem, path)
        found[path.stem] = module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return found


def table(records):
    variants = list(dict.fromkeys(r["variant"] for r in records))
    lines = ["| Case | " + " | ".join(variants) + " |", "|---|" + "---|" * len(variants)]
    cell = lambda rows: "–" if not rows else (f"{100 * statistics.mean(r['score'] for r in rows):.0f}% "
                                              f"({sum(r['score'] == 1 for r in rows)}/{len(rows)} clean)")
    done = [r for r in records if r["score"] is not None]
    for case in sorted({r["case"] for r in records}):
        lines.append(f"| {case} | " + " | ".join(cell([r for r in done if (r["case"], r["variant"]) == (case, v)])
                                                 for v in variants) + " |")
    lines.append("| **All** | " + " | ".join(f"**{cell([r for r in done if r['variant'] == v])}**" for v in variants) + " |")
    lines.append("| Tool errors per trial | " + " | ".join(
        f"{statistics.mean([r['errors'] for r in done if r['variant'] == v] or [0]):.1f}" for v in variants) + " |")
    def cost_cell(v):
        vals = [r["cost"] for r in done if r["variant"] == v and r.get("cost") is not None]
        return f"${statistics.mean(vals):.2f}" if vals else "–"
    lines.append("| Cost per trial at list price | " + " | ".join(cost_cell(v) for v in variants) + " |")
    return "\n".join(lines)


def clean(options):
    """Remove what interrupted trials leave behind. Do not use it while another run is going."""
    slug = re.sub(r"[^A-Za-z0-9]", "-", windows(STORE / "work")) + "-ev-*"
    codex_left = list(options.codex_root.glob("ev-*")) + list(options.codex_root.glob("judge-*")) if options.codex_root.is_dir() else []
    for folder in (*(STORE / "work").glob("ev-*"), *Path("/tmp").glob("ev-*"), *Path("/dev/shm").glob("ev-*"), *options.temp.glob("ev-*"),
                   *(options.claude_home / "projects").glob(slug), *codex_left):
        shutil.rmtree(folder, ignore_errors=True)
        print(f"removed {folder}")


def show(tag, width=600):
    """Print a trial's tool calls, errors and answer."""
    lines = []
    for raw in (STORE / "meta" / tag / "events.jsonl").read_text().splitlines():
        event = json.loads(raw)
        if event.get("type") == "item.completed":
            item = event.get("item") or {}
            kind = item.get("type")
            if kind == "agent_message":
                lines.append(f"\n{item.get('text', '')}")
            elif kind == "command_execution":
                lines.append(f"\n> PowerShell: {item.get('command', '')[:width]}")
                prefix = "  ERROR " if (item.get("exit_code") or 0) != 0 else "  "
                lines.append(prefix + (item.get("aggregated_output") or "")[:width // 2].replace("\n", "\n  "))
            elif kind == "mcp_tool_call":
                lines.append(f"\n> {item.get('server')}:{item.get('tool')}: {json.dumps(item.get('arguments') or {})[:width]}")
                if item.get("error"):
                    lines.append("  ERROR " + str(item["error"])[:width // 2])
                else:
                    parts = (item.get("result") or {}).get("content") or []
                    body = "\n".join(p.get("text", "") for p in parts if isinstance(p, dict))
                    lines.append("  " + body[:width // 2].replace("\n", "\n  "))
            continue
        content = event.get("message", {}).get("content")
        for block in content if isinstance(content, list) else []:
            if block["type"] == "text" and event["type"] == "assistant":
                lines.append(f"\n{block['text']}")
            elif block["type"] == "tool_use":
                given = block["input"]
                lines.append(f"\n> {block['name']}: {(given.get('command') or json.dumps(given))[:width]}")
            elif block["type"] == "tool_result":
                body = block.get("content") or ""
                body = body if isinstance(body, str) else "\n".join(part.get("text", "") for part in body)
                lines.append(("  ERROR " if block.get("is_error") else "  ") + body[:width // 2].replace("\n", "\n  "))
    return "\n".join(lines)


def detect_provider(model):
    return "codex" if model.startswith(("gpt-", "o1", "o3", "o4", "codex")) else "claude"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", nargs="*", help="case name fragments; default is every case")
    parser.add_argument("--env", action="append", metavar="[LABEL=]REF",
                        help="environment to test: a Git ref, or 'worktree' for this checkout as it stands (repeatable)")
    parser.add_argument("-n", "--trials", type=int, default=3)
    parser.add_argument("-j", "--jobs", type=int, default=8)
    parser.add_argument("--provider", choices=("auto", "claude", "codex"), default="auto")
    parser.add_argument("--model", default="claude-opus-5-6")
    parser.add_argument("--effort", default="high")
    parser.add_argument("--judge-model", help="model for LLM-graded checks (default: claude-sonnet-5-6 or gpt-6.3-astra)")
    parser.add_argument("--memory", type=Path, help="project memory folder; default is your own for this repository")
    parser.add_argument("--max-usage", type=float, default=0.85, help="start no trial past this share of the 5-hour limit")
    parser.add_argument("--budget", type=float, default=4, help="list-price ceiling per trial, in dollars")
    parser.add_argument("--timeout", type=int, default=1800)
    parser.add_argument("--keep", action="store_true", help="keep each trial's checkout")
    parser.add_argument("--report", nargs="+", type=Path, help="print the table for saved result files")
    parser.add_argument("--clean", action="store_true", help="remove folders left by interrupted trials")
    parser.add_argument("--show", metavar="TAG", help="print one trial's transcript")
    options = parser.parse_args()
    if options.show:
        print(show(options.show))
        return
    if options.report:
        print(table([r for path in options.report for r in json.loads(path.read_text())]))
        return
    for name in ("sites", "work", "meta", "results"):
        (STORE / name).mkdir(parents=True, exist_ok=True)
    options.provider = detect_provider(options.model) if options.provider == "auto" else options.provider
    options.judge_model = options.judge_model or ("gpt-6.3-astra" if options.provider == "codex" else "claude-sonnet-5-6")
    options.judge_provider = detect_provider(options.judge_model)
    options.temp, options.bin = shim()
    options.path = sh("cmd.exe", "/d", "/c", "echo %PATH%", cwd="/mnt/c")
    user_home = Path(sh("wslpath", "-u", sh("cmd.exe", "/d", "/c", "echo %USERPROFILE%", cwd="/mnt/c")))
    options.claude_home = user_home / ".claude"
    options.codex_home = user_home / ".codex"
    options.codex_root = options.temp.parent / "sportsrank-eval-codex"
    options.claude = shutil.which("claude.exe") or next(map(str, options.temp.parents[1].glob(
        "Roaming/npm/node_modules/@anthropic-ai/claude-code/bin/claude.exe")), "")
    options.codex = shutil.which("codex.exe") or str(options.temp.parent / "Programs/OpenAI/Codex/bin/codex.exe")
    if options.clean:
        clean(options)
        return
    if options.memory is None:
        options.memory = options.claude_home / "projects" / re.sub(r"[^A-Za-z0-9]", "-", windows(MAIN_CHECKOUT)) / "memory"
    cases = load_cases(options.cases)
    environments = [(e.partition("=")[::2] if "=" in e else (e, e)) for e in options.env or ["worktree"]]
    trials = []
    with ThreadPoolExecutor(4) as pool:
        ready = list(pool.map(lambda e: (e[0], *prepare(e[1])), environments))
    for number in range(1, options.trials + 1):
        for name, case in cases.items():
            trials += [Trial(case, name, number, label, commit, site, options) for label, commit, site in ready]
    if options.provider == "claude":
        check_usage(options)
        print(f"{len(trials)} trials · claude {options.model} ({options.effort}) · 5-hour limit {USAGE.value:.0%} used", flush=True)
    else:
        print(f"{len(trials)} trials · codex {options.model} ({options.effort})", flush=True)
    output = STORE / "results" / f"{time.strftime('%m%d-%H%M%S')}.json"
    records, lock = [], threading.Lock()

    def one(trial):
        if USAGE.value >= options.max_usage:
            return
        try:
            record = trial.run()
            for _ in range(2):  # Windows sometimes drops a connection to WSL under load, before the session starts.
                if record["turns"] is not None or "timed out" in record["notes"] or USAGE.value >= options.max_usage:
                    break
                trial = Trial(trial.case, trial.name, trial.number, trial.variant, trial.commit, trial.site, options)
                record = trial.run()
        except Exception as error:
            print(f"{trial.name} #{trial.number}: harness error: {error!r}", flush=True)
            return
        with lock:
            records.append(record)
            output.write_text(json.dumps(records, indent=1))
            failed = [k for k, ok in record["checks"].items() if not ok]
            score = "  ? " if record["score"] is None else f"{100 * record['score']:3.0f}%"
            print(f"[{len(records)}/{len(trials)}] {score} {trial.variant} {trial.name} #{trial.number} {record['seconds']}s "
                  f"{record['turns']} turns {record['tag']} {'; '.join(failed + record['notes'])[:300]}", flush=True)

    with ThreadPoolExecutor(options.jobs) as pool:
        list(pool.map(one, trials))
    print(f"\n{table(records)}\n\n{len(records)} of {len(trials)} trials · 5-hour limit {USAGE.value:.0%} used · {output}")


if __name__ == "__main__":
    main()
