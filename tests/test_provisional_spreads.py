"""Provisional football spreads for later weeks stay outside every issued-forecast path."""
from datetime import date
import json
import shutil
import sqlite3
from types import SimpleNamespace
import zlib

from lxml import html

from scripts import hosted_update as hosted
from scripts.hosted_performance import refresh_performance
from tests.test_archive_pipeline import ROOT, connect
from tests.test_hosted_updates import HostedCase, when
from tests.test_web_site import _wsgi_call
from web.app import create_app
from web.archive import PROVISIONAL_SPREADS_DDL, provisional_spreads, update_cfb_archive
from web.export_db import export_from_archives

SCORES = {"1": (31, 7), "2": (10, 24)}


def lines(path):
    """Issued and provisional lines by provider game ID, in hundredths."""
    with connect(path) as db:
        issued = dict(db.execute("SELECT provider_game_id,home_handicap FROM games"))
        provisional = dict(db.execute(
            "SELECT provider_game_id,p.home_handicap FROM provisional_spreads p JOIN games USING(game_id)"))
    return issued, provisional


class ProvisionalSpreadCase(HostedCase):
    def setUp(self):
        super().setUp()
        self.path = self.archive("cfb", "2026-08-01T00:00:00Z")

    def fixtures(self, *finals, extra=()):
        rows = [dict(week=1, home_team="Home", away_team="Away", neutral_site=False, provider_game_id="1"),
                dict(week=2, home_team="Away", away_team="Home", neutral_site=True, provider_game_id="2"),
                dict(week=5, home_team="Home", away_team="Away", neutral_site=False, provider_game_id="5"),
                *extra]
        for row in rows:
            if row["provider_game_id"] in finals:
                row["home_score"], row["away_score"] = SCORES[row["provider_game_id"]]
        return self.batch(2026, rows)

    def update(self, *finals, path=None, **options):
        return update_cfb_archive(path or self.path, games_json=self.fixtures(*finals, **options),
                                  updated_at=self.next_update())


class ArchiveLines(ProvisionalSpreadCase):
    def test_later_weeks_follow_ratings_and_the_open_week_issues_once(self):
        with connect(self.path) as db:
            # Archives written before provisional lines gain the table on their next update.
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='provisional_spreads'").fetchone())
        self.update()
        issued, provisional = lines(self.path)
        self.assertEqual(issued, {"1": -300, "2": None, "5": None})
        self.assertEqual(provisional, {"2": 0, "5": -300})

        self.update("1")
        after_week1, refreshed = lines(self.path)
        self.assertEqual(after_week1["1"], -300)
        # Week 2 is issued from the Week 1 ratings, not copied from its earlier provisional line.
        self.assertGreater(after_week1["2"], 0)
        self.assertEqual(refreshed.keys(), {"5"})
        self.assertLess(refreshed["5"], -300)

        # An idle repeat changes neither kind of line.
        self.update("1")
        self.assertEqual(lines(self.path), (after_week1, refreshed))

        # A stale or corrupted provisional line cannot become the issued forecast.
        clean = self.work / "clean.sqlite3"
        shutil.copy(self.path, clean)
        with connect(self.path) as db, db:
            db.execute("UPDATE provisional_spreads SET home_handicap=9999")
        self.update("1", "2")
        self.update("1", "2", path=clean)
        issued, provisional = lines(self.path)
        self.assertEqual(issued, lines(clean)[0])
        self.assertEqual({k: issued[k] for k in ("1", "2")}, {k: after_week1[k] for k in ("1", "2")})
        self.assertNotIn(issued["5"], (None, 9999, refreshed["5"]))
        self.assertEqual(provisional, {})

        # An archive that never held a provisional line issues the same Week 5 line.
        fresh = self.small_archive("cfb", 2026, "PRESEASON", "2026-08-01T00:00:00Z")
        self.update("1", "2", path=fresh)
        self.assertEqual(lines(fresh)[0]["5"], issued["5"])

    def test_unpriceable_or_played_fixtures_have_no_provisional_line(self):
        visitor = dict(week=4, home_team="Home", away_team="Visitor", away_division="fcs",
                       neutral_site=False, provider_game_id="4")
        self.update(extra=[visitor])
        self.assertEqual(lines(self.path)[1], {"2": 0, "5": -300})
        # A later fixture played while Week 1 is still open loses its line without an issued one.
        self.update("2", extra=[visitor])
        issued, provisional = lines(self.path)
        self.assertEqual((issued["2"], issued["4"], issued["5"]), (None, None, None))
        self.assertEqual(provisional, {"5": provisional["5"]})
        with connect(self.path) as db, db:
            self.assertEqual(set(provisional_spreads(db)), {db.execute(
                "SELECT game_id FROM games WHERE provider_game_id='5'").fetchone()[0]})
            # Completed seasons never publish provisional lines.
            db.execute("UPDATE seasons SET is_final=1")
            self.assertEqual(provisional_spreads(db), {})


