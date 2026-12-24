"""History gate, replay inputs and immutable source-copy guarantees."""
from contextlib import closing, redirect_stdout
import io
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
import zlib

from scripts import archive_doctor as doctor
from scripts.repair_cbb_history import restore_rosters, snapshot
from web.archive import ARCHIVE_DDL


class ArchiveDoctor(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "source.sqlite3"
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.db.executescript(ARCHIVE_DDL)
        self.db.executescript("""
            INSERT INTO meta VALUES ('sport_slug','cbb');
            INSERT INTO seasons(year,label,is_final,latest_checkpoint) VALUES (2018,'2018',1,'FINAL');
            INSERT INTO schools VALUES (1,'UMBC','umbc',1), (2,'Virginia','virginia',2);
            INSERT INTO conferences VALUES (0,'');
            INSERT INTO checkpoints(checkpoint_id,year,code,label,sort_order)
                VALUES (1,2018,'FINAL','Final',1),(2,2018,'W0','Preseason',0);
            INSERT INTO rankings VALUES (1,1,100,-2000,'25–11',0,0,0), (1,2,1,3000,'31–3',0,0,0);
        """)

    def game(self, tip="2018-03-17T01:20", teams=(1, 2), score=(74, 54), neutral=True, stage="1st Round"):
        self.db.execute("""INSERT INTO games(year,week,start_utc,home_school_id,away_school_id,
            home_score,away_score,neutral_site,ncaa_round,home_handicap)
            VALUES (2018,18,?,?,?,?,?,?,?,3000)""", (tip, *teams, *score, neutral, stage))

    def test_upset_different_tips_and_blank_tips_are_not_errors(self):
        self.game()
        self.game("2018-03-18T02:00", score=(61, 90))
        for tip in ("", "", " ", " "):
            self.game(tip)
        self.assertTrue(doctor.diagnose(self.db)["ok"])

    def test_duplicate_normalizes_reversed_scores_and_counts_only_disputed_finals(self):
        self.game()
        self.game(teams=(2, 1), score=(54, 74))
        self.game(score=(None, None))
        result = doctor.diagnose(self.db)
        self.assertEqual(result["counts"], {"duplicate_matchup": 1})
        self.assertEqual(result["conflicting_scores"], 0)
        self.game(teams=(2, 1), score=(55, 74))
        result = doctor.diagnose(self.db)
        self.assertEqual(result["conflicting_scores"], 1)
        self.assertEqual(len(result["errors"][0]["games"]), 4)

    def test_tournament_venue_does_not_count_unrelated_neutral_or_pending_games(self):
        self.game(neutral=False)
        self.game("2018-02-03T00:00", stage="")
        self.game("2018-03-19T00:00", score=(None, None))
        self.assertEqual(doctor.diagnose(self.db)["counts"], {"no_neutral_ncaa": 1})
        self.db.execute("UPDATE games SET ncaa_round=''")
        self.assertTrue(doctor.diagnose(self.db)["ok"])

    def test_only_closing_membership_counts_and_cli_is_read_only(self):
        self.db.executescript("""
            INSERT INTO ncaa_champions VALUES (2018,'Villanova','','','');
            INSERT INTO schools VALUES (3,'Villanova','nova',3);
            INSERT INTO rankings VALUES (2,3,1,1000,'0–0',0,0,0);
        """)
        before = self.path.read_bytes()
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(doctor.main([self.path.as_uri() + "?mode=ro&immutable=1", "--format", "json"]), 1)
        error, = json.loads(output.getvalue())["errors"]
        self.assertEqual((error["team"], error["missing"]), ("Villanova", ["rankings"]))
        self.assertEqual(before, self.path.read_bytes())
        self.db.execute("INSERT INTO rankings VALUES (1,3,2,1000,'36–4',0,0,0)")
        self.db.commit()
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(doctor.main([str(self.path)]), 0)
        self.assertIn("0 errors", out.getvalue())

    def test_serving_champion_must_be_in_both_projections_and_match_sport(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript("""
                CREATE TABLE sports(sport_id,slug);
                INSERT INTO sports VALUES(1,'cfb'),(2,'cbb');
                CREATE TABLE seasons(season_id,sport_id,year,latest_checkpoint);
                INSERT INTO seasons VALUES(1,1,2025,'FINAL'),(2,2,2025,'FINAL');
                CREATE TABLE checkpoints(checkpoint_id,season_id,code);
                INSERT INTO checkpoints VALUES(1,1,'FINAL'),(2,2,'FINAL');
                CREATE TABLE programs(program_id,canonical_name);
                INSERT INTO programs VALUES(1,'Florida'),(2,'Florida');
                CREATE TABLE rankings(checkpoint_id,program_id);
                INSERT INTO rankings VALUES(1,1),(2,2);
                CREATE TABLE season_records_summary(sport_id,year,program_id);
                INSERT INTO season_records_summary VALUES(1,2025,1);
                CREATE TABLE ncaa_champions(sport_id,year,winner);
                INSERT INTO ncaa_champions VALUES(2,2025,'Florida');
                CREATE TABLE games(game_id,season_id,home_school,away_school,home_score,away_score,
                                   start_utc,neutral_site,ncaa_round);
                INSERT INTO games VALUES(1,1,'A','B',24,23,'2025-01-02',0,''),
                                        (2,2,'A','B',80,78,'2025-01-02',1,'Final');
            """)
            error, = doctor.diagnose(db)["errors"]
            self.assertEqual(error["missing"], ["season_records_summary"])
            db.execute("INSERT INTO season_records_summary VALUES(2,2025,2)")
            self.assertTrue(doctor.diagnose(db)["ok"])
            db.execute("DELETE FROM rankings WHERE program_id=2")
            self.assertEqual(doctor.diagnose(db)["errors"][0]["missing"], ["rankings"])

    def test_roster_threshold_ledger_identity_and_snapshot_isolation(self):
        self.db.executescript("""
            INSERT INTO seasons(year,label,is_final,latest_checkpoint) VALUES (1950,'1950',1,'FINAL');
            INSERT INTO checkpoints(checkpoint_id,year,code,label,sort_order) VALUES (3,1950,'W0','Preseason',0);
            INSERT INTO schools VALUES (3,'CCNY',NULL,NULL),(4,'Unidentified',NULL,NULL);
            INSERT INTO ncaa_champions VALUES (1950,'CCNY','','','');
        """)
        ledger = ["game,home_id,away_id"]
        for i in range(27):
            self.db.execute("""INSERT INTO games(year,week,provider_game_id,home_school_id,away_school_id,
                home_score,away_score,home_division) VALUES (1950,4,?,3,?,65,55,'non-d1')""",
                (str(i), 1 if i < 14 else 2))
            ledger.append(f"{i},393,{1 if i < 14 else 2}")
        self.db.execute("""INSERT INTO provenance_blobs(path,sha256,is_public,content_type,data_zlib)
              VALUES ('/cbb/seasons/1950/excitement/baselines-v1.csv','',0,'text/csv',?)""",
              (zlib.compress("\n".join(ledger).encode()),))
        self.db.commit()
        before = self.path.read_bytes()
        target = self.path.with_name("copy.sqlite3")
        snapshot(self.path, target)
        with closing(sqlite3.connect(target)) as db, db:
            self.assertEqual(restore_rosters(db), {(1950, "UMBC"), (1950, "CCNY")})
            self.assertEqual(db.execute("SELECT provider_id,slug FROM schools WHERE school_id=3").fetchone(),
                             (393, None))
        self.assertEqual(before, self.path.read_bytes())
        self.db.execute("UPDATE schools SET provider_id=393 WHERE school_id=4")
        with self.assertRaisesRegex(ValueError, "Ambiguous identity"):
            restore_rosters(self.db)
