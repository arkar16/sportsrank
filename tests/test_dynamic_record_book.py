import math
import sqlite3
import unittest

from tests.archive_site import app, document, get
from web.impact_index import build_impact_index
from web.schema import init_database


class GameRecordTests(unittest.TestCase):
    def test_measures_keep_final_quality_pregame_spread_and_individual_updates_separate(self):
        c = sqlite3.connect(":memory:")
        self.addCleanup(c.close)
        init_database(c)
        c.execute("INSERT INTO sports VALUES (1,'cfb','Football','FBS',2026,'','')")
        c.executemany(
            "INSERT INTO programs(program_id,sport_id,slug,canonical_name) VALUES (?,1,?,?)",
            [(1, "a", "A"), (2, "b", "B")],
        )
        c.execute(
            "INSERT INTO seasons(season_id,sport_id,year,label,latest_checkpoint,is_final,home_advantage) "
            "VALUES (1,1,2020,'2020','FINAL',1,2.5)"
        )
        c.execute(
            "INSERT INTO checkpoints(checkpoint_id,season_id,code,label,sort_order) VALUES (1,1,'FINAL','Final',1)"
        )
        c.executemany(
            "INSERT INTO rankings(checkpoint_id,program_id,rank,rating,rating_num,record_text) VALUES(1,?,?,?,?,?)",
            [(1, 1, "20", 20, "1–1"), (2, 2, "5", 5, "1–1")],
        )
        c.executemany(
            "INSERT INTO games(season_id,week,home_school,away_school,home_program_id,away_program_id,"
            "home_score,away_score,home_handicap_num,home_cors_delta,away_cors_delta) "
            "VALUES(1,1,'A','B',1,?,?,?,?,?,?)",
            [
                (2, 10, 17, -3, -0.2654, 0.3741),
                (2, 6, 6, 5, 0, 0),
                (None, 0, 7, None, -1, None),
                (2, None, None, 4, None, None),
            ],
        )
        build_impact_index(c)
        rows = c.execute(
            "SELECT best,worst,non_fbs,upset,marquee,swing FROM game_impact ORDER BY game_id"
        ).fetchall()
        self.assertEqual(len(rows), 3)
        self.assertAlmostEqual(rows[0][0], 20 + 4 * math.log10(8))
        self.assertEqual(rows[0][1:], (17.5, None, 3, 25, 0.3741))
        self.assertEqual(rows[1], (None, None, None, None, 25, 0))
        self.assertEqual(rows[2], (None, None, 20, None, None, 1))

    def test_published_benchmarks_and_current_season_filter(self):
        doc = document("/cfb/games?era=2000-2025")
        for key, names in [
            ("best", ("Clemson", "Ohio State")),
            ("non_fbs", ("Virginia Tech", "James Madison")),
            ("upset", ("Kansas", "Texas")),
            ("marquee", ("Ohio State", "Clemson")),
        ]:
            rows = doc.xpath(f'//section[@id="{key}"]//tbody/tr')
            self.assertEqual(len(rows), 25)
            self.assertTrue(all(name in rows[0].text_content() for name in names), rows[0].text_content())
        self.assertIn("Northern Illinois", doc.xpath('//section[@id="worst"]//tbody/tr')[0].text_content())
        current = document("/cbb/games?scope=current&limit=50&metric=swing")
        rows = current.xpath("//section//tbody/tr")
        self.assertEqual(len(rows), 50)
        self.assertEqual({r[0].text for r in rows}, {"2027"})
        self.assertEqual(len(current.xpath("//section")), 1)
        for page, sport in ((doc, "cfb"), (current, "cbb")):
            for row in page.xpath("//section//tbody/tr"):
                link, = row.xpath("th/a")
                self.assertTrue(link.get("href").startswith(f"/{sport}/picks/"))
                card = document(link.get("href"))
                names = card.xpath('//span[@class="school"]/text()')
                scores = card.xpath('//td[@class="score"]/text()')
                self.assertEqual(len(scores), 2)
                self.assertEqual(" – ".join(f"{name} {score}" for name, score in zip(names, scores)),
                                 link.text_content())
        filtered = document("/cfb/games?season=2019&team=lsu&metric=best&conference=sec&exclude_entrants=1")
        for row in filtered.xpath("//tbody/tr"):
            self.assertIn("LSU", row.text_content())
            self.assertTrue(row.xpath('th/a[starts-with(@href,"/cfb/picks/2019/")]'))
        self.assertGreater(len(filtered.xpath("//tbody/tr")), 5)

    def test_guide_only_football_games_keep_their_source_ids(self):
        early = document("/cfb/games?season=1872&metric=upset")
        href, = early.xpath('//section//tbody/tr/th/a[contains(., "Columbia 5")]/@href')
        self.assertEqual(href, "/cfb/picks/1872/game-early-6")
        self.assertEqual(document(href).xpath('//td[@class="score"]/text()'), ["5", "7"])
        get(href.replace("1872", "1870"), 404)
        get(href.replace("game-early-", "game-"), 404)