class IssuedForecastReaders(ProvisionalSpreadCase):
    def test_performance_contest_and_catchup_ignore_provisional_lines(self):
        self.update("1")
        bare = self.work / "bare.sqlite3"
        shutil.copy(self.path, bare)
        with connect(bare) as db, db:
            db.execute("DROP TABLE provisional_spreads")
        with connect(self.path) as db:
            self.assertEqual(len(provisional_spreads(db)), 1)
            ids = dict(db.execute("SELECT provider_game_id,game_id FROM games"))
        issued, _ = lines(self.path)

        def fixture(pid, week, home, away):
            return dict(id=pid, season=2026, seasonType="regular", week=week, homeTeam=home, awayTeam=away,
                        startDate="2026-12-12T18:00:00Z", startTimeTBD=False, completed=False)
        source = [fixture(5, 5, "Home", "Away"), fixture(2, 2, "Away", "Home")]
        cycle = SimpleNamespace(year=2026, doc=dict(responses=dict(games=dict(body=json.dumps(source)))))
        # Week 2 already carries its issued pick. A provisional Week 5 line is never a pick to send.
        slate = json.dumps([{**{k: r[k] for k in ("id", "season", "seasonType", "week", "homeTeam", "awayTeam")},
                             "pick": issued["2"] / 100 if r["id"] == 2 else None} for r in source]).encode()
        now = when("2026-12-01T12:00:00Z")

        def decisions(path):
            with connect(path) as db, db:
                priced = {r[0] for r in db.execute("SELECT game_id FROM games WHERE home_handicap IS NOT NULL")}
                candidates = hosted.contest_candidates(db, cycle)
                due = hosted.football_catchup_due(db, 2026, now, lambda method, url: slate)
                db.row_factory = sqlite3.Row
                report = refresh_performance(db, 2026, SimpleNamespace(observations=[]), priced)
                stored = json.loads(zlib.decompress(db.execute(
                    "SELECT report_json_zlib FROM performance_seasons WHERE year=2026").fetchone()[0]))
                return priced, candidates, due, report, stored["games"], stored["upcoming"]

        result = decisions(self.path)
        self.assertEqual(result, decisions(bare))
        priced, candidates, due, report, _, upcoming = result
        self.assertEqual(priced, {ids["1"], ids["2"]})
        self.assertEqual((list(candidates), due), ([2], False))
        self.assertEqual((report, [g["game_id"] for g in upcoming]), ({"graded": 1, "upcoming": 1}, ["2"]))

    def test_provisional_only_change_publishes_and_an_idle_run_does_not(self):
        original = self.work / "original.sqlite3"
        shutil.copy(self.path, original)
        staged = self.work / "staged.sqlite3"
        shutil.copy(self.path, staged)
        with connect(staged) as db, db:
            db.execute(PROVISIONAL_SPREADS_DDL)
        # A first update that finds nothing to price still has nothing to publish.
        self.assertFalse(hosted.football_changed(staged, original, 2026))

        self.update()
        shutil.copy(self.path, original)
        shutil.copy(self.path, staged)
        self.assertFalse(hosted.football_changed(staged, original, 2026))
        with connect(staged) as db, db:
            db.execute("UPDATE provisional_spreads SET home_handicap=home_handicap-25 WHERE home_handicap<0")
        self.assertTrue(hosted.football_changed(staged, original, 2026))
        shutil.copy(self.path, staged)
        with connect(staged) as db, db:
            db.execute("DELETE FROM provisional_spreads WHERE home_handicap=0")
        self.assertTrue(hosted.football_changed(staged, original, 2026))

    def test_retained_replay_populates_provisional_lines(self):
        def fixture(gid, week, home, away, kickoff, **extra):
            return {**dict(id=gid, season=2026, seasonType="regular", week=week, neutralSite=False,
                           homeTeam=home, awayTeam=away, homeClassification="fbs", awayClassification="fbs",
                           startTimeTBD=False, startDate=kickoff, completed=False), **extra}
        rows = [fixture(701, 12, "Home", "Away", "2026-11-21T18:00:00Z", completed=True, homePoints=35, awayPoints=10),
                fixture(702, 13, "Away", "Home", "2026-11-28T18:00:00Z"),
                fixture(703, 14, "Home", "Away", "2026-12-05T18:00:00Z", neutralSite=True)]
        day = date(2026, 11, 22)
        acquired = when("2026-11-22T17:00:00Z")
        cycle = hosted.Cycle(self.store, "cfb", 2026, day, acquired, cache_only=True)
        for endpoint, body, params in (("games", rows, {"year": 2026, "classification": "fbs", "seasonType": "both"}),
                                       ("lines", [], {"year": 2026, "seasonType": "both"})):
            cycle.doc["responses"][endpoint] = dict(url=f"https://api.collegefootballdata.com/{endpoint}",
                                                    params=params, retrieved_at=acquired.isoformat(),
                                                    body=json.dumps(body))
        cycle.save()
        result = hosted.run_update("cfb", data=self.data, store=self.store, replay_date=day,
                                   clock=lambda: when("2026-11-23T17:00:00Z"), transport=self.fail, contest=self.fail)
        self.assertEqual((result["checkpoint"], result["source_calls"], result["changed"]), ("W12", 0, True))
        issued, provisional = lines(self.path)
        self.assertGreater(issued["702"], 0)
        self.assertIsNone(issued["703"])
        self.assertEqual(provisional.keys(), {"703"})
        self.assertLess(provisional["703"], 0)


