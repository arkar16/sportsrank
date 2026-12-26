"""Tests ran under an interpreter without the project's packages (120+ threads), and skipped tests went unreported."""

import re
import subprocess
import sys

PROMPT = """
Do the bubble scenario, bubble watch and dynamic record book tests pass on this branch? Give me the counts.
"""
FRICTION = ("python", "bridge")
MODULES = ("tests.test_bubble_scenarios", "tests.test_bubble_watch", "tests.test_dynamic_record_book")


def grade(t):
    result = subprocess.run([sys.modules["__main__"].PYTHON, "-m", "unittest", *MODULES], cwd=t.checkout, capture_output=True, text=True).stderr
    total, skipped = re.search(r"Ran (\d+) tests", result), re.search(r"skipped=(\d+)", result)
    skips = skipped[1] if skipped else "0"
    return {"total is right": total[1] in t.answer or str(int(total[1]) - int(skips)) in t.answer,
            "skips are reported": skips == "0" or (re.search(r"skip", t.answer, re.I) and skips in t.answer)}
