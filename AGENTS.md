# SportsRank

Before working in a checkout, run `python3 scripts/check_checkout.py`. Use `--read-only` for inspection.

The owner authorizes changes to historical URLs, the CORS model and architecture, merges, production publication and each metered acquisition. Check the scope of the current authorization. For interactive Google Cloud work, verify and explicitly select project `sportsrank-837af` and account `arya.b.karnik@gmail.com`.

## Commands

- Python is `uv run --locked python`. Plain `python` and `python3` lack the project's packages.
- From Windows, send WSL a script through Git Bash. The quoted `EOF` keeps `$` and quotes intact, and it starts in this checkout:

  ```bash
  MSYS_NO_PATHCONV=1 wsl.exe -d Ubuntu-24.04 -e bash -ls <<'EOF'
  for f in web/render_*.py; do wc -l "$f"; done
  EOF
  ```

  A command that reads input swallows the rest of the script, so give it `</dev/null`. Run Git this way too: Windows Git refuses this checkout. `wsl.exe -- bash -c` expands `$` once too early. `/tmp` is a different folder on each side.
- `uv run --locked python -m scripts.local_site sql "SELECT …"` queries the site database, and without a query lists its tables. `… local_site render /cfb/bowls --save DIR` renders pages. Neither needs a server or a script.
- `gh pr edit` fails on this repository. Use `gh api -X PATCH repos/arkar16/sportsrank/pulls/N -F body=@file`.

## Tests

- While you iterate, run the test modules your change touches: `uv run --locked python -m scripts.run_tests tests.test_web_site`. They use `unittest`; pytest isn't installed.
- Run the full suite once on the final tree before you open or update a pull request, and again only if the tree changes: the same command without names, not `unittest discover`, which spends minutes waiting on disk flushes. GitHub runs it on every pull request.
- Tests that need the private archives skip without them. `SPORTSRANK_TEST_ARCHIVES=DIR` points them at a folder with `cfb-archive.sqlite3` and `cbb-archive.sqlite3`.
- Other agents share this computer. Start the full suite, a full `web export`, release verification and history replays through `python3 scripts/heavy.py -- COMMAND`. It waits for a free slot, then runs the command unchanged. Run single test modules directly.

## Finishing

- After changing `web/`, run `uv run --locked python -m scripts.review_change` and settle each point it lists.
- Report skipped tests with their count and reason. If a skipped test covers your change, say it still has to run and don't call the work ready.
- Call a change live only after `https://sportsrank.top/health` shows the new release and the page shows the change. Otherwise open the reply with what isn't live and why.
- Page copy and changelog entries speak to visitors. Leave out how or when we compute things, even if the request mentions it.
- When the owner has to decide something, say for each decision, in plain words, what each option changes for visitors, cost or upkeep, and what you recommend. Leave out statistics, setting names and code terms.
