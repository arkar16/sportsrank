"""Release-level contracts for conditional races, fixed brackets and tournament grades."""

import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import unittest
from unittest import mock
from urllib.parse import parse_qsl, urlencode, urlsplit
import zlib

from lxml import html

from cfb.win_probability import win_probability
from tests.archive_site import ROOT, app, document, get, private_archive
from tests.test_simulator_rules_by_season import season_db
from web.conference_policies import BASKETBALL, FOOTBALL
from web.render import _conference_slug
from web.render_brackets import render_bracket
from web.render_conferences import render_conference_season
from web.schema import init_database
from web.simulator_index import BASELINE_TRIALS, Fixture, Race, build_simulator_index, project
from web.team_sheets import team_sheets
from web import render_simulator as render_simulator_mod
from web.render_simulator import prepare_schedules, render_simulator


class SimulationReleaseTests(unittest.TestCase):
    def test_active_races_have_one_baseline_per_affiliated_member(self):
        con = app()._db()
        stored = con.execute("SELECT season_id,program_id,trials FROM conference_sim_baselines").fetchall()
        eligible = con.execute(
            "SELECT m.season_id,m.program_id FROM season_members m JOIN seasons s USING(season_id) "
            "JOIN sports p USING(sport_id) WHERE p.current_season=s.year AND "
            "m.conference NOT IN ('','—','Independents','FBS Independents','Indep.')"
        ).fetchall()
        self.assertEqual({r[:2] for r in stored}, {tuple(r) for r in eligible})
        self.assertEqual({r["trials"] for r in stored}, {10000})
        conferences = {"cfb": set(), "cbb": set()}
        for sport, conference, *bounds in con.execute(
            "SELECT sp.slug,conference,SUM(finish_first_prob),SUM(first_upper),SUM(reach_final_prob),"
            "SUM(final_upper),SUM(win_title_prob),SUM(title_upper) FROM conference_sim_baselines "
            "JOIN season_members USING(season_id,program_id) JOIN seasons USING(season_id) JOIN sports sp USING(sport_id) "
            "GROUP BY season_id,conference"
        ):
            conferences[sport].add(_conference_slug(conference))
            first_places = 2 if (sport, conference) == ("cfb", "Sun Belt") else 1
            for low, count, high in zip(bounds[::2], (first_places, 2, 1), bounds[1::2]):
                self.assertLessEqual(low, count + 1e-9)
                self.assertGreaterEqual(high, count - 1e-9)
        self.assertEqual(conferences, {"cfb": set(FOOTBALL), "cbb": set(BASKETBALL)})
        self.assertEqual(con.execute(
            "SELECT COUNT(*) FROM conference_sim_baselines WHERE NOT (0 <= finish_first_prob AND "
            "finish_first_prob <= first_upper AND first_upper <= 1 AND 0 <= win_title_prob AND "
            "win_title_prob <= title_upper AND title_upper <= final_upper AND reach_final_prob <= final_upper "
            "AND win_title_prob <= reach_final_prob AND final_upper <= 1)"
        ).fetchone()[0], 0)

    def test_baseline_odds_are_served_and_only_pending_picks_switch_to_live(self):
        path = "/cbb/simulator?conf=acc"
        base = document(path)
        self.assertIn("10,000 repeatable trials", base.text_content())
        self.assertIn("±1.0 percentage points", base.text_content())
        expected = app()._db().execute(
            "SELECT p.canonical_name,proj_conf_wins,proj_conf_games,proj_overall_wins,proj_overall_games,"
            "finish_first_prob,reach_final_prob,win_title_prob FROM conference_sim_baselines b "
            "JOIN season_members m USING(season_id,program_id) JOIN programs p USING(program_id) "
            "JOIN seasons s USING(season_id) WHERE s.year=2027 AND m.conference='ACC' ORDER BY projected_rank"
        ).fetchall()
        rows = base.xpath('//table[@id="race"]/tbody/tr')
        self.assertEqual(len(rows), len(expected))
        for row, (name, cw, cg, ow, og, *probs) in zip(rows, expected):
            self.assertEqual(row[0].text_content(), name)
            self.assertEqual(row[2].text, f"{cw:.1f}–{cg - cw:.1f}")
            self.assertEqual(row[4].text, f"{ow:.1f}–{og - ow:.1f}")
            self.assertEqual([c.text for c in row[5:]], [f"{p:.1%}" for p in probs])
        key = base.xpath('//input[@type="radio"]/@name')[0]
        picked = document(path + "&" + urlencode({key: "away"}))
        self.assertIn("1,000 repeatable trials", picked.text_content())
        self.assertIn("±3.1 percentage points", picked.text_content())
        self.assertEqual(picked.xpath('//input[@type="radio"][@checked]/@name'), [key])
        self.assertNotEqual([r[4].text for r in rows],
                            picked.xpath('//table[@id="race"]/tbody/tr/td[4]/text()'))

    def test_simulated_winner_becomes_top_seed_with_known_probability(self):
        # A and B have both beaten C. Their remaining matchup determines the
        # top seed and a bye; the other two meet in a neutral semifinal.
        race = Race([{"rating": r} for r in (10, 10, -10)], [1, 1, 0], [1, 1, 2],
                    [1, 1, 0], [1, 1, 2], [[0, 0, 1], [0, 0, 1], [0, 0, 0]],
                    [[0, 0, 1], [0, 0, 1], [1, 1, 0]],
                    [Fixture("ab", 42, 0, 1, True, 10, .8, "B at A", "")], {})
        sim = project(race, "cbb", {}, 2027, "acc", 10000)
        self.assertAlmostEqual(sim.first[0], .8, delta=.015)
        self.assertEqual(sim.conf_wins, [1.8, 1.2, 0])
        self.assertEqual(sim.first[2], 0)
        forced = project(race, "cbb", {"ab": "away"}, 2027, "acc")
        self.assertEqual(forced.first, [0., 1., 0.])
        self.assertEqual(forced.finalists[1], 1.)  # top seed's bye
        # A plays C on a neutral court, then the winner faces B.
        p = win_probability(20, sport="basketball")
        self.assertAlmostEqual(forced.titles[1], p * .5 + (1 - p) * p, delta=.05)

    def test_big_ten_three_way_tie_stops_at_sportsource_and_pair_uses_head_to_head(self):
        # A, B and C go 1–1 against each other and each beats D. Their
        # conference opponents' records are identical. Overall W–L and CORS differ.
        head = [[0,1,0,1], [0,0,1,1], [1,0,0,1], [0,0,0,0]]
        meetings = [[int(i != j) for j in range(4)] for i in range(4)]
        race = Race([{"rating": r} for r in [25,5,10,0]], [2,3,4,0], [5,4,6,3], [2,2,2,0], [3]*4,
                    head, meetings, [], {})
        sim = project(race, "cfb", {}, 2026, "big-ten")
        self.assertEqual(sim.first, [0.] * 4)
        self.assertEqual(sim.finalists, [0.] * 4)
        self.assertEqual(sim.first_high, [1., 1., 1., 0.])
        self.assertEqual(sim.finalists_high, [1., 1., 1., 0.])
        self.assertEqual(sim.reasons, {"the SportSource Analytics rating"})
        # C is now outside the tie. A's win over B takes precedence over B's overall record.
        race.league_games[2] += 1
        race.league_games[3] += 1
        race.league_wins[3] += 1
        race.head_wins[3][2] += 1
        race.head_games[2][3] += 1
        race.head_games[3][2] += 1
        self.assertEqual(project(race, "cfb", {}, 2026, "big-ten").first, [1., 0., 0., 0.])

    def football_ballot(self, *, completed):
        # Two weekly releases of the same race, before and after its last games.
        con = sqlite3.connect(":memory:")
        self.addCleanup(con.close)
        con.row_factory = sqlite3.Row
        init_database(con)
        con.execute("INSERT INTO sports VALUES (1,'cfb','Football','FBS',2026,'','')")
        con.execute("INSERT INTO seasons(season_id,sport_id,year,label,latest_checkpoint) VALUES(1,1,2026,'2026',?)",
                    ("W2" if completed else "W1",))
        for pid, name in enumerate(("Home", "Away", "East", "West"), 1):
            con.execute("INSERT INTO programs(program_id,sport_id,slug,canonical_name) VALUES(?,1,?,?)",
                        (pid, name.lower(), name))
            con.execute("INSERT INTO season_members VALUES(1,?,?,10,'','Big Ten',0)", (pid, pid))
        con.executemany(
            "INSERT INTO games(season_id,week,home_program_id,away_program_id,home_school,away_school,"
            "home_score,away_score,home_handicap_num,conference_game,status) VALUES(1,?,1,2,'Home','Away',?,?,-7,1,?)",
            [(1, 10, 7, "final"), (2, 3, 14, "final") if completed else (2, None, None, "scheduled")],
        )
        con.execute("INSERT INTO games(season_id,week,home_program_id,away_program_id,home_school,away_school,"
                    "home_score,away_score,home_handicap_num,conference_game,status) "
                    "VALUES(1,2,3,4,'East','West',?,?,4,1,?)",
                    (10, 14, "final") if completed else (None, None, "scheduled"))
        con.execute("INSERT INTO impact_samples VALUES(1,0,10,1,-1)")
        build_simulator_index(con)

        def page(url):
            parts = urlsplit(url)
            self.assertEqual(parts.path, "/cfb/simulator")
            return html.fromstring(render_simulator(con, "cfb", dict(parse_qsl(parts.query))))
        return page

    def test_football_picks_fix_actual_records_and_end_with_the_regular_season(self):
        path = "/cfb/simulator?conf=big-ten"
        page = self.football_ballot(completed=False)
        base = page(path)
        key, = base.xpath('//tr[th="Away at Home"]//input[@value="home"]/@name')
        row = '//table[@id="race"]//tr[th/a="Home"]'
        for side, projected in (("home", "2.0–0.0"), ("away", "1.0–1.0")):
            picked = page(path + "&" + urlencode({key: side, "pick_1": "away", "pick_unknown": "away"}))
            self.assertEqual([c.text for c in picked.xpath(row)[0][1:5]],
                             ["1–0", projected, "1–0", projected])
            self.assertIn("1 selected outcomes", picked.text_content())
            self.assertIn("Winner ", picked.text_content())

        final_page = self.football_ballot(completed=True)
        final = final_page(path)
        self.assertEqual([c.text for c in final.xpath(row)[0][1:5]], ["1–1", "1.0–1.0", "1–1", "1.0–1.0"])
        self.assertFalse(final.xpath('//input[@type="radio"] | //button[.="Predict all winners by CORS pick"]'))
        stale = final_page(path + "&predict=cors&" + urlencode({key: "home", "pick_1": "away"}))
        self.assertEqual(stale.text_content(), final.text_content())

    def test_cors_button_matches_individual_picks_and_supports_edits_and_reset(self):
        for sport, conference in (("cfb", "big-ten"), ("cbb", "acc")):
            with self.subTest(sport=sport):
                path = f"/{sport}/simulator?conf={conference}"
                page = self.football_ballot(completed=False) if sport == "cfb" else document
                base = page(path)
                form, = base.xpath('//form[button="Predict all winners by CORS pick"]')
                params = {i.get("name"): i.get("value") for i in form.xpath(".//input")}
                picked = page(form.get("action") + "?" + urlencode(params))
                # Displayed home chances away from the rounding boundary independently identify each favorite.
                selections = {r.get("name"): r.get("value") for r in picked.xpath('//input[@checked]')}
                self.assertTrue(selections)
                for row in base.xpath('//tr[td/div[@role="group"]]'):
                    pct = float(row[2].text.rstrip("%"))
                    if pct != 50:
                        self.assertEqual(selections[row.xpath(".//input/@name")[0]], "home" if pct > 50 else "away")
                def table(page):
                    return [r.text_content() for r in page.xpath('//table[@id="race"]/tbody/tr')]
                self.assertEqual(table(page(path + "&" + urlencode(selections))), table(picked))
                game = next(iter(selections))
                changed = dict(selections)
                changed[game] = "away" if selections[game] == "home" else "home"
                self.assertNotEqual(table(page(path + "&" + urlencode(changed))), table(picked))
                changed[game] = "open"
                self.assertNotIn(game, page(path + "&" + urlencode(changed)).xpath("//input[@checked]/@name"))
                self.assertEqual(table(page(picked.xpath('//a[text()="Reset picks"]/@href')[0])), table(base))

    def test_uac_serves_records_and_editable_picks_while_seeding_is_unverified(self):
        doc = document("/cbb/simulator?conf=uac&predict=cors")
        self.assertTrue(doc.xpath("//input[@checked]"))
        self.assertIn("seeding procedure is unverified", doc.text_content())
        for row in doc.xpath('//table[@id="race"]/tbody/tr'):
            self.assertIn("–", row[2].text)
            self.assertEqual([cell.text for cell in row[5:]], ["—"] * 3)

    def test_independent_baseline_is_stored_served_without_simulating_and_falls_back_on_old_db(self):
        teams = ("Duke", "North Carolina", "Virginia", "Wake Forest")
        games = [(2, 1, 2, "2027-01-10"), (2, 3, 4, "2027-01-10"),
                 (3, 2, 3, "2027-01-17"), (3, 4, 1, "2027-01-17")]
        for slug, year, conference, conf in (("cbb", 2027, "ACC", "acc"), ("cfb", 2026, "Big Ten", "big-ten")):
            with self.subTest(sport=slug):
                con = season_db(self, slug, year, teams, conference, games)
                build_simulator_index(con)
                stored_trials = {
                    r[0] for r in con.execute("SELECT trials FROM conference_sim_independent_baselines")
                }
                self.assertEqual(stored_trials, {BASELINE_TRIALS})

                prepare_schedules.cache_clear()
                with mock.patch.object(render_simulator_mod, "project",
                                       side_effect=AssertionError("should serve stored independent baseline")):
                    stored_html = render_simulator(con, slug, {"conf": conf, "sim_mode": "independent"})
                self.assertIn("10,000 repeatable trials", stored_html)
                self.assertIn("Showing independent coin flips.", stored_html)

                # Custom picks still run live independent simulation.
                key = html.fromstring(stored_html).xpath('//input[@type="radio"]/@name')[0]
                picked_html = render_simulator(con, slug, {"conf": conf, "sim_mode": "independent", key: "away"})
                self.assertIn("1,000 repeatable trials", picked_html)
                self.assertNotEqual(stored_html, picked_html)

                # Missing rows in the new table fall back to live computation with identical HTML.
                con.execute("DELETE FROM conference_sim_independent_baselines")
                prepare_schedules.cache_clear()
                empty_table_html = render_simulator(con, slug, {"conf": conf, "sim_mode": "independent"})
                self.assertEqual(stored_html, empty_table_html)

                # Older database without the new tables falls back with identical HTML.
                con.execute("DROP TABLE conference_sim_independent_baselines")
                con.execute("DROP TABLE conference_sim_independent_schedules")
                prepare_schedules.cache_clear()
                legacy_html = render_simulator(con, slug, {"conf": conf, "sim_mode": "independent"})
                self.assertEqual(stored_html, legacy_html)
                prepare_schedules.cache_clear()


