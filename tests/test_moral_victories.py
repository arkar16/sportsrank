import re
import sqlite3
import unittest

from tests.archive_site import app, document, get
from web.impact_index import build_impact_index
from web.render_moral import moral_record
from web.schema import init_database


def rows(page, section):
    return [[re.sub(r"\s+", " ", cell.text_content()).strip() for cell in row]
            for row in page.xpath(f"//section[@id='{section}']//tbody/tr")]


class MoralIndexTests(unittest.TestCase):
    """A loss that raises the rating is a moral victory. A win that lowers it is hollow."""

    def setUp(self):
        self.con = c = sqlite3.connect(":memory:")
        self.addCleanup(c.close)
        c.row_factory = sqlite3.Row
        init_database(c)
        c.execute("INSERT INTO sports VALUES (1,'cfb','Football','FBS',2000,'','')")
        c.execute("INSERT INTO seasons(season_id,sport_id,year,label,latest_checkpoint,is_final,home_advantage) VALUES(1,1,2000,'2000','FINAL',1,2.5)")
        c.execute("INSERT INTO checkpoints(checkpoint_id,season_id,code,label,sort_order) VALUES(1,1,'FINAL','Final',9)")
        for i, name in enumerate("AB", 1):
            c.execute("INSERT INTO programs(program_id,sport_id,slug,canonical_name) VALUES(?,1,?,?)", (i, name.lower(), name))
            c.execute("INSERT INTO rankings(checkpoint_id,program_id,rank,rating,rating_num,record_text,conference) "
                      "VALUES(1,?,?,?,?,'0-0','X')", (i, i, str(20 - i), 20 - i))
        c.executemany(
            "INSERT INTO games(season_id,week,home_school,away_school,home_program_id,away_program_id,"
            "home_score,away_score,home_cors_delta,away_cors_delta) VALUES(1,1,'A',?,1,?,?,?,?,?)",
            [
                ("B", 2, 21, 20, -1.5, 1.25),   # A's win is hollow and B's loss is a moral victory.
                ("B", 2, 30, 3, 0.5, -0.75),    # An ordinary win and loss.
                ("B", 2, 7, 7, -0.25, 0.25),    # A tie has no winner, but it still moves both ratings.
                ("Z", None, 9, 0, -0.5, None),  # An unrated opponent: only A's change is stored.
                ("B", 2, 14, 10, None, None),   # No stored change, so it is left out.
                ("B", 2, None, None, None, None),
            ])
        build_impact_index(c)

    def test_games_keep_only_the_changes_that_contradict_the_result(self):
        found = self.con.execute("SELECT moral,hollow FROM game_impact ORDER BY game_id").fetchall()
        self.assertEqual([tuple(r) for r in found], [(1.25, 1.5), (None, None), (None, None), (None, 0.5), (None, None)])

    def test_team_seasons_count_every_rated_game(self):
        a, b = self.con.execute("SELECT * FROM moral_seasons ORDER BY program_id").fetchall()
        fields = ("games", "wins", "losses", "up", "down", "moral_wins", "hollow_wins", "change", "loss_change")
        self.assertEqual(tuple(a[f] for f in fields), (4, 3, 0, 1, 3, 0, 2, -1.75, 0))
        self.assertEqual(tuple(b[f] for f in fields), (3, 0, 2, 2, 1, 1, 0, 0.75, 0.5))
        self.assertEqual((moral_record(a), moral_record(b)), ("1–3", "2–1"))
        self.assertEqual(moral_record({"games": 5, "up": 2, "down": 2}), "2–2–1")

    def test_all_seasons_team_view_excludes_active_season_to_match_game_panels(self):
        from lxml import html as lxml_html
        from web.render_moral import render_moral

        con = sqlite3.connect(":memory:")
        self.addCleanup(con.close)
        con.row_factory = sqlite3.Row
        init_database(con)
        con.execute("INSERT INTO sports VALUES (1,'cfb','Football','FBS',2001,'','')")
        con.executemany(
            "INSERT INTO seasons(season_id,sport_id,year,label,latest_checkpoint,is_final,home_advantage) "
            "VALUES(?,1,?,?,?,?,2.5)",
            [(1, 2000, "2000", "FINAL", 1), (2, 2001, "2001", "W5", 0)],
        )
        con.executemany(
            "INSERT INTO checkpoints(checkpoint_id,season_id,code,label,sort_order) VALUES(?,?,?,?,?)",
            [(1, 1, "FINAL", "Final", 9), (2, 2, "W5", "Week 5", 5)],
        )
        for i, name in enumerate("AB", 1):
            con.execute("INSERT INTO programs(program_id,sport_id,slug,canonical_name) VALUES(?,1,?,?)", (i, name.lower(), name))
            for cp in (1, 2):
                con.execute(
                    "INSERT INTO rankings(checkpoint_id,program_id,rank,rating,rating_num,record_text,conference) "
                    "VALUES(?,?,?,?,?,'1-0','X')",
                    (cp, i, i, str(20 - i), 20 - i),
                )
        con.executemany(
            "INSERT INTO games(season_id,week,home_school,away_school,home_program_id,away_program_id,"
            "home_score,away_score,home_cors_delta,away_cors_delta) VALUES(?,?,?,?,1,2,?,?,?,?)",
            [
                (1, 1, "A", "B", 21, 20, -1.5, 1.25),   # Closed 2000: moral victory for B
                (2, 5, "A", "B", 24, 23, -2.5, 2.25),   # Active 2001: moral victory for B
            ],
        )
        build_impact_index(con)

        # All-seasons view for team B must exclude unclosed 2001 in BOTH the team table and game panels.
        all_doc = lxml_html.fromstring(render_moral(con, "cfb", {"team": "b"}))
        self.assertEqual([r[0] for r in rows(all_doc, "team")], ["2000"])
        self.assertEqual([r[0] for r in rows(all_doc, "moral-victories")], ["2000"])
        self.assertNotIn("2001", all_doc.xpath("string(//section[@id='team'])"))
        self.assertIn("Moral record 1–0.", all_doc.xpath("string(//section[@id='team'])"))

        # Selecting the active season explicitly includes 2001 in both panels.
        active_doc = lxml_html.fromstring(render_moral(con, "cfb", {"team": "b", "season": "2001"}))
        self.assertEqual([r[0] for r in rows(active_doc, "team")], ["2001"])
        self.assertEqual([r[0] for r in rows(active_doc, "moral-victories")], ["2001"])


