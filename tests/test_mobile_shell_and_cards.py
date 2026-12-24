"""Tests for Pillar 2A: mobile nav shell, ticker quality filters, universal share cards, and CSS."""

from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from lxml import html

from web.front_ticker import front_ticker_html
from web.nav_shell import FEATURE_NAV_SLOTS, THEME_TOGGLE as SHELL_THEME_TOGGLE, render_nav_shell
from web.render import THEME_TOGGLE as RENDER_THEME_TOGGLE, render_masthead
from web.schema import init_database
from web.share_card import FEATURE_CARD_ASSETS, feature_card_head_html, share_card_controls

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node") or (
    "/home/aryak/.local/bin/node" if Path("/home/aryak/.local/bin/node").is_file() else None
)
SERVING_DB = Path(
    "/home/aryak/.t3/worktrees/sportsrank/t3-4451fc92-cd8fdf2f26d5c079/.scratch/committee/serving.sqlite3"
)


def _make_db() -> sqlite3.Connection:
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    init_database(con)
    return con


def _seed_sport(con: sqlite3.Connection, slug: str, year: int, updated_at: str) -> tuple[int, int]:
    if slug == "cfb":
        name, classification, label = "College football", "FBS", str(year)
    else:
        name, classification, label = "Men’s college basketball", "Division I", f"{year - 1}–{str(year)[-2:]}"
    sport_id = int(con.execute(
        "INSERT INTO sports(slug, name, classification, current_season, updated_at, model_version) "
        "VALUES (?, ?, ?, ?, ?, 'cors-v1')",
        (slug, name, classification, year, updated_at),
    ).lastrowid)
    season_id = int(con.execute(
        "INSERT INTO seasons(sport_id, year, label, is_ranked, is_final, updated_at, latest_checkpoint, has_excitement, model_version) "
        "VALUES (?, ?, ?, 1, 0, ?, '', 1, 'cors-v1')",
        (sport_id, year, label, updated_at),
    ).lastrowid)
    return sport_id, season_id


def _seed_checkpoint(
    con: sqlite3.Connection,
    sport_id: int,
    season_id: int,
    code: str,
    label: str,
    sort_order: int,
    teams: list[tuple[str, int, str]],
    *,
    cutoff_utc: str = "",
) -> tuple[int, dict[str, int]]:
    cp_id = int(con.execute(
        "INSERT INTO checkpoints(season_id, code, label, sort_order, cutoff_utc, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (season_id, code, label, sort_order, cutoff_utc, cutoff_utc),
    ).lastrowid)
    con.execute("UPDATE seasons SET latest_checkpoint = ? WHERE season_id = ?", (code, season_id))
    pids: dict[str, int] = {}
    for school, rank, rating in teams:
        slug = re.sub(r"[^a-z0-9]+", "-", school.lower()).strip("-") or "team"
        con.execute(
            "INSERT OR IGNORE INTO programs(sport_id, slug, canonical_name) VALUES (?, ?, ?)",
            (sport_id, slug, school),
        )
        (pid,) = con.execute(
            "SELECT program_id FROM programs WHERE sport_id = ? AND canonical_name = ?",
            (sport_id, school),
        ).fetchone()
        pids[school] = int(pid)
        con.execute(
            "INSERT INTO rankings(checkpoint_id, program_id, rank, rating, rating_num, record_text, conference) "
            "VALUES (?, ?, ?, ?, ?, '10–2', 'Conf')",
            (cp_id, pid, rank, rating, float(rating)),
        )
    return cp_id, pids