class ConferenceStrengthTests(unittest.TestCase):
    def test_opponents_use_latest_strength_but_expected_wins_use_pregame_prices(self):
        con = sqlite3.connect(":memory:")
        self.addCleanup(con.close)
        con.row_factory = sqlite3.Row
        init_database(con)
        con.execute("INSERT INTO sports VALUES(1,'cfb','Football','FBS',2026,'','')")
        con.execute("INSERT INTO seasons(season_id,sport_id,year,label,latest_checkpoint) VALUES(1,1,2026,'2026','W1')")
        con.executemany("INSERT INTO programs(program_id,sport_id,slug,canonical_name) VALUES(?,1,?,?)",
                        [(i, s.lower(), s) for i, s in enumerate("ABC", 1)])
        for cp, ratings in [(0, [0, 0, 0]), (1, [40, 4, -8])]:
            con.execute("INSERT INTO checkpoints(checkpoint_id, season_id,code,label,sort_order) VALUES(?,1,?,'',?)",
                        (cp, f"W{cp}", cp))
            for i, rating in enumerate(ratings, 1):
                con.execute("INSERT INTO rankings(checkpoint_id,program_id,rank,rating,rating_num,record_text,conference) "
                            "VALUES(?,?,?,?,?,'1–1','East')", (cp, i, i, str(rating), rating))
        con.executemany(
            "INSERT INTO games(season_id,week,home_school,away_school,home_score,away_score,home_handicap_num,neutral_site)"
            " VALUES(1,?,?,?,?,?,?,1)",
            [(1,"A","B",20,17,None), (1,"C","A",14,21,-6), (1,"B","Unrated",21,3,None),
             (1,"B","A",None,None,None), (2,"A","C",None,None,None)],
        )
        page, _ = render_conference_season(con, "cfb", "east", 2026)
        table = html.fromstring(page).xpath('//table[@aria-label="Conference standings"]')[0]
        headers = table.xpath("./thead/tr/th/text()")
        self.assertEqual(headers[-3:], ["Played SOS", "Remaining SOS", "Wins vs. Expected"])
        rows = {r[1].text_content(): [cell.text_content() for cell in r] for r in table.xpath("./tbody/tr")}
        self.assertEqual(rows["A"][-3:-1], ["-2.00", "-8.00"])
        self.assertEqual(rows["A"][-1], f"{.5 + win_probability(6, sport='football'):+.2f}")
        self.assertEqual(rows["B"][-3:], ["+40.00", "—", "—"])
        historical = document("/cbb/conferences/acc/2026")
        end_headers = historical.xpath('//table[@aria-label="Conference standings"]/thead/tr/th/text()')
        self.assertEqual(end_headers[-2:], ["Played SOS", "Wins vs. Expected"])
        self.assertNotIn("Remaining SOS", end_headers)