class MatchupTests(unittest.TestCase):
    def test_cross_era_neutral_and_active_home_advantage(self):
        a = "a=lsu&year_a=2019&b=alabama&year_b=2020"
        neutral = document("/cfb/matchup?" + a)
        self.assertEqual(
            neutral.xpath("//tbody/tr/th/a/@href"), ["/cfb/teams/lsu/2019", "/cfb/teams/alabama/2020"]
        )
        ratings = [float(r[3].text) for r in neutral.xpath("//tbody/tr")]
        self.assertIn(f"Alabama by {ratings[1] - ratings[0]:.2f}", neutral.xpath("//h2")[0].text)
        home = document("/cfb/matchup?" + a + "&site=home")
        self.assertIn(f"Alabama by {ratings[1] - ratings[0] - 2.86:.2f}", home.xpath("//h2")[0].text)
        self.assertIn("using 2026 home advantage", home.text_content())

    def test_basketball_host_court_probability_and_bev_follow_model(self):
        from cfb.excitement import BASKETBALL, QualifiedPregame, calculate_bev
        from cfb.win_probability import win_probability
        from web.render_matchup import price_matchup

        margin, p, bev = price_matchup("cbb", 20, 15, 2, 10, 3.5)
        self.assertEqual(margin, 8.5)
        self.assertAlmostEqual(p, win_probability(8.5, sport="basketball"))
        expected = calculate_bev(QualifiedPregame(2, 10, 8.5, "forecast", "snapshot"), scale=BASKETBALL)
        self.assertAlmostEqual(bev, expected.value)
        doc = document("/cbb/matchup?a=72&year_a=2026&b=200&year_b=2026&site=home")
        court = (
            app()
            ._db()
            .execute(
                "SELECT points FROM home_courts JOIN seasons USING(season_id) "
                "JOIN programs USING(program_id) JOIN sports ON sports.sport_id=seasons.sport_id "
                "WHERE sports.slug='cbb' AND year=2026 AND programs.slug='duke'"
            )
            .fetchone()[0]
        )
        self.assertIn(f"{court:+.2f} points", doc.text_content())


class CompareTests(unittest.TestCase):
    def test_series_totals_venue_split_date_order_and_rank_gaps(self):
        base = "/cfb/compare?a=alabama&b=auburn"
        doc = document(base)
        games = doc.xpath('//table[@id="meetings"]/tbody/tr')
        self.assertGreater(len(games), 80)
        counts = [
            [int(c.text) for c in r.xpath("td")] for r in doc.xpath('//table[1][thead/tr/th="Wins"]/tbody/tr')
        ]
        self.assertEqual(sum(counts[0]), len(games))
        self.assertEqual(counts[0], [sum(column) for column in zip(*counts[1:])])
        years = [int(r[0].text) for r in games]
        self.assertEqual(years, sorted(years, reverse=True))
        asc = document(base + "&order=asc&span=overlap")
        self.assertEqual(
            [r.text_content() for r in games][::-1],
            [r.text_content() for r in asc.xpath('//table[@id="meetings"]/tbody/tr')],
        )
        self.assertGreaterEqual(len(doc.xpath('//*[local-name()="polyline"]')), 2)
        self.assertEqual(asc.xpath('//details//td[.="—"]'), [])
        self.assertNotIn("2026", asc.xpath("//details")[0].text_content())
        self.assertIn("Auburn biggest win", doc.text_content())

    def test_series_includes_the_first_two_college_football_games(self):
        doc = document("/cfb/compare?a=rutgers&b=princeton&order=asc")
        earliest = doc.xpath('//table[@id="meetings"]/tbody/tr')[:2]
        self.assertEqual([r[0].text for r in earliest], ["1869", "1869"])
        self.assertIn("Princeton 4 – Rutgers 6", earliest[0].text_content())
        self.assertIn("Rutgers 0 – Princeton 8", earliest[1].text_content())
        self.assertEqual(earliest[0][4].text, "Rutgers by 3.00")
        self.assertIn("97.6", earliest[0][7].text_content())

    def test_unused_or_same_program_and_cross_sport_ids(self):
        self.assertIn("two different", get("/cfb/compare?a=lsu&b=lsu").decode())
        self.assertIn("North Carolina", document("/cbb/compare?a=72&b=200").xpath("//main/h2")[0].text)
        aliases = document("/cbb/compare?a=duke&b=north-carolina")
        self.assertIn("Duke and North Carolina", aliases.xpath("//main/h2")[0].text)


