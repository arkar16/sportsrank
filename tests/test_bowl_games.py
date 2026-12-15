"""Bowl names from the provider through the archive and export to /cfb/{year}/bowls."""

from contextlib import closing
from pathlib import Path
import shutil
import sqlite3
import unittest

from cfb.season_source import SourceGame, SourcePlayoff
from web.archive import game_names, update_cbb_archive, update_cfb_archive
from web.archive_weekly import _postseason_name
from web.export_db import export_from_archives
from web.render_bowls import _is_bowl
from tests.test_archive_pipeline import ArchiveCase, connect

ROOT = Path(__file__).resolve().parents[1]


def _game(**fields):
    base = dict(week=17, home_team="Home", home_classification="fbs", home_points=None, away_team="Away",
                away_classification="fbs", away_points=None, neutral_site=True)
    return SourceGame(**{**base, **fields})


class PostseasonNameTests(unittest.TestCase):
    def test_takes_notes_then_playoff_bowl_name_for_postseason_games_only(self):
        self.assertEqual(_postseason_name(_game(phase="postseason", notes="  Rose Bowl   Game ")), "Rose Bowl Game")
        self.assertEqual(_postseason_name(_game(
            phase="postseason", provider_playoff=SourcePlayoff(bowl_name="Orange Bowl"))), "Orange Bowl")
        self.assertEqual(_postseason_name(_game(phase="regular", notes="Canceled by the provider")), "")
        self.assertEqual(_postseason_name(_game(phase=None, notes="Rose Bowl")), "")
        self.assertEqual(len(_postseason_name(_game(phase="postseason", notes="x" * 500))), 120)


class BowlClassificationTests(unittest.TestCase):
    def game(self, home, away, week=17, name=""):
        return dict(home_school=home, away_school=away, week=week, game_name=name)

    def test_named_games_keep_bowls_and_playoff_and_drop_conference_titles(self):
        for name, expected in (("Rose Bowl Game", True), ("CFP First Round Game", True),
                               ("College Football Playoff National Championship", True),
                               ("SEC Championship", False), ("Big Ten Championship Game", False),
                               ("Duke's Mayo Bowl", True), ("Army-Navy Game", True)):
            with self.subTest(name=name):
                self.assertEqual(_is_bowl(self.game("A", "B", name=name), 15, {}), expected)

    def test_unnamed_rows_drop_army_navy_and_opening_week_conference_pairs(self):
        conferences = {"A": "SEC", "B": "SEC", "C": "Big Ten"}
        self.assertFalse(_is_bowl(self.game("Navy", "Army"), 15, conferences))
        self.assertFalse(_is_bowl(self.game("A", "B", week=15), 15, conferences))
        self.assertTrue(_is_bowl(self.game("A", "C", week=15), 15, conferences))
        # A same-conference playoff game later in the postseason stays.
        self.assertTrue(_is_bowl(self.game("A", "B", week=19), 15, conferences))
        self.assertTrue(_is_bowl(self.game("X", "Y", week=15), 15, conferences))


