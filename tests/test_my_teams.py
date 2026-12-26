"""My Teams: address parsing, cards, caching, and the whole journey in headless Chromium."""

from __future__ import annotations

import base64
from contextlib import closing
import itertools
import json
import os
from pathlib import Path
import queue
import re
import sqlite3
import subprocess
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock
from wsgiref.simple_server import make_server

from lxml import html

from tests.front_fixtures import seed_checkpoint, seed_game, seed_sport
from tests.test_web_site import CHROME, _wsgi_call
from web import render_my_teams as my_teams
from web.app import _QuietHandler, _ThreadingWSGIServer, create_app
from web.schema import init_database

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "website"
BROWSER = CHROME or next(map(str, sorted(
    Path.home().glob(".cache/ms-playwright/chromium_headless_shell-*/*/chrome-headless-shell"), reverse=True,
)), None)
PUBLIC = "public, max-age=300, s-maxage=3600"
PRIVATE = "private, no-store"
KEY = "sr-my-teams"
DESKTOP, PHONE = (1280, 800), (390, 844)


def _text(node) -> str:
    """The words a visitor reads, with a space between neighboring elements."""
    return " ".join(" ".join(node.itertext()).split())


def _build_database(path: Path) -> None:
    with closing(sqlite3.connect(path)) as con, con:
        con.row_factory = sqlite3.Row
        init_database(con)
        cfb, cfb_season = seed_sport(con, "cfb", 2026, "2026-11-10T13:00:00+00:00")
        cbb, cbb_season = seed_sport(con, "cbb", 2027, "2026-12-20T11:00:00+00:00")
        filler = [(f"Filler {i:02d}", i, f"{20 - i * .5:.2f}", "5–5") for i in range(5, 30)]
        _, football = seed_checkpoint(con, cfb, cfb_season, "W10", "Week 10", 10, [
            ("Georgia", 1, "28.10", "9-1"), ("Texas", 2, "25.00", "8–2"),
            ("Texas A&M", 3, "24.00", "8–2"), ("Idle State", 4, "20.00", "7–3"), *filler,
        ])
        _, hoops = seed_checkpoint(con, cbb, cbb_season, "LIVE", "Live", 9990, [
            ("Duke", 1, "27.00", "10–1"), ("Georgia", 2, "22.00", "9–2"),
            ("Marquette", 3, "21.50", "8–3"), *filler,
        ], cutoff_utc="2026-12-20T11:00:00+00:00")
        con.execute("INSERT INTO programs(sport_id, slug, canonical_name) VALUES (?, 'chicago', 'Chicago')", (cfb,))
        con.executemany("INSERT INTO program_aliases(sport_id, alias_slug, program_id) VALUES (?, ?, ?)", [
            (cbb, "157", hoops["Marquette"]), (cfb, "uga", football["Georgia"]),
        ])

        def game(season, teams, week, home, away, start, **fields):
            return seed_game(con, season, week, home, away, home_program_id=teams.get(home),
                             away_program_id=teams.get(away), start_utc=start, game_date=start[:10], **fields)

        game(cfb_season, football, 9, "Georgia", "Idle State", "2026-11-01T17:00:00+00:00", home_score=31, away_score=24)
        # A past date with no score was never played as listed.
        game(cfb_season, football, 10, "Texas", "Georgia", "2026-11-08T17:00:00+00:00", home_handicap="-9")
        game(cfb_season, football, 11, "Georgia", "Filler 05", "2026-11-14T17:00:00+00:00", home_handicap="-20",
             status="cancelled")
        game(cfb_season, football, 12, "Texas", "Georgia", "2026-11-22T00:30:00+00:00", home_handicap="3.5",
             pick_path="/cfb/picks/2026/week-12/georgia-at-texas")
        game(cbb_season, hoops, 6, "Marquette", "Duke", "2026-12-18T01:00:00+00:00", home_score=70, away_score=81)
        game(cbb_season, hoops, 7, "Marquette", "Georgia", "2026-12-20T01:00:00+00:00")
        game(cbb_season, hoops, 7, "Duke", "Marquette", "2026-12-23T01:00:00+00:00", neutral_site=1)


class MyTeamsCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.root = Path(cls.temporary.name)
        cls.db_path = cls.root / "sportsrank.sqlite3"
        _build_database(cls.db_path)
        cls.app = create_app(cls.db_path, ASSETS)
        cls.addClassCleanup(cls.app.close)

    def page(self, path):
        code, headers, body = _wsgi_call(self.app, path)
        self.assertEqual(code, 200, path)
        return headers, html.fromstring(body.decode())

    def card(self, team, path="/my-teams/panel?teams="):
        cards = self.page(path + team)[1].xpath("//li[@class='my-team']")
        self.assertEqual(len(cards), 1, team)
        return cards[0]


