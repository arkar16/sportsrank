"""Team season pages: the basketball Live row, per-game rating changes and the movement callout."""

from __future__ import annotations

from contextlib import closing
from decimal import Decimal
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest

from lxml import html

from tests.archive_site import skip_preview_cards
from tests.test_web_site import _build_fixture_site, _wsgi_call
from web.app import create_app
from web.export_db import export_database


def _game(week, home, away, home_score=None, away_score=None, *, home_delta=None, away_delta=None,
          handicap=None, start="", neutral=0, status="", date="", date_only=0):
    return dict(week=week, home=home, away=away, home_score=home_score, away_score=away_score,
                home_delta=home_delta, away_delta=away_delta, handicap=handicap, start=start,
                neutral=neutral, status=status, date=date, date_only=date_only)


class TeamMovementTests(unittest.TestCase):
    SOURCE = "updates to opponents’ ratings and the overall rating scale"
    AROUND = "With its rating unchanged, the move in rank came from other teams’ ratings changing around it."

    def setUp(self):
        skip_preview_cards(self)
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        site = root / "website"
        self.db_path = root / "sportsrank.sqlite3"
        _build_fixture_site(site)
        export_database(site, self.db_path, release_id="test-team-movement")
        self.app = create_app(self.db_path, site)

    def tearDown(self):
        self.app.close()
        self._tmp.cleanup()

    def _season(self, sport, year, checkpoints, games, *, is_final=False, divisions=None, cutoffs=None):
        """Insert one season. Checkpoint rows are (school, rank, rating, record)."""
        divisions = divisions or {}
        cutoffs = cutoffs or {}
        with closing(sqlite3.connect(self.db_path)) as db, db:
            sport_id, = db.execute("SELECT sport_id FROM sports WHERE slug=?", (sport,)).fetchone()
            label = str(year) if sport == "cfb" else f"{year - 1}–{str(year)[-2:]}"
            season_id = db.execute(
                "INSERT INTO seasons(sport_id,year,label,is_final,latest_checkpoint,updated_at) VALUES(?,?,?,?,?,?)",
                (sport_id, year, label, int(is_final), next(reversed(checkpoints)), f"{year}-01-31T12:00:00+00:00"),
            ).lastrowid
            programs = {}

            def program(school):
                if school not in programs:
                    db.execute("INSERT OR IGNORE INTO programs(sport_id,slug,canonical_name) VALUES(?,?,?)",
                               (sport_id, school.lower().replace(" ", "-"), school))
                    programs[school], = db.execute(
                        "SELECT program_id FROM programs WHERE sport_id=? AND canonical_name=?", (sport_id, school)
                    ).fetchone()
                return programs[school]

            for code, rows in checkpoints.items():
                if code.startswith("W"):
                    order = int(code[1:])
                    name = "Preseason" if sport == "cbb" and code == "W0" else f"Week {order}"
                else:
                    order = {"PRESEASON": -1, "LIVE": 9990, "FINAL": 9999}[code]
                    name = code.title()
                checkpoint_id = db.execute(
                    "INSERT INTO checkpoints(season_id,code,label,sort_order,cutoff_utc) VALUES(?,?,?,?,?)",
                    (season_id, code, name, order, cutoffs.get(code, "")),
                ).lastrowid
                for school, rank, rating, record in rows:
                    db.execute(
                        "INSERT INTO rankings(checkpoint_id,program_id,rank,rating,rating_num,record_text,conference) "
                        "VALUES(?,?,?,?,?,?,'SEC')",
                        (checkpoint_id, program(school), rank, rating, float(rating), record),
                    )
            for g in games:
                # Opponents outside the rankings (non-Division I) have no program and no rating change.
                home_id = None if g["home"] in divisions else program(g["home"])
                away_id = None if g["away"] in divisions else program(g["away"])
                db.execute(
                    "INSERT INTO games(season_id,week,home_school,away_school,home_program_id,away_program_id,"
                    "home_score,away_score,home_cors_delta,away_cors_delta,home_handicap,start_utc,neutral_site,status,"
                    "home_division,away_division,game_date,date_only) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (season_id, g["week"], g["home"], g["away"], home_id, away_id, g["home_score"], g["away_score"],
                     g["home_delta"], g["away_delta"], g["handicap"], g["start"], g["neutral"], g["status"],
                     divisions.get(g["home"], "fbs"), divisions.get(g["away"], "fbs"), g["date"], g["date_only"]),
                )

    def _page(self, path):
        status, _, body = _wsgi_call(self.app, path)
        self.assertEqual(status, 200, path)
        return html.fromstring(body.decode())

    def _log(self, page):
        """Checkpoint rows as {label: (rank, rating, record)} and game rows as dicts by column header."""
        table, = page.xpath('//table[@aria-label="Rankings and games"]')
        heads = [th.xpath("string(text())").strip() for th in table.xpath("thead/tr/th")]
        checkpoints, games = {}, []
        for body in table.xpath("tbody"):
            rows = body.xpath("tr")
            first = [cell.text_content().strip() for cell in rows[0]]
            checkpoints[first[0]] = tuple(first[1:4])
            for i, row in enumerate(rows):
                cells = [cell.text_content().strip() for cell in row]
                if i:
                    cells = first[:4] + cells
                self.assertEqual(len(cells), len(heads))
                record = dict(zip(heads, cells))
                if record["Opponent"] not in ("—", "No game listed"):
                    games.append(record)
        return heads, checkpoints, games

    def _callout(self, page):
        found = page.xpath('//section[@class="team-movement"]')
        if not found:
            return None
        return " ".join(" ".join(block.text_content().split()) for block in found[0].iter("h2", "p", "li"))

    def _rankings_movement(self, path, school):
        table, = self._page(path).xpath('//table[@aria-labelledby="cors-ranking"]')
        row, = [tr for tr in table.xpath("tbody/tr") if tr[1].text_content().strip() == school]
        return row[2].text_content(), row[3].text_content(), row[4].text_content()

    def _assert_reconciles(self, page, base_label, latest_label):
        """Callout figures equal the checkpoint rows and the per-game column."""
        _, checkpoints, games = self._log(page)
        text = self._callout(page)
        base_rank, base_rating, _ = checkpoints[base_label]
        rank, rating, _ = checkpoints[latest_label]
        self.assertIn(f"No. {rank}", text)
        self.assertIn(rating, text)
        if base_rank != "—":
            self.assertIn(base_rating, text)
            total = Decimal(rating) - Decimal(base_rating)
            items = re.findall(r"(?:Won|Lost|Tied) (\d+–\d+) (?:vs|at) (.+?): ([+-]?\d+\.\d\d|no rating change recorded)", text)
            shown = Decimal(0)
            for score, opponent, change in items:
                row, = [g for g in games if g["Opponent"].startswith(opponent) and g["Score"] == score]
                self.assertEqual(row["Rating change"], "—" if change.startswith("no") else change)
                if not change.startswith("no"):
                    shown += Decimal(change)
            if "did not play" in text:
                self.assertEqual(items, [])
                self.assertIn(f"({total:+.2f})" if total else "stayed at", text)
            else:
                rest = re.search(r"(?:The other|offset by|all of the) ([+-]\d+\.\d\d)", text)
                self.assertEqual(shown + (Decimal(rest[1]) if rest else 0), total)
            # Every remainder names the same source, and an unchanged rating explains a rank move.
            remainders = re.findall(r"The other |offset by |all of the |all of its rating change ", text)
            self.assertEqual(text.count(f"from {self.SOURCE}."), len(remainders))
            self.assertEqual(self.AROUND in text, not total and base_rank != rank)
        return text

    def test_basketball_live_row_follows_latest_week_and_current_games_stay_upcoming(self):
        schools = ("Kansas", "Iona", "Spalding")
        ranks = {code: [("Duke", rank, rating, record), *((s, 10 + i, "1.00", "1–1") for i, s in enumerate(schools[:2]))]
                 for code, rank, rating, record in (("W0", 5, "10.00", "0–0"), ("W1", 4, "11.00", "0–0"),
                                                    ("W2", 6, "10.50", "1–0"), ("LIVE", 3, "12.40", "3–0"))}
        self._season("cbb", 2030, ranks, [
            _game(1, "Duke", "Kansas", 70, 65, home_delta=0.5, away_delta=-0.5, handicap="-2.0",
                  start="2029-11-05T00:00:00+00:00"),
            _game(2, "Duke", "Iona", 88, 60, home_delta=1.234, away_delta=-1.1, handicap="-9.5",
                  start="2029-11-12T00:00:00+00:00"),
            _game(2, "Duke", "Spalding", 99, 40, start="2029-11-13T00:00:00+00:00"),
            _game(2, "Kansas", "Duke", handicap="3.5", start="2029-11-16T00:00:00+00:00"),
            _game(3, "Iona", "Duke", handicap="8.0", start="2029-11-20T00:00:00+00:00"),
        ], divisions={"Spalding": "non-d1"})

        page = self._page("/cbb/teams/duke/2030")
        heads, checkpoints, games = self._log(page)
        self.assertEqual(list(checkpoints), ["Preseason", "Week 1", "Week 2", "Live", "Week 3"])
        self.assertEqual(checkpoints["Live"], ("3", "12.40", "3–0"))
        self.assertEqual(checkpoints["Week 3"], ("—", "—", "—"))
        self.assertEqual(len(games), 5)
        self.assertEqual(len({(g["Week"], g["Opponent"], g["Site"]) for g in games}), 5)
        self.assertIn("Win chance", heads)
        self.assertIn("Rating change", heads)
        by_opponent = {(g["Week"], g["Opponent"]): g for g in games}
        # Week 2 is the current week, so its unplayed game is still ahead and has a win chance.
        self.assertRegex(by_opponent["Week 2", "Kansas"]["Win chance"], r"^\d+%$")
        self.assertRegex(by_opponent["Week 3", "Iona"]["Win chance"], r"^\d+%$")
        self.assertEqual(by_opponent["Week 2", "Iona"]["Win chance"], "—")
        self.assertEqual(page.xpath('//tr[@id="remaining-schedule"]/td[1]')[0].text_content().strip(), "Kansas")
        self.assertEqual([by_opponent[key]["Rating change"] for key in (
            ("Week 1", "Kansas"), ("Week 2", "Iona"), ("Week 2", "Spalding"), ("Week 2", "Kansas"), ("Week 3", "Iona"),
        )], ["+0.50", "+1.23", "—", "—", "—"])
        # Two completed and two remaining games with chances under 1 each.
        self.assertRegex(page.xpath('string(//*[@id="projected-season-record"]/strong)'), r"^[34]\.\d–[01]\.\d$")

        text = self._assert_reconciles(page, "Week 2", "Live")
        self.assertEqual(text, (
            "Latest movement From Week 2 to the live ranking, Duke rose from No. 6 to No. 3 (+3) and its CORS rating "
            "rose from 10.50 to 12.40 (+1.90). Rating change from each game since Week 2: Won 88–60 vs Iona: +1.23 "
            "Won 99–40 vs Spalding: no rating change recorded The other +0.67 came from updates to opponents’ ratings "
            "and the overall rating scale."
        ))
        self.assertEqual(self._rankings_movement("/cbb/seasons/2030", "Duke"), ("+3", "+1.90", "12.40"))

    def test_active_football_page_explains_the_week_and_keeps_its_smoke_marker(self):
        self._season("cfb", 2030, {
            "PRESEASON": [("Alabama", 3, "18.00", "0-0"), ("Auburn", 9, "9.00", "0-0"), ("Oregon", 2, "19.00", "0-0"),
                          ("Georgia", 4, "15.00", "0-0")],
            "W1": [("Alabama", 2, "20.00", "1-0"), ("Auburn", 9, "8.00", "0-1"), ("Oregon", 3, "18.00", "1-0"),
                   ("Georgia", 4, "15.00", "1-0")],
            "W2": [("Alabama", 1, "22.50", "2-0"), ("Oregon", 2, "18.40", "1-0"), ("Georgia", 4, "15.00", "1-0"),
                   ("Texas", 5, "10.00", "1-0"), ("Auburn", 10, "7.00", "0-2")],
        }, [
            _game(1, "Alabama", "Auburn", 21, 20, home_delta=1.0, away_delta=-1.0, handicap="-7.0"),
            _game(1, "Oregon", "Georgia", 30, 3, home_delta=-0.2, away_delta=0.2),
            _game(2, "Alabama", "Samford", 30, 10, home_delta=1.751, away_delta=None),
            _game(2, "Texas", "Auburn", 14, 10, home_delta=0.3, away_delta=-0.3, neutral=1),
            _game(3, "Georgia", "Alabama", handicap="4.5"),
        ], divisions={"Samford": "fcs"})

        page = self._page("/cfb/teams/alabama/2030")
        self.assertEqual(page.xpath('//h1/span/@data-program'), ["Alabama"])
        heads, checkpoints, games = self._log(page)
        self.assertEqual(list(checkpoints), ["Preseason", "Week 1", "Week 2", "Week 3"])
        self.assertNotIn("Live", checkpoints)
        self.assertEqual([g["Rating change"] for g in games], ["+1.00", "+1.75", "—"])
        self.assertEqual([g["Win chance"] for g in games][:2], ["—", "—"])
        self.assertRegex(games[2]["Win chance"], r"^\d+%$")
        text = self._assert_reconciles(page, "Week 1", "Week 2")
        self.assertEqual(text, (
            "Latest movement From Week 1 to Week 2, Alabama rose from No. 2 to No. 1 (+1) and its CORS rating rose "
            "from 20.00 to 22.50 (+2.50). Rating change from each game since Week 1: Won 30–10 vs Samford: +1.75 "
            "The other +0.75 came from updates to opponents’ ratings and the overall rating scale."
        ))
        self.assertEqual(self._rankings_movement("/cfb/2030", "Alabama"), ("+1", "+2.50", "22.50"))
        # The callout sits above the log, under its own heading.
        headings = page.xpath("//h2/text()")
        start = headings.index("Latest movement")
        self.assertEqual(headings[start + 1], "Weekly rankings and games")
        section, = page.xpath('//section[@class="team-movement"]')
        self.assertEqual(section.get("aria-labelledby"), section.find("h2").get("id"))
        self.assertEqual(section.getnext().text_content(), "Weekly rankings and games")

        # Losing at a neutral site and an away loss read from the team's side.
        auburn = self._assert_reconciles(self._page("/cfb/teams/auburn/2030"), "Week 1", "Week 2")
        self.assertIn("Auburn fell from No. 9 to No. 10 (-1) and its CORS rating fell from 8.00 to 7.00 (-1.00).", auburn)
        self.assertIn("Lost 10–14 vs Texas: -0.30", auburn)
        self.assertIn("The other -0.70 came from", auburn)

        # The publisher's smoke page keeps its marker.
        self.assertEqual(self._page("/cfb/teams/alabama/2026").xpath('//h1/span/@data-program'), ["Alabama"])

    def test_movement_from_opponents_only_no_movement_and_new_to_rankings(self):
        self._season("cfb", 2031, {
            "W1": [("Alabama", 1, "20.00", "1-0"), ("Oregon", 3, "18.00", "1-0"), ("Georgia", 4, "15.00", "1-0"),
                   ("Auburn", 2, "19.00", "1-0")],
            "W2": [("Alabama", 1, "21.00", "2-0"), ("Oregon", 2, "18.40", "1-0"), ("Georgia", 4, "15.00", "1-0"),
                   ("Texas", 5, "10.00", "1-0"), ("Auburn", 3, "18.10", "1-1")],
        }, [
            _game(1, "Oregon", "Georgia", 30, 3, home_delta=0.4, away_delta=-0.4),
            _game(2, "Alabama", "Auburn", 24, 17, home_delta=1.0, away_delta=-0.9),
            _game(2, "Texas", "Rice", 45, 0, home_delta=0.0042, away_delta=0.0),
        ])

        oregon = self._page("/cfb/teams/oregon/2031")
        self.assertEqual(self._assert_reconciles(oregon, "Week 1", "Week 2"), (
            "Latest movement From Week 1 to Week 2, Oregon rose from No. 3 to No. 2 (+1) and its CORS rating rose "
            "from 18.00 to 18.40 (+0.40). Oregon did not play in that time, so all of its rating change came from "
            "updates to opponents’ ratings and the overall rating scale."
        ))
        self.assertEqual(self._rankings_movement("/cfb/2031", "Oregon"), ("+1", "+0.40", "18.40"))

        georgia = self._callout(self._page("/cfb/teams/georgia/2031"))
        self.assertEqual(georgia, (
            "Latest movement From Week 1 to Week 2, Georgia held at No. 4 and its CORS rating stayed at 15.00. "
            "Georgia did not play in that time."
        ))
        self.assertEqual(self._rankings_movement("/cfb/2031", "Georgia"), ("0", "0.00", "15.00"))

        texas_page = self._page("/cfb/teams/texas/2031")
        self.assertEqual(self._callout(texas_page), (
            "Latest movement Texas entered the rankings at No. 5 with a CORS rating of 10.00; it was not ranked in "
            "Week 1. Rating change from each game since Week 1: Won 45–0 vs Rice: 0.00"
        ))
        self.assertEqual(self._log(texas_page)[2][0]["Rating change"], "0.00")
        self.assertEqual(self._rankings_movement("/cfb/2031", "Texas"), ("—", "—", "10.00"))

        # The game total matches the movement exactly, so there is no remainder note.
        alabama = self._assert_reconciles(self._page("/cfb/teams/alabama/2031"), "Week 1", "Week 2")
        self.assertIn("held at No. 1 and its CORS rating rose from 20.00 to 21.00 (+1.00).", alabama)
        self.assertNotIn("The other", alabama)

    def test_completed_historical_season_shows_game_changes_without_a_callout(self):
        self._season("cfb", 1975, {
            "PRESEASON": [("Alabama", 6, "25.87", "0-0"), ("Missouri", 20, "10.00", "0-0")],
            "W1": [("Alabama", 8, "20.07", "0-1"), ("Missouri", 12, "15.00", "1-0")],
            "FINAL": [("Alabama", 3, "30.00", "11-1"), ("Missouri", 25, "8.00", "6-5")],
        }, [_game(1, "Alabama", "Missouri", 7, 20, home_delta=-5.8125, away_delta=5.8125, handicap="-16.64")],
            is_final=True)

        page = self._page("/cfb/teams/alabama/1975")
        self.assertIsNone(self._callout(page))
        heads, checkpoints, games = self._log(page)
        self.assertEqual(list(checkpoints), ["Preseason", "Week 1", "Final"])
        self.assertNotIn("Win chance", heads)
        self.assertEqual([g["Rating change"] for g in games], ["-5.81"])
        self.assertEqual(page.xpath("//h2/text()").count("Weekly rankings and games"), 0)

        # A final basketball season with an old LIVE checkpoint would still list it before Final.
        cbb = {"W0": [("Duke", 2, "10.00", "0–0")], "W1": [("Duke", 1, "11.00", "1–0")],
               "LIVE": [("Duke", 1, "11.50", "2–0")], "FINAL": [("Duke", 1, "12.00", "30–2")]}
        self._season("cbb", 2001, cbb, [_game(1, "Duke", "Iona", 80, 60, home_delta=0.5, away_delta=-0.5)], is_final=True)
        page = self._page("/cbb/teams/duke/2001")
        self.assertIsNone(self._callout(page))
        self.assertEqual(list(self._log(page)[1]), ["Preseason", "Week 1", "Live", "Final"])

    def test_seasons_without_stored_game_changes_or_a_comparison_have_neither(self):
        self._season("cfb", 2032, {"PRESEASON": [("Alabama", 1, "20.00", "0-0")]},
                     [_game(1, "Alabama", "Auburn", handicap="-10.0")])
        page = self._page("/cfb/teams/alabama/2032")
        self.assertIsNone(self._callout(page))
        self.assertNotIn("Rating change", self._log(page)[0])
        # The fixture's active season has no stored game changes either, so its columns are unchanged.
        heads = self._log(self._page("/cfb/teams/alabama/2026"))[0]
        self.assertNotIn("Rating change", heads)

    def _stale_season(self, year, live_cutoff):
        ranked = [("Kansas", 20, "1.00", "0–1"), ("Iona", 21, "1.00", "0–0"), ("Rice", 22, "1.00", "0–0"),
                  ("Yale", 23, "1.00", "0–0")]
        self._season("cbb", year, {
            "W0": [("Duke", 5, "10.00", "0–0"), *ranked],
            "W1": [("Duke", 4, "11.00", "1–0"), *ranked],
            "LIVE": [("Duke", 3, "11.50", "1–0"), *ranked],
        }, [
            _game(0, "Duke", "Kansas", 70, 60, home_delta=1.0, away_delta=-1.0,
                  start="2039-11-05T00:00:00+00:00", date="2039-11-04"),
            # A bracket placeholder and an unflagged postponement, both dated before the live ranking's day.
            _game(1, "Duke", "TBD", start="2039-11-08T19:00:00+00:00", date="2039-11-08"),
            _game(1, "Duke", "Iona", handicap="-4.0", start="2039-11-10T05:00:00+00:00", date="2039-11-10", date_only=1),
            # Tipped off on the live ranking's day with no final yet.
            _game(1, "Duke", "Rice", handicap="-6.0", start="2039-11-11T23:00:00+00:00", date="2039-11-11"),
            _game(2, "Yale", "Duke", handicap="2.0", start="2039-11-15T00:00:00+00:00", date="2039-11-14"),
        ], divisions={"TBD": ""}, cutoffs={
            "W0": "2039-11-02T11:00:00+00:00", "W1": "2039-11-09T11:00:00+00:00", "LIVE": live_cutoff,
        })
        page = self._page(f"/cbb/teams/duke/{year}")
        _, _, games = self._log(page)
        anchor = page.xpath('string(//tr[@id="remaining-schedule"]/td[1])').strip()
        projected = page.xpath('string(//*[@id="projected-season-record"]/strong)')
        return {g["Opponent"].split()[0]: g for g in games}, anchor, sum(map(float, projected.split("–")))

    def test_basketball_games_dated_before_the_latest_ranking_without_a_score_are_not_upcoming(self):
        # The live cutoff is 7:30 PM Eastern on Nov 11.
        games, anchor, projected_games = self._stale_season(2040, "2039-11-12T00:30:00+00:00")
        for stale in ("TBD", "Iona"):
            self.assertEqual((games[stale]["Score"], games[stale]["Win chance"]), ("No result", "—"))
        self.assertRegex(games["Rice"]["Win chance"], r"^\d+%$")
        self.assertEqual(games["Rice"]["Score"], "—")
        self.assertRegex(games["Yale"]["Win chance"], r"^\d+%$")
        self.assertEqual(anchor, "Rice")
        # One game played and two ahead; the stale Iona game is not projected.
        self.assertAlmostEqual(projected_games, 3.0)

        # Without a live cutoff, the newest weekly cutoff (Nov 9) still dates the placeholder as stale.
        games, anchor, projected_games = self._stale_season(2041, "")
        self.assertEqual(games["TBD"]["Score"], "No result")
        self.assertRegex(games["Iona"]["Win chance"], r"^\d+%$")
        self.assertEqual(anchor, "Iona")
        self.assertAlmostEqual(projected_games, 4.0)

    def test_basketball_movement_matches_games_to_checkpoints_by_start_time(self):
        cutoffs = {"W0": "2041-11-04T11:00:00+00:00", "W1": "2041-11-11T11:00:00+00:00",
                   "W2": "2041-11-18T11:00:00+00:00", "LIVE": "2041-11-13T03:00:00+00:00"}
        games = [
            _game(0, "Duke", "Kansas", 70, 60, home_delta=0.5, away_delta=-0.5, start="2041-11-06T00:00:00+00:00"),
            # Week 0 by number, but it started within six hours of Week 1's cutoff, so Week 1 left it out.
            _game(0, "Iona", "Duke", 50, 80, home_delta=-0.3, away_delta=0.4, start="2041-11-11T08:00:00+00:00"),
            # Two hours before the live cutoff: the live ranking takes it in.
            _game(1, "Duke", "Rice", 75, 70, home_delta=0.2, away_delta=-0.2, start="2041-11-13T01:00:00+00:00"),
            # After the live cutoff.
            _game(1, "Duke", "Yale", 90, 50, home_delta=0.1, away_delta=-0.1, start="2041-11-13T04:00:00+00:00"),
        ]
        others = [("Kansas", 20, "1.00", "0–0"), ("Iona", 21, "1.00", "0–0"), ("Rice", 22, "1.00", "0–0"),
                  ("Yale", 23, "1.00", "0–0")]
        duke = {"W0": ("Duke", 5, "10.00", "0–0"), "W1": ("Duke", 4, "10.80", "1–0"),
                "W2": ("Duke", 3, "11.70", "4–0"), "LIVE": ("Duke", 3, "11.60", "3–0")}
        for year, codes, since, until, expected in (
            (2042, ("W0", "W1"), "Preseason", "Week 1", ["Kansas"]),
            (2043, ("W0", "W1", "W2"), "Week 1", "Week 2", ["Iona", "Rice", "Yale"]),
            (2044, ("W0", "W1", "LIVE"), "Week 1", "Live", ["Iona", "Rice"]),
        ):
            with self.subTest(until=until):
                self._season("cbb", year, {code: [duke[code], *others] for code in codes}, games,
                             cutoffs={code: cutoffs[code] for code in codes})
                text = self._assert_reconciles(self._page(f"/cbb/teams/duke/{year}"), since, until)
                listed = re.findall(r"(?:Won|Lost) \d+–\d+ (?:vs|at) (\w+):", text)
                self.assertEqual(listed, expected)
        self.assertIn("Won 80–50 at Iona: +0.40", text)

    def test_movement_sentences_without_game_changes_or_rating_change(self):
        self._season("cfb", 2033, {
            "W1": [("Dayton", 120, "2.84", "1-0"), ("Utah Tech", 271, "-6.08", "0-1"), ("Little Rock", 304, "-8.43", "0-1"),
                   ("Old Dominion", 150, "0.35", "1-0"), ("Navy", 10, "1.00", "1-0")],
            "W2": [("Dayton", 119, "2.84", "1-0"), ("Utah Tech", 245, "-4.86", "0-1"), ("Little Rock", 308, "-8.48", "0-1"),
                   ("Old Dominion", 149, "0.35", "1-1"), ("Navy", 11, "1.00", "2-0")],
        }, [
            _game(1, "Idaho", "Utah Tech", 70, 60, home_delta=0.5, away_delta=-0.5),
            _game(1, "Idaho", "Little Rock", 70, 60, home_delta=0.5, away_delta=-0.5),
            _game(2, "Utah Tech", "Bethesda", 124, 54),
            _game(2, "Little Rock", "Arkansas Baptist", 82, 47),
            _game(2, "Little Rock", "Lane College", 88, 58),
            _game(2, "Old Dominion", "Hampton", 71, 59, home_delta=-0.15, away_delta=0.15),
            _game(2, "Virginia Tech", "Old Dominion", 70, 61, home_delta=-0.31, away_delta=0.31),
            _game(2, "Navy", "Army", 60, 50, home_delta=0.2, away_delta=-0.2),
        ], divisions={"Bethesda": "non-d1", "Arkansas Baptist": "non-d1", "Lane College": "non-d1"})
        source = self.SOURCE
        expected = {
            "dayton": (
                "From Week 1 to Week 2, Dayton rose from No. 120 to No. 119 (+1) and its CORS rating stayed at 2.84. "
                f"Dayton did not play in that time. {self.AROUND}"
            ),
            "utah-tech": (
                "From Week 1 to Week 2, Utah Tech rose from No. 271 to No. 245 (+26) and its CORS rating rose from "
                "-6.08 to -4.86 (+1.22). Rating change from each game since Week 1: Won 124–54 vs Bethesda: no rating "
                f"change recorded That game has no recorded rating change, so all of the +1.22 came from {source}."
            ),
            "little-rock": (
                "From Week 1 to Week 2, Little Rock fell from No. 304 to No. 308 (-4) and its CORS rating fell from "
                "-8.43 to -8.48 (-0.05). Rating change from each game since Week 1: Won 82–47 vs Arkansas Baptist: no "
                "rating change recorded Won 88–58 vs Lane College: no rating change recorded None of these games has "
                f"a recorded rating change, so all of the -0.05 came from {source}."
            ),
            "old-dominion": (
                "From Week 1 to Week 2, Old Dominion rose from No. 150 to No. 149 (+1) and its CORS rating stayed at "
                "0.35. Rating change from each game since Week 1: Won 71–59 vs Hampton: -0.15 Lost 61–70 at Virginia "
                f"Tech: +0.31 The game changes were offset by -0.16 from {source}. {self.AROUND}"
            ),
            "navy": (
                "From Week 1 to Week 2, Navy fell from No. 10 to No. 11 (-1) and its CORS rating stayed at 1.00. "
                "Rating change from each game since Week 1: Won 60–50 vs Army: +0.20 The game’s change was offset by "
                f"-0.20 from {source}. {self.AROUND}"
            ),
        }
        for slug, text in expected.items():
            with self.subTest(slug):
                page = self._page(f"/cfb/teams/{slug}/2033")
                self.assertEqual(self._assert_reconciles(page, "Week 1", "Week 2"), f"Latest movement {text}")

    def test_basketball_live_ranking_before_any_weekly_ranking_follows_the_preseason(self):
        games = [_game(1, "Duke", "Iona", handicap="-3.0"), _game(2, "Duke", "Rice", handicap="-5.0")]
        self._season("cbb", 2045, {"LIVE": [("Duke", 3, "12.00", "0–0")]}, games)
        self.assertEqual(list(self._log(self._page("/cbb/teams/duke/2045"))[1]), ["Live", "Week 1", "Week 2"])
        self._season("cbb", 2046, {"PRESEASON": [("Duke", 4, "11.00", "0–0")], "LIVE": [("Duke", 3, "12.00", "0–0")]},
                     games)
        self.assertEqual(list(self._log(self._page("/cbb/teams/duke/2046"))[1]),
                         ["Preseason", "Live", "Week 1", "Week 2"])


if __name__ == "__main__":
    unittest.main()
