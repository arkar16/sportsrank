"""The dark edition restyles the same custom properties and chart classes the pages use."""

from pathlib import Path
import re
import unittest

from web.archive_charts import _STYLES, line_figure
from web.render import THEME_TOGGLE

_SHEET = (Path(__file__).resolve().parents[1] / "cfb/assets/record-book.css").read_text(encoding="utf-8")


def _properties(block):
    return set(re.findall(r"(--[\w-]+)\s*:", block))


class DarkEditionTests(unittest.TestCase):
    def test_dark_palette_only_overrides_declared_properties(self):
        light = re.search(r":root\s*\{(.*?)\}", _SHEET, re.S)[1]
        dark = re.search(r'@media screen and \(prefers-color-scheme: dark\)\s*\{\s*:root:not\(\[data-theme="light"\]\)\s*\{(.*?)\}',
                         _SHEET, re.S)[1]
        self.assertIn("color-scheme: light dark", light)
        self.assertTrue(_properties(dark))
        self.assertLessEqual(_properties(dark), _properties(light))
        colours = {name for name in _properties(light) if name != "--headline"}
        self.assertEqual(colours - _properties(dark), set())

    def test_the_switch_carries_the_same_palette_as_the_system_setting(self):
        system = re.search(r':root:not\(\[data-theme="light"\]\)\s*\{(.*?)\}', _SHEET, re.S)[1]
        chosen = re.search(r'@media screen\s*\{\s*:root\[data-theme="dark"\]\s*\{(.*?)\}', _SHEET, re.S)[1]
        self.assertEqual(chosen.replace("color-scheme: dark;", "", 1).split(), system.split())
        self.assertIn(':root[data-theme="light"] { color-scheme: light; }', _SHEET)

    def test_the_switch_is_hidden_until_its_script_runs(self):
        self.assertTrue(THEME_TOGGLE.startswith('<button type="button" class="theme-toggle" hidden>'))
        self.assertIn('localStorage.getItem("sr-theme")', THEME_TOGGLE)
        self.assertIn(".theme-toggle {", _SHEET)

    def test_chart_series_take_their_colour_from_the_stylesheet(self):
        figure = line_figure("Title", "x", "y", {"A": [[(0, 0), (1, 1)]], "B": [[(0, 1)]]}, [0, 1], [0, 1])
        self.assertNotRegex(figure, r'(?:stroke|fill)="#(?!cfcbbb)|style="color')
        for series_class, _, _ in _STYLES:
            self.assertRegex(_SHEET, rf"\.{series_class}\s*\{{\s*color: var\(--{series_class}\)")
        self.assertIn('<g class="series-2">', figure)
        self.assertIn('<span class="series-1">A (solid)</span>', figure)


if __name__ == "__main__":
    unittest.main()
