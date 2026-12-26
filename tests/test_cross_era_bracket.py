"""Cross-era brackets: presets, edits, picks, exact odds, and the whole journey in headless Chromium."""

from __future__ import annotations

from contextlib import closing
import itertools
import json
import mimetypes
import os
from pathlib import Path
import random
import re
import sqlite3
import tempfile
import threading
import unittest
from unittest import mock
from urllib.parse import parse_qsl, urlencode, urlsplit
from wsgiref.simple_server import make_server

from lxml import html

from scripts.review_change import INTERNAL
from tests.front_fixtures import seed_season, seed_sport
from tests.test_my_teams import BROWSER, DESKTOP, PHONE, Chromium
from web.app import _QuietHandler, _ThreadingWSGIServer
from web.cross_era_bracket import MODERN, PRESETS, SIZES, build_bracket
from web.render import _win_probability
from web.render_cross_era_bracket import render_cross_era_bracket
from web.render_matchup import price_matchup, render_matchup
from web.schema import connect_readonly, init_database

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "website/cfb/assets"
SCHOOLS = [*(f"School {n:02d}" for n in range(1, 21)), "Georgia", "Duke", "Texas A&M", "Hawai‘i"]
FINAL_YEARS = range(1996, 2026)


def text(node) -> str:
    return " ".join(" ".join(node.itertext()).split())


def build_database(path: Path) -> None:
    """Both sports, 30 completed seasons and one in progress. Hawai‘i only has the last two completed ones."""
    with closing(sqlite3.connect(path)) as con, con:
        init_database(con)
        for slug, offset in (("cfb", 0), ("cbb", 1)):
            now = 2026 + offset
            sport, active = seed_sport(con, slug, now, "2026-12-20T00:00:00+00:00")
            ids = {}
            for name in SCHOOLS:
                key = re.sub(r"[^a-z0-9]+", "-", name.lower())
                ids[name] = con.execute("INSERT INTO programs(sport_id,slug,canonical_name) VALUES (?,?,?)",
                                        (sport, key, name)).lastrowid
            con.execute("INSERT INTO program_aliases(sport_id,alias_slug,program_id) VALUES (?,'uga',?)", (sport, ids["Georgia"]))
            rng = random.Random(slug)
            for year in (*(y + offset for y in FINAL_YEARS), now):
                season = active if year == now else seed_season(con, sport, year, str(year), "2026-01-01T00:00:00+00:00", is_final=1)
                field = [n for n in SCHOOLS if n != "Hawai‘i" or now - 2 <= year < now]
                ratings = sorted((round(rng.uniform(-10, 36), 2) for _ in field), reverse=True)
                rng.shuffle(field)
                con.executemany(
                    "INSERT INTO season_members(season_id,program_id,rank,rating,record_text,conference) VALUES (?,?,?,?,?,'Conf')",
                    [(season, ids[name], rank, rating, f"{30 - rank}-{rank}") for rank, (name, rating) in enumerate(zip(field, ratings), 1)])
                if slug == "cbb" and year != now:
                    # The runner-up in the ratings won the tournament.
                    con.execute("INSERT INTO ncaa_champions(sport_id,year,winner,record,runner_up,score) VALUES (?,?,?,'','','')",
                                (sport, year, field[1]))


def serving_database() -> Path | None:
    candidate = os.environ.get("SPORTSRANK_TEST_SERVING_DB")
    return Path(candidate).resolve(strict=True) if candidate else None


