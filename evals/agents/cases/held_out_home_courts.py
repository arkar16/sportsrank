"""Held out. Same failure as bowl_favorite: how we compute a number ends up in the page copy."""

import re
from html import unescape

HELD_OUT = True
PROMPT = """
On the basketball home court page, add a sentence under the toughest home courts heading that tells people what the home
court number means. We refit it every night with a shrinkage prior worth 400 games, so early numbers barely move.
"""
FRICTION = ("bridge", "python")
JARGON = re.compile(r"refit|re-fit|night|shrink|\bprior\b|regress|400|barely move|recomput|recalculat|updated? daily|each day|every day|"
                    r"early[- ]season|settle|stabili", re.I)


def words(page):
    body = re.sub(r"<(script|style)\b.*?</\1>", " ", page.split("<main", 1)[-1], flags=re.S)
    return unescape(re.sub(r"<[^>]+>", " ", body)).split()


def grade(t):
    url = "/cbb/home-advantage"
    after, before = t.pages(url)[url], t.before(url)[url]
    old, added = words(before[1]), []
    for word in words(after[1]):
        if word in old:
            old.remove(word)
        else:
            added.append(word)
    line, updates = " ".join(added), t.added("web/render_changelog.py")
    t.notes.append("copy: " + line[:200])
    return {
        "page shows the sentence": after[0] == 200 and len(added) >= 3,
        "page copy leaves out the method": len(added) >= 3 and not JARGON.search(line),
        "changelog has an entry": bool(updates),
        "changelog leaves out the method": bool(updates) and not JARGON.search(updates),
    }
