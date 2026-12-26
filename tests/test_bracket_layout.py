"""Bracket page layout: region panels, odds by region and picks laid out by region and round.

Synthetic fields built by the real bracket builders, independent of the private archives.
"""

import json
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest
from unittest import mock
from urllib.parse import parse_qsl, urlencode, urlsplit

from lxml import html

from tests.test_web_site import CHROME, _measure_local_page
from web.bracket_format import basketball_format
from web.render_brackets import (
    _REGIONS, _football, _historical_basketball, _project_basketball, calculate, calculate_correlated, render_bracket, select_field,
)
from web.schema import init_database
from web.team_sheets import Sheet, TeamSheets


def standings(count=160):
    """Four teams per conference; each conference leader is its best-ranked team."""
    return [{
        "slug": f"t{rank}", "canonical_name": f"Team {rank}", "provider_id": rank,
        "rating_num": 40 - rank * .25, "rank": rank, "conference": f"Conference {(rank - 1) // 4}",
        "actual_conf_wins": 12 - (rank - 1) % 4, "actual_conf_games": 14,
    } for rank in range(1, count + 1)]


def archive_rounds(field):
    """The archive's shape: each round lists its games and repeats the winners' team IDs."""
    count = len(field.teams)
    winner = list(range(count))
    rounds = [{"name": name, "games": []} for name in field.rounds]
    for node, match in enumerate(field.matches, count):
        a, b = winner[match.left], winner[match.right]
        winner.append(max(a, b) if node % 5 == 0 else min(a, b))
        rounds[match.stage]["games"].append({
            "home": {"team_id": int(field.teams[a].slug[1:])},
            "away": {"team_id": int(field.teams[b].slug[1:])},
        })
    return rounds


def slug(link):
    return Path(link.get("href")).parent.name