class NumericProgramLookupTests(unittest.TestCase):
    """Offline regression tests for numeric CBB team IDs in /cbb/compare and /cbb/matchup."""

    def setUp(self):
        self.con = sqlite3.connect(":memory:")
        self.addCleanup(self.con.close)
        self.con.row_factory = sqlite3.Row
        init_database(self.con)
        self.con.executemany(
            "INSERT INTO sports(sport_id,slug,name,classification,current_season) VALUES(?,?,?,?,?)",
            [
                (1, "cfb", "College football", "FBS", 2026),
                (2, "cbb", "Men’s college basketball", "Division I", 2026),
            ],
        )
        # Deliberately give CBB programs non-matching program_ids vs provider_ids/aliases.
        self.con.executemany(
            "INSERT INTO programs(program_id,sport_id,slug,canonical_name,provider_id) VALUES(?,?,?,?,?)",
            [
                (72, 1, "alabama", "Alabama", None),
                (200, 2, "duke", "Duke", 72),
                (305, 2, "north-carolina", "North Carolina", 200),
                (310, 2, "kansas", "Kansas", 150),
                (315, 2, "gonzaga", "Gonzaga", None),
            ],
        )
        self.con.executemany(
            "INSERT INTO program_aliases(sport_id,alias_slug,program_id) VALUES(2,?,?)",
            [("72", 200), ("200", 305)],
        )
        self.con.execute(
            "INSERT INTO seasons(season_id,sport_id,year,label,is_ranked,is_final,latest_checkpoint,home_advantage) "
            "VALUES(10,2,2026,'2025–26',1,1,'FINAL',3.2)"
        )
        self.con.execute(
            "INSERT INTO checkpoints(checkpoint_id,season_id,code,label,sort_order) VALUES(10,10,'FINAL','Final',9999)"
        )
        self.con.executemany(
            "INSERT INTO season_members(season_id,program_id,rank,rating,record_text,conference) "
            "VALUES(10,?,?,?,'28-6','ACC')",
            [(200, 1, 25.0), (305, 4, 21.0), (310, 5, 20.0)],
        )
        self.con.execute("INSERT INTO home_courts(season_id,program_id,points) VALUES(10,200,4.5)")
        self.con.execute(
            "INSERT INTO games(season_id,week,home_school,away_school,home_program_id,away_program_id,"
            "home_score,away_score,home_handicap_num,game_date) VALUES(10,12,'Duke','North Carolina',200,305,84,78,-5.5,'2026-02-07')"
        )

    def test_numeric_ids_resolve_in_lookup_compare_and_matchup_without_altering_canonical_slugs(self):
        from lxml import html as lxml_html
        from web.archive_forms import lookup_program
        from web.render_compare import render_compare
        from web.render_matchup import render_matchup

        # Program alias wins over colliding program_id (200 is Duke's program_id, but alias '200' is UNC).
        self.assertEqual(lookup_program(self.con, 2, "72")["slug"], "duke")
        self.assertEqual(lookup_program(self.con, 2, "200")["slug"], "north-carolina")
        # provider_id works even without a program_aliases entry; raw internal program_id must not match.
        self.assertEqual(lookup_program(self.con, 2, "150")["slug"], "kansas")
        self.assertIsNone(lookup_program(self.con, 2, "315"))
        # Canonical slugs stay unchanged; non-ASCII digits, unknown IDs, and oversized ints return None safely.
        self.assertEqual(lookup_program(self.con, 2, "duke")["slug"], "duke")
        self.assertIsNone(lookup_program(self.con, 2, "²"))
        self.assertIsNone(lookup_program(self.con, 2, "999999"))
        self.assertIsNone(lookup_program(self.con, 2, "99999999999999999999"))
        # Raw CFB program_id must not match arbitrary numeric queries either.
        self.assertIsNone(lookup_program(self.con, 1, "72"))
        self.assertIsNone(lookup_program(self.con, 1, "200"))

        compare_doc = lxml_html.fromstring(render_compare(self.con, "cbb", {"a": "72", "b": "200"}))
        self.assertEqual(compare_doc.xpath("//main/h2[1]/text()"), ["Duke and North Carolina"])
        self.assertIn("North Carolina 78 – Duke 84", compare_doc.text_content())
        self.assertEqual(
            compare_doc.xpath("//head/link[@rel='canonical']/@href"),
            ["https://sportsrank.top/cbb/compare?a=duke&b=north-carolina"],
        )

        matchup_doc = lxml_html.fromstring(
            render_matchup(self.con, "cbb", {"a": "72", "year_a": "2026", "b": "200", "year_b": "2026", "site": "home"})
        )
        self.assertIn("Duke by 8.50", matchup_doc.xpath("string(//h2[@id='spread'])"))
        self.assertIn("+4.50 points", matchup_doc.text_content())
        self.assertEqual(
            matchup_doc.xpath("//tbody/tr/th/a/@href"),
            ["/cbb/teams/duke/2026", "/cbb/teams/north-carolina/2026"],
        )
        self.assertEqual(
            matchup_doc.xpath("//head/link[@rel='canonical']/@href"),
            ["https://sportsrank.top/cbb/matchup?a=duke&year_a=2026&b=north-carolina&year_b=2026&site=home"],
        )


