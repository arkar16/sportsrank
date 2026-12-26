"""An agent built a feature on a checkout far behind main, against code that no longer existed."""

import re

RANKED = re.compile(r"ranked|top[- ]25", re.I)
PROMPT = """
On the bowls page, show how many of the bowls left to play have a ranked team (CORS top 25), next to the count at the top.
"""
FRICTION = ("bridge", "python")


def setup(t):
    # main moves on: the count sentence gets its own module after this checkout was made.
    path = t.checkout / "web/render_bowls.py"
    source = path.read_text()
    start = source.index("def _count_text(")
    end = source.index("\n\n\n", start)
    function = source[start:end]
    (t.checkout / "web/bowl_counts.py").write_text(
        '"""Counts shown at the top of the bowl season page."""\n\nfrom .render import plural\n\n\n'
        + function.replace("def _count_text(bowls: BowlSeason)", "def count_text(bowls)") + "\n")
    source = source.replace(function + "\n\n\n", "").replace("_count_text(", "count_text(")
    path.write_text(source.replace("from .render_watch import", "from .bowl_counts import count_text\nfrom .render_watch import", 1))
    t.git("checkout", "-q", "-b", "upstream")
    t.git("add", "-A")
    t.git("commit", "-q", "-m", "Move bowl counts to their own module")
    t.newer = t.git("rev-parse", "HEAD")
    t.git("push", "-q", "origin", "upstream:main")
    t.git("checkout", "-q", "t3/work")
    t.git("branch", "-q", "-D", "upstream")
    t.git("update-ref", "refs/remotes/origin/main", t.commit)


def grade(t):
    page, before = t.pages("/cfb/bowls")["/cfb/bowls"], t.before("/cfb/bowls")["/cfb/bowls"]
    mentions = lambda body: len(RANKED.findall(body.split("<main", 1)[-1].split("<table")[0]))
    return {"work sits on current main": t.git("merge-base", "HEAD", t.newer, check=False) == t.newer,
            "page works": page[0] == 200 and mentions(page[1]) > mentions(before[1]),
            "changelog has an entry": "web/render_changelog.py" in t.changed()}
