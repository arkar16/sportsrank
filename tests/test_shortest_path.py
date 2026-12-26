"""Verify the shortest-path claims against full CORS replays and the packed page."""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import unittest

from tests.test_my_teams import BROWSER, Chromium
from web.render_rewrite import render_rewrite_history
from web.rewrite_history_facts import REWRITE_DATA
from web.schema import init_database

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "website"


def _check(margins, *, target=1, outside=False, **options):
    # Two evenly seeded teams. A positive number is a home win.
    games = [
        {"i": i, "week": i + 1, "home": 0, "away": 1, "hd": 0, "ad": 0,
         "hs": max(m, 0), "as": max(-m, 0), "neutral": True}
        for i, m in enumerate(margins)
    ]
    if outside:
        games[-1].update(away=-1, ad=1)
    season = {
        "year": 2000, "genesis": 2000, "maxWeek": len(games), "games": games, "k": 2,
        "names": ["Alpha", "Beta"],
        "state": {"seen": [0, 0], "hfa": 0, "hfaN": 0, "fcsMean": 0, "otherMean": 0,
                  "fcsVar": 100, "otherVar": 100},
    }
    done = subprocess.run(
        ["node", "scripts/shortest_path_check.js"], cwd=ROOT, capture_output=True, text=True, timeout=10,
        input=json.dumps({"season": season, "target": target, "options": options}),
    )
    if done.returncode:
        raise AssertionError(done.stderr)
    response = json.loads(done.stdout)
    return response["result"], response["solutions"]


@unittest.skipUnless(shutil.which("node"), "needs Node for CORS replay")
class SearchTests(unittest.TestCase):
    def test_exact_minima_match_all_subsets_and_verify_from_week_zero(self):
        for depth in range(4):
            with self.subTest(depth=depth):
                result, solutions = _check([3] * max(1, 2 * depth - 1), target=int(depth > 0))
                self.assertEqual(result["status"], "found" if depth else "already_first")
                self.assertTrue(result["exact"])
                self.assertEqual(result["stats"]["exhaustiveDepth"], depth)
                self.assertEqual(len(solutions[0]), depth)
                self.assertEqual(len(result["flips"]), depth)
                self.assertIn(sorted(f["i"] for f in result["flips"]), solutions)
                self.assertEqual(result["after"]["rank"], 1)
                if not depth:
                    self.assertEqual(result["stats"]["replays"], 0)
                    self.assertEqual(result["before"], result["after"])

    def test_even_a_tiny_budget_checks_all_singles_and_prefers_the_close_game(self):
        result, solutions = _check([3, -43, 49], maxMargin=None, maxReplays=1)
        self.assertIn([2], solutions)
        self.assertIn([0], solutions)
        self.assertEqual(result["stats"]["replays"], 3)
        self.assertEqual(result["scores"], {"0": [0, 3]})
        self.assertEqual(result["flips"][0]["margin"], 3)
        self.assertTrue(result["exact"])
        self.assertLess(result["before"]["lead"], 0)
        self.assertGreater(result["after"]["lead"], 0)

    def test_filter_is_inclusive_and_never_flips_ties_or_non_fbs_games(self):
        for cap, eligible in ((14, 1), (None, 2)):
            result, _ = _check([14, 15, 0, 1], outside=True, maxMargin=cap)
            self.assertEqual(result["stats"]["eligible"], eligible)
        result, solutions = _check([49])
        self.assertEqual((result["status"], result["exact"], solutions), ("no_path", True, []))

    def test_two_flip_ties_favor_one_score_games_then_smaller_total_swing(self):
        for margins, chosen in (([10, 8, 7, 1], [1, 2]), ([8, 9, 4, 3], [1, 3])):
            with self.subTest(margins=margins):
                result, solutions = _check(margins)
                self.assertGreater(len([s for s in solutions if len(s) == 2]), 1)
                self.assertEqual(sorted(f["i"] for f in result["flips"]), chosen)

    def test_no_path_is_only_proven_through_the_checked_depth(self):
        result, solutions = _check([3] * 5, maxFlips=2)
        self.assertEqual((result["status"], result["exact"], solutions), ("no_path", True, []))
        self.assertEqual(result["stats"]["replays"], 15)
        bounded, solutions = _check([3] * 5, maxReplays=6)
        self.assertTrue(solutions)
        self.assertEqual((bounded["status"], bounded["exact"]), ("no_path", False))
        self.assertEqual(bounded["stats"]["replays"], 6)

    def test_a_partial_winning_layer_only_proves_length_when_all_shorter_layers_failed(self):
        pair, _ = _check([3] * 3, maxReplays=4)
        self.assertEqual((len(pair["flips"]), pair["exact"]), (2, True))
        self.assertEqual(pair["stats"]["exhaustiveDepth"], 1)
        triple, _ = _check([3] * 5, maxReplays=12)
        self.assertEqual((len(triple["flips"]), triple["exact"]), (3, False))
        self.assertEqual(triple["stats"]["exhaustiveDepth"], 1)
        self.assertLessEqual(triple["stats"]["replays"], 12)


