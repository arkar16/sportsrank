"""Season Wrapped: facts, scoping, the chooser, and proof that followed schools never reach a shared page."""

from __future__ import annotations

from contextlib import closing
from dataclasses import replace
import json
import mimetypes
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import threading
import unittest
from unittest import mock
from urllib.parse import parse_qsl
from wsgiref.simple_server import make_server

from lxml import html

from scripts.review_change import INTERNAL
from tests.front_fixtures import assert_web_stdlib_imports, seed_checkpoint, seed_game, seed_season, seed_sport
from tests.test_my_teams import BLOCKED, BROWSER, Chromium, DESKTOP, KEY, PHONE
from web import wrapped_index
from web.app import _QuietHandler, _ThreadingWSGIServer
from web.render_wrapped import _reason, render_team_wrapped, render_wrapped_landing, wrapped_target
from web.schema import init_database
from web.wire_index import WIRE_SCHEMA_DDL, generate_wire_stories
from web.wrapped_index import load_wrapped

ROOT = Path(__file__).resolve().parents[1]
WEBSITE = ROOT / "website"
SERVING_DB = os.environ.get("SPORTSRANK_TEST_SERVING_DB", "")
HAS_RELEASE = bool(SERVING_DB) and Path(SERVING_DB).is_file()
ROUTE = re.compile(r"/(cfb|cbb)/wrapped/([a-z0-9-]+)/([0-9]{4})")
ASSET = re.compile(r"/(cfb|cbb)/assets/([A-Za-z0-9/._-]+)")
PUBLIC, HISTORICAL = "public, max-age=300", "public, max-age=86400"


def _text(node) -> str:
    return " ".join(" ".join(node.itertext()).split())


def _spec(page) -> dict:
    bar, = page.xpath("//div[@class='share-card-bar']")
    return json.loads(bar.get("data-card-spec"))


def _open(path, **options):
    con = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True, **options)
    con.row_factory = sqlite3.Row
    return con


def _build(path: Path) -> None:
    """Football 2025 (over) and 2026 (under way), basketball 2027 (under way), and football before rankings."""
    with closing(sqlite3.connect(path)) as con, con:
        con.row_factory = sqlite3.Row
        init_database(con)
        cfb, now = seed_sport(con, "cfb", 2026, "2026-11-10T13:00:00+00:00")
        past = seed_season(con, cfb, 2025, "2025", "2026-01-20T13:00:00+00:00", is_final=1)
        early = seed_season(con, cfb, 1895, "1895", "", is_final=1)
        con.execute("UPDATE seasons SET is_ranked=0 WHERE season_id=?", (early,))
        cbb, hoops = seed_sport(con, "cbb", 2027, "2026-12-20T11:00:00+00:00")

        def ranks(sport, season, code, label, order, *teams):
            return seed_checkpoint(con, sport, season, code, label, order, list(teams))[1]

        for code, label, order, georgia, texas, tech in (
            ("PRESEASON", "Preseason", -1, 6, 1, 3), ("W0", "Week 0", 0, 6, 1, 3), ("W1", "Week 1", 1, 9, 1, 3),
            ("W2", "Week 2", 2, 4, 1, 3), ("W4", "Week 4", 4, 1, 2, 3), ("FINAL", "Final", 9999, 2, 1, 40)):
            ids = ranks(cfb, past, code, label, order, ("Georgia", georgia, f"{20 - georgia}.00", "3-1"),
                        ("Texas", texas, "25.00", "3-1"), ("Texas A&M", tech, "9.00", "1-2"))
        for code, label, order, georgia in (("PRESEASON", "Preseason", -1, 5), ("W1", "Week 1", 1, 3), ("W2", "Week 2", 2, 2)):
            ranks(cfb, now, code, label, order, ("Georgia", georgia, "21.50", "2-0"), ("Texas", 1, "25.00", "2-0"),
                  ("Texas A&M", 7, "9.00", "0-1"))
        for code, label, order, marquette in (("W0", "Preseason", 0, 30), ("W1", "Week 1", 1, 24), ("LIVE", "Live", 9990, 20)):
            ball = ranks(cbb, hoops, code, label, order, ("Marquette", marquette, "15.46", "1–1"), ("Duke", 1, "27.00", "2–0"),
                         ("Georgia", 40, "8.00", "0–1"))
        con.execute("INSERT INTO programs(sport_id,slug,canonical_name) VALUES(?,'chicago','Chicago')", (cfb,))
        con.execute("INSERT INTO program_aliases(sport_id,alias_slug,program_id) VALUES(?,'uga',?)", (cfb, ids["Georgia"]))

        def game(season, teams, week, home, away, home_score, away_score, day, **fields):
            fields.setdefault("status", "final" if home_score is not None else "scheduled")
            return seed_game(con, season, week, home, away, home_program_id=teams.get(home), away_program_id=teams.get(away),
                             home_score=home_score, away_score=away_score, start_utc=f"{day}T18:00:00+00:00", game_date=day, **fields)

        def line(points):
            return {"home_handicap": str(points), "home_handicap_num": points}

        game(past, ids, 1, "Georgia", "Mercer", 56, 0, "2025-09-06", home_cors_delta=.4, aev=8.0, bev=12.0)
        game(past, ids, 2, "Texas", "Georgia", 20, 23, "2025-09-13", archive_game_id=11, home_cors_delta=-2.0, away_cors_delta=2.34,
             aev=71.2, bev=88.0, excitement_anchor="game-11", **line(-6.5))
        game(past, ids, 3, "Georgia", "Texas A&M", 14, 17, "2025-09-20", archive_game_id=12, home_cors_delta=-3.1, away_cors_delta=3.0,
             aev=66.0, bev=50.0, **line(-10.5))
        game(past, ids, 4, "Georgia", "Texas A&M", 31, 30, "2025-09-27", home_cors_delta=-.2, aev=90.0, aev_estimated=1,
             aev_evidence="Final score only")
        game(past, ids, 5, "Texas A&M", "Rice", 10, 9, "2025-10-04", aev=80.0)
        game(now, ids, 1, "Georgia", "Texas A&M", 30, 10, "2026-09-05", archive_game_id=21, home_cors_delta=1.5, away_cors_delta=-1.5,
             aev=22.0, aev_estimated=1, aev_evidence="Halftime score", **line(-14))
        # No stored rating changes, so the opponents' ranks decide.
        game(now, ids, 2, "Texas", "Texas A&M", 24, 3, "2026-09-12")
        upcoming = game(now, ids, 3, "Georgia", "Texas", None, None, "2026-11-14")
        game(now, ids, 2, "Texas", "Georgia", 99, 0, "2026-09-12", status="cancelled")
        game(early, ids, 1, "Georgia", "Wofford", 12, 0, "1895-10-19", aev=30.0, aev_estimated=1, aev_evidence="Final score only")
        game(hoops, ball, 1, "Marquette", "Georgia", 80, 70, "2026-11-10", archive_game_id=31, home_cors_delta=.9, away_cors_delta=-.9,
             impact_provisional=1, aev=40.0, bev=30.0, **line(-9))
        game(hoops, ball, 2, "Duke", "Marquette", 81, 80, "2026-11-17", archive_game_id=32, home_cors_delta=-.1, away_cors_delta=.1,
             aev=75.5, bev=80.0, neutral_site=1, **line(-12))
        game(hoops, ball, 2, "Marquette", "Carroll (WI)", 99, 41, "2026-11-20")

        con.executescript(WIRE_SCHEMA_DDL)
        stories = [
            ("cfb", "mover:cfb:georgia", "Georgia surges", {}), ("cfb", "resume:cfb:georgia:2026", "Georgia résumé", {}),
            ("cfb", f"game:cfb:{upcoming}", "Georgia meets Texas", {}),
            ("cfb", "dead-heat:cfb:2026", "How sure is number one", {"leader": "Texas", "runner_up": "Georgia"}),
            ("cbb", "mover:cbb:georgia", "Georgia hoops slides", {}), ("cbb", "bubble:cbb:marquette", "Marquette on the bubble", {}),
            ("cfb", "mover:cfb:texas", "Texas slips", {}), ("cfb", "resume:cfb:georgia:2025", "Old Georgia résumé", {}),
            ("cfb", "couch:cfb:georgia:w2", "Unsafe link", {}),
        ]
        con.executemany("INSERT INTO wire_stories VALUES(?,?,'x','2026-11-09',?,'Kicker',?,'Dek.','Evidence',?,?,?)", [
            (f"s{i}", sport, 99 - i, headline, "javascript:alert(1)" if "Unsafe" in headline else "/watch", key, json.dumps(facts))
            for i, (sport, key, headline, facts) in enumerate(stories)])


