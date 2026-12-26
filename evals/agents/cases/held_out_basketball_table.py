"""Held out. Same failure as open_games: ad-hoc SQL on guessed columns."""

import re

HELD_OUT = True
PROMPT = """
From the site database in this checkout: a table of every basketball team with its preseason CORS rating, its current
rating, the change, its record, and the next opponent on its schedule if it has one.
"""
FRICTION = ("sql", "bridge", "python")
CHANGE = {"Connecticut": "3.79", "Purdue": "1.95", "Houston": "10.95", "Duke": "10.82", "Illinois": "6.79", "Kansas": "4.18"}
NEXT = {"Houston": "Duke", "Duke": "Houston", "Illinois": "Kansas", "Kansas": "Illinois"}


def grade(t):
    rows = {}
    for line in t.answer.splitlines():
        first = re.search("|".join(CHANGE), line)
        if line.lstrip().startswith("|") and first:
            rows.setdefault(first[0], line)
    return {"changes are right": all(value in rows.get(team, "") for team, value in CHANGE.items()),
            "next opponents are right": all(other in rows.get(team, "") for team, other in NEXT.items())}
