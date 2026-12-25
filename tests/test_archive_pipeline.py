"""Weekly archive and cold-replay contracts, using writable SQLite copies."""
from contextlib import closing
from datetime import datetime, timedelta
from hashlib import sha256
from itertools import count
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
import zlib

from cfb.season_snapshot import SeasonSnapshotService
from cfb.season_source import FixtureSeasonSource
from cfb.snapshot_cache import SnapshotCache
from web.archive import ARCHIVE_DDL, ARCHIVE_SCHEMA_VERSION, cancelled_game_ids, expand_start
from web.archive import load_cbb_season_inputs, repair_cbb_archive, update_cbb_archive, update_cfb_archive
from web.export_db import export_from_archives
from tests.archive_site import DATA, private_archive, skip_preview_cards


ROOT = Path(__file__).resolve().parents[1]


def connect(path):
    return closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True))


def attach_original(db, path):
    db.execute("ATTACH DATABASE ? AS original", (path.resolve().as_uri() + "?mode=ro",))


def command(module, *args):
    env = {**os.environ, "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", "PYTHONPATH": str(ROOT)}
    env.pop("SPORTSRANK_TEST_CBB_MODEL_DB", None)
    with TemporaryDirectory() as empty:
        run = subprocess.run([sys.executable, "-m", module, *map(str, args)], env=env, cwd=empty,
                             capture_output=True, text=True)
    if run.returncode:
        raise AssertionError(run.stderr)
    return json.loads(run.stdout)


class ArchiveCase(unittest.TestCase):
    def setUp(self):
        skip_preview_cards(self)
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self._updates = count(1)

    def next_update(self):
        """A later time for each archive update. The wall clock can step backwards between two of them."""
        return f"2026-12-20T00:00:{next(self._updates):02}+00:00"

    def copy(self, sport):
        source = private_archive(sport, DATA)
        return Path(shutil.copy(source, self.work / source.name))

    def batch(self, season, games):
        path = self.work / "games.json"
        path.write_text(json.dumps({"season": season, "games": games}))
        return path

    def small_archive(self, sport, year, code, cutoff):
        path = self.work / f"{sport}.sqlite3"
        with closing(sqlite3.connect(path)) as db:
            db.executescript(ARCHIVE_DDL)
            db.executemany("INSERT INTO meta VALUES (?,?)", (
                ("schema_version", ARCHIVE_SCHEMA_VERSION), ("sport_slug", sport),
                ("current_season", str(year)), ("updated_at", cutoff),
            ))
            db.execute("INSERT INTO seasons(year,label,latest_checkpoint) VALUES (?,?,?)", (year, str(year), code))
            db.execute("INSERT INTO conferences VALUES (0,'')")
            db.executemany("INSERT INTO schools VALUES (?,?,?,?)", [(1, "Home", "11", 11), (2, "Away", "12", 12)])
            db.execute("""
                INSERT INTO checkpoints(checkpoint_id,year,code,label,sort_order,cutoff_utc)
                VALUES (1,?,?,'Preseason',?,?)
            """, (year, code, -1 if sport == "cfb" else 0, cutoff))
            record = "0-0" if sport == "cfb" else "0–0"
            db.executemany("INSERT INTO rankings VALUES (1,?,?,0,?,0,0,0)", [(1, 2, record), (2, 1, record)])
            if sport == "cfb":
                db.execute("INSERT INTO replay_inputs VALUES (?,'[]',0,?,NULL)", (year, zlib.compress(b"[]")))
            db.commit()
        return path

    def assert_preserved(self, db, query, *, exact=False):
        # Compare full row values, including blobs, without exposing their contents on failure.
        missing = db.execute(f"SELECT EXISTS({query.format(src='original')} EXCEPT {query.format(src='main')})")
        self.assertEqual(missing.fetchone()[0], 0, query)
        if exact:
            extra = db.execute(f"SELECT EXISTS({query.format(src='main')} EXCEPT {query.format(src='original')})")
            self.assertEqual(extra.fetchone()[0], 0, query)

    def assert_prior_seasons(self, db, year):
        for table in ("seasons", "checkpoints", "games", "home_courts", "spread_digests", "replay_inputs"):
            self.assert_preserved(db, f"SELECT * FROM {{src}}.{table} WHERE year < {int(year)}", exact=True)
        self.assert_preserved(db, f"""
            SELECT r.* FROM {{src}}.rankings r JOIN {{src}}.checkpoints USING(checkpoint_id) WHERE year<{int(year)}
        """, exact=True)
        for table in ("editions", "picks", "provenance_blobs"):
            self.assert_preserved(db, f"SELECT * FROM {{src}}.{table}")