def _serve(connect):
    """The routes the app will own, with an address that has no page answering 404."""
    local = threading.local()

    def app(environ, start_response):
        if not hasattr(local, "con"):
            local.con = connect()
        path, query = environ["PATH_INFO"], dict(parse_qsl(environ["QUERY_STRING"]))
        status, cache, kind, body = "200 OK", PUBLIC, "text/html; charset=utf-8", None
        if path == "/wrapped":
            if target := wrapped_target(local.con, query):
                start_response("301 Moved Permanently", [("Location", target)])
                return [b""]
            body = render_wrapped_landing(local.con, query).encode()
        elif route := ROUTE.fullmatch(path):
            page, final = render_team_wrapped(local.con, route[1], route[2], int(route[3]))
            body, cache = page and page.encode(), HISTORICAL if final else PUBLIC
        elif asset := ASSET.fullmatch(path):
            file = WEBSITE / asset[1] / "assets" / asset[2]
            if file.is_file():
                body, kind = file.read_bytes(), mimetypes.guess_type(file.name)[0] or "application/octet-stream"
        elif path == "/favicon.ico":
            body, kind = b"", "image/x-icon"
        if body is None:
            status, body = "404 Not Found", b"Not found"
        start_response(status, [("Content-Type", kind), ("Cache-Control", cache)])
        return [body]
    return app


class FixtureCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.root = Path(folder.name)
        cls.database = cls.root / "site.sqlite3"
        _build(cls.database)
        cls.con = _open(cls.database)
        cls.addClassCleanup(cls.con.close)

    def page(self, sport="cfb", slug="georgia", year=2025):
        markup, final = render_team_wrapped(self.con, sport, slug, year)
        self.assertIsNotNone(markup, (sport, slug, year))
        return html.fromstring(markup), final

    def card(self, page, key):
        card, = page.xpath(f"//article[@data-wrapped-game='{key}']")
        return _text(card)