class AddressTests(MyTeamsCase):
    def test_parsing_keeps_order_and_drops_anything_malformed(self):
        self.assertEqual(
            my_teams.parse_teams(" CFB:Georgia , cbb:marquette,cfb:georgia,nfl:bears,cfb:,cfb:a/b,<script>,cbb:duke:x,cbb:duke"),
            [("cfb", "georgia"), ("cbb", "marquette"), ("cbb", "duke")],
        )
        self.assertEqual(my_teams.parse_teams(""), [])
        # A long address is cut between entries, never inside one.
        self.assertEqual(len(my_teams.parse_teams(",".join(f"cfb:team-{i}" for i in range(500)))), 64)

    def test_aliases_unknown_schools_and_the_limit(self):
        def canonical(teams):
            return self.page(f"/my-teams/panel?teams={teams}")[1].get("data-canonical-teams")

        self.assertEqual(canonical("cbb:157,cfb:uga,cfb:georgia,cbb:nobody"), "cbb:marquette,cfb:georgia")
        self.assertEqual(canonical("cbb:nobody"), "")
        # Unknown schools do not use up places in the list.
        many = ",".join([f"cfb:nobody-{i}" for i in range(20)] + [f"cfb:filler-{i:02d}" for i in range(5, 30)])
        self.assertEqual(canonical(many), ",".join(f"cfb:filler-{i:02d}" for i in range(5, 17)))

    def test_releases_without_aliases_still_match_current_slugs(self):
        with closing(sqlite3.connect(":memory:")) as con:
            con.row_factory = sqlite3.Row
            init_database(con)
            sport, season = seed_sport(con, "cfb", 2026, "2026-11-10T13:00:00+00:00")
            seed_checkpoint(con, sport, season, "W10", "Week 10", 10, [("Georgia", 1, "28.10")])
            con.execute("DROP TABLE program_aliases")
            panel = my_teams.render_my_teams_panel(con, {"teams": "cfb:uga,cfb:georgia"})
        self.assertIn('data-canonical-teams="cfb:georgia"', panel)