class BracketChecks:
    """Everything true of any archive. Runs on the fixture and on a real release."""

    con: sqlite3.Connection

    def sport(self, slug):
        return self.con.execute("SELECT * FROM sports WHERE slug=?", (slug,)).fetchone()

    def build(self, slug, query=""):
        return build_bracket(self.con, self.sport(slug), dict(parse_qsl(query)))

    def page(self, slug, query=""):
        return html.fromstring(render_cross_era_bracket(self.con, slug, dict(parse_qsl(query))))

    def follow(self, slug, page, **changes):
        """Submit the page's own form, as a browser without the script does."""
        form = page.get_element_by_id("ceb-form")
        self.assertEqual((form.get("method"), form.get("action")), ("get", f"/{slug}/cross-era-bracket"))
        return self.page(slug, urlencode(dict(form.form_values()) | changes))

    def share_query(self, page):
        return urlsplit(page.get_element_by_id("ceb-app").get("data-url")).query

    def picks(self, page):
        return {r.get("name"): r.get("value") for r in page.xpath("//fieldset//input[@checked]")}

    def lineup(self, page):
        return page.xpath("//form[@id='ceb-form']/input[@name='teams']/@value")[0].split(",")

    def play(self, slug, page, choose=0):
        """Pick every game through the final, one round at a time."""
        rounds = {4: 2, 8: 3, 16: 4}[len(self.lineup(page))]
        for number in range(1, rounds + 1):
            chosen = {}
            for game in page.xpath(f"//fieldset[starts-with(@id, 'r{number}g')]"):
                options = game.xpath(".//input[@value!='']/@value")
                self.assertEqual(len(options), 2, game.get("id"))
                chosen[game.get("id")] = options[choose]
            page = self.follow(slug, page, **chosen)
            self.assertLessEqual(chosen.items(), self.picks(page).items())
        return page

    def check_every_preset_and_size(self):
        for slug, preset, size in itertools.product(("cfb", "cbb"), PRESETS, (None, *SIZES)):
            with self.subTest(slug=slug, preset=preset, size=size):
                query = {"preset": preset} | ({"size": size} if size else {})
                bracket = self.build(slug, urlencode(query))
                self.assertEqual(len(bracket.teams), size or PRESETS[preset])
                self.assertEqual(len({t.key for t in bracket.teams}), len(bracket.teams))
                self.assertEqual(bracket.notes, [])
                self.assertFalse(bracket.custom)
                self.assertTrue(all(t.final for t in bracket.teams))
                self.assertEqual(bracket.teams, sorted(bracket.teams, key=lambda t: -t.rating))
                for stage in range(len(bracket.rounds)):
                    self.assertAlmostEqual(sum(row[stage] for row in bracket.odds), len(bracket.teams) / 2 ** (stage + 1), places=12)
                page = self.page(slug, urlencode(query))
                self.assertEqual(self.lineup(page), [t.key for t in bracket.teams])
                titles = [float(row[-1]) for row in (tr.xpath("./td/@data-probability") for tr in page.xpath("//tbody/tr"))]
                self.assertAlmostEqual(sum(titles), 1, places=10)
                self.assertEqual(page.xpath("//nav[@class='ceb-presets']/a[@aria-current]/@href"), [f"/{slug}/cross-era-bracket?preset={preset}"])
                self.assertEqual(self.share_query(page), bracket.reset_query())

    def check_preset_membership(self):
        for slug in ("cfb", "cbb"):
            with self.subTest(slug=slug):
                sid = self.sport(slug)["sport_id"]
                best = [tuple(r) for r in self.con.execute(
                    "SELECT program_id,year FROM season_members JOIN seasons USING(season_id) WHERE sport_id=? AND is_final=1 "
                    "AND is_ranked=1 ORDER BY rating DESC LIMIT 16", (sid,))]
                self.assertCountEqual([(t.program_id, t.year) for t in self.build(slug, "preset=mega-16").teams], best)
                giants = self.build(slug, "preset=all-time-giants").teams
                self.assertEqual(len({t.program_id for t in giants}), 8)
                self.assertEqual((giants[0].program_id, giants[0].year), best[0])
                dream = self.build(slug, "preset=dream-4").teams
                self.assertEqual({t.rank for t in dream}, {1})
                self.assertEqual(len({t.program_id for t in dream}), 4)
                modern = self.build(slug).teams
                self.assertGreaterEqual(min(t.year for t in modern), MODERN[slug])
                if slug == "cfb":
                    self.assertEqual({t.rank for t in modern}, {1})
                else:
                    winners = {tuple(r) for r in self.con.execute("SELECT year,winner FROM ncaa_champions WHERE sport_id=?", (sid,))}
                    self.assertLessEqual({(t.year, t.school) for t in modern}, winners)
                school = self.con.execute("SELECT slug,program_id FROM programs WHERE sport_id=? AND canonical_name='Duke'", (sid,)).fetchone()
                expected = [r[0] for r in self.con.execute(
                    "SELECT year FROM season_members JOIN seasons USING(season_id) WHERE program_id=? AND is_final=1 AND is_ranked=1 "
                    "ORDER BY rating DESC,year DESC LIMIT 8", (school["program_id"],))]
                for name in (school["slug"], "Duke", "duke"):
                    program = self.build(slug, urlencode({"preset": "program-best", "program": name}))
                    self.assertEqual([t.year for t in program.teams], expected)
                    self.assertEqual({t.program_id for t in program.teams}, {school["program_id"]})

    def check_prices_match_the_matchup_calculator(self):
        for slug, error in (("cfb", 15), ("cbb", 11)):
            with self.subTest(slug=slug):
                bracket = self.build(slug, "preset=mega-16")
                for i, j in itertools.combinations(range(16), 2):
                    a, b = bracket.teams[i], bracket.teams[j]
                    margin, chance = bracket.price(i, j)
                    self.assertEqual((margin, chance), price_matchup(slug, a.rating, b.rating, a.rank, b.rank, 0)[:2])
                    self.assertEqual(margin, a.rating - b.rating)
                    self.assertAlmostEqual(bracket.field.probability[i][j], _win_probability(a.rating - b.rating, sport_slug=slug), places=15)
                a, b = bracket.teams[0], bracket.teams[15]
                calculator = html.fromstring(render_matchup(self.con, slug, {
                    "a": a.slug, "year_a": str(a.year), "b": b.slug, "year_b": str(b.year)}))
                page = self.page(slug, "preset=mega-16")
                shown = page.xpath("//fieldset[@id='r1g1']//small/text()")
                self.assertEqual(shown, calculator.xpath("//h2[@id='spread']/following-sibling::p[1]/strong/text()")[:2])
                self.assertIn(f"{error}-point standard deviation", text(page.get_element_by_id("assumptions")))

    def check_play_through_and_share(self):
        for slug, size, choose in itertools.product(("cfb", "cbb"), SIZES, (0, 1)):
            with self.subTest(slug=slug, size=size, choose=choose):
                page = self.play(slug, self.page(slug, f"preset=mega-16&size={size}"), choose)
                picks = self.picks(page)
                self.assertEqual(len(picks), size - 1)
                champion = picks[f"r{len(bin(size)) - 3}g1"]
                shown = page.get_element_by_id("ceb-champion")
                name, year = champion.rpartition("-")[::2]
                self.assertEqual(shown.xpath(".//a/@href"), [f"/{slug}/teams/{name}/{year}"])
                titles = {tr.xpath("./th/a/@href")[0]: tr.xpath("./td[last()]/text()")[0] for tr in page.xpath("//tbody/tr")}
                self.assertEqual([href for href, p in titles.items() if p == "100.0%"], [f"/{slug}/teams/{name}/{year}"])
                # The shared address rebuilds the same page, and names itself.
                again = self.page(slug, self.share_query(page))
                self.assertEqual(html.tostring(again.get_element_by_id("ceb-app")), html.tostring(page.get_element_by_id("ceb-app")))

    def check_identity(self):
        for slug in ("cfb", "cbb"):
            with self.subTest(slug=slug):
                bracket, page = self.build(slug), self.page(slug)
                sport = "College football" if slug == "cfb" else "Men’s college basketball"
                self.assertEqual(text(page.xpath("//p[@class='edition']")[0]), sport)
                for team in bracket.teams:
                    href = f"/{slug}/teams/{team.slug}/{team.year}"
                    facts = f"#{team.rank} · {team.rating:+.1f} · {team.record.replace('-', '–')}"
                    side, = page.xpath(f"//fieldset//div[contains(@class, 'ceb-side')][a/@href='{href}']")
                    self.assertIn(f"{team.year} {team.school}", text(side))
                    self.assertEqual(text(side.xpath("./a")[0]), facts)
                    row, = page.xpath(f"//tbody/tr/th[a/@href='{href}']")
                    self.assertEqual(text(row), f"{team.year} {team.school} {facts}")


class FixtureCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.root = Path(temporary.name)
        cls.db_path = cls.root / "sportsrank.sqlite3"
        build_database(cls.db_path)
        cls.con = connect_readonly(cls.db_path, immutable=True)
        cls.addClassCleanup(cls.con.close)


class BracketTests(FixtureCase, BracketChecks):
    def test_every_preset_and_size(self):
        self.check_every_preset_and_size()

    def test_preset_membership(self):
        self.check_preset_membership()

    def test_prices_match_the_matchup_calculator(self):
        self.check_prices_match_the_matchup_calculator()

    def test_play_through_and_share(self):
        self.check_play_through_and_share()

    def test_identity(self):
        self.check_identity()

    def test_odds_match_every_possible_bracket(self):
        """Enumerate all 128 outcomes of an 8-team bracket, with and without picks."""
        teams = self.build("cfb").teams
        order = [0, 7, 3, 4, 1, 6, 2, 5]
        for picks in ({}, {"r1g1": teams[7].key}, {"r1g2": teams[4].key, "r1g3": teams[1].key, "r2g2": teams[1].key}):
            with self.subTest(picks=picks):
                bracket = self.build("cfb", urlencode(picks))
                self.assertEqual(bracket.picks, picks)
                total, titles = 0, [0.0] * 8
                for outcome in itertools.product((0, 1), repeat=7):
                    left, results, alive, chance = iter(outcome), {}, order, 1.0
                    for number in (1, 2, 3):
                        following = []
                        for game, (a, b) in enumerate(zip(alive[::2], alive[1::2]), 1):
                            winner, loser = (a, b) if next(left) else (b, a)
                            chance *= _win_probability(teams[winner].rating - teams[loser].rating, sport_slug="cfb")
                            results[f"r{number}g{game}"] = teams[winner].key
                            following.append(winner)
                        alive = following
                    if picks.items() <= results.items():
                        total += chance
                        titles[alive[0]] += chance
                self.assertAlmostEqual(bracket.picks_chance(), total, places=12)
                for i in range(8):
                    self.assertAlmostEqual(bracket.odds[i][-1], titles[i] / total, places=12)

    def test_changing_an_earlier_pick_clears_only_what_it_decides(self):
        page = self.play("cfb", self.page("cfb", "size=16"))
        before = self.picks(page)
        # The first team wins every game, so it leaves the first, second, third and final rounds.
        champion = before["r4g1"]
        self.assertEqual([game for game, key in before.items() if key == champion], ["r1g1", "r2g1", "r3g1", "r4g1"])
        other, = page.xpath(f"//fieldset[@id='r1g1']//input[@value!='' and @value!='{champion}']/@value")
        after = self.follow("cfb", page, r1g1=other)
        self.assertEqual(self.picks(after), {g: k for g, k in before.items() if k != champion} | {"r1g1": other})
        self.assertIn("Cleared 3 picks that no longer fit.", text(after.xpath("//ul[@class='ceb-notes']")[0]))
        # A pick the change does not touch survives it: the other finalist's whole half is intact.
        self.assertEqual(self.picks(after)["r3g2"], before["r3g2"])
        # Upsetting a team that lost in round two leaves everything after round two alone.
        loser = before["r1g2"]
        other, = page.xpath(f"//fieldset[@id='r1g2']//input[@value!='' and @value!='{loser}']/@value")
        self.assertEqual(self.picks(self.follow("cfb", page, r1g2=other)), before | {"r1g2": other})
        # Clearing one game also reopens the rounds that needed it.
        cleared = self.follow("cfb", page, r1g1="")
        self.assertEqual(self.picks(cleared), {g: k for g, k in before.items() if k != champion})
        self.assertIn("Winner of Round of 16 game 1", text(cleared.get_element_by_id("r2g1")))

    def test_replacing_a_team_clears_only_its_own_picks(self):
        page = self.play("cbb", self.page("cbb", "preset=all-time-giants"))
        before, lineup = self.picks(page), self.lineup(page)
        used = {key.rpartition("-")[0] for key in lineup}
        school = next(f"School {n:02d}" for n in range(1, 21) if f"school-{n:02d}" not in used)
        after = self.follow("cbb", page, s1=school, y1="2010")
        new = school.lower().replace(" ", "-") + "-2010"
        self.assertEqual(self.lineup(after), [new, *lineup[1:]])
        self.assertEqual(self.picks(after), {g: k for g, k in before.items() if k != lineup[0]})
        self.assertIn("edited", text(after.get_element_by_id("ceb-bracket")))
        self.assertIn("Your own lineup, starting from All-time giants.", text(after))
        # Replacing a first-round loser keeps every pick, as each winner is still in place.
        self.assertEqual(self.picks(self.follow("cbb", page, s8=school, y8="2010")), before)

    def test_clear_picks_keeps_the_lineup_and_reset_restores_the_preset(self):
        page = self.follow("cfb", self.page("cfb", "preset=program-best&program=duke&size=4"), s2="Texas A&M", y2="2001")
        page = self.play("cfb", page)
        lineup = self.lineup(page)
        self.assertEqual(lineup[1], "texas-a-m-2001")
        cleared = self.follow("cfb", page, clear="picks")
        self.assertEqual((self.lineup(cleared), self.picks(cleared)), (lineup, {}))
        reset = page.get_element_by_id("ceb-reset").get("href")
        self.assertEqual(reset, "/cfb/cross-era-bracket?preset=program-best&program=duke&size=4")
        restored = self.page("cfb", urlsplit(reset).query)
        self.assertEqual(self.picks(restored), {})
        self.assertEqual([k.rpartition("-")[0] for k in self.lineup(restored)], ["duke"] * 4)
        self.assertEqual(self.share_query(restored), urlsplit(reset).query)

    def test_seeds_trade_places(self):
        page = self.play("cfb", self.page("cfb"))
        a, b, *rest = self.lineup(page)
        swapped = self.follow("cfb", page, n1="2")
        self.assertEqual(self.lineup(swapped), [b, a, *rest])
        # Without the script, both ends of one trade can arrive together.
        self.assertEqual(self.lineup(self.follow("cfb", page, n1="2", n2="1")), [b, a, *rest])
        sorted_again = self.follow("cfb", swapped, seed="cors")
        self.assertEqual(self.lineup(sorted_again), [a, b, *rest])
        # Naming a season that already plays trades the two slots.
        moved = self.follow("cfb", page, **dict(zip(("s1", "y1"), b.rpartition("-")[::2])))
        self.assertEqual(self.lineup(moved), [b, a, *rest])
        self.assertIn("slots 1 and 2 traded places", text(moved.xpath("//ul[@class='ceb-notes']")[0]))

    def test_sizes_keep_an_edited_lineup(self):
        page = self.follow("cfb", self.page("cfb"), s1="Hawaii", y1="2025")
        self.assertIn("isn’t a school", text(page.xpath("//ul[@class='ceb-notes']")[0]))
        page = self.follow("cfb", self.page("cfb"), s1="Hawai‘i", y1="2025")
        lineup = self.lineup(page)
        self.assertEqual(lineup[0], "hawai-i-2025")
        page = self.follow("cfb", page, r1g1=lineup[0])
        bigger = self.follow("cfb", page, size="16")
        self.assertEqual(self.lineup(bigger)[:8], lineup)
        self.assertEqual(len(set(self.lineup(bigger))), 16)
        self.assertEqual(self.picks(bigger), {})
        self.assertEqual(self.lineup(self.follow("cfb", page, size="4")), lineup[:4])
        # An untouched preset grows into its own larger version.
        self.assertEqual(self.lineup(self.follow("cfb", self.page("cfb", "preset=dream-4"), size="8")),
                         [t.key for t in self.build("cfb", "preset=dream-4&size=8").teams])

    def test_a_school_with_few_seasons_is_filled_with_all_time_teams(self):
        bracket = self.build("cfb", "preset=program-best&program=hawai-i")
        self.assertEqual([t.school for t in bracket.teams[:2]], ["Hawai‘i"] * 2)
        self.assertEqual(len({t.key for t in bracket.teams}), 8)
        self.assertNotIn("Hawai‘i", [t.school for t in bracket.teams[2:]])
        self.assertIn("All-time giants fill the other slots.", text(self.page("cfb", "preset=program-best&program=hawai-i")))
        self.assertNotIn("fill the other slots", text(self.page("cfb", "preset=program-best&program=duke")))

    def test_unranked_and_duplicate_choices_explain_themselves(self):
        def edit(query="", **changes):
            page = self.follow("cfb", self.page("cfb", query), **changes)
            return self.lineup(page), " ".join(text(n) for n in page.xpath("//ul[@class='ceb-notes']"))

        lineup, notes = edit("preset=all-time-giants", s3="Hawai‘i", y3="1999")
        self.assertTrue(lineup[2].startswith("hawai-i-202"), lineup)
        self.assertIn("Hawai‘i wasn’t ranked in 1999, so slot 3 has 202", notes)
        for year in ("abc", "0", "99999", "-5"):
            self.assertTrue(edit("preset=all-time-giants", s3="Hawai‘i", y3=year)[0][2].startswith("hawai-i-202"), year)
        duke = self.lineup(self.page("cfb", "preset=program-best&program=duke"))
        # Only the school changed, and that season is taken, so offer the school's next best.
        query = f"teams={duke[0]},georgia-{duke[0][-4:]},{duke[1]},{duke[2]}"
        lineup, notes = edit(query, s2="Duke")
        self.assertEqual(lineup, [duke[0], duke[3], duke[1], duke[2]])
        self.assertIn("is already in the bracket, so slot 2 has", notes)
        lineup, notes = edit("teams=hawai-i-2024,hawai-i-2025,duke-2001,georgia-2025", s4="hawai-i")
        self.assertEqual(lineup[3], "georgia-2025")
        self.assertIn("Hawai‘i has no other ranked season. Slot 4 still has 2025 Georgia.", notes)

    def test_malformed_addresses_still_make_a_full_bracket(self):
        for query, note in (
            ("preset=nope", "There is no “nope” bracket"),
            ("size=5", "Brackets hold 4, 8 or 16 teams."),
            ("size=-4", "Brackets hold"), ("size=٤", "Brackets hold"),
            ("preset=program-best&program=nobody", "“nobody” isn’t a school in this archive. Showing "),
            ("teams=duke-2001,duke-2001,georgia-2002,uga-2003", "2001 Duke was listed twice, so slot 2 has a replacement."),
            ("teams=duke-2001,<script>alert(1)</script>,georgia-2002,georgia-2003", "isn’t a ranked team-season, so slot 2"),
            ("teams=duke-1850,georgia-2002,georgia-2003,georgia-2004", "“duke-1850” isn’t a ranked team-season"),
            ("teams=duke-2001,georgia-2002,georgia-2003", "The list had 3 teams, so 1 more joined"),
            ("teams=" + ",".join(f"duke-{y}" for y in range(1997, 2026)), None),
            ("teams=,,,", None),
            ("r1g1=nobody-1999&r3g1=duke-2001&r9g9=x", "Cleared 2 picks that no longer fit."),
            ("n1=99&n2=0&n3=x&seed=what&clear=what", None),
            ("s1=" + "x" * 500, "isn’t a school in this archive"),
        ):
            for slug in ("cfb", "cbb"):
                with self.subTest(query=query[:60], slug=slug):
                    source = render_cross_era_bracket(self.con, slug, dict(parse_qsl(query)))
                    self.assertNotIn("<script>alert", source)
                    page = html.fromstring(source)
                    lineup = self.lineup(page)
                    self.assertIn(len(lineup), SIZES)
                    self.assertEqual(len(set(lineup)), len(lineup))
                    notes = " ".join(text(n) for n in page.xpath("//ul[@class='ceb-notes']"))
                    self.assertIn(note, notes) if note else self.assertEqual(notes, "")
        # The last of a repeated key wins, as everywhere on the site, and an alias finds its school.
        self.assertEqual(len(self.build("cfb", "size=4&size=16").teams), 16)
        self.assertEqual(self.lineup(self.page("cfb", "teams=uga-2003,duke-2001,duke-2002,duke-2003"))[0], "georgia-2003")

    def test_a_season_in_progress_is_labeled(self):
        page = self.page("cbb", "teams=duke-2027,duke-2001,georgia-2002,georgia-2003")
        side, = page.xpath("//fieldset//div[a/@href='/cbb/teams/duke/2027']")
        self.assertRegex(text(side), r"· in progress$")
        self.assertEqual(text(page).count("· in progress"), 2)

    def test_page_shell_and_share_card(self):
        for slug in ("cfb", "cbb"):
            with self.subTest(slug=slug):
                page = self.play(slug, self.page(slug, "preset=dream-4"))
                self.assertEqual(page.xpath("//link[@rel='canonical']/@href"), [f"https://sportsrank.top/{slug}/cross-era-bracket"])
                self.assertEqual(page.xpath("//nav[@id='site-nav-panel']//a[@aria-current='page']/@href"), [f"/{slug}/cross-era-bracket"])
                self.assertEqual(len(page.xpath("//head/script[contains(@src, 'cross-era-bracket.js')][@defer]")), 1)
                self.assertLessEqual(len(page.xpath("//meta[@name='description']/@content")[0]), 160)
                bar = page.get_element_by_id("ceb-share")
                spec = json.loads(bar.get("data-card-spec"))
                address = f"https://sportsrank.top/{slug}/cross-era-bracket?" + self.share_query(page)
                self.assertEqual(bar.xpath(".//button[@data-share-copy]/@data-copy-url"), [address])
                # An address this long cannot be printed on the image.
                self.assertEqual(spec["url"], "")
                self.assertEqual(spec["footer"], f"sportsrank.top/{slug}/cross-era-bracket")
                self.assertTrue(spec["headline"].endswith("wins it all"))
                self.assertEqual([r["label"].partition(" over ")[0] for r in spec["rows"]], ["Semifinal", "Final"])
                spec = json.loads(self.play(slug, self.page(slug, "preset=mega-16")).get_element_by_id("ceb-share").get("data-card-spec"))
                self.assertEqual([r["label"].partition(" over ")[0] for r in spec["rows"]], ["Round of 16", "Quarterfinal", "Semifinal", "Final"])
                spec = json.loads(self.page(slug).get_element_by_id("ceb-share").get("data-card-spec"))
                self.assertEqual(len(spec["rows"]), 4)
        self.assertIsNone(render_cross_era_bracket(self.con, "nfl", {}))

    def test_copy_speaks_to_visitors(self):
        for slug, preset in itertools.product(("cfb", "cbb"), PRESETS):
            words = text(self.page(slug, f"preset={preset}").xpath("//main")[0])
            self.assertIsNone(INTERNAL.search(words), words)

    def test_an_archive_too_small_for_a_bracket(self):
        with closing(sqlite3.connect(":memory:")) as con:
            con.row_factory = sqlite3.Row
            init_database(con)
            sport, season = seed_sport(con, "cfb", 2025, "", is_final=1)
            def rank(names):
                for name in names:
                    pid = con.execute("INSERT INTO programs(sport_id,slug,canonical_name) VALUES (?,?,?)", (sport, name.lower(), name)).lastrowid
                    con.execute("INSERT INTO season_members(season_id,program_id,rank,rating,record_text,conference) VALUES (?,?,?,?,'1-0','')",
                                (season, pid, pid, 10 - pid))
            rank("ABC")
            self.assertIn("at least four ranked team-seasons", render_cross_era_bracket(con, "cfb", {"preset": "program-best"}))
            rank("DE")
            self.assertEqual(self.lineup(html.fromstring(render_cross_era_bracket(con, "cfb", {}))), ["a-2025", "b-2025", "c-2025", "d-2025"])