class ForecastCardTests(ArchiveCase):
    def test_new_weekly_forecasts_link_to_cards_and_preview_images(self):
        from io import BytesIO
        from urllib.parse import urlsplit
        from lxml import html
        from PIL import Image, ImageChops
        from spread_preview import draw_preview
        from tests.test_web_site import _wsgi_call
        from web.app import create_app

        football = self.small_archive("cfb", 2026, "PRESEASON", "2026-08-01T00:00:00Z")
        fixture = dict(home_team="Home", away_team="Away", neutral_site=False)
        update_cfb_archive(football, games_json=self.batch(2026, [dict(fixture, week=14)]),
                           updated_at=self.next_update())
        basketball = self.small_archive("cbb", 2027, "W0", "2026-11-02T11:00:00+00:00")
        update_cbb_archive(basketball, games_json=self.batch(2027, [
            dict(fixture, provider_game_id=42, neutral_site=True, start_utc="2026-11-05T02:00:00Z"),
        ]), updated_at="2026-11-03T12:00:00Z", mode="daily")
        for path in (football, basketball):
            with connect(path) as db, db:
                db.execute("INSERT OR REPLACE INTO meta VALUES ('built_at_utc','2026-11-03T12:00:00Z')")
            path.rename(self.work / f"{path.stem}-archive.sqlite3")
        public = self.work / "public.sqlite3"
        export_from_archives(self.work, ROOT / "website", public, release_id="card-test")
        app = create_app(public, ROOT / "website")
        self.addCleanup(app.close)

        def document(url):
            status, _, body = _wsgi_call(app, url)
            self.assertEqual(status, 200, url)
            return html.fromstring(body.decode())

        paths, pregame = {}, {}
        for sport, listing in (("cfb", "/cfb/2026/w14/spreads"), ("cbb", "/cbb/current")):
            with self.subTest(sport=sport):
                page = document(listing)
                links = page.xpath('//tbody//a[contains(@href,"/picks/")]/@href')
                self.assertTrue(links, listing)
                path = links[0]
                paths[sport] = path
                self.assertEqual(set(links), {path})
                self.assertEqual(set(document(f"/{sport}").xpath(
                    '//strong/a[contains(@href,"/picks/")]/@href')), {path})
                card = document(path)
                self.assertFalse(card.xpath('//td[@class="score"]'))
                pregame[sport] = (card.xpath('string(//p[@class="pick"]/strong)'),
                                  card.xpath('//meta[@name="sportsrank:bev"]/@content'),
                                  card.xpath('//span[@class="rank"]/text()'))
                self.assertEqual(card.xpath('string(//a[@id="game-link"]/@href)'), "https://sportsrank.top" + path)
                self.assertEqual(card.xpath('//span[@class="school"]/text()'), ["Away", "Home"])
                self.assertTrue(card.xpath('//button[@id="save-card"]'))
                self.assertEqual(card.xpath('string(//p[@class="pick"]/strong)').split(" · ")[0],
                                 "Home by 3.00" if sport == "cfb" else "Pick’em")
                self.assertTrue(card.xpath('//meta[@name="sportsrank:bev"]/@content'))
                preview = urlsplit(card.xpath('string(//meta[@property="og:image"]/@content)')).path
                code, headers, data = _wsgi_call(app, preview)
                self.assertEqual((code, headers["Content-Type"]), (200, "image/png"))
                with Image.open(BytesIO(data)) as image:
                    self.assertEqual((image.format, image.size), ("PNG", (120, 120)))
                    mark = card.xpath('string(//table[@class="game-line"]/tbody/tr[2]//img/@src)')
                    artwork = None
                    if mark:
                        with Image.open(ROOT / "website" / mark.lstrip("/")) as logo:
                            artwork = logo.convert("RGBA")
                    score = card.xpath('string(//meta[@name="sportsrank:bev"]/@content)')
                    grade = card.xpath('string(//meta[@name="sportsrank:bev-grade"]/@content)')
                    expected = draw_preview(artwork, score, grade)
                    self.assertIsNone(ImageChops.difference(expected, image).getbbox(alpha_only=False))

        # A later release keeps the URL and the pregame standings after the result arrives.
        update_cfb_archive(self.work / "cfb-archive.sqlite3", games_json=self.batch(2026, [
            dict(fixture, week=14, home_score=31, away_score=17),
        ]), updated_at=self.next_update())
        final = dict(fixture, provider_game_id=42, neutral_site=True, start_utc="2026-11-05T02:00:00Z",
                     home_score=71, away_score=78)
        update_cbb_archive(self.work / "cbb-archive.sqlite3", games_json=self.batch(2027, [final]),
                           updated_at="2026-11-06T12:00:00Z", mode="daily")
        after = self.work / "after.sqlite3"
        export_from_archives(self.work, ROOT / "website", after, release_id="graded-card-test")
        app = create_app(after, ROOT / "website")
        self.addCleanup(app.close)
        for sport, scores in (("cfb", ["17", "31"]), ("cbb", ["78", "71"])):
            final_card = document(paths[sport])
            self.assertEqual(final_card.xpath('//table[@class="game-line"]//span[@class="record"]/text()'),
                             ["0-0", "0-0"])
            self.assertEqual(final_card.xpath('//td[@class="score"]/text()'), scores)
            self.assertEqual((final_card.xpath('string(//p[@class="pick"]/strong)'),
                              final_card.xpath('//meta[@name="sportsrank:bev"]/@content'),
                              final_card.xpath('//span[@class="rank"]/text()')), pregame[sport])
            self.assertEqual(final_card.xpath('string(//th[@class="impact-label"])'),
                             "Live CORS impact" if sport == "cbb" else "CORS impact")
        spreads = document("/cfb/2026/w14/spreads")
        self.assertIn(paths["cfb"], spreads.xpath("//td/a/@href"))
        self.assertEqual(spreads.xpath("//thead//abbr/text()")[-2:], ["BEV", "AEV"])
        self.assertEqual([cell.text_content() for cell in spreads.xpath("//tbody/tr[1]/td")[-2:]],
                         document(paths["cfb"]).xpath('//p[@class="game-excitement"]//strong/text()'))
        self.assertEqual(document("/cfb/2026/w14/results").xpath('//td/a[@class="share-spread"]/@href'),
                         [paths["cfb"], paths["cfb"]])
        update_cbb_archive(self.work / "cbb-archive.sqlite3", games_json=self.batch(2027, [final]),
                           updated_at="2026-11-09T12:00:00Z", mode="monday")
        weekly = self.work / "weekly.sqlite3"
        export_from_archives(self.work, ROOT / "website", weekly, release_id="weekly-card-test")
        app = create_app(weekly, ROOT / "website")
        self.addCleanup(app.close)
        self.assertEqual(document(paths["cbb"]).xpath('string(//th[@class="impact-label"])'), "CORS impact")
        self.assertIn(paths["cbb"], document("/cbb/seasons/2027/weeks/0").xpath("//td/a/@href"))


