"""Exercise the public API, content-addressed assets and team links through WSGI."""

import csv
from hashlib import sha256
import io
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import parse_qs, urlsplit

from lxml import html

from tests.archive_site import ASSETS, ROOT, app, asset_url, document, get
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
            "/cfb/teams/arizona": ("record-book.css", "sort-history.js"),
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
                    href, = doc.xpath('//link[@rel="stylesheet"]/@href')
                    expected = sha256(css.read_bytes()).hexdigest()[:8]
                    self.assertEqual(href, f"/cfb/assets/record-book.css?v={expected}")
                    # Incomplete legacy asset trees keep their bare fallback URLs.
                    self.assertEqual(doc.xpath("//script/@src"), ["/cfb/assets/sort-history.js"])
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

    def test_navigation_presets_and_filtered_download_match_the_public_table(self):
        for sport, year, conf in (("cfb", 2026, "sec"), ("cbb", 2027, "acc")):
            with self.subTest(sport=sport):
                links = document(f"/{sport}/conferences/{conf}/{year}").xpath("//main//a/@href")
                self.assertIn(f"/{sport}/simulator?conf={conf}", links)
                games = f"/{sport}/games"
                doc = document(games + "?scope=current&metric=swing&limit=50")
                self.assertIn("/api/v1", doc.xpath("//footer//a/@href"))
                nav = {a.text: a.get("href") for a in doc.xpath('//nav[@aria-label="Game filters and data"]/a')}
                self.assertEqual(nav["Current season"], games + "?scope=current")
                self.assertEqual(nav["2000–2025"], games + "?era=2000-2025")
                self.assertEqual(parse_qs(urlsplit(nav["Exclude entrants"]).query)["exclude_entrants"], ["1"])
                api = json.loads(get(nav["API (JSON)"]))
                table = doc.xpath('//section[@id="swing"]//tbody/tr')
                self.assertEqual(len(table), len(api["games"]))
                self.assertEqual(len(table), 50)
                for row, game in zip(table, api["games"], strict=True):
                    self.assertEqual(row[2][0].get("href"), game["url"])
                    self.assertEqual(row[3].text, f'{game["value"]:.4f}')


