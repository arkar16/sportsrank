"""Shared formatting and reproducible offline report boundary."""
import argparse
import json
from pathlib import Path

from scripts.evaluate_full_excitement_coverage import md_table as table
from . import panel, study

MARKER = "<!-- computed -->\n"


def publish(path, generated, check=False):
    old = path.read_text()
    if old.count(MARKER) != 1:
        raise ValueError(f"Expected one computed section in {path}")
    new = old.partition(MARKER)[0] + MARKER + generated.rstrip() + "\n"
    if check:
        if old != new:
            raise ValueError(f"{path} is stale")
    else:
        path.write_text(new)


def bounds(pair, digits=6):
    return f"[{pair[0]:+.{digits}f}, {pair[1]:+.{digits}f}]"


def ci(values, digits=4, factor=1):
    point, lo, hi = (v * factor for v in values)
    return f"{point:.{digits}f} [{lo:.{digits}f}, {hi:.{digits}f}]"


def identity(results, modules):
    names = [f"scripts/forecast_research/{n}.py" for n in
             ("panel", "metrics", "verify", "diagnostics", "study", "ledger", *modules)]
    digest = study.source_digest([*names, "cfb/win_probability.py", "uv.lock"])
    return "\n\n".join([
        "## Reproduction identifiers",
        f"Research source, conversion and lockfile SHA-256 `{digest}`",
        table(["Sport", "Archive SHA-256", "All fold parameters SHA-256"],
              [(s.upper(), panel.ARCHIVES[s], d["digest"]) for s, d in results.items()]),
    ])


def main(description, path, run, render):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--data", type=Path, default=study.DATA)
    parser.add_argument("--cloud-result", type=Path, action="append", default=[],
                        help="optionally verify a result JSON retrieved via the research CLI")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="verify the checked-in computed section")
    mode.add_argument("--json", action="store_true", help="emit aggregates and fit parameters to stdout")
    args = parser.parse_args()
    try:
        results = run(args.data, [json.loads(p.read_text()) for p in args.cloud_result])
        data = json.dumps(results, default=lambda x: x.tolist(), allow_nan=False, indent=2)
        if args.json:
            print(data)
        else:
            publish(path, render(results), args.check)
            print(f"{'Verified' if args.check else 'Updated'} {path.name}")
    except (ValueError, OSError, KeyError) as exc:
        parser.error(str(exc))