class CardTests(MyTeamsCase):
    def test_football_card_skips_unplayed_dates_and_shows_its_own_side_of_the_spread(self):
        card = self.card("cfb:georgia")
        self.assertEqual([_text(d) for d in card.xpath(".//dl/div")], ["CORS rank #1", "Rating 28.10", "Record 9–1"])
        self.assertEqual(card.xpath(".//h3/a/@href"), ["/cfb/teams/georgia/2026"])
        text = _text(card)
        self.assertIn("Football", text)
        self.assertIn("Next game Nov 21 · 7:30 PM ET at #2 Texas", text)
        self.assertIn("CORS spread -3.5 · Win chance 60%", text)
        self.assertEqual(card.xpath(".//a[text()='Game card']/@href"), ["/cfb/picks/2026/week-12/georgia-at-texas"])
        remove, = card.xpath(".//button")
        self.assertEqual(dict(remove.attrib), {
            "type": "button", "class": "my-team-remove", "data-unfollow": "cfb:georgia",
            "aria-label": "Unfollow Georgia football",
        })

    def test_basketball_card_estimates_a_win_chance_before_a_spread_exists(self):
        text = _text(self.card("cbb:marquette"))
        self.assertIn("Basketball", text)
        self.assertIn("Next game Dec 22 · 8:00 PM ET vs #1 Duke", text)
        self.assertRegex(text, r"Win chance [1-4]\d% · Watch guide")
        self.assertNotIn("CORS spread", text)

    def test_idle_finished_and_unranked_teams_say_so(self):
        idle = _text(self.card("cfb:idle-state"))
        self.assertIn("Last game Nov 1 L 24–31 at Georgia", idle)
        self.assertIn("No upcoming game is listed.", idle)
        self.assertIn("Not ranked in 2026. Season records", _text(self.card("cfb:chicago")))
        with closing(sqlite3.connect(self.db_path)) as disk, closing(sqlite3.connect(":memory:")) as con:
            disk.backup(con)
            con.row_factory = sqlite3.Row
            con.execute("UPDATE seasons SET is_final = 1 WHERE year = 2026")
            panel = my_teams.render_my_teams_panel(con, {"teams": "cfb:georgia"})
        self.assertIn("The 2026 season is complete.", panel)
        self.assertNotIn("Next game", panel)

    def test_rooting_interest_leads_and_is_escaped(self):
        # The fields web.rooting_index.RootingInterest offers.
        interest = SimpleNamespace(headline="Root for Texas A&M", verdict="A <b>win</b> helps Georgia.",
                                   href="/cfb/playoff?a=1&b=2", link_label="Playoff bracket")
        with mock.patch.object(my_teams, "team_rooting_interest", return_value=interest) as rooting:
            stake, = self.card("cfb:georgia").xpath(".//p[@class='my-team-stake']")
        self.assertEqual(_text(stake), "Who to root for Root for Texas A&M. A <b>win</b> helps Georgia. · Playoff bracket")
        self.assertEqual(stake.xpath("./a/@href"), ["/cfb/playoff?a=1&b=2"])
        _, sport, program, year = rooting.call_args.args
        self.assertEqual((sport, year), ("cfb", 2026))
        with closing(sqlite3.connect(self.db_path)) as con:
            self.assertEqual(con.execute("SELECT slug FROM programs WHERE program_id = ?", (program,)).fetchone(), ("georgia",))

    def test_without_a_rooting_interest_the_card_names_the_race(self):
        def stake(team, national=(), race=None):
            slug = team.partition(":")[2]
            with mock.patch.object(my_teams, "team_rooting_interest", return_value=None), \
                    mock.patch("web.render_outlook._active", return_value=True), \
                    mock.patch("web.render_outlook._national_rows", return_value={slug: list(national)} if national else {}), \
                    mock.patch("web.render_outlook._conference_rows", return_value={slug: race} if race else {}):
                found = self.card(team).xpath(".//p[@class='my-team-stake']")
            return (_text(found[0]), found[0].xpath("./a/@href")) if found else None

        race = ("big-east", [("Big East projection", "#4 · 11.0–9.0")])
        self.assertEqual(
            stake("cbb:marquette", [("Projected NCAA field", "Last four in"), ("Seed", "11 East")], race),
            ("Projected NCAA field Last four in · Seed 11 East · Bubble Watch", ["/cbb/bubble?team=marquette"]),
        )
        self.assertEqual(
            stake("cbb:marquette", [("Projected NCAA field", "Out")], race),
            ("Big East projection #4 · 11.0–9.0 · Conference race", ["/cbb/simulator?conf=big-east"]),
        )
        self.assertEqual(
            stake("cfb:georgia", [("Projected CFP field", "Conference champion"), ("Seed", "#1")]),
            ("Projected CFP field Conference champion · Seed #1 · Playoff bracket", ["/cfb/playoff"]),
        )
        self.assertIsNone(stake("cfb:georgia"))

    def test_only_teams_still_alive_in_a_confirmed_bracket_are_in_it(self):
        teams = [SimpleNamespace(slug="georgia"), SimpleNamespace(slug="texas"), SimpleNamespace(slug="texas-a-m")]
        # Georgia beat Texas in node 3. Texas A&M awaits the winner.
        field = SimpleNamespace(confirmed=True, teams=teams, entrants=[(0,), (1,), (2,), (0, 1), (0, 1, 2)], results={3: 0})
        with mock.patch.object(my_teams, "team_rooting_interest", return_value=None), \
                mock.patch("web.season_clock.season_clock", return_value=SimpleNamespace(phase="postseason_active")), \
                mock.patch("web.render_brackets.load_bracket", return_value=field):
            shown = {team: self.card(f"cfb:{team}").xpath("string(.//p[@class='my-team-stake'])")
                     for team in ("georgia", "texas", "texas-a-m", "idle-state")}
        alive = "Still in it College Football Playoff · Playoff bracket"
        self.assertEqual(shown, {"georgia": alive, "texas": "", "texas-a-m": alive, "idle-state": ""})