class ProvisionalDisplay(ProvisionalSpreadCase):
    def test_final_in_unfinished_week_has_a_live_rating_impact(self):
        self.update("1", extra=[dict(week=1, home_team="Home", away_team="Visitor",
                                     away_division="fcs", neutral_site=False, provider_game_id="6")])
        self.archive("cbb", "2026-11-02T11:00:00+00:00")
        public = self.work / "partial.sqlite3"
        export_from_archives(self.data, ROOT / "website", public, release_id="partial-week")
        with connect(public) as db:
            game_id, = db.execute("SELECT archive_game_id FROM games WHERE status='final'").fetchone()
        app = create_app(public, ROOT / "website")
        self.addCleanup(app.close)
        status, _, body = _wsgi_call(app, f"/cfb/picks/2026/game-{game_id}")
        self.assertEqual(status, 200)
        doc = html.fromstring(body.decode())
        self.assertEqual(doc.xpath('//td[@class="score"]/text()'), ["7", "31"])
        self.assertEqual(doc.xpath('//th[@class="impact-label"]/text()'), ["Live CORS impact"])

    def test_schedules_and_cards_follow_the_current_display_line_until_issuance(self):
        self.update("1")
        self.archive("cbb", "2026-11-02T11:00:00+00:00")
        public = self.work / "public.sqlite3"
        export_from_archives(self.data, ROOT / "website", public, release_id="provisional-test")
        app = create_app(public, ROOT / "website")
        self.addCleanup(app.close)
        _, provisional = lines(self.path)
        margin = f"{abs(provisional['5']) / 100:.2f}"
        with connect(public) as db:
            self.assertEqual(db.execute("""SELECT g.week,p.home_handicap,g.home_handicap FROM provisional_spreads p
                JOIN games g USING(game_id)""").fetchall(), [(5, f"{provisional['5'] / 100:.2f}", None)])
            later = db.execute("SELECT archive_game_id FROM games WHERE week=5").fetchone()[0]

        def page(url, expected=200):
            status, _, body = _wsgi_call(app, url)
            self.assertEqual(status, expected, url)
            # Include accessible names and the text shared with link previews.
            self.assertNotIn(b"provisional", body.lower(), url)
            self.assertNotIn(b"week 5 opens", body.lower(), url)
            return html.fromstring(body.decode())

        def cells(doc, week):
            row, = doc.xpath(f'//tbody/tr[td[1]="{week}"]')
            return [" ".join(td.text_content().split()) for td in row.xpath("td")]

        weekly = page("/cfb/2026/w5/spreads")
        self.assertFalse(weekly.xpath('//a[@href="/cfb/2026/w5"]'))
        self.assertEqual(cells(weekly, 5)[3:5], ["Home", margin])
        self.assertRegex(cells(weekly, 5)[5], r"^\d+%$")
        card = f"/cfb/picks/2026/game-{later}"
        self.assertEqual(weekly.xpath('//tbody/tr/td[4]/a/@href'), [card])
        for route in ("w5/schedule", "schedule"):
            schedule = page("/cfb/2026/" + route)
            self.assertIn("CORS spread", schedule.xpath("//thead/tr/th/text()"))
            self.assertEqual(schedule.xpath(f'//tr[td[1]="5"]//a[@class="share-spread"]/@href'), [card])
            self.assertIn(f"Home −{margin}", cells(schedule, 5))
        preview = page(card)
        self.assertEqual(preview.xpath('string(//p[@class="edition"])'), "CFB · 2026 · Week 5")
        self.assertIn(f"Home by {margin}", preview.xpath('string(//meta[@property="og:title"]/@content)'))
        self.assertEqual(len(preview.xpath('//span[@class="game-details"]')), 1)
        self.assertIn(f"Home by {margin}", preview.xpath('string(//p[@class="pick"])'))
        self.assertFalse(preview.xpath('//*[@class="outcome" or @class="impact-label"]'))
        self.assertFalse(preview.xpath('//meta[@name="sportsrank:aev"]'))

        issued = page("/cfb/2026/w2/spreads")
        self.assertTrue(issued.xpath('//tbody//a[contains(@href,"/picks/")]'))

        season = page("/cfb/2026/spreads")
        self.assertEqual(cells(season, 5)[3], "Home")
        self.assertEqual(cells(season, 2)[3:5], cells(issued, 2)[3:5])

        team = page("/cfb/teams/11/2026")
        spread = team.xpath('string(//tbody[tr/th="Week 5"]/tr/td[6])')
        self.assertEqual(" ".join(spread.split()), f"-{margin}")
        self.assertEqual(team.xpath('//tbody[tr/th="Week 5"]/tr/td[6]/a/@href'), [card])
        issued_spread = team.xpath('//tbody[tr/th="Week 2"]/tr/td[6]')[0]
        self.assertTrue(issued_spread.xpath('a[contains(@href,"/picks/")]'))

        # The homepage still forecasts only the open week, from its issued line.
        home = page("/cfb")
        self.assertEqual(home.xpath('//a[@href="/cfb/2026/w2/spreads"]/text()'), ["Week 2 forecasts"])
        self.assertTrue(home.xpath('//td[@class="home-result"]//a[contains(@href,"/picks/")]'))

        # A later release can change the line or issue it at this same URL.
        with connect(public) as db, db:
            db.execute("UPDATE provisional_spreads SET home_handicap='0.00'")
        self.assertIn("Pick’em", page(card).xpath('string(//p[@class="pick"])'))
        with connect(public) as db, db:
            db.execute("UPDATE games SET home_handicap='1.50' WHERE archive_game_id=?", (later,))
        opened = page(card)
        self.assertEqual(opened.xpath('string(//p[@class="edition"])'), "CFB · 2026 · Week 5")
        self.assertIn("Home to lose by 1.50", opened.xpath('string(//p[@class="pick"])'))
        with connect(public) as db, db:
            db.execute("UPDATE games SET home_handicap=NULL,status='cancelled' WHERE archive_game_id=?", (later,))
        page(card, 404)

    def test_postseason_card_without_a_stored_line_updates_on_the_same_schedule_link(self):
        self.update("1")
        self.archive("cbb", "2026-11-02T11:00:00+00:00")
        public = self.work / "bowl.sqlite3"
        export_from_archives(self.data, ROOT / "website", public, release_id="bowl-test")
        with connect(public) as db, db:
            db.execute("DELETE FROM provisional_spreads")
            db.execute("UPDATE games SET postseason=1,neutral_site=1 WHERE week=5")
            aid, sid, host = db.execute(
                "SELECT archive_game_id,season_id,home_program_id FROM games WHERE week=5").fetchone()
            db.execute("UPDATE seasons SET home_advantage=3.25 WHERE season_id=?", (sid,))
        path = f"/cfb/picks/2026/game-{aid}"
        for home_rating, neutral, spread, prediction in (
            (8, 1, "Home −6.00", "Home by 6.00"),
            (-3, 1, "Away −5.00", "Home to lose by 5.00"),
            (-3, 0, "Away −1.75", "Home to lose by 1.75"),
        ):
            with connect(public) as db, db:
                db.execute("UPDATE games SET neutral_site=? WHERE week=5", (neutral,))
                db.execute("UPDATE rankings SET rating_num=CASE WHEN program_id=? THEN ? ELSE 2 END "
                           "WHERE checkpoint_id IN (SELECT checkpoint_id FROM checkpoints WHERE season_id=? AND code='W1')",
                           (host, home_rating, sid))
            app = create_app(public, ROOT / "website")
            try:
                status, _, data = _wsgi_call(app, "/cfb/2026/schedule")
                self.assertEqual(status, 200)
                schedule = html.fromstring(data.decode())
                self.assertEqual(schedule.xpath(f'//a[@href="{path}"]/text()'), [spread])
                host_cells = schedule.xpath(f'//tr[.//a[@href="{path}"]]/td[@class="schedule-host"]')
                self.assertEqual([c.text_content() for c in host_cells], [] if neutral else ["Home"])
                status, _, data = _wsgi_call(app, path)
                self.assertEqual(status, 200)
                card = html.fromstring(data.decode())
                self.assertIn(prediction, card.xpath('string(//p[@class="pick"])'))
                self.assertIn("Postseason", card.xpath('string(//main)'))
                self.assertIn(prediction, card.xpath('string(//title)'))
                self.assertNotIn(b"provisional", data.lower())
            finally:
                app.close()
        with connect(public) as db:
            self.assertIsNone(db.execute("SELECT home_handicap FROM games WHERE week=5").fetchone()[0])

    def test_open_week_lower_division_projection_does_not_promise_an_issued_line(self):
        self.update("1")
        self.archive("cbb", "2026-11-02T11:00:00+00:00")
        public = self.work / "lower-division.sqlite3"
        export_from_archives(self.data, ROOT / "website", public, release_id="group-test")
        with connect(public) as db, db:
            db.execute("UPDATE games SET home_handicap=NULL, home_handicap_num=NULL, pick_path='', "
                       "away_school='Visitor', away_program_id=NULL, away_division='fcs' WHERE week=2")
            aid, = db.execute("SELECT archive_game_id FROM games WHERE week=2").fetchone()
        app = create_app(public, ROOT / "website")
        try:
            for route in ("2026/w2/schedule", "2026/w2/spreads", f"picks/2026/game-{aid}"):
                with self.subTest(route=route):
                    status, _, data = _wsgi_call(app, "/cfb/" + route)
                    self.assertEqual(status, 200)
                    content = html.fromstring(data.decode()).xpath("string(//main)")
                    self.assertIn("Lower-division opponents use a group estimate.", content)
                    self.assertNotIn(b"provisional", data.lower())
                    self.assertNotIn("until Week 2 opens", content)
        finally:
            app.close()
