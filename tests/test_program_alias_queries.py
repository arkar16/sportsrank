"""Offline tests for resolving legacy numeric program aliases in archive tool query parameters."""

from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest

from lxml import html

from tests.test_bubble_watch import _Case
from tests.test_web_site import _wsgi_call
from web.app import create_app
from web.archive_forms import lookup_program
from web.impact_index import build_impact_index
from web.records_index import build_records_index
from web.schema import init_database


def _build_alias_db(db_path: Path, *, drop_alias_table: bool = False) -> None:
    with closing(sqlite3.connect(db_path)) as con:
        init_database(con)
        con.execute("INSERT INTO meta(key, value) VALUES ('release_id', 'alias-query-test')")
        con.executemany(
            "INSERT INTO sports(sport_id, slug, name, classification, current_season) VALUES (?, ?, ?, ?, ?)",
            [
                (1, "cfb", "College Football", "FBS", 2026),
                (2, "cbb", "Men's College Basketball", "D-I", 2026),
            ],
        )
        con.executemany(
            "INSERT INTO programs(program_id, sport_id, slug, canonical_name) VALUES (?, ?, ?, ?)",
            [
                (10, 1, "alabama", "Alabama"),
                (20, 2, "illinois", "Illinois"),
                (21, 2, "north-carolina", "North Carolina"),
                (22, 2, "duke", "Duke"),
            ],
        )
        if drop_alias_table:
            con.execute("DROP TABLE program_aliases")
        else:
            con.executemany(
                "INSERT INTO program_aliases(sport_id, alias_slug, program_id) VALUES (?, ?, ?)",
                [
                    (2, "118", 20),
                    (2, "200", 21),
                    (2, "72", 22),
                ],
            )
        con.execute(
            "INSERT INTO seasons(season_id, sport_id, year, label, is_ranked, latest_checkpoint, is_final, home_advantage) "
            "VALUES (100, 2, 2026, '2025–26', 1, 'FINAL', 1, 3.20)"
        )
        con.execute(
            "INSERT INTO checkpoints(checkpoint_id, season_id, code, label, sort_order) "
            "VALUES (1000, 100, 'FINAL', 'Final', 1)"
        )
        con.executemany(
            "INSERT INTO rankings(checkpoint_id, program_id, rank, rating, rating_num, record_text, conference) "
            "VALUES (1000, ?, ?, ?, ?, ?, ?)",
            [
                (20, 4, "+24.50", 24.5, "28–6", "Big Ten"),
                (21, 7, "+21.00", 21.0, "25–9", "ACC"),
                (22, 2, "+26.00", 26.0, "30–4", "ACC"),
            ],
        )
        con.execute(
            "INSERT INTO home_courts(season_id, program_id, points) VALUES (100, 20, 4.15)"
        )
        con.executemany(
            "INSERT INTO games(season_id, week, game_date, home_school, away_school, home_program_id, away_program_id, "
            "home_score, away_score, neutral_site, home_handicap_num, home_cors_delta, away_cors_delta, bev, aev) "
            "VALUES (100, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?)",
            [
                (5, "2026-01-10", "Illinois", "North Carolina", 20, 21, 82, 74, -2.5, 0.3125, -0.3125, 78.4, 81.2),
                (6, "2026-01-17", "Duke", "North Carolina", 22, 21, 79, 75, -5.0, 0.1000, -0.1000, 84.0, 79.5),
            ],
        )
        build_impact_index(con)
        build_records_index(con)
        con.commit()


