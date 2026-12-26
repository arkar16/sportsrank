"""Exercise content-addressed assets, team links and record-book navigation through WSGI."""

from hashlib import sha256
from pathlib import Path
import tempfile
import unittest
from urllib.parse import parse_qs, urlsplit

from lxml import html

from tests.archive_site import ASSETS, app, asset_url, document, get, skip_preview_cards
from tests.test_web_site import _build_fixture_site
from web.app import create_app
from web.export_db import export_database


def request(url, method="GET", *, validator=None, application=None):
    response = {}

    def start(status, headers):
        response.update(code=int(status.split()[0]), headers=dict(headers))

    parts = urlsplit(url)
    environ = {"PATH_INFO": parts.path, "QUERY_STRING": parts.query, "REQUEST_METHOD": method}
    if validator:
        environ["HTTP_IF_NONE_MATCH"] = validator
    response["body"] = b"".join((application or app())(environ, start))
    return response


class WaveZeroTests(unittest.TestCase):
    def test_shared_assets_are_versioned_by_the_bytes_served(self):
        pages = {
            "/": ("record-book.css", "my-teams.js"),
            "/cfb": ("record-book.css", "sort-history.js"),
            "/cfb/2024/final": ("record-book.css", "sort-history.js"),
            "/cbb": ("record-book.css", "sort-history.js"),
            "/cbb/seasons/2026/weeks/1": ("record-book.css", "sort-history.js"),
            "/cfb/teams/arizona": ("record-book.css", "sort-history.js", "spread-card.css", "spread-card.js", "feature-card.js",
                                   "my-teams.js"),
            "/cfb/history/champions": ("record-book.css", "sort-history.js"),
            "/cfb/history/last-place": ("record-book.css", "sort-history.js"),
            "/cbb/history/ncaa-champions": ("record-book.css", "sort-history.js"),
            "/cbb/conferences/acc/2026": ("record-book.css", "sort-history.js"),
            "/cbb/performance": ("record-book.css", "report-pages.css"),
            "/cfb/picks/2026/week-13/air-force-at-new-mexico": ("record-book.css", "spread-card.css", "spread-card.js"),
        }
        for page, assets in pages.items():
            with self.subTest(page=page):
                doc = document(page)
                if page == "/":
                    self.assertCountEqual(doc.xpath('//table[@class="front-rankings"]/@aria-labelledby'),
                                          ["front-cfb-heading", "front-cbb-heading"])
                    self.assertFalse(doc.xpath("//table[@data-sortable]"))
                elif page in ("/cfb", "/cbb"):
                    self.assertTrue(doc.xpath('//table[@data-sortable="rankings"]'))
                references = doc.xpath('//link[@rel="stylesheet"]/@href | //script/@src')
                self.assertCountEqual(references, [asset_url("/cfb/assets/" + name) for name in assets])
        for path in {"/cfb/assets/" + name for names in pages.values() for name in names}:
            with self.subTest(path=path):
                url = asset_url(path)
                digest = urlsplit(url).query.removeprefix("v=")
                self.assertEqual(
                    app()._db().execute("SELECT value FROM meta WHERE key=?", ("asset_hash:" + path,)).fetchone()[0],
                    digest,
                )
                exact = request(url)
                self.assertEqual(exact["code"], 200)
                self.assertEqual(exact["body"], (ASSETS / path.lstrip("/")).read_bytes())
                self.assertEqual(exact["headers"]["Cache-Control"], "public, max-age=31536000, immutable")
                upper = request(path + "?v=" + digest.upper(), "HEAD")
                self.assertEqual(upper["headers"]["Cache-Control"], exact["headers"]["Cache-Control"])
                for bad_url in (path, path + "?v=ffffffff", url + "&v=00000000", path + "?v=7"):
                    ordinary = request(bad_url)
                    self.assertEqual(ordinary["headers"]["Cache-Control"], "public, max-age=86400, s-maxage=604800")
                    self.assertEqual(ordinary["body"], exact["body"])
                cached = request(url, validator=exact["headers"]["ETag"])
                self.assertEqual((cached["code"], cached["body"]), (304, b""))
                self.assertEqual(cached["headers"]["Cache-Control"], exact["headers"]["Cache-Control"])

    def test_reexport_changes_only_the_modified_asset_version(self):
        skip_preview_cards(self)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            site = root / "site"
            _build_fixture_site(site)
            css = site / "cfb/assets/record-book.css"
            db = root / "release.db"

            def versions():
                export_database(site, db)
                release = create_app(db, site)
                try:
                    body = request("/cfb/teams/alabama", application=release)["body"]
                    doc = html.fromstring(body)
                    hrefs = doc.xpath('//link[@rel="stylesheet"]/@href')
                    expected = sha256(css.read_bytes()).hexdigest()[:8]
                    self.assertEqual(hrefs, [f"/cfb/assets/record-book.css?v={expected}", "/cfb/assets/spread-card.css"])
                    # Incomplete legacy asset trees keep their bare fallback URLs.
                    self.assertEqual(
                        doc.xpath("//script/@src"),
                        ["/cfb/assets/spread-card.js", "/cfb/assets/feature-card.js", "/cfb/assets/my-teams.js",
                         "/cfb/assets/sort-history.js"],
                    )
                    return dict(release._db().execute("SELECT key,value FROM meta WHERE key LIKE 'asset_hash:%'"))
                finally:
                    release.close()

            old = versions()
            self.assertEqual(versions(), old)
            css.write_bytes(css.read_bytes() + b"\nth button { color: inherit; }")
            new = versions()
            self.assertEqual({key for key in old if new[key] != old[key]}, {"asset_hash:/cfb/assets/record-book.css"})

    def test_week_and_season_sheets_link_to_the_most_specific_existing_review(self):
        for period in ("2026/w1", "2026"):
            for sheet in ("results", "schedule", "spreads"):
                with self.subTest(period=period, sheet=sheet):
                    doc = document(f"/cfb/{period}/{sheet}")
                    row, = doc.xpath('//tbody/tr[td/a[normalize-space(.)="Northern Arizona"]]')
                    self.assertEqual(row.xpath('.//a[normalize-space(.)="Northern Arizona"]/@href'), ["/cfb/teams/northern-arizona"])
                    self.assertEqual(row.xpath('.//a[normalize-space(.)="Arizona"]/@href'), ["/cfb/teams/arizona/2026"])
                    self.assertTrue(doc.xpath('//td/span[@data-school and normalize-space(.)="Merrimack"]'))
        get("/cfb/teams/northern-arizona/2026", expected=404)
        self.assertIn("Season history", document("/cfb/teams/northern-arizona").text_content())
        oregon = "/cfb/teams/oregon/2024"
        self.assertIn(oregon, document("/cfb/2024/final").xpath("//tbody//a/@href"))
        boise = "/cfb/teams/boise-state/2024"
        self.assertIn(boise, document(oregon).xpath("//tbody//a/@href"))
        get(boise)

    def test_navigation_presets_and_filtered_game_table(self):
        for sport, year, conf in (("cfb", 2026, "sec"), ("cbb", 2027, "acc")):
            with self.subTest(sport=sport):
                links = document(f"/{sport}/conferences/{conf}/{year}").xpath("//main//a/@href")
                self.assertIn(f"/{sport}/simulator?conf={conf}", links)
                games = f"/{sport}/games"
                doc = document(games + "?scope=current&metric=swing&limit=50")
                self.assertFalse(doc.xpath('//a[starts-with(@href, "/api/v1")]'))
                nav = {a.text: a.get("href") for a in doc.xpath('//nav[@aria-label="Game filters and data"]/a')}
                self.assertEqual(nav["Current season"], games + "?scope=current")
                self.assertEqual(nav["2000–2025"], games + "?era=2000-2025")
                self.assertEqual(parse_qs(urlsplit(nav["Exclude entrants"]).query), {
                    "exclude_entrants": ["1"], "scope": ["current"], "metric": ["swing"], "limit": ["50"],
                })
                table = doc.xpath('//section[@id="swing"]//tbody/tr')
                self.assertEqual(len(table), 50)
                expected = app()._db().execute(
                    "SELECT swing,pick_path,archive_game_id FROM game_impact JOIN games USING(game_id) "
                    "JOIN sports USING(sport_id) WHERE slug=? AND year=current_season AND swing IS NOT NULL "
                    "ORDER BY swing DESC,game_id LIMIT 50", (sport,),
                )
                for row, (swing, pick, archive_id) in zip(table, expected, strict=True):
                    self.assertEqual(row[2][0].get("href"), pick or f"/{sport}/picks/{year}/game-{archive_id}")
                    self.assertEqual(row[3].text, f"{swing:.4f}")

    def test_release_serves_html_and_excludes_machine_readable_downloads(self):
        blobs = {r[0] for r in app()._db().execute("SELECT path FROM blobs")}
        self.assertEqual(blobs, {"/cfb/years/history/CORS_NC_FBS_CFB.source.txt",
                                 "/cfb/years/history/CORS_WT_FBS_CFB.source.txt"})
        for path in ("/api/v1", "/api/v1/", "/api/v1/cfb/rankings/current", "/api/v1/cbb/games/impact?format=csv",
                     "/cfb/performance/market-lines.json", "/cfb/performance/seasons.csv", "/cbb/performance/seasons.csv",
                     "/cfb/performance/2025/report.json", "/cfb/performance/2025/games.csv", "/cbb/performance/2025/report.json",
                     "/cbb/seasons/2026/progression.json", "/cfb/years/2025/excitement/bev-v1.json",
                     "/cbb/seasons/2026/excitement/bev-v1.csv", "/cbb/excitement/leaders-v1.json",
                     "/cbb/excitement/baselines-v1.csv", "/cfb/assets/program-marks/manifest.json"):
            with self.subTest(path=path):
                get(path, expected=404)
        for page in ("/cfb/performance", "/cbb/performance", "/cfb/performance/2025", "/cbb/performance/2025",
                     "/cbb/seasons/2026/progression", "/cfb/2025/excitement", "/cbb/seasons/2026/excitement"):
            with self.subTest(page=page):
                links = document(page).xpath("//a/@href")
                self.assertFalse(any(urlsplit(url).path.lower().endswith((".json", ".csv")) for url in links))