class PageTests(MyTeamsCase):
    def test_front_page_is_one_public_document_for_everyone(self):
        headers, page = self.page("/")
        self.assertEqual(headers["Cache-Control"], PUBLIC)
        section, = page.xpath("//section[@id='my-teams-home']")
        self.assertIn("hidden", section.attrib)
        self.assertFalse(len(section) or section.text)
        self.assertEqual(page.xpath("//div[@class='front-bar']/a/@href"), ["/my-teams"])
        self.assertEqual(len(page.xpath("//head/script[contains(@src, '/my-teams.js')][@defer]")), 1)
        plain = _wsgi_call(self.app, "/")[2]
        for visitor in ({"Cookie": "sr-my-teams=cfb:georgia"}, {"User-Agent": "Mobile"}):
            self.assertEqual(_wsgi_call(self.app, "/", headers=visitor)[2], plain)
        self.assertEqual(_wsgi_call(self.app, "/?teams=cfb:georgia")[2], plain)
        self.assertNotIn("Vary", {k for k, v in headers.items() if v != "Accept-Encoding"})

    def test_personal_addresses_are_never_shared_or_indexed(self):
        for path in ("/my-teams/panel", "/my-teams/panel?teams=cfb:georgia", "/my-teams?teams=cfb:georgia",
                     "/my-teams?teams=", "/my-teams?cbb=marquette"):
            with self.subTest(path=path):
                code, headers, _ = _wsgi_call(self.app, path)
                self.assertEqual(code, 200)
                self.assertEqual(headers["Cache-Control"], PRIVATE)
                self.assertEqual(headers["X-Robots-Tag"], "noindex")
                self.assertEqual(headers["Content-Type"], "text/html; charset=utf-8")
                self.assertNotIn("ETag", headers)
        headers, page = self.page("/my-teams")
        self.assertEqual(headers["Cache-Control"], PUBLIC)
        self.assertNotIn("X-Robots-Tag", headers)
        self.assertEqual(page.xpath("//link[@rel='canonical']/@href"), ["https://sportsrank.top/my-teams"])
        self.assertEqual(page.xpath("//nav[@id='site-nav-panel']//a[@aria-current='page']/@href"), ["/my-teams"])
        _, personal = self.page("/my-teams?teams=cfb:georgia")
        self.assertEqual(personal.xpath("//meta[@name='robots']/@content"), ["noindex"])
        self.assertFalse(personal.xpath("//link[@rel='canonical']"))
        for path in ("/my-teams.json", "/api/my-teams"):
            self.assertEqual(_wsgi_call(self.app, path)[0], 404)

    def test_choosing_and_removing_schools_works_through_plain_forms(self):
        def submit(form, **choices):
            fields = {i.get("name"): i.get("value") for i in form.xpath(".//input[@name]")}
            fields |= {s.get("name"): "" for s in form.xpath(".//select")} | choices
            self.assertEqual((form.get("method"), form.get("action")), ("get", "/my-teams"))
            return self.page("/my-teams?" + "&".join(f"{k}={v}" for k, v in fields.items()))[1]

        def shown(page):
            return page.xpath("//li[@class='my-team']/@data-team")

        _, page = self.page("/my-teams")
        self.assertEqual(shown(page), [])
        self.assertNotIn("hidden", page.get_element_by_id("my-teams-empty").attrib)
        picker, = page.xpath("//form[@class='my-teams-picker']")
        self.assertIn(("texas-a-m", "Texas A&M"), [(o.get("value"), o.text) for o in picker.xpath(".//select[@name='cfb']/option")])
        page = submit(picker, cfb="georgia", cbb="marquette")
        self.assertEqual(shown(page), ["cfb:georgia", "cbb:marquette"])
        self.assertIn("hidden", page.get_element_by_id("my-teams-empty").attrib)
        page = submit(page.xpath("//form[@class='my-teams-picker']")[0], cfb="texas-a-m")
        self.assertEqual(shown(page), ["cfb:georgia", "cbb:marquette", "cfb:texas-a-m"])
        while shown(page):
            before = shown(page)
            page = submit(page.xpath("//form[@class='my-team-remove-form']")[0])
            self.assertEqual(shown(page), before[1:])
        self.assertIn("aren’t following any schools", _text(page.get_element_by_id("my-teams-empty")))
        _, page = self.page("/my-teams?teams=cfb:%3Cscript%3E")
        self.assertIn("None of those schools matched", _text(page.get_element_by_id("my-teams-empty")))

    def test_team_pages_offer_a_follow_button_that_waits_for_the_script(self):
        for path, team, name in (
            ("/cfb/teams/georgia", "cfb:georgia", "Georgia"), ("/cfb/teams/georgia/2026", "cfb:georgia", "Georgia"),
            ("/cbb/teams/marquette", "cbb:marquette", "Marquette"), ("/cbb/teams/marquette/2027", "cbb:marquette", "Marquette"),
            ("/cfb/teams/texas-a-m", "cfb:texas-a-m", "Texas A&M"),
        ):
            with self.subTest(path=path):
                _, page = self.page(path)
                button, = page.xpath("//div[@class='team-heading']/h1/following-sibling::button")
                self.assertEqual((button.get("data-follow-team"), button.get("data-follow-name")), (team, name))
                self.assertIn("hidden", button.attrib)
                self.assertEqual(len(page.xpath("//head/script[contains(@src, '/my-teams.js')]")), 1)
        self.assertIn('data-follow-name="&quot;A&quot; &lt;b&gt;"', my_teams.follow_team_button("cfb", "a", '"A" <b>'))