class LookupProgramAliasTests(unittest.TestCase):
    def test_lookup_program_resolves_aliases_respects_sport_and_reflects_mutations(self):
        con = sqlite3.connect(":memory:")
        con.row_factory = sqlite3.Row
        self.addCleanup(con.close)
        init_database(con)
        con.executemany(
            "INSERT INTO sports(sport_id, slug, name, classification, current_season) VALUES (?, ?, ?, ?, ?)",
            [(1, "cfb", "Football", "FBS", 2026), (2, "cbb", "Basketball", "D-I", 2026)],
        )
        con.executemany(
            "INSERT INTO programs(program_id, sport_id, slug, canonical_name) VALUES (?, ?, ?, ?)",
            [(1, 1, "alabama", "Alabama"), (2, 2, "illinois", "Illinois")],
        )

        # Before alias exists, numeric lookup returns None.
        self.assertIsNone(lookup_program(con, 2, "118"))

        # After inserting into program_aliases on the SAME connection, lookup resolves immediately.
        con.execute("INSERT INTO program_aliases(sport_id, alias_slug, program_id) VALUES (2, '118', 2)")
        resolved = lookup_program(con, 2, "118")
        self.assertIsNotNone(resolved)
        self.assertEqual((resolved["program_id"], resolved["slug"], resolved["canonical_name"]), (2, "illinois", "Illinois"))

        # Whitespace and canonical lookups work; cross-sport lookup stays isolated.
        self.assertEqual(lookup_program(con, 2, " 118 ")["slug"], "illinois")
        self.assertEqual(lookup_program(con, 2, "illinois")["slug"], "illinois")
        self.assertEqual(lookup_program(con, 2, "Illinois")["slug"], "illinois")
        self.assertIsNone(lookup_program(con, 1, "118"))

    def test_lookup_program_degrades_cleanly_without_program_aliases_table(self):
        con = sqlite3.connect(":memory:")
        con.row_factory = sqlite3.Row
        self.addCleanup(con.close)
        con.execute("CREATE TABLE programs (program_id INTEGER PRIMARY KEY, sport_id INTEGER, slug TEXT, canonical_name TEXT)")
        con.execute("INSERT INTO programs VALUES (2, 2, 'illinois', 'Illinois')")

        self.assertEqual(lookup_program(con, 2, "illinois")["slug"], "illinois")
        self.assertIsNone(lookup_program(con, 2, "118"))


class ArchiveToolNumericAliasTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.assets = root / "assets"
        self.assets.mkdir()
        self.db_path = root / "site.sqlite3"
        _build_alias_db(self.db_path)
        self.app = create_app(self.db_path, self.assets)
        self.addCleanup(self.app.close)

    def _get_doc(self, path: str):
        code, _, body = _wsgi_call(self.app, path)
        self.assertEqual(code, 200, path)
        return html.fromstring(body.decode("utf-8"))

    def test_compare_resolves_numeric_aliases_and_keeps_readable_canonical_url(self):
        doc = self._get_doc("/cbb/compare?a=118&b=200")
        self.assertEqual(doc.xpath("//main/h2[1]/text()"), ["Illinois and North Carolina"])
        meetings = doc.xpath('//table[@id="meetings"]/tbody/tr')
        self.assertEqual(len(meetings), 1)
        self.assertIn("North Carolina 74 – Illinois 82", meetings[0].text_content())
        self.assertEqual(
            doc.xpath('//link[@rel="canonical"]/@href'),
            ["https://sportsrank.top/cbb/compare?a=illinois&b=north-carolina"],
        )

    def test_matchup_resolves_numeric_aliases_and_keeps_readable_canonical_url(self):
        doc = self._get_doc("/cbb/matchup?a=118&year_a=2026&b=200&year_b=2026&site=home")
        self.assertIn("Illinois by", doc.xpath('//h2[@id="spread"]/text()')[0])
        self.assertIn("+4.15 points", doc.text_content())
        self.assertEqual(
            doc.xpath("//tbody/tr/th/a/@href"),
            ["/cbb/teams/illinois/2026", "/cbb/teams/north-carolina/2026"],
        )
        self.assertEqual(
            doc.xpath('//link[@rel="canonical"]/@href'),
            ["https://sportsrank.top/cbb/matchup?a=illinois&year_a=2026&b=north-carolina&year_b=2026&site=home"],
        )

    def test_games_records_victory_chain_and_schedule_swap_resolve_numeric_aliases(self):
        games_doc = self._get_doc("/cbb/games?team=118")
        game_rows = games_doc.xpath('//section[@id="marquee"]//tbody/tr')
        self.assertEqual(len(game_rows), 1)
        self.assertIn("North Carolina 74 – Illinois 82", game_rows[0].text_content())
        self.assertNotIn("Duke 79", games_doc.text_content())

        records_doc = self._get_doc("/cbb/records?teams=118,200")
        self.assertNotIn("Unknown team", records_doc.text_content())
        self.assertIn("Illinois", records_doc.text_content())
        self.assertIn("North Carolina", records_doc.text_content())

        chain_doc = self._get_doc("/cbb/victory-chain?year=2026&a=118&b=200")
        self.assertNotIn("No team matches", chain_doc.text_content())
        self.assertIn("Illinois", chain_doc.text_content())
        self.assertIn("North Carolina", chain_doc.text_content())

        swap_doc = self._get_doc("/cbb/schedule-swap?team=118&year=2026&schedule=200&schedule_year=2026")
        self.assertNotIn("Choose two programs", swap_doc.text_content())
        self.assertIn("Illinois", swap_doc.text_content())
        self.assertIn("North Carolina", swap_doc.text_content())

    def test_missing_program_aliases_table_degrades_cleanly_over_wsgi(self):
        minimal_db = Path(self._tmp.name) / "minimal.sqlite3"
        _build_alias_db(minimal_db, drop_alias_table=True)
        minimal_app = create_app(minimal_db, self.assets)
        self.addCleanup(minimal_app.close)

        for path in ("/cbb/compare?a=118&b=200", "/cbb/games?team=118"):
            code, _, body = _wsgi_call(minimal_app, path)
            self.assertEqual(code, 200, path)
            self.assertTrue(body)


