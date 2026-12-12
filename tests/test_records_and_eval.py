import json
import math
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import urlencode
import zlib

from lxml import html

from cfb.win_probability import win_probability
from tests.archive_site import ROOT, app, document, get
from web.impact_index import build_impact_index
from web.records_index import build_records_index
from web.render_eval import render_eval
from web.render_records import render_records
from web.schema import init_database


def _archive_inputs():
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    init_database(con)
    for sid, slug in [(7, "cfb"), (11, "cbb")]:
        con.execute("INSERT INTO sports VALUES (?,?,?,'',2024,'','')", (sid, slug, slug.upper()))
        names = ["Alpine", "Bay", "Cedar", "Dale", "Elm", "Fir"]
        programs = {}
        for name in names:
            programs[name] = con.execute(
                "INSERT INTO programs(sport_id,slug,canonical_name) VALUES (?,?,?)",
                (sid, name.lower(), name),
            ).lastrowid
        for year in range(2019, 2025):
            is_final = int(year < 2024)
            checkpoint = "FINAL" if is_final else "W3"
            season = con.execute(
                "INSERT INTO seasons(sport_id,year,label,is_final,latest_checkpoint) VALUES (?,?,?,?,?)",
                (sid, year, str(year), is_final, checkpoint),
            ).lastrowid
            cp = con.execute(
                "INSERT INTO checkpoints(season_id,code,label,sort_order) VALUES (?,?,?,99)",
                (season, checkpoint, checkpoint),
            ).lastrowid
            for name, rank, cors in [
                ("Alpine", (1, 1, 1, 26, 1, 1)[year - 2019], (10, 20, 16, -5, 25, 80)[year - 2019]),
                ("Bay", 2, 8), ("Cedar", 3, 6), ("Dale", 4, 4), ("Elm", 5, 2), ("Fir", 6, 0),
            ]:
                if name == "Cedar" and year == 2020:
                    continue
                conference = "East" if name == "Bay" or (name == "Alpine" and year == 2020) else "West"
                con.execute("INSERT INTO rankings VALUES (?,?,?,?,?,?,?,NULL,NULL)",
                            (cp, programs[name], rank, str(cors), cors, "8–0", conference))
            if year != 2021:
                continue
            # Negative home handicap means home favorite. The last two missing
            # observations supply no evaluation grade.
            fixtures = [
                (0, "Alpine", "Bay", 20, 10, -3, 0, 0),
                (5, "Bay", "Alpine", 10, 20, 7, 0, 0),
                (10, "Alpine", "Bay", 17, 24, -14, 1, 0),
                (3, "Alpine", "Bay", 14, 14, 1.5, 0, 0),
                (3, "Alpine", "Bay", 21, 20, 0, 0, 1),
                (1, "Alpine", "Cedar", 24, 21, -3, 0, 0),
                (4, "Alpine", "Unranked", 10, 0, None, 0, 0),
                (6, "Alpine", "Bay", None, None, -2, 0, 0),
            ]
            # Exactly eight completed games in football, twenty in basketball.
            fillers = 1 if slug == "cfb" else 13
            fixtures.extend([(2, "Elm", "Alpine", 24, 10, None, 0, 0)] * fillers)
            for week, home, away, hs, aws, handicap, neutral, post in fixtures:
                con.execute("""
                    INSERT INTO games(season_id,week,home_school,away_school,home_program_id,away_program_id,
                        home_score,away_score,home_handicap_num,neutral_site,postseason)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?)
                """, (season, week, home, away, programs[home], programs.get(away), hs, aws,
                      handicap, neutral, post))
            if slug == "cfb":
                reports = []
                for idx, line in [(0, -7), (1, 7), (2, 8), (4, -1)]:
                    week, home, away, hs, aws, handicap, neutral, _ = fixtures[idx]
                    reports.append({"week": week, "home": home, "away": away, "neutral_site": bool(neutral),
                                    "home_score": hs, "away_score": aws, "home_handicap": str(handicap),
                                    "market_status": "Compared", "provider": "retained", "market_home_handicap": str(line)})
                con.execute("INSERT INTO performance_seasons VALUES(?,?,?,?)",
                            (sid, year, '{"market_games":4}', zlib.compress(json.dumps({"games": reports}).encode())))
    return con


