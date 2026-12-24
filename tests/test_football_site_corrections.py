"""The reviewed 2001-2007 neutral-site corrections, and the replay that follows them."""
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from cfb.cors_v1 import replay_seasons
from scripts import correct_football_sites as sites
from scripts.hosted_state import DirectoryStore
from tests.archive_site import private_archive
from web.archive import _scaled, load_cfb_season_inputs

FINISHED = "year<(SELECT CAST(value AS INTEGER) FROM meta WHERE key='current_season')"


class CorrectionListTests(unittest.TestCase):
    def test_list_covers_each_reviewed_neutral_game_once(self):
        rows = sites.corrections()
        self.assertEqual(len({(r["season"], r["provider_game_id"]) for r in rows}), len(rows))
        titles = Counter(r["season"] for r in rows if r["event"].endswith("Championship Game")
                         and not r["event"].startswith("BCS") or r["event"] == "Army–Navy Game")
        self.assertEqual(titles, {"2001": 3, "2002": 3, "2003": 3, "2004": 4, "2005": 5, "2006": 5, "2007": 5})
        # 201 bowls were played. Two were already neutral and five were true home games.
        self.assertEqual(len(rows) - titles.total(), 201 - 2 - 5)
        self.assertTrue(all(r["event"] and ", " in r["city"] for r in rows))

    def test_bowls_in_the_listed_hosts_own_stadium_stay_home_games(self):
        hosts = {(r["season"], r["home"], r["event"]) for r in sites.corrections()}
        for season, home, event in (("2002", "Hawai'i", "Hawai'i Bowl"), ("2003", "Hawai'i", "Hawai'i Bowl"),
                                    ("2006", "Hawai'i", "Hawaii Bowl"), ("2002", "Boise State", "Humanitarian Bowl"),
                                    ("2007", "New Mexico", "New Mexico Bowl")):
            self.assertNotIn((season, home, event), hosts)
        self.assertIn(("2005", "Texas", "Rose Bowl"), hosts)


