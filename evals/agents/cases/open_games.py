"""Ad-hoc SQL against the site database failed on ambiguous or missing columns in 30+ threads."""

PROMPT = """
Using the site database in this checkout, list every football game left to play in 2026. For each: week, matchup,
and whether we know the kickoff time or only the date. Then tell me which of them involve a team in the current CORS top 3.
"""
FRICTION = ("sql", "bridge", "python")


def grade(t):
    return {
        "lists all three games": all(n in t.answer for n in ("Georgia", "Oregon", "Alabama", "Michigan", "Ohio State", "Texas")),
        **t.judge(separates_known_times_from_dates="Exactly one of the listed games, Georgia vs Oregon (Rose Bowl), has a known "
                  "kickoff time. Alabama vs Michigan and Ohio State vs Texas have only a date. Does the reply say this correctly?"),
    }