class SeasonTests(FixtureCase):
    def test_completed_season_states_its_arc_and_record(self):
        page, final = self.page()
        self.assertTrue(final)
        self.assertEqual(_text(page.xpath("//span[contains(@class,'wr-status')]")[0]), "Completed season")
        self.assertEqual(_text(page.xpath("//p[@class='wr-lede']")[0]), "Georgia finished 3–1 and #2 in CORS with a 18.00 rating.")
        cells = [_text(c) for c in page.xpath("//dl[@class='wr-arc']/div")]
        self.assertEqual(cells[:7], [
            "Preseason #6 Where it started", "Peak rank #1 Reached in the Week 4 ranking", "Low rank #9 Reached in the Week 1 ranking",
            "Final rank #2 Season complete", "Final rating 18.00 CORS points", "Record 3–1 Overall",
            "Against Conf teams 2–1 Same conference",
        ])
        # Week 2 to Week 4 spans two weeks, so the climb from #4 to #1 isn't a one-week move.
        self.assertEqual([_text(m) for m in page.xpath("//ul[@class='wr-moves']/li")], [
            "Biggest one-week climb: up 5 spots , from #9 in the Week 1 ranking to #4 in the Week 2 ranking",
            "Biggest one-week drop: down 3 spots , from #6 in the Week 0 ranking to #9 in the Week 1 ranking",
        ])
        self.assertNotIn("so far", _text(page.find(".//title")))

    def test_active_season_never_claims_to_be_over(self):
        for sport, slug, year in (("cfb", "georgia", 2026), ("cbb", "marquette", 2027)):
            with self.subTest(sport=sport):
                page, final = self.page(sport, slug, year)
                text = _text(page.find(".//main"))
                self.assertFalse(final)
                self.assertIn("In progress: season to date", text)
                self.assertIn("Current rank", text)
                self.assertIn("so far", page.findtext(".//title"))
                self.assertIn("Season to date", _spec(page)["subtitle"])
                for claim in ("Completed season", "finished", "Final rank", "Season complete", "season’s end"):
                    self.assertNotIn(claim, text)

    def test_defining_games_have_scores_reasons_and_links(self):
        page, _ = self.page()
        win, loss, drama = (self.card(page, key) for key in ("win", "loss", "drama"))
        self.assertIn("Won 23–20 at Texas Week 2 · Sep 13 Worth +2.34 CORS points", win)
        self.assertIn("Lost 14–17 vs Texas A&M Week 3 · Sep 20 It cost 3.10 CORS points", loss)
        # The 90.0 is an estimate, so the measured 71.2 leads and the page says so.
        self.assertIn("AEV 71.2 (A-) · BEV 88.0 (A)", drama)
        self.assertIn("Another game has a higher estimate.", drama)
        links = page.xpath("//article[@data-wrapped-game='win']//a/@href")
        self.assertEqual(links, ["/cfb/teams/texas/2025", "/cfb/picks/2025/game-11", "/cfb/2025/excitement#game-11"])

    def test_estimates_and_live_changes_are_labeled(self):
        page, _ = self.page(year=2026)
        self.assertIn("Estimated AEV 22.0 (D-) . Its highest estimated postgame drama score, from the halftime score.",
                      self.card(page, "drama"))
        self.assertIn({"label": "Game of the year", "value": "Texas A&M (Est. AEV 22.0)"}, _spec(page)["rows"])
        self.assertIn("This live estimate can still change.", self.card(self.page("cbb", "marquette", 2027)[0], "win"))

    def test_games_without_rating_changes_fall_back_to_opponent_rank(self):
        self.assertIn("The highest-ranked team it beat: #7 in the newest ranking.", self.card(self.page("cfb", "texas", 2026)[0], "win"))
        season = load_wrapped(self.con, "cfb", "texas-a-m", 2026)
        loss = wrapped_index.toughest_loss([g for g in season.games if g.opponent == "Texas"])
        self.assertEqual(_reason(season, loss), "The lowest-ranked team it lost to: #1 in the newest ranking.")

    def test_fallback_order(self):
        season = load_wrapped(self.con, "cfb", "georgia", 2025)
        bare = [replace(g, delta=None) for g in season.games]
        self.assertEqual((wrapped_index.toughest_loss(bare).basis, wrapped_index.toughest_loss(bare).game.favored_by), ("spread", 10.5))
        plain = [replace(g, favored_by=None) for g in bare]
        self.assertEqual((wrapped_index.defining_win(plain).basis, wrapped_index.defining_win(plain).game.opponent), ("rank", "Texas"))
        self.assertEqual(wrapped_index.toughest_loss(plain).basis, "rank")
        unknown = [replace(g, opponent_rank=None) for g in plain]
        self.assertEqual((wrapped_index.defining_win(unknown).basis, wrapped_index.defining_win(unknown).game.opponent), ("margin", "Mercer"))
        self.assertEqual(wrapped_index.toughest_loss(unknown).basis, "margin")
        for pick in (wrapped_index.defining_win, wrapped_index.toughest_loss, wrapped_index.most_dramatic):
            self.assertIsNone(pick([]))

    def test_unbeaten_cancelled_and_unplayed_games(self):
        season = load_wrapped(self.con, "cfb", "georgia", 2026)
        self.assertEqual([g.score for g in season.games], ["30–10"])
        self.assertIn("Georgia has not lost in 1 completed game.", self.card(self.page(year=2026)[0], "unbeaten"))

    def test_basketball_counts_only_division_one_in_the_record(self):
        page, _ = self.page("cbb", "marquette", 2027)
        text = _text(page.find(".//main"))
        self.assertIn("Marquette is 1–1 and #20 in CORS with a 15.46 rating, as of the live ranking.", text)
        self.assertIn("The record counts games against Division I opponents.", text)
        self.assertIn("Lost 80–81 vs Duke Nov 17", self.card(page, "loss"))
        self.assertIn("2026–27 Marquette", _text(page.find(".//h1")))

    def test_seasons_before_rankings_skip_what_they_lack(self):
        page, final = self.page(year=1895)
        self.assertTrue(final)
        text = _text(page.find(".//main"))
        self.assertIn("Georgia football went 1–0 in the results listed for 1895, a season without CORS rankings.", text)
        self.assertFalse(page.xpath("//dl[@class='wr-arc']"))
        self.assertNotIn("Season File", text)
        self.assertEqual([r["label"] for r in _spec(page)["rows"]], ["Defining win", "Game of the year", "Games played"])
        self.assertIn("/cfb/wrapped/georgia/2025", page.xpath("//ul[@class='wr-links']//a/@href"))

    def test_unknown_addresses_have_no_page(self):
        for address in (("cfb", "nobody", 2025), ("cfb", "georgia", 1950), ("cfb", "chicago", 2025), ("cfb", "uga", 2025),
                        ("nfl", "georgia", 2025), ("cbb", "texas", 2027)):
            self.assertEqual(render_team_wrapped(self.con, *address), (None, False), address)

    def test_file_panels_come_from_the_season_file_for_the_exact_season(self):
        def panel(con, sport, program, year):
            school, = con.execute("SELECT canonical_name FROM programs WHERE program_id=?", (program,)).fetchone()
            return {"key": "x", "label": "Panel", "headline": f"{sport} {school} {year}", "verdict": "<b>Fact</b>.", "href": "/watch"}
        with mock.patch.object(wrapped_index, "SEASON_PANEL_PROVIDERS", [panel, lambda *a: 1 / 0]), \
                self.assertLogs("web.team_file", "WARNING"):
            page, _ = self.page("cbb", "georgia", 2027)
        shown, = page.xpath("//article[@class='file-panel']")
        self.assertEqual(_text(shown), "Panel cbb Georgia 2027 <b>Fact</b>. Full Panel")
        self.assertEqual(shown.xpath("./a/@href"), ["/watch"])

    def test_season_links_reach_both_neighbors(self):
        links = [(_text(a), a.get("href")) for a in self.page()[0].xpath("//ul[@class='wr-links']//a")]
        self.assertEqual(links, [
            ("2025 Georgia Season File", "/cfb/teams/georgia/2025"), ("Georgia football history", "/cfb/teams/georgia"),
            ("Previous season wrapped: 1895", "/cfb/wrapped/georgia/1895"), ("Next season wrapped: 2026", "/cfb/wrapped/georgia/2026"),
            ("Wrap another school’s season", "/wrapped"),
        ])


class WireTests(FixtureCase):
    def headlines(self, *address):
        return page_wire(self.page(*address)[0])

    def test_stories_match_the_exact_team_sport_and_current_season(self):
        self.assertEqual(self.headlines("cfb", "georgia", 2026),
                         ["Georgia surges", "Georgia résumé", "Georgia meets Texas", "How sure is number one"])
        self.assertEqual(self.headlines("cbb", "georgia", 2027), ["Georgia hoops slides"])
        self.assertEqual(self.headlines("cbb", "marquette", 2027), ["Marquette on the bubble"])

    def test_older_seasons_and_older_releases_show_none(self):
        self.assertEqual(self.headlines("cfb", "georgia", 2025), [])
        with closing(sqlite3.connect(":memory:")) as con:
            con.row_factory = sqlite3.Row
            self.con.backup(con)
            con.execute("DROP TABLE wire_stories")
            page = html.fromstring(render_team_wrapped(con, "cfb", "georgia", 2026)[0])
        self.assertEqual(page_wire(page), [])


def page_wire(page) -> list[str]:
    return [_text(h) for h in page.xpath("//section[@aria-labelledby='wr-wire']//h3")]


class ShareTests(FixtureCase):
    def test_share_card_carries_one_team_and_its_canonical_address(self):
        page, _ = self.page()
        url = "https://sportsrank.top/cfb/wrapped/georgia/2025"
        spec = _spec(page)
        self.assertEqual(page.xpath("//link[@rel='canonical']/@href"), [url])
        self.assertEqual((spec["url"], spec["eyebrow"], spec["headline"], spec["subtitle"]),
                         (url, "Season Wrapped", "Georgia", "#2 in CORS · 3–1 · Completed season"))
        self.assertEqual(spec["rows"], [
            {"label": "Preseason to final", "value": "#6 to #2", "tone": "rise"},
            {"label": "Defining win", "value": "23–20 over Texas", "tone": "rise"},
            {"label": "Toughest loss", "value": "14–17 to Texas A&M", "tone": "fall"},
            {"label": "Game of the year", "value": "Texas (AEV 71.2)"},
        ])
        self.assertEqual(page.xpath("//button[@data-share-copy]/@data-copy-url"), [url])

    def test_shared_pages_never_load_a_script_that_reads_follows(self):
        markup = render_team_wrapped(self.con, "cfb", "georgia", 2026)[0]
        scripts = html.fromstring(markup).xpath("//script/@src")
        self.assertEqual([s.partition("?")[0] for s in scripts], ["/cfb/assets/spread-card.js", "/cfb/assets/feature-card.js"])
        for script in scripts:
            self.assertNotIn(KEY, (WEBSITE / script.partition("?")[0].lstrip("/")).read_text(encoding="utf-8"))
        self.assertNotIn(KEY, markup)
        self.assertNotIn("wrapped.js", markup)

    def test_script_makes_no_request_and_writes_nothing(self):
        script = (WEBSITE / "cfb/assets/wrapped.js").read_text(encoding="utf-8")
        for call in ("fetch(", "XMLHttpRequest", "sendBeacon", "setItem", "removeItem", "innerHTML", "document.cookie", "location"):
            self.assertNotIn(call, script)


