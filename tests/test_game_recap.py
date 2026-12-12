"""The card tells the result and keeps the estimate at its original precision."""
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless

from lxml import html
from PIL import Image

from tests.test_movers_and_remaining import _make_db, _seed_sport
from tests.test_web_site import CHROME, _measure_local_page
from web.card_image import preview_png
from web.export_card_images import build_card_previews
from web.forecast_cards import card_fields, forecast_game
from web.render_excitement import pick_card_html


class GameRecapTests(TestCase):
    def setUp(self):
        self.con = _make_db()
        self.addCleanup(self.con.close)
        for sport in ("cfb", "cbb"):
            _, season = _seed_sport(self.con, sport, 2027)
            self.con.execute("""
                INSERT INTO games(archive_game_id,season_id,week,away_school,home_school,neutral_site,
                    home_handicap,status,away_score,home_score,away_cors_delta,home_cors_delta,
                    bev,bev_basis,aev,aev_evidence,game_date)
                VALUES (57,?,3,'A & M','Home',1,'-3.60','final',78,71,1.2376,-1.1199,
                        87.3,'Pregame',0.0,'Play-by-play','2026-11-24')
            """, (season,))

    def render(self, sport="cbb", **updates):
        game = dict(forecast_game(self.con, sport, 2027, 57))
        game.update(updates)
        path = f"/{sport}/picks/2027/game-57"
        row = card_fields(self.con, game, path)
        return html.fromstring(pick_card_html(self.con, path, row, result=game))

    def test_preview_assets_cover_unpriced_and_early_finals(self):
        # Neither of these marks nor the BEV occurs in a priced game.
        self.con.execute("UPDATE games SET home_handicap=NULL")
        self.con.execute("UPDATE seasons SET is_ranked=0 WHERE year=2027 AND sport_id="
                         "(SELECT sport_id FROM sports WHERE slug='cfb')")
        self.con.execute("UPDATE games SET archive_game_id=NULL,excitement_source_game='8',bev=NULL "
                         "WHERE season_id IN (SELECT season_id FROM seasons WHERE NOT is_ranked)")
        self.con.execute("INSERT INTO school_marks SELECT sport_id, 'Home', '/'||slug||'.png' FROM sports")
        with TemporaryDirectory() as directory:
            assets = Path(directory).resolve()
            for sport in ("cfb", "cbb"):
                Image.new("RGBA", (10, 10), "red").save(assets / f"{sport}.png")
            build_card_previews(self.con, assets)
        for sport, number, early, center in (("cbb", 57, False, 40), ("cfb", 8, True, 60)):
            with self.subTest(sport=sport):
                game = forecast_game(self.con, sport, 2027, number, early=early)
                bev = f'{game["bev"]:.1f}' if game["bev"] is not None else None
                data = preview_png(self.con, sport, game["home_mark"], bev)
                self.assertIsNotNone(data)
                with Image.open(BytesIO(data)) as preview:
                    self.assertEqual(preview.size, (120, 120))
                    self.assertEqual(preview.getpixel((60, center)), (255, 0, 0, 255))
                    self.assertEqual(preview.getpixel((0, 119))[3], 0 if early else 255)

        # Older exports may only have a standalone mark for this score.
        self.con.execute("UPDATE card_preview_marks SET top_rows=NULL WHERE path='/cbb.png'")
        fallback = preview_png(self.con, "cbb", None, "87.3")
        self.assertIsNotNone(fallback)
        self.assertEqual(preview_png(self.con, "cbb", "/cbb.png", "87.3"), fallback)

    def test_upset_orientation_signed_impact_and_social_preview(self):
        doc = self.render(impact_provisional=1)
        self.assertEqual(doc.xpath('//td[@class="score"]/text()'), ["78", "71"])
        self.assertEqual(doc.xpath('//th[@class="impact-label"]/text()'), ["Live CORS impact"])
        self.assertEqual(doc.xpath('//td[starts-with(@class,"impact")]/text()'), ["+1.24", "-1.12"])
        self.assertIn("next weekly update", doc.xpath('string(//p[@class="impact-note"])'))
        self.assertEqual(doc.xpath('string(//span[@class="outcome"])'),
                         "A & M won by 7, 10.60 points better than expected.")
        self.assertEqual(doc.xpath('string(//span[@class="estimate-label"])'), "Pregame CORS estimate")
        self.assertEqual(doc.xpath('string(//p[@class="edition"]/@data-image-edition)'),
                         "MBB · Nov 24, 2026 · Neutral site · Final")
        self.assertEqual(doc.xpath('string(//p[@class="pick"]/strong)'), "Home by 3.60 · 64% to win")
        title = doc.xpath('string(//meta[@property="og:title"]/@content)')
        self.assertTrue(title.startswith("Final · A & M 78, Home 71 · Pregame CORS estimate · Home by 3.60"))
        self.assertEqual(doc.xpath('string(//meta[@name="twitter:title"]/@content)'), title)
        self.assertIn("Live CORS impact · A & M +1.24, Home -1.12",
                      doc.xpath('string(//meta[@property="og:description"]/@content)'))
        self.assertEqual(doc.xpath('//meta[@property="og:image"]/@content'),
                         ["https://sportsrank.top/cbb/picks/2027/game-57/preview.png"])

    def test_final_metrics_are_separately_labeled_and_independent(self):
        doc = self.render()
        self.assertEqual(doc.xpath('//p[@class="game-excitement"]/span/@class'), ["bev", "aev"])
        self.assertEqual(doc.xpath('//p[@class="game-excitement"]/span/strong/text()'), ["87.3 (A+)", "0.0 (F)"])
        self.assertEqual(doc.xpath('//span[@class="aev"]/strong/@title'), ["Play-by-play"])
        for missing, remaining in (("bev", "aev"), ("aev", "bev")):
            doc = self.render(**{missing: None})
            self.assertEqual(doc.xpath('//p[@class="game-excitement"]/span/@class'), [remaining])
            self.assertTrue(doc.xpath(f'//meta[@name="sportsrank:{remaining}"]'))
            self.assertFalse(doc.xpath(f'//meta[@name="sportsrank:{missing}"]'))
        self.assertFalse(self.render(bev=None, aev=None).xpath('//p[@class="game-excitement"]'))

    @skipUnless(CHROME, "Chromium is required to measure the mobile recap")
    def test_phone_labels_and_grades_stay_on_two_distinct_rows(self):
        doc = self.render(away_school="Washington University (St. Louis)", away_score=118, home_score=100,
                          impact_provisional=1, bev=100.0, aev=100.0)
        for script in doc.xpath('//script[@src]'):
            script.drop_tree()
        for css in doc.xpath('//link[@rel="stylesheet"]'):
            path = css.get("href").partition("?")[0].lstrip("/")
            css.set("href", (Path(__file__).resolve().parents[1] / "website" / path).as_uri())
        doc.find("body").append(html.fragment_fromstring("""<script>
            const [appeal, drama] = [...document.querySelectorAll(".game-excitement > span")]
              .map(item => item.getBoundingClientRect());
            document.body.textContent = JSON.stringify({
              separate: appeal.bottom <= drama.top,
              singleLines: appeal.height < 32 && drama.height < 32,
              withinViewport: document.documentElement.scrollWidth <= innerWidth
            });
        </script>"""))
        with TemporaryDirectory() as temp:
            page = Path(temp) / "card.html"
            page.write_text("<!doctype html>" + html.tostring(doc, encoding="unicode"))
            for width in (320, 390):
                self.assertEqual(_measure_local_page(page, Path(temp) / "profile", f"{width},800", "--hide-scrollbars"),
                                 dict(separate=True, singleLines=True, withinViewport=True))

    def test_scores_do_not_invent_absent_impact_or_hide_a_real_zero(self):
        doc = self.render(away_cors_delta=None, home_cors_delta=None)
        self.assertFalse(doc.xpath('//*[@class="impact-label" or @class="impact-note"]'))
        self.assertEqual(doc.xpath('//td[@class="score"]/text()'), ["78", "71"])
        doc = self.render(away_cors_delta=None, home_cors_delta=0)
        self.assertEqual(doc.xpath('//td[@class="impact"]/text()'), ["—", "0.00"])
        self.assertNotIn("Live", doc.xpath("string(//main)"))

    def test_away_favorite_pickem_tie_and_corrections(self):
        for line, away, home, note in (
            ("4.50", 14, 21, "Home won by 7, 11.50 points better than expected."),
            ("4.50", 14, 11, "A & M won by 3, 1.50 points short of the estimate."),
            ("-4.00", 14, 17, "Home won by 3, 1.00 point short of the estimate."),
            ("-4.00", 14, 18, "Home won by 4, matching the estimate."),
            ("0.00", 7, 0, "A & M won by 7."),
            ("-4.00", 0, 0, "The game ended in a tie."),
        ):
            with self.subTest(line=line, away=away, home=home):
                doc = self.render("cfb", home_handicap=line, away_score=away, home_score=home)
                self.assertEqual(doc.xpath('//td[@class="score"]/text()'), [str(away), str(home)])
                self.assertEqual(doc.xpath('string(//span[@class="outcome"])'), note)
                prediction = doc.xpath('string(//p[@class="pick"]/strong)')
                self.assertIn({"4.50": "Home to lose by 4.50", "-4.00": "Home by 4.00",
                               "0.00": "Pick’em"}[line], prediction)

    def test_missing_spread_leaves_a_real_final_without_a_fictional_pick(self):
        self.con.execute("UPDATE games SET home_handicap=NULL")
        for sport in ("cfb", "cbb"):
            doc = self.render(sport)
            self.assertEqual(doc.xpath('//td[@class="score"]/text()'), ["78", "71"])
            self.assertIn("No pregame CORS spread", doc.xpath('string(//span[@class="outcome"])'))
            self.assertIn("A & M won by 7", doc.xpath('string(//p[@class="pick"]/strong)'))
            self.assertFalse(doc.xpath('//p[@class="pick-history"]'))
            for text in ("Pick’em", "0.00 to win", "Pregame CORS estimate", "Archived CORS pick"):
                self.assertNotIn(text, doc.text_content())
            self.assertEqual(doc.xpath('//p[@class="game-excitement"]/span/@class'), ["bev", "aev"])
        self.con.execute("UPDATE games SET away_score=NULL")
        self.assertIsNone(forecast_game(self.con, "cbb", 2027, 57))
        self.con.execute("UPDATE games SET away_score=10, status='cancelled'")
        self.assertIsNone(forecast_game(self.con, "cfb", 2027, 57))

    def test_cancellation_or_incomplete_result_never_grades_a_game(self):
        for state in (dict(status="scheduled"), dict(status="cancelled"), dict(away_score=None), dict(home_score=None)):
            with self.subTest(state=state):
                doc = self.render(**state)
                self.assertFalse(doc.xpath('//*[@class="score" or @class="impact-label" or @class="outcome"]'))
                self.assertFalse(doc.xpath('//meta[@name="sportsrank:aev"]'))
                self.assertNotIn("Final", doc.xpath('string(//title)'))
                self.assertEqual("Cancelled" in doc.xpath("string(//main)"), state.get("status") == "cancelled")
                self.assertTrue(doc.xpath('//a[@id="game-link" and @href]'))
                self.assertTrue(doc.xpath('//button[@id="save-card" and @hidden]'))
                self.assertTrue(doc.xpath('//button[@id="share-card" and @hidden]'))
