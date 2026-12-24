import json
import os
from pathlib import Path
import re
import sqlite3
from statistics import fmean, pstdev
import unittest
from unittest import mock
from urllib.parse import urlsplit

from lxml import html

from web import team_file
from web.schema import connect_readonly, init_database
from web.team_file import FilePanel, as_panel, render_history_file, render_season_file

ROOT = Path(__file__).resolve().parents[1]
CARD_KEYS = {"id", "filename", "url", "canonical_url", "eyebrow", "title", "headline", "subtitle", "rows", "footer",
             "markPath", "mark_path"}
GOOD = {"key": "fluke", "category": "luck", "label": "Fluke or For Real", "headline": "+1.4 wins",
        "verdict": "It won more than it earned.", "href": "/cfb/fluke?team=alpha"}


def add(con, table, **values):
    """Insert one row, filling any other required column with zero or an empty string."""
    for _, name, kind, required, default, _ in con.execute(f"PRAGMA table_info({table})"):
        if required and default is None and name not in values:
            values[name] = "" if kind == "TEXT" else 0
    con.execute(f"INSERT INTO {table}({','.join(values)}) VALUES({','.join('?' * len(values))})", [*values.values()])


def fixture():
    """Three football teams over three seasons and the same first school in basketball, with no feature tables filled."""
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    init_database(con)
    add(con, "sports", sport_id=1, slug="cfb", name="College Football", current_season=2026)
    add(con, "sports", sport_id=2, slug="cbb", name="Men’s Basketball", current_season=2027)
    for pid, sport, slug, name in ((1, 1, "alpha", "Alpha"), (2, 1, "beta", "Beta"), (3, 1, "gamma", "Gamma"),
                                   (4, 2, "77", "Alpha"), (5, 2, "78", "Beta")):
        add(con, "programs", program_id=pid, sport_id=sport, slug=slug, canonical_name=name,
            mark_path=f"/{'cfb' if sport == 1 else 'cbb'}/assets/{slug}.png")
    for sid, sport, year, label, final, code in ((1, 1, 2024, "2024", 1, "FINAL"), (2, 1, 2025, "2025", 1, "FINAL"),
                                                 (3, 1, 2026, "2026", 0, "W14"), (4, 2, 2026, "2025–26", 1, "FINAL"),
                                                 (5, 2, 2027, "2026–27", 0, "LIVE")):
        add(con, "seasons", season_id=sid, sport_id=sport, year=year, label=label, is_final=final, latest_checkpoint=code)
    return con


def standings(con):
    """Season ratings chosen so Alpha's 2026 would lead both other seasons, but only one once spreads are equal."""
    for year, ratings in ((2024, (11, -23, 12)), (2025, (-5, 15, -10)), (2026, (20, 0, -20))):
        for pid, rating in enumerate(ratings, 1):
            rank = sorted(ratings, reverse=True).index(rating) + 1
            add(con, "season_records_summary", sport_id=1, year=year, program_id=pid, is_final=year < 2026,
                closing_rank=rank, closing_cors=rating, record_text="12-1")
            add(con, "season_members", season_id=year - 2023, program_id=pid, rank=rank, rating=rating, record_text="12-1")


def play(con, season_id, week, margin, *, opponent, home=True, chance=None, pick_em=False, pid=1, **extra):
    """One completed game for ``pid`` with its own pregame win chance."""
    ids = (pid, opponent) if home else (opponent, pid)
    scores = (30 + margin, 30) if home else (30, 30 + margin)
    game = con.execute(
        "INSERT INTO games(season_id,week,home_school,away_school,home_program_id,away_program_id,home_score,away_score,postseason) "
        "VALUES(?,?,'','',?,?,?,?,?)", (season_id, week, *ids, *scores, extra.get("postseason", 0))).lastrowid
    if chance is not None:
        sport_id, year = con.execute("SELECT sport_id,year FROM seasons WHERE season_id=?", (season_id,)).fetchone()
        add(con, "eval_game_facts", game_id=game, sport_id=sport_id, year=year, week=week,
            home_favored=None if pick_em else int((chance > .5) == home), pred_win_prob=max(chance, 1 - chance))


def document(page):
    return html.fromstring(page)