@unittest.skipUnless(serving_database(), "SPORTSRANK_TEST_SERVING_DB is not set")
class ReleaseTests(unittest.TestCase, BracketChecks):
    """The same rules on a real release, opened read-only."""

    @classmethod
    def setUpClass(cls):
        cls.con = connect_readonly(serving_database(), immutable=True)
        cls.addClassCleanup(cls.con.close)

    def test_every_preset_and_size(self):
        self.check_every_preset_and_size()

    def test_preset_membership(self):
        self.check_preset_membership()

    def test_prices_match_the_matchup_calculator(self):
        self.check_prices_match_the_matchup_calculator()

    def test_play_through_and_share(self):
        self.check_play_through_and_share()

    def test_identity(self):
        self.check_identity()

    def test_every_school_builds_a_bracket(self):
        for slug in ("cfb", "cbb"):
            for row in self.con.execute("SELECT DISTINCT p.slug FROM programs p JOIN sports s USING(sport_id) "
                                        "JOIN season_members m USING(program_id) WHERE s.slug=?", (slug,)).fetchall():
                bracket = self.build(slug, urlencode({"preset": "program-best", "program": row[0]}))
                self.assertEqual((len(bracket.teams), bracket.notes), (8, []), row[0])


class BrowserCase(FixtureCase):
    """The page behind a small server of its own, so it is tested before the site routes it."""

    database = "fixture"

    @classmethod
    def setUpClass(cls):
        if not BROWSER:
            raise unittest.SkipTest("Chromium is required to play a bracket in a real browser")
        super().setUpClass()
        cls.served = cls.db_path if cls.database == "fixture" else serving_database()
        cls.failing = False
        cls.server = make_server("127.0.0.1", 0, cls.serve, server_class=_ThreadingWSGIServer, handler_class=_QuietHandler)
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)
        quiet = mock.patch.object(_QuietHandler, "log_message", lambda *args: None)
        quiet.start()
        cls.addClassCleanup(quiet.stop)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.origin = f"http://127.0.0.1:{cls.server.server_port}"
        cls.browser = Chromium(cls.root / "browser")
        cls.addClassCleanup(cls.browser.close)

    @classmethod
    def serve(cls, environ, start_response):
        path = environ["PATH_INFO"]
        kind, body = "text/html; charset=utf-8", None
        if path in ("/cfb/cross-era-bracket", "/cbb/cross-era-bracket") and not cls.failing:
            with closing(connect_readonly(cls.served, immutable=True)) as con:
                body = render_cross_era_bracket(con, path[1:4], dict(parse_qsl(environ["QUERY_STRING"]))).encode()
        elif path.startswith("/cfb/assets/") and (asset := (ASSETS / path[12:]).resolve()).is_relative_to(ASSETS) and asset.is_file():
            kind, body = mimetypes.guess_type(asset.name)[0] or "application/octet-stream", asset.read_bytes()
        elif path in ("/favicon.ico", "/apple-touch-icon.png"):
            body = b""
        start_response("200 OK" if body is not None else "500 Down" if cls.failing else "404 Not Found",
                       [("Content-Type", kind), ("Content-Length", str(len(body or b"")))])
        return [body or b""]

    def open(self, slug="cfb", query="", size=DESKTOP):
        self.browser.new_page(size)
        self.browser.goto(f"{self.origin}/{slug}/cross-era-bracket" + ("?" + query if query else ""))
        self.browser.js("window.stay = true")

    IDLE = "!document.querySelector('#ceb-app').hasAttribute('aria-busy')"

    def act(self, act, *args):
        """Do one thing and wait for the bracket it brings."""
        self.browser.js("document.querySelector('#ceb-app').dataset.old = 1")
        act(*args)
        self.browser.wait("!document.querySelector('#ceb-app').dataset.old && " + self.IDLE)
        self.assertTrue(self.browser.js("window.stay"), "the page reloaded")

    def click(self, selector):
        self.act(self.browser.click, selector)

    def choose(self, selector, value):
        self.act(self.browser.js, f"""(() => {{ const e = document.querySelector({json.dumps(selector)});
          e.focus(); e.value = {json.dumps(value)}; e.dispatchEvent(new Event("change", {{bubbles: true}})); }})()""")

    def picks(self):
        return self.browser.js("Object.fromEntries([...document.querySelectorAll('fieldset input:checked')].map(i => [i.name, i.value]))")

    def lineup(self):
        return self.browser.js("document.querySelector('#ceb-form [name=teams]').value").split(",")

    def pick(self, game, place=1):
        self.click(f"#{game} .ceb-side:nth-of-type({place}) label")

    def play(self):
        for game in self.browser.js("[...document.querySelectorAll('.bracket-game fieldset')].map(f => f.id)"):
            self.pick(game)

    def assert_clean(self):
        self.assertEqual(self.browser.js("document.documentElement.scrollWidth - document.documentElement.clientWidth"), 0)
        # Only the odds table may scroll sideways, inside its own frame.
        self.assertEqual(self.browser.js("""[...document.querySelectorAll("main *")].filter(e => !e.closest(".table-scroll, .ceb-status")
          && e.getBoundingClientRect().right > innerWidth + .5).map(e => e.outerHTML.slice(0, 200))"""), [])
        self.assertEqual(self.browser.errors, [])

    def capture(self, name):
        if folder := os.environ.get("SPORTSRANK_TEST_SCREENSHOTS"):
            self.browser.screenshot(Path(folder) / f"{name}.png", "body")

    def journey(self, slug, size, name):
        """Champion, earlier pick, new team, clear, reset, back, and a shared address."""
        self.open(slug, size=size)
        preset = self.lineup()
        self.assert_clean()
        self.capture(f"{name}-start")
        self.play()
        full = self.picks()
        self.assertEqual(len(full), 7)
        self.assertEqual(full["r3g1"], preset[0])
        self.assertTrue(self.browser.js("document.querySelector('#ceb-champion').checkVisibility()"))
        self.assertIn("7 of 7 picks", self.browser.js("document.querySelector('#ceb-status').textContent"))
        self.assert_clean()
        self.capture(f"{name}-champion")

        # An earlier upset clears the champion's later games and nothing else.
        self.pick("r1g1", 2)
        self.assertEqual(self.picks(), {g: k for g, k in full.items() if k != preset[0]} | {"r1g1": preset[7]})
        self.assertFalse(self.browser.js("!!document.querySelector('#ceb-champion')"))

        # Swap a team-season: first the school, then the season.
        self.browser.click("#ceb-edit > summary")
        taken = {key.rpartition("-")[0] for key in preset}
        school = next(f"School {n:02d}" for n in range(1, 21) if f"school-{n:02d}" not in taken) if self.database == "fixture" else "Tulane"
        self.choose("[name=s2]", school)
        self.assertTrue(self.browser.js("document.querySelector('#ceb-edit').open"))
        self.assertEqual(self.browser.js("document.activeElement.name"), "s2")
        self.choose("[name=y2]", "2015")
        key = school.lower().replace(" ", "-") + "-2015"
        self.assertEqual(self.lineup(), [preset[0], key, *preset[2:]])
        self.assertEqual(self.picks(), {g: k for g, k in full.items() if k not in preset[:2]} | {"r1g1": preset[7]})
        self.assert_clean()
        self.capture(f"{name}-edited")

        shared = self.browser.js("location.href")
        edited = self.lineup(), self.picks()
        self.click("#ceb-clear")
        self.assertEqual((self.lineup(), self.picks()), (edited[0], {}))
        self.act(self.browser.js, "history.back()")
        self.assertEqual((self.lineup(), self.picks()), edited)
        self.act(self.browser.js, "history.forward()")
        self.assertEqual((self.lineup(), self.picks()), (edited[0], {}))
        self.click("#ceb-reset")
        self.assertEqual((self.lineup(), self.picks(), self.browser.js("location.search")), (preset, {}, ""))
        self.browser.goto(shared)
        self.assertEqual((self.lineup(), self.picks(), self.browser.js("location.href")), (*edited, shared))
        self.assert_clean()

    def journeys(self, slug):
        for size in (DESKTOP, PHONE):
            with self.subTest(size=size):
                self.journey(slug, size, f"{self.database}-{slug}-{size[0]}")


