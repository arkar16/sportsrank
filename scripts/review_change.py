"""List what a change to the public site still needs before it is called done."""

import ast
from pathlib import Path
import re
import subprocess

CHANGELOG = "web/render_changelog.py"
# Words that describe how a release is built. Visitors read predictions, spreads and rankings.
INTERNAL = re.compile(r"\b(?:provisional\w*|unissued|issued|checkpoints?|recalculat\w+|pipeline|snapshot|each run|every run)\b", re.I)


def git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True).stdout


def functions(source):
    """Map each top-level function to its source."""
    return {node.name: ast.get_source_segment(source, node) for node in ast.parse(source).body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}


def copy(source):
    """Return the string literals a page can show, without docstrings or SQL."""
    tree, hidden = ast.parse(source), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            hidden.add(id(node.value))
        if isinstance(node, ast.Subscript):
            hidden.update(map(id, ast.walk(node.slice)))
    texts = (node.value for node in ast.walk(tree)
             if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in hidden)
    return {text for text in texts if " " in text.strip() and not re.match(r"\s*(?:SELECT|INSERT|UPDATE|WITH|FROM|JOIN|WHERE|AND)\b", text)}


def other_sport(name):
    """Name the function that would do the same job for the other sport."""
    if "_cbb_" in name:
        return {name.replace("_cbb_", "_", 1), name.replace("_cbb_", "_cfb_", 1)}
    if name.startswith("cbb_"):
        return {name.removeprefix("cbb_"), "cfb_" + name.removeprefix("cbb_")}
    if "_cfb_" in name:
        return {name.replace("_cfb_", "_cbb_", 1), name.replace("_cfb_", "_", 1)}
    if name.startswith("cfb_"):
        return {name.removeprefix("cfb_"), "cbb_" + name.removeprefix("cfb_")}
    return {re.sub(r"^(_?[a-z]+)_", r"\1_cbb_", name, count=1)}


def review(before, after):
    """Compare {path: source} for the web package and return the open points."""
    points, changed = [], set()
    defined = {name for source in after.values() for name in functions(source)}
    pages = [path for path in after if after[path] != before.get(path) and path != CHANGELOG]
    for path in pages:
        old = functions(before.get(path, ""))
        changed |= {name for name, body in functions(after[path]).items() if old.get(name) != body}
    if pages and after.get(CHANGELOG) == before.get(CHANGELOG):
        points.append(f"Changelog: add an entry to {CHANGELOG} if visitors can see this change.")
    for name in sorted(changed):
        for twin in sorted(other_sport(name) & defined - changed):
            points.append(f"Other sport: {name} changed and {twin} did not. Make the same change there, or tell the owner why not.")
    for path in [*pages, CHANGELOG]:
        for text in sorted(copy(after.get(path, "")) - copy(before.get(path, ""))):
            if word := INTERNAL.search(text):
                points.append(f"Wording: “{word[0]}” in {path} describes our process. Say it in a visitor's words: {text.strip()[:90]!r}")
    return points


def gated_tests(root):
    """Name the test modules that skip some or all of their tests without the private archives."""
    needs = re.compile(r"private_archive|archive_site|SPORTSRANK_TEST_(?:ARCHIVES|SERVING_DB)")
    return sorted(p.stem for p in (root / "tests").glob("test_*.py") if needs.search(p.read_text(encoding="utf-8")))


def main():
    root = Path(git(".", "rev-parse", "--show-toplevel").strip())
    base = git(root, "merge-base", "HEAD", "origin/main").strip()
    changed = git(root, "diff", "--name-only", base, "--", "web").splitlines()
    original = set(git(root, "ls-tree", "-r", "--name-only", base, "web").splitlines())
    after = {p.relative_to(root).as_posix(): p.read_text(encoding="utf-8") for p in (root / "web").glob("*.py")}
    before = {path: git(root, "show", f"{base}:{path}") if path in changed and path in original
              else after[path] if path in original else "" for path in after}
    points = review(before, after)
    if not (root / "data/cfb-archive.sqlite3").is_file() and before != after:
        points.append("Tests: these modules skip tests here because the private archives are absent, and the release runs them. "
                      "Read the ones that cover what you changed, update them, and name them as not run in your report: "
                      + ", ".join(gated_tests(root)))
    print("\n".join(f"- {point}" for point in points) or "Nothing open.")


if __name__ == "__main__":
    main()