def bracket_odds(doc):
    return {
        Path(r.xpath("th/a/@href")[0]).parent.name: [float(p) for p in r.xpath("td/@data-probability")]
        for r in doc.xpath('//table[@id="advancement"]/tbody/tr[td]')
    }


class NationalBracketTests(unittest.TestCase):
    def test_round_mass_all_years_and_cross_links(self):
        for sport, suffix, years, rounds in [
            ("cfb", "playoff", range(2024, 2027), [8, 4, 2, 1]),
            ("cbb", "bracket", range(2022, 2028), [64, 32, 16, 8, 4, 2, 1]),
        ]:
            path = f"/{sport}/{suffix}"
            links_from = [f"/{sport}", f"/{sport}/simulator"] + (["/cbb/tournaments"] if sport == "cbb" else [])
            for url in links_from:
                links = document(url).xpath("//main//a[@href=$path]", path=path)
                self.assertTrue(links, url)
                if sport == "cbb":
                    self.assertIn("76-team", links[0].text_content())
            for year in years:
                with self.subTest(sport=sport, year=year):
                    doc = document(path + f"?year={year}")
                    odds = bracket_odds(doc)
                    size = 12
                    if sport == "cbb":
                        size, opening, games = (76, "Opening Round", 12) if year == 2027 else (68, "First Four", 4)
                        self.assertIn(f"{size}-team", doc.text_content())
                        self.assertCountEqual(doc.xpath("//fieldset/legend[starts-with(., $opening)]/text()", opening=opening),
                                              [f"{opening} {n}" for n in range(1, games + 1)])
                    self.assertEqual(len(odds), size)
                    self.assertEqual(len(doc.xpath("//form//fieldset")), size - 1)
                    self.assertEqual(len({r.get("id") for r in doc.xpath("//fieldset")}), size - 1)
                    for column, expected in zip(zip(*odds.values(), strict=True), rounds, strict=True):
                        self.assertAlmostEqual(sum(column), expected, places=8)
                    for row in odds.values():
                        self.assertEqual(row, sorted(row, reverse=True))
        missing = document("/cbb/bracket?year=2021")
        self.assertIn("no complete bracket", missing.text_content())
        self.assertFalse(bracket_odds(missing))
        get("/cfb/playoff?year=2023", expected=404)

    def test_historical_cfp_home_round_then_neutral_and_propagation(self):
        base = "/cfb/playoff?year=2024"
        default_doc = document(base)
        self.assertIn("One Season, One Team", default_doc.text_content())
        default_odds = bracket_odds(default_doc)
        odds = bracket_odds(document(base + "&sim_mode=independent"))
        con = app()._db()
        ratings = dict(con.execute(
            "SELECT p.slug,r.rating_num FROM rankings r JOIN programs p USING(program_id) "
            "JOIN checkpoints cp USING(checkpoint_id) JOIN seasons s USING(season_id) "
            "JOIN sports sp ON sp.sport_id=s.sport_id WHERE sp.slug='cfb' AND year=2024 AND code='W16'"
        ))
        osu_p = win_probability(ratings["ohio-state"] - ratings["tennessee"] + 2.23, sport="football")
        self.assertAlmostEqual(odds["ohio-state"][0], osu_p)
        self.assertAlmostEqual(default_odds["ohio-state"][0], osu_p, delta=0.02)
        self.assertEqual(odds["oregon"][0], 1.)
        self.assertEqual(default_odds["oregon"][0], 1.)
        # Oregon's quarterfinal against the 8–9 game has two possible opponents.
        p_osu = odds["ohio-state"][0]
        neutral = p_osu * win_probability(ratings["oregon"] - ratings["ohio-state"], sport="football")
        neutral += (1 - p_osu) * win_probability(ratings["oregon"] - ratings["tennessee"], sport="football")
        self.assertAlmostEqual(odds["oregon"][1], neutral)
        locked = document(base + "&pick_r4g1=tennessee")
        self.assertEqual(bracket_odds(locked)["tennessee"], [1.] * 4)
        self.assertEqual(bracket_odds(locked)["ohio-state"], [0.] * 4)
        self.assertIn(base, locked.xpath('//a[text()="Reset picks"]/@href'))
        clash = document(base + "&pick_r1g4=ohio-state&pick_r4g1=tennessee")
        self.assertEqual(clash.xpath('//input[@checked]/@value'), ["ohio-state"])
        self.assertEqual(bracket_odds(clash)["tennessee"][-1], 0)

    def test_march_first_four_neutral_pregame_checkpoint_and_upset(self):
        base = "/cbb/bracket?year=2024"
        doc = document(base)
        self.assertIn("One Season, One Team", doc.text_content())
        game = doc.xpath('//fieldset[legend="First Four 1"]')[0]
        self.assertCountEqual(game.xpath(".//input/@value"), ["howard", "wagner"])  # Howard and Wagner
        con = app()._db()
        ratings = dict(con.execute(
            "SELECT p.slug,r.rating_num FROM programs p JOIN rankings r USING(program_id) "
            "JOIN checkpoints cp USING(checkpoint_id) JOIN seasons s USING(season_id) "
            "WHERE s.year=2024 AND cp.code='W19' AND p.slug IN ('howard','wagner')"
        ))
        expected_p = win_probability(ratings["wagner"] - ratings["howard"], sport="basketball")
        self.assertAlmostEqual(bracket_odds(doc)["wagner"][0], expected_p, delta=0.02)
        ind_odds = bracket_odds(document(base + "&sim_mode=independent"))
        self.assertAlmostEqual(ind_odds["wagner"][0], expected_p)
        picked = bracket_odds(document(base + "&pick_r7g1=howard"))
        self.assertEqual(picked["howard"], [1.] * 7)
        self.assertEqual(picked["wagner"], [0.] * 7)

    def test_projected_bracket_regions_and_bids(self):
        doc = document("/cbb/bracket")
        regions = {}
        slots = {}
        for group in doc.xpath('//table[@id="advancement"]/tbody'):
            region, = group.xpath('tr[@class="bracket-group"]/th/text()')
            for row in group.xpath("tr[td]"):
                seed = int(row.xpath("th/a/text()")[0].split()[0][1:])
                bid = row[0].xpath("a")[0].tail.strip(" ·")
                regions.setdefault(region, []).append(seed)
                self.assertIn(bid, {"Automatic", "At-large"})
                slots[Path(row.xpath("th/a/@href")[0]).parent.name] = (region, seed, bid)
        self.assertEqual(len(regions), 4)
        for seeds in regions.values():
            self.assertEqual(set(seeds), set(range(1, 17)))
        standings = app()._db().execute(
            "SELECT p.slug,m.conference,ROW_NUMBER() OVER (PARTITION BY m.conference ORDER BY "
            "COALESCE(1.0*b.actual_conf_wins/NULLIF(b.actual_conf_games,0),0) DESC,m.rank,p.slug) AS standing "
            "FROM season_members m JOIN programs p USING(program_id) JOIN seasons s USING(season_id) "
            "JOIN sports sp ON sp.sport_id=s.sport_id LEFT JOIN conference_sim_baselines b USING(season_id,program_id) "
            "WHERE sp.slug='cbb' AND s.year=2027 AND m.rank IS NOT NULL ORDER BY m.rank,p.slug"
        ).fetchall()
        leaders = [team for team, conf, place in standings if place == 1 and conf not in
                   {"", "—", "Independents", "FBS Independents", "Indep."}]
        # At-large bids go by CORS WAB with CORS breaking ties; seeds and play-ins stay in CORS order.
        order = [team for team, _, _ in standings]
        sheets = team_sheets(app()._db(), 2027).teams
        pool = sorted((t for t in order if t not in leaders), key=lambda t: (-sheets[t].wab, sheets[t].rank, t))
        at_large = sorted(pool[:76 - len(leaders)], key=order.index)
        self.assertCountEqual([team for team, (_, _, bid) in slots.items() if bid == "Automatic"], leaders)
        self.assertCountEqual([team for team, (_, _, bid) in slots.items() if bid == "At-large"], at_large)
        play_ins = {"Automatic": [], "At-large": []}
        for game in doc.xpath('//fieldset[starts-with(legend,"Opening Round ")]'):
            a, b = game.xpath(".//input/@value")
            self.assertEqual(slots[a], slots[b])  # same region, seed and bid type
            play_ins[slots[a][2]].extend((a, b))
        self.assertCountEqual(play_ins["Automatic"], leaders[-12:])
        self.assertCountEqual(play_ins["At-large"], at_large[-12:])
        region_order = ("East", "West", "South", "Midwest")
        s_curve = [(region, seed) for seed in range(1, 17)
                   for region in (region_order if seed % 2 else reversed(region_order))]
        for bid, teams in (("Automatic", leaders), ("At-large", at_large)):
            bid_slots = {slots[t][:2] for t in teams}
            last_six = [slot for slot in s_curve if slot in bid_slots][-6:]
            self.assertEqual({slots[t][:2] for t in play_ins[bid]}, set(last_six))
        self.assertEqual(sum(row[0] == 1. for row in bracket_odds(doc).values()), 52)

    def test_football_campus_hosts_and_completed_games(self):
        football = document("/cfb/playoff")
        campus = app()._db().execute(
            "SELECT h.slug,a.slug,g.home_score,g.away_score FROM games g JOIN seasons s USING(season_id) "
            "JOIN sports sp USING(sport_id) JOIN programs h ON h.program_id=g.home_program_id "
            "JOIN programs a ON a.program_id=g.away_program_id WHERE sp.slug='cfb' AND s.year=sp.current_season "
            "AND g.game_name LIKE '%Playoff First Round%' AND g.status!='cancelled'"
        ).fetchall()
        if campus:
            odds = bracket_odds(football)
            self.assertEqual(len(campus), 4)
            self.assertNotIn("Projected field", football.text_content())
            for home, away, h, a in campus:
                self.assertIn(home, odds)
                self.assertIn(away, odds)
                if h is not None and a is not None:
                    winner, loser = (home, away) if h > a else (away, home)
                    self.assertEqual(odds[winner][0], 1.)
                    self.assertEqual(odds[loser], [0.] * 4)
            return
        self.assertEqual(len(football.xpath('//table[@id="advancement"]/tbody/tr[contains(th,"champion")]')), 5)
        first_round = sorted([int(v.split()[0][1:]) for v in game.xpath("label/text()")]
                             for game in football.xpath("//fieldset")[:4])
        self.assertEqual(first_round, [[n, 17 - n] for n in range(5, 9)])

    def test_fewer_conferences_fill_the_field_by_wab(self):
        # Exercise the same release with one fewer affiliated conference.
        con = sqlite3.connect(":memory:", uri=True)
        self.addCleanup(con.close)
        con.row_factory = sqlite3.Row
        con.execute("ATTACH DATABASE ? AS release", (app().db_path.as_uri() + "?mode=ro",))
        con.execute("CREATE TEMP VIEW rankings AS SELECT checkpoint_id,program_id,rating_num,rank,"
                    "CASE WHEN conference='ACC' THEN 'Independents' ELSE conference END AS conference "
                    "FROM release.rankings")
        doc = html.fromstring(render_bracket(con, "cbb", {"year": "2027"}))
        rows = doc.xpath('//table[@id="advancement"]/tbody/tr[td]')
        self.assertEqual(len(rows), 76)
        leaders = {Path(r[0][0].get("href")).parent.name for r in rows if "Automatic" in r[0].text_content()}
        self.assertEqual(len(leaders), 31)
        order = con.execute("SELECT p.slug FROM season_members m JOIN programs p USING(program_id) "
                            "JOIN seasons s USING(season_id) JOIN sports sp ON sp.sport_id=s.sport_id "
                            "WHERE sp.slug='cbb' AND s.year=2027 AND m.rank IS NOT NULL ORDER BY m.rank,p.slug")
        sheets = team_sheets(con, 2027).teams
        pool = [team for (team,) in order if team not in leaders]
        at_large = sorted(pool, key=lambda t: (-sheets[t].wab, sheets[t].rank, t))[:45]
        self.assertCountEqual(set(bracket_odds(doc)) - leaders, at_large)

    def test_opening_round_upset_and_complete_get_ballot(self):
        base = "/cbb/bracket?year=2027"
        doc = document(base)
        odds = bracket_odds(doc)
        game, = doc.xpath('//fieldset[legend="Opening Round 12"]')
        underdog, favorite = sorted(game.xpath(".//input/@value"), key=lambda team: odds[team][0])
        self.assertLess(odds[underdog][0], .5)
        name = game.xpath(".//input/@name")[0]
        picked = document(base + "&" + urlencode({name: underdog}))
        changed = bracket_odds(picked)
        self.assertEqual(changed[favorite], [0.] * 7)
        self.assertEqual(changed[underdog][0], 1.)
        self.assertGreater(changed[underdog][1], odds[underdog][1])
        feeder, = picked.xpath('//fieldset[p/a[@href=$link]]', link="#" + game.get("id"))
        self.assertIn(underdog, feeder.xpath(".//input/@value"))
        self.assertNotIn(favorite, feeder.xpath(".//input/@value"))

        # Always taking the right-hand branch produces a consistent 75-game ballot.
        ballot = {g.xpath(".//input/@name")[0]: g.xpath(".//input/@value")[-1] for g in doc.xpath("//fieldset")}
        locked = document(base + "&" + urlencode(ballot))
        checked = {i.get("name"): i.get("value") for i in locked.xpath("//input[@checked]")}
        self.assertEqual(len(checked), 75)
        self.assertEqual(checked, ballot)
        self.assertEqual(bracket_odds(locked)[ballot["pick_r7g1"]][-1], 1.)
        reset, = locked.xpath('//a[text()="Reset picks"]/@href')
        self.assertEqual(bracket_odds(document(reset)), odds)