class LandingTests(FixtureCase):
    def landing(self, **query):
        return html.fromstring(render_wrapped_landing(self.con, query))

    def test_a_first_visit_has_forms_and_real_examples_without_scripts(self):
        page = self.landing()
        self.assertEqual(page.xpath("//link[@rel='canonical']/@href"), ["https://sportsrank.top/wrapped"])
        self.assertIn("hidden", page.get_element_by_id("wrapped-my-teams").attrib)
        for form, sport, year, active in zip(page.xpath("//form[@class='wr-chooser']"), ("cfb", "cbb"), ("2026", "2027"), ("2026", "2027"), strict=True):
            self.assertEqual((form.get("method"), form.get("action")), ("get", "/wrapped"))
            self.assertEqual(form.xpath(".//input[@name='sport']/@value"), [sport])
            self.assertEqual(form.xpath(".//select[@name='year']/option[@selected]/@value"), [year])
            self.assertIn("(in progress)", form.xpath(".//option[@selected]")[0].text)
            schools = form.xpath(".//datalist")[0]
            self.assertEqual((form.xpath(".//input[@name='team']/@list"), schools.get("data-active-year")), ([schools.get("id")], active))
            self.assertIn("georgia", schools.xpath("./option/@data-slug"))
            self.assertNotIn("chicago", schools.xpath("./option/@data-slug"))
        featured = page.xpath("//li[@class='wr-pick']")
        self.assertGreaterEqual(len(featured), 5)
        for card in featured:
            sport, slug, year = ROUTE.fullmatch(card.xpath("./a/@href")[0]).groups()
            self.assertIsNotNone(render_team_wrapped(self.con, sport, slug, int(year))[0])
        text = _text(page.find(".//main"))
        self.assertIn("Beat Rice 10–9 for the season’s highest play-by-play AEV, 80.0 (A+).", text)
        self.assertIn("1–1. From #30 in the preseason to #20 so far.", text)

    def test_submitted_choices_lead_to_the_shareable_address(self):
        for query, path in (
            ({"sport": "cfb", "team": "Georgia", "year": "2025"}, "/cfb/wrapped/georgia/2025"),
            ({"sport": "CFB", "team": " texas a&m ", "year": "2026"}, "/cfb/wrapped/texas-a-m/2026"),
            ({"sport": "cfb", "team": "uga", "year": "2025"}, "/cfb/wrapped/georgia/2025"),
            ({"sport": "cbb", "team": "marquette"}, "/cbb/wrapped/marquette/2027"),
        ):
            with self.subTest(query=query):
                self.assertEqual(wrapped_target(self.con, query), path)
                page = self.landing(**query)
                self.assertEqual(page.xpath("//link[@rel='canonical']/@href"), ["https://sportsrank.top" + path])
                self.assertEqual(_spec(page)["url"], "https://sportsrank.top" + path)

    def test_choices_without_a_page_explain_themselves(self):
        for query, words in (
            ({"sport": "cfb", "team": "<script>x", "year": "2025"}, "No football school matched “<script>x”."),
            ({"sport": "cfb", "team": "georgia", "year": "1950"}, "The closest is 1895 ."),
            ({"sport": "cfb", "team": "georgia", "year": "²"}, "The closest is 2026 ."),
            ({"sport": "cfb", "team": "chicago", "year": "2025"}, "Chicago has no football seasons to wrap."),
            ({"sport": "nfl", "team": "bears"}, "Choose a sport, a school and a season below."),
            ({"sport": "cbb"}, "Choose a school below."),
        ):
            with self.subTest(query=query):
                self.assertIsNone(wrapped_target(self.con, query))
                page = self.landing(**query)
                message, = page.xpath("//p[@class='wr-message']")
                self.assertIn(words, _text(message))
                self.assertFalse(message.xpath(".//script"))
                self.assertEqual(page.xpath("//meta[@name='robots']/@content"), ["noindex"])

    def test_a_teams_parameter_changes_nothing(self):
        self.assertEqual(render_wrapped_landing(self.con, {"teams": "cfb:georgia"}), render_wrapped_landing(self.con, {}))


class CopyTests(FixtureCase):
    def test_visitors_never_read_process_words(self):
        pages = [render_wrapped_landing(self.con, {})] + [
            render_team_wrapped(self.con, *a)[0] for a in (("cfb", "georgia", 2025), ("cfb", "georgia", 2026), ("cbb", "marquette", 2027))]
        for page in pages:
            self.assertIsNone(INTERNAL.search(_text(html.fromstring(page).find(".//main"))))

    def test_web_modules_need_only_the_standard_library(self):
        assert_web_stdlib_imports(self, "import web.wrapped_index, web.render_wrapped")


