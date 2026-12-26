"""Only an active basketball team-season snapshot offers a team image, drawn from facts the page shows."""

from pathlib import Path
import shutil
import subprocess
import unittest

from lxml import html

from tests.archive_site import ASSETS, asset_url
from tests.test_bubble_watch import _Case
from tests.test_movers_and_remaining import _make_db, _seed_cp, _seed_sport
from tests.test_team_outlook import _page
from web.export_db import _store_asset_hashes
from web.legacy import PUBLIC_ORIGIN
from web.render import render_program_history, render_program_season

ACTIONS = (
    f'<div class="share-actions"><a id="team-link" href="{PUBLIC_ORIGIN}/cbb/teams/alpha/2027">Team link</a>'
    '<button type="button" id="share-card" hidden>Share image</button>'
    '<button type="button" id="save-card" hidden>Save image</button>'
    '<span id="share-status" role="status"></span></div>'
)
# XPath equivalents of the selectors website/cbb/assets/team-card.js reads.
SNAPSHOT = '//section[@class="season-snapshot"]'
READS = {
    "school": '//h1//span[@class="team-title"]/@data-program',
    "rank": SNAPSHOT + '//div[@class="trend-rank"]/strong/text()',
    "rating": SNAPSHOT + '//div[@class="trend-rating"]/strong/text()',
    "record": SNAPSHOT + '//div[@class="season-stats"]/div[last()]/strong/text()',
    "projected": '//*[@id="projected-season-record"]//strong/text()',
}


def _card_meta(page):
    return {tag.get("name").removeprefix("sportsrank:"): tag.get("content")
            for tag in page.xpath('//head/meta[starts-with(@name, "sportsrank:")]')}