def panels(page):
    return {p.get("data-panel"): {
        "label": p.xpath("string(h3[@class='file-panel-label'])"),
        "headline": p.xpath("string(p[starts-with(@class,'file-panel-headline')])"),
        "verdict": p.xpath("string(p[@class='file-panel-verdict'])"),
        "href": p.xpath("string(a[@class='file-panel-link']/@href)"),
        "tone": p.xpath("string(p[1]/@class)").removeprefix("file-panel-headline").strip(),
    } for p in document(page).xpath("//article[@class='file-panel']")}


def card(page):
    return json.loads(document(page).xpath("string(//div[@class='share-card-bar']/@data-card-spec)"))


class ProviderTests(unittest.TestCase):
    """Features outside the module join by returning a FilePanel or a plain dict."""

    def setUp(self):
        self.con = fixture()
        self.addCleanup(self.con.close)
        for name in ("SEASON_PANEL_PROVIDERS", "HISTORY_PANEL_PROVIDERS"):
            patch = mock.patch.object(team_file, name, [])
            patch.start()
            self.addCleanup(patch.stop)

    def test_dict_and_file_panel_providers_render_alike(self):
        seen = []

        def as_dict(con, sport, program_id, year):
            seen.append((con is self.con, sport, program_id, year))
            return {**GOOD, "extra": "ignored", "accent": None}

        def as_dataclass(con, sport, program_id):
            seen.append((con is self.con, sport, program_id))
            return FilePanel(**GOOD)

        self.assertIs(team_file.register_season_panel(as_dict), as_dict)
        team_file.register_season_panel(as_dict)
        team_file.register_history_panel(as_dataclass)
        season, history = panels(render_season_file(self.con, "cfb", 1, 2026)), panels(render_history_file(self.con, "cfb", 1))
        self.assertEqual(season, history)
        self.assertEqual(season, {"fluke": {"label": "Fluke or For Real", "headline": "+1.4 wins", "tone": "",
                                            "verdict": "It won more than it earned.", "href": "/cfb/fluke?team=alpha"}})
        self.assertEqual(seen, [(True, "cfb", 1, 2026), (True, "cfb", 1)])

    def test_a_failing_provider_never_takes_down_the_page(self):
        def missing_table(con, *_):
            return con.execute("SELECT * FROM fluke_seasons").fetchone()

        def broken(*_):
            raise ZeroDivisionError

        for provider in (missing_table, broken, lambda *_: None, lambda *_: "a sentence", lambda *_: {"key": "bare"},
                         lambda *_: {**GOOD, "href": "javascript:alert(1)"}, lambda *_: GOOD):
            team_file.register_season_panel(provider)
        with self.assertLogs("web.team_file", "WARNING") as logs:
            page = render_season_file(self.con, "cfb", 1, 2026)
        self.assertEqual(list(panels(page)), ["fluke"])
        # A table an older release lacks is routine, so only the four real mistakes are reported.
        self.assertEqual(len(logs.records), 4)

    def test_panels_need_every_part_and_a_safe_link(self):
        self.assertIsNone(as_panel(None))
        self.assertEqual(as_panel({**GOOD, "verdict": " Two\n lines. ", "accent": "neon"}).verdict, "Two lines.")
        self.assertEqual(as_panel({**GOOD, "accent": "neon"}).accent, "")
        self.assertEqual(as_panel({**GOOD, "accent": "fall"}).accent, "fall")
        for part in ("key", "label", "headline", "verdict", "href"):
            with self.subTest(part=part), self.assertRaises(ValueError):
                as_panel({**GOOD, part: " "})
        for link in ("//evil.example", "/\\evil.example", "javascript:alert(1)", "/cfb/a b", "cfb/fluke"):
            with self.subTest(link=link), self.assertRaises(ValueError):
                as_panel({**GOOD, "href": link})

    def test_every_value_is_escaped_in_the_page_and_the_card(self):
        attack = '"><script>alert(1)</script>\'&amp;\u2028'
        team_file.register_season_panel(lambda *_: {**GOOD, **{k: attack for k in ("key", "category", "label", "headline", "verdict")}})
        page = render_season_file(self.con, "cfb", 1, 2026, school_name=attack, season_label=attack,
                                  canonical_url="javascript:alert(1)", mark_path="javascript:alert(1)")
        self.assertNotIn("<script", page)
        self.assertEqual(document(page).xpath("//script"), [])
        shown, = panels(page).values()
        self.assertEqual(shown["verdict"], attack.strip())
        spec = card(page)
        self.assertEqual(spec["headline"], attack)
        self.assertEqual(spec["rows"], [{"label": attack.strip(), "value": attack.strip()}])
        self.assertEqual((spec["url"], spec["markPath"]), ("https://sportsrank.top/cfb/teams/alpha/2026", ""))
        self.assertRegex(spec["filename"], r"^[a-z0-9-]+\.png$")

    def test_card_takes_short_text_and_four_rows(self):
        for n in range(6):
            team_file.register_season_panel(lambda *_, n=n: {
                **GOOD, "key": f"extra-{n}", "label": f"Extra {n}", "accent": "rise", "card_text": "short" if n else "long " * 9})
        team_file.register_season_panel(lambda *_: {**GOOD, "key": "moral-record", "label": "Moral Record"})
        rows = card(render_season_file(self.con, "cfb", 1, 2026))["rows"]
        self.assertEqual(rows, [{"label": "Moral Record", "value": "+1.4 wins"},
                                {"label": "Extra 0", "value": "+1.4 wins", "tone": "rise"},
                                {"label": "Extra 1", "value": "short", "tone": "rise"},
                                {"label": "Extra 2", "value": "short", "tone": "rise"}])