class NavShellTests(unittest.TestCase):
    def setUp(self):
        self.con = _make_db()
        self.addCleanup(self.con.close)

    def _seed_both(self, *, with_old_money: bool = False, with_net: bool = False) -> None:
        cfb_id, cfb_s = _seed_sport(self.con, "cfb", 2026, "2026-12-24T12:00:00+00:00")
        cbb_id, cbb_s = _seed_sport(self.con, "cbb", 2027, "2026-12-24T12:00:00+00:00")
        cfb_cp, cfb_pids = _seed_checkpoint(self.con, cfb_id, cfb_s, "W16", "Week 16", 16, [("Georgia", 1, "29.00")])
        _, cbb_pids = _seed_checkpoint(self.con, cbb_id, cbb_s, "LIVE", "Live", 9990, [("Duke", 1, "24.00")])
        if with_old_money:
            self.con.execute(
                "INSERT INTO rating_sources(checkpoint_id, program_id, inherited, own_prior_weight) VALUES (?, ?, 5.0, 0.25)",
                (cfb_cp, cfb_pids["Georgia"]),
            )
        if with_net:
            self.con.execute(
                "INSERT INTO cbb_net_snapshots(season_id, as_of_date) VALUES (?, '2026-12-24')",
                (cbb_s,),
            )
            self.con.execute(
                "INSERT INTO cbb_net_rankings(season_id, program_id, rank, combined_score, efficiency, efficiency_rank, value, value_rank) "
                "VALUES (?, ?, 1, 1.0, 1.0, 1, 1.0, 1)",
                (cbb_s, cbb_pids["Duke"]),
            )

    def test_preserves_every_existing_masthead_link_and_sport_gating(self):
        cases = [
            ("cfb_only", False, False, False),
            ("both_basic", True, False, False),
            ("both_gated_enabled", True, True, True),
        ]
        for label, has_cbb, with_old_money, with_net in cases:
            with self.subTest(case=label):
                con = _make_db()
                self.addCleanup(con.close)
                cfb_id, cfb_s = _seed_sport(con, "cfb", 2026, "2026-12-24T12:00:00+00:00")
                cfb_cp, cfb_pids = _seed_checkpoint(con, cfb_id, cfb_s, "W16", "Week 16", 16, [("Georgia", 1, "29.00")])
                if with_old_money:
                    con.execute(
                        "INSERT INTO rating_sources(checkpoint_id, program_id, inherited, own_prior_weight) VALUES (?, ?, 4.0, 0.2)",
                        (cfb_cp, cfb_pids["Georgia"]),
                    )
                if has_cbb:
                    cbb_id, cbb_s = _seed_sport(con, "cbb", 2027, "2026-12-24T12:00:00+00:00")
                    _, cbb_pids = _seed_checkpoint(con, cbb_id, cbb_s, "LIVE", "Live", 9990, [("Duke", 1, "24.00")])
                    if with_net:
                        con.execute("INSERT INTO cbb_net_snapshots(season_id, as_of_date) VALUES (?, '2026-12-24')", (cbb_s,))
                        con.execute(
                            "INSERT INTO cbb_net_rankings(season_id, program_id, rank, combined_score, efficiency, efficiency_rank, value, value_rank) "
                            "VALUES (?, ?, 1, 1.0, 1.0, 1, 1.0, 1)",
                            (cbb_s, cbb_pids["Duke"]),
                        )

                legacy_html = render_masthead(con, sport_slug="cfb", active="")
                shell_html = render_nav_shell(con, sport_slug="cfb", active="", include_features=True)
                legacy_doc = html.fromstring(legacy_html)
                shell_doc = html.fromstring(shell_html)

                self.assertEqual(set(shell_doc.xpath("//a/@href")), set(legacy_doc.xpath("//a/@href")))
                self.assertEqual(len(shell_doc.xpath("//a/@href")), len(set(shell_doc.xpath("//a/@href"))))
                self.assertEqual("/cfb/old-money" in shell_doc.xpath("//a/@href"), with_old_money)
                self.assertEqual("/cbb/net" in shell_doc.xpath("//a/@href"), with_net)
                self.assertEqual("/double" in shell_doc.xpath("//a/@href"), has_cbb)

    def test_mobile_drawer_hierarchy_active_states_and_existing_test_compatibility(self):
        self._seed_both(with_old_money=True, with_net=True)
        self.assertEqual(SHELL_THEME_TOGGLE, RENDER_THEME_TOGGLE)

        root_markup = render_nav_shell(self.con, sport_slug="cfb", active="")
        self.assertTrue(root_markup.startswith('<header class="masthead">'))
        self.assertEqual(root_markup.count(RENDER_THEME_TOGGLE), 1)
        # No extra inline <script> tags beyond the single THEME_TOGGLE switch.
        self.assertNotIn("<script", root_markup.replace(RENDER_THEME_TOGGLE, "", 1).lower())

        root_doc = html.fromstring(root_markup)
        # Zero-JS collapsible mobile drawer trigger.
        drawer, = root_doc.xpath("//header/details[@class='mobile-nav-drawer']")
        toggle, = drawer.xpath("summary[@class='mobile-nav-toggle']")
        self.assertEqual(toggle.get("aria-controls"), "site-nav-panel")
        self.assertIn("Menu", toggle.text_content())

        # Exact compatibility with existing masthead XPaths across the test suite.
        menus = root_doc.xpath("//nav/details[@class='nav-menu']")
        self.assertEqual([m.xpath("string(summary)") for m in menus], ["College football", "College basketball"])
        self.assertTrue(all(m.get("name") == "site-nav" for m in menus))
        self.assertEqual(root_doc.xpath("//nav/a/@href"), ["/double", "/watch", "/search", "/changelog"])
        self.assertEqual(root_doc.xpath("//header//a[@href='/watch']/text()"), ["Watch guide"])
        self.assertFalse(root_doc.xpath("//summary[contains(@class,'is-active')]"))

        # Clear 3-group hierarchy separating live rankings, interactive tools, and archive/analysis.
        for menu in menus:
            self.assertEqual(
                menu.xpath(".//span[@class='nav-group-label']/text()"),
                ["Rankings", "Interactive tools", "Archive & analysis"],
            )

        # Single active aria-current="page" and sport trigger highlighting across CFB, CBB, and shared pages.
        for sport, active_key, expected_href, expected_trigger in [
            ("cfb", "old-money", "/cfb/old-money", ["College football"]),
            ("cbb", "movers", "/cbb/movers", ["College basketball"]),
            ("cbb", "net", "/cbb/net", ["College basketball"]),
            ("cfb", "watch", "/watch", []),
            ("cbb", "changelog", "/changelog", []),
            ("cfb", "double", "/double", []),
        ]:
            with self.subTest(sport=sport, active=active_key):
                doc = html.fromstring(render_nav_shell(self.con, sport_slug=sport, active=active_key))
                self.assertEqual(doc.xpath("//header//a[@aria-current='page']/@href"), [expected_href])
                self.assertEqual(doc.xpath("//summary[contains(@class,'is-active')]/text()"), expected_trigger)

    def test_include_features_and_extra_links_slots_and_escaping(self):
        self._seed_both(with_old_money=True, with_net=True)
        doc = html.fromstring(
            render_nav_shell(self.con, sport_slug="cfb", active="poll-mixer", include_features=True)
        )
        hrefs = set(doc.xpath("//header//a/@href"))
        labels = set(doc.xpath("//header//a/text()"))
        for expected_label in (
            "Poll Mixer",
            "Why Are They Above Us?",
            "Couch Wins",
            "Fluke or For Real",
            "Cliché Court",
            "Title Audit",
            "Dead Heat",
            "Thank-You Cards",
            "About",
            "Methodology",
        ):
            self.assertIn(expected_label, labels)
        for slot_items in FEATURE_NAV_SLOTS.values():
            for href, _, _ in slot_items:
                self.assertIn(href, hrefs)
        self.assertEqual(doc.xpath("//header//a[@aria-current='page']/@href"), ["/cfb/poll-mixer"])
        self.assertEqual(doc.xpath("//summary[contains(@class,'is-active')]/text()"), ["College football"])

        # Custom extra_links (both mapping and flat iterable) escape hostile characters cleanly.
        custom_html = render_nav_shell(
            self.con,
            sport_slug="cbb",
            active="custom-tool",
            extra_links={
                "cbb_tools": [("/cbb/custom", "Custom <Tool> & Co", "custom-tool")],
                "shared": [("/feed.xml", "RSS Feed", "feed")],
            },
        )
        self.assertNotIn("<Tool>", custom_html)
        self.assertIn("Custom &lt;Tool&gt; &amp; Co", custom_html)
        custom_doc = html.fromstring(custom_html)
        self.assertEqual(custom_doc.xpath("//header//a[@aria-current='page']/@href"), ["/cbb/custom"])
        self.assertIn("/feed.xml", custom_doc.xpath("//nav/a/@href"))

        flat_doc = html.fromstring(
            render_nav_shell(self.con, extra_links=[("/about", "About", "about")], active="about")
        )
        self.assertEqual(flat_doc.xpath("//header//a[@aria-current='page']/@href"), ["/about"])