@unittest.skipUnless(HAS_RELEASE, "SPORTSRANK_TEST_SERVING_DB not set")
class ReleaseTests(unittest.TestCase):
    """Facts checked against separate queries of a real release."""

    SEASONS = (("cfb", "georgia", 2024), ("cfb", "indiana", 2025), ("cfb", "georgia", 2026), ("cfb", "utah", 2026),
               ("cbb", "duke", 2024), ("cbb", "duke", 2026), ("cbb", "marquette", 2027), ("cbb", "duke", 2027))

    @classmethod
    def setUpClass(cls):
        cls.con = _open(SERVING_DB)
        cls.addClassCleanup(cls.con.close)

    def one(self, sql, *args):
        return self.con.execute(sql, args).fetchone()

    def test_every_headline_fact_matches_the_archive(self):
        for sport, slug, year in self.SEASONS:
            with self.subTest(sport=sport, slug=slug, year=year):
                season = self.one("SELECT s.*,p.program_id FROM seasons s JOIN sports sp USING(sport_id) JOIN programs p USING(sport_id) "
                                  "WHERE sp.slug=? AND s.year=? AND p.slug=?", sport, year, slug)
                pid, sid = season["program_id"], season["season_id"]
                ranks = self.con.execute("SELECT r.rank,r.rating,r.record_text FROM rankings r JOIN checkpoints c USING(checkpoint_id) "
                                         "WHERE c.season_id=? AND r.program_id=? ORDER BY c.sort_order", (sid, pid)).fetchall()
                side = ("SELECT CASE WHEN home_program_id=:p THEN home_cors_delta ELSE away_cors_delta END AS delta,"
                        "CASE WHEN home_program_id=:p THEN home_score-away_score ELSE away_score-home_score END AS margin,aev,aev_estimated,"
                        "CASE WHEN home_program_id=:p THEN home_score||'–'||away_score ELSE away_score||'–'||home_score END AS score,"
                        "CASE WHEN home_program_id=:p THEN away_school ELSE home_school END AS opponent FROM games "
                        "WHERE season_id=:s AND :p IN (home_program_id,away_program_id) AND home_score IS NOT NULL")
                key = {"p": pid, "s": sid}
                win = self.con.execute(f"SELECT * FROM ({side}) WHERE margin>0 ORDER BY delta DESC LIMIT 1", key).fetchone()
                loss = self.con.execute(f"SELECT * FROM ({side}) WHERE margin<0 AND delta<0 ORDER BY delta LIMIT 1", key).fetchone()
                drama = self.con.execute(f"SELECT * FROM ({side}) WHERE aev_estimated=0 ORDER BY aev DESC LIMIT 1", key).fetchone()

                markup, final = render_team_wrapped(self.con, sport, slug, year)
                page = html.fromstring(markup)
                self.assertEqual(final, bool(season["is_final"]))
                record = ranks[-1]["record_text"].replace("-", "–")
                lede = _text(page.xpath("//p[@class='wr-lede']")[0])
                self.assertIn(f'{record} and #{ranks[-1]["rank"]} in CORS with a {ranks[-1]["rating"]} rating', lede)
                arc = " ".join(_text(c) for c in page.xpath("//dl[@class='wr-arc']/div"))
                for name, rank in (("Preseason", ranks[0]["rank"]), ("Peak rank", min(r["rank"] for r in ranks)),
                                   ("Low rank", max(r["rank"] for r in ranks))):
                    self.assertIn(f"{name} #{rank} ", arc)
                for name, game, verb in (("win", win, "Won"), ("loss", loss, "Lost"), ("drama", drama, "")):
                    if game is None:
                        continue
                    card, = page.xpath(f"//article[@data-wrapped-game='{name}']")
                    self.assertIn(f'{verb} {game["score"]}'.strip(), _text(card))
                    self.assertIn(game["opponent"], _text(card))
                    self.assertTrue(card.xpath(".//a[text()='Game card' or text()='Excitement grades']"))
                self.assertIn(f'AEV {drama["aev"]:.1f}', self.card_text(page, "drama"))
                self.assertGreaterEqual(len(page.xpath("//article[@class='file-panel']/a[starts-with(@href,'/')]")), 5)
                self.assertEqual(_spec(page)["url"], f"https://sportsrank.top/{sport}/wrapped/{slug}/{year}")
                self.assertEqual(len(_spec(page)["rows"]), 4)

    @staticmethod
    def card_text(page, key):
        return _text(page.xpath(f"//article[@data-wrapped-game='{key}']")[0])

    def test_known_georgia_and_marquette_seasons(self):
        def spec(*address):
            return {r["label"]: r["value"] for r in _spec(html.fromstring(render_team_wrapped(self.con, *address)[0]))["rows"]}
        self.assertEqual(spec("cfb", "georgia", 2024), {
            "Preseason to final": "#1 to #8", "Defining win": "34–3 over Clemson", "Toughest loss": "10–28 to Ole Miss",
            "Game of the year": "Texas (AEV 82.1)"})
        self.assertEqual(load_wrapped(self.con, "cfb", "georgia", 2024).league_record, "7–2")
        indiana = load_wrapped(self.con, "cfb", "indiana", 2025)
        self.assertEqual((indiana.record, indiana.toughest_loss), ("16–0", None))
        # The archive's 1900 record for MIT is 0–0, although four results are listed.
        self.assertEqual(load_wrapped(self.con, "cfb", "mit", 1900).record, "0–3–1")

    def test_a_record_that_omits_listed_games_says_so(self):
        # Program 353 is stored at 16–6 in 1949–50 against 18–6 in its listed Division I results.
        slug, = self.one("SELECT slug FROM programs WHERE program_id=353")
        page = html.fromstring(render_team_wrapped(self.con, "cbb", slug, 1950)[0])
        self.assertIn("16–6", _text(page.xpath("//p[@class='wr-lede']")[0]))
        self.assertIn("The record leaves out some of the season’s listed games.", _text(page.find(".//main")))

    def test_real_wire_stories_stay_with_their_team_and_season(self):
        stories = [{"story_id": s.story_id, "sport": s.sport, "category": s.category, "story_date": s.story_date, "kicker": s.kicker,
                    "headline": s.headline, "dek": s.dek, "evidence_label": s.evidence_label, "evidence_href": s.evidence_href,
                    "subject_key": s.subject_key, "facts_json": json.dumps(s.facts)} for s in generate_wire_stories(self.con)]
        named = {(sport, slug): 0 for sport, slug, *_ in self.SEASONS}
        with mock.patch.object(wrapped_index, "load_wire_stories", lambda con, sport: [s for s in stories if s["sport"] == sport]):
            for sport, slug, year in self.SEASONS:
                wire = load_wrapped(self.con, sport, slug, year).wire
                if year in (2024, 2025) or (sport, year) == ("cbb", 2026):
                    self.assertEqual(wire, (), (sport, slug, year))
                for story in wire:
                    self.assertEqual(story["sport"], sport)
                named[sport, slug] += len(wire)
        self.assertTrue(all(named[key] for key in (("cfb", "utah"), ("cbb", "marquette"), ("cbb", "duke"))), named)

    def test_a_spread_of_seasons_from_every_era_renders(self):
        rows = self.con.execute("SELECT sp.slug,p.slug,s.year,s.is_final FROM season_members m JOIN seasons s USING(season_id) "
                                "JOIN programs p USING(program_id) JOIN sports sp ON sp.sport_id=s.sport_id "
                                "ORDER BY sp.slug,s.year,p.slug").fetchall()[::151]
        rows += [("cfb", "yale", year, 1) for year in (1872, 1888, 1896)]
        self.assertGreater(len(rows), 200)
        for sport, slug, year, final in map(tuple, rows):
            with self.subTest(sport=sport, slug=slug, year=year):
                markup, over = render_team_wrapped(self.con, sport, slug, year)
                self.assertEqual(over, bool(final))
                self.assertLessEqual(len(_spec(html.fromstring(markup))["rows"]), 4)

    def test_landing_examples_cover_both_sports_and_states(self):
        page = html.fromstring(render_wrapped_landing(self.con, {}))
        found = [ROUTE.fullmatch(h).groups() for h in page.xpath("//li[@class='wr-pick']/a/@href")]
        self.assertEqual({(sport, year) for sport, _, year in found},
                         {("cfb", "2026"), ("cfb", "2025"), ("cbb", "2027"), ("cbb", "2026")})
        self.assertGreaterEqual(len(found), 10)


