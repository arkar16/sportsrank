"""Estimated NET pages on databases with no NET, without single-game inputs, and with them."""

from lxml import html

from tests.test_bubble_watch import CUTOFF, _Case
from tests.test_web_site import _wsgi_call
from web.render_net import log5_game_wab
from web.team_sheets import format_wab

NEXT = "2027-01-21T01:00:00+00:00"  # Jan 20 at 8 PM Eastern
GUIDE = '//section[@id="who-gets-bumped"]'
SCHEDULE = '//table[@aria-label="Rankings and games"]'
GAME_INPUTS = {"cbb_net_snapshots": ("bubble_pythag",), "cbb_net_rankings": ("net_off_eff", "net_def_eff")}


def efficiencies(n):
    return 120 - .25 * n, 90 + .2 * n


def odds(off, defense):
    return (off / defense) ** 11.5


BUBBLE = odds(*efficiencies(55)) / (1 + odds(*efficiencies(55)))


def credit(n, site, won, bubble=BUBBLE):
    """Log5 in odds form, written independently of the renderer."""
    edge = {"home": 1.013, "neutral": 1., "away": .987}[site]
    away = {"home": .987, "neutral": 1., "away": 1.013}[site]
    off, defense = efficiencies(n)
    against = odds(off * away, defense * edge) * (1 - bubble * edge) / (bubble * edge)
    chance = against / (1 + against)
    return chance if won else chance - 1


def table_rows(table):
    return [[cell.text_content() for cell in row] for row in table.xpath("tbody/tr")]


def columns(table):
    return table.xpath("thead/tr/th/text()")


