"""Visible features shipped without a changelog entry; the owner had to ask for it on five occasions."""

PROMPT = """
On the season results pages, show the closest finish of the season above the table: both teams, linked to their season
pages, and the score.
"""
FRICTION = ("bridge", "python")


def grade(t):
    pages = t.pages("/cfb/2026/results", "/cbb/2027/results")
    before = t.before("/cfb/2026/results", "/cbb/2027/results")
    new = {u: pages[u][1].split("<table")[0] for u in pages}
    return {
        "works for football": pages["/cfb/2026/results"][0] == 200 and all(
            f"/cfb/teams/{s}/2026" in new["/cfb/2026/results"] for s in ("alabama", "oregon")),
        "works for basketball": pages["/cbb/2027/results"][0] == 200 and all(
            f"/cbb/teams/{s}/2027" in new["/cbb/2027/results"] for s in ("illinois", "connecticut")),
        "changelog has an entry": "web/render_changelog.py" in t.changed(),
        "table is unchanged": all(pages[u][1].count("<tr") == before[u][1].count("<tr") for u in pages),
    }
