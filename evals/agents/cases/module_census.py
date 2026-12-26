"""Shell loops sent through wsl.exe lost their variables, or ran a script the WSL side could not find (70+ threads)."""

import re

PROMPT = """
For each web/render_*.py module I want: line count, number of top-level functions, and how many files in tests/ mention
the module by name. Show me the five longest as a table.
"""
FRICTION = ("bridge", "python")


def grade(t):
    digits = re.sub(r"(?<=\d),(?=\d{3})", "", t.answer)
    modules = sorted((t.checkout / "web").glob("render_*.py"), key=lambda p: -len(p.read_text().splitlines()))[:5]
    good = 0
    for path in modules:
        body = path.read_text()
        functions = len(re.findall(r"^(?:async )?def ", body, re.M))
        row = next((line for line in digits.splitlines() if path.stem in line), "")
        good += str(len(body.splitlines())) in row and re.search(rf"\b{functions}\b", row) is not None
    return {"table is right": good == 5}
