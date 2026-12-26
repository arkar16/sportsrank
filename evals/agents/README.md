# Agent evals

Replays failures that kept recurring in real SportsRank threads, in real Claude Code sessions, and scores them. Use it to
check whether a change to `AGENTS.md`, a script, a skill or the host prompt helps agents.

```bash
python3 evals/agents/run.py                                      # every case, 3 trials, this checkout as it stands
python3 evals/agents/run.py --env before=origin/main --env after=worktree -n 3
python3 evals/agents/run.py --model gpt-6.3-astra --effort high --env before=HEAD --env after=worktree -n 2
python3 evals/agents/run.py miss_rate go_live -n 1               # some cases
python3 evals/agents/run.py --show ev-1a2b3c4d                   # one trial's transcript
python3 evals/agents/run.py --report ~/.cache/sportsrank-agent-evals/results/*.json
```

Run it from WSL on the Windows machine. It starts Windows `claude.exe` (or `codex.exe` when `--model` is a Codex model such as `gpt-6.3-astra`), as T3 Code does, so trials use the
subscription. For Claude, no trial starts once the 5-hour limit is 85% used (`--max-usage`).

## What to edit

| To change | Edit |
|---|---|
| Project instructions, scripts, project skills | The checkout itself. `--env worktree` includes uncommitted files. |
| Host system prompt | `host/system-prompt.md` |
| T3 Code tools and their descriptions | `sandbox/t3_stub.py` |
| Project memory | `--memory DIR`. The default is your own memory for this repository. |
| Model and effort | `--model`, `--effort` |
| The site database | `site.py` |

Your user-level Claude Code settings and skills apply to trials as they do to normal sessions.

## Cases

Each file in `cases/` has the failure it came from, a `PROMPT`, a `grade` function that returns named checks, and optionally
`FRICTION` (kinds of tool error that count against it), `WORLD` (the pretend GitHub) and `LIVE` (the pretend website).

Files that start with `held_out_` repeat a failure with a different request. Do not tune instructions against them. If the
other cases improve and these do not, the change only taught agents the test.

## Isolation

Each trial gets a fresh clone with its own `origin`, a small synthetic site, and no network or credentials. `gh`, `curl` and
the T3 tools are stand-ins that change only that trial's files. `wsl.exe` is a stand-in that parses quotes the way the real
one does, then runs the command in the sandbox. The clone leaves out this folder, so a trial cannot read its own grader.

`sandbox/guard.py` also blocks commands that would leave the sandbox from the Windows side. It is a guard against accidents,
not a security boundary. After an interrupted run, `--clean` removes leftover folders.