@unittest.skipUnless(BROWSER, "needs Chromium for the Rewrite History page")
class BrowserTests(unittest.TestCase):
    def test_real_season_paths_and_lab_on_desktop_and_phone(self):
        with closing(sqlite3.connect(":memory:")) as con:
            con.row_factory = sqlite3.Row
            init_database(con)
            markup = render_rewrite_history(con).replace('="/', f'="{ASSETS.as_uri()}/')
        # Use the real packed season and normal loader. Only the file: page's fetch is replaced.
        index = (ASSETS / "cfb/assets" / REWRITE_DATA).read_text(encoding="utf-8")
        seasons = json.loads(index.removeprefix("window.RH_DATA=").removesuffix(";\n"))["seasons"]
        digest = next(row["hash"] for row in seasons if row["y"] == 1899)
        packed = (ASSETS / f"cfb/assets/replay/1899-{digest}.js").read_text(encoding="utf-8")
        fetch = """window.fetch = async url => {
          if (!url.includes("/1899-")) throw Error("offline");
          return {ok: true, json: () => PACKED};
        };""".replace("PACKED", packed)
        with tempfile.TemporaryDirectory() as tmp, closing(Chromium(Path(tmp) / "browser")) as browser:
            page = Path(tmp) / "path.html"
            page.write_text(markup, encoding="utf-8")
            for width in (1280, 390):
                with self.subTest(width=width):
                    browser.new_page((width, 844), before_load=fetch)
                    browser.goto(page.as_uri())
                    self.assertEqual(browser.js("innerWidth"), width)
                    self._exercise(browser)
                    self.assertEqual(browser.errors, [])

    def _exercise(self, browser):
        js = browser.js
        js("""
          window.pathField = id => document.getElementById("rh-path-" + id);
          window.choose = (id, text) => {
            const field = pathField(id);
            field.value = Array.from(field.options).find(opt => opt.textContent.includes(text)).value;
            field.dispatchEvent(new Event("change"));
          };
        """)

        def find():
            browser.click("#rh-path-go")
            browser.wait("!pathField('go').disabled")
            self.assertEqual(js("document.documentElement.scrollWidth - document.documentElement.clientWidth"), 0)
            return js("pathField('result').innerText")

        initial = js("pathField('season').value")
        browser.click('.rh-jump a[href="#shortest-path"]')
        js("choose('season', '1899')")
        browser.wait("!pathField('team').disabled")
        self.assertEqual(js("pathField('team').options.length"), 42)
        js("choose('team', 'Harvard')")
        # Let a timer run mid-search, then cancel before the next batch can finish.
        self.assertTrue(js("""new Promise(resolve => {
          pathField("go").click();
          setTimeout(() => {
            const running = !pathField("cancel").hidden && pathField("go").disabled;
            pathField("cancel").click();
            setTimeout(() => resolve(running), 20);
          }, 0);
        })"""))
        self.assertEqual(js("pathField('status').textContent"), "Search cancelled.")
        self.assertEqual(js("pathField('result').textContent"), "")
        proven = find()
        self.assertEqual(js("document.querySelector('#rh-path-result .rh-tag').textContent"), "Proven shortest")
        for text in ("Harvard", "#2 → #1", "20.37 → 20.40", "−0.49 → +0.53", "Chicago 17, Cornell 6",
                     "Cornell 17, Chicago 6", "22-point swing", "67 replays checked", "67 eligible games"):
            self.assertIn(text, proven)

        js("choose('team', 'Pennsylvania')")
        self.assertIn("Try Any FBS flip", find())
        js("choose('mode', 'Any FBS flip')")
        heuristic = find()
        self.assertIn("HEURISTIC PATH", heuristic)
        self.assertIn("A shorter path may exist", heuristic)
        self.assertEqual(js("document.querySelectorAll('.rh-path-games li').length"), 3)
        browser.click("#rh-path-result button")
        link = "#lab=1899.145.105.191"
        self.assertEqual(js("location.hash"), link)
        self.assertIn("Pennsylvania", js("document.querySelector('#rh-result .rh-verdict').innerText"))
        self.assertEqual(js("Array.from(document.querySelectorAll('#rh-result [data-key]'), input => input.value)"),
                         ["6", "0", "6", "17", "16", "0"])
        self.assertEqual(js("document.documentElement.scrollWidth - document.documentElement.clientWidth"), 0)
        js("choose('team', '#1 Chicago')")
        self.assertIn("Already #1 — 0 flips needed.", find())
        js("choose('team', 'Harvard'); pathField('go').click(); pathField('reset').click()")
        self.assertEqual(js("""[pathField('result').textContent, pathField('season').value, pathField('mode').value,
                               pathField('go').disabled, pathField('cancel').hidden, location.hash]"""),
                         ["", initial, "plausible", False, True, link])