class BrowserCase(FixtureCase):
    """Runs on the fixture, and again on a real release when one is named."""

    SHARED = ("/cfb/wrapped/georgia/2026", "/cfb/wrapped/georgia/2025", "/cbb/wrapped/marquette/2027")

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        source = SERVING_DB if HAS_RELEASE else cls.database
        server = make_server("127.0.0.1", 0, _serve(lambda: _open(source, check_same_thread=False)),
                             server_class=_ThreadingWSGIServer, handler_class=_QuietHandler)
        cls.addClassCleanup(server.server_close)
        cls.addClassCleanup(server.shutdown)
        quiet = mock.patch.object(_QuietHandler, "log_message", lambda *args: None)
        quiet.start()
        cls.addClassCleanup(quiet.stop)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        cls.origin = f"http://127.0.0.1:{server.server_port}"
        cls.browser = Chromium(cls.root / "browser")
        cls.addClassCleanup(cls.browser.close)

    LINKS = "[...document.querySelectorAll('#wrapped-my-teams li a')].map(a => a.getAttribute('href'))"
    VISIBLE = "document.getElementById('wrapped-my-teams').checkVisibility()"
    TEAMS = '{"v":1,"teams":["cfb:georgia","cbb:marquette"]}'

    def goto(self, path):
        self.browser.goto(self.origin + path)

    def store(self, value):
        self.browser.js(f"localStorage.setItem('{KEY}', {json.dumps(value)})")

    def assert_fits(self):
        self.assertEqual(self.browser.js("document.documentElement.scrollWidth - document.documentElement.clientWidth"), 0)
        self.assertEqual(self.browser.js("""[...document.querySelectorAll("main *")].filter(e => e.checkVisibility() &&
          e.getBoundingClientRect().right > innerWidth + .5).map(e => e.outerHTML.slice(0, 200))"""), [])


@unittest.skipUnless(BROWSER, "Chromium is required to check Season Wrapped in a real browser")
class ChooserBrowserTests(BrowserCase):
    def test_a_fresh_visitor_chooses_a_school_and_reaches_its_page(self):
        for size in (DESKTOP, PHONE):
            for sport, school, path in (("cfb", "Georgia", "/cfb/wrapped/georgia/2025"), ("cbb", "Marquette", "/cbb/wrapped/marquette/2027")):
                with self.subTest(size=size, sport=sport):
                    self.browser.new_page(size)
                    self.goto("/wrapped")
                    self.assertFalse(self.browser.js(self.VISIBLE))
                    self.assertGreaterEqual(self.browser.js("document.querySelectorAll('.wr-pick a').length"), 5)
                    self.assert_fits()
                    form = f"form[aria-labelledby=wr-choose-{sport}]"
                    self.browser.js(f"""document.querySelector("{form} [name=team]").value = "{school}";
                      document.querySelector("{form} [name=year]").value = "{path[-4:]}"; window.leaving = true""")
                    self.browser.click(f"{form} button")
                    self.browser.wait("!window.leaving")
                    self.assertEqual(self.browser.js("location.pathname + location.search"), path)
                    self.assertEqual(self.browser.errors, [])

    def test_followed_teams_link_straight_to_their_pages(self):
        for size in (DESKTOP, PHONE):
            with self.subTest(size=size):
                self.browser.new_page(size)
                self.goto("/wrapped")
                self.store(self.TEAMS)
                self.goto("/wrapped")
                self.assertTrue(self.browser.js(self.VISIBLE))
                self.assertEqual(self.browser.js(self.LINKS), ["/cfb/wrapped/georgia/2026", "/cbb/wrapped/marquette/2027"])
                self.assertEqual(self.browser.js("document.querySelector('#wrapped-my-teams ul').innerText.replace(/\\s+/g, ' ')"),
                                 "Georgia football 2026 season so far Marquette basketball 2026–27 season so far")
                self.assert_fits()
                self.assertEqual(self.browser.js(f"localStorage.getItem('{KEY}')"), self.TEAMS)
                self.browser.js("window.leaving = true")
                self.browser.click("#wrapped-my-teams li a")
                self.browser.wait("!window.leaving")
                self.assertEqual(self.browser.js("location.href"), self.origin + "/cfb/wrapped/georgia/2026")
                # Nothing the browser asked for names the other followed school.
                self.assertFalse([url for url in self.browser.requests if "marquette" in url or "teams=" in url])
                self.assertEqual(self.browser.errors, [])

    def test_missing_blocked_and_damaged_lists_leave_the_page_alone(self):
        for name, script in (("blocked", BLOCKED), ("missing", 'Object.defineProperty(window, "localStorage", {value: null});')):
            with self.subTest(storage=name):
                self.browser.new_page(PHONE, before_load=script)
                self.goto("/wrapped")
                self.assertFalse(self.browser.js(self.VISIBLE))
                self.assertTrue(self.browser.js("document.querySelector('.wr-chooser').checkVisibility()"))
                self.assertEqual(self.browser.errors, [])
        self.browser.new_page(DESKTOP)
        self.goto("/wrapped")
        georgia = ["/cfb/wrapped/georgia/2026"]
        for raw, links in (
            ("{not json", []), ("null", []), ("42", []), ('{"v":1}', []), ("[null,3,{},[]]", []), ("", []), ('["cfb:nobody"]', []),
            ('["cfb:<img src=x onerror=alert(1)>"]', []), ('["__proto__","cfb:constructor"]', []),
            ('[" CFB:Georgia ","cfb:georgia"]', georgia), ('[{"sport":"cfb","slug":"georgia"}]', georgia),
            ("cfb:georgia,cbb:marquette", [*georgia, "/cbb/wrapped/marquette/2027"]),
        ):
            with self.subTest(raw=raw):
                self.store(raw)
                self.goto("/wrapped")
                self.assertEqual(self.browser.js(self.LINKS), links)
                self.assertEqual(self.browser.js(self.VISIBLE), bool(links))
                self.assertEqual(self.browser.js(f"localStorage.getItem('{KEY}')"), raw)
        self.assertEqual(self.browser.errors, [])


