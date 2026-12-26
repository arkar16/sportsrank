"""The site helper and the change reviewer agents run before reporting work as done."""

from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.local_site import query, render
from scripts.review_change import CHANGELOG, copy, review
from web.app import create_app


class LocalSiteTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.path = Path(work.name) / "site.sqlite3"
        with sqlite3.connect(self.path) as db:
            db.executescript("CREATE TABLE games(game_id, date_only); CREATE TABLE seasons(season_id, date_only);"
                             "CREATE TABLE sports(slug); INSERT INTO games VALUES (1, NULL), (2, 1);")

    def test_a_failed_query_names_the_columns_of_the_tables_it_used(self):
        with self.assertRaises(ValueError) as caught:
            query(self.path, "SELECT date_only FROM games JOIN seasons")
        self.assertEqual(str(caught.exception).splitlines(), [
            "ambiguous column name: date_only", "games(game_id, date_only)", "seasons(season_id, date_only)"])

    def test_query_prints_rows_lists_tables_and_cannot_write(self):
        self.assertEqual(query(self.path, "SELECT * FROM games"), "game_id\tdate_only\n1\t\n2\t1")
        self.assertIn("Stopped after 1 rows.", query(self.path, "SELECT * FROM games", limit=1))
        self.assertEqual(len(query(self.path, None).splitlines()), 3)
        with self.assertRaisesRegex(ValueError, "readonly"):
            query(self.path, "DELETE FROM games")

    def test_render_passes_the_query_string(self):
        def app(environ, start_response):
            start_response("200 OK", [])
            return [environ["PATH_INFO"].encode(), b"?", environ["QUERY_STRING"].encode()]
        self.assertEqual(render(app, "/cfb?q=1")[:2], ("200 OK", b"/cfb?q=1"))


class CreateAppTests(unittest.TestCase):
    def test_accepts_string_paths(self):
        with TemporaryDirectory() as work:
            path = Path(work) / "site.sqlite3"
            with sqlite3.connect(path) as db:
                db.execute("CREATE TABLE meta(key, value)")
            with patch("web.app.load_schedules"):
                app = create_app(str(path), work)
            self.assertEqual((app.db_path, app.assets_dir), (path.resolve(), Path(work).resolve()))


class ReviewChangeTests(unittest.TestCase):
    PAGE = 'def render_performance_index(con):\n    return "one"\n\n\ndef render_cbb_performance_index(con):\n    return "two"\n'

    def points(self, page, changelog="UPDATES = ()\n"):
        before = {"web/render.py": self.PAGE, CHANGELOG: "UPDATES = ()\n"}
        return review(before, {"web/render.py": page, CHANGELOG: changelog})

    def test_nothing_is_open_without_a_change(self):
        self.assertEqual(self.points(self.PAGE), [])

    def test_asks_for_a_changelog_entry_and_the_other_sport(self):
        points = self.points(self.PAGE.replace('"one"', '"three"'))
        self.assertEqual([p.split(":")[0] for p in points], ["Changelog", "Other sport"])
        self.assertIn("render_cbb_performance_index did not", points[1])
        both = self.PAGE.replace('"one"', '"three"').replace('"two"', '"four"')
        self.assertEqual(self.points(both, 'UPDATES = ("New column",)\n'), [])
        prefixed = 'def cfb_summary():\n    return "one"\n\n\ndef cbb_summary():\n    return "two"\n'
        prefixed_points = review(
            {"web/render.py": prefixed, CHANGELOG: "UPDATES = ()\n"},
            {"web/render.py": prefixed.replace('"two"', '"three"'), CHANGELOG: 'UPDATES = ("Updated",)\n'},
        )
        self.assertEqual(len(prefixed_points), 1)
        self.assertIn("cfb_summary did not", prefixed_points[0])

    def test_finds_internal_words_only_in_visible_copy(self):
        source = 'def render_x(row):\n    """Provisional lines."""\n    row["provisional line"]\n    return "The provisional spread"\n'
        self.assertEqual(copy(source), {"The provisional spread"})
        points = self.points(self.PAGE + source, 'UPDATES = ("Lines refresh each run",)\n')
        self.assertEqual([p.split(":")[0] for p in points], ["Wording", "Wording"])


if __name__ == "__main__":
    unittest.main()