class TeamCardPageTests(unittest.TestCase):
    def setUp(self):
        self.db = _make_db()
        self.addCleanup(self.db.close)
        sid, self.season = _seed_sport(self.db, "cbb", 2027)
        _seed_cp(self.db, sid, self.season, "W0", "Preseason", 0, [
            ("Alpha", 25, "1.00", "0–0", "East"), ("Charlie", 30, "0.50", "0–0", "West"),
        ])
        self.ids = _seed_cp(self.db, sid, self.season, "LIVE", "Live", 9990, [
            ("Alpha", 5, "7.00", "19–5", "East"), ("Bravo", 8, "7.00", "17–7", "East"),
        ])
        self.db.execute(
            "INSERT INTO games(season_id,week,home_school,away_school,home_program_id,away_program_id,"
            "neutral_site,home_handicap,postseason,status) VALUES (?,9,'Alpha','Bravo',?,?,0,'-2.5',0,'scheduled')",
            (self.season, self.ids["Alpha"], self.ids["Bravo"]),
        )

    def page(self, sport="cbb", slug="alpha", year=2027):
        return html.fromstring(render_program_season(self.db, sport, slug, year))

    def assertNoCard(self, page):
        self.assertFalse(page.xpath('//*[@id="team-link"] | //*[@class="share-actions"]'))
        self.assertFalse(page.xpath('//script[contains(@src, "team-card.js") or contains(@src, "spread-card.js")]'))
        self.assertEqual(_card_meta(page), {})

    def test_active_snapshot_offers_canonical_link_and_loads_card_after_library(self):
        page = self.page()
        actions, = page.xpath('//div[@class="share-actions"]')
        self.assertEqual(html.tostring(actions, encoding="unicode"), ACTIONS)
        self.assertEqual(actions.getprevious().get("class"), "season-snapshot")
        self.assertEqual(_card_meta(page), {
            "season": "2026–27", "conference": "East", "as-of": "Live ranking · Nov 30, 2026",
        })
        scripts = page.xpath("//head/script[@src]")
        self.assertEqual([s.get("src") for s in scripts], ["/cfb/assets/spread-card.js", "/cbb/assets/team-card.js?v=1", "/cfb/assets/my-teams.js"])
        self.assertTrue(all(s.get("defer") is not None for s in scripts))
        self.assertEqual(page.xpath('//head/link[@rel="stylesheet"]/@href'),
                         ["/cfb/assets/record-book.css", "/cfb/assets/spread-card.css"])
        facts = {name: page.xpath(path) for name, path in READS.items()}
        self.assertEqual(facts, {
            "school": ["Alpha"], "rank": ["#5"], "rating": ["7.00"], "record": ["19–5"],
            "projected": page.xpath('//*[@id="projected-season-record"]/strong/text()'),
        })
        self.assertRegex(facts["projected"][0], r"^\d+\.\d–\d+\.\d$")

    def test_exported_digests_version_every_card_asset(self):
        _store_asset_hashes(self.db, ASSETS)
        page = self.page()
        self.assertEqual(page.xpath("//head/script/@src"),
                         [asset_url("/cfb/assets/spread-card.js"), asset_url("/cbb/assets/team-card.js"),
                          asset_url("/cfb/assets/my-teams.js")])
        self.assertIn(asset_url("/cfb/assets/spread-card.css"), page.xpath('//head/link/@href'))

    def test_date_follows_the_ranking_when_a_schedule_update_is_newer(self):
        self.db.execute("UPDATE checkpoints SET cutoff_utc='2026-11-24T11:00:00+00:00' WHERE code='LIVE'")
        self.assertEqual(_card_meta(self.page())["as-of"], "Live ranking · Nov 24, 2026")

    @unittest.skipUnless(shutil.which("node"), "Node.js exercises the image download")
    def test_team_download_includes_available_facts_and_survives_message_crops(self):
        subprocess.run(["node", Path(__file__).with_name("team_card_download.cjs")], check=True, timeout=15)

    def test_optional_metadata_is_left_out_rather_than_invented(self):
        self.db.execute("UPDATE rankings SET conference='—'")
        self.db.execute("UPDATE seasons SET updated_at=''")
        self.assertEqual(_card_meta(self.page()), {"season": "2026–27", "as-of": "Live ranking"})

    def test_retired_historical_stale_and_other_pages_have_no_card(self):
        self.assertNoCard(self.page(slug="charlie"))  # Not in the newest ranking, so no snapshot.
        self.assertNoCard(html.fromstring(render_program_history(self.db, "cbb", "alpha")))
        sid, season = _seed_sport(self.db, "cfb", 2026)
        ids = _seed_cp(self.db, sid, season, "W11", "Week 11", 11, [("Army", 64, "0.00", "5-6", "East")])
        self.db.execute("INSERT INTO games(season_id,week,home_school,away_school,home_program_id,neutral_site) "
                        "VALUES (?,12,'Army','Navy',?,1)", (season, ids["Army"]))
        football = self.page("cfb", "army", 2026)
        self.assertTrue(football.xpath(SNAPSHOT))
        self.assertNoCard(football)
        self.db.execute("UPDATE sports SET current_season=2028 WHERE slug='cbb'")
        self.assertNoCard(self.page())
        self.db.execute("UPDATE sports SET current_season=2027 WHERE slug='cbb'")
        self.db.execute("UPDATE seasons SET is_final=1 WHERE season_id=?", (self.season,))
        self.assertNoCard(self.page())


class TeamCardOutlookTests(_Case):
    """The projected field and resume the card reads are where its selectors look."""

    def test_projection_seed_and_resume_resolve_for_the_card(self):
        fx = self.season(count=100)
        fx.game("t33", "t1", 70, 60)
        fx.game("t1", "t100", 70, 60)
        app = fx.app()
        self.addCleanup(app.close)
        for slug, status, seeded, q1 in (("t33", "In", True, "1–0"), ("t100", "Out", False, "0–1")):
            with self.subTest(team=slug):
                page = _page(app, f"/cbb/teams/{slug}/2027")
                self.assertTrue(page.xpath('//*[@id="team-link"]'))
                rows = page.xpath('//section[@class="team-outlook"]//dl/div')
                field = {row.findtext("dt"): row.findtext("dd") for row in rows}
                self.assertEqual(field["Projected NCAA field"], status)
                self.assertEqual("Seed" in field, seeded)
                heads = page.xpath('//table[@class="team-sheet-table"]/thead//th/text()')
                cells = page.xpath('//table[@class="team-sheet-table"]/tbody//td/text()')
                sheet = dict(zip(heads, cells))
                self.assertEqual(sheet["Q1"], q1)
                self.assertRegex(sheet["WAB"], r"^[+-]?\d+\.\d\d$")


if __name__ == "__main__":
    unittest.main()