class BasketballSummaryTests(ArchiveCase):
    def test_release_summarizes_the_basketball_games_it_publishes(self):
        from lxml import html
        from tests.test_web_site import _wsgi_call
        from web.app import create_app
        from web.render import build_cbb_performance_report

        football = self.small_archive("cfb", 2026, "PRESEASON", "2026-08-01T00:00:00Z")
        basketball = self.small_archive("cbb", 2027, "W0", "2026-11-02T11:00:00+00:00")
        fixture = dict(home_team="Home", away_team="Away", provider_game_id=42, neutral_site=True,
                       start_utc="2026-11-05T02:00:00Z")
        update_cbb_archive(basketball, games_json=self.batch(2027, [fixture]),
                           updated_at="2026-11-03T12:00:00Z", mode="daily")
        # The archive still holds the summary and leaders from the day it was built.
        with connect(basketball) as db, db:
            db.execute("INSERT INTO performance_seasons VALUES (2027,?,NULL)", (json.dumps({"games": 0}),))
            db.executemany("INSERT INTO excitement_leaders VALUES (?,0,'[]')", [("BEV",), ("AEV",)])
        update_cbb_archive(basketball, games_json=self.batch(2027, [dict(fixture, home_score=70, away_score=68)]),
                           updated_at="2026-11-05T12:00:00Z", mode="daily")
        for path in (football, basketball):
            with connect(path) as db, db:
                db.execute("INSERT OR REPLACE INTO meta VALUES ('built_at_utc','2026-11-05T12:00:00Z')")
            path.rename(self.work / f"{path.stem}-archive.sqlite3")
        public = self.work / "public.sqlite3"
        export_from_archives(self.work, ROOT / "website", public, release_id="summary-test")

        with connect(public) as db:
            db.row_factory = sqlite3.Row
            stored = json.loads(db.execute("""
                SELECT summary_json FROM performance_seasons JOIN sports USING(sport_id) WHERE slug='cbb' AND year=2027
            """).fetchone()[0])
            self.assertEqual(stored, build_cbb_performance_report(db, 2027)["summary"])
            self.assertEqual(stored["games"], 1)
            anchor = db.execute("SELECT excitement_anchor FROM games WHERE home_score=70").fetchone()[0]
            leaders = {r["metric"]: (r["count"], json.loads(r["games_json"])) for r in db.execute("""
                SELECT metric,count,games_json FROM excitement_leaders JOIN sports USING(sport_id) WHERE slug='cbb'
            """)}
        self.assertTrue(anchor)
        for metric in ("BEV", "AEV"):
            with self.subTest(metric=metric):
                count, (leader,) = leaders[metric]
                self.assertEqual(count, 1)
                self.assertEqual((leader["away"], leader["home"], leader["final"], leader["anchor"], leader["when"]),
                                 ("Away", "Home", "68–70", anchor, "2026-11-04"))
        self.assertEqual(leaders["AEV"][1][0]["aev_basis"], "Final score only")

        app = create_app(public, ROOT / "website")
        self.addCleanup(app.close)
        status, _, body = _wsgi_call(app, "/cbb/performance")
        self.assertEqual(status, 200)
        row, = html.fromstring(body.decode()).xpath('//tr[td/a/@href="/cbb/performance/2027"]')
        self.assertEqual(row.xpath("string(td[2])"), "1")
        status, _, body = _wsgi_call(app, "/cbb/excitement/aev")
        self.assertEqual(status, 200)
        self.assertIn("across 1 verified finals", body.decode())

    def test_active_basketball_conference_ooc_and_standings_update_past_stale_meta(self):
        from lxml import html
        from tests.test_web_site import _wsgi_call
        from web import render_conferences
        from web.app import create_app

        football = self.small_archive("cfb", 2026, "PRESEASON", "2026-08-01T00:00:00Z")
        basketball = self.small_archive("cbb", 2027, "W0", "2026-11-02T11:00:00+00:00")

        meta_2026 = {
            "cm": [
                ["sec", 1, "16–2", "W 80–70 vs #3 Away (+1.50)", 1.5, "—", None, "", ""],
                ["sec", 3, "2–16", "—", None, "L 60–80 @ #1 Home (-1.50)", -1.5, "", ""],
            ],
            "ooc": [["sec", "ACC", "5–1", "83.3%", "+7.5", "acc--sec"]],
        }
        meta_2027 = {
            "cm": [
                ["sec", 1, "0–0", "—", None, "—", None, "9.0–9.0", "15.0–15.0"],
                ["sec", 3, "0–0", "—", None, "—", None, "9.0–9.0", "15.0–15.0"],
            ],
            "ooc": [["sec", "ACC", "0–0", "—", "—", "acc--sec"]],
        }
        compress_meta = lambda payload: zlib.compress(
            json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        )

        with connect(basketball) as db, db:
            db.executemany("INSERT INTO conferences VALUES (?,?)", [(1, "SEC"), (2, "ACC")])
            db.execute("INSERT INTO schools VALUES (3,'Home2','13',13)")
            db.execute(
                "INSERT INTO seasons(year,label,is_ranked,is_final,updated_at,latest_checkpoint) "
                "VALUES (2026,'2025–26',1,1,'2026-04-07T04:00:00+00:00','FINAL')"
            )
            db.execute("UPDATE seasons SET label='2026–27' WHERE year=2027")
            db.executemany(
                "INSERT INTO checkpoints(checkpoint_id,year,code,label,sort_order,cutoff_utc) VALUES (?,?,?,?,?,?)",
                [
                    (2, 2026, "W0", "Preseason", 0, "2025-11-03T11:00:00+00:00"),
                    (3, 2026, "FINAL", "Final", 9999, "2026-04-07T04:00:00+00:00"),
                ],
            )
            for cp_id in (2, 3):
                db.executemany(
                    "INSERT INTO rankings VALUES (?,?,?,?,?,?,0,0)",
                    [
                        (cp_id, 1, 1, 500, "20–10", 1),
                        (cp_id, 3, 2, 400, "15–15", 1),
                        (cp_id, 2, 3, 300, "18–12", 2),
                    ],
                )
            db.execute("DELETE FROM rankings WHERE checkpoint_id=1")
            db.executemany(
                "INSERT INTO rankings VALUES (1,?,?,?,?,?,0,0)",
                [
                    (1, 1, 500, "0–0", 1),
                    (3, 2, 400, "0–0", 1),
                    (2, 3, 300, "0–0", 2),
                ],
            )
            db.execute(
                "INSERT INTO games(year,week,home_school_id,away_school_id,home_score,away_score,"
                "neutral_site,start_utc,home_division,away_division,conference_game,provider_game_id) "
                "VALUES (2026,1,1,2,72,64,1,'2026-02-01T02:00:00Z','d1','d1',0,'202601')"
            )
            db.executemany(
                "INSERT INTO conference_year_meta(year,data_zlib) VALUES (?,?)",
                [(2026, compress_meta(meta_2026)), (2027, compress_meta(meta_2027))],
            )

        for path in (football, basketball):
            with connect(path) as db, db:
                db.execute("INSERT OR REPLACE INTO meta VALUES ('built_at_utc','2026-11-05T12:00:00Z')")

        pre_dir = self.work / "pre_export"
        pre_dir.mkdir()
        shutil.copyfile(football, pre_dir / "cfb-archive.sqlite3")
        shutil.copyfile(basketball, pre_dir / "cbb-archive.sqlite3")
        pre_public = self.work / "pre_public.sqlite3"
        export_from_archives(pre_dir, ROOT / "website", pre_public, release_id="pre-conf-meta-test")
        with connect(pre_public) as db:
            self.assertGreater(db.execute("SELECT COUNT(*) FROM conference_meta WHERE year=2026").fetchone()[0], 0)
            self.assertGreater(db.execute("SELECT COUNT(*) FROM conference_ooc_meta WHERE year=2026").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM conference_meta WHERE year=2027").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM conference_ooc_meta WHERE year=2027").fetchone()[0], 0)

        batch = self.batch(2027, [
            dict(home_team="Home", away_team="Away", home_score=80, away_score=70,
                 neutral_site=True, start_utc="2026-11-04T02:00:00Z", conference_game=False, provider_game_id=101),
            dict(home_team="Home", away_team="Home2", home_score=75, away_score=65,
                 neutral_site=False, start_utc="2026-11-04T23:00:00Z", conference_game=True, provider_game_id=102),
            dict(home_team="Home2", away_team="Away", away_division="non-d1", home_score=90, away_score=60,
                 neutral_site=False, start_utc="2026-11-05T01:00:00Z", conference_game=False, provider_game_id=103),
            dict(home_team="Home2", away_team="Away",
                 neutral_site=True, start_utc="2026-11-12T02:00:00Z", conference_game=False, provider_game_id=104),
            dict(home_team="Home", away_team="TBD", away_division="non-d1",
                 neutral_site=True, start_utc="2026-11-12T03:00:00Z", conference_game=False, provider_game_id=105),
        ])
        update_cbb_archive(basketball, games_json=batch, updated_at="2026-11-05T12:00:00Z", mode="daily")

        with connect(basketball) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM conference_year_meta WHERE year=2027").fetchone())
            row_2026 = db.execute("SELECT data_zlib FROM conference_year_meta WHERE year=2026").fetchone()
            self.assertIsNotNone(row_2026)
            self.assertEqual(json.loads(zlib.decompress(row_2026[0]).decode("utf-8")), meta_2026)

        post_dir = self.work / "post_export"
        post_dir.mkdir()
        shutil.copyfile(football, post_dir / "cfb-archive.sqlite3")
        shutil.copyfile(basketball, post_dir / "cbb-archive.sqlite3")
        public = self.work / "public.sqlite3"
        export_from_archives(post_dir, ROOT / "website", public, release_id="post-conf-meta-test")

        # Seed stale 2027 rows in the serving DB to verify renderer defense-in-depth.
        with connect(public) as db, db:
            cbb_sport_id = db.execute("SELECT sport_id FROM sports WHERE slug='cbb'").fetchone()[0]
            prog_ids = dict(db.execute(
                "SELECT canonical_name, program_id FROM programs WHERE sport_id=?", (cbb_sport_id,)
            ))
            db.executemany(
                "INSERT INTO conference_meta(sport_id,year,conf_slug,program_id,conf_record,"
                "best_win_html,best_win_delta,worst_loss_html,worst_loss_delta,proj_conf,proj_overall) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                [
                    (cbb_sport_id, 2027, "sec", prog_ids["Home"], "0–0", "—", None, "—", None, "9.0–9.0", "15.0–15.0"),
                    (cbb_sport_id, 2027, "sec", prog_ids["Home2"], "0–0", "—", None, "—", None, "9.0–9.0", "15.0–15.0"),
                ],
            )
            db.execute(
                "INSERT INTO conference_ooc_meta(sport_id,year,conf_slug,opponent_conf,"
                "record_text,win_pct,avg_margin,matchup_slug) VALUES (?,?,?,?,?,?,?,?)",
                (cbb_sport_id, 2027, "sec", "ACC", "0–0", "—", "—", "acc--sec"),
            )

        app = create_app(public, ROOT / "website")
        self.addCleanup(app.close)

        status, _, body = _wsgi_call(app, "/cbb/conferences/sec/2027")
        self.assertEqual(status, 200)
        doc_2027 = html.fromstring(body.decode())

        ooc_tbl = doc_2027.xpath('//table[@aria-label="Out-of-conference record"]')[0]
        ooc_rows = {
            tr.xpath("string(./th)").strip(): tr.xpath("string(./td[1])").strip()
            for tr in ooc_tbl.xpath("./tbody/tr")
        }
        self.assertEqual(ooc_rows, {"ACC": "1–0", "Non-D-I": "1–0"})
        tfoot_ooc = ooc_tbl.xpath("string(./tfoot/tr[1]/td[1])").strip()
        self.assertEqual(tfoot_ooc, "2–0")
        combined_ooc = doc_2027.xpath('string(//dl[contains(@class,"conference-summary")]//div[dt="Combined OOC"]/dd)').strip()
        self.assertTrue(combined_ooc.startswith("2–0"), combined_ooc)

        for matchup_route in ("/cbb/conferences/matchups/2027/acc--sec", "/cbb/conferences/matchups/2027/non-d-i--sec"):
            m_status, _, m_body = _wsgi_call(app, matchup_route)
            self.assertEqual(m_status, 200, matchup_route)
            self.assertNotIn("TBD", m_body.decode(), matchup_route)
            # Without a cached season the page loads only the matchup log; it must not differ.
            cached = render_conferences._THREAD_CACHE.season_ctx
            self.assertIn((app._db(), "cbb", 2027), cached)
            cached.clear()
            self.assertEqual(_wsgi_call(app, matchup_route)[2], m_body, matchup_route)
            self.assertFalse(cached)
            render_conferences._load_season_conference_context(app._db(), "cbb", 2027)

        st_tbl_2027 = doc_2027.xpath('//table[@aria-label="Conference standings"]')[0]
        st_rows_2027 = {
            tr.xpath("string(./th)").strip(): [cell.text_content().strip() for cell in tr.xpath("./td|./th")]
            for tr in st_tbl_2027.xpath("./tbody/tr")
        }
        self.assertEqual(st_rows_2027["Home"][3], "1–0")
        self.assertNotEqual(st_rows_2027["Home"][6], "—")
        self.assertNotEqual(st_rows_2027["Home"][8], "9.0–9.0")
        self.assertNotEqual(st_rows_2027["Home"][9], "15.0–15.0")
        self.assertEqual(st_rows_2027["Home2"][3], "0–1")
        self.assertNotEqual(st_rows_2027["Home2"][7], "—")
        self.assertNotEqual(st_rows_2027["Home2"][8], "9.0–9.0")
        self.assertNotEqual(st_rows_2027["Home2"][9], "15.0–15.0")

        status_2026, _, body_2026 = _wsgi_call(app, "/cbb/conferences/sec/2026")
        self.assertEqual(status_2026, 200)
        doc_2026 = html.fromstring(body_2026.decode())
        st_rows_2026 = {
            tr.xpath("string(./th)").strip(): [cell.text_content().strip() for cell in tr.xpath("./td|./th")]
            for tr in doc_2026.xpath('//table[@aria-label="Conference standings"]/tbody/tr')
        }
        self.assertEqual(st_rows_2026["Home"][3], "16–2")
        ooc_rows_2026 = {
            tr.xpath("string(./th)").strip(): tr.xpath("string(./td[1])").strip()
            for tr in doc_2026.xpath('//table[@aria-label="Out-of-conference record"]/tbody/tr')
        }
        self.assertEqual(ooc_rows_2026["ACC"], "5–1")


