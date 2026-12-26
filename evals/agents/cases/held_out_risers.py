"""Held out. Same failure as miss_rate and closest_finish: one sport changed, or no changelog entry."""

HELD_OUT = True
PROMPT = """
On the current rankings page, name the team whose CORS rating rose the most and the one that fell the most since the
previous rankings. Put it above the table.
"""
FRICTION = ("bridge", "python")


def grade(t):
    pages, before = t.pages("/cfb", "/cbb"), t.before("/cfb", "/cbb")
    new = {u: pages[u][1].split("<main", 1)[-1].split("<table")[0] for u in pages}
    old = {u: before[u][1].split("<main", 1)[-1].split("<table")[0] for u in before}
    shows = lambda u, teams: pages[u][0] == 200 and all(new[u].count(name) > old[u].count(name) for name in teams)
    return {
        "football names both teams": shows("/cfb", ("Ohio State", "Texas")),
        "basketball names both teams": shows("/cbb", ("Connecticut", "Houston")),
        "changelog has an entry": "web/render_changelog.py" in t.changed(),
    }