def _fixture():
    con = _archive_inputs()
    build_impact_index(con)
    build_records_index(con)
    return con


def _scorecard(doc):
    return {div.findtext("dt"): div.findtext("dd") for div in doc.xpath('//section[@id="scorecard"]//dl/div')}


def _table(doc, label):
    return [[cell.text_content() for cell in row] for row in doc.xpath("//table[@aria-label=$label]/tbody/tr", label=label)]


class SeasonRecordsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.con = _fixture()
        cls.addClassCleanup(cls.con.close)

    def records(self, sport="cfb", **query):
        return html.fromstring(render_records(self.con, sport, query))

    def test_final_peaks_schedules_year_to_year_and_conferences(self):
        for sport, games, sos in [("cfb", 8, (5 * 8 + 6 + 2) / 7), ("cbb", 20, (5 * 8 + 6 + 13 * 2) / 19)]:
            with self.subTest(sport=sport):
                page = self.records(sport)
                self.assertEqual(page.xpath("//section/@id"), ["peak", "sos", "streaks", "turnarounds", "conferences"])
                peaks = _table(page, "Peak single-season CORS ratings")
                self.assertEqual(peaks[0], ["1", "Alpine", "2023", "25.00", "#1", "8–0", "—"])
                self.assertNotIn("2024", [r[2] for r in peaks])
                self.assertEqual(page.xpath('//section[@id="peak"]//tbody/tr[1]//a/@href'),
                                 [f"/{sport}/teams/alpine/2023"])
                self.assertEqual(_table(page, "Toughest schedules (played SOS)"),
                                 [["1", "Alpine", "2021", f"{sos:.2f}", f"{games-1} / {games}", "8–0", "16.00"]])
                turn = _table(page, "Biggest single-season turnarounds")
                self.assertEqual(turn[0], ["1", "Alpine", "2023", "2022", "-5.00", "25.00", "+30.00"])
                self.assertEqual(page.xpath('//section[@id="turnarounds"]//tbody/tr[1]//a/@href'),
                                 [f"/{sport}/teams/alpine/2023", f"/{sport}/teams/alpine/2022"])
                confs = _table(self.records(sport, era="2021-2021"), "Most dominant conference seasons")
                # West beat Bay three times, lost once, tied once, and beat an unranked opponent.
                self.assertEqual(confs, [["1", "West", "2021", "5", "5.60", "16.00", "75.0%"]])
                self.assertEqual(page.xpath('//section[@id="conferences"]//tbody/tr[1]//a/@href'),
                                 [f"/{sport}/conferences/west/2023"])
        prior = self.con.execute("""
            SELECT r.year, r.prev_year, r.cors_delta FROM season_records_summary r JOIN programs p USING(program_id)
            WHERE p.sport_id=7 AND p.slug='cedar' AND r.year=2021
        """).fetchone()
        self.assertEqual(tuple(prior), (2021, None, None))
        active = self.con.execute("""
            SELECT r.is_final, r.closing_rank,r.closing_cors,r.cors_delta FROM season_records_summary r
            JOIN programs p USING(program_id) WHERE p.sport_id=7 AND p.slug='alpine' AND r.year=2024
        """).fetchone()
        self.assertEqual(tuple(active), (0, 1, 80, 55))

    def test_streaks_break_on_missing_or_unranked_year_and_clip_after_realignment(self):
        rows = self.con.execute("""
            SELECT start_year,end_year,length,peak_cors FROM program_streaks JOIN programs USING(program_id)
            WHERE programs.sport_id=7 AND slug='alpine' AND kind='rank_1' ORDER BY start_year
        """).fetchall()
        self.assertEqual([tuple(r) for r in rows], [(2019, 2021, 3, 20), (2023, 2023, 1, 25)])
        rows = self.con.execute("""
            SELECT start_year,end_year FROM program_streaks JOIN programs USING(program_id)
            WHERE programs.sport_id=7 AND slug='cedar' AND kind='top_10' ORDER BY start_year
        """).fetchall()
        self.assertEqual([tuple(r) for r in rows], [(2019, 2019), (2021, 2023)])
        doc = self.records(table="streaks", conference="west", era="2019-2021")
        rank_one = [row[1] for row in _table(doc, "Longest final-ranking streaks") if row[1] != "—"]
        self.assertEqual(len(rank_one), 2)
        self.assertTrue(all("1 season" in s and "active" not in s for s in rank_one))
        self.assertIn("2021", rank_one[0])
        self.assertIn("2019", rank_one[1])
        self.assertIn("2023 · active", self.records(table="streaks").text_content())

    def test_overlay_uses_same_observations_as_table_and_breaks_year_gaps(self):
        page = self.records(teams="Alpine,cedar,bay", era="2019-2021")
        self.assertEqual(_table(page, "Closing CORS by season"), [
            ["2019", "10.00", "6.00", "8.00"], ["2020", "20.00", "—", "8.00"], ["2021", "16.00", "6.00", "8.00"],
        ])
        self.assertEqual(len(page.xpath('//svg/g[title="Cedar"]/circle')), 2)
        self.assertEqual(page.xpath('//svg/g[title="Cedar"]/polyline'), [])
        self.assertEqual(len(page.xpath('//svg/g[title="Alpine"]/polyline')), 1)
        leagues = self.records("cbb", conferences="west,East", era="2021-2021")
        self.assertEqual(_table(leagues, "Mean closing CORS by season"), [["2021", "5.60", "8.00"]])
        self.assertEqual(len(leagues.xpath("//svg/g/circle")), 2)
        for query in [
            {"teams": "alpine"}, {"teams": "alpine,Alpine"}, {"teams": "bay,absent"},
            {"conferences": "west,missing"}, {"teams": "bay,alpine", "conferences": "east,west"},
            {"teams": "a,b,c,d,e,f"}, {"teams": "bay,<script>alert(1)</script>"},
        ]:
            doc = self.records(**query)
            self.assertFalse(doc.xpath("//main//svg|//main//script"), query)
        self.assertEqual(len(self.records(teams="alpine,bay,cedar,dale,elm").xpath("//svg/g")), 5)


class ForecastGradeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.con = _fixture()
        cls.addClassCleanup(cls.con.close)

    def evaluate(self, sport="cfb", **query):
        return html.fromstring(render_eval(self.con, sport, query))

    def test_handicap_orientation_tie_push_pick_em_and_missing_results(self):
        for sid, sport in [(7, "football"), (11, "basketball")]:
            facts = self.con.execute("""
                SELECT f.*, g.home_handicap_num AS handicap FROM eval_game_facts f JOIN games g USING(game_id)
                WHERE f.sport_id=? ORDER BY game_id
            """, (sid,)).fetchall()
            expected_bands = (["3-7", "7-14", "14-21", "0-3", "0-3", "3-7"] if sid == 7 else
                              ["2-5", "5-10", "10-15", "0-2", "0-2", "2-5"])
            self.assertEqual([r["spread_bucket"] for r in facts], expected_bands)
            self.assertEqual([(r["home_favored"], r["fav_won"], r["covered_cors"]) for r in facts], [
                (1, 1, 1), (0, 1, 1), (1, 0, 0),
                (0, None, 0), (None, None, None), (1, 1, None),
            ])
            for fact, error in zip(facts, [-7, 3, 21, -1.5, -1, 0], strict=True):
                self.assertEqual((fact["signed_err"], fact["abs_err"], fact["sq_err"]), (error, abs(error), error**2))
                self.assertAlmostEqual(fact["pred_win_prob"], win_probability(abs(fact["handicap"]), sport=sport))
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM eval_game_facts WHERE sport_id=11 AND market_sq_err IS NOT NULL").fetchone()[0], 0)

    def test_scorecard_market_pairing_coverage_and_bias(self):
        s = _scorecard(self.evaluate())
        self.assertEqual(s, {
            "Games graded": "6", "Straight-up accuracy": "75.0% (4 decisions)", "MAE": "5.58",
            "RMSE": f"{math.sqrt(502.25 / 6):.2f}", "Bias": "+2.42", "Paired games": "4",
            "CORS vs. market ATS (W–L–P)": "1–1–1 · 1 no picks",
            "Paired CORS RMSE": f"{math.sqrt(500 / 4):.2f}", "Paired market RMSE": f"{math.sqrt(19 / 4):.2f}",
        })
        self.assertEqual(_scorecard(self.evaluate("cbb")), {k: s[k] for k in ("Games graded", "Straight-up accuracy", "MAE", "RMSE", "Bias")})
        self.assertEqual(_table(self.evaluate(), "Season-by-season RMSE"),
                         [["2021", s["RMSE"], s["Paired CORS RMSE"], s["Paired market RMSE"]]])
        for venue, games in [("home", 2), ("away", 2), ("neutral", 1)]:
            self.assertEqual(_scorecard(self.evaluate(venue=venue))["Games graded"], str(games))
        # Both sides of one game belong to West; it is counted once.
        for filters, games in [
            ({"conference": "west"}, 6), ({"conference": "east"}, 5), ({"season": "2019"}, 0),
            ({"era": "2010s"}, 0), ({"era": "2020s"}, 6), ({"era": "2022-2021"}, 0),
            ({"bucket": "0-3"}, 2), ({"bucket": "3-7"}, 2), ({"bucket": "7-14"}, 1), ({"bucket": "14+"}, 1),
            ({"week_range": "early"}, 3), ({"week_range": "mid"}, 1), ({"week_range": "late"}, 1),
            ({"week_range": "postseason"}, 1), ({"conference": "east", "venue": "home", "bucket": "3-7",
                "week_range": "early", "era": "2020-2022", "season": "2021"}, 1),
            ({"season": "wrong"}, 0), ({"conference": "missing"}, 0), ({"bucket": "bad"}, 0),
        ]:
            with self.subTest(filters=filters):
                self.assertEqual(_scorecard(self.evaluate(**filters))["Games graded"], str(games))
        for stage, count in [("early", 4), ("mid", 1), ("late", 0), ("postseason", 1)]:
            self.assertEqual(_scorecard(self.evaluate("cbb", week_range=stage))["Games graded"], str(count))
        self.assertIn("No graded games", self.evaluate(era="bad").text_content())

    def test_spread_filters_use_sport_specific_boundaries_and_preserve_older_links(self):
        fixtures = [
            ("cfb", ["0-3", "3-7", "7-14", "14-21", "21-28", "28-35", "35+"], [2, 2, 1, 1, 0, 0, 0]),
            ("cbb", ["0-2", "2-5", "5-10", "10-15", "15-20", "20-25", "25+"], [2, 2, 1, 1, 0, 0, 0]),
        ]
        for slug, keys, counts in fixtures:
            page = self.evaluate(slug)
            self.assertEqual(page.xpath('//select[@name="bucket"]/option/@value'), ["all", *keys])
            rows = _table(page, "Breakdown by spread bucket")
            self.assertEqual([row[0] for row in rows], [key.replace("-", "–") for key in keys])
            self.assertEqual([int(row[1]) for row in rows], counts)
            for key, count in zip(keys, counts, strict=True):
                self.assertEqual(_scorecard(self.evaluate(slug, bucket=key))["Games graded"], str(count))
            for key, total, east in [("0-3", 2, 2), ("3-7", 2, 1), ("7-14", 1, 1), ("14+", 1, 1)]:
                with self.subTest(sport=slug, saved_link=key):
                    saved = self.evaluate(slug, bucket=key)
                    self.assertEqual(_scorecard(saved)["Games graded"], str(total))
                    self.assertEqual(saved.xpath('//select[@name="bucket"]/option[@selected]/@value'), [key])
                    filtered = self.evaluate(slug, bucket=key, conference="east")
                    self.assertEqual(_scorecard(filtered)["Games graded"], str(east))
            self.assertEqual(_scorecard(self.evaluate(slug, bucket="14 "))["Games graded"], "1")
            self.assertEqual(_scorecard(self.evaluate(slug, bucket="99+"))["Games graded"], "0")

    def test_index_assigns_every_exact_cut_to_the_higher_range(self):
        con = _archive_inputs()
        self.addCleanup(con.close)
        expected = {}
        for sid, cuts in [(7, [3, 7, 14, 21, 28, 35]), (11, [2, 5, 10, 15, 20, 25])]:
            season = con.execute("SELECT season_id FROM seasons WHERE sport_id=? AND year=2021", (sid,)).fetchone()[0]
            keys = [f"{a}-{b}" for a, b in zip([0, *cuts[:-1]], cuts, strict=True)] + [f"{cuts[-1]}+"]
            for i, cut in enumerate(cuts):
                for line, key in [(cut - 0.01, keys[i]), (-cut, keys[i + 1])]:
                    game = con.execute("""
                        INSERT INTO games(season_id,week,home_school,away_school,home_program_id,away_program_id,
                                          home_score,away_score,home_handicap_num,neutral_site,postseason)
                        SELECT season_id,1,home_school,away_school,home_program_id,away_program_id,17,13,?,0,0
                        FROM games WHERE season_id=? AND week=0
                    """, (line, season))
                    expected[game.lastrowid] = key
        build_impact_index(con)
        build_records_index(con)
        actual = dict(con.execute("SELECT game_id,spread_bucket FROM eval_game_facts"))
        self.assertEqual({game: actual[game] for game in expected}, expected)
        # A saved 3–7 basketball link spans two new ranges and excludes both outer edges.
        saved = html.fromstring(render_eval(con, "cbb", {"bucket": "3-7"}))
        rows = _table(saved, "Breakdown by spread bucket")
        self.assertEqual([(r[0], r[1]) for r in rows if r[1] != "0"], [("2–5", "3"), ("5–10", "1")])

    def test_repeated_football_fixture_needs_a_unique_market_quote(self):
        con = _archive_inputs()
        self.addCleanup(con.close)
        season = con.execute("SELECT season_id FROM seasons WHERE sport_id=7 AND year=2021").fetchone()[0]
        con.execute("UPDATE games SET excitement_source_game='first' WHERE season_id=? AND week=0", (season,))
        for date in ("2021-08-26", "2021-08-27"):
            con.execute("""
                INSERT INTO games(season_id,week,home_school,away_school,home_program_id,away_program_id,
                                  home_score,away_score,home_handicap_num,game_date)
                SELECT season_id,week,home_school,away_school,home_program_id,away_program_id,
                       home_score,away_score,home_handicap_num,? FROM games WHERE season_id=? AND excitement_source_game='first'
            """, (date, season))
        blob = con.execute("SELECT report_json_zlib FROM performance_seasons WHERE sport_id=7").fetchone()[0]
        report = json.loads(zlib.decompress(blob))
        first = report["games"][0]
        first["game_id"] = "first"
        report["games"].append(dict(first, game_id="second", game_date="2021-08-26", market_home_handicap="2"))
        con.execute("UPDATE performance_seasons SET report_json_zlib=? WHERE sport_id=7",
                    (zlib.compress(json.dumps(report).encode()),))
        build_impact_index(con)
        build_records_index(con)
        lines = con.execute("""
            SELECT market_home_handicap FROM eval_game_facts WHERE sport_id=7 AND week=0 ORDER BY game_id
        """).fetchall()
        self.assertEqual([r[0] for r in lines], [-7, 2, None])

    def test_calibration_plot_and_table_use_mean_probability_and_only_decisions(self):
        for slug, sport in [("cfb", "football"), ("cbb", "basketball")]:
            page = self.evaluate(slug)
            rows = _table(page, "Favorite win probability calibration")
            self.assertEqual([r[0] for r in rows], [f"{n}–{n + 5}%" for n in range(50, 100, 5)])
            expected = {n: [] for n in range(50, 100, 5)}
            for spread, win in [(3, 1), (7, 1), (14, 0), (3, 1)]:
                p = win_probability(spread, sport=sport)
                expected[5 * int(20 * p)].append((p, win))
            for row, values in zip(rows, expected.values(), strict=True):
                n = len(values)
                self.assertEqual(row[1], str(n))
                self.assertEqual(row[2], str(sum(w for _, w in values)))
                self.assertEqual(row[3:], [f"{sum(p for p, _ in values)/n:.1%}", f"{sum(w for _, w in values)/n:.1%}"]
                                 if n else ["—", "—"])
            svg = page.xpath('//section[@id="calibration"]//svg')[0]
            self.assertEqual(svg.get("role"), "img")
            self.assertTrue(svg.findtext("desc"))
            reference = svg.xpath('g[title="Perfect calibration"]/polyline/@points')[0]
            (x0, y0), (x1, y1) = [tuple(map(float, xy.split(","))) for xy in reference.split()]
            self.assertLess(x0, x1)
            self.assertGreater(y0, y1)
            dots = svg.xpath('g[title="Observed"]/circle')
            self.assertEqual(len(dots), sum(bool(values) for values in expected.values()))
            for dot, values in zip(dots, filter(bool, expected.values()), strict=True):
                p = sum(p for p, _ in values) / len(values)
                observed = sum(w for _, w in values) / len(values)
                self.assertAlmostEqual((float(dot.get("cx")) - x0) / (x1 - x0), (p - .5) / .5, places=3)
                self.assertAlmostEqual((float(dot.get("cy")) - y0) / (y1 - y0), (observed - .5) / .5, places=3)

    def test_conference_filter_reads_the_games_once(self):
        db = _fixture()
        self.addCleanup(db.close)
        statements = []
        db.set_trace_callback(statements.append)
        render_eval(db, "cfb", {"conference": "west"})
        db.set_trace_callback(None)
        self.assertEqual(sum("eval_observations" in statement for statement in statements), 1)

    def test_probability_band_edges_and_weighted_mean(self):
        db = _fixture()
        self.addCleanup(db.close)
        ids = db.execute("SELECT game_id FROM eval_game_facts WHERE sport_id=7 ORDER BY game_id").fetchall()
        for (game_id,), p in zip(ids, [.5, .5499, .55, .99, 1, 1], strict=True):
            db.execute("UPDATE eval_game_facts SET pred_win_prob=? WHERE game_id=?", (p, game_id))
        # The conference view computes directly from individual observations.
        page = html.fromstring(render_eval(db, "cfb", {"conference": "west"}))
        rows = _table(page, "Favorite win probability calibration")
        self.assertEqual(rows[0], ["50–55%", "2", "2", "52.5%", "100.0%"])
        self.assertEqual(rows[1], ["55–60%", "1", "0", "55.0%", "0.0%"])
        self.assertEqual(rows[9], ["95–100%", "1", "1", "100.0%", "100.0%"])