class Chromium:
    """A page in headless Chromium, driven over the DevTools pipe with the standard library alone."""

    def __init__(self, profile: Path):
        to_child, self._send = os.pipe()
        self._receive, from_child = os.pipe()
        # The browser reads commands on descriptor 3 and answers on 4. Pick parking descriptors
        # strictly above both pipe descriptors so neither is overwritten when a runner holds many fds.
        hi_in = max(to_child, from_child, 4) + 1
        hi_out = hi_in + 1
        self.process = subprocess.Popen(
            ["bash", "-c", f'exec {hi_in}<&{to_child} {hi_out}>&{from_child}; exec 3<&{hi_in} 4>&{hi_out} {hi_in}<&- {hi_out}>&-; exec "$0" "$@"',
             BROWSER, "--headless", "--no-sandbox", "--no-first-run", "--disable-background-networking",
             "--disable-component-update", "--no-proxy-server", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
             "--remote-debugging-pipe", f"--user-data-dir={profile}", "about:blank"],
            pass_fds=(to_child, from_child), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        os.close(to_child)
        os.close(from_child)
        self._ids, self._answers = itertools.count(1), {}
        self.errors, self.requests = [], []
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()
        self.session = None

    def close(self):
        self.process.terminate()
        self.process.wait(timeout=20)
        self._reader.join(timeout=20)
        os.close(self._send)
        os.close(self._receive)

    def _read(self):
        pending = b""
        while chunk := os.read(self._receive, 1 << 16):
            *messages, pending = (pending + chunk).split(b"\0")
            for message in map(json.loads, messages):
                if "id" in message:
                    self._answers[message["id"]].put(message)
                elif message.get("sessionId") == self.session:
                    self._event(message["method"], message["params"])

    def _event(self, method, params):
        if method == "Runtime.exceptionThrown":
            self.errors.append(params["exceptionDetails"].get("exception", {}).get("description", "exception"))
        elif method == "Runtime.consoleAPICalled" and params["type"] in ("error", "warning"):
            self.errors.append(str(params["args"]))
        elif method == "Log.entryAdded" and params["entry"]["level"] == "error":
            self.errors.append(params["entry"]["text"] + " " + params["entry"].get("url", ""))
        elif method == "Network.requestWillBeSent":
            self.requests.append(params["request"]["url"])

    def call(self, method, session=True, **params):
        message = {"id": next(self._ids), "method": method, "params": params}
        if session:
            message["sessionId"] = self.session
        answer = self._answers[message["id"]] = queue.Queue()
        os.write(self._send, json.dumps(message).encode() + b"\0")
        result = answer.get(timeout=30)
        if "error" in result:
            raise AssertionError(f"{method}: {result['error']}")
        return result["result"]

    def new_page(self, size, *, before_load=""):
        """Open a page with empty storage, as a first-time visitor would."""
        context = self.call("Target.createBrowserContext", session=False)["browserContextId"]
        self.session = None
        self.context = context
        self.open_tab(size, before_load=before_load)

    def open_tab(self, size, *, before_load=""):
        target = self.call("Target.createTarget", session=False, url="about:blank", browserContextId=self.context)["targetId"]
        self.session = self.call("Target.attachToTarget", session=False, targetId=target, flatten=True)["sessionId"]
        self.errors, self.requests = [], []
        for domain in ("Page", "Runtime", "Log", "Network"):
            self.call(f"{domain}.enable")
        self.call("Emulation.setDeviceMetricsOverride", width=size[0], height=size[1], deviceScaleFactor=1,
                  mobile=size[0] < 768)
        if before_load:
            self.call("Page.addScriptToEvaluateOnNewDocument", source=before_load)

    def js(self, expression):
        result = self.call("Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=True)
        if "exceptionDetails" in result:
            raise AssertionError(f"{expression}: {result['exceptionDetails']}")
        return result["result"].get("value")

    def wait(self, expression):
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            try:
                if value := self.js(f"document.readyState === 'complete' && ({expression})"):
                    return value
            except AssertionError:
                pass  # The page is between documents.
            time.sleep(.03)
        raise AssertionError(f"Timed out: {expression}\n{self.errors}\n{self.js('document.body.innerText')[:1500]}")

    def goto(self, url):
        self.js("window.leaving = true")
        self.call("Page.navigate", url=url)
        self.wait("!window.leaving")

    def click(self, selector):
        """Press the mouse where a visitor would, so a covered or hidden control fails."""
        x, y, hit = self.js(f"""(() => {{
          const element = document.querySelector({json.dumps(selector)});
          element.scrollIntoView({{block: "center"}});
          const box = element.getBoundingClientRect(), x = box.x + box.width / 2, y = box.y + box.height / 2;
          return [x, y, element.contains(document.elementFromPoint(x, y))];
        }})()""")
        if not hit:
            raise AssertionError(f"{selector} cannot be clicked")
        for kind in ("mousePressed", "mouseReleased"):
            self.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)

    def screenshot(self, path: Path, selector=None):
        clip = {}
        if selector:
            box = self.js(f"""(() => {{ const b = document.querySelector({json.dumps(selector)}).getBoundingClientRect();
                return [b.x + scrollX, b.y + scrollY, b.width, b.height]; }})()""")
            clip = {"clip": dict(zip(("x", "y", "width", "height"), box), scale=1), "captureBeyondViewport": True}
        path.write_bytes(base64.b64decode(self.call("Page.captureScreenshot", format="png", **clip)["data"]))


BLOCKED = """Object.defineProperty(window, "localStorage",
  {get() { throw new DOMException("Access is denied for this document.", "SecurityError"); }});"""
FULL_DISK = """Storage.prototype.setItem = () => { throw new DOMException("Full", "QuotaExceededError"); };"""


@unittest.skipUnless(BROWSER, "Chromium is required to follow schools in a real browser")
class BrowserTests(MyTeamsCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.server = make_server("127.0.0.1", 0, cls.app, server_class=_ThreadingWSGIServer, handler_class=_QuietHandler)
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)
        quiet = mock.patch.object(_QuietHandler, "log_message", lambda *args: None)
        quiet.start()
        cls.addClassCleanup(quiet.stop)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.origin = f"http://127.0.0.1:{cls.server.server_port}"
        cls.browser = Chromium(cls.root / "browser")
        cls.addClassCleanup(cls.browser.close)

    def goto(self, path):
        self.browser.goto(self.origin + path)

    def stored(self):
        return json.loads(self.browser.js(f"localStorage.getItem('{KEY}')") or "null")

    def store(self, value):
        self.browser.js(f"localStorage.setItem('{KEY}', {json.dumps(value)})")

    def panel_requests(self):
        return [url for url in self.browser.requests if "/my-teams/panel" in url]

    def assert_no_overflow(self):
        self.assertEqual(self.browser.js("document.documentElement.scrollWidth - document.documentElement.clientWidth"), 0)
        # Nothing inside the cards may be cut off either.
        self.assertEqual(self.browser.js("""[...document.querySelectorAll(
          ".my-team, .my-team *, .team-heading, .my-teams-picker, .my-teams-picker *")]
          .filter(e => e.getBoundingClientRect().right > innerWidth + .5).map(e => e.outerHTML)"""), [])

    CARDS = "[...document.querySelectorAll('#my-teams-home .my-team')].map(card => card.dataset.team).join()"
    HOME_EMPTY = "document.getElementById('my-teams-home').hidden && !document.getElementById('my-teams-home').children.length"

    def test_follow_return_reload_and_unfollow_on_desktop_and_phone(self):
        for size in (DESKTOP, PHONE):
            with self.subTest(size=size):
                self.browser.new_page(size)
                for path, team, label in (("/cfb/teams/georgia/2026", "cfb:georgia", "Georgia football"),
                                          ("/cbb/teams/marquette", "cbb:marquette", "Marquette basketball")):
                    self.goto(path)
                    button = f"document.querySelector('[data-follow-team=\"{team}\"]')"
                    self.assertEqual(self.browser.js(f"[{button}.hidden, {button}.textContent, {button}.ariaPressed, {button}.ariaLabel]"),
                                     [False, "Follow", "false", f"Follow {label}"])
                    self.browser.click(".follow-team-btn")
                    self.assertEqual(self.browser.js(f"[{button}.textContent, {button}.ariaPressed, {button}.ariaLabel]"),
                                     ["Following", "true", f"Following {label}"])
                    self.assertEqual(self.browser.js("document.querySelector('.follow-team-note').textContent"), "Added to My Teams.")
                    self.assert_no_overflow()
                self.assertEqual(self.stored(), {"v": 1, "teams": ["cfb:georgia", "cbb:marquette"]})

                self.goto("/")
                self.assertEqual(self.browser.wait(self.CARDS), "cfb:georgia,cbb:marquette")
                self.assertTrue(self.browser.js("document.getElementById('my-teams-home').checkVisibility()"))
                football, hoops = self.browser.js(
                    "[...document.querySelectorAll('.my-team')].map(card => card.innerText.replace(/\\s+/g, ' '))")
                for words in ("Georgia", "CORS rank #1", "Record 9–1", "Next game Nov 21", "at #2 Texas"):
                    self.assertIn(words, football)
                for words in ("Marquette", "CORS rank #3", "Record 8–3", "Next game Dec 22", "vs #1 Duke"):
                    self.assertIn(words, hoops)
                self.assert_no_overflow()

                self.goto("/")
                self.assertEqual(self.browser.wait(self.CARDS), "cfb:georgia,cbb:marquette")

                sent = len(self.panel_requests())
                self.browser.click('[data-unfollow="cfb:georgia"]')
                self.assertEqual(self.browser.js(self.CARDS), "cbb:marquette")
                self.assertEqual(self.browser.js("document.activeElement.dataset.unfollow"), "cbb:marquette")
                self.assertEqual(self.stored()["teams"], ["cbb:marquette"])
                self.goto("/")
                self.assertEqual(self.browser.wait(self.CARDS), "cbb:marquette")
                self.browser.click('[data-unfollow="cbb:marquette"]')
                self.assertTrue(self.browser.js(self.HOME_EMPTY))
                self.assertEqual(self.browser.js("document.getElementById('my-teams-home').getBoundingClientRect().height"), 0)
                self.assertIsNone(self.stored())
                self.goto("/")
                self.assertTrue(self.browser.js(self.HOME_EMPTY))
                self.assertEqual(len(self.panel_requests()), sent + 1)
                self.assertEqual(self.browser.errors, [])

    def test_visitors_without_teams_or_storage_keep_the_public_front_page(self):
        for name, script in (("empty", ""), ("blocked", BLOCKED), ("missing", 'Object.defineProperty(window, "localStorage", {value: null});'),
                             ("full", FULL_DISK)):
            with self.subTest(storage=name):
                self.browser.new_page(PHONE, before_load=script)
                self.goto("/")
                self.assertTrue(self.browser.js(self.HOME_EMPTY))
                self.assertEqual(self.browser.js("document.querySelectorAll('.front-rankings').length"), 2)
                self.assertEqual(self.panel_requests(), [])
                self.goto("/cfb/teams/georgia/2026")
                self.assertEqual(self.browser.js("document.querySelector('.follow-team-btn').checkVisibility()"), name == "empty")
                self.goto("/my-teams")
                self.assertEqual(self.browser.js("document.querySelector('[data-storage-unavailable]').checkVisibility()"), name != "empty")
                self.assertTrue(self.browser.js("document.getElementById('my-teams-empty').checkVisibility()"))
                self.assertEqual(self.panel_requests(), [])
                self.assertEqual(self.browser.errors, [])

    def test_blocked_storage_still_builds_a_list_in_the_address(self):
        self.browser.new_page(PHONE, before_load=BLOCKED)
        self.goto("/my-teams")
        self.browser.js("document.querySelector('.my-teams-picker [name=cfb]').value = 'georgia'; window.leaving = true")
        self.browser.click(".my-teams-picker button")
        self.browser.wait("!window.leaving && !!document.querySelector('.my-team')")
        self.assertTrue(self.browser.js("document.getElementById('my-teams-save').hidden"))
        self.browser.js("window.leaving = true")
        self.browser.click(".my-team-remove")
        self.browser.wait("!window.leaving && !document.querySelector('.my-team')")
        self.assertEqual(self.browser.errors, [])

    def test_old_and_damaged_saved_lists(self):
        both = ["cfb:georgia", "cbb:marquette"]
        many = [f"cfb:filler-{i:02d}" for i in range(5, 25)]
        for raw, teams in (
            ("{not json", None), ('"text"', None), ("null", None), ("42", None), ('{"v":1}', None), ("[null, 3, {}, []]", None),
            ("", None), ('["cfb:<img src=x onerror=alert(1)>"]', None),
            (json.dumps(both), both),
            (json.dumps([{"sport": "cfb", "slug": "georgia"}, {"sport": "cbb", "slug": "marquette"}]), both),
            (json.dumps({"v": 1, "teams": [" CFB:Georgia ", "cfb:georgia", "nfl:bears", "CBB: marquette"]}), both),
            (json.dumps(["cfb:uga", "cbb:157", "cfb:georgia"]), both),
            (json.dumps(many), many[:12]),
        ):
            with self.subTest(raw=raw):
                self.browser.new_page(DESKTOP)
                self.goto("/changelog")
                self.store(raw)
                self.goto("/")
                if teams is None:
                    self.assertTrue(self.browser.js(self.HOME_EMPTY))
                    self.assertEqual(self.panel_requests(), [])
                    self.assertIsNone(self.stored())
                else:
                    self.assertEqual(self.browser.wait(self.CARDS), ",".join(teams))
                    self.assertEqual(self.stored(), {"v": 1, "teams": teams})
                self.assertEqual(self.browser.errors, [])

    def test_unknown_schools_and_a_failed_answer_leave_the_front_page_alone(self):
        self.browser.new_page(DESKTOP)
        self.goto("/changelog")
        self.store('["cfb:nobody"]')
        self.goto("/")
        self.browser.wait("performance.getEntriesByType('resource').some(r => r.name.includes('/my-teams/panel'))")
        self.assertTrue(self.browser.js(self.HOME_EMPTY))
        # Nothing matched, so the list stays as it was in case the school returns.
        self.assertEqual(self.stored()["teams"], ["cfb:nobody"])
        self.store('["cfb:georgia"]')
        self.browser.call("Page.addScriptToEvaluateOnNewDocument",
                          source="window.fetch = async () => { window.asked = true; throw new TypeError('offline'); };")
        self.goto("/")
        self.browser.wait("window.asked")
        self.assertTrue(self.browser.js(self.HOME_EMPTY))
        self.assertEqual(self.stored()["teams"], ["cfb:georgia"])
        self.goto("/my-teams")
        self.browser.wait("document.getElementById('my-teams-status').textContent.includes('didn’t load')")
        self.assertEqual(self.browser.errors, [])

    def test_my_teams_page_follows_and_removes_without_reloading(self):
        for size in (DESKTOP, PHONE):
            with self.subTest(size=size):
                self.browser.new_page(size)
                self.goto("/my-teams")
                self.assert_no_overflow()
                self.browser.js("""window.stay = true;
                  document.querySelector(".my-teams-picker [name=cfb]").value = "texas-a-m";
                  document.querySelector(".my-teams-picker [name=cbb]").value = "duke";""")
                self.browser.click(".my-teams-picker button")
                cards = "[...document.querySelectorAll('#my-teams-list .my-team')].map(card => card.dataset.team).join()"
                self.assertEqual(self.browser.wait(cards), "cfb:texas-a-m,cbb:duke")
                self.assertEqual(self.browser.js("document.getElementById('my-teams-status').textContent"),
                                 "Following Texas A&M football and Duke basketball.")
                self.assertFalse(self.browser.js("document.getElementById('my-teams-empty').checkVisibility()"))
                self.assert_no_overflow()
                self.browser.click('[data-unfollow="cbb:duke"]')
                self.browser.click('[data-unfollow="cfb:texas-a-m"]')
                self.assertTrue(self.browser.js("document.getElementById('my-teams-empty').checkVisibility() && window.stay"))
                self.assertEqual(self.browser.js("document.activeElement.id"), "my-teams-heading")
                self.assertIsNone(self.stored())
                self.assertEqual(self.browser.errors, [])

    def test_a_shared_address_changes_the_saved_list_only_when_asked(self):
        self.browser.new_page(DESKTOP)
        self.goto("/changelog")
        self.store('["cfb:texas"]')
        self.goto("/my-teams?teams=cfb:georgia,cbb:duke")
        self.assertEqual(self.browser.js("document.querySelectorAll('.my-team').length"), 2)
        self.assertEqual(self.stored()["teams"], ["cfb:texas"])
        self.browser.js("window.leaving = true")
        self.browser.click("#my-teams-save button")
        self.browser.wait("!window.leaving && document.querySelectorAll('.my-team').length === 3")
        self.assertEqual(self.browser.js("location.search"), "")
        self.assertEqual(self.stored()["teams"], ["cfb:texas", "cfb:georgia", "cbb:duke"])
        # Unfollowing from an address removes the school from both lists.
        self.goto("/my-teams?teams=cfb:georgia,cbb:duke")
        self.assertTrue(self.browser.js("document.getElementById('my-teams-save').hidden"))
        self.browser.js("window.leaving = true")
        self.browser.click('[data-unfollow="cfb:georgia"]')
        self.browser.wait("!window.leaving && document.querySelectorAll('.my-team').length === 1")
        self.assertEqual(self.stored()["teams"], ["cfb:texas", "cbb:duke"])
        self.assertEqual(self.browser.errors, [])

    def test_the_limit_and_other_tabs(self):
        self.browser.new_page(DESKTOP)
        self.goto("/changelog")
        full = [f"cfb:filler-{i:02d}" for i in range(5, 17)]
        self.store(json.dumps(full))
        self.goto("/cfb/teams/georgia")
        self.browser.click(".follow-team-btn")
        self.assertIn("up to 12 schools", self.browser.js("document.querySelector('.follow-team-note').textContent"))
        self.assertEqual(self.browser.js("document.querySelector('.follow-team-btn').ariaPressed"), "false")
        self.assertEqual(self.stored()["teams"], full)
        first = self.browser.session
        self.browser.open_tab(DESKTOP)
        self.goto("/changelog")
        self.store('["cfb:georgia"]')
        second, self.browser.session = self.browser.session, first
        self.browser.wait("document.querySelector('.follow-team-btn').ariaPressed === 'true'")
        self.goto("/")
        self.assertEqual(self.browser.wait(self.CARDS), "cfb:georgia")
        self.browser.session = second
        self.browser.js("localStorage.clear()")
        self.browser.session = first
        self.browser.wait(self.HOME_EMPTY)

    def test_response_headers_a_browser_receives(self):
        self.browser.new_page(DESKTOP)
        self.goto("/")
        self.assertEqual(self.browser.js("""Promise.all(["/", "/my-teams/panel?teams=cfb:georgia", "/my-teams"].map(
          async path => (await fetch(path)).headers.get("cache-control")))"""), [PUBLIC, PRIVATE, PUBLIC])


class AssetTests(unittest.TestCase):
    def test_both_stylesheets_match_and_hidden_controls_stay_hidden(self):
        css = (ASSETS / "cfb/assets/record-book.css").read_bytes()
        self.assertEqual(css, (ROOT / "cfb/assets/record-book.css").read_bytes())
        self.assertIn(b".follow-team-btn[hidden] { display: none; }", css)

    def test_script_and_server_agree_on_the_limit(self):
        script = (ASSETS / "cfb/assets/my-teams.js").read_text(encoding="utf-8")
        self.assertEqual(int(re.search(r"const LIMIT = (\d+)", script)[1]), my_teams.MAX_FOLLOWED_TEAMS)


if __name__ == "__main__":
    unittest.main()