class BubbleAndBracketNumericAliasTests(_Case):
    def test_bubble_and_bracket_resolve_numeric_program_aliases(self):
        fx = self.season(count=100)
        fx.game("t1", "t77", None, None, start="2027-01-21T01:00:00+00:00", status="scheduled")
        fx.game("t1", "t79", None, None, start="2027-01-21T01:00:00+00:00", status="scheduled")
        fx.con.executemany(
            "INSERT INTO program_aliases(sport_id, alias_slug, program_id) VALUES (2, ?, ?)",
            [("780", fx.ids["t78"]), ("101", fx.ids["t1"])],
        )

        app = fx.app()
        self.addCleanup(app.close)

        # Bubble Watch rooting guide resolves numeric alias to t78.
        code, _, body = _wsgi_call(app, "/cbb/bubble?team=780")
        self.assertEqual(code, 200)
        bubble = html.fromstring(body.decode("utf-8"))
        guide = '//section[@id="who-gets-bumped"]'
        self.assertEqual(bubble.xpath(guide + '//select[@name="team"]/option[@selected]/@value'), ["t78"])
        self.assertIn("Team 78 · 2nd out", bubble.xpath(guide + "//h2")[0].text_content())

        # Bracket simulator resolves numeric alias pick to t1 in both correlated and independent modes.
        for suffix in ("", "&sim_mode=independent"):
            code, _, body = _wsgi_call(app, f"/cbb/bracket?pick_r7g1=101{suffix}")
            self.assertEqual(code, 200)
            bracket = html.fromstring(body.decode("utf-8"))
            self.assertEqual(bracket.xpath('//fieldset[@id="r7g1"]//input[@checked]/@value'), ["t1"])
            t1_title_prob = bracket.xpath(
                '//table[@id="advancement"]//tr[th/a[@href="/cbb/teams/t1/2027"]]/td[last()]/@data-probability'
            )
            self.assertEqual(t1_title_prob, ["1"])


if __name__ == "__main__":
    unittest.main()
