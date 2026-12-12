"""The cross-sport watch guide at /watch and the two-sport strip on the home page."""

from __future__ import annotations

from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest

from lxml import html

from tests.test_web_site import CHROME, _measure_local_page, _wsgi_call
from web import render, render_watch
from web.app import create_app
from web.legacy import PUBLIC_ORIGIN
from web.render_watch import LIST_LIMIT, POSTSEASON_WINDOW_DAYS
from web.schema import init_database

MARK = "/cfb/assets/program-marks/" + "ab" * 32 + ".png"
CFB_TEAMS = ("Alpha", "Bravo", "Charlie", "Delta", "Echo", "Foxtrot")
CBB_TEAMS = ("Kilo", "Lima", "Mike", "November", "Oscar", "Papa")


class _Fixture:
    """A small serving database written straight from the published schema."""

    def __init__(self, root: Path):
        self.db_path = root / "sportsrank.sqlite3"
        self.assets = root / "website"
        (self.assets / "cfb/assets").mkdir(parents=True)
        (self.assets / "cfb/assets/record-book.css").write_text("body { color: #222; }", encoding="utf-8")
        self.con = sqlite3.connect(self.db_path)
        init_database(self.con)
        self.seasons: dict[str, int] = {}

    def sport(self, slug: str, *, year: int, checkpoints: dict[str, str], updated_at: str = "", teams=()):
        """Add a sport with one ranked season; checkpoint codes map to their cutoff_utc."""
        sport_id = 1 if slug == "cfb" else 2
        name = "College football" if slug == "cfb" else "Men’s college basketball"
        self.con.execute("INSERT INTO sports VALUES (?,?,?,?,?,?,'')",
                         (sport_id, slug, name, "FBS" if slug == "cfb" else "Division I", year, updated_at))
        label = str(year) if slug == "cfb" else f"{year - 1}–{str(year)[-2:]}"
        season_id = self.con.execute(
            "INSERT INTO seasons(sport_id,year,label,latest_checkpoint,updated_at,has_excitement) VALUES (?,?,?,?,?,1)",
            (sport_id, year, label, next(reversed(checkpoints)), updated_at),
        ).lastrowid
        self.seasons[slug] = season_id
        for school in teams:
            mark = MARK if slug == "cfb" else f"/cbb/assets/team-logos/{len(school)}.png"
            self.con.execute("INSERT INTO programs(sport_id,slug,canonical_name,mark_path) VALUES (?,?,?,?)",
                             (sport_id, school.lower(), school, mark))
            self.con.execute("INSERT INTO school_marks VALUES (?,?,?)", (sport_id, school, mark))
        for code, cutoff in checkpoints.items():
            order = {"PRESEASON": -1, "LIVE": 9990, "FINAL": 9999}.get(code) or int(code[1:])
            cp = self.con.execute(
                "INSERT INTO checkpoints(season_id,code,label,sort_order,cutoff_utc,updated_at) VALUES (?,?,?,?,?,?)",
                (season_id, code, "Live" if code == "LIVE" else code.title() if order < 0 or order > 9000 else f"Week {order}",
                 order, cutoff, updated_at),
            ).lastrowid
            for rank, school in enumerate(teams, 1):
                self.con.execute(
                    "INSERT INTO rankings SELECT ?, program_id, ?, ?, 0, '5–1', 'East', NULL, NULL "
                    "FROM programs WHERE sport_id=? AND canonical_name=?",
                    (cp, rank, f"{30 - rank:.2f}", sport_id, school),
                )

    def game(self, slug: str, week: int, away: str, home: str, *, start: str = "", day: str = "",
             score: tuple[int, int] | None = None, bev: float | None = None, aev: float | None = None,
             postseason: int = 0, status: str = "", date_only: int = 0, estimated: int = 0, neutral: int = 0):
        status = status or ("final" if score else "scheduled")
        away_score, home_score = score or (None, None)
        game_id = self.con.execute(
            "INSERT INTO games(season_id,week,home_school,away_school,home_score,away_score,start_utc,game_date,status,"
            "postseason,bev,aev,aev_evidence,home_handicap,date_only,aev_estimated,neutral_site) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (self.seasons[slug], week, home, away, home_score, away_score, start, day, status, postseason, bev, aev,
             "Play-by-play" if aev is not None else "", "-3.5", date_only, estimated, neutral),
        ).lastrowid
        self.con.execute("UPDATE games SET archive_game_id=? WHERE game_id=?", (game_id, game_id))
        return game_id

    def app(self):
        self.con.commit()
        self.con.close()
        return create_app(self.db_path, self.assets)