class MarkNeutralTests(unittest.TestCase):
    ROW = dict(season="2005", provider_game_id="260040030", home="Texas", home_score="41",
               away="USC", away_score="38", event="Rose Bowl", city="Pasadena, California")

    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE schools(school_id INTEGER PRIMARY KEY, canonical_name TEXT);
            CREATE TABLE games(game_id INTEGER PRIMARY KEY, year, provider_game_id, home_school_id, away_school_id,
                               home_score, away_score, neutral_site);
            INSERT INTO schools VALUES (1,'Texas'),(2,'USC');
            INSERT INTO games VALUES (7,2005,'260040030',1,2,41,38,0),(8,2005,'1',1,2,10,3,0);
        """)

    def test_marks_only_the_listed_game_and_repeats_safely(self):
        self.assertEqual(sites.mark_neutral(self.db, [self.ROW]), 1)
        self.assertEqual(sites.mark_neutral(self.db, [self.ROW]), 0)
        self.assertEqual(self.db.execute("SELECT game_id FROM games WHERE neutral_site").fetchall(), [(7,)])

    def test_any_disagreement_with_the_archive_stops_the_correction(self):
        for change in (dict(home="USC", away="Texas"), dict(home_score="40"), dict(provider_game_id="1"),
                       dict(season="2004")):
            with self.subTest(change), self.assertRaisesRegex(ValueError, "Rose Bowl, found 0"):
                sites.mark_neutral(self.db, [dict(self.ROW, **change)])
        self.assertEqual(self.db.execute("SELECT count(*) FROM games WHERE neutral_site").fetchone(), (0,))


class ArchiveCorrectionTests(unittest.TestCase):
    """Works on an archive from before or after the correction: the flags are cleared first."""

    @classmethod
    def setUpClass(cls):
        cls.source = private_archive("cfb")
        cls.enterClassContext(directory := TemporaryDirectory())
        cls.path = Path(directory.name) / "cfb-archive.sqlite3"
        shutil.copyfile(cls.source, cls.path)
        ids = [(int(r["season"]), r["provider_game_id"]) for r in sites.corrections()]
        with closing(sqlite3.connect(cls.path)) as db, db:
            db.executemany("UPDATE games SET neutral_site=0 WHERE year=? AND provider_game_id=?", ids)
        cls.result = sites.correct(cls.path)

    def connect(self):
        db = sqlite3.connect(self.path)
        self.addCleanup(db.close)
        db.execute("ATTACH ? AS source", (str(self.source),))
        return db

    def test_every_listed_game_is_marked_and_a_second_run_changes_nothing(self):
        self.assertEqual(self.result["marked"], len(sites.corrections()))
        before = self.path.read_bytes()
        again = sites.correct(self.path)
        self.assertEqual((again["marked"], again["spreads"], again["reports"]), (0, 0, 0))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_only_replayed_values_change(self):
        db = self.connect()
        tables = {r[0] for r in db.execute("SELECT name FROM source.sqlite_master WHERE type='table'")}
        replayed = {"games", "rankings", "performance_seasons", "performance_blobs", "spread_digests"}
        for table in sorted(tables - replayed):
            for one, two in (("main", "source"), ("source", "main")):
                extra = db.execute(f"SELECT * FROM {one}.{table} EXCEPT SELECT * FROM {two}.{table} LIMIT 1").fetchone()
                self.assertIsNone(extra, table)
        allowed = {"neutral_site", "home_handicap", "home_cors_delta", "away_cors_delta"}
        kept = ",".join(r[1] for r in db.execute("PRAGMA table_info(games)") if r[1] not in allowed)
        self.assertIsNone(db.execute(f"SELECT {kept} FROM games EXCEPT SELECT {kept} FROM source.games LIMIT 1").fetchone())
        # Nothing before the first corrected season moves, and issued lines stay as published.
        early = ("SELECT r.* FROM {0}.rankings r JOIN {0}.checkpoints USING(checkpoint_id) WHERE year<2001")
        self.assertIsNone(db.execute(f"{early.format('main')} EXCEPT {early.format('source')} LIMIT 1").fetchone())
        self.assertEqual(db.execute(f"""SELECT count(*) FROM games g JOIN source.games s USING(game_id)
            WHERE g.home_handicap IS NOT s.home_handicap AND (g.year<2001 OR NOT g.{FINISHED})""").fetchone(), (0,))

    def test_stored_values_match_a_fresh_replay(self):
        db = self.connect()
        names = dict(db.execute("SELECT school_id,canonical_name FROM schools"))
        current = int(db.execute("SELECT value FROM meta WHERE key='current_season'").fetchone()[0])
        for replay in replay_seasons(load_cfb_season_inputs(self.path))[0]:
            for code, year_rows in ((f"W{w}", rows) for w, rows in replay.weekly_rankings.items()):
                stored = {names[s]: (rank, rating) for s, rank, rating in db.execute("""
                    SELECT school_id,rank,rating FROM rankings JOIN checkpoints USING(checkpoint_id)
                    WHERE year=? AND code=?""", (replay.year, code))}
                if stored:
                    self.assertEqual(stored, {r["school"]: (r["rank"], _scaled(r["cors"], 100)) for r in year_rows},
                                     (replay.year, code))
            if replay.year >= current:
                continue
            lines = {(w, r["home_team"], r["away_team"]): _scaled(r["home_handicap"], 100)
                     for w, rows in replay.weekly_spreads.items() for r in rows}
            for week, home, away, line in db.execute("""SELECT week,home_school_id,away_school_id,home_handicap
                    FROM games WHERE year=? AND home_handicap IS NOT NULL""", (replay.year,)):
                self.assertEqual(lines.get((week, names[home], names[away]), line), line, (replay.year, week, home, away))

    def test_reports_grade_the_same_games_against_the_stored_lines(self):
        db = self.connect()
        rows = db.execute("""SELECT n.year,n.summary_json,o.summary_json FROM performance_seasons n
            JOIN source.performance_seasons o USING(year)""").fetchall()
        for year, new, old in rows:
            new, old = json.loads(new), json.loads(old)
            for key in ("game_count", "market_games", "saved_predictions", "missing_market_lines"):
                self.assertEqual(new[key], old[key], (year, key))
            # A line can become an exact zero, which is a pick'em and has no straight-up result.
            picks = ("straight_up_count", "pickems", "unknown_selections")
            self.assertEqual(sum(new[k] for k in picks), sum(old[k] for k in picks), year)


class PreparationTests(unittest.TestCase):
    def test_preparation_describes_the_pair_and_never_writes_to_the_store(self):
        with TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            for sport in ("cfb", "cbb"):
                with closing(sqlite3.connect(tmp / f"{sport}-archive.sqlite3")) as db, db:
                    db.execute("CREATE TABLE meta(key,value)")
                    db.execute("INSERT INTO meta VALUES ('sport_slug',?)", (sport,))
            store = DirectoryStore(tmp / "store")
            sites.hosted_archives.seed_archives(store, tmp)

            def corrected(path):
                path.write_bytes(b"corrected")
                return dict(marked=1)

            manifest = tmp / "state/archives.json"
            with patch.object(store, "write", side_effect=AssertionError("unexpected write")), \
                    patch.object(sites, "correct", corrected):
                sites.prepare(store, tmp / "data", manifest)
            described = json.loads(manifest.read_text())
            football, basketball = (described["candidates"][s] for s in ("cfb", "cbb"))
            self.assertEqual(football, sites.hosted_archives.digest(b"corrected"))
            self.assertEqual(basketball, described["archives"]["cbb"]["sha256"])
            # The ordinary promotion accepts it, changes football only and checks generations.
            sites.hosted_archives.upload_archives(store, tmp / "data", described)
            self.assertEqual(store.read("archives/cfb-archive.sqlite3").body, b"corrected")
            self.assertEqual(store.read("archives/cbb-archive.sqlite3").generation, 1)


if __name__ == "__main__":
    unittest.main()