class FrontTickerFilterTests(unittest.TestCase):
    def setUp(self):
        self.con = _make_db()
        self.addCleanup(self.con.close)

    def test_non_d1_and_lopsided_low_bev_blowouts_deprioritized_behind_ranked_d1_games(self):
        cfb_id, cfb_s = _seed_sport(self.con, "cfb", 2026, "2026-12-24T13:00:00+00:00")
        cbb_id, cbb_s = _seed_sport(self.con, "cbb", 2027, "2026-12-24T11:00:00+00:00")
        _seed_checkpoint(self.con, cfb_id, cfb_s, "W16", "Week 16", 16, [
            ("Texas", 3, "25.00"), ("Wake Forest", 5, "23.00"),
        ])
        _seed_checkpoint(self.con, cbb_id, cbb_s, "LIVE", "Live", 9990, [
            ("LSU", 21, "17.50"), ("Arizona", 4, "24.00"),
        ], cutoff_utc="2026-12-24T11:00:00+00:00")

        # CFB: FCS blowout in Week 17 vs FBS ranked matchup in Week 17.
        self.con.execute(
            "INSERT INTO games(season_id, week, home_school, away_school, home_division, away_division, "
            "home_handicap, start_utc, game_date, bev) "
            "VALUES (?, 17, 'Texas', 'Tiny FCS', 'fbs', 'fcs', '-42.5', '2026-12-26T17:00:00+00:00', '2026-12-26', 80.0)",
            (cfb_s,),
        )
        self.con.execute(
            "INSERT INTO games(season_id, week, home_school, away_school, home_division, away_division, "
            "home_handicap, start_utc, game_date, bev) "
            "VALUES (?, 17, 'Texas', 'Wake Forest', 'fbs', 'fbs', '-2.5', '2026-12-26T20:00:00+00:00', '2026-12-26', 95.4)",
            (cfb_s,),
        )

        # CBB Dec 27 has ONLY a 56-pt non-D1 blowout and a 38-pt low-BEV D-I blowout.
        # CBB Dec 28 has a real ranked D-I matchup (Washington State @ #21 LSU, -21.1, BEV 10.0).
        self.con.execute(
            "INSERT INTO games(season_id, week, home_school, away_school, home_division, away_division, "
            "home_handicap, start_utc, game_date, bev) "
            "VALUES (?, 8, 'Saint Louis', 'Missouri Baptist', 'd1', 'non-d1', '-56.34', '2026-12-27T20:00:00+00:00', '2026-12-27', 7.8)",
            (cbb_s,),
        )
        self.con.execute(
            "INSERT INTO games(season_id, week, home_school, away_school, home_division, away_division, "
            "home_handicap, start_utc, game_date, bev) "
            "VALUES (?, 8, 'Arizona', 'Incarnate Word', 'd1', 'd1', '-37.76', '2026-12-27T22:00:00+00:00', '2026-12-27', 2.1)",
            (cbb_s,),
        )
        self.con.execute(
            "INSERT INTO games(season_id, week, home_school, away_school, home_division, away_division, "
            "home_handicap, start_utc, game_date, bev) "
            "VALUES (?, 9, 'LSU', 'Washington State', 'd1', 'd1', '-21.10', '2026-12-29T01:00:00+00:00', '2026-12-28', 10.0)",
            (cbb_s,),
        )

        doc = html.fromstring(front_ticker_html(self.con))
        slides = doc.xpath("//div[@class='ticker-spotlight-rotator']/a")
        self.assertEqual(len(slides), 2)
        spotlight_texts = [" ".join(a.text_content().split()) for a in slides]
        self.assertIn("#5 Wake Forest at #3 Texas", spotlight_texts[0])
        self.assertIn("Washington State at #21 LSU", spotlight_texts[1])
        combined = " ".join(spotlight_texts)
        self.assertNotIn("Missouri Baptist", combined)
        self.assertNotIn("Incarnate Word", combined)
        self.assertNotIn("Tiny FCS", combined)

        upcoming_text = doc.xpath("string(//div[contains(@class,'ticker-panel-upcoming')])")
        self.assertNotIn("Missouri Baptist", upcoming_text)
        self.assertNotIn("Incarnate Word", upcoming_text)
        self.assertNotIn("Tiny FCS", upcoming_text)
        self.assertIn("Washington State", upcoming_text)
        self.assertIn("Wake Forest", upcoming_text)

    def test_falls_back_cleanly_when_fixture_only_contains_non_d1_games(self):
        cbb_id, cbb_s = _seed_sport(self.con, "cbb", 2027, "2026-12-24T11:00:00+00:00")
        _seed_checkpoint(self.con, cbb_id, cbb_s, "LIVE", "Live", 9990, [("Saint Louis", 45, "11.00")],
                         cutoff_utc="2026-12-24T11:00:00+00:00")
        self.con.execute(
            "INSERT INTO games(season_id, week, home_school, away_school, home_division, away_division, "
            "home_handicap, start_utc, game_date, bev) "
            "VALUES (?, 8, 'Saint Louis', 'Missouri Baptist', 'd1', 'non-d1', '-56.34', '2026-12-27T20:00:00+00:00', '2026-12-27', 7.8)",
            (cbb_s,),
        )
        markup = front_ticker_html(self.con)
        self.assertTrue(markup)
        doc = html.fromstring(markup)
        spotlight, = doc.xpath("//a[@class='ticker-spotlight']")
        self.assertIn("Missouri Baptist", spotlight.text_content())

    @unittest.skipUnless(SERVING_DB.is_file(), "Read-only committee serving snapshot not present")
    def test_dec24_serving_snapshot_excludes_non_d1_blowouts_from_spotlight_and_marquee(self):
        con = sqlite3.connect(f"file:{SERVING_DB}?mode=ro&immutable=1", uri=True)
        con.row_factory = sqlite3.Row
        self.addCleanup(con.close)
        doc = html.fromstring(front_ticker_html(con))
        spotlight_text = " ".join(
            " ".join(a.text_content().split()) for a in doc.xpath("//a[contains(@class,'ticker-spotlight')]")
        )
        upcoming_text = doc.xpath("string(//div[contains(@class,'ticker-panel-upcoming')])")
        for non_d1 in ("Missouri Baptist", "Pfeiffer", "McDaniel", "Cleary University"):
            self.assertNotIn(non_d1, spotlight_text)
            self.assertNotIn(non_d1, upcoming_text)
        self.assertIn("Washington State at #21 LSU", spotlight_text)
        self.assertIn("#3 Texas vs #5 Wake Forest", upcoming_text)