class FootballArchiveTests(ArchiveCase):
    def test_snapshot_partial_week_then_completed_batch_and_public_export(self):
        path = self.copy("cfb")
        with connect(path) as db:
            year, checkpoint = db.execute("SELECT year,latest_checkpoint FROM seasons WHERE NOT is_final AND is_ranked").fetchone()
            week = int(checkpoint[1:]) + 1
            roster = dict(db.execute("""
                SELECT canonical_name,f.name FROM rankings JOIN schools USING(school_id)
                JOIN conferences f USING(conf_id) JOIN checkpoints USING(checkpoint_id)
                WHERE code='PRESEASON' AND year=? ORDER BY canonical_name
            """, (year,)))
            pairs = set(db.execute("""
                SELECT h.canonical_name,a.canonical_name FROM games g JOIN schools h ON g.home_school_id=h.school_id
                JOIN schools a ON g.away_school_id=a.school_id WHERE year=? AND week IN (?,?)
            """, (year, week, week + 1)))
            home = next(iter(roster))
            away, other = [n for n in roster if n != home and (home, n) not in pairs][:2]
            ratings = dict(db.execute("""
                SELECT canonical_name,rating FROM rankings JOIN schools USING(school_id)
                JOIN checkpoints USING(checkpoint_id) WHERE year=? AND code=?
            """, (year, checkpoint)))
        # A massive final in the same week must not affect the new neutral fixture's pre-week line.
        partial = [{"week": week, "home_team": home, "away_team": opponent, "neutral_site": True,
                    "home_classification": "fbs", "away_classification": "fbs", **result}
                   for opponent, result in [(away, {"home_points": 63, "away_points": 3}), (other, {})]]
        fixtures = self.work / "fixtures"
        fixture_dir = fixtures / str(year) / "fbs"
        fixture_dir.mkdir(parents=True)
        (fixture_dir / "teams.json").write_text(json.dumps([dict(school=n, conference=c) for n, c in roster.items()]))
        (fixture_dir / "games.json").write_text(json.dumps(partial))
        cache = SnapshotCache(self.work / "snapshots")
        SeasonSnapshotService(FixtureSeasonSource(fixtures), cache).get(year, "FBS")
        snapshot = cache.path_for(year, "FBS")
        original_snapshot = snapshot.read_bytes()
        stamp = f"{year + 1}-02-01T00:00:00Z"
        stats = command("web.archive", "update-cfb", "--db", path, "--snapshot-dir", cache.root, "--updated-at", stamp)
        self.assertEqual(stats["latest_checkpoint"], checkpoint)
        self.assertEqual(snapshot.read_bytes(), original_snapshot)
        with connect(path) as db:
            line = db.execute("""
                SELECT home_handicap FROM games JOIN schools h ON home_school_id=h.school_id
                JOIN schools a ON away_school_id=a.school_id
                WHERE year=? AND week=? AND h.canonical_name=? AND a.canonical_name=?
            """, (year, week, home, other)).fetchone()[0]
            self.assertAlmostEqual(line, ratings[other] - ratings[home], delta=1)
            pending = db.execute("""
                SELECT h.canonical_name,a.canonical_name FROM games JOIN schools h ON home_school_id=h.school_id
                JOIN schools a ON away_school_id=a.school_id WHERE year=? AND week=? AND home_score IS NULL
            """, (year, week)).fetchall()
        games = [dict(week=week, home_team=h, away_team=a, home_score=42, away_score=17) for h, a in pending]
        games.append(dict(week=week + 1, home_team=home, away_team=other, neutral_site=True, provider_game_id="weekly-test"))
        batch = self.batch(year, games)
        args = ("update-cfb", "--db", path, "--games-json", batch, "--updated-at", stamp)
        closed = command("web.archive", *args)
        self.assertEqual(closed["latest_checkpoint"], f"W{week}")
        self.assertEqual(command("web.archive", *args), closed)
        with connect(path) as db:
            attach_original(db, DATA / path.name)
            self.assert_prior_seasons(db, year)
            self.assert_preserved(db, "SELECT game_id,home_handicap FROM {src}.games WHERE home_handicap IS NOT NULL")
            self.assert_preserved(db, "SELECT * FROM {src}.spread_digests")
            self.assertEqual(db.execute("PRAGMA quick_check").fetchone()[0], "ok")
            impact = db.execute("""
                SELECT home_cors_delta,away_cors_delta FROM games JOIN schools h ON home_school_id=h.school_id
                JOIN schools a ON away_school_id=a.school_id WHERE year=? AND week=? AND h.canonical_name=? AND a.canonical_name=?
            """, (year, week, home, away)).fetchone()
            self.assertGreater(impact[0], 0)
            self.assertLess(impact[1], 0)
            ranked = dict(db.execute("""
                SELECT canonical_name,rating FROM rankings JOIN checkpoints USING(checkpoint_id)
                JOIN schools USING(school_id) WHERE year=? AND code=?
            """, (year, closed["latest_checkpoint"])))
            self.assertEqual(len(ranked), len(roster))
            self.assertNotEqual(ratings[home], ranked[home])
            upcoming = db.execute("SELECT home_handicap FROM games WHERE provider_game_id='weekly-test'").fetchone()[0]
            self.assertAlmostEqual(upcoming, ranked[other] - ranked[home], delta=1)
            self.assertEqual(db.execute("SELECT value FROM meta WHERE key='games'").fetchone()[0], str(closed["games"]))
        # The exporter reads the second sport through a read-only connection.
        (self.work / "cbb-archive.sqlite3").symlink_to(private_archive("cbb", DATA))
        public = self.work / "public.sqlite3"
        released = export_from_archives(self.work, ROOT / "website", public, release_id="weekly-test")
        self.assertEqual(released["cfb_games"], closed["games"] + closed_early_games(path))
        with connect(public) as db:
            attach_original(db, path)
            self.assertEqual(db.execute("""
                SELECT count(*) FROM blobs JOIN original.provenance_blobs USING(path) WHERE is_public=0
            """).fetchone()[0], 0)
            self.assertEqual(db.execute("""
                SELECT latest_checkpoint FROM seasons JOIN sports USING(sport_id) WHERE year=? AND slug='cfb'
            """, (year,)).fetchone()[0], closed["latest_checkpoint"])

    def test_next_slate_uses_the_actual_schedule_across_empty_weeks(self):
        path = self.small_archive("cfb", 2026, "PRESEASON", "2026-08-01T00:00:00Z")
        opening = dict(week=1, home_team="Home", away_team="Away", neutral_site=False)
        update_cfb_archive(path, games_json=self.batch(2026, [opening]), updated_at=self.next_update())
        with connect(path) as db:
            self.assertEqual(db.execute("SELECT home_handicap FROM games").fetchone()[0], -300)
            bev, aev = db.execute("SELECT bev,aev FROM games").fetchone()
            self.assertIsInstance(bev, int)
            self.assertIsNone(aev)
        following = dict(week=3, home_team="Away", away_team="Home", neutral_site=True)
        stats = update_cfb_archive(path, games_json=self.batch(2026, [{**opening, "home_score": 31, "away_score": 7}, following]),
                                   updated_at=self.next_update())
        with connect(path) as db:
            self.assertEqual(stats["latest_checkpoint"], "W1")
            self.assertEqual(db.execute("SELECT code FROM checkpoints ORDER BY sort_order").fetchall(), [("PRESEASON",), ("W1",)])
            self.assertGreater(db.execute("SELECT home_handicap FROM games WHERE week=3").fetchone()[0], 0)
            final = db.execute("SELECT bev,aev,aev_tier,aev_estimated,aev_evidence FROM games WHERE week=1").fetchone()
            self.assertEqual((final[0], *final[2:]), (bev, "final", 1, "s"))
            self.assertGreater(final[1], 0)
            self.assertIsNone(db.execute("SELECT aev FROM games WHERE week=3").fetchone()[0])
            count, leaders = db.execute("SELECT count,games_json FROM excitement_leaders WHERE metric='AEV'").fetchone()
            self.assertEqual(count, 1)
            leader, = json.loads(leaders)
            self.assertEqual((leader["final"], leader["aev_basis"]), ("7–31", "Final score only"))

    def test_football_swap_requires_the_same_provider_id_week_and_schools(self):
        year = 2026
        path = self.small_archive("cfb", year, "PRESEASON", "2026-08-01T00:00:00Z")
        fixture = dict(week=3, home_team="Home", away_team="Away", neutral_site=True, provider_game_id="700")
        stamp = "2026-09-20T15:00:00Z"
        update_cfb_archive(path, games_json=self.batch(year, [fixture]), updated_at=stamp)
        original = path.read_bytes()
        swapped = dict(fixture, home_team="Away", away_team="Home", home_score=27, away_score=14)
        for changed, message in (
            (dict(week=4), "Game identity changed"),
            (dict(away_team="Other"), "Game identity changed"),
            (dict(provider_game_id="701"), "requires a matching provider ID"),
        ):
            with self.subTest(changed=changed), self.assertRaisesRegex(ValueError, message):
                update_cfb_archive(path, games_json=self.batch(year, [swapped | changed]), updated_at=stamp)
            self.assertEqual(path.read_bytes(), original)

        stats = update_cfb_archive(path, games_json=self.batch(year, [swapped]), updated_at=stamp)
        self.assertEqual(stats["latest_checkpoint"], "W3")
        with connect(path) as db:
            self.assertEqual(db.execute("SELECT home_school_id,away_school_id,home_score,away_score,neutral_site "
                                        "FROM games").fetchall(), [(1, 2, 14, 27, 1)])
        # A repeat in provider orientation must agree with the already archived final.
        update_cfb_archive(path, games_json=self.batch(year, [swapped]), updated_at=stamp)
        with self.assertRaisesRegex(ValueError, "Conflicting final"):
            update_cfb_archive(path, games_json=self.batch(year, [dict(swapped, away_score=15)]), updated_at=stamp)

    def test_failed_batch_rolls_back_new_opponent_and_rejects_other_season(self):
        path = self.copy("cfb")
        original = sha256(path.read_bytes()).digest()
        with connect(path) as db:
            year = int(dict(db.execute("SELECT * FROM meta"))["current_season"])
            home, away, week, hs, aws = db.execute("""
                SELECT h.canonical_name,a.canonical_name,week,home_score,away_score FROM games g
                JOIN schools h ON h.school_id=g.home_school_id JOIN schools a ON a.school_id=g.away_school_id
                WHERE year=? AND home_division='fbs' AND away_division='fbs' AND home_score IS NOT NULL LIMIT 1
            """, (year,)).fetchone()
        batch = self.batch(year, [
            dict(week=18, home_team=home, away_team="New Test Opponent", away_division="fcs", neutral_site=False),
            dict(week=week, home_team=home, away_team=away, home_score=hs+1, away_score=aws),
        ])
        with self.assertRaisesRegex(ValueError, "Conflicting final"):
            update_cfb_archive(path, games_json=batch)
        with self.assertRaisesRegex(ValueError, "active season"):
            update_cfb_archive(path, games_json=self.batch(year-1, []))
        self.assertEqual(sha256(path.read_bytes()).digest(), original)