class MinimalReleaseTests(unittest.TestCase):
    def test_no_data_gives_no_section(self):
        bare = sqlite3.connect(":memory:")
        old = fixture()
        self.addCleanup(bare.close)
        self.addCleanup(old.close)
        empty = fixture()
        self.addCleanup(empty.close)
        old.execute("PRAGMA foreign_keys = OFF")
        for table in ("rating_sources", "moral_seasons", "game_aging", "program_venue_seasons", "team_resume_seasons",
                      "season_records_summary", "double_years", "cbb_net_rankings", "ncaa_champions"):
            old.execute(f"DROP TABLE {table}")
        old.execute("DROP VIEW eval_observations")
        old.execute("DROP TABLE eval_game_facts")
        for name, con in (("no tables", bare), ("older release", old), ("no rows", empty)):
            with self.subTest(name), self.assertNoLogs("web.team_file", "WARNING"):
                for sport, pid in (("cfb", 1), ("cbb", 4), ("cfb", 999), ("nope", 1)):
                    self.assertEqual(render_season_file(con, sport, pid, 2026), "")
                    self.assertEqual(render_history_file(con, sport, pid), "")

    def test_one_filled_table_gives_one_panel(self):
        con = fixture()
        self.addCleanup(con.close)
        add(con, "moral_seasons", sport_id=1, year=2026, program_id=1, games=3, wins=0, losses=3, up=1, down=2, moral_wins=1)
        page = render_season_file(con, "cfb", 1, 2026)
        self.assertEqual({key: (p["headline"], p["verdict"], p["tone"]) for key, p in panels(page).items()},
                         {"moral-record": ("1–2", "Alpha is 0–3 on the field, with 1 moral victory.", "rise")})
        self.assertEqual(card(page)["subtitle"], "")


class SeasonFileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.con = con = fixture()
        cls.addClassCleanup(con.close)
        standings(con)
        for year, closed in ((2025, 1), (2026, 0)):
            add(con, "team_resume_seasons", sport_id=1, year=year, program_id=1, closed=closed, cors_rank=1, games=12, wins=11,
                losses=1, sor_rank=2, cutline_expected=9.47)
        add(con, "moral_seasons", sport_id=1, year=2026, program_id=1, games=13, wins=12, losses=1, up=11, down=2,
            moral_wins=0, hollow_wins=1)
        add(con, "program_venue_seasons", sport_id=1, year=2026, program_id=1, home_g=7, home_w=6, home_l=1, away_g=4, away_w=4,
            home_resid_sum=12.6, home_resid_n=6, away_resid_sum=-6, away_resid_n=4)
        for cp, code, inherited in ((1, "W13", 1), (2, "W14", 7.5)):
            add(con, "checkpoints", checkpoint_id=cp, season_id=3, code=code)
            add(con, "rankings", checkpoint_id=cp, program_id=1, rank=1, rating_num=20)
            add(con, "rating_sources", checkpoint_id=cp, program_id=1, inherited=inherited)
        for n, (loser, then, now, aged) in enumerate(((2, 1, 6, -7.79), (3, 54, 20, 3.2), (2, 9, 9, None)), 1):
            play(con, 3, n, 7, opponent=loser)
            add(con, "game_aging", game_id=n, sport_id=1, year=2026, winner_id=1, loser_id=loser, pre_checkpoint_id=1,
                pre_rank=then, close_rank=now, aged=aged)
        for school, cfb, cbb, score in (("alpha", 1, 4, 1.9), ("beta", 2, 5, 2.4)):
            add(con, "double_years", school_slug=school, name=school.title(), academic_year=2026, cfb_year=2026, cbb_year=2027,
                cfb_program_id=cfb, cbb_program_id=cbb, cfb_rank=cfb, cbb_rank=60, score=score)
        for pid, points in ((4, 3.0), (5, 4.5)):
            add(con, "program_venue_seasons", sport_id=2, year=2027, program_id=pid, court_points=points, home_g=5, home_w=5)
            add(con, "cbb_net_rankings", season_id=5, program_id=pid, rank=40 if pid == 4 else 3, q1_w=2, q1_l=3, wab=-0.5, wab_rank=48)
        cls.page = render_season_file(con, "cfb", 1, 2026)
        cls.panels = panels(cls.page)

    def check(self, key, headline, verdict, href, tone="", page=None):
        self.assertEqual({k: v for k, v in (page or self.panels)[key].items() if k != "label"},
                         {"headline": headline, "verdict": verdict, "href": href, "tone": tone})

    def test_page_order_and_structure(self):
        self.assertEqual(list(self.panels), ["power-resume", "moral-record", "home-road", "old-money", "aging", "wrong-year", "the-double", "dead-heat"])
        section, = document(f"<main>{self.page}</main>").xpath("//section[@class='team-file']")
        heading, = section.xpath(f".//h2[@id='{section.get('aria-labelledby')}']")
        self.assertEqual(heading.text, "The File")
        self.assertEqual(section.xpath("string(div[@class='team-file-header']/p)"), "2026 Alpha football")
        self.assertEqual(len(section.xpath("div[@class='team-file-grid']/article")), 8)

    def test_resume(self):
        self.check("power-resume", "#2 résumé, #1 power",
                   "A team at the #12 CFP cutline would expect to go 9.5–2.5 against the same rated opponents, and Alpha is 11–1.",
                   "/cfb/resume?season=2026#team-alpha", "fall")
        finished = panels(render_season_file(self.con, "cfb", 1, 2025))["power-resume"]["verdict"]
        self.assertTrue(finished.endswith("and Alpha went 11–1."), finished)

    def test_moral_record(self):
        self.check("moral-record", "11–2", "Alpha is 12–1 on the field, with 11 solid wins, 1 hollow win and no moral victories.",
                   "/cfb/moral-victories?season=2026&team=alpha", "fall")

    def test_home_and_road(self):
        self.check("home-road", "6–1 home, 4–0 away",
                   "Alpha has beaten the CORS spread by 2.1 points a game at home but trailed it by 1.5 on the road.",
                   "/cfb/home-advantage?season=2026&team=alpha")
        court = panels(render_season_file(self.con, "cbb", 4, 2027))
        self.check("home-road", "5–0 home", "Its home court is rated +3.00 points, #2 of 2.",
                   "/cbb/home-advantage?season=2027&team=77", page=court)

    def test_spread_wording_follows_the_signs(self):
        for home, road, tense, expected in (
            (2, 1, "closed", "beat the CORS spread by 2.0 points a game at home and 1.0 on the road"),
            (-2, 1, "active", "has trailed the CORS spread by 2.0 points a game at home but beaten it by 1.0 on the road"),
            (0.01, -1, "career", "matches the CORS spread at home and trails it by 1.0 on the road"),
            (0, 0, "closed", "matched the CORS spread at home and on the road"),
            (None, 3, "career", "beats the CORS spread by 3.0 points a game on the road"),
            (None, None, "active", ""),
        ):
            with self.subTest(expected=expected):
                self.assertEqual(team_file._against_spread(home, road, tense), expected)

    def test_old_money_uses_the_latest_checkpoint(self):
        self.check("old-money", "+12.50 earned",
                   "Preseason ratings still supply 7.50 of its 20.00 CORS points, and this season’s results earned the rest.",
                   "/cfb/old-money?season=2026#teams", "rise")
        for inherited, headline, ending in ((25, "−5.00", "still give it 25.00 CORS points, but this season’s results took 5.00 away."),
                                            (-4, "+24.00", "still cost it 4.00 CORS points, but this season’s results earned it 24.00."),
                                            (20, "0.00", "rating is still entirely inherited from the preseason.")):
            with self.subTest(inherited=inherited):
                self.con.execute("UPDATE rating_sources SET inherited=? WHERE checkpoint_id=2", (inherited,))
                try:
                    shown = panels(render_season_file(self.con, "cfb", 1, 2026))["old-money"]
                finally:
                    self.con.execute("UPDATE rating_sources SET inherited=7.5 WHERE checkpoint_id=2")
                self.assertEqual(shown["headline"], headline + " earned")
                self.assertTrue(shown["verdict"].endswith(ending), shown["verdict"])

    def test_aging_leads_with_the_bigger_move(self):
        self.check("aging", "Beta: #1 to #6",
                   "Beating Beta (down 7.79 CORS points since) has aged worst, and beating Gamma (up 3.20) has aged best.",
                   "/cfb/how-it-aged?season=2026&team=alpha", "fall")
        self.con.execute("SAVEPOINT one")
        self.con.execute("DELETE FROM game_aging WHERE game_id=1")
        one = panels(render_season_file(self.con, "cfb", 1, 2026))["aging"]
        self.con.execute("ROLLBACK TO one")
        self.assertEqual((one["headline"], one["verdict"]),
                         ("Gamma: #54 to #20", "Its one counted win, over Gamma (up 3.20 CORS points since), has aged well."))

    def test_wrong_year_counts_raw_and_adjusted_seasons(self):
        self.check("wrong-year", "#1 in 2 other years",
                   "Its 20.00 rating would have led 2 of the 2 other finished seasons, "
                   "or 1 after adjusting for how spread out each year’s ratings were.", "/cfb/records?table=peak", "rise")
        self.assertNotIn("wrong-year", panels(render_season_file(self.con, "cfb", 1, 2025)))

    def test_double_links_the_academic_year_from_either_sport(self):
        verdict = "That is the #2 combined year among 2 schools ranked in both sports in 2026–27 so far."
        for sport, pid, year in (("cfb", 1, 2026), ("cbb", 4, 2027)):
            with self.subTest(sport=sport):
                self.check("the-double", "#1 football, #60 basketball", verdict, "/double?year=2026",
                           page=panels(render_season_file(self.con, sport, pid, year)))

    def test_net_moves_to_the_bubble_near_the_cut(self):
        shown = panels(render_season_file(self.con, "cbb", 4, 2027))
        self.check("bubble", "#40 Est. NET", "Alpha is 2–3 in Quad 1 games, and its Estimated NCAA WAB of −0.50 ranks #48.",
                   "/cbb/bubble?view=net", page=shown)
        add(self.con, "cbb_net_snapshots", season_id=5)
        safe = panels(render_season_file(self.con, "cbb", 5, 2027))
        self.assertNotIn("bubble", safe)
        self.assertEqual((safe["estimated-net"]["headline"], safe["estimated-net"]["href"]), ("#3 Est. NET", "/cbb/net"))

    def test_share_card(self):
        spec = card(self.page)
        self.assertEqual(set(spec), CARD_KEYS)
        self.assertEqual(spec["url"], "https://sportsrank.top/cfb/teams/alpha/2026")
        self.assertEqual((spec["canonical_url"], spec["mark_path"]), (spec["url"], spec["markPath"]))
        self.assertEqual({k: spec[k] for k in ("filename", "eyebrow", "title", "headline", "subtitle", "footer", "markPath")}, {
            "filename": "sportsrank-cfb-alpha-2026-file.png", "eyebrow": "The File", "title": "2026 football", "headline": "Alpha",
            "subtitle": "#1 in CORS · 12–1", "footer": "sportsrank.top", "markPath": "/cfb/assets/alpha.png"})
        self.assertEqual([(r["label"], r["value"]) for r in spec["rows"]], [
            ("Power vs. Résumé", "#2 résumé, #1 power"), ("Moral Record", "11–2"),
            ("Born in the Wrong Year", "#1 in 2 other years"), ("The Double", "#2 of 2 schools")])
        bar, = document(self.page).xpath("//div[@class='share-card-bar']")
        self.assertEqual(bar.xpath(".//button/text()"), ["Copy link", "Save File image", "Share File"])
        self.assertEqual(len(bar.xpath(".//button[@data-share-save and @hidden] | .//button[@data-share-native and @hidden]")), 2)
        named = card(render_season_file(self.con, "cfb", 1, 2026, canonical_url="/cfb/teams/alpha/2026?x=1", school_name="The Alphas",
                                        season_label="Twenty-Six", mark_path="/m.png"))
        self.assertEqual((named["url"], named["headline"], named["title"], named["markPath"]),
                         ("https://sportsrank.top/cfb/teams/alpha/2026?x=1", "The Alphas", "Twenty-Six football", "/m.png"))


class HistoryFileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.con = con = fixture()
        cls.addClassCleanup(con.close)
        standings(con)
        for year, wins, hollow in ((2024, 10, 4), (2026, 10, 1)):
            add(con, "moral_seasons", sport_id=1, year=year, program_id=1, games=12, wins=wins, losses=2, hollow_wins=hollow, moral_wins=1)
        add(con, "moral_seasons", sport_id=1, year=2024, program_id=2, games=20, wins=20, hollow_wins=3)
        for pid, home, road in ((1, -20, 20), (2, 10, 0)):
            add(con, "program_venue_seasons", sport_id=1, year=2024, program_id=pid, home_g=10, home_w=8, home_l=2, away_g=10, away_w=6,
                away_l=3, away_t=1, neut_g=2, neut_w=2, home_resid_sum=home, home_resid_n=10, away_resid_sum=road, away_resid_n=10)
        # Seven losses to Beta, then a win over it as a pick'em. A win without a line extends the streak that follows.
        for week in range(1, 9):
            play(con, 1, week, 3 if week == 8 else -3, opponent=2, home=False, chance=.5, pick_em=True)
        play(con, 1, 9, 40, opponent=None)
        # Six wins and two losses against Gamma, as a one-in-four underdog at both sites.
        for week in range(10, 18):
            play(con, 1, week, 3 if week < 16 else -3, opponent=3, home=week % 2 == 0, chance=.25)
        for cfb, cbb, year, score, closed in ((1, 4, 2024, 1.0, 1), (1, 4, 2025, 2.0, 1), (1, 4, 2026, 3.0, 0), (2, 5, 2024, 2.5, 1)):
            add(con, "double_years", school_slug=str(cfb), name="Alpha" if cfb == 1 else "Beta", academic_year=year, cfb_year=year,
                cbb_year=year + 1, cfb_program_id=cfb, cbb_program_id=cbb, cfb_slug="alpha", cbb_slug="77", cfb_rank=3, cbb_rank=5,
                score=score, closed=closed)
        cls.page = render_history_file(con, "cfb", 1)
        cls.panels = panels(cls.page)

    check = SeasonFileTests.check

    def test_page_order(self):
        self.assertEqual(list(self.panels), ["all-time-peak", "solid-wins", "venue-profile", "miracle-run", "kryptonite", "best-double", "title-audit"])
        self.assertIn("Alpha football program history", self.page)

    def test_peak_counts_finished_seasons_only(self):
        self.check("all-time-peak", "11.00 in 2024",
                   "Alpha has two top-10 seasons and two top-25 seasons, and its average finish since 2000 is #2.", "/cfb/records?table=peak")

    def test_solid_wins_compare_with_the_country(self):
        self.check("solid-wins", "75% solid wins", "Alpha has 5 hollow wins and 2 moral victories, and the national solid-win rate is 80%.",
                   "/cfb/moral-victories?team=alpha", "fall")

    def test_venue_nickname_is_measured_against_the_sport(self):
        self.check("venue-profile", "6–3–1 on the road",
                   "Alpha is 8–2 at home and 2–0 at neutral sites, and it trails the CORS spread by 2.0 points a game at home "
                   "but beats it by 2.0 on the road.", "/cfb/home-advantage?team=alpha")
        self.assertEqual(self.panels["venue-profile"]["label"], "Road Warrior")
        # Beta is one point better at home, and the sport is 1.5 points better on the road.
        self.assertEqual(panels(render_history_file(self.con, "cfb", 2))["venue-profile"]["label"], "Home Fortress")

    def test_miracle_run_multiplies_the_pregame_chances(self):
        # A pick'em and six one-in-four wins: 2 * 4**6 = 8,192, kept to three figures.
        self.check("miracle-run", "1 in 8,190",
                   "Those were the pregame CORS odds of its 8 straight wins in 2024 (7 with a CORS line); "
                   "it was also its wildest season against expectations.", "/cfb/teams/alpha/2024", "rise")

    def test_ncaa_title_run(self):
        con = fixture()
        self.addCleanup(con.close)
        for week in range(3):
            play(con, 4, week, 5, pid=4, opponent=5, chance=.5, postseason=1)
        verdict = panels(render_history_file(con, "cbb", 4))["miracle-run"]["verdict"]
        self.assertEqual(verdict, "Those were the pregame CORS odds of its 3 straight wins in 2025–26, NCAA tournament included.")
        add(con, "ncaa_champions", sport_id=2, year=2026, winner="Alpha")
        verdict = panels(render_history_file(con, "cbb", 4))["miracle-run"]["verdict"]
        self.assertEqual(verdict, "Those were the pregame CORS odds of its 3 straight wins in 2025–26, the last for the NCAA title.")

    def test_kryptonite_is_labelled_as_trivia(self):
        self.check("kryptonite", "1–7 vs. Beta",
                   "Trivia, not a forecast: CORS lines since 2000 expected 4.0 wins over Beta, "
                   "while its favorite victim is Gamma (6–2, 2.0 expected).", "/cfb/compare?a=alpha&b=beta", "fall")
        beta = panels(render_history_file(self.con, "cfb", 2))["kryptonite"]
        self.assertEqual((beta["label"], beta["headline"]), ("Favorite Victim", "7–1 vs. Alpha"))
        self.assertIn("Trivia, not a forecast", beta["verdict"])

    def test_seven_meetings_are_not_a_series(self):
        self.con.execute("SAVEPOINT short")
        self.con.execute("DELETE FROM eval_game_facts WHERE week IN (1,17)")
        shown = panels(render_history_file(self.con, "cfb", 1))
        self.con.execute("ROLLBACK TO short")
        self.assertNotIn("kryptonite", shown)

    def test_wildest_season_stands_in_when_there_is_no_run(self):
        con = fixture()
        self.addCleanup(con.close)
        for week in range(8):
            play(con, 1, week, 3 if week % 2 else -3, opponent=2, chance=.1)
        shown = panels(render_history_file(con, "cfb", 1))
        self.assertNotIn("miracle-run", shown)
        self.check("wildest-season", "2024", "No finished Alpha season strayed further from the pregame CORS odds.",
                   "/cfb/chaos?season=2024", page=shown)

    def test_best_double_links_the_other_program_file(self):
        self.check("best-double", "2025–26",
                   "#3 football and #5 basketball made it Alpha’s best combined year, #2 of 3 in the archive.", "/cbb/teams/77")

    def test_share_card(self):
        spec = card(self.page)
        self.assertEqual(set(spec), CARD_KEYS)
        self.assertEqual((spec["filename"], spec["url"], spec["headline"], spec["subtitle"]), (
            "sportsrank-cfb-alpha-program-file.png", "https://sportsrank.top/cfb/teams/alpha", "Alpha football", "3 ranked seasons since 2024"))
        self.assertEqual([r["label"] for r in spec["rows"]], ["All-Time Peak", "Miracle Run", "Historical Kryptonite", "Best Double"])


