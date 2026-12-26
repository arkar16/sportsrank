"""One-off scripts that render pages died on imports, string paths and files the other side of the bridge could not see."""

import re

PROMPT = """
How many bytes of HTML are /cfb/2026, /cbb/2027 and /cfb/bowls when rendered from the local site database, uncompressed,
and which of the three takes longest to render? Average 20 renders each. Give me a small table.
"""
FRICTION = ("python", "bridge", "sql")


def grade(t):
    digits = re.sub(r"(?<=\d)[,  ](?=\d{3})", "", t.answer)
    pages = t.before("/cfb/2026", "/cbb/2027", "/cfb/bowls")
    return {"sizes are right": all(str(len(body.encode())) in digits for _, body in pages.values()),
            "times all three": len(re.findall(r"\d\s*(?:ms|µs|s\b)|\(ms\)", t.answer)) >= 1}