class BowlPipelineTests(ArchiveCase):
    def publish(self):
        for sport in ("cfb", "cbb"):
            path = self.work / f"{sport}.sqlite3"
            with connect(path) as db, db:
                db.execute("INSERT OR REPLACE INTO meta VALUES ('built_at_utc','2026-12-10T12:00:00Z')")
            shutil.copy(path, self.work / f"{sport}-archive.sqlite3")
        public = self.work / "public.sqlite3"
        public.unlink(missing_ok=True)
        export_from_archives(self.work, ROOT / "website", public, release_id="bowl-test")
        return public

    def test_bowl_names_reach_the_bowls_page_and_schedule_dropdown(self):
        from lxml import html
        from tests.test_web_site import _wsgi_call
        from web.app import create_app

        football = self.small_archive("cfb", 2026, "PRESEASON", "2026-08-01T00:00:00Z")
        regular = dict(home_team="Home", away_team="Away", neutral_site=False, week=14)
        title = dict(home_team="Away", away_team="Home", neutral_site=True, week=15, postseason=True,
                     game_name="Big Ten Championship")
        bowl = dict(home_team="Home", away_team="Away", neutral_site=True, week=17, postseason=True,
                    game_name="Rose Bowl Game")
        campus = dict(home_team="Home", away_team="Away", neutral_site=False, week=18, postseason=True,
                      game_name="CFP First Round Game")
        update_cfb_archive(football, games_json=self.batch(2026, [regular, title, bowl, campus]),
                           updated_at="2026-12-08T12:00:00Z")
        with closing(sqlite3.connect(football)) as db, db:
            self.assertEqual(sorted(game_names(db).values()),
                             ["Big Ten Championship", "CFP First Round Game", "Rose Bowl Game"])
            # Issued lines give both playoff-season games a card.
            db.execute("UPDATE games SET home_handicap=-350 WHERE week IN (17, 18)")
        basketball = self.small_archive("cbb", 2027, "W0", "2026-11-02T11:00:00+00:00")
        update_cbb_archive(basketball, games_json=self.batch(2027, [
            dict(home_team="Home", away_team="Away", provider_game_id=42, neutral_site=True,
                 start_utc="2026-11-05T02:00:00Z"),
        ]), updated_at="2026-11-03T12:00:00Z", mode="daily")

        public = self.publish()
        with closing(sqlite3.connect(public)) as db:
            self.assertEqual(sorted(r[0] for r in db.execute("SELECT game_name FROM games WHERE game_name != ''")),
                             ["Big Ten Championship", "CFP First Round Game", "Rose Bowl Game"])
        app = create_app(public, ROOT / "website")
        self.addCleanup(app.close)

        def document(url, expected=200):
            status, _, body = _wsgi_call(app, url)
            self.assertEqual(status, expected, url)
            return html.fromstring(body.decode()) if expected == 200 else None

        page = document("/cfb/2026/bowls")
        self.assertEqual(page.xpath('//table[@class="bowl-table"]//td[@class="bowl-name"]/text()'),
                         ["Rose Bowl Game", "CFP First Round Game"])
        # The card names the bowl instead of "Postseason · Neutral site"; a campus game keeps its host.
        cards = page.xpath('//table[@class="bowl-table"]//a[@class="share-spread"]/@href')
        self.assertEqual(len(cards), 2)
        for path, details in zip(cards, ("Rose Bowl Game", "CFP First Round Game · @ Home")):
            card = document(path)
            self.assertEqual(card.xpath('string(//span[@class="game-details"])'), details, path)
            self.assertNotIn("Neutral site", card.xpath('string(//meta[@name="description"]/@content)'))
        self.assertEqual(page.xpath('string(//link[@rel="canonical"]/@href)'), "https://sportsrank.top/cfb/2026/bowls")
        self.assertEqual(document("/cfb/bowls").xpath('string(//h1)'), page.xpath("string(//h1)"))
        for view in ("schedule", "spreads"):
            dropdown = document(f"/cfb/2026/{view}").xpath('//details[@class="bowl-dropdown"]')
            self.assertEqual(len(dropdown), 1, view)
            self.assertEqual(dropdown[0].xpath('.//td[@class="bowl-name"]/text()'),
                             ["Rose Bowl Game", "CFP First Round Game"])
            self.assertEqual(dropdown[0].xpath('.//p[@class="bowl-more"]/a/@href'), ["/cfb/2026/bowls"])
        self.assertFalse(document("/cfb/2026/w14/schedule").xpath('//details[@class="bowl-dropdown"]'))
        self.assertIn("/cfb/bowls", document("/cfb").xpath("//nav//a/@href"))
        status, _, sitemap = _wsgi_call(app, "/sitemap.xml")
        self.assertIn(b"/cfb/2026/bowls</loc>", sitemap)
        document("/cfb/2025/bowls", expected=404)

        # An empty name clears it; football only.
        update_cfb_archive(football, games_json=self.batch(2026, [dict(bowl, game_name="")]),
                           updated_at="2026-12-09T12:00:00Z")
        with closing(sqlite3.connect(football)) as db:
            self.assertEqual(sorted(game_names(db).values()), ["Big Ten Championship", "CFP First Round Game"])
        with self.assertRaisesRegex(ValueError, "Invalid football game name"):
            update_cbb_archive(basketball, games_json=self.batch(2027, [
                dict(home_team="Home", away_team="Away", provider_game_id=42, game_name="Maui"),
            ]), updated_at="2026-11-04T12:00:00Z", mode="daily")

    def test_hosted_update_commits_a_name_only_change(self):
        from scripts.hosted_update import football_changed

        football = self.small_archive("cfb", 2026, "PRESEASON", "2026-08-01T00:00:00Z")
        bowl = dict(home_team="Home", away_team="Away", neutral_site=True, week=17, postseason=True)
        update_cfb_archive(football, games_json=self.batch(2026, [bowl]), updated_at="2026-12-08T12:00:00Z")
        original = Path(shutil.copy(football, self.work / "original.sqlite3"))
        self.assertFalse(football_changed(football, original, 2026))
        update_cfb_archive(football, games_json=self.batch(2026, [dict(bowl, game_name="Rose Bowl Game")]),
                           updated_at="2026-12-09T12:00:00Z")
        self.assertTrue(football_changed(football, original, 2026))


if __name__ == "__main__":
    unittest.main()
