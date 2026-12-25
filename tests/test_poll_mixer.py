"""Tests for Poll Mixer ("Build Your Own CORS"): renderer HTML, XSS safety, and Node checks."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import unittest

from lxml import html

from web.render_poll_mixer import PATH, PRESETS, STYLE_MODES, render_poll_mixer
from web.rewrite_history_facts import POLL_DATA
from web.schema import SCHEMA_DDL

ROOT = Path(__file__).resolve().parents[1]
ENGINE_JS = ROOT / "website" / "cfb" / "assets" / "rewrite-history-engine.js"
MIXER_JS = ROOT / "website" / "cfb" / "assets" / "poll-mixer.js"
POLL_CHECK_JS = ROOT / "scripts" / "poll_mixer_check.js"
REWRITE_CHECK_JS = ROOT / "scripts" / "rewrite_history_check.js"


def _node_binary() -> str | None:
    found = shutil.which("node")
    if found:
        return found
    fallback = Path("/home/aryak/.local/bin/node")
    return str(fallback) if fallback.is_file() else None


def _minimal_db() -> sqlite3.Connection:
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA_DDL)
    con.execute(
        "INSERT INTO sports (sport_id, slug, name, classification, current_season, updated_at, model_version) "
        "VALUES (1, 'cfb', 'College football', 'FBS', 2026, '2026-12-24', 'v1.1.0')"
    )
    con.commit()
    return con


class PollMixerRenderTests(unittest.TestCase):
    def setUp(self):
        self.con = _minimal_db()
        self.addCleanup(self.con.close)

    def test_path_and_document_metadata(self):
        self.assertEqual(PATH, "/cfb/poll-mixer")
        markup = render_poll_mixer(self.con)
        doc = html.fromstring(markup)

        self.assertEqual(doc.findtext(".//title"), "Poll Mixer: Build Your Own CORS | SportsRank")
        self.assertEqual(doc.find(".//h1").text_content().strip(), "Build Your Own CORS")

        body = doc.find(".//body")
        self.assertIn("record-book", body.get("class", ""))
        self.assertIn("poll-mixer", body.get("class", ""))

        canonical = doc.xpath("//link[@rel='canonical']/@href")
        self.assertEqual(canonical, ["https://sportsrank.top/cfb/poll-mixer"])

        desc = doc.xpath("//meta[@name='description']/@content")
        self.assertEqual(len(desc), 1)
        self.assertTrue(40 <= len(desc[0]) <= 160)

        og_url = doc.xpath("//meta[@property='og:url']/@content")
        self.assertEqual(og_url, ["https://sportsrank.top/cfb/poll-mixer"])

        css_hrefs = doc.xpath("//link[@rel='stylesheet']/@href")
        self.assertIn("/cfb/assets/record-book.css", css_hrefs)
        self.assertIn("/cfb/assets/poll-mixer.css", css_hrefs)
        self.assertLess(
            css_hrefs.index("/cfb/assets/record-book.css"),
            css_hrefs.index("/cfb/assets/poll-mixer.css"),
        )

        deferred = doc.xpath("//script[@defer]/@src")
        self.assertEqual(
            deferred,
            [
                f"/cfb/assets/{POLL_DATA}",
                "/cfb/assets/rewrite-history-engine.js",
                "/cfb/assets/replay-seasons.js",
                "/cfb/assets/poll-mixer.js",
            ],
        )

        ld_nodes = doc.xpath("//script[@type='application/ld+json']")
        self.assertEqual(len(ld_nodes), 1)
        ld = json.loads(ld_nodes[0].text)
        self.assertEqual(ld["@type"], "BreadcrumbList")
        self.assertEqual(ld["itemListElement"][-1]["item"], "https://sportsrank.top/cfb/poll-mixer")

    def test_presets_controls_and_no_math_jargon_on_labels(self):
        markup = render_poll_mixer(self.con)
        doc = html.fromstring(markup)

        preset_texts = [el.text_content().strip() for el in doc.xpath("//*[@id='pm-presets']//button[@data-preset]")]
        self.assertEqual(preset_texts, [label for _, label, _ in PRESETS])
        self.assertEqual(
            preset_texts,
            [
                "Standard CORS",
                "Zero Preseason",
                "No Style Points (Cap 14)",
                "What Have You Done Lately?",
                "Win/Loss Only",
                "Zero Preseason + Cap 14",
            ],
        )

        style_texts = [el.text_content().strip() for el in doc.xpath("//*[@id='pm-style-group']//button[@data-style]")]
        self.assertEqual(style_texts, [label for _, label in STYLE_MODES])

        fcs_texts = [el.text_content().strip() for el in doc.xpath("//*[@id='pm-fcs-group']//button[@data-fcs]")]
        self.assertEqual(fcs_texts, ["Include", "Exclude"])

        # All five fan-language dial controls and interactive outputs are present.
        for element_id in (
            "pm-season", "pm-preseason", "pm-style-group", "pm-recency",
            "pm-hfa", "pm-hfa-auto", "pm-fcs-group",
            "pm-copy-link", "pm-save-card", "pm-share-card", "pm-reset",
            "pm-top1-badge", "pm-risers", "pm-fallers", "pm-churn-lists",
            "pm-table", "pm-tbody", "pm-team-search", "pm-toggle-all", "pm-method",
        ):
            self.assertEqual(len(doc.xpath(f"//*[@id='{element_id}']")), 1, f"Missing #{element_id}")

        # Visible dial controls must use fan language, not raw model constant names.
        dials_text = doc.xpath("string(//*[@class='pm-dials'])")
        for jargon in ("SIGMA_WK", "VAR_WEEK", "CARRY_TOTAL", "INITIAL_SD", "HFA_MEMORY", "sigmaWk"):
            self.assertNotIn(jargon, dials_text)

        # Expandable methodology section carries the exact math mapping.
        method_summary = doc.xpath("string(//*[@id='pm-method']/summary)").strip()
        self.assertEqual(method_summary, "How the dials map to CORS")
        method_text = doc.xpath("string(//*[@id='pm-method'])")
        for term in ("preseasonWeight", "marginCap", "winOnly", "sigmaWk", "hfaOverride", "useFcs"):
            self.assertIn(term, method_text)

    def test_valid_query_params_set_sanitized_init_attributes(self):
        markup = render_poll_mixer(
            self.con,
            query={"year": "2023", "pre": "0", "cap": "14", "rec": "3.5", "hfa": "1.5", "fcs": "0"},
        )
        app = html.fromstring(markup).xpath("//*[@id='pm-app']")[0]
        self.assertEqual(app.get("data-init-year"), "2023")
        self.assertEqual(app.get("data-init-pre"), "0")
        self.assertEqual(app.get("data-init-cap"), "14")
        self.assertEqual(app.get("data-init-rec"), "3.5")
        self.assertEqual(app.get("data-init-hfa"), "1.50")
        self.assertEqual(app.get("data-init-fcs"), "0")
        self.assertIsNone(app.get("data-init-win"))

        win_markup = render_poll_mixer(self.con, query={"year": "2023", "win": "1", "cap": "14"})
        win_app = html.fromstring(win_markup).xpath("//*[@id='pm-app']")[0]
        self.assertEqual(win_app.get("data-init-win"), "1")
        self.assertIsNone(win_app.get("data-init-cap"))

    def test_hostile_query_params_and_meta_do_not_inject_xss(self):
        hostile_query = {
            "year": "<script>alert(1)</script>",
            "pre": '" onmouseover="alert(2)',
            "cap": "14<svg onload=alert(3)>",
            "win": "<img src=x onerror=alert(4)>",
            "rec": "999999",
            "hfa": "javascript:alert(5)",
            "fcs": "';DROP TABLE sports;--",
            "<script>evil</script>": "1",
        }
        markup = render_poll_mixer(self.con, query=hostile_query)
        baseline = render_poll_mixer(self.con)
        self.assertEqual(markup, baseline)
        for bad in (
            "<script>alert(1)",
            "onmouseover=",
            "<svg onload=",
            "onerror=",
            "javascript:alert",
            "DROP TABLE",
            "<script>evil",
        ):
            self.assertNotIn(bad, markup)

        doc = html.fromstring(markup)
        app = doc.xpath("//*[@id='pm-app']")[0]
        init_attrs = [k for k in app.attrib if k.startswith("data-init-")]
        self.assertEqual(init_attrs, [])

        # Verify DB meta asset hashes are escaped safely if tampered.
        self.con.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?)",
            ("asset_hash:/cfb/assets/poll-mixer.css", 'abc"><script>alert(9)</script>'),
        )
        tampered = render_poll_mixer(self.con)
        self.assertNotIn('"><script>alert(9)</script>', tampered)
        self.assertIn("&quot;&gt;&lt;script&gt;alert(9)&lt;/script&gt;", tampered)

    def test_non_finite_numeric_query_params_do_not_crash(self):
        baseline = render_poll_mixer(self.con)
        for bad_query in (
            {"pre": "inf"},
            {"pre": "-inf"},
            {"pre": "1e999"},
            {"pre": "nan"},
            {"rec": "inf"},
            {"rec": "nan"},
            {"hfa": "inf"},
            {"hfa": "-inf"},
            {"hfa": "nan"},
        ):
            with self.subTest(query=bad_query):
                markup = render_poll_mixer(self.con, query=bad_query)
                self.assertEqual(markup, baseline)
                app = html.fromstring(markup).xpath("//*[@id='pm-app']")[0]
                self.assertEqual([k for k in app.attrib if k.startswith("data-init-")], [])

    def test_renders_against_readonly_serving_db_if_present(self):
        serving = Path(
            "/home/aryak/.t3/worktrees/sportsrank/t3-4451fc92-cd8fdf2f26d5c079/.scratch/committee/serving.sqlite3"
        )
        if not serving.is_file():
            self.skipTest("local read-only serving DB not present")
        con = sqlite3.connect(f"file:{serving}?mode=ro&immutable=1", uri=True)
        con.row_factory = sqlite3.Row
        self.addCleanup(con.close)
        markup = render_poll_mixer(con, query={"year": "2026", "pre": "0", "cap": "14"})
        doc = html.fromstring(markup)
        self.assertEqual(doc.xpath("//link[@rel='canonical']/@href"), ["https://sportsrank.top/cfb/poll-mixer"])
        app = doc.xpath("//*[@id='pm-app']")[0]
        self.assertEqual(app.get("data-init-year"), "2026")
        self.assertEqual(app.get("data-init-pre"), "0")
        self.assertEqual(app.get("data-init-cap"), "14")


class PollMixerNodeChecks(unittest.TestCase):
    @unittest.skipUnless(_node_binary(), "needs node")
    def test_js_syntax_check(self):
        node = _node_binary()
        res = subprocess.run(
            [node, "--check", str(MIXER_JS), str(ENGINE_JS)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, res.stderr)

    @unittest.skipUnless(_node_binary(), "needs node")
    def test_poll_mixer_check_script_passes(self):
        node = _node_binary()
        res = subprocess.run(
            [node, str(POLL_CHECK_JS)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
        self.assertIn("ALL POLL MIXER CHECKS PASSED.", res.stdout)

    @unittest.skipUnless(_node_binary(), "needs node")
    def test_rewrite_history_check_script_unchanged(self):
        node = _node_binary()
        payload = {
            "seasons": [
                {
                    "year": 2002,
                    "genesis": 2002,
                    "k": 3,
                    "names": ["Alpha", "Beta", "Gamma"],
                    "ids": [0, 1, 2],
                    "state": {
                        "fast": [0.0, 0.0, 0.0],
                        "slow": [0.0, 0.0, 0.0],
                        "variance": [144.0, 144.0, 144.0],
                        "seen": [0, 0, 0],
                        "fcsMean": -26.0,
                        "fcsVar": 25.0,
                        "otherMean": -22.0,
                        "otherVar": 49.0,
                        "hfa": 3.0,
                        "hfaN": 0.0,
                    },
                    "maxWeek": 2,
                    "games": [
                        {"i": 0, "week": 1, "home": 0, "away": 1, "hd": 0, "ad": 0, "hs": 28, "as": 14, "neutral": False},
                        {"i": 1, "week": 2, "home": 1, "away": 2, "hd": 0, "ad": 0, "hs": 21, "as": 10, "neutral": False},
                    ],
                }
            ],
            "flips": [
                {"season": 0, "scores": {"0": [14, 28]}, "full": True, "chain": 0},
            ],
        }
        res = subprocess.run(
            [node, str(REWRITE_CHECK_JS)],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        got = json.loads(res.stdout)
        self.assertEqual(len(got["baseline"]), 1)
        self.assertEqual(len(got["flips"]), 1)
        self.assertEqual(got["baseline"][0]["rank"][0], 1)
        self.assertNotEqual(got["flips"][0]["cors"], got["baseline"][0]["cors"])


if __name__ == "__main__":
    unittest.main()