def _football(fx: _Fixture, *, updated_at="2026-11-22T15:00:00+00:00", latest="W12"):
    fx.sport("cfb", year=2026, checkpoints={"PRESEASON": "", "W11": "", latest: ""}, updated_at=updated_at,
             teams=CFB_TEAMS)


def _basketball(fx: _Fixture, *, cutoff="2026-11-29T00:35:00+00:00", latest="LIVE"):
    fx.sport("cbb", year=2027, checkpoints={"W3": "2026-11-23T11:00:00+00:00", latest: cutoff},
             updated_at=cutoff, teams=CBB_TEAMS)


class WatchGuideTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.fx = _Fixture(Path(self._tmp.name))
        self._app = None

    def tearDown(self):
        if self._app is not None:
            self._app.close()
        self._tmp.cleanup()

    def get(self, path: str) -> tuple[bytes, html.HtmlElement]:
        if self._app is None:
            self._app = self.fx.app()
        code, headers, body = _wsgi_call(self._app, path)
        self.assertEqual(code, 200, path)
        self.assertEqual(headers["Cache-Control"], "public, max-age=300, s-maxage=3600")
        return body, html.fromstring(body.decode())

    def section(self, page, slug: str, heading: str):
        sport, = page.xpath(f'//section[@aria-labelledby="watch-{slug}"]')
        h3, = sport.xpath(f'h3[text()="{heading}"]')
        tables = h3.xpath("following-sibling::*[2][self::div]/table")
        return sport, h3, tables[0] if tables else None

    @staticmethod
    def matchups(table) -> list[str]:
        return [" ".join(th.text_content().split()) for th in table.xpath("tbody/tr/th")]

    @unittest.skipUnless(CHROME, "Chromium is required to measure team titles and Watch Guide columns")
    def test_long_titles_and_guide_fit_phone_and_split_columns(self):
        _football(self.fx)
        _basketball(self.fx)
        self.fx.game("cfb", 12, "Alpha", "Bravo", score=(31, 28), aev=71.0)
        self.fx.game("cbb", 4, "Visitor", "November", start="2026-11-29T19:00:00+00:00",
                     day="2026-11-29", bev=50.0)
        body, _ = self.get("/watch")
        markup = body.decode().replace("November", "Mississippi Valley State").replace("Visitor", "Washington State")
        self.assertIn("Upset watch", markup)
        headings = "".join(f"<h1>{render._team_heading(team, MARK, '2026–27')}</h1>"
                           for team in ("Mississippi Valley State", "Duke"))
        measure = """<script>
          document.querySelectorAll(".watch-score").forEach(d => d.open = true);
          window.addEventListener("load", () => {
            const errors = [];
            for (const el of document.querySelectorAll(".watch-sport .table-scroll, .watch-table tbody tr > *, h1")) {
              if (el.scrollWidth > el.clientWidth + 1) errors.push(el.textContent);
            }
            const [long, short] = document.querySelectorAll(".team-title");
            if (innerWidth <= 390 && !(long.querySelector("img").width < short.querySelector("img").width &&
                parseFloat(getComputedStyle(long).fontSize) < parseFloat(getComputedStyle(short).fontSize))) {
              errors.push("name and mark should shrink together");
            }
            document.body.textContent = JSON.stringify(errors);
          });
        </script>"""
        root = Path(self._tmp.name)
        assets = (Path(__file__).resolve().parents[1] / "website").as_uri()
        page = root / "guide.html"
        page.write_text(markup.replace("</main>", headings + "</main>").replace('="/', f'="{assets}/')
                        .replace("</body>", measure + "</body>"), encoding="utf-8")
        for width in (320, 390, 1280, 1440):
            with self.subTest(width=width):
                self.assertEqual(_measure_local_page(page, root / "browser", f"{width},900"), [])

    def test_football_lists_the_open_week_days_away_and_the_latest_completed_week(self):
        _football(self.fx)  # Updated Sunday Nov 22; the open week kicks off Friday Nov 27.
        fx = self.fx
        fx.game("cfb", 12, "Alpha", "Bravo", day="2026-11-21", start="2026-11-21T20:00:00+00:00", score=(31, 28), aev=71.0)
        fx.game("cfb", 12, "Charlie", "Delta", score=(10, 45), aev=20.5)  # No date, as many football rows have.
        fx.game("cfb", 11, "Echo", "Foxtrot", score=(24, 21), aev=90.0)
        fx.game("cfb", 13, "Echo", "Alpha", start="2026-11-28T17:00:00.000Z", day="2026-11-28", bev=55.0)
        fx.game("cfb", 13, "Bravo", "Charlie", start="2026-11-27T20:00:00+00:00", bev=80.0)
        fx.game("cfb", 13, "Delta", "Foxtrot", bev=12.0)
        fx.game("cfb", 13, "Foxtrot", "Bravo", bev=99.0, status="cancelled")
        fx.game("cfb", 14, "Alpha", "Bravo", start="2026-12-05T17:00:00+00:00", bev=95.0)
        _, page = self.get("/watch")

        _, h3, table = self.section(page, "cfb", "Up next")
        self.assertEqual(self.matchups(table), ["#2 Bravo at #3 Charlie", "#5 Echo at #1 Alpha", "#4 Delta at #6 Foxtrot"])
        # Delta at Foxtrot has no date, so the label names no dates rather than only the dated games'.
        window = " ".join(h3.getnext().text_content().split())
        self.assertEqual(window, "Week 13 · 3 games by BEV")
        self.assertEqual(table.xpath("tbody/tr[1]/td[1]/text()"), ["Nov 27 · 3:00 PM ET"])

        _, h3, table = self.section(page, "cfb", "Recent finals")
        self.assertEqual(self.matchups(table), ["Alpha at Bravo", "Charlie at Delta"])
        self.assertEqual(" ".join(h3.getnext().text_content().split()), "Week 12 · 2 games by AEV")
        self.assertEqual(table.xpath("tbody/tr[2]/td[1]/text()"), ["Week 12"])

    def test_football_labels_print_dates_when_every_game_has_one(self):
        _football(self.fx)
        fx = self.fx
        fx.game("cfb", 12, "Alpha", "Bravo", day="2026-11-21", score=(31, 28), aev=71.0)
        fx.game("cfb", 12, "Charlie", "Delta", start="2026-11-22T01:00:00+00:00", score=(10, 45), aev=20.5)
        fx.game("cfb", 13, "Echo", "Alpha", start="2026-11-28T17:00:00+00:00", bev=55.0)
        _, page = self.get("/watch")
        _, h3, _ = self.section(page, "cfb", "Up next")
        self.assertEqual(" ".join(h3.getnext().text_content().split()), "Week 13 · Nov 28 · 1 game by BEV")
        _, h3, _ = self.section(page, "cfb", "Recent finals")
        self.assertEqual(" ".join(h3.getnext().text_content().split()), "Week 12 · Nov 21 · 2 games by AEV")

    def test_football_bowl_only_label_starts_with_a_capital(self):
        _football(self.fx, updated_at="2026-12-07T12:00:00+00:00", latest="W15")
        self.fx.game("cfb", 15, "Alpha", "Bravo", score=(17, 14), aev=66.0)
        self.fx.game("cfb", 17, "Echo", "Foxtrot", start="2026-12-19T21:00:00+00:00", bev=88.0, postseason=1)
        _, page = self.get("/watch")  # Week 16 has no games.
        _, h3, _ = self.section(page, "cfb", "Up next")
        self.assertEqual(" ".join(h3.getnext().text_content().split()),
                         "Bowl and playoff games through Dec 21 · Dec 19 · 1 game by BEV")

    def test_football_up_next_is_the_home_pages_forecast_week(self):
        self.fx.sport("cfb", year=2026, checkpoints={"PRESEASON": ""}, updated_at="2026-08-20T12:00:00+00:00",
                      teams=CFB_TEAMS)
        self.fx.game("cfb", 1, "Alpha", "Bravo", start="2026-08-29T20:00:00+00:00", bev=50.0)
        self.fx.game("cfb", 2, "Charlie", "Delta", start="2026-09-05T20:00:00+00:00", bev=60.0)
        _, page = self.get("/watch")
        _, h3, table = self.section(page, "cfb", "Up next")
        self.assertTrue(h3.getnext().text_content().startswith("Week 1 · "))
        self.assertEqual(self.matchups(table), ["#1 Alpha at #2 Bravo"])
        _, home = self.get("/cfb")
        self.assertEqual(home.xpath("//a[contains(text(),' forecasts')]/text()"), ["Week 1 forecasts"])
        self.assertIs(render_watch.football_next_week, render.football_next_week)

    def test_football_bowl_season_adds_dated_postseason_games_within_two_weeks(self):
        _football(self.fx, updated_at="2026-12-07T12:00:00+00:00", latest="W15")
        fx = self.fx
        fx.game("cfb", 15, "Alpha", "Bravo", score=(17, 14), aev=66.0)
        fx.game("cfb", 16, "Charlie", "Delta", start="2026-12-13T20:00:00+00:00", bev=30.0, postseason=1)
        fx.game("cfb", 17, "Echo", "Foxtrot", start="2026-12-19T21:00:00+00:00", bev=88.0, postseason=1)
        fx.game("cfb", 17, "Alpha", "Delta", day="2026-12-21", bev=70.0, postseason=1, date_only=1)
        fx.game("cfb", 18, "Bravo", "Echo", start="2027-01-01T21:00:00+00:00", bev=97.0, postseason=1)
        fx.game("cfb", 17, "Foxtrot", "Charlie", bev=60.0, postseason=1)  # No date: cannot be placed in the window.
        _, page = self.get("/watch")
        _, h3, table = self.section(page, "cfb", "Up next")
        self.assertEqual(self.matchups(table), ["#5 Echo at #6 Foxtrot", "#1 Alpha at #4 Delta", "#3 Charlie at #4 Delta"])
        self.assertEqual(" ".join(h3.getnext().text_content().split()),
                         "Week 16 plus bowl and playoff games through Dec 21 · Dec 13–Dec 21 · 3 games by BEV")

    def test_basketball_live_checkpoint_uses_its_cutoff_for_both_windows(self):
        _basketball(self.fx)  # Cutoff is 7:35 PM Eastern on Saturday Nov 28.
        fx = self.fx
        fx.game("cbb", 4, "Kilo", "Lima", day="2026-11-26", start="2026-11-26T20:00:00+00:00", score=(70, 60), aev=99.0)
        fx.game("cbb", 4, "Mike", "November", day="2026-11-27", start="2026-11-27T20:00:00+00:00", score=(80, 79), aev=60.0)
        fx.game("cbb", 4, "Oscar", "Papa", day="2026-11-28", start="2026-11-28T19:00:00+00:00", score=(66, 64), aev=70.0)
        fx.game("cbb", 4, "Kilo", "Mike", day="2026-11-28", start="2026-11-29T00:00:00+00:00", bev=90.0)  # Under way.
        fx.game("cbb", 4, "Lima", "Oscar", day="2026-11-28", start="2026-11-29T03:00:00+00:00", bev=40.0)
        fx.game("cbb", 4, "Papa", "November", day="2026-11-29", start="2026-11-29T19:00:00+00:00", bev=50.0)
        fx.game("cbb", 4, "Mike", "Lima", day="2026-11-29", start="2026-11-29T05:00:00+00:00", bev=10.0, date_only=1)
        fx.game("cbb", 5, "November", "Kilo", day="2026-11-30", start="2026-11-30T23:00:00+00:00", bev=95.0)
        _, page = self.get("/watch")

        _, h3, table = self.section(page, "cbb", "Up next")
        self.assertEqual(self.matchups(table), ["#6 Papa at #4 November", "#2 Lima at #5 Oscar", "#3 Mike at #2 Lima"])
        self.assertTrue(h3.getnext().text_content().startswith("Nov 28 and Nov 29 · "))
        self.assertEqual(table.xpath("tbody/tr/td[1]/text()"), ["Nov 29 · 2:00 PM ET", "Nov 28 · 10:00 PM ET", "Nov 29"])

        _, h3, table = self.section(page, "cbb", "Recent finals")
        self.assertEqual(self.matchups(table), ["Oscar at Papa", "Mike at November"])
        self.assertTrue(h3.getnext().text_content().startswith("Nov 27 and Nov 28 (so far) · "))

    def test_basketball_windows_skip_a_holiday_break(self):
        _basketball(self.fx, cutoff="2026-12-24T11:00:00+00:00", latest="W8")
        fx = self.fx
        fx.game("cbb", 8, "Kilo", "Lima", day="2026-12-21", start="2026-12-21T20:00:00+00:00", score=(70, 60), aev=50.0)
        fx.game("cbb", 8, "Mike", "November", day="2026-12-22", start="2026-12-22T20:00:00+00:00", score=(70, 69), aev=40.0)
        fx.game("cbb", 8, "Oscar", "Papa", day="2026-12-20", start="2026-12-20T20:00:00+00:00", score=(70, 69), aev=95.0)
        for day, away, home in (("2026-12-27", "Kilo", "Mike"), ("2026-12-28", "Lima", "Oscar"), ("2026-12-29", "Papa", "Kilo")):
            fx.game("cbb", 9, away, home, day=day, start=f"{day}T20:00:00+00:00", bev=30.0)
        _, page = self.get("/watch")
        _, h3, table = self.section(page, "cbb", "Up next")
        self.assertEqual(self.matchups(table), ["#1 Kilo at #3 Mike", "#2 Lima at #5 Oscar"])
        self.assertTrue(h3.getnext().text_content().startswith("Dec 27 and Dec 28 · "))
        _, h3, table = self.section(page, "cbb", "Recent finals")
        self.assertEqual(self.matchups(table), ["Kilo at Lima", "Mike at November"])
        self.assertTrue(h3.getnext().text_content().startswith("Dec 21 and Dec 22 · "))

    def test_basketball_compares_start_times_as_instants(self):
        _basketball(self.fx)  # Cutoff 00:35 UTC on Nov 29, 7:35 PM Eastern on Nov 28.
        # 8:00 PM Eastern written with its offset sorts before the cutoff as text but starts after it.
        self.fx.game("cbb", 4, "Kilo", "Lima", day="2026-11-28", start="2026-11-28T20:00:00-05:00", bev=50.0)
        self.fx.game("cbb", 4, "Mike", "Papa", day="2026-11-28", start="2026-11-29T00:00:00.000Z", bev=40.0)  # Under way.
        _, page = self.get("/watch")
        _, _, table = self.section(page, "cbb", "Up next")
        self.assertEqual(self.matchups(table), ["#1 Kilo at #2 Lima"])

    def _guide_page(self, build) -> html.HtmlElement:
        """Render /watch from a fresh fixture that `build` fills."""
        with tempfile.TemporaryDirectory() as tmp:
            fx = _Fixture(Path(tmp))
            build(fx)
            app = fx.app()
            try:
                code, _, body = _wsgi_call(app, "/watch")
            finally:
                app.close()
        self.assertEqual(code, 200)
        return html.fromstring(body.decode())

    @staticmethod
    def _finished_basketball(fx: _Fixture, *, updated_at="2026-04-13T10:00:00+00:00"):
        # The finished season keeps its last LIVE row; FINAL sorts after it and covers the title game.
        fx.sport("cbb", year=2026, checkpoints={"W22": "2026-03-30T10:00:00+00:00", "LIVE": "2026-04-05T10:00:00+00:00",
                                                "FINAL": "2026-04-13T10:00:00+00:00"},
                 updated_at=updated_at, teams=CBB_TEAMS)
        fx.game("cbb", 23, "Kilo", "Lima", day="2026-04-04", start="2026-04-04T22:00:00+00:00", score=(70, 66), aev=60.0,
                neutral=1)
        fx.game("cbb", 23, "Mike", "November", day="2026-04-04", start="2026-04-05T00:30:00+00:00", score=(61, 64),
                aev=50.0, neutral=1)
        fx.game("cbb", 23, "Kilo", "November", day="2026-04-06", start="2026-04-07T01:00:00+00:00", score=(72, 71),
                aev=95.0, neutral=1)

    def test_a_finished_season_keeps_its_last_finals_for_two_weeks(self):
        page = self._guide_page(self._finished_basketball)
        sport, h3, table = self.section(page, "cbb", "Recent finals")
        self.assertEqual(self.matchups(table), ["Kilo vs November", "Kilo vs Lima", "Mike vs November"])
        self.assertTrue(h3.getnext().text_content().startswith("Apr 4 and Apr 6 · "))
        self.assertEqual(sport.xpath("h3[text()='Up next']/following-sibling::p[1]/text()"),
                         ["The 2025–26 season is complete."])
        self.assertEqual(table.xpath("tbody/tr[1]/td/a/@aria-label"), ["Game card: Kilo vs November"])

    def test_a_finished_season_gives_way_to_the_off_season_note(self):
        def build(fx):
            # Football's October update is the database's clock; the April title game is months old.
            _football(fx, updated_at="2026-10-04T12:00:00+00:00", latest="W5")
            fx.game("cfb", 6, "Alpha", "Bravo", start="2026-10-10T16:00:00+00:00", bev=50.0)
            self._finished_basketball(fx)

        page = self._guide_page(build)
        sport, = page.xpath('//section[@aria-labelledby="watch-cbb"]')
        self.assertFalse(sport.xpath(".//table | .//h3"))
        self.assertEqual(sport.xpath(".//p[@class='watch-note']/a/@href"), ["/excitement/aev", "/excitement/bev"])

    def test_a_finished_football_season_leaves_after_its_window(self):
        def build(fx, basketball_update):
            _football(fx, updated_at="2027-01-20T12:00:00+00:00", latest="FINAL")
            fx.game("cfb", 17, "Alpha", "Bravo", start="2027-01-20T00:30:00+00:00", score=(27, 24), aev=88.0, postseason=1)
            _basketball(fx, cutoff=basketball_update)
            fx.game("cbb", 12, "Kilo", "Lima", day="2027-03-01", start="2027-03-01T23:00:00+00:00", bev=50.0)

        # The title game was on Jan 19 Eastern; basketball's later update moves the database's clock.
        last_day = date(2027, 1, 19) + timedelta(days=POSTSEASON_WINDOW_DAYS)
        page = self._guide_page(lambda fx: build(fx, f"{last_day.isoformat()}T12:00:00+00:00"))
        sport, _, table = self.section(page, "cfb", "Recent finals")
        self.assertEqual(self.matchups(table), ["Alpha at Bravo"])
        self.assertEqual(sport.xpath("h3[text()='Up next']/following-sibling::p[1]/text()"),
                         ["The 2026 season is complete."])
        page = self._guide_page(lambda fx: build(fx, f"{(last_day + timedelta(days=1)).isoformat()}T12:00:00+00:00"))
        football, = page.xpath('//section[@aria-labelledby="watch-cfb"]')
        self.assertFalse(football.xpath(".//table"))
        self.assertTrue(football.xpath(".//a[@href='/excitement/aev']"))

    def test_estimated_aev_omits_asterisk_and_footnote(self):
        self._played_slate()
        self.fx.game("cbb", 4, "Oscar", "Papa", day="2026-11-28", start="2026-11-28T17:00:00+00:00", score=(60, 58),
                     aev=40.0, estimated=1)
        _, page = self.get("/watch")
        note = "estimated from the available scoring totals"
        basketball, = page.xpath('//section[@aria-labelledby="watch-cbb"]')
        self.assertNotIn(note, basketball.text_content())
        self.assertNotIn("*", basketball.xpath(".//tbody/tr[2]/td[@class='num']")[0].text_content())
        football, = page.xpath('//section[@aria-labelledby="watch-cfb"]')
        self.assertNotIn(note, football.text_content())

    def test_an_off_season_sport_links_the_all_time_leaders(self):
        _football(self.fx)
        self.fx.game("cfb", 13, "Alpha", "Bravo", start="2026-11-28T17:00:00+00:00", bev=50.0)
        self.fx.sport("cbb", year=2027, checkpoints={"PRESEASON": "2026-10-01T12:00:00+00:00"}, teams=CBB_TEAMS)
        _, page = self.get("/watch")
        sport, = page.xpath('//section[@aria-labelledby="watch-cbb"]')
        self.assertFalse(sport.xpath(".//table"))
        self.assertEqual(sport.xpath(".//p[@class='watch-note']/a/@href"), ["/excitement/aev", "/excitement/bev"])
        football, = page.xpath('//section[@aria-labelledby="watch-cfb"]')
        self.assertEqual(len(football.xpath(".//table")), 1)
        self.assertEqual(football.xpath("h3[text()='Recent finals']/following-sibling::p[1]/text()"), ["No finals yet."])
        # With no scores on the page there is nothing to reveal.
        self.assertFalse(page.xpath("//label[contains(@class,'watch-reveal')]"))
        self.assertNotIn("Scores stay hidden", page.find(".//main").text_content())
        self.assertIn(f"Each list shows at most {LIST_LIMIT} games.", page.find(".//main").text_content())

    def test_a_missing_sport_leaves_the_other_and_no_sport_leaves_a_note(self):
        _basketball(self.fx)
        self.fx.game("cbb", 4, "Kilo", "Lima", day="2026-11-29", start="2026-11-29T19:00:00+00:00", bev=50.0)
        _, page = self.get("/watch")
        self.assertEqual(page.xpath("//section[@class='watch-sport']/@aria-labelledby"), ["watch-cbb"])
        self.assertEqual(page.xpath("//header//a[@href='/watch']/@aria-current"), ["page"])

        with tempfile.TemporaryDirectory() as tmp:
            empty = _Fixture(Path(tmp))
            app = empty.app()
            try:
                code, _, body = _wsgi_call(app, "/watch")
            finally:
                app.close()
        self.assertEqual(code, 200)
        self.assertIn(b'href="/excitement/aev"', body)

    def _played_slate(self):
        _football(self.fx)
        _basketball(self.fx)
        fx = self.fx
        fx.game("cfb", 12, "Alpha", "Bravo", day="2026-11-21", score=(31, 28), aev=71.0)
        fx.game("cfb", 12, "Charlie", "Delta", score=(10, 45), aev=20.5)
        fx.game("cfb", 13, "Echo", "Alpha", start="2026-11-28T17:00:00+00:00", bev=55.0)
        fx.game("cbb", 4, "Kilo", "Lima", day="2026-11-28", start="2026-11-28T19:00:00+00:00", score=(77, 74), aev=66.0)
        fx.game("cbb", 4, "Mike", "Papa", day="2026-11-29", start="2026-11-29T19:00:00+00:00", bev=40.0)

    def test_scores_stay_out_of_visible_markup_until_revealed(self):
        self._played_slate()
        body, page = self.get("/watch")
        scores = {"31–28", "10–45", "77–74"}  # Away first, as the matchup lists them.
        for score in scores:
            self.assertEqual(body.decode().count(score), 1)
        cells = page.xpath("//details[contains(@class,'watch-score')]")
        self.assertEqual(len(cells), 3)
        for cell in cells:
            self.assertNotIn("open", cell.attrib)
            self.assertEqual(cell.xpath("summary/text()"), ["Show"])
            self.assertIn(cell.text_content().removeprefix("Show"), scores)
        # Each toggle names its game, never its result.
        self.assertEqual([c.xpath("summary/@aria-label")[0] for c in cells],
                         ["Show score: Alpha at Bravo", "Show score: Charlie at Delta", "Show score: Kilo at Lima"])
        self.assertEqual(page.xpath("//div[@class='table-scroll']/@role"), ["region"] * 4)
        self.assertEqual(page.xpath("//div[@class='table-scroll']/@aria-label"), [
            "College football: up next", "College football: recent finals",
            "Men’s basketball: up next", "Men’s basketball: recent finals",
        ])
        # The page-wide switch is hidden markup that only the new stylesheet shows.
        reveal, = page.xpath("//label[@class='watch-reveal']")
        self.assertIn("hidden", reveal.attrib)
        self.assertEqual(reveal.xpath("input/@type"), ["checkbox"])
        self.assertTrue(reveal.xpath("ancestor::div[@class='watch-guide']"))
        for cell in cells:
            cell.drop_tree()
        visible = " ".join(page.find(".//main").text_content().split())
        for score in scores:
            self.assertNotIn(score, visible)
        recent = page.xpath("//h3[text()='Recent finals']/following-sibling::div[1]//tbody/tr")
        for row in recent:
            self.assertFalse(row.xpath(".//abbr | .//strong | .//*[contains(@class,'home-game-score')]"))
            self.assertNotRegex(row.text_content(), r"#\d")  # Post-game ranks would hint at results.

    def test_links_are_clean_and_bytes_repeat(self):
        self._played_slate()
        body, page = self.get("/watch")
        again, _ = self.get("/watch")
        self.assertEqual(body, again)
        hrefs = page.xpath("//a/@href")
        self.assertFalse([h for h in hrefs if re.search(r"\.html(?:$|[?#])", h)])
        self.assertIn("/cfb/teams/alpha/2026", hrefs)
        self.assertIn("/cbb/teams/kilo/2027", hrefs)
        self.assertTrue([h for h in hrefs if re.fullmatch(r"/cfb/picks/2026/game-\d+", h)])
        self.assertEqual(page.xpath("//link[@rel='canonical']/@href"), [PUBLIC_ORIGIN + "/watch"])
        self.assertIn(MARK.replace("program-marks/", "program-marks/48/"), page.xpath("//img/@src"))

    def test_long_slates_are_capped(self):
        _basketball(self.fx)
        for n in range(LIST_LIMIT + 5):
            self.fx.game("cbb", 4, CBB_TEAMS[n % 6], CBB_TEAMS[(n + 1) % 6], day="2026-11-29",
                         start="2026-11-29T19:00:00+00:00", bev=float(n))
        _, page = self.get("/watch")
        _, h3, table = self.section(page, "cbb", "Up next")
        self.assertEqual(len(table.xpath("tbody/tr")), LIST_LIMIT)
        self.assertIn(f"Top {LIST_LIMIT} of {LIST_LIMIT + 5} games by BEV", h3.getnext().text_content())
        self.assertEqual(table.xpath("tbody/tr[1]/td[@class='num']")[0].text_content(), "19.0 (C)")

    def test_root_shows_both_sports_and_the_sport_pages_do_not(self):
        self._played_slate()
        body, page = self.get("/")
        self.assertEqual(body, self.get("/")[0])
        columns, = page.xpath("//div[@class='front-columns']")
        cards = columns.xpath("section")
        self.assertEqual([c.get("id") for c in cards], ["front-cfb", "front-cbb"])
        rows = cards[0].xpath(".//table[@class='front-rankings']/tbody/tr")
        self.assertEqual(
            [(r.xpath("string(td[1])").strip(), r.xpath("string(th[1])").strip(), r.xpath("string(td[5])").strip())
             for r in rows[:3]],
            [("1", "Alpha", "29.00"), ("2", "Bravo", "28.00"), ("3", "Charlie", "27.00")],
        )
        self.assertEqual(" ".join(cards[1].xpath("p[@class='front-edition']")[0].text_content().split()),
                         "2026–27 Division I · Live · Nov 29, 2026")
        self.assertEqual(cards[0].xpath(".//table[@class='front-rankings']//img/@src")[:3],
                         [MARK.replace("program-marks/", "program-marks/48/")] * 3)
        for card, slug in zip(cards, ("cfb", "cbb")):
            hrefs = card.xpath("p[@class='front-links']/a/@href")
            self.assertEqual(hrefs[:2], [f"/{slug}", "/watch"])
        self.assertEqual(page.xpath("//header//a[@href='/watch']/text()"), ["Watch guide"])

        _, football = self.get("/cfb")
        self.assertFalse(football.xpath("//*[contains(@class,'watch-') or contains(@class,'front-')]"))
        _, basketball = self.get("/cbb")
        self.assertFalse(basketball.xpath("//*[contains(@class,'watch-') or contains(@class,'front-')]"))

    def test_root_without_basketball_falls_back_to_football_home(self):
        _football(self.fx)
        _, page = self.get("/")
        self.assertFalse(page.xpath("//div[@class='front-columns']"))
        self.assertTrue(page.xpath("//table[@class='home-rankings']"))

    def test_sitemap_lists_the_guide(self):
        _football(self.fx)
        self._app = self.fx.app()
        code, _, body = _wsgi_call(self._app, "/sitemap.xml")
        self.assertEqual(code, 200)
        self.assertIn(f"<loc>{PUBLIC_ORIGIN}/watch</loc>".encode(), body)


if __name__ == "__main__":
    unittest.main()