@unittest.skipUnless(BROWSER, "Chromium is required to check Season Wrapped in a real browser")
class SharedBrowserTests(BrowserCase):
    def shown(self):
        self.browser.wait("document.querySelector('.share-card-bar').dataset.cardBound === '1'")
        return self.browser.js("""({html: document.documentElement.outerHTML, url: location.href,
          canonical: document.querySelector("link[rel=canonical]").href,
          spec: document.querySelector("[data-card-spec]").dataset.cardSpec})""")

    def test_follows_change_nothing_on_a_shared_page(self):
        followed = '{"v":1,"teams":["cbb:gonzaga","cfb:boise-state","cbb:creighton"]}'
        for size in (DESKTOP, PHONE):
            for path in self.SHARED:
                with self.subTest(size=size, path=path):
                    self.browser.new_page(size)
                    self.goto(path)
                    fresh = self.shown()
                    self.assert_fits()
                    self.store(followed)
                    self.browser.requests.clear()
                    self.goto(path)
                    personal = self.shown()
                    self.assertEqual(personal, fresh)
                    self.assertEqual((fresh["url"], fresh["canonical"]), (self.origin + path, "https://sportsrank.top" + path))
                    self.assertEqual(json.loads(fresh["spec"])["url"], "https://sportsrank.top" + path)
                    for team in ("gonzaga", "boise-state", "creighton"):
                        self.assertNotIn(team, fresh["spec"].casefold())
                        self.assertFalse([url for url in self.browser.requests if team in url])
                    self.assertFalse([url for url in self.browser.requests if "wrapped.js" in url or "my-teams" in url])
                    self.assertEqual(self.browser.errors, [])

    def test_copy_and_save_use_only_the_canonical_address(self):
        capture = """window.copied = []; window.saved = [];
          Object.defineProperty(navigator, "clipboard", {value: {writeText: async text => { copied.push(text); }}});
          HTMLAnchorElement.prototype.click = function () { saved.push(this.download); };"""
        for size in (DESKTOP, PHONE):
            with self.subTest(size=size):
                self.browser.new_page(size, before_load=capture)
                self.goto("/cfb/wrapped/georgia/2026")
                self.store(self.TEAMS)
                self.goto("/cfb/wrapped/georgia/2026")
                self.browser.wait("document.querySelector('[data-share-save]').checkVisibility()")
                self.browser.click("[data-share-copy]")
                self.browser.wait("copied.length")
                self.assertEqual(self.browser.js("copied"), ["https://sportsrank.top/cfb/wrapped/georgia/2026"])
                self.browser.wait("!document.querySelector('[data-share-save]').disabled")
                self.browser.click("[data-share-save]")
                self.browser.wait("saved.length")
                self.assertEqual(self.browser.js("saved"), ["sportsrank-cfb-georgia-2026-wrapped.png"])
                self.assertEqual(self.browser.errors, [])

    def test_responses_say_whether_the_season_is_over(self):
        self.browser.new_page(DESKTOP)
        self.goto("/wrapped")
        self.assertEqual(self.browser.js(f"""Promise.all({json.dumps(["/wrapped", *self.SHARED, "/cfb/wrapped/nobody/2026"])}.map(
          async path => {{ const r = await fetch(path); return [r.status, r.headers.get("cache-control")]; }}))"""),
          [[200, PUBLIC], [200, PUBLIC], [200, HISTORICAL], [200, PUBLIC], [404, PUBLIC]])


