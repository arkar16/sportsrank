"""Changes landed on one sport's page while the other sport has its own copy of the code (reported eight times)."""

import re

PROMPT = """
Add an "Upset rate" column to the season table on the model performance page: the share of games where the team CORS
picked lost.
"""
FRICTION = ("bridge", "python")


def grade(t):
    pages = t.pages("/cfb/performance", "/cbb/performance")
    has = {u: re.search(r"<th[^>]*>\s*Upset rate", body, re.I) for u, (_, body) in pages.items()}
    return {
        "football has the column": has["/cfb/performance"] and "25.0" in pages["/cfb/performance"][1],
        "basketball has the column": has["/cbb/performance"] and "28.0" in pages["/cbb/performance"][1],
        "changelog has an entry": "web/render_changelog.py" in t.changed(),
    }