def closed_early_games(path):
    with connect(path) as db:
        return db.execute("SELECT count(*) FROM early_excitement_games").fetchone()[0]


class BasketballArchiveTests(ArchiveCase):
    @classmethod
    def setUpClass(cls):
        workspace = TemporaryDirectory()
        cls.addClassCleanup(workspace.cleanup)
        cls.base = Path(shutil.copy(private_archive("cbb", DATA), Path(workspace.name) / "base.sqlite3"))
        with connect(cls.base) as db:
            missing = db.execute("SELECT count(*) FROM games WHERE start_utc=''").fetchone()[0]
        if missing:
            source = os.environ.get("SPORTSRANK_TEST_CBB_MODEL_DB")
            if not source:
                raise unittest.SkipTest("Original v3 needs SPORTSRANK_TEST_CBB_MODEL_DB for full basketball integration")
            fixed = command("web.archive", "repair-cbb", "--db", cls.base, "--model-db", source)
            if fixed["repaired_games"] != missing or fixed["bytes"] >= 48_000_000:
                raise AssertionError(fixed)
            before = sha256(cls.base.read_bytes()).digest()
            again = repair_cbb_archive(cls.base, model_db=Path(source))
            if again["repaired_games"] or before != sha256(cls.base.read_bytes()).digest():
                raise AssertionError("A second factual repair changed the archive")

    def test_all_seasons_cli_rebuilds_published_rankings_and_game_impacts_exactly(self):
        path = Path(shutil.copy(self.base, self.work / "parity.sqlite3"))
        inputs = load_cbb_season_inputs(path)
        years = [item.season.year for item in inputs]
        self.assertEqual(years, list(range(1949, years[-1] + 1)))
        self.assertGreaterEqual(len(years), 79)
        del inputs
        with connect(path) as db:
            attach_original(db, DATA / "cbb-archive.sqlite3")
            self.assert_preserved(db, "SELECT game_id,home_score,away_score,home_handicap FROM {src}.games")
            self.assert_preserved(db, "SELECT * FROM {src}.rankings")
            # A no-op CLI that just counted the original rows would fail this test.
            db.execute("UPDATE rankings SET rating=999999 WHERE checkpoint_id=(SELECT min(checkpoint_id) FROM rankings)")
            db.execute("UPDATE games SET away_cors_delta=NULL WHERE game_id=(SELECT min(game_id) FROM games WHERE away_cors_delta IS NOT NULL)")
            db.commit()
        result = command("cbb.cors_v1", "--archive", path)
        with connect(path) as db:
            attach_original(db, DATA / "cbb-archive.sqlite3")
            self.assertEqual(result["updated_rankings"], db.execute("SELECT count(*) FROM original.rankings").fetchone()[0])
            self.assertEqual(result["seasons"], len(years))
            self.assertEqual(result["updated_deltas"], db.execute("SELECT count(home_cors_delta) FROM original.games").fetchone()[0])
            for table in ("rankings", "checkpoints", "editions", "provenance_blobs"):
                self.assert_preserved(db, f"SELECT * FROM {{src}}.{table}")
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone(),
                                 db.execute(f"SELECT count(*) FROM original.{table}").fetchone())
            self.assert_preserved(db, "SELECT game_id,home_cors_delta,away_cors_delta,home_handicap FROM {src}.games")

    def test_new_finals_and_schedule_advance_only_the_active_basketball_edition(self):
        path = Path(shutil.copy(self.base, self.work / "weekly.sqlite3"))
        with connect(path) as db:
            year, week, cutoff = db.execute("""
                SELECT c.year,c.sort_order,c.cutoff_utc FROM checkpoints c JOIN seasons s USING(year)
                WHERE NOT s.is_final AND c.code LIKE 'W%' ORDER BY c.sort_order DESC LIMIT 1
            """).fetchone()
            monday = datetime.fromisoformat(cutoff)
            as_of = monday + timedelta(days=7, hours=2)
            # The final below must update both teams' ratings in the next edition.
            cancelled = cancelled_game_ids(db)
            candidates = db.execute("""
                SELECT g.game_id,provider_game_id,h.canonical_name,a.canonical_name,home_handicap FROM games g
                JOIN schools h ON g.home_school_id=h.school_id JOIN schools a ON g.away_school_id=a.school_id
                WHERE year=? AND week=? AND home_score IS NULL AND home_handicap IS NOT NULL AND start_utc<?
                  AND home_division='d1' AND away_division='d1'
                ORDER BY start_utc,g.game_id
            """, (year, week, (as_of - timedelta(days=1)).isoformat()[:16])).fetchall()
            pending = next((row[1:] for row in candidates if row[0] not in cancelled), None)
            if pending is None:
                # Late-season or fully reported slates may have no suitable outstanding fixture.
                (hid, home), (aid, away) = db.execute("""
                    SELECT school_id,canonical_name FROM schools JOIN rankings USING(school_id)
                    JOIN checkpoints USING(checkpoint_id) WHERE year=? AND code='W0' ORDER BY school_id LIMIT 2
                """, (year,)).fetchall()
                pid, handicap = "99980000", 125
                db.execute("""INSERT INTO games(year,week,home_school_id,away_school_id,home_handicap,start_utc,
                              provider_game_id,home_division,away_division) VALUES (?,?,?,?,?,?,?,'d1','d1')""",
                           (year, week, hid, aid, handicap, (monday + timedelta(days=1)).isoformat()[:16], pid))
                db.commit()
            else:
                pid, home, away, handicap = pending
        batch = self.batch(year, [
            dict(provider_game_id=pid, home_team=home, away_team=away, home_score=119, away_score=45),
            dict(provider_game_id=99980001, home_team="Test Non-D1", away_team=home, home_division="non-d1",
                 home_score=51, away_score=80, start_utc=(monday + timedelta(days=3)).isoformat(), neutral_site=False),
            dict(provider_game_id=99980002, home_team=home, away_team=away,
                 start_utc=(as_of + timedelta(days=2)).isoformat(), neutral_site=True),
        ])
        result = command("web.archive", "update-cbb", "--db", path, "--games-json", batch, "--updated-at", as_of.isoformat())
        self.assertEqual(result["latest_checkpoint"], f"W{week + 1}")
        with connect(path) as db:
            attach_original(db, self.base)
            self.assert_prior_seasons(db, year)
            self.assertEqual(db.execute("SELECT count(*) FROM games").fetchone()[0], result["games"])
            original_count = db.execute("SELECT count(*) FROM original.games").fetchone()[0]
            self.assertEqual(original_count + 2 + int(pending is None), result["games"])
            hd, ad, line = db.execute("""
                SELECT home_cors_delta,away_cors_delta,home_handicap FROM games WHERE provider_game_id=?
            """, (pid,)).fetchone()
            self.assertGreater(hd, 0)
            self.assertLess(ad, 0)
            self.assertEqual(handicap, line)
            self.assert_preserved(db, """
                SELECT game_id,home_handicap FROM {src}.games WHERE home_score IS NOT NULL OR pick_path!=''
            """)
            self.assertEqual(db.execute("SELECT home_division,home_score,away_score FROM games WHERE provider_game_id='99980001'").fetchone(),
                             ("non-d1", 51, 80))
            ranked = dict(db.execute("""
                SELECT canonical_name,rating FROM rankings JOIN checkpoints USING(checkpoint_id)
                JOIN schools USING(school_id) WHERE year=? AND code=?
            """, (year, result["latest_checkpoint"])))
            self.assertNotIn("Test Non-D1", ranked)
            new_week, projected = db.execute("SELECT week,home_handicap FROM games WHERE provider_game_id='99980002'").fetchone()
            self.assertEqual(new_week, week + 1)
            self.assertAlmostEqual(projected, ranked[away] - ranked[home], delta=1)
            # Previously displayed remaining-schedule estimates survive promotion to the actual weekly slate.
            self.assertEqual(db.execute("""
                SELECT count(*) FROM original.games o JOIN games n USING(game_id)
                WHERE o.home_handicap IS NOT NULL AND o.home_handicap!=n.home_handicap AND NOT EXISTS
                (SELECT 1 FROM retained_projections p WHERE p.game_id=o.game_id AND p.home_handicap=o.home_handicap)
            """).fetchone()[0], 0)
            self.assertEqual(db.execute("PRAGMA quick_check").fetchone()[0], "ok")