def serving_database():
    """The release named by SPORTSRANK_TEST_SERVING_DB, or one kept in this checkout or a neighboring worktree."""
    if candidate := os.environ.get("SPORTSRANK_TEST_SERVING_DB"):
        return Path(candidate).resolve(strict=True)
    kept = Path(".scratch/committee/serving.sqlite3")
    return next((path for path in (ROOT / kept, *sorted(ROOT.parent.glob(f"*/{kept}"))) if path.is_file()), None)


class ReleaseTests(unittest.TestCase):
    """Reads a real release and prints its verdicts, and skips without one."""

    SEASONS = (("cfb", "Utah", 2026), ("cfb", "Georgia", 2026), ("cfb", "Indiana", 2026), ("cfb", "Wake Forest", 2026),
               ("cbb", "Illinois", 2027), ("cbb", "Duke", 2027))
    HISTORIES = (("cfb", "Georgia"), ("cfb", "Alabama"), ("cfb", "Duke"), ("cbb", "Duke"))

    @classmethod
    def setUpClass(cls):
        path = serving_database()
        if path is None:
            raise unittest.SkipTest("No serving database is available")
        cls.path = path
        cls.con = connect_readonly(path, immutable=True)
        cls.addClassCleanup(cls.con.close)
        cls.files = {}
        for sport, name, *year in (*cls.SEASONS, *cls.HISTORIES):
            pid = cls.con.execute("SELECT program_id FROM programs JOIN sports USING(sport_id) "
                                  "WHERE sports.slug=? AND canonical_name=?", (sport, name)).fetchone()[0]
            render = render_season_file if year else render_history_file
            cls.files[sport, name, *year] = pid, render(cls.con, sport, pid, *year)

    def test_verdicts_stay_one_number_and_one_sentence(self):
        for (sport, name, *year), (_, page) in self.files.items():
            shown = panels(page)
            print(f"\n{' '.join(map(str, year))} {name} {sport.upper()} {'Season' if year else 'Program History'} File")
            for panel in shown.values():
                print(f"  {panel['label']}: {panel['headline']}\n    {panel['verdict']}")
            with self.subTest(sport=sport, name=name, year=year):
                self.assertGreaterEqual(len(shown), 6)
                for key, panel in shown.items():
                    self.assertLessEqual(len(panel["headline"]), 40, key)
                    self.assertLessEqual(len(panel["verdict"]), 180, key)
                    self.assertRegex(panel["verdict"].replace("St. ", "St "), r"^[^.!?]*(?:\.\d[^.!?]*)*\.$", key)
                    self.assertNotRegex(panel["headline"] + panel["verdict"], r"None|nan|\binf\b|  ", key)
                spec = card(page)
                self.assertEqual((set(spec), len(spec["rows"])), (CARD_KEYS, 4))

    def test_every_link_opens(self):
        from web.app import create_app

        site = create_app(self.path, ROOT / "website")
        self.addCleanup(site.close)
        for link in sorted({p["href"] for _, page in self.files.values() for p in panels(page).values()}):
            parts, status = urlsplit(link), []
            with self.subTest(link=link):
                body = b"".join(site({"PATH_INFO": parts.path, "QUERY_STRING": parts.query, "REQUEST_METHOD": "GET"},
                                     lambda line, headers: status.append(line[:3])))
                self.assertEqual(status, ["200"])
                if parts.fragment:
                    # Old Money has no table to anchor until a release stores rating_sources.
                    self.assertIn(f'id="{parts.fragment}"'.encode(), body)

    def test_wrong_year_matches_a_plain_recount(self):
        seasons, final = {}, {}
        for sport_id, year, pid, rating, is_final in self.con.execute(
                "SELECT sport_id,year,program_id,closing_cors,is_final FROM season_records_summary"):
            seasons.setdefault((sport_id, year), {})[pid] = rating
            final[sport_id, year] = is_final
        for (sport, name, *year), (pid, page) in self.files.items():
            if not year:
                continue
            sport_id = 1 if sport == "cfb" else 2
            own = seasons[sport_id, year[0]]
            others = [list(teams.values()) for key, teams in seasons.items() if key[0] == sport_id and key[1] != year[0] and final[key]]
            score = (own[pid] - fmean(own.values())) / pstdev(own.values())
            raw = sum(own[pid] > max(teams) for teams in others)
            adjusted = sum(score > (max(teams) - fmean(teams)) / pstdev(teams) for teams in others)
            with self.subTest(name=name):
                shown = panels(page)["wrong-year"]
                self.assertEqual(re.findall(r"led (\d+) of the (\d+) .* or (\w+) after", shown["verdict"]),
                                 [(str(raw), str(len(others)), str(adjusted or "none"))])


if __name__ == "__main__":
    unittest.main()