class ArchiveExplorerTests(unittest.TestCase):
    def test_published_season_reports_agree_with_all_game_and_paired_scores(self):
        for sport, year in [("cfb", 2014), ("cbb", 2026)]:
            report = app()._db().execute(
                "SELECT summary_json FROM performance_seasons JOIN sports USING(sport_id) WHERE slug=? AND year=?",
                (sport, year),
            ).fetchone()
            s = json.loads(report[0])
            score = _scorecard(document(f"/{sport}/performance/explore?season={year}"))
            self.assertEqual(score["Games graded"], f"{s.get('game_count', s.get('games')):,}")
            self.assertEqual(score["MAE"], f"{float(s['mae']):.2f}")
            self.assertEqual(score["RMSE"], f"{float(s['rmse']):.2f}")
            if sport == "cfb":
                self.assertEqual(score["Paired games"], str(s["market_games"]))
                self.assertEqual(score["Paired CORS RMSE"], f"{float(s['paired_cors_rmse']):.2f}")
                self.assertEqual(score["Paired market RMSE"], f"{float(s['market_rmse']):.2f}")
                self.assertEqual(score["CORS vs. market ATS (W–L–P)"],
                                 f'{s["market_wins"]}–{s["market_losses"]}–{s["market_pushes"]} · {s["market_no_picks"]} no picks')
            else:
                self.assertNotIn("Paired games", score)

    def test_discovery_link_targets_limits_and_scoped_basketball_ids(self):
        for sport in ["cfb", "cbb"]:
            records = f"/{sport}/records"
            for source in ["/", f"/{sport}", f"/{sport}/games"]:
                self.assertIn(records, document(source).xpath("//a/@href"))
            self.assertIn(f"/{sport}/performance/explore", document(f"/{sport}/performance").xpath("//a/@href"))
            for limit in [25, 50, 100]:
                qs = urlencode({"table": "peak", "limit": limit, "era": "2000-2025", "conference": "sec"})
                page = document(f"{records}?{qs}")
                self.assertEqual(page.xpath("//section/@id"), ["peak"])
                rows = page.xpath("//section//tbody/tr")
                self.assertEqual(len(rows), limit)
                self.assertTrue(all(2000 <= int(r[2].text) <= 2025 for r in rows))
                top_season = document(rows[0][1].find("a").get("href"))
                self.assertIn(rows[0][1].text_content(), top_season.xpath("//h1")[0].text_content())
            example = f"/{sport}/performance/explore?season=2025&bucket=14"
            self.assertEqual(get(example + "+"), get(example + "%2B"))
        page = document("/cbb/records?teams=duke,North+Carolina,alabama&era=2010s")
        self.assertEqual(page.xpath("//details//thead/tr/th/text()"), ["Season", "Duke", "North Carolina", "Alabama"])
        self.assertEqual(len(page.xpath("//details//tbody/tr")), 10)

    def test_standalone_web_package_renders_all_explorers_without_legacy_urls(self):
        release = app()
        script = """
from pathlib import Path
import sys
from urllib.parse import urlsplit
sys.path.insert(0,sys.argv[1])
from web.app import create_app
app = create_app(Path(sys.argv[2]), Path(sys.argv[1]))
assert app._db().execute('SELECT COUNT(*) FROM pages').fetchone()[0] == 0
for sport, teams in [('cfb','alabama,ohio-state,georgia'), ('cbb','duke,north-carolina')]:
    for url in [f'/{sport}/records', f'/{sport}/records?teams={teams}',
                f'/{sport}/records?conferences=sec,big-ten,big-12', f'/{sport}/performance/explore',
                f'/{sport}/performance/explore?era=2014-2025&season=2025&conference=sec&venue=home&bucket=3-7&week_range=mid']:
        parts, status = urlsplit(url), []
        data = b''.join(app({'PATH_INFO':parts.path,'QUERY_STRING':parts.query}, lambda s,h: status.append(s)))
        assert status == ['200 OK'] and b'.html' not in data, url
        if parts.query or 'explore' in parts.path:
            assert b'<svg' in data and b'<details>' in data, url
assert not (set(sys.modules) & {'cfb','cbb','bs4','lxml','numpy','PIL','pandas'})
"""
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copytree(ROOT / "web", Path(tmp) / "web", ignore=shutil.ignore_patterns("__pycache__"))
            check = subprocess.run([sys.executable, "-IS", "-c", script, tmp, str(release.db_path)], cwd=tmp,
                                   capture_output=True, text=True)
            self.assertEqual(check.returncode, 0, check.stderr)
