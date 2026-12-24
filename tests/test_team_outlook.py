"""The current team page summarizes unedited projections from the same release."""

from unittest.mock import patch

from lxml import html

from tests.test_bubble_watch import _Case
from tests.test_front_ticker import _make_db, _seed_checkpoint, _seed_sport
from tests.test_web_site import _wsgi_call
from web.render import render_program_season
from web.render_brackets import calculate_correlated

PANEL = '//section[@aria-labelledby="outlook-heading"]'


def _page(app, path):
    code, _, body = _wsgi_call(app, path)
    assert code == 200, path
    return html.fromstring(body.decode())


def _race(fx, team, conference):
    fx.con.execute("INSERT INTO season_members VALUES(?,?,1,1,'0–0',?,0)",
                   (fx.season_id, fx.ids[team], conference))
    fx.con.execute("INSERT INTO conference_sim_schedules VALUES(?,?,'[]','[]')", (fx.season_id, conference))
    fx.con.execute("INSERT INTO conference_sim_baselines VALUES(?,?,1,0,0,0,0,12.25,18,22,30,"
                   ".23,.4,.17,.25,.4,.19,10000)", (fx.season_id, fx.ids[team]))


class TeamOutlookTests(_Case):
    def test_simulator_baseline_record_order_bounds_and_unverified_rules(self):
        fx = self.season(count=100)
        _race(fx, "t1", "ACC")
        _race(fx, "t2", "UAC")
        app = fx.app()
        self.addCleanup(app.close)
        for slug, conf in (("t1", "acc"), ("t2", "uac")):
            panel, = _page(app, f"/cbb/teams/{slug}/2027").xpath(PANEL)
            href = f"/cbb/simulator?conf={conf}"
            self.assertIn(href, panel.xpath(".//a/@href"))
            row, = _page(app, href).xpath('//table[@id="race"]/tbody/tr')
            self.assertIn(row[2].text, panel.text_content())
            if conf == "acc":
                self.assertEqual([row[5].text, row[7].text], ["23.0%–25.0%", "17.0%–19.0%"])
                for value in (row[5].text, row[7].text):
                    self.assertIn(value, panel.text_content())
            else:
                self.assertNotIn("23.0%", panel.text_content())
                self.assertNotIn("17.0%", panel.text_content())

    def test_field_groups_seeds_and_unpicked_odds_match_bubble_and_bracket(self):
        fx = self.season(count=100)
        app = fx.app()
        self.addCleanup(app.close)
        bubble = _page(app, "/cbb/bubble")
        bracket = _page(app, "/cbb/bracket")
        for n, status in ((1, "Automatic"), (33, "In"), (76, "Last four in"), (77, "First four out"),
                          (81, "Next four out"), (100, "Out")):
            path = f"/cbb/teams/t{n}/2027"
            panel, = _page(app, path).xpath(PANEL)
            self.assertIn(status, panel.xpath(".//dd/text()"))
            self.assertIn("/cbb/bubble", panel.xpath(".//a/@href"))
            self.assertIn("/cbb/bracket", panel.xpath(".//a/@href"))
            if n <= 76:
                row, = bracket.xpath(f'//table[@id="advancement"]//tr[th/a/@href="{path}"]')
                self.assertIn(row[-1].text, panel.xpath(".//dd/text()"))
                if n > 32:
                    entry, = bubble.xpath(f'//table[@class="bubble-table"]//tr[th/a/@href="{path}"]')
                    self.assertIn(entry[-1].text, panel.text_content())
                    if n == 76:
                        self.assertIn("Opening Round", panel.text_content())
            else:
                self.assertNotIn("National title", panel.text_content())
                self.assertNotIn("Seed", panel.text_content())

    def test_calculate_once_per_release_and_never_use_a_fans_picks(self):
        with patch("web.render_brackets.calculate_correlated", wraps=calculate_correlated) as run:
            for _ in range(2):
                app = self.season(count=100).app()
                self.addCleanup(app.close)
                _page(app, "/cbb/teams/t1/2027?pick_r1g1=t2")
                _page(app, "/cbb/teams/t2/2027")
            self.assertEqual(run.call_count, 2)
            self.assertTrue(all(call.args[1] == {} for call in run.call_args_list))

    def test_final_started_historical_and_missing_data(self):
        for state in ("final", "started", "historical", "missing"):
            with self.subTest(state=state):
                fx = self.season(count=45 if state == "missing" else 100, is_final=state == "final")
                if state != "missing":
                    _race(fx, "t1", "ACC")
                if state == "started":
                    fx.game("t1", "t2", None, None, status="scheduled", ncaa_round="Opening Round")
                if state == "historical":
                    fx.con.execute("UPDATE sports SET current_season=2028")
                _, page = self.page(fx, "/cbb/teams/t1/2027")
                self.assertFalse(page.xpath(PANEL))

    def test_incomplete_bracket_keeps_a_valid_conference_projection(self):
        fx = self.season(count=50)
        _race(fx, "t1", "ACC")
        _, page = self.page(fx, "/cbb/teams/t1/2027")
        panel, = page.xpath(PANEL)
        self.assertEqual(panel.xpath(".//a/@href"), ["/cbb/simulator?conf=acc"])
        self.assertIn("ACC projection", panel.text_content())
        self.assertNotIn("NCAA field", panel.text_content())

    def test_football_has_only_the_projected_playoff_and_no_false_zero(self):
        db = _make_db()
        self.addCleanup(db.close)
        sport, season = _seed_sport(db, "cfb", 2026, "")
        ids = _seed_checkpoint(db, sport, season, "W5", "Week 5", 5,
                               [(f"School {i}", i, str(20 - i)) for i in range(1, 15)])
        for i, pid in enumerate(ids.values()):
            db.execute("UPDATE rankings SET conference=? WHERE program_id=?", (f"C{i % 5}", pid))
        for n in (1, 6, 14):
            panel, = html.fromstring(render_program_season(db, "cfb", f"school-{n}", 2026)).xpath(PANEL)
            self.assertEqual(panel.xpath(".//a/@href"), ["/cfb/playoff"])
            if n == 14:
                self.assertIn("Out", panel.text_content())
                self.assertNotIn("National title", panel.text_content())
            else:
                self.assertIn("Conference champion" if n == 1 else "At-large", panel.text_content())
                self.assertIn(f"#{n}", panel.text_content())
                self.assertIn("National title", panel.text_content())