class BracketLayoutTests(unittest.TestCase):
    def setUp(self):
        self.con = sqlite3.connect(":memory:")
        self.addCleanup(self.con.close)
        self.con.row_factory = sqlite3.Row
        init_database(self.con)
        self.con.execute("INSERT INTO sports VALUES (1,'cfb','College football','FBS',2026,'','')")
        self.con.execute("INSERT INTO sports VALUES (2,'cbb','Men’s college basketball','Division I',2027,'','')")

    def page(self, field, sport, query):
        with mock.patch("web.render_brackets.load_bracket", return_value=field):
            return html.fromstring(render_bracket(self.con, sport, query))

    @staticmethod
    def projected(year):
        # WAB falls in CORS order here, so the at-large teams are the best-ranked ones left.
        rows, rules = standings(), basketball_format(year)
        teams = {r["slug"]: Sheet(r["slug"], r["canonical_name"], r["conference"], r["rank"], r["rating_num"],
                                  -r["rank"] / 10, 0, 0, ((0, 0),) * 4) for r in rows}
        sheets = TeamSheets(year, "W10", "Week 10", "", 0., 0, teams)
        return _project_basketball(select_field(rows, sheets, rules), "W10", rules)

    def historical(self):
        projected = self.projected(2026)
        return _historical_basketball(standings(), archive_rounds(projected), "W10", "2026-03-15",
                                      basketball_format(2026))

    def test_region_panels_list_sixteen_seed_lines_with_play_ins_on_their_line(self):
        for year, size in ((2027, 76), (2026, 68)):
            with self.subTest(year=year):
                field = self.projected(year)
                self.assertEqual(len(field.teams), size)
                doc = self.page(field, "cbb", {"year": str(year)})
                panels = doc.xpath('//div[@class="bracket-field"]/section')
                self.assertEqual([p.xpath("string(h3)") for p in panels], list(_REGIONS))
                count = len(field.teams)
                play_ins = {frozenset(field.teams[i].slug for i in field.entrants[node])
                            for node, m in enumerate(field.matches, count) if m.stage == 0}
                shared = set()
                for region, panel in zip(_REGIONS, panels):
                    self.assertEqual(panel.xpath("table/thead/tr/th/text()"), ["Seed", "Team", "Title"])
                    rows = panel.xpath("table/tbody/tr")
                    self.assertEqual([int(r.xpath("string(th)")) for r in rows], list(range(1, 17)))
                    for seed, row in enumerate(rows, 1):
                        teams = [slug(a) for a in row.xpath("td[1]//a")]
                        expected = {t.slug for t in field.teams if (t.region, t.seed) == (region, seed)}
                        self.assertEqual(set(teams), expected)
                        self.assertEqual(len(row.xpath("td[2]/span")), len(teams))
                        if len(teams) == 2:
                            shared.add(frozenset(teams))
                self.assertEqual(shared, play_ins)
                self.assertEqual(len(shared), basketball_format(year).play_in_games)

    def test_odds_are_grouped_by_region_in_seed_order_with_exact_probabilities(self):
        field = self.projected(2027)
        odds = calculate_correlated(field, {}).odds
        doc = self.page(field, "cbb", {"year": "2027"})
        index = {t.slug: i for i, t in enumerate(field.teams)}
        groups = doc.xpath('//table[@id="advancement"]/tbody')
        self.assertEqual([g.xpath('string(tr[@class="bracket-group"]/th)') for g in groups], list(_REGIONS))
        seen = []
        for region, group in zip(_REGIONS, groups):
            rows = group.xpath("tr[td]")
            teams = [index[slug(r.xpath("th/a")[0])] for r in rows]
            self.assertTrue(all(field.teams[i].region == region for i in teams))
            self.assertEqual(teams, sorted(teams, key=lambda i: (field.teams[i].seed, i)))
            for i, row in zip(teams, rows):
                self.assertEqual(row.xpath("td/@data-probability"), [f"{p:.12g}" for p in odds[i]])
                self.assertEqual(row.xpath("td/text()"), [f"{p:.1%}" for p in odds[i]])
            seen += teams
        self.assertCountEqual(seen, range(len(field.teams)))
        self.assertEqual(doc.xpath('//form[@id="bracket-form"]/@action'), ["/cbb/bracket#advancement"])

    def test_picker_keeps_the_get_fallback_and_shows_which_wins_a_later_pick_requires(self):
        for sport, field, path in (
            ("cfb", _football(standings(), 2026, True, 2.0, "W14"), "/cfb/playoff"),
            ("cbb", self.projected(2027), "/cbb/bracket"),
        ):
            with self.subTest(sport=sport):
                first = field.matches[0]
                winner = field.teams[first.left].slug
                title = "pick_" + field.matches[-1].key
                doc = self.page(field, sport, {title: winner, "sim_mode": "independent"})
                form, = doc.xpath('//form[@id="bracket-form"]')
                self.assertEqual((form.get("method"), form.get("action")), ("get", path + "#advancement"))
                self.assertIsNone(form.get("onchange"))
                self.assertEqual(form.get("autocomplete"), "off")
                self.assertTrue(form.xpath('.//button[@type="submit"]'))
                self.assertEqual(form.xpath('.//input[@name="sim_mode"]/@value'), ["independent"])
                self.assertEqual(form.xpath('.//input[@checked]/@name'), [title])
                self.assertIn("later pick", doc.get_element_by_id(first.key).text_content())
                switch, = doc.xpath('//a[text()="Switch to One Season, One Team"]/@href')
                self.assertEqual(dict(parse_qsl(urlsplit(switch).query))[title], winner)
                self.assertEqual(doc.xpath('//a[text()="Reset picks"]/@href'), [path + "?sim_mode=independent"])

    @unittest.skipUnless(CHROME, "Chromium is required for interactive bracket picks")
    def test_quick_picks_keep_the_game_in_place_and_ignore_late_responses(self):
        assets = (Path(__file__).resolve().parents[1] / "website").as_uri()
        field = _football(standings(), 2026, True, 2.0, "W14")
        first, second = (field.teams[i].slug for i in (field.matches[0].left, field.matches[0].right))
        with mock.patch("web.render_brackets.load_bracket", return_value=field):
            markup = render_bracket(self.con, "cfb", {})
            replies = {team: render_bracket(self.con, "cfb", {"pick_r1g1": team}) for team in (first, second)}
        # Drive the real renderer and controller offline. Deliver the first response last,
        # even if the browser was asked to cancel it.
        probe = """<script>
        const replies = REPLIES, requests = [];
        let saved = "";
        document.addEventListener("submit", event => event.preventDefault());
        history.pushState = history.replaceState = (_, __, url) => { saved = String(url); };
        window.fetch = url => new Promise(resolve => {
          const team = new URL(url, location.href).searchParams.get("pick_r1g1");
          requests.push(() => resolve(new Response(replies[team])));
        });
        window.addEventListener("load", async () => {
          const game = () => document.querySelector("#r1g1");
          const radio = index => game().querySelectorAll("input")[index];
          const wait = () => new Promise(done => setTimeout(done, 250));
          radio(0).scrollIntoView({block: "center"});
          const top = radio(1).getBoundingClientRect().top;
          const nextTop = () => document.querySelector("#r1g2 input").getBoundingClientRect().top;
          const before = nextTop();
          radio(0).click();
          await wait();
          radio(1).focus();
          radio(1).click();
          await wait();
          const held = document.querySelector("#r1g2 input");
          held.dispatchEvent(new PointerEvent("pointerdown", {bubbles: true}));
          requests[1]?.();
          await wait();
          const stillHeld = held.isConnected;
          document.dispatchEvent(new PointerEvent("pointerup", {bubbles: true}));
          await wait();
          requests[0]?.();
          await wait();
          document.body.textContent = JSON.stringify([requests.length, saved, radio(1).checked,
            radio(1) === document.activeElement, radio(1).parentElement.querySelector("small").textContent,
            stillHeld, Math.abs(nextTop() - before), Math.abs(radio(1).getBoundingClientRect().top - top)]);
        });
        </script>""".replace("REPLIES", json.dumps(replies).replace("</", "<\\/"))
        with tempfile.TemporaryDirectory() as temp:
            page = Path(temp) / "picks.html"
            markup = markup.replace('="/cfb/assets/', f'="{assets}/cfb/assets/')
            page.write_text(markup.replace("</body>", probe + "</body>"), encoding="utf-8")
            count, url, checked, focused, odds, held, next_shift, shift = _measure_local_page(
                page, Path(temp) / "browser", "390,844", "--virtual-time-budget=2000")
        self.assertEqual(count, 2)
        self.assertEqual(dict(parse_qsl(urlsplit(url).query)), {"year": "2026", "pick_r1g1": second})
        self.assertTrue(checked and focused)
        self.assertEqual(odds, "100.0%")
        self.assertTrue(held)
        self.assertLessEqual(next_shift, 1)
        self.assertLessEqual(shift, 1)

    def test_picks_are_grouped_by_region_and_round_and_round_trip_through_the_query(self):
        field = self.projected(2027)
        count = len(field.teams)
        doc = self.page(field, "cbb", {"year": "2027"})
        sections = doc.xpath("//form/section[@class='bracket-region']")
        self.assertEqual([s.xpath("string(h3)") for s in sections],
                         [*_REGIONS, "Final Four and championship"])
        placed = {}
        for region, section in zip(_REGIONS, sections):
            stages = sorted({m.stage for n, m in enumerate(field.matches)
                             if m.stage < 5 and field.teams[field.entrants[count + n][0]].region == region})
            self.assertEqual(section.xpath(".//h4/text()"), [field.rounds[s] for s in stages])
            self.assertEqual(stages[-4:], [1, 2, 3, 4])
            for box in section.xpath(".//div[contains(@class,'bracket-game')]"):
                fieldset, = box.xpath("fieldset")
                n = next(n for n, m in enumerate(field.matches) if m.key == fieldset.get("id"))
                match = field.matches[n]
                self.assertEqual(box.xpath("string(preceding-sibling::h4[1])"), field.rounds[match.stage])
                self.assertTrue(all(field.teams[i].region == region for i in field.entrants[count + n]))
                self.assertEqual(set(fieldset.xpath(".//input/@name")), {f"pick_{match.key}"})
                style = dict(re.findall(r"--(\w+):(\d+)", box.get("style")))
                placed[count + n] = int(style["row"]), int(style["span"])
        # Each game spans the rows of the games that feed it, as on a printed bracket.
        for node, (row, span) in placed.items():
            match = field.matches[node - count]
            feeders = [placed[s] for s in (match.left, match.right) if s in placed]
            if len(feeders) == 2:
                self.assertEqual((row, span), (feeders[0][0], feeders[0][1] + feeders[1][1]))
            elif feeders:
                self.assertEqual((row, span), feeders[0])
        final = sections[-1]
        self.assertEqual(final.xpath(".//h4/text()"), ["Final Four", "Title Game"])
        self.assertEqual(final.xpath(".//fieldset/@id"), ["r6g1", "r6g2", "r7g1"])
        self.assertEqual(len(doc.xpath("//form//fieldset")), len(field.matches))
        self.assertEqual(sorted(doc.xpath("//form//fieldset/@id")), sorted(m.key for m in field.matches))

        choices = calculate(field, {}).choices
        opening = next(n for n, m in enumerate(field.matches) if m.stage == 0)
        query = {"year": "2027",
                 f"pick_{field.matches[opening].key}": field.teams[max(choices[opening])].slug,
                 "pick_r7g1": field.teams[choices[-1][-1]].slug}
        picked = self.page(field, "cbb", query)
        checked = {i.get("name"): i.get("value") for i in picked.xpath("//input[@checked]")}
        self.assertEqual(checked, {k: v for k, v in query.items() if k != "year"})
        self.assertEqual(picked.xpath('//fieldset[@id="r7g1"]/details/summary/text()'),
                         [f"#{field.teams[choices[-1][-1]].seed} {field.teams[choices[-1][-1]].name}"])
        self.assertEqual(len(picked.xpath('//label[@class="bracket-clear"]/input[@value=""]')), 2)
        shared = dict(parse_qsl(urlencode({"year": "2027", **checked})))
        again = self.page(field, "cbb", shared)
        def table(doc):
            return [r.xpath("td/@data-probability") for r in doc.xpath('//table[@id="advancement"]/tbody/tr[td]')]
        self.assertEqual(table(again), table(picked))
        self.assertNotEqual(table(picked), table(doc))
        expected = calculate(field, query).odds
        title = field.teams.index(next(t for t in field.teams if t.slug == query["pick_r7g1"]))
        self.assertEqual(expected[title][-1], 1.)
        self.assertEqual(picked.xpath('//a[text()="Reset picks"]/@href'), ["/cbb/bracket"])

    def test_historical_season_numbers_regions_from_the_final_four_pairings(self):
        field = self.historical()
        self.assertIsNotNone(field)
        count = len(field.teams)
        title = field.matches[-1]
        semis = [field.matches[title.left - count], field.matches[title.right - count]]
        roots = [node for semi in semis for node in (semi.left, semi.right)]
        names = [f"Region {n}" for n in range(1, 5)]
        doc = self.page(field, "cbb", {"year": "2026"})
        panels = doc.xpath('//div[@class="bracket-field"]/section')
        self.assertEqual([p.xpath("string(h3)") for p in panels], names)
        first_round = [{field.teams[i].slug for i in field.entrants[node]}
                       for node, m in enumerate(field.matches, count) if m.stage == 1]
        for root, panel in zip(roots, panels):
            self.assertEqual(panel.xpath("table/thead/tr/th/text()"), ["Game", "Team", "Title"])
            rows = panel.xpath("table/tbody/tr")
            self.assertEqual(len(rows), 16)
            self.assertEqual([int(r.xpath("string(th)")) for r in rows], [n // 2 + 1 for n in range(16)])
            teams = {slug(a) for a in panel.xpath(".//td//a")}
            self.assertEqual(teams, {field.teams[i].slug for i in field.entrants[root]})
            for a, b in zip(rows[::2], rows[1::2]):
                self.assertIn({slug(x) for x in a.xpath(".//a") + b.xpath(".//a")}, first_round)
        self.assertEqual(sum(len(r.xpath("td[1]//a")) == 2 for p in panels for r in p.xpath(".//tbody/tr")), 4)
        groups = doc.xpath('//table[@id="advancement"]/tbody/tr[@class="bracket-group"]/th/text()')
        self.assertEqual(groups, names)
        sections = doc.xpath("//form/section[@class='bracket-region']")
        self.assertEqual([s.xpath("string(h3)") for s in sections], [*names, "Final Four and championship"])
        for name, section in zip(names, sections):
            legends = section.xpath(".//legend/text()")
            self.assertTrue(all(l.startswith(f"{name} · ") or l.startswith("First Four ") for l in legends))
            self.assertEqual(len(legends), 15 + sum(l.startswith("First Four ") for l in legends))
        self.assertEqual(set(doc.xpath("//form//input[@type='radio']/@name")),
                         {f"pick_{m.key}" for m in field.matches})

    def test_football_playoff_rounds_with_seeds(self):
        field = _football(standings(), 2026, True, 2.0, "W14")
        doc = self.page(field, "cfb", {"year": "2026"})
        self.assertFalse(doc.xpath('//div[@class="bracket-field"]'))
        groups = doc.xpath('//table[@id="advancement"]/tbody')
        self.assertEqual(len(groups), 1)
        self.assertFalse(groups[0].xpath('tr[@class="bracket-group"]'))
        seeds = [int(t.split()[0][1:]) for t in groups[0].xpath("tr/th/a/text()")]
        self.assertEqual(seeds, list(range(1, 13)))
        self.assertEqual(len(groups[0].xpath('tr[contains(th,"Projected champion")]')), 5)
        self.assertFalse(doc.xpath("//form/section"))
        self.assertEqual(doc.xpath("//form//h3/text()"), ["First round", "Quarterfinal", "Semifinal", "Title Game"])
        boxes = {b.xpath("fieldset/@id")[0]: dict(re.findall(r"--(\w+):(\d+)", b.get("style")))
                 for b in doc.xpath("//div[contains(@class,'bracket-game')]")}
        first = doc.xpath("//fieldset")[:4]
        self.assertEqual(sorted(sorted(int(v.split()[0][1:]) for v in f.xpath("label/text()")) for f in first),
                         [[n, 17 - n] for n in range(5, 9)])
        for match in field.matches:
            if match.stage == 1:  # a quarterfinal sits level with the first-round game that feeds it
                feeder = field.matches[match.right - len(field.teams)]
                self.assertEqual(boxes[match.key]["row"], boxes[feeder.key]["row"])
                self.assertIn(f"#{field.teams[match.left].seed} ", doc.xpath(f'string(//fieldset[@id="{match.key}"]/p)'))

    def test_no_complete_bracket_keeps_its_message(self):
        doc = self.page(None, "cbb", {"year": "2026"})
        self.assertIn("The archive has no complete bracket", doc.text_content())
        self.assertFalse(doc.xpath('//table[@id="advancement"] | //fieldset | //div[@class="bracket-field"]'))


if __name__ == "__main__":
    unittest.main()
