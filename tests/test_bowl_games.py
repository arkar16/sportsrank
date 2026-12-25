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
from web.render_bowls import _default_year, _is_bowl, _season_links, bowl_years
from web.schema import connect_readonly, init_database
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


class BowlNavigationTests(unittest.TestCase):
    def _build_navigation_db(self, db_path: Path, *, current_season: int = 2026) -> None:
        with closing(sqlite3.connect(db_path)) as db, db:
            init_database(db)
            db.execute("INSERT INTO meta VALUES ('release_id', 'bowl-nav-test')")
            db.execute(
                "INSERT INTO sports(sport_id, slug, name, classification, current_season) "
                "VALUES (1, 'cfb', 'College Football', 'FBS', ?)",
                (current_season,),
            )
            programs = [
                (1, 1, "alabama", "Alabama"),
                (2, 1, "georgia", "Georgia"),
                (3, 1, "oregon", "Oregon"),
                (4, 1, "army", "Army"),
                (5, 1, "navy", "Navy"),
            ]
            db.executemany(
                "INSERT INTO programs(program_id, sport_id, slug, canonical_name) VALUES (?, ?, ?, ?)",
                programs,
            )
            years = [1990, 1995, 1996, 1997, 1998, 1999, 2000, 2001, 2025, 2026]
            for sid, year in enumerate(years, start=1):
                is_final = 0 if year == current_season else 1
                db.execute(
                    "INSERT INTO seasons(season_id, sport_id, year, label, is_ranked, is_final, latest_checkpoint) "
                    "VALUES (?, 1, ?, ?, 1, ?, 'W14')",
                    (sid, year, str(year), is_final),
                )
                db.execute(
                    "INSERT INTO checkpoints(checkpoint_id, season_id, code, label, sort_order) "
                    "VALUES (?, ?, 'W14', 'Week 14', 14)",
                    (sid, sid),
                )
                db.executemany(
                    "INSERT INTO rankings(checkpoint_id, program_id, rank, rating, rating_num, record_text, conference) "
                    "VALUES (?, ?, ?, ?, ?, '10-2', ?)",
                    [
                        (sid, 1, 1, "90.00", 90.0, "SEC"),
                        (sid, 2, 2, "89.00", 89.0, "SEC"),
                        (sid, 3, 3, "88.00", 88.0, "Big Ten"),
                        (sid, 4, 20, "75.00", 75.0, "Independent"),
                        (sid, 5, 21, "74.00", 74.0, "Independent"),
                    ],
                )
            sid_by_year = {y: i for i, y in enumerate(years, start=1)}

            def add_game(year: int, week: int, home: str, away: str, *, postseason: int = 1, name: str = "") -> None:
                db.execute(
                    "INSERT INTO games(season_id, week, home_school, away_school, neutral_site, postseason, game_name) "
                    "VALUES (?, ?, ?, ?, 1, ?, ?)",
                    (sid_by_year[year], week, home, away, postseason, name),
                )

            # 1990: regular season only (before first eligible year)
            add_game(1990, 10, "Alabama", "Oregon", postseason=0)
            # 1995: first eligible year (unnamed cross-conference bowl in opening postseason week)
            add_game(1995, 16, "Alabama", "Oregon")
            # 1996: ineligible gap (unnamed Army-Navy only)
            add_game(1996, 15, "Navy", "Army")
            # 1997: ineligible gap (unlabelled opening-week conference title + later-week unnamed Army-Navy)
            add_game(1997, 15, "Alabama", "Georgia")
            add_game(1997, 16, "Army", "Navy")
            # 1998: eligible (named conference title dropped, named bowl kept)
            add_game(1998, 15, "Alabama", "Georgia", name="SEC Championship")
            add_game(1998, 17, "Alabama", "Oregon", name="Rose Bowl Game")
            # 1999: ineligible gap (named conference title only)
            add_game(1999, 15, "Oregon", "Alabama", name="Big Ten Championship")
            # 2000: ineligible gap (no postseason games)
            add_game(2000, 12, "Alabama", "Georgia", postseason=0)
            # 2001: eligible (unlabelled opening-week title dropped, later-week same-conference playoff kept)
            add_game(2001, 15, "Alabama", "Georgia")
            add_game(2001, 18, "Alabama", "Georgia")
            # 2025: last eligible year before current season
            add_game(2025, 17, "Alabama", "Oregon", name="CFP First Round Game")
            # 2026 (current_season): before its first bowl (only regular season, unlabelled title, and Army-Navy)
            add_game(2026, 12, "Alabama", "Oregon", postseason=0)
            add_game(2026, 15, "Alabama", "Georgia")
            add_game(2026, 16, "Army", "Navy")

    def test_navigation_gaps_exceptions_boundaries_and_current_season_before_first_bowl(self):
        import tempfile
        from lxml import html
        from tests.test_web_site import _wsgi_call
        from web.app import create_app

        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "bowls_nav.sqlite3"
            self._build_navigation_db(db_path, current_season=2026)

            with closing(connect_readonly(db_path)) as con:
                self.assertEqual(bowl_years(con), [2025, 2001, 1998, 1995])
                self.assertEqual(_default_year(con), 2025)

            app = create_app(db_path, ROOT / "website")
            try:
                def get(url, expected=200):
                    status, _, body = _wsgi_call(app, url)
                    self.assertEqual(status, expected, url)
                    return body

                def nav_links(body: bytes) -> list[str]:
                    return html.fromstring(body.decode()).xpath('//p[@class="bowl-seasons"]//a/@href')

                # Default /cfb/bowls falls back to 2025 while 2026 has no eligible bowls.
                body_default = get("/cfb/bowls")
                body_2025 = get("/cfb/2025/bowls")
                self.assertEqual(body_default, body_2025)

                # First year, middle years across gaps, and last eligible year.
                self.assertEqual(nav_links(get("/cfb/1995/bowls")), ["/cfb/1998/bowls"])
                self.assertEqual(nav_links(get("/cfb/1998/bowls")), ["/cfb/1995/bowls", "/cfb/2001/bowls"])
                body_2001 = get("/cfb/2001/bowls")
                self.assertEqual(nav_links(body_2001), ["/cfb/1998/bowls", "/cfb/2025/bowls"])
                self.assertEqual(len(html.fromstring(body_2001.decode()).xpath('//table[@class="bowl-table"]/tbody/tr')), 1)
                self.assertEqual(nav_links(body_2025), ["/cfb/2001/bowls"])

                # Ineligible seasons (including Army-Navy, unlabelled title, named title, empty, current pre-bowl) -> 404.
                for year in (1990, 1996, 1997, 1999, 2000, 2026):
                    get(f"/cfb/{year}/bowls", expected=404)

                # Season schedule/spreads/results pages must only link to /cfb/{year}/bowls when the season has bowls.
                for year in (1996, 1997, 1999, 2026):
                    for view in ("schedule", "spreads", "results"):
                        hrefs = html.fromstring(get(f"/cfb/{year}/{view}").decode()).xpath("//a/@href")
                        self.assertNotIn(f"/cfb/{year}/bowls", hrefs, (year, view))
                for year in (1998, 2025):
                    hrefs = html.fromstring(get(f"/cfb/{year}/schedule").decode()).xpath("//a/@href")
                    self.assertIn(f"/cfb/{year}/bowls", hrefs, year)

                # Sitemaps list only eligible years.
                for sm_url in ("/sitemap.xml", "/sitemaps/core.xml"):
                    sm = get(sm_url)
                    for year in (1995, 1998, 2001, 2025):
                        self.assertIn(f"/cfb/{year}/bowls</loc>".encode(), sm, sm_url)
                    for year in (1990, 1996, 1997, 1999, 2000, 2026):
                        self.assertNotIn(f"/cfb/{year}/bowls</loc>".encode(), sm, sm_url)
            finally:
                app.close()

            # Once the current season (2026) gets its first bowl, default, links, and sitemaps flip to 2026.
            with closing(sqlite3.connect(db_path)) as db, db:
                sid_2026 = db.execute("SELECT season_id FROM seasons WHERE year = 2026").fetchone()[0]
                db.execute(
                    "INSERT INTO games(season_id, week, home_school, away_school, neutral_site, postseason, game_name) "
                    "VALUES (?, 17, 'Alabama', 'Oregon', 1, 1, 'Sugar Bowl')",
                    (sid_2026,),
                )
            with closing(connect_readonly(db_path)) as con:
                self.assertEqual(bowl_years(con), [2026, 2025, 2001, 1998, 1995])
                self.assertEqual(_default_year(con), 2026)

            app = create_app(db_path, ROOT / "website")
            try:
                status, _, body_default = _wsgi_call(app, "/cfb/bowls")
                self.assertEqual(status, 200)
                status, _, body_2026 = _wsgi_call(app, "/cfb/2026/bowls")
                self.assertEqual(status, 200)
                self.assertEqual(body_default, body_2026)
                self.assertEqual(
                    html.fromstring(body_2026.decode()).xpath('//p[@class="bowl-seasons"]//a/@href'),
                    ["/cfb/2025/bowls"],
                )
                _, _, body_2025 = _wsgi_call(app, "/cfb/2025/bowls")
                self.assertEqual(
                    html.fromstring(body_2025.decode()).xpath('//p[@class="bowl-seasons"]//a/@href'),
                    ["/cfb/2001/bowls", "/cfb/2026/bowls"],
                )
                _, _, sm = _wsgi_call(app, "/sitemap.xml")
                self.assertIn(b"/cfb/2026/bowls</loc>", sm)
            finally:
                app.close()

    def test_pre_v12_schema_without_game_name_and_single_season_links(self):
        import tempfile
        from tests.test_web_site import _wsgi_call
        from web.app import create_app

        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "pre_v12.sqlite3"
            with closing(sqlite3.connect(db_path)) as db, db:
                init_database(db)
                db.execute("INSERT INTO meta VALUES ('release_id', 'old-v11')")
                db.execute(
                    "INSERT INTO sports(sport_id, slug, name, classification, current_season) "
                    "VALUES (1, 'cfb', 'College Football', 'FBS', 2025)"
                )
                db.execute("ALTER TABLE games DROP COLUMN game_name")
                db.execute(
                    "INSERT INTO seasons(season_id, sport_id, year, label, is_ranked, is_final) "
                    "VALUES (1, 1, 2025, '2025', 1, 1)"
                )
                db.execute(
                    "INSERT INTO games(season_id, week, home_school, away_school, neutral_site, postseason) "
                    "VALUES (1, 17, 'Alabama', 'Oregon', 1, 1)"
                )
            with closing(connect_readonly(db_path)) as con:
                self.assertEqual(bowl_years(con), [2025])
                self.assertEqual(_default_year(con), 2025)
                self.assertEqual(_season_links(con, 2025), "")

            app = create_app(db_path, ROOT / "website")
            try:
                status, _, body = _wsgi_call(app, "/cfb/bowls")
                self.assertEqual(status, 200)
                self.assertNotIn(b'class="bowl-seasons"', body)
            finally:
                app.close()

    def test_navigation_and_bowl_years_avoid_scanning_every_season(self):
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "many_seasons.sqlite3"
            with closing(sqlite3.connect(db_path)) as db, db:
                init_database(db)
                db.execute(
                    "INSERT INTO sports(sport_id, slug, name, classification, current_season) "
                    "VALUES (1, 'cfb', 'College Football', 'FBS', 2030)"
                )
                for sid, year in enumerate(range(2000, 2031), start=1):
                    db.execute(
                        "INSERT INTO seasons(season_id, sport_id, year, label, is_ranked, is_final) "
                        "VALUES (?, 1, ?, ?, 1, ?)",
                        (sid, year, str(year), 0 if year == 2030 else 1),
                    )
                    if year < 2030:
                        db.execute(
                            "INSERT INTO games(season_id, week, home_school, away_school, neutral_site, postseason, game_name) "
                            "VALUES (?, 17, 'Alabama', 'Oregon', 1, 1, 'Rose Bowl')",
                            (sid,),
                        )

            with closing(connect_readonly(db_path)) as con:
                def count_queries(fn):
                    count = 0
                    def trace(_sql):
                        nonlocal count
                        count += 1
                    con.set_trace_callback(trace)
                    try:
                        return fn(), count
                    finally:
                        con.set_trace_callback(None)

                links, link_q = count_queries(lambda: _season_links(con, 2025))
                self.assertIn("/cfb/2024/bowls", links)
                self.assertIn("/cfb/2026/bowls", links)
                self.assertLessEqual(link_q, 6)

                default, default_q = count_queries(lambda: _default_year(con))
                self.assertEqual(default, 2029)
                self.assertLessEqual(default_q, 6)

                years, years_q = count_queries(lambda: bowl_years(con))
                self.assertEqual(years, list(range(2029, 1999, -1)))
                self.assertLessEqual(years_q, 4)


if __name__ == "__main__":
    unittest.main()
