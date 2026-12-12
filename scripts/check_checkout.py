"""Check the SportsRank checkout before work or validate a submitted asset tree."""

import argparse
from pathlib import Path
import subprocess


def git(root, *args):
    result = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True
    )
    if result.returncode:
        raise ValueError(result.stderr.strip() or f"git {args[0]} failed")
    return result.stdout.strip()


def check_base(root, read_only):
    if read_only:
        remote = git(root, "ls-remote", "--exit-code", "origin", "refs/heads/main")
        if remote.split()[0] != git(root, "rev-parse", "refs/remotes/origin/main"):
            raise ValueError("origin/main is stale; refresh it in a writable checkout")
    else:
        git(root, "fetch", "origin", "+refs/heads/main:refs/remotes/origin/main")
    branch = git(root, "rev-parse", "--abbrev-ref", "HEAD")
    ahead, behind = git(root, "rev-list", "--left-right", "--count", "HEAD...origin/main").split()
    if int(behind):
        raise ValueError(f"{branch} is {behind} commit(s) behind origin/main")
    print(f"{branch} is current with origin/main ({ahead} commit(s) ahead)")


def check_tree(root):
    website = root / "website"
    if not website.is_dir():
        raise ValueError("missing website/")
    for path in website.rglob("*"):
        if path.suffix.lower() == ".html" and (path.is_file() or path.is_symlink()):
            raise ValueError(f"generated HTML in checkout: {path.relative_to(root)}")
    # An index entry survives removing its working copy before staging.
    for name in git(root, "ls-files", "-z").split("\0"):
        if name.startswith("website/") and name.lower().endswith(".html"):
            raise ValueError(f"generated HTML in Git index: {name}")
        path = Path(name)
        if (path.suffix in {".pyc", ".pyo"} or path.name == "firebase-debug.log"
                or {"__pycache__", ".firebase"}.intersection(path.parts)):
            raise ValueError(f"local runtime artifact in Git index: {name}")
    for name in ("sort-history.js", "record-book.css", "spread-card.js", "spread-card.css"):
        asset = Path("cfb/assets") / name
        if (root / asset).read_bytes() != (website / asset).read_bytes():
            raise ValueError(f"mirrored assets differ: {asset} and website/{asset}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--read-only", action="store_true", help="verify origin/main without fetching")
    modes.add_argument("--tree-only", action="store_true", help="check the submitted Git tree offline")
    args = parser.parse_args()
    root = Path.cwd()
    try:
        root = Path(git(root, "rev-parse", "--show-toplevel"))
        if not args.tree_only:
            check_base(root, args.read_only)
        check_tree(root)
    except (OSError, ValueError) as error:
        parser.exit(1, f"checkout check failed: {error}\n")


if __name__ == "__main__":
    main()