class PublicApiTests(unittest.TestCase):
    def table(self, url, key):
        response = request(url)
        self.assertEqual(response["code"], 200)
        self.assertEqual(response["headers"]["Content-Type"], "application/json; charset=utf-8")
        self.assertEqual(response["headers"]["Access-Control-Allow-Origin"], "*")
        data = json.loads(response["body"])
        separator = "&" if "?" in url else "?"
        response = request(url + separator + "format=csv")
        self.assertEqual(response["code"], 200)
        self.assertEqual(response["headers"]["Content-Type"], "text/csv; charset=utf-8")
        self.assertEqual(response["headers"]["Access-Control-Allow-Origin"], "*")
        reader = csv.DictReader(io.StringIO(response["body"].decode("utf-8")))
        self.assertTrue(reader.fieldnames)
        metadata = {k: v for k, v in data.items() if k != key}
        expected = [{k: "" if v is None else str(v) for k, v in (metadata | row).items()} for row in data[key]]
        self.assertEqual(list(reader), expected)
        return data

    def test_documented_examples_and_transport(self):
        index = "/api/v1"
        self.assertEqual(request(index)["headers"]["Content-Type"], "text/html; charset=utf-8")
        doc = document(index)
        self.assertEqual(doc.xpath("//h1/text()"), ["SportsRank public API"])
        self.assertFalse(any(".html" in href for href in doc.xpath("//a/@href")))
        examples = doc.xpath('//main//a[starts-with(@href, "/api/v1/")]/@href')
        for endpoint in ("rankings/current", "seasons/[0-9]{4}", "teams/[a-z0-9-]+", "matchup", "games/impact"):
            self.assertTrue(any(re.fullmatch("/api/v1/(cfb|cbb)/" + endpoint, urlsplit(u).path) for u in examples))
        for url in [index, *examples]:
            with self.subTest(url=url):
                res = request(url)
                self.assertEqual(res["code"], 200)
                headers = res["headers"]
                self.assertEqual(headers["Access-Control-Allow-Origin"], "*")
                self.assertEqual(int(headers["Content-Length"]), len(res["body"]))
                head = request(url, "HEAD")
                self.assertEqual((head["code"], head["body"], head["headers"]), (200, b"", headers))
                cached = request(url, "HEAD", validator=headers["ETag"])
                self.assertEqual((cached["code"], cached["body"]), (304, b""))
                for key in ("ETag", "Cache-Control", "Access-Control-Allow-Origin"):
                    self.assertEqual(cached["headers"][key], headers[key])
                post = request(url, "POST")
                self.assertEqual(post["code"], 405)
                self.assertEqual(post["headers"]["Allow"], "GET, HEAD")
                self.assertTrue(json.loads(post["body"])["error"])

    def test_current_rankings_preserve_national_order_and_filter_before_limit(self):
        for sport, conf in (("cfb", "Big Ten"), ("cbb", "ACC")):
            base = f"/api/v1/{sport}/rankings/current"
            with self.subTest(sport=sport):
                data = self.table(base, "rankings")
                self.assertEqual(data["sport"], sport)
                season = self.table(f"/api/v1/{sport}/seasons/{data['season']}", "rankings")
                self.assertEqual(data, season)
                ranks = [r["rank"] for r in data["rankings"]]
                self.assertEqual(ranks, sorted(ranks))
                slug = conf.lower().replace(" ", "-")
                filtered = self.table(base + f"?conference={slug}&limit=3", "rankings")
                expected = [r for r in data["rankings"] if r["conference"] == conf][:3]
                self.assertEqual(len(expected), 3)
                self.assertEqual(filtered["rankings"], expected)
                self.assertEqual(self.table(base + "?conference=no-such-conference", "rankings")["rankings"], [])
                csv_header = get(base + "?conference=no-such-conference&format=csv").decode().splitlines()
                self.assertEqual(csv_header, ["sport,season,checkpoint,rank,slug,team,rating,record,conference,mov,sos"])

    def test_requested_checkpoint_and_basketball_preseason(self):
        for checkpoint, team, rating in (
            ("preseason", "Georgia", 28.01), ("w0", "Georgia", 28.02),
            ("w1", "Alabama", 32.09), ("final", "Ohio State", 32.22),
        ):
            url = "/api/v1/cfb/seasons/2024?checkpoint=" + checkpoint
            data = self.table(url, "rankings")
            self.assertEqual(data["checkpoint"], checkpoint)
            leader = data["rankings"][0]
            self.assertEqual((leader["rank"], leader["team"], leader["rating"]), (1, team, rating))
        base = "/api/v1/cbb/seasons/2026?conference=acc&checkpoint="
        preseason = self.table(base + "preseason", "rankings")
        self.assertEqual(preseason, json.loads(get(base + "w0")))
        self.assertEqual(preseason["rankings"][0]["team"], "Duke")
        self.assertTrue(all(r["conference"] == "ACC" for r in preseason["rankings"]))

    def test_program_history_includes_only_ranked_seasons_and_latest_or_final_rows(self):
        for sport, slug in (("cfb", "northern-arizona"), ("cfb", "alabama"), ("cbb", "72")):
            with self.subTest(sport=sport, team=slug):
                data = self.table(f"/api/v1/{sport}/teams/{slug}", "history")
                self.assertEqual(set(data), {"sport", "team", "slug", "mark_path", "history"})
                self.assertEqual((data["sport"], data["slug"]), (sport, slug))
                history = data["history"]
                seasons = [r["season"] for r in history]
                db_years = app()._db().execute(
                    "SELECT DISTINCT s.year FROM programs p JOIN rankings r USING(program_id) "
                    "JOIN checkpoints c USING(checkpoint_id) JOIN seasons s USING(season_id) "
                    "JOIN sports sport ON sport.sport_id=p.sport_id WHERE sport.slug=? AND p.slug=? ORDER BY s.year DESC",
                    (sport, slug),
                )
                self.assertEqual(seasons, [r[0] for r in db_years])
                if slug == "northern-arizona":
                    self.assertLess(max(seasons), 2026)
                for item in (history[0], history[-1]):
                    rankings = json.loads(get(f"/api/v1/{sport}/seasons/{item['season']}"))["rankings"]
                    rank = next(r for r in rankings if r["slug"] == slug)
                    for field in ("rank", "record", "rating", "conference"):
                        self.assertEqual(item[field], rank[field])
                    self.assertLessEqual(item["best_rank"], item["rank"])
                    self.assertEqual(item["final_rank"], item["rank"] if item["checkpoint"] == "final" else None)

    def test_matchup_venue_and_price_follow_archived_host_and_season(self):
        from cfb.win_probability import win_probability

        for sport, year_a, a, year_b, b in (
            ("cbb", 2026, "72", 2026, "200"), ("cbb", 2025, "72", 2026, "200"),
            ("cfb", 2019, "lsu", 2020, "alabama"), ("cfb", 2024, "oregon", 2024, "boise-state"),
        ):
            base = f"/api/v1/{sport}/matchup?a={a}&year_a={year_a}&b={b}&year_b={year_b}"
            db = app()._db()
            current = db.execute("SELECT current_season FROM sports WHERE slug=?", (sport,)).fetchone()[0]
            venue_year = year_a if year_a == year_b else current
            league = db.execute(
                "SELECT s.home_advantage FROM seasons s JOIN sports t USING(sport_id) WHERE t.slug=? AND year=?",
                (sport, venue_year),
            ).fetchone()[0]
            courts = dict(db.execute(
                "SELECT p.slug,c.points FROM home_courts c JOIN programs p USING(program_id) "
                "JOIN seasons s USING(season_id) JOIN sports t ON t.sport_id=p.sport_id WHERE t.slug=? AND year=?",
                (sport, venue_year),
            ))
            for site, adjustment in (("home", courts.get(a, league)), ("away", -courts.get(b, league)), ("neutral", 0)):
                with self.subTest(sport=sport, site=site):
                    data = json.loads(get(base + "&site=" + site))
                    first, second = data["a"], data["b"]
                    self.assertEqual((first["slug"], first["season"], second["slug"], second["season"]), (a, year_a, b, year_b))
                    self.assertEqual(data["venue_year"], None if site == "neutral" else venue_year)
                    self.assertAlmostEqual(data["venue_adjustment"], adjustment)
                    margin = first["rating"] - second["rating"] + adjustment
                    self.assertAlmostEqual(data["margin_a"], margin)
                    p = win_probability(margin, sport="football" if sport == "cfb" else "basketball")
                    self.assertAlmostEqual(data["win_probability_a"], p)
                    self.assertAlmostEqual(data["win_probability_b"], 1 - p)
                    scale = 14 if sport == "cfb" else 6
                    bev = 60 * math.exp(-(first["rank"] + second["rank"] - 2) / 100) + 40 * math.exp(-((margin / scale) ** 2))
                    self.assertAlmostEqual(data["bev"], bev)

    def test_impact_measures_match_archived_results_and_exclude_entrants(self):
        first_games = {
            "best": {"Clemson", "Ohio State"}, "worst": {"Northern Illinois", "Notre Dame"},
            "non_fbs": {"Virginia Tech", "James Madison"}, "upset": {"Kansas", "Texas"},
            "marquee": {"Ohio State", "Clemson"},
        }
        for metric in (*first_games, "swing"):
            base = "/api/v1/cfb/games/impact?era=2000-2025&metric=" + metric
            games = self.table(base, "games")["games"]
            self.assertEqual(len(games), 25)
            self.assertEqual([r["value"] for r in games], sorted((r["value"] for r in games), reverse=True))
            self.assertTrue(all(2000 <= r["season"] <= 2025 for r in games))
            first = games[0]
            if metric in first_games:
                self.assertEqual({first["away_team"], first["home_team"]}, first_games[metric])
            if metric == "swing":
                for game in games:
                    self.assertEqual(game["value"], max(abs(game["away_cors_delta"] or 0), abs(game["home_cors_delta"] or 0)))
        base = "/api/v1/cfb/games/impact?season=2018&team=liberty"
        self.assertTrue(self.table(base, "games")["games"])
        self.assertEqual(self.table(base + "&exclude_entrants=1", "games")["games"], [])
        base = "/api/v1/cbb/games/impact?metric=marquee&scope=current&limit=100&conference=acc&team=72"
        games = self.table(base, "games")["games"]
        self.assertTrue(games)
        for game in games:
            self.assertEqual(game["season"], 2027)
            self.assertIn("Duke", (game["home_team"], game["away_team"]))
            self.assertEqual(game["value"], game["home_rating"] + game["away_rating"])
        self.assertEqual(len(self.table("/api/v1/cfb/games/impact?limit=100", "games")["games"]), 100)

    def test_cache_lifetimes_and_representation_specific_etags(self):
        live = request("/api/v1/cfb/rankings/current")
        live_cc = live["headers"]["Cache-Control"]
        closed_cc = request("/api/v1/cfb/seasons/2024")["headers"]["Cache-Control"]

        def age(value):
            return int(next(item.strip()[8:] for item in value.split(",") if item.strip().startswith("max-age=")))

        self.assertGreater(age(closed_cc), age(live_cc))
        for url, expected in (
            ("/api/v1/cfb/teams/arizona", live_cc), ("/api/v1/cfb/seasons/2026", live_cc),
            ("/api/v1/cfb/games/impact?scope=current", live_cc), ("/api/v1/cfb/games/impact?season=2026", live_cc),
            ("/api/v1/cfb/games/impact?season=2020", closed_cc),
            ("/api/v1/cfb/matchup?a=lsu&year_a=2019&b=alabama&year_b=2020&site=neutral", closed_cc),
            ("/api/v1/cfb/matchup?a=lsu&year_a=2019&b=alabama&year_b=2020&site=home", live_cc),
        ):
            self.assertEqual(request(url)["headers"]["Cache-Control"], expected, url)
        etag = live["headers"]["ETag"]
        for query in ("?limit=1", "?format=csv"):
            other = request("/api/v1/cfb/rankings/current" + query, validator=etag)
            self.assertEqual(other["code"], 200)
            self.assertNotEqual(other["headers"]["ETag"], etag)

    def test_validation_errors_are_clear_json_and_do_not_expose_private_resources(self):
        matchup = "cfb/matchup?a=lsu&year_a=2019&b=alabama&year_b=2020&site=neutral"
        for url, message in (
            ("cfb/rankings/current?limit=-1", "limit"), ("cfb/rankings/current?limit=0", "limit"),
            ("cfb/rankings/current?limit=4.1", "limit"), ("cfb/rankings/current?conference=", "conference"),
            ("cfb/rankings/current?limit=1&limit=2", "once"), ("cfb/rankings/current?format=xml", "format"),
            ("cfb/rankings/current?fields=provider_id", "fields"), ("cbb/seasons/2026?checkpoint=week2", "checkpoint"),
            ("cfb/matchup", "parameter"), (matchup.replace("&site=neutral", ""), "site"),
            (matchup.replace("neutral", "road"), "site"), (matchup.replace("2019", "oops"), "year_a"),
            (matchup.replace("a=lsu", "a=unknown"), "Team A"), (matchup + "&format=csv", "format"),
            ("cfb/games/impact?metric=unknown", "metric"), ("cbb/games/impact?metric=non_fbs", "metric"),
            ("cfb/games/impact?scope=any", "scope"), ("cfb/games/impact?era=2025-2000", "era"),
            ("cfb/games/impact?season=oops", "season"), ("cfb/games/impact?scope=current&season=2019", "season"),
            ("cfb/games/impact?exclude_entrants=yes", "exclude_entrants"), ("cfb/games/impact?limit=10", "limit"),
            ("cfb/rankings/current?" + "&".join(["x=1"] * 20), "query"),
        ):
            with self.subTest(url=url):
                response = request("/api/v1/" + url)
                self.assertEqual(response["code"], 400)
                self.assertEqual(response["headers"]["Content-Type"], "application/json; charset=utf-8")
                self.assertEqual(response["headers"]["Access-Control-Allow-Origin"], "*")
                self.assertIn(message, json.loads(response["body"])["error"])
        for resource in (
            "cfb/seasons/1869", "cfb/seasons/2026?checkpoint=w99", "cbb/teams/lsu", "nfl/rankings/current",
            "cfb/years/2026/metadata.json", "historical-correction.json", "cfb/years/2026/forecasts/ledger.json",
            "meta", "cfb/provenance_blobs",
        ):
            response = request("/api/v1/" + resource)
            self.assertEqual(response["code"], 404, resource)
            self.assertEqual(response["headers"]["Access-Control-Allow-Origin"], "*")
            self.assertEqual(set(json.loads(response["body"])), {"error"})
        for method in ("PUT", "PATCH", "DELETE", "OPTIONS"):
            response = request("/api/v1/cfb/rankings/current", method)
            self.assertEqual(response["code"], 405)
            self.assertEqual(response["headers"]["Allow"], "GET, HEAD")

    def test_api_serves_with_only_web_and_the_standard_library(self):
        check_isolated_api(app().db_path)