class TournamentResearchTests(unittest.TestCase):
    def test_grade_table_explains_models_and_cutoffs(self):
        for url in ("/cbb/tournaments", "/cbb/tournaments/2025"):
            with self.subTest(url=url):
                table = document(url).xpath('//table[thead/tr/th="Model and cutoff"]')[0]
                method = table.getparent().getprevious()
                self.assertEqual(method.tag, "p")
                notes = {label.text: label.tail for label in method.xpath("strong")}
                self.assertIn("current production basketball CORS", notes["CORS v1.1.0 · Monday"])
                self.assertIn("Monday checkpoint before the round", notes["CORS v1.1.0 · Monday"])
                self.assertIn("pre-Kalman", notes["Margin model · Monday"])
                self.assertIn("scoring margin adjusted for opponent strength", notes["Margin model · Monday"])
                self.assertIn("same Monday cutoff", notes["Margin model · Monday"])
                self.assertIn("same scoring-margin benchmark", notes["Margin model · before tipoff"])
                self.assertIn("tipped off more than six hours before", notes["Margin model · before tipoff"])

    def test_export_rejects_changed_final_or_missing_game_in_tournament_payload(self):
        from web.export_db import _tournament_payloads

        # Overlay one archived tournament in SQLite's temporary schema. The
        # independent game IDs, scores and pregame cutoffs stay read-only.
        src = sqlite3.connect(private_archive("cbb").as_uri() + "?mode=ro", uri=True)
        self.addCleanup(src.close)
        src.row_factory = sqlite3.Row
        src.execute("CREATE TEMP TABLE tournaments AS SELECT * FROM main.tournaments WHERE year=2024")
        payload = src.execute("SELECT games_json_zlib FROM tournaments").fetchone()[0]
        for change in ("score", "missing"):
            rounds = json.loads(zlib.decompress(payload))
            if change == "score":
                rounds[0]["games"][0]["away"]["points"] += 1
            else:
                rounds[0]["games"].pop()
            src.execute("UPDATE tournaments SET games_json_zlib=?", (zlib.compress(json.dumps(rounds).encode()),))
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "[Tt]ournament matchup"):
                list(_tournament_payloads(src, "cbb", datetime(2025, 1, 1, tzinfo=timezone.utc)))

    def test_every_retained_research_pick_and_same_game_pooled_grades(self):
        with (ROOT / "cbb/tournament_margins.csv").open(newline="") as stream:
            source = {(int(r["season"]), int(r["home_id"]), int(r["away_id"])): r for r in csv.DictReader(stream)}
        team_ids = dict(app()._db().execute(
            "SELECT p.slug, p.provider_id FROM programs p JOIN sports s USING(sport_id) WHERE s.slug='cbb'"))
        seen = set()
        for year in range(2022, 2027):
            doc = document(f"/cbb/tournaments/{year}")
            for row in doc.xpath('//h2[@id]/following-sibling::div[1]/table/tbody/tr'):
                away, home = row[1].xpath(".//a")
                key = (year, *(int(team_ids[Path(team.get("href")).parent.name]) for team in (home, away)))
                self.assertNotIn(key, seen)
                seen.add(key)
                for column, name in zip(row[-2:], ("weekly_margin", "tipoff_margin")):
                    margin = float(source[key][name])
                    favorite = home if margin > 0 else away
                    self.assertEqual(column.text, f"{favorite.text_content()} by {abs(margin):.2f}" if margin else "Pick’em")
        self.assertEqual(seen, source.keys())
        index = document("/cbb/tournaments")
        pooled = index.xpath('//h2[.="Models on the same tournament games"]/following-sibling::div[1]//tbody/tr')
        self.assertEqual({r[0].text: [c.text for c in r[1:4]] for r in pooled}, {
            "CORS v0.4.0 · Monday": ["335", "14.81", "204/335"],
            "CORS v1.1.0 · Monday": ["335", "11.65", "242/335"],
            "Margin model · Monday": ["335", "11.79", "240/335"],
            "Margin model · before tipoff": ["335", "11.81", "241/335"],
        })
        rows = document("/cbb/tournaments/2024").xpath('//table[thead/tr/th="Model and cutoff"]/tbody/tr')
        self.assertEqual([c.text for c in rows[-1]], ["Margin model · before tipoff", "67", "12.62", "47/67", "70.1%", "0"])
        self.assertNotIn("Margin model · before tipoff", document("/cbb/tournaments/2019").text_content())

    def test_index_lists_each_tournaments_winner_accuracy_and_champion(self):
        index = document("/cbb/tournaments")
        table, = index.xpath('//table[thead/tr/th="Men’s NCAA tournament"]')
        heads = [th.text for th in table.xpath("thead/tr/th")]
        self.assertEqual(heads[:4], ["Men’s NCAA tournament", "Games", "Champion",
                                     "Champion’s pre-tournament title odds"])
        rows = {r[0].text_content(): r for r in table.xpath("tbody/tr")}
        for year in (2024, 2019):
            grades = document(f"/cbb/tournaments/{year}").xpath('//table[thead/tr/th="Model and cutoff"]/tbody/tr')
            expected = {g[0].text: g[4].text for g in grades}
            row = rows[f"{year} tournament"]
            for head, cell in zip(heads[4:], row[4:]):
                label = head.removesuffix(" winner accuracy")
                with self.subTest(year=year, model=label):
                    self.assertEqual(cell.text, expected.get(label, "—"))
            self.assertEqual(len(row), len(heads))
        self.assertEqual(rows["2024 tournament"][2].text_content(), "UConn")

    def test_champion_title_odds_match_the_bracket_simulator(self):
        from web.render_brackets import calculate, champion_odds, load_bracket

        con = app()._db()
        champions = dict(con.execute("SELECT c.year,c.winner FROM ncaa_champions c JOIN sports s USING(sport_id) "
                                     "WHERE s.slug='cbb'"))
        compared = 0
        for year in range(2011, 2027):
            field = load_bracket(con, "cbb", year)
            if field is None:
                continue
            with self.subTest(year=year):
                name, chance, checkpoint = champion_odds(con, year)
                self.assertEqual(name, champions[year])
                champion = next(i for i, t in enumerate(field.teams) if t.name == name)
                self.assertAlmostEqual(chance, calculate(field, {}).odds[champion][-1], places=12)
                compared += 1
        self.assertGreaterEqual(compared, 9)
        self.assertIsNotNone(champion_odds(con, 2012))  # rounds split by venue
        self.assertIsNotNone(champion_odds(con, 2002))  # 65-team field


