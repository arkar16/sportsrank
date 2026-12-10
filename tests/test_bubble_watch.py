"""CORS wins above bubble, quadrant records, the shared at-large selection and /cbb/bubble."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
import random
import sqlite3
import tempfile
import unittest

from lxml import html

from cfb.win_probability import win_probability
from tests.test_web_site import _wsgi_call
from web.app import create_app
from web.bracket_format import basketball_format
from web.legacy import PUBLIC_ORIGIN
from web.render_brackets import field_selection, load_bracket, select_field
from web.schema import init_database
from web.seo import sitemap_xml
from web.team_sheets import QUADRANT_CUTS, Sheet, TeamSheets, quadrant, team_sheets

CUTOFF = "2027-01-20T11:00:00+00:00"
BEFORE = "2027-01-10T01:00:00+00:00"  # well inside the ranking
SEASON_HFA = 3.0


def _bp(margin):
    return win_probability(margin, sport="basketball")


class _Season:
    """A basketball serving database with one ranked season of `count` teams.

    Team n (1-based) is ranked No. n with rating 100 - n, so Nos. 43 to 47 average 55.
    """

    def __init__(self, root: Path, *, year=2027, count=50, conferences=32, is_final=False):
        self.root = root
        self.db_path = root / "sportsrank.sqlite3"
        self.assets = root / "website"
        (self.assets / "cfb/assets").mkdir(parents=True)
        (self.assets / "cfb/assets/record-book.css").write_text("body { color: #222; }", encoding="utf-8")
        self.con = sqlite3.connect(self.db_path)
        init_database(self.con)
        self.year = year
        self.con.execute("INSERT INTO sports VALUES (2,'cbb','Men’s college basketball','Division I',?,?, '')",
                         (year, CUTOFF))
        self.season_id = self.con.execute(
            "INSERT INTO seasons(sport_id,year,label,is_final,latest_checkpoint,home_advantage,updated_at) "
            "VALUES (2,?,?,?,'LIVE',?,?)", (year, f"{year - 1}–{str(year)[-2:]}", int(is_final), SEASON_HFA, CUTOFF),
        ).lastrowid
        cp = self.con.execute(
            "INSERT INTO checkpoints(season_id,code,label,sort_order,cutoff_utc,updated_at) "
            "VALUES (?,'LIVE','Live',9990,?,?)", (self.season_id, CUTOFF, CUTOFF),
        ).lastrowid
        self.ids = {}
        for n in range(1, count + 1):
            slug = f"t{n}"
            self.ids[slug] = self.con.execute(
                "INSERT INTO programs(sport_id,slug,canonical_name) VALUES (2,?,?)", (slug, f"Team {n}"),
            ).lastrowid
            self.con.execute("INSERT INTO rankings VALUES (?,?,?,?,?,'0–0',?,NULL,NULL)",
                             (cp, self.ids[slug], n, f"{100 - n:.2f}", 100. - n, f"C{n % conferences}"))

    def court(self, slug, points):
        self.con.execute("INSERT INTO home_courts VALUES (?,?,?)", (self.season_id, self.ids[slug], points))

    def game(self, home, away, home_score, away_score, *, neutral=0, start=BEFORE, status="final",
             date_only=0, away_division="d1", ncaa_round=""):
        self.con.execute(
            "INSERT INTO games(season_id,week,home_school,away_school,home_program_id,away_program_id,home_score,"
            "away_score,neutral_site,start_utc,status,date_only,home_division,away_division,game_date,ncaa_round) "
            "VALUES (?,10,?,?,?,?,?,?,?,?,?,?,'d1',?,?,?)",
            (self.season_id, home, away, self.ids.get(home), self.ids.get(away), home_score, away_score, neutral,
             start, status, date_only, away_division, start[:10], ncaa_round),
        )

    def schedule(self, games=400, seed=7):
        teams = list(self.ids)
        rng = random.Random(seed)
        for _ in range(games):
            home, away = rng.sample(teams, 2)
            scores = (70, 60) if rng.random() < .5 else (60, 70)
            self.game(home, away, *scores, neutral=int(rng.random() < .2))

    def commit(self):
        self.con.commit()
        reader = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)
        reader.row_factory = sqlite3.Row
        return reader

    def app(self):
        self.con.commit()
        self.con.close()
        return create_app(self.db_path, self.assets)


class _Case(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def season(self, **kwargs):
        return _Season(Path(self._tmp.name) / str(len(list(Path(self._tmp.name).iterdir()))), **kwargs)

    def reader(self, fx):
        con = fx.commit()
        self.addCleanup(con.close)
        return con

    def page(self, fx, path):
        app = fx.app()
        self.addCleanup(app.close)
        code, headers, body = _wsgi_call(app, path)
        self.assertEqual(code, 200, path)
        return headers, html.fromstring(body.decode())


class TeamSheetTests(_Case):
    def test_wab_by_hand_with_home_away_and_neutral_sites(self):
        fx = self.season()
        fx.court("t1", 4.0)  # Team 2 has no court of its own and uses the season's 3.0
        fx.game("t1", "t10", 80, 70)                    # t1 wins at home over No. 10 (rating 90)
        fx.game("t2", "t1", 75, 72)                     # t1 loses away at No. 2 (rating 98)
        fx.game("t1", "t44", 60, 65, neutral=1)         # t1 loses to No. 44 (rating 56) on a neutral floor
        fx.game("t1", "Somewhere State", 90, 40, away_division="non-d1")   # not Division I
        fx.game("t1", "t3", 90, 40, status="cancelled")
        fx.game("t1", "t4", 90, 40, start="2027-01-20T12:00:00+00:00")     # after the ranking's cutoff
        fx.game("t1", "t5", 90, 40, date_only=1)                           # unknown tipoff
        fx.game("t1", "t6", None, None, status="scheduled")
        sheets = team_sheets(self.reader(fx), 2027)

        bubble = (57 + 56 + 55 + 54 + 53) / 5
        self.assertAlmostEqual(sheets.bubble, bubble)
        self.assertEqual(sheets.games, 3)
        t1 = sheets.teams["t1"]
        expected = (1 - _bp(bubble - 90 + 4.0)) - _bp(bubble - 98 - SEASON_HFA) - _bp(bubble - 56)
        self.assertAlmostEqual(t1.wab, expected, places=12)
        self.assertEqual((t1.wins, t1.losses, t1.record), (1, 2, "1–2"))
        # No. 10 at home is Q1, at No. 2 is Q1, No. 44 neutral is Q1.
        self.assertEqual(t1.quadrants, ((1, 2), (0, 0), (0, 0), (0, 0)))
        self.assertAlmostEqual(sheets.teams["t10"].wab, -_bp(bubble - 99 - 4.0), places=12)
        self.assertAlmostEqual(sheets.teams["t2"].wab, 1 - _bp(bubble - 99 + SEASON_HFA), places=12)
        self.assertAlmostEqual(sheets.teams["t44"].wab, 1 - _bp(bubble - 99), places=12)
        self.assertEqual(sheets.teams["t3"].record, "0–0")
        self.assertEqual(sheets.teams["t3"].wab, 0)

    def test_quadrant_boundaries_at_each_cut(self):
        for site, cuts in (("home", (30, 75, 160)), ("neutral", (50, 100, 200)), ("away", (75, 135, 240))):
            self.assertEqual(QUADRANT_CUTS[site], cuts)
            for q, cut in enumerate(cuts, 1):
                with self.subTest(site=site, cut=cut):
                    self.assertEqual(quadrant(cut, site), q)
                    self.assertEqual(quadrant(cut + 1, site), q + 1)
            self.assertEqual(quadrant(1, site), 1)
            self.assertEqual(quadrant(400, site), 4)

    def test_quadrants_follow_the_site_from_each_teams_side(self):
        fx = self.season()
        fx.game("t31", "t40", 70, 60)            # t31: home vs No. 40 is Q2; t40: away at No. 31 is Q1
        fx.game("t40", "t31", 70, 60, neutral=1)  # neutral vs No. 31 and No. 40 are both Q1
        sheets = team_sheets(self.reader(fx), 2027)
        self.assertEqual(sheets.teams["t31"].quadrants, ((0, 1), (1, 0), (0, 0), (0, 0)))
        self.assertEqual(sheets.teams["t40"].quadrants, ((1, 1), (0, 0), (0, 0), (0, 0)))

    def test_too_few_ranked_teams_have_no_bubble(self):
        self.assertIsNone(team_sheets(self.reader(self.season(count=46)), 2027))


def _sheets(order):
    """Synthetic sheets where WAB falls in the given slug order."""
    teams = {slug: Sheet(slug, slug, "", 0, 0., -i / 10, 0, 0, ((0, 0),) * 4) for i, slug in enumerate(order)}
    return TeamSheets(2026, "W18", "Week 18", "", 0., 0, teams)


class SelectionTests(_Case):
    def test_68_team_format_before_2027_through_the_shared_helper(self):
        rules = basketball_format(2026)
        standings = [dict(slug=f"t{n}", rank=n, conference=f"C{n % 32}", actual_conf_wins=0, actual_conf_games=0)
                     for n in range(1, 101)]
        wab_order = [f"t{n}" for n in range(100, 0, -1)]  # the weakest team by CORS has the most WAB
        selection = select_field(standings, _sheets(wab_order), rules)
        self.assertEqual(len(selection.automatic), 32)
        self.assertEqual([r["slug"] for r in selection.automatic], [f"t{n}" for n in range(1, 33)])
        self.assertEqual(len(selection.at_large), 68 - 32)
        self.assertEqual([r["slug"] for r in selection.at_large], [f"t{n}" for n in range(100, 64, -1)])
        self.assertEqual([r["slug"] for r in selection.out], [f"t{n}" for n in range(64, 32, -1)])

        fx = self.season(year=2026, count=110)
        fx.schedule()
        con = self.reader(fx)
        selection = field_selection(con, 2026)
        field = load_bracket(con, "cbb", 2026)
        self.assertEqual(len(selection.automatic) + len(selection.at_large), 68)
        self.assertEqual({t.slug for t in field.teams},
                         {r["slug"] for r in selection.automatic + selection.at_large})
        self.assertEqual(sum(m.stage == 0 for m in field.matches), 4)
        self.assertEqual(field.rounds[0], "First Four")

    def test_wab_ties_break_by_cors_rank(self):
        standings = [dict(slug=f"t{n}", rank=n, conference="C", actual_conf_wins=0, actual_conf_games=0)
                     for n in range(1, 71)]
        sheets = _sheets([f"t{n}" for n in range(1, 71)])
        tied = {slug: Sheet(slug, slug, "", 0, 0., 0., 0, 0, ((0, 0),) * 4) for slug in sheets.teams}
        selection = select_field(standings, TeamSheets(2026, "", "", "", 0., 0, tied), basketball_format(2026))
        self.assertEqual([r["slug"] for r in selection.at_large], [f"t{n}" for n in range(2, 69)])

    def test_bracket_seeds_by_cors_but_takes_at_large_teams_by_wab(self):
        fx = self.season(count=110)
        fx.schedule()
        con = self.reader(fx)
        selection = field_selection(con, 2027)
        sheets = selection.sheets
        field = load_bracket(con, "cbb", 2027)
        automatic = {r["slug"] for r in selection.automatic}
        pool = sorted((s for s in sheets.teams.values() if s.slug not in automatic), key=lambda s: (-s.wab, s.rank))
        at_large = {s.slug for s in pool[:76 - len(automatic)]}
        self.assertEqual({t.slug for t in field.teams if t.bid == "At-large"}, at_large)
        self.assertNotEqual(at_large, {s.slug for s in sorted(pool, key=lambda s: s.rank)[:76 - len(automatic)]})
        ranks = [sheets.teams[t.slug].rank for t in field.teams]
        self.assertEqual(ranks, sorted(ranks))
        self.assertIn("go by CORS WAB", field.basis)
        self.assertIs(field.selection, selection)


class BubblePageTests(_Case):
    STATUS = ["In"] * 40 + ["Last four in"] * 4 + ["First four out"] * 4 + ["Next four out"] * 4 + ["Out"] * 8

    def test_groups_cut_line_and_agreement_with_the_bracket(self):
        fx = self.season(count=120)
        fx.schedule(600)
        app = fx.app()
        self.addCleanup(app.close)
        code, headers, body = _wsgi_call(app, "/cbb/bubble")
        self.assertEqual(code, 200)
        self.assertEqual(headers["Cache-Control"], "public, max-age=300, s-maxage=3600")
        doc = html.fromstring(body.decode())
        self.assertEqual(doc.xpath("//h1/text()"), ["2027 Bubble Watch"])
        bubble, automatic = doc.xpath('//table[@class="bubble-table"]')
        rows = bubble.xpath("tbody/tr[not(@class='bubble-cut')]")
        self.assertEqual([r[1].text_content() for r in rows], self.STATUS)
        cut, = bubble.xpath("tbody/tr[@class='bubble-cut']")
        self.assertEqual(cut.text_content(), "Cut line")
        self.assertEqual(len(cut.getparent().xpath("preceding-sibling::tbody/tr")), 44)
        wab = [float(r[2].text_content()) for r in rows]
        self.assertEqual(wab, sorted(wab, reverse=True))
        self.assertEqual(rows[44][3].text_content(), "0.00")
        for row, value in zip(rows, wab):
            self.assertAlmostEqual(float(row[3].text_content()), value - wab[44], delta=.0100001)
        self.assertTrue(all(r[11].text_content() != "—" for r in rows[:44]))
        self.assertTrue(all(r[11].text_content() == "—" for r in rows[44:]))
        self.assertEqual(sum("Opening Round" in r[11].text_content() for r in rows[:44]), 12)

        teams = {Path(r.xpath("th/a/@href")[0]).parent.name for r in rows[:44]}
        teams |= {Path(a).parent.name for a in automatic.xpath("tbody/tr/th/a/@href")}
        code, _, bracket = _wsgi_call(app, "/cbb/bracket")
        bracket = html.fromstring(bracket.decode())
        field = {Path(a).parent.name for a in bracket.xpath('//table[@id="advancement"]/tbody/tr/th/a/@href')}
        self.assertEqual(len(field), 76)
        self.assertEqual(teams, field)
        self.assertEqual(bracket.xpath('//main//a[@href="/cbb/bubble"]/text()'),
                         ["Bubble Watch: the at-large cut line by CORS WAB"])

        self.assertEqual(len(automatic.xpath("tbody/tr")), 32)
        clears = [(float(r[2].text_content()), r[3].text_content()) for r in automatic.xpath("tbody/tr")]
        self.assertTrue(all((value > wab[44]) == (answer == "Yes") for value, answer in clears if value != wab[44]))
        self.assertTrue(doc.xpath('//main//a[@href="/cbb/bracket"]'))

    def test_season_over_and_tournament_started_show_only_a_link(self):
        for state in ("final", "tournament"):
            with self.subTest(state=state):
                fx = self.season(count=100, is_final=state == "final")
                fx.schedule()
                if state == "tournament":
                    fx.game("t1", "t2", 80, 70, neutral=1, ncaa_round="Opening Round")
                _, doc = self.page(fx, "/cbb/bubble")
                self.assertEqual(doc.xpath("//h1/text()"), ["2027 Bubble Watch"])
                self.assertFalse(doc.xpath("//table"))
                paragraph, = doc.xpath("//main/p")
                self.assertIn("field is set" if state == "tournament" else "season is over", paragraph.text_content())
                self.assertTrue(paragraph.xpath('a[@href="/cbb/bracket"]'))

    def test_sitemap_and_links_from_the_basketball_pages(self):
        fx = self.season(count=100)
        fx.schedule()
        self.assertIn(f"<loc>{PUBLIC_ORIGIN}/cbb/bubble</loc>", sitemap_xml(self.reader(fx)).decode())
        _, landing = self.page(fx, "/cbb")
        self.assertEqual(landing.xpath('//main//a[@href="/cbb/bubble"]/text()'), ["2027 Bubble Watch"])


if __name__ == "__main__":
    unittest.main()