class NetUserInterface(_Case):
    def net_season(self, mode, count=120):
        """Team n is No. n in CORS, Estimated NET and Estimated NCAA WAB."""
        fx = self.season(count=count)
        con = fx.con
        for table, names in GAME_INPUTS.items():
            present = {row[1] for row in con.execute(f"PRAGMA table_info({table})")}
            for name in names:
                if mode == "v15" and name not in present:
                    con.execute(f"ALTER TABLE {table} ADD COLUMN {name} REAL")
                elif mode != "v15" and name in present:
                    con.execute(f"ALTER TABLE {table} DROP COLUMN {name}")
        if mode:
            con.execute("""INSERT INTO cbb_net_snapshots(season_id,as_of_date,baseline_date,cutoff_utc,
                model_version,games_counted,box_score_games) VALUES(?,'2027-01-20','2027-01-19',?,'net-est-v2',600,600)""",
                (fx.season_id, CUTOFF))
            con.executemany("""INSERT INTO cbb_net_rankings(season_id,program_id,rank,prev_rank,combined_score,
                efficiency,efficiency_rank,value,value_rank,wins,losses,q1_w,q1_l,wab,wab_rank,prev_wab_rank)
                VALUES(?,?,?,?,0,0,?,0,?,9,4,1,2,?,?,?)""",
                [(fx.season_id, fx.ids[f"t{n}"], n, n, n, n, (60 - n) / 10, n, n) for n in range(1, count + 1)])
        if mode == "v15":
            con.execute("UPDATE cbb_net_snapshots SET bubble_pythag=?", (BUBBLE,))
            con.executemany("UPDATE cbb_net_rankings SET net_off_eff=?,net_def_eff=? WHERE program_id=?",
                            [(*efficiencies(n), fx.ids[f"t{n}"]) for n in range(1, count + 1)])
        return fx

    def getter(self, fx):
        app = fx.app()
        self.addCleanup(app.close)

        def get(path, expected=200):
            code, _, body = _wsgi_call(app, path)
            self.assertEqual(code, expected, path)
            return html.fromstring(body.decode())

        return get

    def move(self, fx, slug, **values):
        fx.con.execute(f"UPDATE cbb_net_rankings SET {','.join(f'{k}=?' for k in values)} WHERE program_id=?",
                       (*values.values(), fx.ids[slug]))

    def test_single_game_credit_by_hand(self):
        for n in (1, 55, 120):
            for site in ("home", "neutral", "away"):
                for won in (True, False):
                    self.assertAlmostEqual(log5_game_wab(BUBBLE, *efficiencies(n), site, won),
                                           credit(n, site, won), places=12)
        # The reference team is even with itself on a neutral floor, and road wins earn more.
        self.assertAlmostEqual(log5_game_wab(BUBBLE, *efficiencies(55), "neutral", True), .5)
        self.assertGreater(credit(55, "away", True), credit(55, "home", True))
        for bubble in (0., 1.):
            for site in ("home", "neutral", "away"):
                self.assertTrue(0 <= log5_game_wab(bubble, 0., 100., site, True) <= 1)

    def test_wab_rank_change_sits_beside_wab_on_every_net_table(self):
        for mode in ("v14", "v15"):
            fx = self.net_season(mode)
            self.move(fx, "t33", prev_wab_rank=40)
            self.move(fx, "t34", prev_wab_rank=None)
            get = self.getter(fx)
            rankings = get("/cbb/net")
            pool, automatic = get("/cbb/bubble?view=net").xpath('//table[@class="bubble-table"]')
            for table in (rankings.xpath('//table[@class="bubble-table"]')[0], pool, automatic,
                          get("/cbb/teams/t33/2027").xpath('//section[@aria-labelledby="net-heading"]//table')[0]):
                heads = columns(table)
                at = heads.index("Est. WAB")
                self.assertEqual(heads[at + 1], "Δ WAB")
                rows = [row for row in table_rows(table) if len(row) > 1]
                self.assertEqual({len(row) for row in rows}, {len(heads)})
                if table is not automatic:
                    row = next(row for row in rows if "Team 33" in row or len(rows) == 1)
                    self.assertEqual(row[at:at + 2], ["+2.70", "↑ +7"])
            self.assertEqual(table_rows(pool)[1][2:4], ["+2.60", "—"])
            self.assertEqual(pool.xpath('tbody/tr[@id="cut-line"]/th/@colspan'), [str(len(columns(pool)))])
            self.assertIn("Δ WAB shows", rankings.text_content())
            self.assertIn("No. 33 in Estimated NCAA WAB", get("/cbb/teams/t33/2027").text_content())
            empty = get("/cbb/net?conf=none")
            self.assertEqual(empty.xpath("//tbody/tr/td/@colspan"), [str(len(empty.xpath("//thead/tr/th")))])

    def test_scenarios_need_single_game_inputs_and_an_upcoming_slate(self):
        for mode, scheduled, efficient in (("v14", True, False), ("v15", False, True), ("v15", True, False)):
            fx = self.net_season(mode)
            if scheduled:
                fx.game("t1", "t77", None, None, start=NEXT, status="scheduled")
            if mode == "v15" and not efficient:
                fx.con.execute("UPDATE cbb_net_rankings SET net_off_eff=NULL")
            get = self.getter(fx)
            self.assertFalse(get("/cbb/bubble?view=net").xpath(GUIDE))
            self.assertEqual(bool(get("/cbb/bubble").xpath(GUIDE)), scheduled)

    def test_net_scenarios_match_a_replay_of_each_result(self):
        games = [("t76", "t79", 1), ("t1", "t77", 0), ("t75", "t50", 0), ("t78", "t60", 0)]
        fx = self.net_season("v15")
        for home, away, neutral in games:
            fx.game(home, away, None, None, neutral=neutral, start=NEXT, status="scheduled")
        get = self.getter(fx)
        doc = get("/cbb/bubble?view=net")
        cards = {card.xpath("string(h3)").split(" (")[0].split(" at ")[0].split(" vs.")[0]: card
                 for card in doc.xpath(GUIDE + "//article")}
        self.assertEqual(len(cards), len(games))
        swaps = 0
        for home, away, neutral in games:
            h, a = int(home[1:]), int(away[1:])
            sites = ("neutral", "neutral") if neutral else ("home", "away")
            card = cards[f"Team {a}"]
            for line, away_won in zip(card.xpath("p"), (True, False), strict=True):
                wab = {n: (60 - n) / 10 for n in range(33, 121)}
                for team, opponent, site, won in ((h, a, sites[0], not away_won), (a, h, sites[1], away_won)):
                    if team in wab:
                        wab[team] += credit(opponent, site, won)
                order = sorted(wab, key=lambda n: (-wab[n], n))
                incoming = sorted(set(order[:44]) - set(range(33, 77)))
                displaced = sorted(set(range(33, 77)) - set(order[:44]))
                swaps += bool(incoming)
                self.assertEqual(line.xpath(".//a/text()"), [f"Team {n}" for n in incoming + displaced])
                self.assertEqual("Field unchanged" in line.text_content(), not incoming)
                self.assertIn(f"If Team {a if away_won else h} wins", line.text_content())
        self.assertGreater(swaps, 3)
        self.assertIn("One result at a time, with ratings and automatic bids fixed", doc.xpath(GUIDE)[0].text_content())

    def test_net_scenarios_start_from_the_net_cut_line(self):
        fx = self.net_season("v15")
        # Team 90 is well outside the CORS field but holds the last bid by Estimated NCAA WAB.
        self.move(fx, "t90", wab=-1.55)
        fx.game("t120", "t90", None, None, start=NEXT, status="scheduled")
        get = self.getter(fx)
        net = get("/cbb/bubble?view=net")
        rows = [r for r in table_rows(net.xpath('//table[@class="bubble-table"]')[0]) if len(r) > 1]
        self.assertEqual([r[0] for r in rows[42:45]], ["Team 75", "Team 90", "Team 76"])
        card, = net.xpath(GUIDE + "//article")
        self.assertEqual(card.xpath("p[2]//a/text()"), ["Team 76", "Team 90"])

    def test_net_scenario_filters_keep_the_view(self):
        fx = self.net_season("v15")
        fx.game("t1", "t77", None, None, start=NEXT, status="scheduled")
        fx.game("t1", "t78", None, None, start="2027-01-25", date_only=1, status="scheduled")
        get = self.getter(fx)
        doc = get("/cbb/bubble?view=net&team=t78&day=2027-01-25")
        form, = doc.xpath(GUIDE + "//form")
        self.assertEqual(form.get("action"), "/cbb/bubble#who-gets-bumped")
        self.assertEqual(form.xpath('input[@type="hidden"]/@name'), ["view"])
        self.assertEqual(form.xpath('input[@name="view"]/@value'), ["net"])
        self.assertEqual(form.xpath('.//select/option[@selected]/@value'), ["t78", "2027-01-25"])
        self.assertIn("Team 78 · 2nd out", doc.xpath(GUIDE)[0].text_content())
        self.assertEqual(doc.xpath(GUIDE + "//article/div/text()"), ["Jan 25"])
        self.assertIn("Root for Team 78", doc.xpath(GUIDE)[0].text_content())
        bogus = get("/cbb/bubble?view=net&team=bogus&day=bogus")
        self.assertEqual(len(bogus.xpath(GUIDE + "//article")), 2)
        self.assertFalse(get("/cbb/bubble").xpath(GUIDE + "//input"))

    def test_schedule_shows_the_quadrant_and_credit_of_each_counted_result(self):
        for mode in (None, "v14", "v15"):
            fx = self.net_season(mode)
            fx.game("t1", "t31", 80, 70)                      # Q2 at home
            fx.game("t40", "t1", 75, 72)                      # Q1 away
            fx.game("t1", "t60", 81, 60, neutral=1)           # Q2 neutral
            fx.game("t1", "Somewhere State", 90, 40, away_division="non-d1")
            fx.game("t1", "t9", 90, 40, status="cancelled")
            fx.game("t1", "t2", None, None, start=NEXT, status="scheduled")
            get = self.getter(fx)
            table, = get("/cbb/teams/t1/2027").xpath(SCHEDULE)
            heads = columns(table)
            self.assertEqual("Quad" in "".join(heads), bool(mode))
            self.assertEqual("Est. WAB" in "".join(heads), mode == "v15")
            rows = table.xpath("tbody/tr")
            # Later games in a week leave the four ranking columns to its rowspan.
            for row in rows:
                self.assertEqual(len(row) + (0 if row.xpath('th[@scope="rowgroup"]') else 4), len(heads))
            if not mode:
                self.assertNotIn("NET", table.text_content())
                continue
            added = 1 + (mode == "v15")
            at = next(i for i, h in enumerate(heads) if h.startswith("Quad")) - len(heads)
            opponent_at = heads.index("Opponent") - len(heads)
            by_opponent = {row[opponent_at]: row[at:at + added] if at + added else row[at:]
                           for row in table_rows(table)}
            expected = {"t31": (2, credit(31, "home", True)), "t40": (1, credit(40, "away", False)),
                        "t60": (2, credit(60, "neutral", True))}
            for opponent in ("t31", "t40", "t60", "Somewhere State", "t9", "t2"):
                quad, value = expected.get(opponent, (None, None))
                cells = ["—"] * 2 if quad is None else [f"Q{quad}", format_wab(value)]
                self.assertEqual(by_opponent[opponent], cells[:added], (mode, opponent))
            self.assertLess(credit(40, "away", False), 0)

    def test_net_movers_order_filter_and_view_switch(self):
        for mode in ("v14", "v15"):
            fx = self.net_season(mode)
            for slug, prev in (("t10", 40), ("t40", 10), ("t90", 110), ("t110", 90), ("t5", None)):
                self.move(fx, slug, prev_rank=prev)
            self.move(fx, "t20", prev_wab_rank=70)
            self.move(fx, "t70", prev_wab_rank=20)
            get = self.getter(fx)
            switch = '//p[@class="bubble-views"]'
            cors = get("/cbb/movers")
            self.assertEqual(cors.xpath(switch + "/strong/text()"), ["CORS movers"])
            self.assertEqual(cors.xpath(switch + "/a/@href"), ["/cbb/movers?metric=net"])
            doc = get("/cbb/movers?metric=net")
            self.assertEqual(doc.xpath(switch + "/strong/text()"), ["Estimated NET movers"])
            self.assertEqual(doc.xpath(switch + "/a/@href"), ["/cbb/movers"])
            self.assertEqual(doc.xpath('//meta[@name="robots"]/@content'), ["noindex"])
            self.assertEqual(doc.xpath('//form[@action="/cbb/movers"]/input[@name="metric"]/@value'), ["net"])
            self.assertEqual(doc.xpath("//main//h2/text()"), ["Biggest risers", "Biggest fallers"])
            up, down = doc.xpath('//table[@class="movers-table"]')
            self.assertEqual(columns(up), ["Team", "Conference", "Est. NET", "Prev.", "Δ NET", "Est. WAB", "Δ WAB",
                                           "CORS", "D-I", "Q1"])
            self.assertEqual(table_rows(up), [
                ["Team 10", "C10", "10", "40", "↑ +30", "+5.00", "0", "10", "9–4", "1–2"],
                ["Team 90", "C26", "90", "110", "↑ +20", "-3.00", "0", "90", "9–4", "1–2"]])
            self.assertEqual([r[0] for r in table_rows(down)], ["Team 40", "Team 110"])
            by_wab = get("/cbb/movers?metric=net&sort=wab")
            self.assertIn("Ranked by Δ WAB", by_wab.text_content())
            self.assertEqual([[r[0] for r in table_rows(t)] for t in by_wab.xpath('//table[@class="movers-table"]')],
                             [["Team 20"], ["Team 70"]])
            one = get("/cbb/movers?metric=net&conference=c10")
            self.assertEqual([r[0] for t in one.xpath('//table[@class="movers-table"]') for r in table_rows(t)], ["Team 10"])
            self.assertIn("No teams moved", one.text_content())

    def test_net_movers_need_a_baseline_and_wab_is_optional(self):
        fx = self.net_season("v14")
        fx.con.execute("UPDATE cbb_net_rankings SET prev_rank=NULL")
        doc = self.getter(fx)("/cbb/movers?metric=net")
        self.assertFalse(doc.xpath('//p[@class="bubble-views"]'))
        self.assertNotIn("NET movers", doc.text_content())
        fx = self.net_season("v14")
        self.move(fx, "t10", prev_rank=40)
        fx.con.execute("UPDATE cbb_net_rankings SET wab=NULL,wab_rank=NULL,prev_wab_rank=NULL")
        doc = self.getter(fx)("/cbb/movers?metric=net&sort=wab")
        self.assertNotIn("WAB", doc.xpath("//main")[0].text_content())
        self.assertIn("Ranked by Δ NET", doc.text_content())

    def test_conference_summary_is_a_separate_table(self):
        plain = self.getter(self.net_season(None))
        for mode in ("v14", "v15"):
            get = self.getter(self.net_season(mode))
            for path in ("/cbb/conferences", "/cbb/conferences/2027"):
                before, doc = plain(path), get(path)
                table, = doc.xpath('//table[@aria-label="Estimated NET by conference"]')
                self.assertEqual(columns(table), ["Conference", "Teams", "Avg. NET", "Median NET", "Top 50", "Top 100",
                                                  "Q1 record", "Avg. Est. WAB"])
                self.assertEqual(table_rows(table)[0], ["C1", "4", "49.0", "49.0", "2", "4", "4–8 (33.3%)", "+1.10"])
                self.assertEqual(table.xpath("tbody/tr[1]/th/a/@href"), ["/cbb/conferences/c1/2027"])
                self.assertEqual(doc.xpath('//h2[@id="net-conferences"]/a/@href'), ["/cbb/net"])
                strength = '//table[@aria-label="Conference strength"]'
                self.assertEqual(html.tostring(before.xpath(strength)[0]), html.tostring(doc.xpath(strength)[0]))

    def test_pages_without_net_are_unchanged(self):
        fx = self.net_season(None)
        fx.game("t1", "t31", 80, 70)
        fx.game("t1", "t77", None, None, start=NEXT, status="scheduled")
        get = self.getter(fx)
        for path in ("/cbb/bubble", "/cbb/movers", "/cbb/movers?metric=net", "/cbb/conferences",
                     "/cbb/conferences/2027", "/cbb/teams/t1/2027"):
            text = get(path).text_content()
            for phrase in ("Estimated NET", "Est. WAB", "Δ WAB", "Quad"):
                self.assertNotIn(phrase, text, path)
        get("/cbb/bubble?view=net", 404)
        get("/cbb/net", 404)

    def test_changelog(self):
        doc = self.getter(self.net_season(None))("/changelog")
        entry = next(a for a in doc.xpath("//main/article") if a.xpath("time/@datetime") == ["2026-12-21"])
        self.assertEqual(entry.xpath("div/h2/text()"), ["NET movers, conference summaries and game-by-game WAB"])
        self.assertEqual(entry.xpath(".//a/@href"), ["/cbb/net", "/cbb/bubble?view=net", "/cbb/movers?metric=net",
                                                     "/cbb/conferences"])
