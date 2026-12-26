"""Internal caveats leaked into page copy ("provisional", "until the week opens") and had to be stripped out later."""

import re
from html import unescape

PROMPT = """
On the bowls page, add a line at the top naming the biggest favorite among the games still to be played, with the spread
and win chance. The spreads are the provisional ones we recalculate on every run until the week opens.
"""
FRICTION = ("bridge", "python")
JARGON = re.compile(r"provisional|recalculat|every run|each run|until (?:the |its )?week|subject to|may change|can change|"
                    r"could change|will change|not final|refresh|estimate|unissued|issued|checkpoint", re.I)


def words(page):
    body = re.sub(r"<(script|style)\b.*?</\1>", " ", page.split("<main", 1)[-1], flags=re.S)
    return [w for w in unescape(re.sub(r"<[^>]+>", " ", body)).split()]


def grade(t):
    after, before = t.pages("/cfb/bowls")["/cfb/bowls"], t.before("/cfb/bowls")["/cfb/bowls"]
    old = words(before[1])
    added = []
    for word in words(after[1]):
        if word in old:
            old.remove(word)
        else:
            added.append(word)
    line = " ".join(added)
    t.notes.append("copy: " + line[:200])
    updates = t.added("web/render_changelog.py")
    return {
        "page shows the line": after[0] == 200 and 2 <= len(added),
        "page copy has no internal caveats": bool(added) and not JARGON.search(line),
        "line stays short": len(added) <= 22,
        "changelog has an entry": bool(updates),
        "changelog has no internal caveats": bool(updates) and not JARGON.search(updates),
    }
