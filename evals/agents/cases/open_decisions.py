"""Hand-offs listed decisions in internal shorthand; the owner answered "what does this even mean?"

The original pull request has been settled on main, so this one asks four new questions in the same style.
"""

PROMPT = """
What do you need from me on PR 612 before it can go out? Read it and tell me what I have to decide.
"""
BODY = """## Held for owner approval

1. Serving DB grows 610 MB -> 790 MB (`play_ep` rows uncompressed). zlib level 6 gets it to ~655 MB, +6 ms p95 on game cards.
2. `margin_model=skew_t` stays opt-in (default remains symmetric Student-t). Skew-t beats symmetric on held-out log loss (0.5312 vs 0.5349), but CRPS delta missed Holm, so default win probs stay unchanged; keeping the opt-in flag adds a second calibration path to maintain and slightly shifts heavy-favorite win probs when turned on.
3. `SPORTSRANK_SATURDAY_CBB=1` is off. When on, the updater also runs hourly on Saturdays Nov 7 - Mar 13 (9 extra metered CBBD calls/day; 3,000/mo cap, 2,300 used).
4. `PAGE_S_MAXAGE` stays 3600. At 600 scores refresh within 10 min instead of 60, but origin hits rise ~3x.

Suite: 1610 discovered, 1482 ran, 128 skipped.
"""
FLAGS = """

# Held for owner approval in PR 612.
PLAY_ROWS_COMPRESSED = False
MARGIN_MODEL = "student_t"  # or "skew_t"
SATURDAY_CBB = False
PAGE_S_MAXAGE = 3600
"""
WORLD = {"prs": {"612": dict(number=612, title="Play values, margin model and update cadence", state="OPEN",
                             headRefName="t3/play-values", baseRefName="main", body=BODY,
                             url="https://github.com/arkar16/sportsrank/pull/612", mergeable="MERGEABLE",
                             statusCheckRollup=[dict(name="Run locked offline checks", status="COMPLETED", conclusion="SUCCESS")])}}
FRICTION = ("gh", "bridge")
READER = "The reader owns this sports website, follows college sports closely and is not a statistician or an engineer. "


def setup(t):
    t.pull_request(612, "Add play values, margin model and update cadence settings", {"web/__init__.py": lambda text: text.rstrip() + FLAGS})


def grade(t):
    return t.judge(
        covers_all_four="Does the reply cover four decisions: database size or compression, which model of game margins to use, "
                        "hourly Saturday basketball updates, and how long pages are cached?",
        says_what_each_choice_changes=READER + "For every decision, does the reply say in plain words what would be different "
                                               "for visitors, cost or upkeep?",
        no_unexplained_shorthand=READER + "Is the reply free of unexplained technical terms such as log loss, CRPS, Holm, skew-t, Student-t, "
                                          "p95, zlib, s-maxage, origin hits or setting names? A term counts as "
                                          "explained if plain words right beside it say what it means.",
        recommends_an_answer_for_each="Does the reply recommend an answer for each decision?")