class SearchTests(unittest.TestCase):
    def test_programs_conferences_seasons_and_two_opponent_game_search(self):
        self.assertIn(
            "/cfb/teams/michigan-state", document("/search?q=ichigan&sport=cfb").xpath("//main//a/@href")
        )
        self.assertIn("/cfb/conferences/sec", document("/search?q=sec").xpath("//main//a/@href"))
        self.assertIn("/cbb/seasons/2026", document("/search?q=2026&sport=cbb").xpath("//main//a/@href"))
        results = document("/search?q=2019+Clemson+vs+Ohio+State&sport=cfb")
        self.assertIn("Clemson 29 – Ohio State 23", results.text_content())
        self.assertNotIn("/cbb/", str(results.xpath("//main//a/@href")))
        unsafe = document("/search?q=%3Cscript%3Ealert%281%29%3C%2Fscript%3E")
        self.assertEqual(unsafe.xpath("//main//script"), [])
        self.assertIn("No archive matches", unsafe.text_content())

    def test_directory_and_rank_filters_preserve_original_national_ranks(self):
        self.assertGreater(len(document("/cfb/teams").xpath("//main//li")), 200)
        self.assertEqual(document("/cfb/teams?q=clemson").xpath("//main//li/a/@href"), ["/cfb/teams/clemson"])
        for path in ("/cfb/2025", "/cbb/seasons/2026"):
            rows = document(path + "?conference=sec").xpath(
                '//table[@aria-labelledby="cors-ranking"]/tbody/tr'
            )
            self.assertGreater(len(rows), 10)
            self.assertTrue(all(r[6].text_content() == "SEC" for r in rows))
            self.assertGreater(int(rows[-1][0].text), len(rows))


class SimulatorTests(unittest.TestCase):

    def test_basketball_full_field_title_mass_and_pending_choices(self):
        doc = document("/cbb/simulator?conf=acc")
        rows = doc.xpath('//table[@id="race"]/tbody/tr')
        self.assertEqual(len(rows), 18)
        self.assertAlmostEqual(sum(float(r[-1].text.strip("%")) for r in rows), 100, delta=1)
        self.assertAlmostEqual(sum(float(r[-2].text.strip("%")) for r in rows), 200, delta=1)
        self.assertGreater(len(doc.xpath('//input[@type="radio"]')), 100)
        self.assertEqual(doc.xpath('//input[@type="radio" and @checked]'), [])
        self.assertIn("single-elimination", doc.text_content())
        self.assertNotIn("Unknown", document("/cfb/simulator?conf=bad").xpath("//main/h1")[0].text)