class ChampionOddsTests(unittest.TestCase):
    """Synthetic 64-team tournaments, independent of the private archive."""

    def _season(self, drop_game=False):
        from web.render_brackets import champion_odds

        champion_odds.cache_clear()
        con = sqlite3.connect(":memory:")
        con.row_factory = sqlite3.Row
        init_database(con)
        con.execute("INSERT INTO sports(sport_id,slug,name,classification,current_season) "
                    "VALUES(1,'cbb','Basketball','D1',2027)")
        con.execute("INSERT INTO seasons(season_id,sport_id,year,label,is_final) VALUES(1,1,1990,'1989–90',1)")
        con.execute("INSERT INTO checkpoints(checkpoint_id,season_id,code,label,sort_order,cutoff_utc) "
                    "VALUES(1,1,'W18','Week 18',18,'1990-03-12T12:00:00Z'),"
                    "(2,1,'W19','Week 19',19,'1990-03-19T12:00:00Z')")
        ratings = {}
        for pid in range(1, 65):
            ratings[pid] = 30 - 0.45 * pid + (3 if pid % 7 == 0 else 0)
            con.execute("INSERT INTO programs(program_id,sport_id,slug,canonical_name) VALUES(?,1,?,?)",
                        (pid, f"team-{pid}", f"Team {pid}"))
            for cp, shift in ((1, 0), (2, 50)):  # W19 follows the first game and must not be used
                con.execute("INSERT INTO rankings(checkpoint_id,program_id,rank,rating,rating_num,record_text) "
                            "VALUES(?,?,?,?,?,'')", (cp, pid, pid, "", ratings[pid] + shift * (pid == 64)))
        # Standard pairing; the lower ID wins every game except where 3 upsets 1 in the region final.
        alive, day, played = list(range(1, 65)), 15, []
        while len(alive) > 1:
            pairs = list(zip(alive[::2], alive[1::2]))
            winners = [max(a, b) if {a, b} == {1, 3} else min(a, b) for a, b in pairs]
            played += [(day, a, b, w) for (a, b), w in zip(pairs, winners)]
            alive, day = winners, day + 2
        semis_losers = [a if w == b else b for _, a, b, w in played[-3:-1]]
        played.insert(-1, (day - 2, *semis_losers, semis_losers[0]))  # national third place
        if drop_game:
            played.pop(5)
        for n, (d, a, b, w) in enumerate(played):
            con.execute("INSERT INTO games(season_id,week,home_school,away_school,home_program_id,away_program_id,"
                        "home_score,away_score,start_utc,ncaa_round) VALUES(1,20,?,?,?,?,?,?,?,'Tournament')",
                        (f"Team {a}", f"Team {b}", a, b, 70 if w == a else 60, 60 if w == a else 70,
                         f"1990-03-{d:02d}T{n % 24:02d}:00:00Z"))
        return con, ratings, champion_odds

    def test_odds_match_a_recursive_bracket_calculation(self):
        from web.render import _win_probability

        con, ratings, champion_odds = self._season()
        name, chance, checkpoint = champion_odds(con, 1990)

        def win(a, b):
            return _win_probability(ratings[a] - ratings[b], sport_slug="cbb")

        def reach(teams):  # each team's chance to win this sub-bracket
            if len(teams) == 1:
                return {teams[0]: 1.}
            left, right = reach(teams[:len(teams) // 2]), reach(teams[len(teams) // 2:])
            out = {}
            for side, other in ((left, right), (right, left)):
                for a, pa in side.items():
                    out[a] = pa * sum(pb * win(a, b) for b, pb in other.items())
            return out

        expected = reach(list(range(1, 65)))
        self.assertEqual((name, checkpoint), ("Team 3", "W18"))
        self.assertAlmostEqual(chance, expected[3], places=12)
        self.assertAlmostEqual(sum(expected.values()), 1.)

    def test_incomplete_field_has_no_odds(self):
        con, _, champion_odds = self._season(drop_game=True)
        self.assertIsNone(champion_odds(con, 1990))

    def test_cached_common_opponents_cross_division_tiebreak(self):
        from random import Random
        from web.conference_policies import rules_for
        from web.conference_standings import Results, Standings

        # Sun Belt East three-way tie (ODU=0, Marshall=1, JMU=2) each 1-1 against one another
        # and all beating cross-division Troy=3; reaches Step.CROSS_DIVISION with common_cache.
        policy = rules_for("cfb", 2026).policy("sun-belt")
        n = 4
        wins = [2, 2, 2, 0]
        games = [3, 3, 3, 3]
        head = [[0] * n for _ in range(n)]
        meetings = [[0] * n for _ in range(n)]
        for w, l in ((0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3)):
            head[w][l] += 1
            meetings[w][l] += 1
            meetings[l][w] += 1
        zeros = [[0] * n for _ in range(n)]
        results = Results(wins, games, head, meetings, zeros, zeros, zeros,
                          wins, games, [0] * n, [0] * n, [0] * n, None, None)
        division = [0, 1, 2]
        plain = Standings(policy, results, Random(7), division=division)
        cached = Standings(policy, results, Random(7), division=division, common_cache={})
        self.assertEqual(cached.order(division), plain.order(division))
        self.assertEqual(cached.reasons, plain.reasons)