def check_isolated_api(database):
    with tempfile.TemporaryDirectory() as temporary:
        shutil.copytree(ROOT / "web", Path(temporary) / "web", ignore=shutil.ignore_patterns("__pycache__"))
        script = """
import json
import sys
from pathlib import Path
from urllib.parse import urlsplit
sys.path.insert(0, sys.argv[1])
from web.app import create_app
app = create_app(Path(sys.argv[2]), Path(sys.argv[1]))
assert app._db().execute("PRAGMA query_only").fetchone()[0] == 1
assert app._db().execute("SELECT count(*) FROM pages").fetchone()[0] == 0
urls = ["/api/v1"]
for sport, team, other in (("cfb", "lsu", "alabama"), ("cbb", "72", "200")):
    base = "/api/v1/" + sport
    for path in ("rankings/current", "seasons/2026", "teams/" + team, "games/impact"):
        urls.extend([base + "/" + path, base + "/" + path + "?format=csv"])
    urls.append(base + f"/matchup?a={team}&year_a=2026&b={other}&year_b=2026&site=home")
for url in urls:
    parts = urlsplit(url)
    status = []
    body = b"".join(app({"PATH_INFO": parts.path, "QUERY_STRING": parts.query}, lambda s, h: status.append(s)))
    assert status == ["200 OK"] and body, (url, status)
    if url != "/api/v1" and "format=csv" not in url:
        assert json.loads(body)["sport"] in ("cfb", "cbb")
assert not {"cfb", "cbb", "lxml", "bs4", "numpy", "PIL", "web.archive", "web.export_db"}.intersection(sys.modules)
"""
        subprocess.run([sys.executable, "-IS", "-c", script, temporary, str(database)], cwd=temporary, check=True)