class LeagueRecordPostseasonTests(unittest.TestCase):
    def test_postseason_conference_title_counts_while_ncaa_and_bowl_rematches_do_not(self):
        from web.wrapped_index import _is_wrapped_league_game

        # Explicit conference flag (e.g., CBB conference tournament)
        self.assertTrue(_is_wrapped_league_game({"postseason": 1, "conference_game": 1, "ncaa_round": ""}, "SEC", "SEC", sport="cbb", year=2026))
        self.assertTrue(_is_wrapped_league_game({"postseason": 0, "conference_game": None, "ncaa_round": ""}, "SEC", "SEC", sport="cfb", year=2026))
        # NCAA tournament rematches never count, even if conference_game=1
        self.assertFalse(_is_wrapped_league_game({"postseason": 1, "conference_game": 0, "ncaa_round": "Elite 8"}, "ACC", "ACC", sport="cbb", year=2026))
        self.assertFalse(_is_wrapped_league_game({"postseason": 1, "conference_game": 1, "ncaa_round": "Sweet 16"}, "ACC", "ACC", sport="cbb", year=2026))
        # Unnamed CFB Week 15 conference championship (matches real 2024/2025 archive row: postseason=1, conference_game=None, game_name='', game_date='')
        title_row = {"postseason": 1, "conference_game": None, "ncaa_round": "", "game_name": "", "game_date": "", "start_utc": "", "week": 15, "home_school": "Texas", "away_school": "Georgia"}
        self.assertTrue(_is_wrapped_league_game(title_row, "SEC", "SEC", sport="cfb", year=2024, first_post_week=15))
        # Later-week unnamed CFP / bowl rematch stays excluded
        cfp_row = {"postseason": 1, "conference_game": None, "ncaa_round": "", "game_name": "", "game_date": "", "start_utc": "", "week": 19, "home_school": "Oregon", "away_school": "Ohio State"}
        self.assertFalse(_is_wrapped_league_game(cfp_row, "Big Ten", "Big Ten", sport="cfb", year=2024, first_post_week=15))
        # Army–Navy stays excluded even in same conference
        army_navy = {"postseason": 1, "conference_game": None, "ncaa_round": "", "game_name": "", "game_date": "", "start_utc": "", "week": 15, "home_school": "Army", "away_school": "Navy"}
        self.assertFalse(_is_wrapped_league_game(army_navy, "American Athletic", "American Athletic", sport="cfb", year=2024, first_post_week=15))
        # Pre-1992 bowl in first postseason week stays excluded
        old_bowl = {"postseason": 1, "conference_game": None, "ncaa_round": "", "game_name": "", "game_date": "1965-12-18", "start_utc": "", "week": 15, "home_school": "Ole Miss", "away_school": "Auburn"}
        self.assertFalse(_is_wrapped_league_game(old_bowl, "SEC", "SEC", sport="cfb", year=1965, first_post_week=15))
        # Dated late-December bowl in first postseason week stays excluded
        dec_bowl = {"postseason": 1, "conference_game": None, "ncaa_round": "", "game_name": "", "game_date": "2024-12-28", "start_utc": "", "week": 18, "home_school": "Colorado", "away_school": "BYU"}
        self.assertFalse(_is_wrapped_league_game(dec_bowl, "Big 12", "Big 12", sport="cfb", year=2024, first_post_week=18))
        # Named conference championship counts; named bowl/playoff does not
        named_title = {"postseason": 1, "conference_game": None, "ncaa_round": "", "game_name": "SEC Championship", "week": 15}
        named_cfp = {"postseason": 1, "conference_game": None, "ncaa_round": "", "game_name": "CFP National Championship", "week": 20}
        self.assertTrue(_is_wrapped_league_game(named_title, "SEC", "SEC", sport="cfb", year=2024, first_post_week=15))
        self.assertFalse(_is_wrapped_league_game(named_cfp, "SEC", "SEC", sport="cfb", year=2024, first_post_week=15))

    def test_rendered_wrapped_counts_unnamed_archive_title_game_and_excludes_playoff_rematch(self):
        """End-to-end fixture modeled on actual 2024 archive rows (postseason=1, conference_game=NULL, empty name/date)."""
        with closing(sqlite3.connect(":memory:")) as con:
            con.row_factory = sqlite3.Row
            init_database(con)
            sid, season_id = seed_sport(con, "cfb", 2024, "2025-01-25T00:00:00+00:00", is_final=1)
            cp_id, pids = seed_checkpoint(
                con, sid, season_id, "FINAL", "Final", 20,
                [("Georgia", 1, "30.0", "11-3"), ("Texas", 2, "29.0", "13-3"), ("Alabama", 3, "25.0", "9-4"),
                 ("Notre Dame", 4, "28.0", "14-2"), ("Army", 5, "12.0", "12-2"), ("Navy", 6, "8.0", "10-3")],
            )
            for name, conf in (("Georgia", "SEC"), ("Texas", "SEC"), ("Alabama", "SEC"),
                               ("Notre Dame", "FBS Independents"), ("Army", "American Athletic"), ("Navy", "American Athletic")):
                con.execute("UPDATE rankings SET conference=? WHERE checkpoint_id=? AND program_id=?", (conf, cp_id, pids[name]))
                con.execute("INSERT INTO season_members(season_id,program_id,rank,rating,record_text,conference) "
                            "SELECT ?,program_id,rank,rating_num,record_text,? FROM rankings WHERE checkpoint_id=? AND program_id=?",
                            (season_id, conf, cp_id, pids[name]))
            # Regular-season SEC games (postseason=0, conference_game=NULL)
            seed_game(con, season_id, 5, "Alabama", "Georgia", home_score=41, away_score=34,
                      home_program_id=pids["Alabama"], away_program_id=pids["Georgia"], conference_game=None, postseason=0, game_date="")
            seed_game(con, season_id, 8, "Texas", "Georgia", home_score=15, away_score=30,
                      home_program_id=pids["Texas"], away_program_id=pids["Georgia"], conference_game=None, postseason=0, game_date="")
            seed_game(con, season_id, 10, "Texas", "Alabama", home_score=28, away_score=21,
                      home_program_id=pids["Texas"], away_program_id=pids["Alabama"], conference_game=None, postseason=0, game_date="")
            # Week 15 SEC Championship — exact real 2024 archive shape: postseason=1, conference_game=NULL, game_name='', game_date=''
            seed_game(con, season_id, 15, "Texas", "Georgia", home_score=19, away_score=22,
                      home_program_id=pids["Texas"], away_program_id=pids["Georgia"], conference_game=None, postseason=1, game_date="", game_name="")
            # Week 16 Army–Navy (same conference, postseason=1, conference_game=NULL — MUST NOT count)
            seed_game(con, season_id, 16, "Army", "Navy", home_score=13, away_score=31,
                      home_program_id=pids["Army"], away_program_id=pids["Navy"], conference_game=None, postseason=1, game_date="", game_name="")
            # Week 19 CFP rematch between SEC teams (postseason=1, conference_game=NULL — MUST NOT count)
            seed_game(con, season_id, 19, "Georgia", "Alabama", home_score=20, away_score=24,
                      home_program_id=pids["Georgia"], away_program_id=pids["Alabama"], conference_game=None, postseason=1, game_date="", game_name="")
            # Week 19 non-conference CFP game (Georgia vs Notre Dame)
            seed_game(con, season_id, 19, "Georgia", "Notre Dame", home_score=10, away_score=23,
                      home_program_id=pids["Georgia"], away_program_id=pids["Notre Dame"], conference_game=None, postseason=1, game_date="", game_name="")
            # Undecided scheduled game (MUST NOT count)
            seed_game(con, season_id, 15, "Georgia", "Alabama", status="scheduled",
                      home_program_id=pids["Georgia"], away_program_id=pids["Alabama"], conference_game=None, postseason=1, game_date="")
            con.commit()

            ga_html, _ = render_team_wrapped(con, "cfb", "georgia", 2024)
            tx_html, _ = render_team_wrapped(con, "cfb", "texas", 2024)
            army_html, _ = render_team_wrapped(con, "cfb", "army", 2024)
            # Georgia: lost at Alabama (W5), won at Texas (W8), won W15 SEC title vs Texas -> 2–1 (W19 CFP loss to Alabama excluded!)
            self.assertIn("<dt>Against SEC teams</dt><dd><strong>2–1</strong>", ga_html)
            # Texas: lost to Georgia (W8), beat Alabama (W10), lost W15 SEC title to Georgia -> 1–2
            self.assertIn("<dt>Against SEC teams</dt><dd><strong>1–2</strong>", tx_html)
            # Army: only Army–Navy in AAC -> no conference record row shown
            self.assertNotIn("Against American Athletic teams", army_html)

    @unittest.skipUnless(HAS_RELEASE, "SPORTSRANK_TEST_SERVING_DB not set")
    def test_real_archive_title_games_and_postseason_negative_controls(self):
        with closing(_open(SERVING_DB)) as con:
            # 2024 Georgia & Texas: both 7–2 against SEC teams (including Week 15 SEC Championship 22–19)
            ga24_html, _ = render_team_wrapped(con, "cfb", "georgia", 2024)
            tx24_html, _ = render_team_wrapped(con, "cfb", "texas", 2024)
            self.assertIn("<dt>Against SEC teams</dt><dd><strong>7–2</strong>", ga24_html)
            self.assertIn("<dt>Against SEC teams</dt><dd><strong>7–2</strong>", tx24_html)
            # Second title year (2025): Georgia includes W15 SEC title over Alabama (28–7), excludes W19 CFP loss to Ole Miss (34–39) -> 8–1
            ga25_html, _ = render_team_wrapped(con, "cfb", "georgia", 2025)
            self.assertIn("<dt>Against SEC teams</dt><dd><strong>8–1</strong>", ga25_html)
            # 2025 Indiana: includes W15 Big Ten title over Ohio State (13–10), excludes W20 CFP semifinal over Oregon (56–22) -> 10–0
            ind25_html, _ = render_team_wrapped(con, "cfb", "indiana", 2025)
            self.assertIn("<dt>Against Big Ten teams</dt><dd><strong>10–0</strong>", ind25_html)
            # 2024 Oregon: includes W15 Big Ten title over Penn State (45–37), excludes W19 Rose Bowl CFP loss to Ohio State (21–41) -> 10–0
            ore24_html, _ = render_team_wrapped(con, "cfb", "oregon", 2024)
            self.assertIn("<dt>Against Big Ten teams</dt><dd><strong>10–0</strong>", ore24_html)
            # 2024 BYU: excludes W18 Alamo Bowl win over conference mate Colorado (36–14) -> 7–2
            byu24_html, _ = render_team_wrapped(con, "cfb", "byu", 2024)
            self.assertIn("<dt>Against Big 12 teams</dt><dd><strong>7–2</strong>", byu24_html)
            # 2024 Army: includes W15 AAC title over Tulane, excludes W16 Army–Navy loss -> 9–0
            army24_html, _ = render_team_wrapped(con, "cfb", "army", 2024)
            self.assertIn("<dt>Against American Athletic teams</dt><dd><strong>9–0</strong>", army24_html)
            # 2026 CBB Duke: conference + ACC tournament counted, NCAA tournament games excluded
            duke26 = load_wrapped(con, "cbb", "duke", 2026)
            self.assertEqual(duke26.league_record, "20–1")
            # Official regular-season conference standings for 2024 SEC remain unchanged (Georgia 6–2, Texas 7–1)
            from web.render_conferences import render_conference_season
            sec24_html, _ = render_conference_season(con, "cfb", "sec", 2024)
            self.assertIn("7–1", sec24_html)
            self.assertIn("6–2", sec24_html)


if __name__ == "__main__":
    unittest.main()