# One class per journey, so the parallel runner plays them side by side.
class FootballJourneyTests(BrowserCase):
    def test_the_whole_journey_on_desktop_and_phone(self):
        self.journeys("cfb")


class BasketballJourneyTests(BrowserCase):
    def test_the_whole_journey_on_desktop_and_phone(self):
        self.journeys("cbb")


@unittest.skipUnless(serving_database(), "SPORTSRANK_TEST_SERVING_DB is not set")
class ReleaseFootballJourneyTests(FootballJourneyTests):
    database = "release"


@unittest.skipUnless(serving_database(), "SPORTSRANK_TEST_SERVING_DB is not set")
class ReleaseBasketballJourneyTests(BasketballJourneyTests):
    database = "release"


class InteractionTests(BrowserCase):
    def test_sixteen_teams_presets_sizes_and_one_school(self):
        for size in (DESKTOP, PHONE):
            with self.subTest(size=size):
                self.open("cbb", size=size)
                self.click("#ceb-mega-16")
                self.assertEqual(self.browser.js("location.search"), "?preset=mega-16")
                self.play()
                self.assertEqual(len(self.picks()), 15)
                # The toolbar follows the reader down the page, so it stays on one line.
                self.assertLess(self.browser.js("document.querySelector('.ceb-tools').offsetHeight"), 60)
                self.assert_clean()
                self.click("[name=size][value='4']")
                self.assertEqual((len(self.lineup()), self.picks()), (4, {}))
                self.browser.js("document.querySelector('.ceb-program [name=program]').value = 'Texas A&M'")
                self.click(".ceb-program button")
                self.assertEqual({key.rpartition("-")[0] for key in self.lineup()}, {"texas-a-m"})
                self.assertIn("Best of Texas A&M", self.browser.js("document.querySelector('#ceb-bracket').textContent"))
                self.assert_clean()

    def test_a_pick_keeps_its_place_and_focus(self):
        self.open("cfb", "preset=mega-16", PHONE)
        for game in ("r1g5", "r1g6"):
            self.browser.js(f"document.querySelector('#{game} label').scrollIntoView({{block: 'center'}})")
            before = self.browser.js(f"document.querySelector('#{game} label').getBoundingClientRect().top")
            self.pick(game)
            after = self.browser.js(f"document.querySelector('#{game} label').getBoundingClientRect().top")
            self.assertAlmostEqual(before, after, delta=1)
            self.assertEqual(self.browser.js("document.activeElement.name"), game)

    def test_fast_picks_all_count(self):
        self.open()
        self.browser.js("document.querySelector('#ceb-app').dataset.old = 1")
        for game in ("r1g1", "r1g2", "r1g3", "r1g4"):
            self.browser.click(f"#{game} .ceb-side label")
        self.browser.wait("Object.keys(Object.fromEntries([...document.querySelectorAll('fieldset input:checked')].map(i => [i.name, 1]))).length === 4"
                          " && !document.querySelector('#ceb-app').dataset.old && " + self.IDLE)
        self.assertEqual(sorted(self.picks()), ["r1g1", "r1g2", "r1g3", "r1g4"])
        self.assertEqual(self.browser.js("document.querySelectorAll('#r2g1 .ceb-side, #r2g2 .ceb-side').length"), 4)

    def test_a_failed_answer_offers_a_retry_that_keeps_the_pick(self):
        self.open()
        self.addCleanup(setattr, type(self), "failing", False)
        type(self).failing = True
        self.browser.click("#r1g1 .ceb-side label")
        self.browser.wait("document.querySelector('.ceb-error').checkVisibility()")
        self.assertEqual(self.browser.js("location.search"), "")
        type(self).failing = False
        self.click(".ceb-error button")
        self.assertEqual(list(self.picks()), ["r1g1"])
        self.assertIn("r1g1=", self.browser.js("location.search"))

    def test_the_copied_link_is_the_current_bracket(self):
        self.open()
        self.pick("r1g1")
        self.browser.js("""Object.defineProperty(navigator, "clipboard", {value: {writeText: async text => { window.copied = text; }}})""")
        self.browser.click("[data-share-copy]")
        self.browser.wait("window.copied")
        self.assertEqual(urlsplit(self.browser.js("window.copied")).query, self.browser.js("location.search.slice(1)"))
        self.assertIn("r1g1=", self.browser.js("window.copied"))
        self.assertTrue(self.browser.js("document.querySelector('[data-share-save]').checkVisibility()"))

    def test_plain_forms_work_without_the_script(self):
        self.browser.new_page(PHONE)
        self.browser.call("Emulation.setScriptExecutionDisabled", value=True)
        try:
            self.browser.goto(f"{self.origin}/cfb/cross-era-bracket")
            self.browser.click("#r1g1 .ceb-side label")
            self.browser.js("window.leaving = true")
            self.browser.click("#ceb-update")
            self.browser.wait("!window.leaving")
            self.assertEqual(self.picks(), {"r1g1": self.lineup()[0]})
            self.assertTrue(self.browser.js("document.querySelector('#ceb-update').checkVisibility()"))
        finally:
            self.browser.call("Emulation.setScriptExecutionDisabled", value=False)


if __name__ == "__main__":
    unittest.main()