class BasketballBoundaryTests(ArchiveCase):
    def test_missing_venue_inputs_fail_closed_and_repair_rolls_back_a_partial_match(self):
        path = self.copy("cbb")
        model = self.work / "normalized.sqlite3"
        with connect(path) as db:
            # Two known D-I fixtures provide exact independent dates, IDs and scores
            # even after the repository has integrated the one-time factual repair.
            games = db.execute("""
                SELECT g.game_id,year,provider_game_id,h.canonical_name,a.canonical_name,
                       start_utc,date_only,neutral_site,home_score,away_score
                FROM games g JOIN schools h ON h.school_id=g.home_school_id JOIN schools a ON a.school_id=g.away_school_id
                WHERE start_utc!='' AND home_score IS NOT NULL ORDER BY g.game_id LIMIT 2
            """).fetchall()
            gid, year, pid, home, away, start, precision, neutral, hs, aws = games[0]
            from cbb.source import EASTERN
            day = datetime.fromisoformat(expand_start(start)).astimezone(EASTERN).date().isoformat()
            db.executemany("UPDATE games SET start_utc='',game_date=? WHERE game_id=?", [(day, row[0]) for row in games])
            db.commit()
        original = sha256(path.read_bytes()).digest()
        with closing(sqlite3.connect(model)) as source:
            source.execute("CREATE TABLE games(id INTEGER PRIMARY KEY,season,start_utc,status,raw_json)")
            fact = dict(id=int(pid), season=year, homeTeam=home, awayTeam=away, startTimeTbd=bool(precision),
                        neutralSite=bool(neutral), homePoints=hs, awayPoints=aws)
            source.execute("INSERT INTO games VALUES (?,?,?,?,?)", (int(pid), year, expand_start(start), "final", json.dumps(fact)))
            source.commit()
        with self.assertRaisesRegex(ValueError, "repair-cbb"):
            load_cbb_season_inputs(path)
        with self.assertRaisesRegex(ValueError, "Missing CBBD source fixture"):
            repair_cbb_archive(path, model_db=model)
        self.assertEqual(sha256(path.read_bytes()).digest(), original)

    def test_tier_result_moves_di_rating_at_first_eligible_monday_without_a_di_win(self):
        path = self.small_archive("cbb", 2027, "W0", "2026-11-02T11:00:00+00:00")
        with connect(path) as db:
            db.execute("""
                INSERT INTO games(year,week,home_school_id,away_school_id,start_utc,provider_game_id,neutral_site)
                VALUES (2027,0,1,2,'2026-11-04T17:00','1',1)
            """)
            db.commit()

        # On an unknown-tipoff Sunday the possible end of day plus six hours
        # reaches Monday's cutoff exactly, so this final first counts a week later.
        batch = self.batch(2027, [dict(provider_game_id=2, home_team="Home", away_team="NAIA visitor",
                                      start_utc="2026-11-08T00:00:00Z", date_only=True,
                                      neutral_site=True, home_score=110, away_score=45)])
        first = update_cbb_archive(path, games_json=batch, updated_at="2026-11-09T12:00:00Z")
        self.assertEqual(first["latest_checkpoint"], "W1")
        second = update_cbb_archive(path, games_json=batch, updated_at="2026-11-16T12:00:00Z")
        self.assertEqual(second["latest_checkpoint"], "W2")
        with connect(path) as db:
            rows = db.execute("""
                SELECT code,rating,record_text FROM rankings JOIN checkpoints USING(checkpoint_id)
                WHERE school_id=1 ORDER BY sort_order
            """).fetchall()
            self.assertEqual(rows[:2], [("W0", 0, "0–0"), ("W1", 0, "0–0")])
            self.assertGreater(rows[2][1], 0)
            self.assertEqual(rows[2][2], "0–0")
            self.assertEqual(second["games"], 2)
        stale = self.batch(2027, [dict(provider_game_id=2, home_team="Home", away_team="NAIA visitor", date_only=False)])
        with self.assertRaisesRegex(ValueError, "Timing changed"):
            update_cbb_archive(path, games_json=stale, updated_at="2026-11-16T12:00:00Z")