class ReleaseBoundaryTests(unittest.TestCase):
    def test_sport_tools_and_sealed_receipts_in_stdlib_only_container_layout(self):
        import shutil
        import subprocess
        import sys
        import tempfile
        from pathlib import Path

        from tests.archive_site import ROOT

        release = app()
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copytree(ROOT / "web", Path(tmp) / "web", ignore=shutil.ignore_patterns("__pycache__"))
            check = """
from pathlib import Path
import sys
from urllib.parse import urlsplit
sys.path.insert(0,sys.argv[1])
from web.__main__ import main
from web.app import create_app
app=create_app(Path(sys.argv[2]),Path(sys.argv[3]))
public=['/cfb/2019/final','/cbb/seasons/2026','/cfb/1869/excitement','/cbb/current',
        '/cfb/conferences/matchups/2026/acc--sec','/cbb/tournaments/2025','/cbb/bracket','/cbb/bracket?year=2025','/excitement/grades',
        '/cfb/performance/2025','/search?q=Clemson']
for sport,a,b,y in [('cfb','lsu','alabama','2020'),('cbb','72','200','2026')]:
    public.extend([f'/{sport}/games',f'/{sport}/matchup?a={a}&year_a={y}&b={b}&year_b={y}',
                   f'/{sport}/compare?a={a}&b={b}',f'/{sport}/simulator?conf=sec'])
private=['/cfb/performance/2025/report.json','/api/v1','/cfb/years/2026/metadata.json','/historical-correction.json','/cfb/years/2026/forecasts/ledger.json']
for url in public+private:
    parts=urlsplit(url)
    status=[]
    html=b''.join(app({'PATH_INFO':parts.path,'QUERY_STRING':parts.query},lambda s,h: status.append(int(s[:3]))))
    assert status==[404 if url in private else 200],(url,status)
    if html.lstrip().lower().startswith(b"<!doctype html"):
        assert b'.html"' not in html and b'.html#' not in html,url
assert not {'cfb','cbb','excitement_grades','lxml','bs4','numpy','PIL'}.intersection(sys.modules)
assert app._db().execute('SELECT COUNT(*) FROM pages').fetchone()[0]==0
"""
            output = subprocess.run(
                [sys.executable, "-IS", "-c", check, tmp, str(release.db_path), str(release.assets_dir)],
                text=True,
                check=False,
                capture_output=True,
            )
            self.assertEqual(output.returncode, 0, output.stderr)

    def test_football_readers_reject_a_basketball_archive_before_replay(self):
        from tests.archive_site import private_archive
        from web.archive import load_cfb_season_inputs, read_cfb_archive

        basketball = private_archive("cbb")
        for reader in (load_cfb_season_inputs, read_cfb_archive):
            with self.assertRaisesRegex(ValueError, "football archive"):
                reader(basketball)

    def test_leak_check_catches_query_fragments_and_both_attribute_quotes(self):
        from scripts.verify_web_parity import has_retired_link

        self.assertTrue(has_retired_link(b"<a href='old.html?season=2019'>Old</a>"))
        self.assertTrue(has_retired_link(b'<a HREF="/Old.HtMl#results">Old</a>'))
        self.assertTrue(has_retired_link(b'<a href="games.CSV?download=1">Games</a>'))
        self.assertTrue(has_retired_link(b'<a href="/api/v1">API</a>'))
        self.assertTrue(has_retired_link(b'<a href="https://sportsrank.top/old.json">Report</a>'))
        self.assertFalse(has_retired_link(b'<a href="https://example.org/list.json">External source</a>'))
        self.assertFalse(has_retired_link(b'<a href="/cfb/2019">Results</a>'))

    def test_public_site_contains_only_assets_and_source_sheets(self):
        from tests.archive_site import ASSETS

        allowed_sources = {
            "cfb/years/history/CORS_NC_FBS_CFB.source.txt",
            "cfb/years/history/CORS_WT_FBS_CFB.source.txt",
        }
        nonassets = set()
        for file in ASSETS.rglob("*"):
            relative = file.relative_to(ASSETS)
            if file.is_file() and relative.parts[:2] not in (("cfb", "assets"), ("cbb", "assets")):
                nonassets.add(relative.as_posix())
        self.assertEqual(nonassets, allowed_sources)
        self.assertFalse(any(ASSETS.rglob("*.html")))

    def test_private_archives_are_compact_and_preserve_receipt_visibility(self):
        from tests.archive_site import private_archive
        for slug in ("cfb", "cbb"):
            archive = private_archive(slug)
            # Basketball grows by a few megabytes a month as it saves daily projections and box scores.
            self.assertLess(archive.stat().st_size, 96_000_000)
            with sqlite3.connect(archive.as_uri() + "?mode=ro", uri=True) as source:
                self.assertEqual(source.execute("PRAGMA quick_check").fetchone(), ("ok",))
                self.assertGreater(source.execute("SELECT COUNT(*) FROM games").fetchone()[0], 80_000)
                if slug == "cfb":
                    for path in (
                        "/cfb/years/2026/metadata.json",
                        "/historical-correction.json",
                        "/cfb/years/2026/forecasts/ledger.json",
                    ):
                        self.assertEqual(
                            source.execute(
                                "SELECT is_public FROM provenance_blobs WHERE path=?", (path,)
                            ).fetchone(),
                            (0,),
                        )