class ShareCardTests(unittest.TestCase):
    def test_controls_escaping_xss_safety_and_json_roundtrip(self):
        hostile_title = 'Texas A&M <script>alert("xss")</script> \'Quote\''
        hostile_headline = 'Why #3 Texas > #5 Wake Forest "by +1.37" & <img src=x onerror=alert(1)>'
        markup = share_card_controls(
            'card-"id" <x>',
            filename="../evil/path/texas vs wake?.png",
            canonical_url='https://sportsrank.top/cfb/why-above?a=texas&b=wake" onclick="alert(1)',
            eyebrow="CFB · 2026 · Why Are They Above Us?",
            title=hostile_title,
            headline=hostile_headline,
            subtitle="Indirect games & preseason carryover\u2028Line 2",
            rows=(
                ("Own games", "+12.59", "rise"),
                ("Opponent preseason", "+4.10"),
                {"label": "Non-played <games>", "value": "+7.95", "tone": "true"},
            ),
            footer="sportsrank.top",
            mark_path="/cfb/assets/program-marks/texas.png",
        )
        self.assertNotIn("<script>", markup)
        self.assertNotIn("<img ", markup)
        self.assertNotIn('onclick="alert(1)"', markup)

        doc = html.fromstring(markup)
        bar, = doc.xpath("//div[@class='share-card-bar']")
        buttons = bar.xpath(".//div[@class='share-card-actions']/button")
        self.assertEqual([b.text_content().strip() for b in buttons], ["Copy link", "Save image", "Share image"])
        self.assertTrue(all(b.get("type") == "button" for b in buttons))

        spec = json.loads(bar.get("data-card-spec"))
        self.assertEqual(spec["filename"], "texas-vs-wake-.png")
        self.assertEqual(spec["title"], hostile_title)
        self.assertEqual(spec["headline"], hostile_headline)
        self.assertEqual(spec["eyebrow"], "CFB · 2026 · Why Are They Above Us?")
        self.assertEqual(spec["footer"], "sportsrank.top")
        self.assertEqual(spec["markPath"], "/cfb/assets/program-marks/texas.png")
        self.assertEqual(
            spec["rows"],
            [
                {"label": "Own games", "value": "+12.59", "tone": "rise"},
                {"label": "Opponent preseason", "value": "+4.10"},
                {"label": "Non-played <games>", "value": "+7.95", "tone": "true"},
            ],
        )

    def test_sanitizes_dangerous_url_and_mark_schemes(self):
        markup = share_card_controls(
            "bad-urls",
            filename="receipt",
            canonical_url="javascript:alert(1)",
            eyebrow="Audit",
            title="Title",
            headline="Headline",
            mark_path="data:image/svg+xml,<svg onload=alert(1)>",
        )
        doc = html.fromstring(markup)
        bar, = doc.xpath("//div[@class='share-card-bar']")
        spec = json.loads(bar.get("data-card-spec"))
        self.assertEqual(spec["url"], "https://sportsrank.top/")
        self.assertEqual(spec["markPath"], "")
        self.assertEqual(spec["filename"], "receipt.png")
        self.assertNotIn("javascript:", markup.lower())
        self.assertNotIn("data:image", markup.lower())

    def test_feature_card_head_html_uses_versioned_digests_when_available(self):
        plain = feature_card_head_html()
        for asset in FEATURE_CARD_ASSETS:
            self.assertIn(asset, plain)

        con = _make_db()
        self.addCleanup(con.close)
        con.execute("INSERT INTO meta(key, value) VALUES ('asset_hash:/cfb/assets/feature-card.js', 'abc123')")
        versioned = feature_card_head_html(con)
        self.assertIn("/cfb/assets/feature-card.js?v=abc123", versioned)

    def test_nav_shell_and_share_card_import_with_stdlib_only(self):
        repo_web = ROOT / "web"
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copytree(repo_web, Path(tmp) / "web", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            code = (
                "import sys; sys.path.insert(0, sys.argv[1]); "
                "import web.nav_shell, web.share_card; "
                "out = web.share_card.share_card_controls('t', filename='t.png', "
                "canonical_url='https://sportsrank.top/cfb', eyebrow='CFB', title='T', headline='H'); "
                "assert 'Copy link' in out and 'Save image' in out and 'Share image' in out"
            )
            result = subprocess.run(
                [sys.executable, "-I", "-c", code, tmp],
                cwd=tmp,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)


class FeatureCardJsRuntimeTests(unittest.TestCase):
    @unittest.skipUnless(NODE, "Node.js is required to exercise feature-card.js canvas rendering")
    def test_feature_card_autobinds_multiple_bars_and_stays_crop_safe_without_overlaps(self):
        bar1_html = share_card_controls(
            "why-above-card",
            filename="texas-vs-wake.png",
            canonical_url="https://sportsrank.top/cfb/why-above?a=texas&b=wake-forest",
            eyebrow="CFB · 2026 · Why Are They Above Us?",
            title="Rating Receipt",
            headline="#3 Texas (+24.64) vs. #5 Wake Forest",
            subtitle="58% of Texas’s CORS rating comes from indirect games and preseason priors.",
            rows=(
                ("Own games played", "+12.59", "rise"),
                ("Opponent preseason prior", "+4.10", "rise"),
                ("Non-played indirect games", "+7.95", "true"),
                ("Head-to-head gap vs. Wake", "+1.37", "mixed"),
            ),
            footer="sportsrank.top",
            mark_path="/cfb/assets/program-marks/texas.png",
        )
        bar2_html = share_card_controls(
            "cliche-verdict-card",
            filename="cliche-trap-games.png",
            canonical_url="https://sportsrank.top/cfb/cliche-court#trap-games",
            eyebrow="Cliché Court · 130 Years of Pregame Lines",
            title="Trap Games",
            headline="Myth: Big favorites looking ahead to a rival actually beat the spread by +0.2 pts",
            subtitle="Verdict across 4,812 games since 1950",
            rows=(),
            footer="sportsrank.top",
        )
        spec1 = html.fromstring(bar1_html).get("data-card-spec")
        spec2 = html.fromstring(bar2_html).get("data-card-spec")

        harness = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const [libPath, featPath, spec1, spec2] = process.argv.slice(1);

const draws = [];
const ctx = {
  measureText(text) {
    const size = parseInt((this.font || "20px").match(/(\d+)px/)[1], 10);
    return {width: size * text.length * 0.55};
  },
  fillText(label, x, y, maxWidth) {
    const width = Math.min(maxWidth || Infinity, this.measureText(label).width);
    const left = this.textAlign === "right" ? x - width : x;
    const height = parseInt((this.font || "20px").match(/(\d+)px/)[1], 10);
    draws.push({label, left, top: y - height / 2, right: left + width, bottom: y + height / 2});
  },
  drawImage(image, left, top, width, height) {
    draws.push({label: image.alt || "mark", left, top, right: left + width, bottom: top + height});
  },
  fillRect() {},
};

function makeBar(specStr) {
  const link = {href: JSON.parse(specStr).url, hidden: true, focus() {}};
  const copy = {dataset: {copyUrl: JSON.parse(specStr).url}, addEventListener(e, fn) { this[e] = fn; }};
  const save = {hidden: true, disabled: false, addEventListener(e, fn) { this[e] = fn; }};
  const share = {hidden: true, disabled: false, addEventListener(e, fn) { this[e] = fn; }};
  const status = {textContent: ""};
  const map = {
    "[data-share-link]": link,
    "[data-share-copy]": copy,
    "[data-share-save]": save,
    "[data-share-native]": share,
    "[data-share-status]": status,
  };
  const bar = {
    dataset: {cardSpec: specStr},
    getAttribute(name) { return name === "data-card-spec" ? this.dataset.cardSpec : null; },
    querySelector(sel) { return map[sel] || null; },
    _controls: {link, copy, save, share, status},
  };
  return bar;
}

const bar1 = makeBar(spec1);
const bar2 = makeBar(spec2);
const copied = [];
const shared = [];
const downloads = [];
const canvas = {getContext: () => ctx, toBlob: (done, type) => done({type})};

class FakeImage {
  set src(val) {
    this._src = val;
    this.alt = "mark:" + val;
    this.naturalWidth = 500;
    this.naturalHeight = 500;
    if (this.onload) this.onload();
  }
  async decode() {}
}
class File {
  constructor(parts, name, {type}) { Object.assign(this, {parts, name, type}); }
}

const document = {
  querySelector: () => null,
  querySelectorAll(sel) {
    if (sel === ".share-card-bar[data-card-spec]") return [bar1, bar2];
    return [];
  },
  createElement(tag) {
    if (tag === "canvas") return canvas;
    const dl = {click() { downloads.push({href: this.href, download: this.download}); }, remove() {}};
    return dl;
  },
  fonts: {load: async () => {}},
  body: {append() {}},
};

const navigator = {
  clipboard: {writeText: async text => { copied.push(text); }},
  canShare: ({files}) => files[0].type === "image/png",
  share: async ({files}) => { shared.push(files[0]); },
};

const context = vm.createContext({
  document,
  navigator,
  window: {isSecureContext: true},
  Image: FakeImage,
  File,
  HTMLCanvasElement: {prototype: canvas},
  URL: {createObjectURL: blob => { assert.equal(blob.type, "image/png"); return "blob:feature"; }},
  setTimeout() {},
});

vm.runInContext(fs.readFileSync(libPath, "utf8"), context);
vm.runInContext(fs.readFileSync(featPath, "utf8"), context);

function checkCropAndOverlap(tag) {
  assert.deepEqual([canvas.width, canvas.height], [960, 540], tag);
  for (const [i, a] of draws.entries()) {
    for (const b of draws.slice(i + 1)) {
      const disjoint = a.right <= b.left || b.right <= a.left || a.bottom <= b.top || b.bottom <= a.top;
      assert.ok(disjoint, `${tag}: "${a.label}" overlaps "${b.label}"`);
    }
  }
  for (const aspect of [808 / 454, 3 / 2, 1.91]) {
    const cropX = Math.max(0, (960 - 540 * aspect) / 2);
    const cropY = Math.max(0, (540 - 960 / aspect) / 2);
    for (const {label, left, top, right, bottom} of draws) {
      assert.ok(
        left >= cropX && right <= 960 - cropX && top >= cropY && bottom <= 540 - cropY,
        `${tag}: "${label}" (${left},${top},${right},${bottom}) cropped at aspect ${aspect}`
      );
    }
  }
}

(async () => {
  // Both bars bound independently and revealed Save + Share buttons.
  assert.equal(bar1._controls.save.hidden, false);
  assert.equal(bar1._controls.share.hidden, false);
  assert.equal(bar2._controls.save.hidden, false);
  assert.equal(bar2._controls.share.hidden, false);

  await bar1._controls.copy.click();
  await bar2._controls.copy.click();
  assert.deepEqual(copied, [
    "https://sportsrank.top/cfb/why-above?a=texas&b=wake-forest",
    "https://sportsrank.top/cfb/cliche-court#trap-games",
  ]);
  assert.equal(bar1._controls.status.textContent, "Link copied.");

  // Render card 1 (mark + 4 rows).
  draws.length = 0;
  await bar1._controls.save.click();
  assert.equal(downloads.at(-1).download, "texas-vs-wake.png");
  checkCropAndOverlap("bar1");
  const labels1 = draws.map(d => d.label);
  assert.ok(labels1.includes("mark:/cfb/assets/program-marks/texas.png"));
  assert.ok(labels1.includes("sportsrank.top"));
  assert.ok(labels1.includes("Own games played"));
  assert.ok(labels1.includes("+12.59"));

  // Render card 2 (0 rows, long wrapping headline, no mark).
  draws.length = 0;
  await bar2._controls.save.click();
  assert.equal(downloads.at(-1).download, "cliche-trap-games.png");
  checkCropAndOverlap("bar2");
  assert.ok(draws.map(d => d.label).includes("sportsrank.top"));

  // Dynamic data-card-spec update refreshes Share image without re-binding.
  await bar1._controls.share.click();
  assert.equal(shared.at(-1).name, "texas-vs-wake.png");
  const updated = JSON.parse(bar1.dataset.cardSpec);
  updated.filename = "custom-poll.png";
  updated.headline = "Custom Poll: #1 Georgia";
  bar1.dataset.cardSpec = JSON.stringify(updated);
  draws.length = 0;
  await bar1._controls.share.click();
  assert.equal(shared.at(-1).name, "custom-poll.png");
  assert.ok(draws.map(d => d.label).includes("Custom Poll: #1 Georgia"));
})().catch(err => { console.error(err); process.exitCode = 1; });
"""
        result = subprocess.run(
            [
                NODE,
                "-e",
                harness,
                str(ROOT / "website/cfb/assets/spread-card.js"),
                str(ROOT / "website/cfb/assets/feature-card.js"),
                spec1,
                spec2,
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)


class StylesheetSelectorTests(unittest.TestCase):
    def test_required_mobile_shell_sticky_and_feature_selectors_and_dark_mode_parity(self):
        record_css = (ROOT / "website/cfb/assets/record-book.css").read_text(encoding="utf-8")
        spread_css = (ROOT / "website/cfb/assets/spread-card.css").read_text(encoding="utf-8")

        # Mirror parity required by check_checkout.py.
        self.assertEqual(record_css, (ROOT / "cfb/assets/record-book.css").read_text(encoding="utf-8"))
        self.assertEqual(spread_css, (ROOT / "cfb/assets/spread-card.css").read_text(encoding="utf-8"))
        self.assertEqual(
            (ROOT / "website/cfb/assets/spread-card.js").read_text(encoding="utf-8"),
            (ROOT / "cfb/assets/spread-card.js").read_text(encoding="utf-8"),
        )

        # Mobile shell & collapsible drawer.
        for selector in (
            ".mobile-nav-drawer",
            ".mobile-nav-toggle",
            "@media (max-width: 768px)",
            ".masthead:has(.mobile-nav-drawer[open]) > nav",
        ):
            self.assertIn(selector, record_css)

        # Sticky columns & scroll shadows.
        for snippet in (
            "position: sticky;",
            "left: 0;",
            "--scroll-shadow",
            ".bracket-odds",
            "table#race",
            ".bubble-table",
            '[aria-label="Rankings and games"]',
            ".remaining-table",
        ):
            self.assertIn(snippet, record_css)

        # First-class newspaper-almanac classes for upcoming features.
        for cls in (
            ".team-file",
            ".team-file-header",
            ".team-file-grid",
            ".file-panel",
            ".file-panel-label",
            ".file-panel-headline",
            ".file-panel-verdict",
            ".file-panel-link",
            ".share-card-bar",
            ".share-card-actions",
            ".quadrant-chart",
            ".attribution-bar",
            ".receipt-table",
            ".verdict-badge",
            ".verdict-badge.is-true",
            ".verdict-badge.is-myth",
            ".verdict-badge.is-mixed",
        ):
            self.assertIn(cls, record_css)

        for cls in (".share-card-bar", ".share-card-actions"):
            self.assertIn(cls, spread_css)

        # Balanced braces on both stylesheets.
        for name, text in (("record-book.css", record_css), ("spread-card.css", spread_css)):
            stripped = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
            depth = 0
            for line in stripped.splitlines():
                depth += line.count("{") - line.count("}")
                self.assertGreaterEqual(depth, 0, f"Extra closing brace in {name}")
            self.assertEqual(depth, 0, f"Unclosed brace in {name}")


if __name__ == "__main__":
    unittest.main()
