"""Offline acquisition, snapshot, release and WSGI contracts for Estimated NET."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
from unittest.mock import Mock, patch

from lxml import html

from cbb.net_boxscores import parse_espn_summary
from scripts import hosted_update
from scripts.prepare_cbb_net import backfill, main as prepare_net
from tests.test_archive_pipeline import ArchiveCase
from tests.test_bubble_watch import _Season
from tests.test_web_site import _wsgi_call
from web.app import create_app
from web.archive_net import counted_games, ensure_net_tables, ingest_box_scores, recompute_cbb_net
from web.export_db import export_from_archives
from web.render_net import format_rank_delta

FIRST = "2026-11-02T11:00:00Z"
SECOND = "2026-11-03T11:00:00Z"
ROW = dict(id=1, sourceId="901", season=2027, homeTeam="Home", awayTeam="Away", homeTeamId=11,
           awayTeamId=12, startDate="2026-11-01T19:00:00Z", startTimeTbd=False, neutralSite=False,
           status="final", homePoints=75, awayPoints=70)


def summary(event="901"):
    def team(tid):
        stats = {"fieldGoalsMade-fieldGoalsAttempted": "24-59", "freeThrowsMade-freeThrowsAttempted": "10-13",
                 "offensiveRebounds": "9", "turnovers": "10"}
        if tid == "101":
            stats["totalTurnovers"] = "11"
        return dict(team=dict(id=tid), statistics=[dict(name=k, displayValue=v) for k, v in stats.items()])

    sides = [dict(team=dict(id="101"), homeAway="home", score="75"),
             dict(team=dict(id="102"), homeAway="away", score="70")]
    return dict(header=dict(id=event, competitions=[dict(competitors=sides)]),
                boxscore=dict(teams=[team("102"), team("101")]))


def drop_wab_columns(con):
    con.execute("ALTER TABLE cbb_net_snapshots DROP COLUMN bubble_pythag")
    for name in ("wab", "wab_rank", "prev_wab", "prev_wab_rank", "net_off_eff", "net_def_eff"):
        con.execute(f"ALTER TABLE cbb_net_rankings DROP COLUMN {name}")


class PipelineTests(ArchiveCase):
    def setUp(self):
        super().setUp()
        self.path = self.small_archive("cbb", 2027, "W0", "2026-10-26T10:00:00Z")
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("UPDATE conferences SET name='ACC'")
        self.db.commit()

    def game(self, gid=1, start=ROW["startDate"]):
        self.db.execute("""INSERT INTO games(game_id,year,week,provider_game_id,home_school_id,away_school_id,
            home_score,away_score,start_utc) VALUES(?,2027,1,?,1,2,75,70,?)""", (gid, str(gid), start))
        self.db.execute("INSERT INTO cbb_game_sources VALUES (?,?,?,'101','102')", (gid, str(gid), str(900+gid)))

    def collect(self, **kwargs):
        return ingest_box_scores(self.db, 2027, cutoff_utc=SECOND, retrieved_at=SECOND, **kwargs)

    def fit(self, stamp):
        return recompute_cbb_net(self.db, 2027, as_of_date=stamp[:10], cutoff_utc=stamp, updated_at=stamp)

    def test_espn_unavailable_box_is_distinct_from_missing_turnovers(self):
        event = summary("401928625")
        for team in event["boxscore"]["teams"]:
            team["statistics"] = []
        with self.assertRaisesRegex(ValueError, "^Missing ESPN box score stats$"):
            parse_espn_summary(event, "401928625")
        event["boxscore"]["teams"][0]["statistics"] = [dict(name="other", displayValue="0")]
        with self.assertRaisesRegex(ValueError, "^Missing ESPN turnovers$"):
            parse_espn_summary(event, "401928625")

    def test_completed_season_backfill_prefers_final_checkpoint_and_accepts_overrides(self):
        cutoff = "2026-04-13T10:00:00+00:00"
        self.db.execute("""INSERT INTO seasons(year,label,latest_checkpoint,is_final,updated_at)
            VALUES (2026,'2025–26','FINAL',1,'')""")
        self.db.executemany("""INSERT INTO checkpoints(checkpoint_id,year,code,label,sort_order,cutoff_utc)
            VALUES (?,2026,?,?,?,?)""", [(2, "W0", "Preseason", 0, "2025-10-27T10:00:00Z"),
                                         (3, "FINAL", "Final", 24, cutoff)])
        self.db.execute("INSERT INTO rankings SELECT 2,school_id,rank,rating,record_text,conf_id,mov,sos FROM rankings")
        self.db.execute("""INSERT INTO games(game_id,year,week,provider_game_id,home_school_id,away_school_id,
            home_score,away_score,start_utc) VALUES(1,2026,23,'1',1,2,75,70,'2026-04-07T01:00')""")
        self.db.commit()
        raw = self.work / "games.json"
        raw.write_text(json.dumps([dict(ROW, season=2026, homeTeamSourceId="101", awayTeamSourceId="102")]))
        boxes = self.work / "boxes.csv"
        boxes.write_text("game_id,team_id,team_score,field_goals_attempted,offensive_rebounds,total_turnovers,free_throws_attempted\n"
                         "901,101,75,60,5,12,15\n901,102,70,50,8,9,10\n")
        args = ["--db", str(self.path), "--year", "2026", "--games-json", str(raw), "--csv", str(boxes)]
        with patch("builtins.print") as output:
            prepare_net(args)
            self.assertEqual(json.loads(output.call_args.args[0])["status"], "ok")
            prepare_net(args + ["--cutoff-utc", "2026-04-09T10:00:00Z", "--as-of-date", "2026-04-08"])
        self.assertEqual(self.db.execute("""SELECT year,as_of_date,cutoff_utc,games_counted FROM cbb_net_snapshots
            ORDER BY as_of_date""").fetchall(), [(2026, "2026-04-08", "2026-04-09T10:00:00Z", 1),
                                                (2026, "2026-04-13", cutoff, 1)])

    def test_espn_reversed_order_turnovers_incremental_and_validation(self):
        ensure_net_tables(self.db)
        self.game()
        self.game(2)
        boxes = parse_espn_summary(json.dumps(summary()), "901")
        self.assertEqual([(b.team_id, b.points, b.fga, b.orb, b.tov, b.fta) for b in boxes],
                         [("102", 70, 59, 9, 10, 13), ("101", 75, 59, 9, 11, 13)])
        with self.assertRaisesRegex(ValueError, "event ID"):
            parse_espn_summary(summary(), "902")
        bad = summary("902")
        bad["header"]["competitions"][0]["competitors"][0]["score"] = "76"
        transport = Mock(side_effect=[summary(), bad, summary("902")])
        first = self.collect(fetch_espn=True, transport=transport)
        self.assertEqual(first["fetched"], 1)
        self.assertIn("score mismatch", first["errors"][0])
        self.assertEqual(self.collect(fetch_espn=True, transport=transport)["fetched"], 1)
        self.assertEqual(self.collect(fetch_espn=True, transport=transport)["fetched"], 0)
        self.assertEqual([call.args[0].split("=")[-1] for call in transport.call_args_list], ["901", "902", "902"])
        self.assertEqual(self.db.execute("SELECT count(*) FROM cbb_box_scores").fetchone()[0], 4)

    def test_retained_history_and_json_csv_team_and_score_checks(self):
        ensure_net_tables(self.db)
        self.game()
        self.game(2)
        self.db.execute("DELETE FROM cbb_game_sources")
        history = self.work / "history.sqlite3"
        with closing(sqlite3.connect(history)) as raw, raw:
            raw.execute("CREATE TABLE games(id,season,raw_json)")
            raw.execute("INSERT INTO games VALUES(1,2027,?)", (json.dumps(ROW),))
            raw.execute("CREATE TABLE teams(id,season,raw_json)")
            raw.executemany("INSERT INTO teams VALUES(?,2027,?)",
                            [(i, json.dumps(dict(sourceId=str(i + 90)))) for i in (11, 12)])
        extra = self.work / "raw.json"
        extra.write_text(json.dumps([dict(ROW, id=2, sourceId="902")]))
        self.assertEqual(backfill(self.db, 2027, history, [extra]), 2)
        self.assertEqual(self.db.execute("SELECT * FROM cbb_game_sources ORDER BY game_id").fetchall(),
                         [(1, "1", "901", "101", "102"), (2, "2", "902", "101", "102")])
        path = self.work / "boxes.csv"
        data = ("game_id,team_id,team_score,field_goals_attempted,offensive_rebounds,total_turnovers,free_throws_attempted\n"
                "901,101,75,60,5,12,15\n901,102,70,50,8,9,10\n902,104,75,60,5,10,10\n902,102,70,50,8,9,10\n")
        path.write_text(data)
        result = self.collect(csv_path=path)
        self.assertEqual(result["imported"], 1)
        self.assertIn("Team ID mismatch", result["errors"][0])
        path.write_text(data.replace("104,75", "101,76"))
        self.assertIn("score mismatch", self.collect(csv_path=path)["errors"][0])
        self.assertEqual(self.db.execute("SELECT count(*) FROM cbb_box_scores").fetchone()[0], 2)

    def test_existing_v3_archive_migrates_in_place_with_unknown_previous_wab(self):
        ensure_net_tables(self.db)
        self.game()
        self.collect(fetch_espn=True, transport=lambda _: summary())
        self.fit(FIRST)
        drop_wab_columns(self.db)
        ensure_net_tables(self.db)
        ensure_net_tables(self.db)
        self.assertTrue(self.db.in_transaction)
        self.assertEqual(self.db.execute("SELECT rank,wab,wab_rank,prev_wab,prev_wab_rank FROM cbb_net_rankings "
                                         "ORDER BY rank").fetchall(), [(1, None, None, None, None), (2, None, None, None, None)])
        sid = self.fit(SECOND)["snapshot_id"]
        self.assertEqual(self.db.execute("""SELECT prev_rank,wab_rank,prev_wab,prev_wab_rank FROM cbb_net_rankings
            WHERE snapshot_id=? AND wab IS NOT NULL ORDER BY rank""", (sid,)).fetchall(),
            [(1, 1, None, None), (2, 2, None, None)])

    def test_visibility_baseline_digest_and_last_good_snapshot(self):
        ensure_net_tables(self.db)
        self.game()
        self.game(2, "2026-11-02T23:00:00Z")
        self.game(3, "2026-11-03T10:00:00Z")
        self.game(4)
        self.game(5)
        self.db.execute("CREATE TABLE cancelled_games(game_id PRIMARY KEY)")
        self.db.execute("INSERT INTO cancelled_games VALUES(4)")
        self.db.execute("UPDATE games SET away_division='non-d1' WHERE game_id=5")
        self.assertEqual([r["game_id"] for r in counted_games(self.db, 2027, SECOND)], [1, 2])
        self.db.execute("CREATE TABLE verified_finals(provider_game_id,verified_at)")
        self.db.execute("INSERT INTO verified_finals VALUES('3',?)", (SECOND,))
        self.assertEqual([r["game_id"] for r in counted_games(self.db, 2027, SECOND)], [1, 2, 3])
        self.collect(fetch_espn=True, transport=lambda url: summary(url[-3:]))
        first, second = self.fit(FIRST), self.fit(SECOND)
        self.assertNotEqual(first["input_digest"], second["input_digest"])
        self.assertEqual(second, self.fit(SECOND))
        before = self.db.execute("SELECT * FROM cbb_net_snapshots ORDER BY as_of_date").fetchall()
        self.assertEqual(len(before), 2)
        self.assertEqual(before[1][-2], first["snapshot_id"])
        self.assertEqual(self.db.execute("""SELECT count(*) FROM cbb_net_rankings a JOIN cbb_net_rankings b
            USING(school_id) WHERE a.snapshot_id=? AND b.snapshot_id=? AND b.prev_rank=a.rank
            AND b.prev_wab=a.wab AND b.prev_wab_rank=a.wab_rank AND b.wab!=a.wab""",
            (first["snapshot_id"], second["snapshot_id"])).fetchone()[0], 2)
        self.db.execute("DELETE FROM cbb_box_scores WHERE game_id=1")
        self.assertEqual(self.fit(SECOND)["status"], "insufficient_coverage")
        self.assertEqual(before, self.db.execute("SELECT * FROM cbb_net_snapshots ORDER BY as_of_date").fetchall())

    def hosted(self, espn_transport=None):
        cycle = Mock(year=2027, cache_only=False, doc=dict(as_of=FIRST, responses={"games-0": dict(retrieved_at=FIRST)}))
        cycle.fetch.return_value = json.dumps([ROW])
        return hosted_update.basketball_update(self.path, self.work, cycle, None, Mock(), "monday",
                                               espn_transport=espn_transport)

    def test_hosted_capture_without_network(self):
        with patch("cbb.net_boxscores.urlopen") as network:
            stats = self.hosted()
            network.assert_not_called()
        self.assertEqual(stats["net"]["status"], "insufficient_coverage")
        self.assertEqual(self.db.execute("SELECT source_game_id FROM cbb_game_sources").fetchone(), ("901",))

    def test_fit_failure_is_isolated_from_cors(self):
        with patch("web.archive_net.estimate_net", side_effect=ValueError("fit failed")):
            result = self.hosted(lambda _: summary())
        self.assertEqual(result["net"], {"status": "error", "reason": "fit failed"})
        self.assertEqual(self.db.execute("SELECT latest_checkpoint FROM seasons").fetchone(), ("W1",))
        self.assertEqual(self.db.execute("SELECT count(*) FROM cbb_net_snapshots").fetchone(), (0,))

    def test_hosted_espn_failure_preserves_grading(self):
        stats = self.hosted(Mock(side_effect=TimeoutError("offline")))
        self.assertEqual(stats["checkpoint"], "W1")
        self.assertEqual(stats["net"]["errors"], ["901: offline"])
        self.assertEqual(self.db.execute("SELECT home_score,away_score FROM games").fetchone(), (75, 70))

    def test_export_latest_snapshot_quadrants_by_estimate_and_privacy(self):
        self.assertEqual(self.hosted(lambda _: summary())["net"]["status"], "ok")
        self.fit(SECOND)
        # No. 31 is Q2 at home, although the CORS opponent is in the top two.
        self.db.execute("UPDATE cbb_net_rankings SET rank=31 WHERE school_id=2 AND prev_rank IS NOT NULL")
        self.db.execute("INSERT INTO meta VALUES ('built_at_utc',?)", (SECOND,))
        self.db.commit()
        self.path.rename(self.work / "cbb-archive.sqlite3")
        self.small_archive("cfb", 2026, "PRESEASON", FIRST).rename(self.work / "cfb-archive.sqlite3")
        with closing(sqlite3.connect(self.work / "cfb-archive.sqlite3")) as cfb, cfb:
            cfb.execute("INSERT INTO meta VALUES ('built_at_utc',?)", (SECOND,))
        out = self.work / "serving.sqlite3"
        stats = export_from_archives(self.work, Path("website"), out)
        self.assertEqual(stats["schema_version"], "sportsrank-web-db/v19")
        columns = "wab,wab_rank,prev_wab,prev_wab_rank,net_off_eff,net_def_eff"
        expected = self.db.execute(f"SELECT {columns} FROM cbb_net_rankings WHERE prev_rank IS NOT NULL ORDER BY rank").fetchall()
        self.assertTrue(all(v is not None for row in expected for v in row))
        with closing(sqlite3.connect(out)) as con:
            self.assertEqual(con.execute(f"SELECT {columns} FROM cbb_net_rankings ORDER BY rank").fetchall(), expected)
            bubble = self.db.execute("SELECT bubble_pythag FROM cbb_net_snapshots ORDER BY as_of_date DESC").fetchone()
            self.assertIsNotNone(bubble[0])
            self.assertEqual(con.execute("SELECT bubble_pythag FROM cbb_net_snapshots").fetchone(), bubble)
            self.assertEqual(con.execute("SELECT as_of_date,baseline_date FROM cbb_net_snapshots").fetchall(),
                             [(SECOND[:10], FIRST[:10])])
            self.assertEqual(con.execute("""SELECT wins,losses,q1_w,q1_l,q2_w,q2_l FROM cbb_net_rankings
                JOIN programs USING(program_id) ORDER BY slug""").fetchall(), [(0, 1, 0, 1, 0, 0), (1, 0, 0, 0, 1, 0)])
            self.assertFalse(con.execute("""SELECT name FROM sqlite_master
                WHERE name IN ('cbb_game_sources','cbb_box_scores')""").fetchall())

        # Read-only export also works before the next archive update migrates the table.
        with closing(sqlite3.connect(self.work / "cbb-archive.sqlite3")) as archive, archive:
            drop_wab_columns(archive)
        export_from_archives(self.work, Path("website"), out)
        with closing(sqlite3.connect(out)) as con:
            self.assertEqual(con.execute(f"SELECT {columns} FROM cbb_net_rankings").fetchall(),
                             [(None,) * 6] * 2)
            self.assertEqual(con.execute("SELECT bubble_pythag FROM cbb_net_snapshots").fetchone(), (None,))


class ServingTests(ArchiveCase):
    def pages(self, enabled):
        fx = _Season(self.work / str(enabled), count=120)
        fx.schedule(600)
        for visitor in range(33, 121):
            fx.game("t1", f"t{visitor}", None, None, start="2027-01-21T01:00:00+00:00", status="scheduled")
        if enabled:
            fx.con.execute("INSERT INTO cbb_net_snapshots VALUES(?,?,?,?,?,?,?,?,?,NULL)",
                           (fx.season_id, SECOND[:10], FIRST[:10], SECOND, "net-est-v1", 600, 599, 5.1, .5))
            fx.con.executemany("""INSERT INTO cbb_net_rankings(season_id,program_id,rank,prev_rank,combined_score,
                efficiency,efficiency_rank,value,value_rank,q1_w) VALUES (?,?,?,?,0,0,?,0,?,3)""",
                [(fx.season_id, pid, 121-pid, pid, pid, pid) for pid in fx.ids.values()])
            if enabled == "v13":
                drop_wab_columns(fx.con)
            elif enabled == "wab":
                fx.con.execute("UPDATE cbb_net_snapshots SET model_version='net-est-v2'")
                fx.con.execute("""UPDATE cbb_net_rankings SET wab=(program_id-60)/10.,wins=4,losses=2,
                    q2_l=1,q3_w=1,q4_l=1""")
                # Equal WAB ranks by NET, then equal NET ranks by slug.
                fx.con.execute("UPDATE cbb_net_rankings SET wab=6 WHERE program_id IN (118,119)")
                fx.con.execute("UPDATE cbb_net_rankings SET rank=2 WHERE program_id=118")
        app = fx.app()
        self.addCleanup(app.close)

        def get(path, expected=200):
            code, _, body = _wsgi_call(app, path)
            self.assertEqual(code, expected, path)
            return body.decode()

        return get

    def test_previous_serving_schema_has_no_net_links(self):
        fx = _Season(self.work / "old", count=120)
        fx.schedule()
        fx.con.execute("DROP TABLE cbb_net_rankings")
        fx.con.execute("DROP TABLE cbb_net_snapshots")
        app = fx.app()
        self.addCleanup(app.close)
        for path in ("/cbb", "/cbb/bubble", "/cbb/teams/t1/2027", "/sitemap.xml", "/cbb/net"):
            code, _, body = _wsgi_call(app, path)
            self.assertEqual(code, 404 if path == "/cbb/net" else 200)
            self.assertNotIn(b'href="/cbb/net"', body)

    def test_conditional_navigation_team_and_bubble_with_unchanged_cut_line(self):
        off, on = self.pages(False), self.pages(True)
        off("/cbb/net", 404)
        on("/cbb/net?year=2024", 404)
        for path in ("/cbb", "/sitemap.xml", "/cbb/bubble", "/cbb/teams/t1/2027"):
            self.assertNotIn("/cbb/net", off(path))
            self.assertIn("/cbb/net", on(path))
        for get, count in ((off, 0), (on, 1)):
            team = html.fromstring(get("/cbb/teams/t1/2027"))
            self.assertEqual(len(team.xpath('//*[@id="net-heading"]')), count)
            self.assertIn("CORS wins above bubble", team.text_content())
        def bubble(get):
            doc = html.fromstring(get("/cbb/bubble"))
            self.assertEqual(len(doc.xpath('//th[text()="Est. NET"]')), 2 if get is on else 0)
            return [[c.text_content() for c in row[:6]] for row in doc.xpath('(//table)[1]/tbody/tr')]
        self.assertEqual(bubble(off), bubble(on))
        page = html.fromstring(on("/cbb/net"))
        self.assertIn("599 of 600", page.text_content())
        self.assertIn("not the official NCAA NET", page.text_content())
        self.assertIn("Change since " + FIRST[:10], page.text_content())
        self.assertEqual(len(page.xpath("//tbody/tr")), 120)
        self.assertIn("↑ +119", page.xpath("//tbody/tr")[0].text_content())
        self.assertIn("↓ -119", page.xpath("//tbody/tr")[-1].text_content())
        filtered = html.fromstring(on("/cbb/net?conf=c1&year=2027"))
        self.assertEqual(filtered.xpath("//tbody/tr/td[3]/a/text()"), ["C1"] * 4)

    def test_optional_wab_and_rank_delta_on_previous_databases(self):
        self.assertEqual(format_rank_delta(2, None), "—")
        self.assertEqual(format_rank_delta(2, 2), '<span class="bump-same">0</span>')
        self.assertEqual(format_rank_delta(2, 5), '<span class="bump-up">↑ +3</span>')
        self.assertEqual(format_rank_delta(5, 2), '<span class="bump-down">↓ -3</span>')
        for mode in (False, True, "v13"):
            get = self.pages(mode)
            get("/cbb/bubble?view=net", 404)
            self.assertNotIn("?view=net", get("/cbb/bubble"))
            if mode:
                for path in ("/cbb/net", "/cbb/teams/t1/2027"):
                    self.assertIn("Δ NET", get(path))
                    self.assertNotIn("Est. WAB", get(path))

    def test_net_comparison_preserves_cors_scenarios_and_conference_leaders(self):
        get = self.pages("wab")
        old = html.fromstring(self.pages(False)("/cbb/bubble"))
        cors = html.fromstring(get("/cbb/bubble"))
        self.assertTrue(cors.xpath('//a[@href="/cbb/bubble?view=net"]'))
        self.assertEqual(cors.xpath('//*[@id="cut-line"]/th/@colspan'), ["14"])
        self.assertEqual(len(cors.xpath('//th[text()="Δ NET"]')), 2)
        self.assertEqual(len(cors.xpath('//th[text()="Est. NET"]')), 2)
        guide = '//*[@id="who-gets-bumped"]'
        self.assertTrue(old.xpath(guide + "//article"))
        self.assertEqual(html.tostring(old.xpath(guide)[0]), html.tostring(cors.xpath(guide)[0]))
        tables = '//table[@class="bubble-table"]'
        for before, after in zip(old.xpath(tables), cors.xpath(tables), strict=True):
            old_rows = [[c.text_content() for c in row] for row in before.xpath("tbody/tr")]
            skip = [i for i, h in enumerate(after.xpath("thead/tr/th")) if h.text in ("Est. NET", "Δ NET")]
            self.assertEqual(old_rows, [[c.text_content() for i, c in enumerate(row) if i not in skip]
                                        for row in after.xpath("tbody/tr")])

        doc = html.fromstring(get("/cbb/bubble?view=net"))
        self.assertEqual(doc.xpath('//meta[@name="robots"]/@content'), ["noindex"])
        self.assertTrue(doc.xpath('//a[@href="/cbb/bubble" and text()="CORS WAB"]'))
        self.assertFalse(doc.xpath(guide))
        for phrase in (FIRST[:10], SECOND[:10], "55th-strongest", "not official NCAA", "conference leaders"):
            self.assertIn(phrase, doc.text_content())
        pool, automatic = doc.xpath(tables)
        self.assertEqual(automatic.xpath("tbody/tr/th/a/text()"), cors.xpath(tables)[1].xpath("tbody/tr/th/a/text()"))
        self.assertEqual(pool.xpath("thead/tr/th/text()"), ["Team", "Status", "Est. WAB", "Δ WAB", "Vs. cut line",
                         "Est. NET", "Δ NET", "CORS rank", "D-I record", "Q1", "Q2", "Q3", "Q4"])
        self.assertEqual(pool.xpath('tbody/tr[@id="cut-line"]/th/@colspan'), ["13"])
        rows = [[c.text_content() for c in row] for row in pool.xpath("tbody/tr[td]")]
        self.assertEqual([r[0] for r in rows[:3]], ["Team 120", "Team 118", "Team 119"])
        self.assertEqual(rows[0], ["Team 120", "In", "+6.00", "—", "+4.40", "1", "↑ +119", "120",
                                   "4–2", "3–0", "0–1", "1–0", "0–1"])
        self.assertEqual([r[1] for r in rows], ["In"] * 40 + ["Last four in"] * 4 + ["First four out"] * 4
                         + ["Next four out"] * 4 + ["Out"] * 8)
        self.assertEqual(rows[44][:5], ["Team 76", "First four out", "+1.60", "—", "0.00"])
        self.assertEqual(automatic.xpath("tbody/tr[1]/td[4]/text()"), ["No"])
        self.assertEqual(automatic.xpath("tbody/tr[1]/td[last()]/text()"), ["0–1"])

    def test_rankings_team_and_changelog(self):
        get = self.pages("wab")
        for path, selector in (("/cbb/net", '//table[@class="bubble-table"]'),
                               ("/cbb/teams/t120/2027", '//section[@aria-labelledby="net-heading"]/div/table')):
            doc = html.fromstring(get(path))
            table, = doc.xpath(selector)
            headers = table.xpath("thead/tr/th/text()")
            row = [c.text_content() for c in table.xpath("tbody/tr[1]/*")]
            self.assertEqual(len(row), len(headers))
            self.assertEqual(row[headers.index("Est. WAB")], "+6.00")
            self.assertEqual(row[headers.index("Δ NET")], "↑ +119")
            self.assertTrue(doc.xpath('//a[@href="/cbb/bubble?view=net"]'))
        entry = next(a for a in html.fromstring(get("/changelog")).xpath("//main/article")
                     if a.xpath("time/@datetime") == ["2026-12-20"])
        self.assertEqual(entry.xpath("div/h2/text()"), ["Estimated NET and NCAA WAB"])
        self.assertEqual(entry.xpath(".//a/@href"), ["/cbb/net", "/cbb/bubble", "/cbb/bubble?view=net"])