class MoralPageTests(unittest.TestCase):
    def page(self, url):
        return document(url)

    def test_team_seasons_agree_with_the_stored_games(self):
        """Recount every team season from the games in Python, apart from the SQL that built the table."""
        con, counts = app()._db(), {}
        for g in con.execute("SELECT * FROM games WHERE home_score IS NOT NULL AND away_score IS NOT NULL"):
            margin = g["home_score"] - g["away_score"]
            for pid, own, delta in ((g["home_program_id"], margin, g["home_cors_delta"]),
                                    (g["away_program_id"], -margin, g["away_cors_delta"])):
                if pid is not None and delta is not None:
                    row = counts.setdefault((g["season_id"], pid), [0] * 7)
                    for i, hit in enumerate((True, own > 0, own < 0, delta > 0, delta < 0,
                                             own < 0 < delta, own > 0 > delta)):
                        row[i] += hit
        stored = {(r[0], r[1]): list(r)[2:] for r in con.execute(
            "SELECT season_id,program_id,games,wins,losses,up,down,moral_wins,hollow_wins "
            "FROM moral_seasons JOIN seasons USING(sport_id,year)")}
        members = {tuple(r) for r in con.execute("SELECT season_id,program_id FROM season_members")}
        self.assertEqual(stored, {key: row for key, row in counts.items() if key in members})
        self.assertGreater(len(stored), 30_000)

    def test_front_page_lists_games_seasons_and_champions(self):
        for sport in ("cfb", "cbb"):
            with self.subTest(sport=sport):
                page = self.page(f"/{sport}/moral-victories")
                self.assertEqual(page.xpath("//header//a[@aria-current='page']/@href"), [f"/{sport}/moral-victories"])
                for section, size in (("moral-victories", 25), ("hollow-wins", 25), ("solid", 15), ("better", 15), ("worse", 15)):
                    self.assertEqual(len(rows(page, section)), size, section)
                changes = [float(r[3]) for r in rows(page, "moral-victories")]
                self.assertEqual(changes, sorted(changes, reverse=True))
                self.assertTrue(all(value > 0 for value in changes))
                self.assertTrue(all(r[3].startswith("−") for r in rows(page, "hollow-wins")))
                self.assertTrue(all(" lost to " in r[1] for r in rows(page, "moral-victories")))
        football = rows(self.page("/cfb/moral-victories"), "moral-victories")
        self.assertIn(["2007", "Arkansas State lost to Texas", "21–13", "+6.75", "+41.6", "at Texas"], football)

    def test_solid_wins_rank_winners_with_the_fewest_hollow_wins(self):
        for sport, minimum in (("cfb", 8), ("cbb", 20)):
            with self.subTest(sport=sport):
                expected = sorted(
                    ((r["hollow_wins"] - r["wins"], r["hollow_wins"], -r["change"]) for r in app()._db().execute(
                        "SELECT ms.* FROM moral_seasons ms JOIN sports USING(sport_id) "
                        "WHERE slug=? AND closed=1 AND games>=?", (sport, minimum))))[:15]
                shown = rows(self.page(f"/{sport}/moral-victories"), "solid")
                self.assertEqual([(int(r[4]), int(r[5])) for r in shown], [(-solid, hollow) for solid, hollow, _ in expected])
        football = rows(self.page("/cfb/moral-victories"), "solid")
        self.assertEqual(football[0], ["2025", "Texas Tech", "12–2", "12–2", "12", "0", "5"])

    def test_champions_have_the_best_moral_record_of_their_season(self):
        page = self.page("/cfb/moral-victories")
        champion = next(r for r in rows(page, "champions") if r[0] == "2007")
        standings = rows(self.page("/cfb/moral-victories?season=2007"), "teams")

        def share(text):
            up, down = map(int, text.split("–")[:2])
            return up / (up + down)

        self.assertEqual(champion[1], "Kansas")
        self.assertEqual(share(champion[3]), max(share(r[2]) for r in standings))

    def test_filters_narrow_to_a_season_and_a_team(self):
        page = self.page("/cfb/moral-victories?season=2007&team=lsu")
        self.assertEqual(rows(page, "team"), [["2007", "12–2", "4–10", "0", "4", "8", "4"]])
        self.assertEqual(len(rows(page, "hollow-wins")), 8)
        self.assertTrue(all(r[1].startswith("LSU beat ") for r in rows(page, "hollow-wins")))
        self.assertIn("No qualifying games.", page.xpath("string(//section[@id='moral-victories'])"))
        team = self.page("/cfb/teams/lsu/2007")
        link, = team.xpath("//nav[@aria-label='Related records']/a[starts-with(., 'Moral record')]")
        self.assertEqual((link.text, link.get("href")),
                         ("Moral record 4–10", "/cfb/moral-victories?season=2007&team=lsu"))

    def test_unknown_filters_are_safe(self):
        page = get("/cfb/moral-victories?season=abc&team=%3Cscript%3Ex").decode()
        self.assertIn("No team matches “&lt;script&gt;x”.", page)
        self.assertNotIn("<script>x", page)


if __name__ == "__main__":
    unittest.main()
