"""Single-game bubble projections against independent final-score replays."""

from pathlib import Path

from lxml import html

from tests.test_bubble_watch import CUTOFF, _Case
from tests.test_web_site import _wsgi_call
from web.bubble_scenarios import game_outcomes, upcoming_games
from web.render_brackets import field_selection

NEXT = "2027-01-21T01:00:00+00:00"  # Jan 20 at 8 PM Eastern
GUIDE = '//section[@id="who-gets-bumped"]'


def _read(app, path="/cbb/bubble"):
    code, _, body = _wsgi_call(app, path)
    assert code == 200, path
    return html.fromstring(body.decode())


def _teams(doc):
    return {Path(href).parent.name for href in doc.xpath('//table[@id="advancement"]//tbody/tr/th/a/@href')}


class BubbleScenarios(_Case):
    def test_compact_moves_keep_the_cut_and_leave_deeper_positions_to_team_guides(self):
        fx = self.season(count=100)
        for visitor in ("t75", "t79"):
            fx.game("t1", visitor, None, None, start=NEXT, status="scheduled")
        app = fx.app()
        self.addCleanup(app.close)
        rise, fall = _read(app).xpath(GUIDE + "//article")
        self.assertEqual(rise.xpath("p//a/text()"), ["Team 77", "Team 75"])
        self.assertEqual(rise.xpath("details//tbody/tr/th/text()"),
                         ["Team 76", "Team 78", "Team 79", "Team 80", "Team 81"])
        self.assertEqual(rise.xpath("details//tr[th='Team 76']/td/text()"), ["Last in", "↑ Safe"])
        self.assertEqual(rise.xpath("details//tr[th='Team 81']/td/text()"), ["5th out", "↑ 4th out"])
        self.assertEqual(fall.xpath("details//tr[th='Team 75']/td/text()"), ["Safe", "↓ Last in", "—"])
        personal = _read(app, "/cbb/bubble?team=t84")
        self.assertIn("Team 84 · 8th out", personal.xpath(GUIDE + "//h2")[0].text_content())
        self.assertIn("↑ 7th out", personal.xpath(GUIDE + "//article/p/span/text()"))

    def test_rooting_guide_shows_an_idle_teams_moves_and_excludes_unrelated_games(self):
        fx = self.season(count=100)
        # Team 78 (second out) rises if 77 loses, and falls if 79 wins.
        for visitor in ("t77", "t79", "t2"):
            fx.game("t1", visitor, None, None, start=NEXT, status="scheduled")
        fx.game("t1", "t80", None, None, start="2027-01-25", date_only=1, status="scheduled")
        app = fx.app()
        self.addCleanup(app.close)
        url = "/cbb/bubble?team=t78&day=2027-01-20"
        doc = _read(app, url)
        self.assertEqual(doc.xpath(GUIDE + '//select[@name="team"]/option[@selected]/@value'), ["t78"])
        self.assertEqual(doc.xpath(GUIDE + '//select[@name="day"]/option[@selected]/@value'), ["2027-01-20"])
        self.assertFalse(doc.xpath(GUIDE + '//select[@name="team"]/option[@value="t1"]'))
        self.assertIn("Team 78 · 2nd out", doc.xpath(GUIDE)[0].text_content())
        first, second = doc.xpath(GUIDE + "//article")
        self.assertEqual(first.xpath("p/strong/text()"), ["If Team 77 wins", "Root for Team 1"])
        self.assertEqual(first.xpath('p/span/text()'), ["Stays 2nd out", "↑ 1st out"])
        self.assertEqual(second.xpath('p/span/text()'), ["↓ 3rd out", "Stays 2nd out"])
        self.assertEqual(second.xpath("p/strong/text()"), ["If Team 79 wins", "Root for Team 1"])
        general = _read(app)
        original = general.xpath(GUIDE + "//article")[0]
        self.assertEqual(first.xpath('p/*[@class="bump-chance"]/text()'),
                         original.xpath('p/*[@class="bump-chance"]/text()'))
        self.assertFalse(first.xpath("details//tr[th='Team 78']"))
        self.assertEqual(_read(app, "/cbb/bubble?team=bogus").xpath(GUIDE + '//article/h3/text()'),
                         general.xpath(GUIDE + '//article/h3/text()'))

    def test_every_movement_matches_a_final_score_replay_including_crossing_the_cut(self):
        fx = self.season(count=100)
        fx.game("t76", "t79", None, None, neutral=1, start=NEXT, status="scheduled")
        con = self.reader(fx)
        selection = field_selection(con, 2027)
        game, = upcoming_games(con, fx.season_id, CUTOFF)["2027-01-20"]
        for outcome, scores in zip(game_outcomes(selection, game), [(60, 70), (70, 60)], strict=True):
            replay = self.season(count=100)
            replay.game("t76", "t79", *scores, neutral=1)
            actual = field_selection(self.reader(replay), 2027)
            self.assertEqual(outcome.positions, {row["slug"]: i for i, row in enumerate(actual.at_large + actual.out)})
        _, doc = self.page(fx, "/cbb/bubble?team=t76")
        self.assertIn("Team 76 · Last in", doc.xpath(GUIDE)[0].text_content())
        self.assertIn("↓ 24th out", doc.xpath(GUIDE + "//article/p[1]")[0].text_content())

    def test_movement_without_a_swap_and_no_preference(self):
        fx = self.season(count=79)
        # Both teams are a half-win outside the field. The winner can pass the other without getting in.
        for team in ("t78", "t79"):
            fx.game(team, "t45", 60, 70, neutral=1)
        fx.game("t78", "t79", None, None, neutral=1, start=NEXT, status="scheduled")
        fx.game("t1", "t2", None, None, start="2027-01-25", date_only=1, status="scheduled")
        app = fx.app()
        self.addCleanup(app.close)
        doc = _read(app, "/cbb/bubble?team=t78&day=2027-01-25")
        self.assertFalse(doc.xpath(GUIDE + "//article"))
        self.assertIn("No games move Team 78", doc.xpath(GUIDE)[0].text_content())
        self.assertTrue(doc.xpath(GUIDE + '//select[@name="team"]'))
        general = _read(app)
        card, = general.xpath(GUIDE + "/details//article")
        self.assertEqual(card.xpath("details//tr[th='Team 78']/td/text()"), ["2nd out", "↓ 3rd out"])
        self.assertEqual(card.xpath("details//thead/tr/th/text()"), ["Team", "Now", "Team 79 wins"])
        doc = _read(app, "/cbb/bubble?team=t78")
        self.assertIn("Root for Team 78", doc.xpath(GUIDE)[0].text_content())
        self.assertFalse(doc.xpath(GUIDE + '//article//b[@class="bump-in"]'))

        fx = self.season(count=100)
        # Either winner moves ahead of idle Team 74. Neither outcome is preferable.
        fx.game("t76", "t75", None, None, start=NEXT, status="scheduled")
        app = fx.app()
        self.addCleanup(app.close)
        doc = _read(app, "/cbb/bubble?team=t74")
        self.assertNotIn("Root for", doc.xpath(GUIDE)[0].text_content())
        self.assertEqual(doc.xpath(GUIDE + "//article/p/span/text()"), ["↓ Bid #43"] * 2)
        table, = _read(app).xpath(GUIDE + "//article/details/table")
        self.assertEqual(table.xpath("thead/tr/th/text()"), ["Team", "Now", "Team 75 wins", "Team 76 wins"])
        self.assertFalse(table.xpath("tbody/tr[th='Team 74']"))
        self.assertEqual(table.xpath("tbody/tr[th='Team 78']/td/text()"), ["2nd out", "↑ 1st out", "↑ 1st out"])

    def test_game_chances_follow_the_issued_spread_without_changing_the_swap(self):
        fx = self.season(count=100)
        for handicap in ("-3.50", "7.25", "0.00"):
            fx.game("t76", "t77", None, None, start=NEXT, status="scheduled")
            fx.con.execute("UPDATE games SET home_handicap=? WHERE game_id=last_insert_rowid()", (handicap,))
        _, doc = self.page(fx, "/cbb/bubble")
        cards = doc.xpath(GUIDE + "//article")
        self.assertEqual(len(cards), 3)
        headings = ("Team 77 at Team 76 (-3.5)", "Team 77 (-7.25) at Team 76", "Team 77 at Team 76 (Pick’em)")
        for card, heading, chances in zip(cards, headings,
                                         (["36.8%", "63.2%"], ["75.6%", "24.4%"], ["50.0%", "50.0%"])):
            self.assertEqual(card.xpath("h3/text()"), [heading])
            self.assertEqual(card.xpath('string(div)'), "Jan 20 · 8:00 PM ET")
            self.assertNotIn("CORS spread", card.text_content())
            self.assertEqual(card.xpath('p/*[@class="bump-chance"]/text()'), chances)
            self.assertEqual(card.xpath("p[1]//a/text()"), ["Team 77", "Team 76"])
            self.assertIn("Field unchanged", card.xpath("p[2]")[0].text_content())

    def test_missing_spread_uses_ratings_and_the_actual_site_with_an_estimate_label(self):
        fx = self.season(count=100)
        fx.court("t76", 6.)
        for neutral in (0, 1):
            fx.game("t76", "t77", None, None, neutral=neutral, start=NEXT, status="scheduled")
        fx.game("t1", "t77", None, None, start=NEXT, status="scheduled")
        _, doc = self.page(fx, "/cbb/bubble")
        home, neutral, longshot = doc.xpath(GUIDE + "//article")
        for card, heading, chances in ((home, "Team 77 at Team 76 (-7)", ["25.2%", "74.8%"]),
                                       (neutral, "Team 77 vs. Team 76 (-1)", ["46.2%", "53.8%"])):
            self.assertEqual(card.xpath("h3/text()"), [heading])
            self.assertIn("Estimated", card.xpath("string(div)"))
            self.assertNotIn("CORS spread", card.text_content())
            self.assertEqual(card.xpath('p/*[@class="bump-chance"]/text()'), chances)
        self.assertEqual(longshot.xpath('p/*[@class="bump-chance"]/text()'), ["<0.1%", ">99.9%"])

    def test_either_winner_matches_replaying_a_final_and_leaves_bracket_unchanged(self):
        # With equal WAB, Teams 1–32 hold auto bids, 76 is last in, 77 first out.
        # The winner can displace an idle team or the loser can let an idle team in.
        for home, away in (("t1", "t77"), ("t76", "t1"), ("t76", "t77"), ("t77", "t78")):
            with self.subTest(home=home, away=away):
                fx = self.season(count=100)
                fx.game(home, away, None, None, start=NEXT, status="scheduled")
                app = fx.app()
                self.addCleanup(app.close)
                before = _teams(_read(app, "/cbb/bracket"))
                self.assertEqual(len(before), 76)
                doc = _read(app)
                self.assertEqual(_teams(_read(app, "/cbb/bracket")), before)
                card, = doc.xpath(GUIDE + "//article")
                self.assertEqual(card.xpath("p/strong/text()"),
                                 [f"If Team {slug[1:]} wins" for slug in (away, home)])
                for line, scores in zip(card.xpath("p"), [(60, 70), (70, 60)]):
                    replay = self.season(count=100)
                    replay.game(home, away, *scores)
                    field = field_selection(self.reader(replay), 2027)
                    after = {row["slug"] for row in field.at_large + field.automatic}
                    links = [Path(href).parent.name for href in line.xpath(".//a/@href")]
                    self.assertEqual(links, sorted(after - before) + sorted(before - after))
                    self.assertEqual("Field unchanged" in line.text_content(), after == before)

    def test_court_and_neutral_site_can_decide_a_tie_at_the_cut(self):
        # Team 45 has the bubble rating. Team 76 starts a half-win behind the cut.
        # Winning on a neutral floor restores the tie and Team 76 wins it on CORS.
        fx = self.season(count=100)
        fx.game("t76", "t45", 60, 70, neutral=1)
        fx.court("t76", 6.)
        # Against Team 41 (four points above the bubble), a six-point home advantage
        # makes a win worth less than half a win. The three-point default would let 76 in.
        fx.game("t76", "t41", None, None, start=NEXT, status="scheduled")
        fx.game("t76", "t45", None, None, neutral=1, start=NEXT, status="scheduled")
        _, doc = self.page(fx, "/cbb/bubble")
        home, neutral = doc.xpath(GUIDE + "//article")
        self.assertEqual(home.xpath("p[2]//a/text()"), ["Team 78", "Team 41"])
        self.assertEqual(neutral.xpath("h3/text()"), ["Team 45 (-31) vs. Team 76"])
        self.assertEqual(neutral.xpath("p[2]//a/text()"), ["Team 76", "Team 45"])

    def test_next_two_eastern_dates_and_selected_date_only_game(self):
        fx = self.season(count=100)
        for start, status in ((CUTOFF, "scheduled"), (NEXT, "cancelled"), (NEXT, "scheduled"),
                              ("2027-01-22T01:00:00+00:00", "scheduled")):
            fx.game("t1", "t77", None, None, start=start, status=status)
        fx.game("t1", "t78", None, None, start="2027-01-24", date_only=1, status="scheduled")
        fx.game("t1", "t79", None, None, start="2027-01-19", date_only=1, status="scheduled")
        fx.game("t1", "Unranked", None, None, start=NEXT, status="scheduled")
        fx.game("t1", "t80", 70, 60, start=NEXT)
        app = fx.app()
        self.addCleanup(app.close)
        doc = _read(app)
        self.assertEqual(doc.xpath(GUIDE + '//select[@name="day"]/option/@value'),
                         ["", "2027-01-20", "2027-01-21", "2027-01-24"])
        self.assertEqual(doc.xpath(GUIDE + '//article/div/text()'), ["Jan 20 · 8:00 PM ET", "Jan 21 · 8:00 PM ET"])
        chosen = _read(app, "/cbb/bubble?day=2027-01-24")
        self.assertEqual(chosen.xpath(GUIDE + '//article/div/text()'), ["Jan 24"])
        self.assertEqual(chosen.xpath(GUIDE + '//article/h3/text()'), ["Team 78 at Team 1 (-80)"])
        invalid = _read(app, "/cbb/bubble?day=not-a-date")
        self.assertEqual(invalid.xpath(GUIDE + '//article/h3/text()'), doc.xpath(GUIDE + '//article/h3/text()'))

    def test_no_swaps_and_no_remaining_games(self):
        fx = self.season(count=100)
        fx.game("t1", "t2", None, None, start=NEXT, status="scheduled")
        _, doc = self.page(fx, "/cbb/bubble")
        self.assertFalse(doc.xpath(GUIDE + "//article"))
        self.assertIn("No projected at-large bids change", doc.xpath(GUIDE)[0].text_content())
        for final, tournament in ((False, False), (True, False), (False, True)):
            fx = self.season(count=100, is_final=final)
            if final or tournament:
                fx.game("t1", "t77", None, None, start=NEXT, status="scheduled",
                        ncaa_round="Opening Round" if tournament else "")
            _, doc = self.page(fx, "/cbb/bubble")
            self.assertFalse(doc.xpath(GUIDE))

    def test_busy_slate_keeps_every_swap_and_links_to_the_actual_cut(self):
        fx = self.season(count=100)
        for n in range(1, 7):
            fx.game(f"t{n}", f"t{76 + n}", None, None, start=NEXT, status="scheduled")
        _, doc = self.page(fx, "/cbb/bubble")
        self.assertEqual(len(doc.xpath(GUIDE + "/div/article")), 4)
        self.assertEqual(doc.xpath(GUIDE + "//details//h3/text()"), ["Team 81 at Team 5 (-79)", "Team 82 at Team 6 (-79)"])
        self.assertEqual(doc.xpath(GUIDE + '//a[@href="#cut-line"]/text()'), ["Jump to the cut line"])
        self.assertEqual(doc.xpath('//tr[@id="cut-line"]//span/text()'), ["Cut line"])
