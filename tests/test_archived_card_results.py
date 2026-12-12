"""Attach results to stored picks only when fixture identity is unambiguous."""
import unittest

from lxml import html

from tests.test_movers_and_remaining import _make_db, _seed_sport
from web.forecast_cards import _ARCHIVED_GAMES, archived_card_result, recap_path
from web.render_excitement import render_pick_card


class ArchivedCardResultTests(unittest.TestCase):
    def setUp(self):
        self.db = _make_db()
        self.addCleanup(self.db.close)
        self.cfb, self.football = _seed_sport(self.db, "cfb", 2026)
        self.cbb, self.basketball = _seed_sport(self.db, "cbb", 2027)
        self.old = self.db.execute("""
            INSERT INTO seasons(sport_id,year,label,is_final,latest_checkpoint)
            VALUES (?,2026,'2025–26',1,'FINAL')
        """, (self.cbb,)).lastrowid

    def pick(self, edition="2026/week-13", *, basketball=False, slug="away-at-home", label="Conference"):
        sport, sid = ("cbb", self.cbb) if basketball else ("cfb", self.cfb)
        path = f"/{sport}/picks/{edition}/{slug}"
        day = "Nov 24, 2026 · 7:00 PM ET" if basketball else "2026 · Week 13"
        source = "/cbb/editions/2026-11-24T193000Z" if basketball else "/cfb/2026/w13/spreads"
        self.db.execute("""
            INSERT INTO picks(canonical_path,sport_id,edition,date_label,source_path,
                home_school,home_rank,home_record,home_mark,away_school,away_rank,away_record,away_mark,
                neutral_site,home_margin,win_chance,play_label,bev,share_icon_path)
            VALUES (?,?,?,?,?, 'Home','#4','7-1 (4-1)','', 'Away','#19','5-3 (2-3)','',
                0,'10.50','74%',?,'52.5 (B-)','/cfb/assets/mark.png')
        """, (path, sid, edition, day, source, label))
        return self.db.execute("""
            SELECT pk.*,s.slug AS sport_slug FROM picks pk JOIN sports s USING(sport_id) WHERE canonical_path=?
        """, (path,)).fetchone()

    def game(self, pick, **changes):
        row = dict(season_id=self.football, pick_path=pick["canonical_path"], week=13, away_school="Away",
                   home_school="Home", neutral_site=0, home_score=24, away_score=20, status="final",
                   home_handicap="-3.25", game_date="2026-11-24", home_cors_delta=-0.42, away_cors_delta=0.30,
                   bev=88.2, aev=69.3403, aev_evidence="Quarter scores")
        row.update(changes)
        columns = ",".join(row)
        placeholders = ",".join("?" for _ in row)
        return self.db.execute(f"INSERT INTO games({columns}) VALUES ({placeholders})", tuple(row.values())).lastrowid

    def page(self, pick):
        body, _ = render_pick_card(self.db, pick["canonical_path"])
        return html.fromstring(body)

    def test_impact_link_uses_only_a_verified_saved_card(self):
        pick = self.pick()
        gid = self.game(pick, archive_game_id=45)
        game = self.db.execute("SELECT * FROM games WHERE game_id=?", (gid,)).fetchone()
        self.assertEqual(recap_path(self.db, "cfb", 2026, game), pick["canonical_path"])
        self.game(pick, archive_game_id=46)
        self.assertEqual(recap_path(self.db, "cfb", 2026, game), "/cfb/picks/2026/game-45")
        self.db.execute("DELETE FROM picks")
        self.assertEqual(recap_path(self.db, "cfb", 2026, game), "/cfb/picks/2026/game-45")

    def test_render_uses_archived_line_and_bev_even_when_replay_differs(self):
        pick = self.pick()
        gid = self.game(pick)
        page = self.page(pick)
        self.assertEqual(page.xpath('//td[@class="score"]/text()'), ["20", "24"])
        self.assertEqual(page.xpath('//span[@class="rank"]/text()'), ["#19", "#4"])
        self.assertEqual(page.xpath('//span[@class="record"]/text()'), ["5-3 (2-3)", "7-1 (4-1)"])
        self.assertEqual(page.xpath('//span[@class="estimate-label"]/text()'), ["Archived CORS pick"])
        self.assertEqual(page.xpath('//p[@class="pick"]/strong/text()'), ["Home by 10.50 · 74% to win"])
        self.assertEqual(page.xpath('//span[@class="outcome"]/text()'), ["Home won by 4, 6.50 points short of the estimate."])
        self.assertEqual(page.xpath('//td[starts-with(@class,"impact")]/text()'), ["+0.30", "-0.42"])
        self.assertEqual(page.xpath('//span[@class="bev"]/strong/text()'), ["52.5 (B-)"])
        self.assertEqual(page.xpath('//span[@class="aev"]/strong/text()'), ["69.3 (B+)"])
        self.assertEqual(page.xpath('//span[@class="aev"]/strong/@title'), ["Quarter scores"])
        self.assertEqual(page.xpath('//meta[@property="og:image"]/@content'), ["https://sportsrank.top/cfb/assets/mark.png"])
        self.assertEqual(page.xpath('//link[@rel="canonical"]/@href'), ["https://sportsrank.top" + pick["canonical_path"]])
        self.assertTrue(page.xpath('string(//meta[@property="og:title"]/@content)').startswith("Final · Away 20, Home 24"))
        self.db.execute("UPDATE games SET home_score=17, home_handicap=NULL WHERE game_id=?", (gid,))
        corrected = self.page(pick)
        self.assertEqual(corrected.xpath('//td[@class="score"]/text()'), ["20", "17"])
        self.assertEqual(corrected.xpath('//p[@class="pick"]/strong/text()'), ["Home by 10.50 · 74% to win"])
        self.assertEqual(corrected.xpath('//span[@class="outcome"]/text()'), ["Away won by 3, 13.50 points better than expected."])

    def test_postgame_grade_follows_the_verified_final_and_never_an_ambiguous_match(self):
        pick = self.pick()
        self.db.execute("UPDATE picks SET aev='42.5 (C) · Quarter scores'")
        gid = self.game(pick, aev=None)
        self.assertEqual(self.page(pick).xpath('//meta[@name="sportsrank:aev"]/@content'), ["42.5"])
        self.db.execute("UPDATE games SET aev=69.3, aev_evidence='Play-by-play' WHERE game_id=?", (gid,))
        corrected = self.page(pick)
        self.assertEqual(corrected.xpath('//span[@class="bev"]/strong/text()'), ["52.5 (B-)"])
        self.assertEqual(corrected.xpath('//span[@class="aev"]/strong/text()'), ["69.3 (B+)"])
        self.assertEqual(corrected.xpath('//span[@class="aev"]/strong/@title'), ["Play-by-play"])
        self.assertEqual(corrected.xpath('//meta[@name="sportsrank:aev"]/@content'), ["69.3"])
        self.game(pick, status="scheduled", home_score=None, away_score=None)
        ambiguous = self.page(pick)
        self.assertFalse(ambiguous.xpath('//span[@class="aev"] | //meta[@name="sportsrank:aev"]'))
        self.assertEqual(ambiguous.xpath('//span[@class="bev"]/strong/text()'), ["52.5 (B-)"])

    def test_fall_spring_and_bowl_seasons_and_dated_edition_link(self):
        for day in ("2026-11-24", "2027-02-14"):
            pick = self.pick(day, basketball=True)
            gid = self.game(pick, season_id=self.basketball, game_date=day, away_score=0, home_handicap=None)
            self.assertEqual(archived_card_result(self.db, pick)["game_id"], gid)
            self.assertEqual(self.page(pick).xpath('//nav/a[.="Dated edition"]/@href'), [pick["source_path"]])
        bowl = self.pick("2026/week-16")
        gid = self.game(bowl, week=16, game_date="2027-01-01", home_score=0, away_score=0)
        self.assertEqual(archived_card_result(self.db, bowl)["game_id"], gid)

    def test_cross_sport_path_collision_cannot_supply_a_score(self):
        pick = self.pick()
        self.game(pick, season_id=self.basketball)
        self.assertIsNone(archived_card_result(self.db, pick))
        gid = self.game(pick)
        self.assertEqual(archived_card_result(self.db, pick)["game_id"], gid)

    def test_conflicts_cancellations_or_incomplete_scores_leave_the_forecast_intact(self):
        cases = [
            dict(home_school="Away", away_school="Home"), dict(home_school="Other"), dict(away_school="Other"),
            dict(neutral_site=1), dict(week=12), dict(home_score=None), dict(away_score=None),
            dict(status="scheduled"), dict(status="cancelled"), dict(status="cancelled", home_score=None, away_score=None),
            dict(pick_path=""), dict(pick_path="/cfb/picks/2026/week-14/rematch"),
        ]
        for i, changes in enumerate(cases):
            with self.subTest(changes=changes):
                pick = self.pick(slug=f"fixture-{i}")
                self.game(pick, **changes)
                self.assertIsNone(archived_card_result(self.db, pick))
                page = self.page(pick)
                self.assertFalse(page.xpath('//td[@class="score"] | //span[@class="aev"]'))
                self.assertEqual(page.xpath('//p[@class="pick"]/strong/text()'), ["Home by 10.50 · 74% to win"])
        for label in ("Conference · Cancelled", "Cancelled"):
            pick = self.pick(slug=f"cancelled-{len(label)}", label=label)
            self.game(pick)
            self.assertIsNone(archived_card_result(self.db, pick))

    def test_rematches_and_duplicates_are_decided_before_status_filters(self):
        first, second = self.pick(), self.pick("2026/week-15")
        a, b = self.game(first), self.game(second, week=15)
        self.game(first, pick_path="")
        self.assertEqual(archived_card_result(self.db, first)["game_id"], a)
        self.assertEqual(archived_card_result(self.db, second)["game_id"], b)
        self.game(first, home_score=None, away_score=None, status="scheduled")
        self.game(second, week=15)
        for pick in (first, second):
            self.assertIsNone(archived_card_result(self.db, pick))
            self.assertFalse(self.page(pick).xpath('//td[@class="score"]'))

    def test_missing_or_zero_impact_does_not_block_a_final(self):
        for i, changes in enumerate(((None, None), (0, 0), (0.35, None))):
            pick = self.pick(slug=f"impact-{i}")
            self.game(pick, home_cors_delta=changes[0], away_cors_delta=changes[1])
            row = archived_card_result(self.db, pick)
            self.assertEqual((row["home_cors_delta"], row["away_cors_delta"]), changes)

    def test_unreliable_edition_or_date_cannot_reassign_a_game(self):
        for edition, day, season in (("2026-11-24", "2026-11-24", self.old),
                                     ("2027-02-14", "2027-02-14", self.old),
                                     ("2026-12-10", "2026-12-11", self.basketball),
                                     ("2026-02-30", "2026-02-30", self.old)):
            pick = self.pick(edition, basketball=True)
            self.game(pick, season_id=season, game_date=day)
            self.assertIsNone(archived_card_result(self.db, pick))
        pick = self.pick()
        self.game(pick)
        for changes in (dict(edition="2025/week-13"), dict(canonical_path=""), dict(sport_slug="cbb")):
            self.assertIsNone(archived_card_result(self.db, {**pick, **changes}))

    def test_partial_index_and_previous_serving_database(self):
        pick = self.pick()
        gid = self.game(pick)
        plan = self.db.execute("EXPLAIN QUERY PLAN " + _ARCHIVED_GAMES,
                               (self.cfb, "cfb", pick["canonical_path"])).fetchall()
        self.assertTrue(any("idx_games_pick_path" in step["detail"] for step in plan))
        self.db.execute("DROP INDEX idx_games_pick_path")
        self.db.execute("ALTER TABLE games DROP COLUMN impact_provisional")
        self.assertEqual(archived_card_result(self.db, pick)["game_id"], gid)
        self.assertEqual(self.page(pick).xpath('//td[@class="score"]/text()'), ["20", "24"])
