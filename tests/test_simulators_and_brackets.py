"""Release-level contracts for conditional races, fixed brackets and tournament grades."""

import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import unittest
from urllib.parse import urlencode
import zlib

from lxml import html

from cfb.win_probability import win_probability
from tests.archive_site import ROOT, app, document, get, private_archive
from web.render_conferences import render_conference_season
from web.schema import init_database
from web.simulator_index import Fixture, Race, project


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
        for first, finalists, titles in con.execute(
            "SELECT SUM(finish_first_prob),SUM(reach_final_prob),SUM(win_title_prob) "
            "FROM conference_sim_baselines JOIN season_members USING(season_id,program_id) "
            "GROUP BY season_id,conference"
        ):
            self.assertAlmostEqual(first, 1)
            self.assertAlmostEqual(finalists, 2)
            self.assertAlmostEqual(titles, 1)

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
        sim = project(race, "cbb", {}, 2027, "league", 10000)
        self.assertAlmostEqual(sim.first[0], .8, delta=.015)
        self.assertEqual(sim.conf_wins, [1.8, 1.2, 0])
        self.assertEqual(sim.first[2], 0)
        forced = project(race, "cbb", {"ab": "away"}, 2027, "league")
        self.assertEqual(forced.first, [0., 1., 0.])
        self.assertEqual(forced.finalists[1], 1.)  # top seed's bye
        # A plays C on a neutral court, then the winner faces B.
        p = win_probability(20, sport="basketball")
        self.assertAlmostEqual(forced.titles[1], p * .5 + (1 - p) * p, delta=.05)

    def test_standings_ties_use_record_against_the_entire_tied_group(self):
        # A, B and C each beat D and go 1–1 against each other. B has the
        # best overall percentage, followed by C. A has the highest CORS.
        head = [[0,1,0,1], [0,0,1,1], [1,0,0,1], [0,0,0,0]]
        meetings = [[int(i != j) for j in range(4)] for i in range(4)]
        race = Race([{"rating": r} for r in [25,5,10,0]], [2,3,4,0], [5,4,6,3], [2,2,2,0], [3]*4,
                    head, meetings, [], {})
        sim = project(race, "cfb", {}, 2026, "league")
        self.assertEqual(sim.first, [0., 1., 0., 0.])
        self.assertEqual(sim.finalists, [0., 1., 1., 0.])
        # C is now outside the tie. A's win over B takes precedence over B's overall record.
        race.league_games[2] += 1
        race.league_games[3] += 1
        race.league_wins[3] += 1
        race.head_wins[3][2] += 1
        race.head_games[2][3] += 1
        race.head_games[3][2] += 1
        self.assertEqual(project(race, "cfb", {}, 2026, "league").first, [1., 0., 0., 0.])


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
        for r in doc.xpath('//table[@id="advancement"]/tbody/tr')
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
                self.assertIn(path, document(url).xpath("//main//a/@href"))
            for year in years:
                with self.subTest(sport=sport, year=year):
                    doc = document(path + f"?year={year}")
                    odds = bracket_odds(doc)
                    size = 12 if sport == "cfb" else 68
                    self.assertEqual(len(odds), size)
                    self.assertEqual(len(doc.xpath("//form/fieldset")), size - 1)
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
        odds = bracket_odds(document(base))
        con = app()._db()
        ratings = dict(con.execute(
            "SELECT p.slug,r.rating_num FROM rankings r JOIN programs p USING(program_id) "
            "JOIN checkpoints cp USING(checkpoint_id) JOIN seasons s USING(season_id) "
            "JOIN sports sp ON sp.sport_id=s.sport_id WHERE sp.slug='cfb' AND year=2024 AND code='W16'"
        ))
        self.assertAlmostEqual(odds["ohio-state"][0], win_probability(ratings["ohio-state"] - ratings["tennessee"] + 2.23, sport="football"))
        self.assertEqual(odds["oregon"][0], 1.)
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
        game = doc.xpath('//fieldset[legend="First Four 1"]')[0]
        self.assertCountEqual(game.xpath(".//input/@value"), ["114", "341"])  # Howard and Wagner
        con = app()._db()
        ratings = dict(con.execute(
            "SELECT p.slug,r.rating_num FROM programs p JOIN rankings r USING(program_id) "
            "JOIN checkpoints cp USING(checkpoint_id) JOIN seasons s USING(season_id) "
            "WHERE s.year=2024 AND cp.code='W19' AND p.slug IN ('114','341')"
        ))
        odds = bracket_odds(doc)
        self.assertAlmostEqual(odds["341"][0], win_probability(ratings["341"] - ratings["114"], sport="basketball"))
        picked = bracket_odds(document(base + "&pick_r7g1=114"))
        self.assertEqual(picked["114"], [1.] * 7)
        self.assertEqual(picked["341"], [0.] * 7)

    def test_projected_bracket_regions_bids_and_campus_hosts(self):
        doc = document("/cbb/bracket")
        regions = {}
        for row in doc.xpath('//table[@id="advancement"]/tbody/tr'):
            seed = int(row.xpath("th/a/text()")[0].split()[0][1:])
            region, bid = row[0].xpath("a")[0].tail.strip(" ·").split(" · ")
            regions.setdefault(region, []).append(seed)
            self.assertIn(bid, {"Automatic", "At-large"})
        self.assertEqual(len(regions), 4)
        for seeds in regions.values():
            self.assertEqual(set(seeds), set(range(1, 17)))
        auto_rows = doc.xpath('//table[@id="advancement"]/tbody/tr[contains(th,"Automatic")]')
        auto_teams = [Path(row.xpath("th/a/@href")[0]).parent.name for row in auto_rows]
        con = app()._db()
        confs = dict(con.execute(
            "SELECT p.slug,m.conference FROM programs p JOIN season_members m USING(program_id) "
            "JOIN seasons s USING(season_id) WHERE year=2027"
        ))
        affiliated = {c for c in confs.values() if c not in {"", "—", "Independents", "Indep."}}
        self.assertCountEqual([confs[t] for t in auto_teams], affiliated)
        football = document("/cfb/playoff")
        self.assertEqual(len(football.xpath('//table[@id="advancement"]/tbody/tr[contains(th,"Projected champion")]')), 5)
        for n, game in enumerate(football.xpath("//fieldset")[:4], 5):
            labels = [v.strip() for v in game.xpath("label/text()")]
            self.assertEqual([int(s.split()[0][1:]) for s in labels], [n, 17 - n])


class TournamentResearchTests(unittest.TestCase):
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
        seen = set()
        for year in range(2022, 2027):
            doc = document(f"/cbb/tournaments/{year}")
            for row in doc.xpath('//h2[@id]/following-sibling::div[1]/table/tbody/tr'):
                away, home = row[1].xpath(".//a")
                key = (year, int(Path(home.get("href")).parent.name), int(Path(away.get("href")).parent.name))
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
