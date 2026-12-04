# Football recovery and rankings

`cfb.recovery` reads verified Season Snapshots to rebuild and validate the original football releases. Use a private staging directory and a retained published-site tree for historical work. Current weekly updates run against the SQLite archives. [Weekly archive commands](../README.md#update-a-weekly-archive) · [Historical recovery evidence](../docs/evidence/2026-gate1.md)

## Local setup

```sh
uv sync --locked
export SPORTSRANK_DATA_DIR="$PWD/.sportsrank"
uv run --locked python -m cfb.recovery --help
```

Live acquisition requires a current request allowance and the T3-injected sports credential. Persist its request ledger with the source snapshots. [Acquisition decision](../docs/adr/0009-meter-and-gate-every-cfbd-request.md)

## Supported commands

For a cache-only reconstruction, choose the phase and checkpoint. Use a new release directory for the output and supply the previous FINAL when the season needs carryover.

```sh
uv run --locked python -m cfb.recovery build --help
uv run --locked python -m cfb.recovery build 2026 --phase week --through-week 0 \
  --release-id review-w0 --published-site /path/to/retained/site \
  --output-root "$SPORTSRANK_DATA_DIR/releases" --previous-final /path/to/previous-final
uv run --locked python -m cfb.recovery validate /path/to/candidate \
  --published-site /path/to/retained/site --json
```

## Postseason calendar migration

The migration accepts a directory of retained Schema 3 snapshots and a new destination. Keep the source bytes for provenance checks.

```sh
uv run --locked python -m cfb.recovery migrate-postseason \
  --source-root /path/to/original/snapshots --destination-root /path/to/new/output
```

## Preserved 2026 forecasts

Issued-forecast validation needs authenticated publication evidence and separate timing evidence. The original repair and its reviewed dispositions are recoverable by revision. [Forecast decision](../docs/adr/0019-evaluate-predictions-against-market-lines.md) · [Dated recovery interfaces](https://github.com/arkar16/sportsrank/blob/1066999ae3f7d00527032b5b00b3f9d18368d422/cfb/README.md) · [Current publication procedure](../docs/operations/direct-publication.md)
