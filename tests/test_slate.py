"""Single-slate scenarios, release parity and the progressively enhanced ballot."""

from __future__ import annotations

from contextlib import closing
import json
import mimetypes
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from urllib.parse import parse_qsl, urlsplit
from wsgiref.simple_server import make_server, WSGIRequestHandler

from lxml import html

from tests.front_fixtures import make_db, seed_checkpoint, seed_game, seed_sport
from tests.test_my_teams import BROWSER, Chromium, DESKTOP, PHONE
from web.bubble_scenarios import game_outcomes, upcoming_games
from web.render_brackets import calculate_correlated, load_bracket
from web.render_slate import render_slate
from web.slate_engine import assumed_margin, load_slate, project_slate

SERVING_DB = os.getenv("SPORTSRANK_TEST_SERVING_DB")
ASSETS = Path(__file__).resolve().parents[1] / "website/cfb/assets"


def _fixture(con, sport):
    stamp = "2026-11-10T12:00:00+00:00"
    sid, season = seed_sport(con, sport, 2026 if sport == "cfb" else 2027, stamp)
    n = 14 if sport == "cfb" else 90
    teams = [(f"Team {i}", i, str(20 - i * .5), "6–2") for i in range(1, n+1)]
    cp, ids = seed_checkpoint(con, sid, season, "W10", "Week 10", 10, teams, cutoff_utc=stamp)
    for name, i, rating, record in teams:
        conf = f"League {(i-1) // 2}"
        pid = ids[name]
        con.execute("UPDATE rankings SET conference=? WHERE checkpoint_id=? AND program_id=?", (conf, cp, pid))
        con.execute("INSERT INTO season_members VALUES(?,?,?,?,?,?,0)", (season, pid, i, rating, record, conf))
        con.execute("INSERT INTO conference_sim_baselines VALUES(?,?,1,2,4,6,8,3,5,7,9,0,0,0,1,1,1,10000)",
                    (season, pid))

    def game(h, a, status="scheduled", day="2026-11-14", **kw):
        home, away = f"Team {h}", f"Team {a}"
        return seed_game(con, season, 11, home, away, status=status, home_program_id=ids[home],
                         away_program_id=ids[away], game_date=day, start_utc=day+"T19:00:00+00:00", **kw)

    return (game(1, 2, conference_game=1, bev=90), game(4, 9, neutral_site=1, bev=80),
            game(5, 6, "final", "2026-11-14", home_score=10, away_score=30),
            game(7, 8, "cancelled"), game(10, 11, home_score=7), game(6, 5), game(12, 13, day="2026-11-02"))


def _open_release(*, check_same_thread=True):
    con = sqlite3.connect(Path(SERVING_DB).resolve().as_uri() + "?mode=ro&immutable=1", uri=True,
                          check_same_thread=check_same_thread)
    con.row_factory = sqlite3.Row
    return con


class SlateTests(unittest.TestCase):
    def setUp(self):
        self.con = make_db()
        self.addCleanup(self.con.close)
        self.ids = {s: _fixture(self.con, s) for s in ("cfb", "cbb")}
        self.writes = self.con.total_changes
        self.con.execute("PRAGMA query_only=ON")

    def tearDown(self):
        self.assertEqual(self.con.total_changes, self.writes)

    def test_favorite_upset_and_margin_are_real_observations(self):
        for sport, (first, *_) in self.ids.items():
            def result(side, mode):
                slate = load_slate(self.con, sport, {f"pick_{first}": side, "margin": mode})
                return slate.picks[first], project_slate(self.con, slate).after["team-1"]

            favorite, win = result("home", "expected")
            upset, loss = result("away", "expected")
            close, narrow = result("home", "close")
            solid, big = result("home", "solid")
            self.assertGreater(favorite.margin, upset.margin)
            self.assertEqual((close.margin, solid.margin), (3, 17) if sport == "cfb" else (2, 14))
            self.assertLess(loss.rating, favorite.game.home.rating)
            self.assertGreater(win.rating, favorite.game.home.rating)
            self.assertLess(narrow.rating, big.rating)
            self.assertEqual((loss.record, win.record), ("6–3", "7–2"))
            self.assertEqual((loss.wins, win.wins, win.games), (2, 3, 5))
            self.assertEqual(assumed_margin(sport, 0, "expected"), 11.5 if sport == "cfb" else 8.5)

    def test_football_update_matches_one_student_t_kalman_observation(self):
        first = self.ids["cfb"][0]
        slate = load_slate(self.con, "cfb", {f"pick_{first}": "away", "margin": "solid"})
        g = slate.games[0]
        variance = 29 + 1.3**2
        residual = -17 - (g.home.rating - g.away.rating + g.venue)
        weight = 15 / (14 + residual**2 / (2 * variance + 225))
        change = residual * variance / (2 * variance + 225 / weight)
        after = project_slate(self.con, slate).after
        self.assertAlmostEqual(after[g.home.slug].rating, g.home.rating + change)
        self.assertAlmostEqual(after[g.away.slug].rating, g.away.rating - change)

    def test_batch_order_and_nonleague_records_and_projected_field(self):
        for sport, (first, second, *_) in self.ids.items():
            query = {f"pick_{first}": "away", f"pick_{second}": "home", "margin": "solid"}
            slate = load_slate(self.con, sport, query)
            effects = project_slate(self.con, slate)
            self.assertEqual(effects, project_slate(self.con, load_slate(self.con, sport, dict(reversed(query.items())))))
            self.assertEqual(len(slate.picks), 2)
            self.assertEqual(effects.after["team-4"].record, "7–2")
            self.assertEqual(effects.after["team-4"].games, 4)
            self.assertLess(effects.after["team-2"].rank, 2)
            if sport == "cfb":
                self.assertEqual(effects.seeds["team-2"][1], 1)
            else:
                self.assertGreater(effects.bubble.wab["team-2"][1], effects.bubble.wab["team-2"][0])

    def test_malformed_conflicting_final_and_cancelled_picks_cannot_change_baseline(self):
        for sport, (first, second, final, cancelled, partial, duplicate, old) in self.ids.items():
            base = load_slate(self.con, sport, {})
            self.assertEqual([g.game_id for g in base.games], [first, second])
            self.assertEqual(base.season.finals[0]["game_id"], final)
            bad = {f"pick_{i}": "home" for i in (final, cancelled, partial, duplicate, old, 1000000)}
            bad.update({f"pick_{first}": "home", "pick_"+base.games[0].key: "away", f"pick_{second}": "bogus",
                        "margin": '"><script>alert(42)</script>', "date": "bad", "page": "9"*5000, "conf": "<svg>"})
            self.assertEqual(load_slate(self.con, sport, bad), base)
            self.assertEqual(render_slate(self.con, sport, bad), render_slate(self.con, sport, {}))
            self.assertEqual(load_slate(self.con, sport, {f"pick_{first}": ["home", "away"]}), base)
            self.assertEqual(load_slate(self.con, sport, {f"pick_{first}": "open"}), base)
            self.assertEqual(project_slate(self.con, base).after, base.season.teams)

    def test_get_form_share_link_canonical_and_reset(self):
        for sport, (first, *_) in self.ids.items():
            path = f"/{sport}/slate"
            base = render_slate(self.con, sport, {})
            doc = html.fromstring(render_slate(self.con, sport, {f"pick_{first}": "away", "margin": "close"}))
            form = doc.get_element_by_id("slate-form")
            self.assertEqual((form.get("method"), form.get("action")), ("get", path))
            self.assertEqual(doc.xpath('//link[@rel="canonical"]/@href'), ["https://sportsrank.top"+path])
            self.assertEqual(doc.get_element_by_id("slate-reset").get("href"), path)
            self.assertIn("Team 2 by " + ("3.0" if sport == "cfb" else "2.0"), form.text_content())
            self.assertIn("Confirmed results", doc.text_content())
            self.assertIn("Δ CORS", doc.text_content())
            spec = json.loads(doc.get_element_by_id("slate-card").get("data-card-spec"))
            share = dict(parse_qsl(urlsplit(spec["url"]).query))
            self.assertIn("away", share.values())
            self.assertEqual(render_slate(self.con, sport, share),
                             render_slate(self.con, sport, {f"pick_{first}": "away", "margin": "close"}))
            self.assertEqual(base, render_slate(self.con, sport, {}))

    def test_no_sport_or_finished_season(self):
        self.assertIsNone(render_slate(self.con, "baseball", {}))
        self.con.execute("PRAGMA query_only=OFF")
        self.con.execute("UPDATE seasons SET is_final=1")
        self.writes = self.con.total_changes
        for sport in self.ids:
            page = render_slate(self.con, sport, {})
            self.assertIn("No upcoming games", page)
            self.assertNotIn('type="radio"', page)


@unittest.skipUnless(SERVING_DB, "Set SPORTSRANK_TEST_SERVING_DB for release parity")
class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.con = _open_release()
        self.addCleanup(self.con.close)

    def tearDown(self):
        self.assertEqual(self.con.total_changes, 0)

    def test_playoff_paths_upset_title_odds_and_decided_conferences(self):
        base = load_slate(self.con, "cfb", {})
        games = [g for g in base.games if g.stage == 1]
        if not games:
            self.skipTest("The serving release has no open CFP quarterfinal")
        field = load_bracket(self.con, "cfb", base.season.year)
        if base.season.year == 2026:
            self.assertTrue(field.semifinals_verified)
            self.assertEqual([m.label.split(" · ")[0] for m in field.matches if m.stage == 2], ["Sugar Bowl", "Orange Bowl"])
        g = games[0]
        side = "away" if g.line > 0 else "home"
        winner = getattr(g, side)
        loser = g.home if side == "away" else g.away
        before = project_slate(self.con, base)
        slate = load_slate(self.con, "cfb", {f"pick_{g.game_id}": side})
        effects = project_slate(self.con, slate)
        self.assertGreater(effects.after[winner.slug].rating, winner.rating)
        self.assertEqual(effects.after[winner.slug].title, winner.title)
        self.assertEqual(effects.after[loser.slug].games, loser.games)
        self.assertEqual(effects.advancement[loser.slug][1][-1], 0.)
        initial, after = effects.advancement[winner.slug]
        self.assertEqual(initial, before.advancement[winner.slug][0])
        self.assertEqual(after[1], 1.)
        self.assertGreater(after[-1], initial[-1])
        i = next(i for i, t in enumerate(field.teams) if t.slug == winner.slug)
        match = next(m for node, m in enumerate(field.matches, len(field.teams)) if m.stage == 1 and i in field.entrants[node])
        expected = calculate_correlated(field, {"pick_"+match.key: winner.slug}, con=self.con, year=base.season.year)
        self.assertEqual(after, expected.odds[i])
        if bowl := next((g for g in base.games if g.stage is None), None):
            bowl_only = load_slate(self.con, "cfb", {f"pick_{bowl.game_id}": "home"})
            self.assertEqual(project_slate(self.con, bowl_only).advancement, before.advancement)
            self.assertFalse(load_slate(self.con, "cfb", {"focus": "cfp", f"pick_{bowl.game_id}": "home"}).picks)
        self.assertEqual(project_slate(self.con, load_slate(self.con, "cfb", {})), before)

    def test_daily_basketball_filters_bubble_parity_and_conference_odds(self):
        base = load_slate(self.con, "cbb", {})
        selection = base.season.selection
        if not selection or not base.games:
            self.skipTest("The serving release has no projected at-large field with upcoming games")
        windows = base.season.windows
        day = next((d for d, games in windows.items() if len(games) > 25 and
                    any(g.league for g in load_slate(self.con, "cbb", {"date": d}).games)), None)
        if not day:
            self.skipTest("No remaining large basketball slate with a league game")
        full = load_slate(self.con, "cbb", {"date": day})
        self.assertEqual(len(full.games), 25)
        self.assertEqual(full.games[0].bev, max(g.bev or 0 for g in windows[day]))
        tail = load_slate(self.con, "cbb", {"date": day, "page": "2"})
        self.assertFalse(set(full.games).intersection(tail.games))
        game = next(g for g in full.games if g.league)
        query = {"date": day, f"pick_{game.game_id}": "away"}
        result = project_slate(self.con, load_slate(self.con, "cbb", query))
        self.assertEqual(result.after[game.away.slug].wins, game.away.wins+1)
        self.assertTrue(any(t.title != result.after[s].title for s, t in base.season.teams.items()
                            if t.conference == game.home.conference))
        season_id, = self.con.execute("SELECT season_id FROM seasons WHERE sport_id=? AND year=?",
                                      (base.season.sport_id, base.season.year)).fetchone()
        schedule = upcoming_games(self.con, season_id, selection.sheets.cutoff)
        source = next(r for r in schedule[day] if r["home"] == game.home.slug and r["away"] == game.away.slug)
        self.assertEqual(result.bubble.after, game_outcomes(selection, source)[0].positions)
        self.assertGreater(result.bubble.wab[game.away.slug][1], result.bubble.wab[game.away.slug][0])
        bubble = load_slate(self.con, "cbb", {"date": day, "focus": "bubble"})
        teams = {r["slug"] for r in selection.at_large[-4:]+selection.out[:8]}
        self.assertEqual(set(bubble.games), {g for g in windows[day] if {g.home.slug, g.away.slug} & teams})
        self.assertEqual(project_slate(self.con, base).after, base.season.teams)

    def test_bubble_upset_moves_an_idle_team_across_the_cut(self):
        base = load_slate(self.con, "cbb", {})
        if not base.season.selection:
            self.skipTest("No projected basketball field in this release")
        for day in base.season.windows:
            query = {"date": day, "focus": "bubble"}
            slate = load_slate(self.con, "cbb", query)
            for g in slate.games:
                if g.league:
                    continue
                picks = query | {f"pick_{g.game_id}": "away" if g.line > 0 else "home"}
                bubble = project_slate(self.con, load_slate(self.con, "cbb", picks)).bubble
                for slug, i in bubble.before.items():
                    if slug in (g.home.slug, g.away.slug) or (i < bubble.cut) == (bubble.after[slug] < bubble.cut):
                        continue
                    self.assertEqual(*bubble.wab[slug])
                    doc = html.fromstring(render_slate(self.con, "cbb", picks))
                    table, = doc.xpath('//table[@aria-label="Bubble Watch"]')
                    self.assertIn(base.season.teams[slug].name, table.text_content())
                    self.assertIn("Last in", table.text_content())
                    self.assertIn("1st out", table.text_content())
                    return
        self.skipTest("No remaining nonleague upset crosses the projected cut line")

    def test_final_id_is_ignored_and_published_ratings_are_untouched(self):
        for sport in ("cfb", "cbb"):
            base = load_slate(self.con, sport, {})
            final = base.season.finals[0]
            self.assertEqual(load_slate(self.con, sport, {f"pick_{final['game_id']}": "home"}), base)
            db = dict(self.con.execute(
                "SELECT r.program_id,r.rating_num FROM rankings r JOIN checkpoints c USING(checkpoint_id) "
                "JOIN seasons s USING(season_id) WHERE s.sport_id=? AND s.year=? AND c.code=s.latest_checkpoint",
                (base.season.sport_id, base.season.year)))
            self.assertEqual({t.pid: t.rating for t in project_slate(self.con, base).after.values()}, db)


class _Handler(WSGIRequestHandler):
    def log_message(self, *args):
        pass


def _serve(con):
    def app(env, start):
        path = env["PATH_INFO"]
        if path in ("/cfb/slate", "/cbb/slate"):
            body = render_slate(con, path[1:4], dict(parse_qsl(env["QUERY_STRING"]))).encode()
            content_type = "text/html; charset=utf-8"
        elif path == "/favicon.ico" and (asset := ASSETS / "favicon.ico").is_file():
            body = asset.read_bytes()
            content_type = "image/x-icon"
        elif path.startswith("/cfb/assets/") and (asset := ASSETS / Path(path).name).is_file():
            body = asset.read_bytes()
            content_type = mimetypes.guess_type(path)[0] or "application/octet-stream"
        else:
            start("404 Not Found", [])
            return [b""]
        start("200 OK", [("Content-Type", content_type), ("Cache-Control", "no-store")])
        return [body]
    return app


@unittest.skipUnless(BROWSER, "Chromium is required for rapid picks and browser navigation")
class BrowserTests(unittest.TestCase):
    def test_fast_taps_stale_responses_reset_history_and_layout(self):
        con = _open_release(check_same_thread=False) if SERVING_DB else None
        if con and any(len(load_slate(con, s, {}).games) < 2 for s in ("cfb", "cbb")):
            con.close()
            con = None
        if con is None:
            con = sqlite3.connect(":memory:", check_same_thread=False)
            con.row_factory = sqlite3.Row
            with closing(make_db()) as source:
                for sport in ("cfb", "cbb"):
                    _fixture(source, sport)
                source.commit()
                source.backup(con)
        self.addCleanup(con.close)
        server = make_server("127.0.0.1", 0, _serve(con), handler_class=_Handler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        b = Chromium(Path(root.name))
        self.addCleanup(b.close)
        for size in (DESKTOP, PHONE):
            for sport in ("cfb", "cbb"):
                with self.subTest(size=size, sport=sport):
                    b.new_page(size)
                    b.goto(f"http://127.0.0.1:{server.server_port}/{sport}/slate")
                    b.wait("document.querySelector('#slate-form button[type=submit]').hidden")
                    self.assertTrue(b.js("document.documentElement.scrollWidth <= innerWidth"))
                    b.js("""window.sent = 0; const original = window.fetch;
                      window.fetch = (...args) => { ++sent; return original(...args); };
                      const taps = document.querySelectorAll('.slate-game input[value=away]');
                      taps[0].click(); taps[1].focus(); taps[1].click()""")
                    b.wait("document.querySelector('#slate-form [role=status]').textContent === '2 picks'")
                    self.assertEqual(b.js("sent"), 1)
                    self.assertEqual(b.js("document.activeElement.value"), "away")
                    self.assertEqual(b.js("document.querySelectorAll('input[value=away]:checked').length"), 2)
                    self.assertEqual(b.js("document.querySelector('#slate-card').dataset.cardBound"), "1")
                    self.assertTrue(b.js("document.documentElement.scrollWidth <= innerWidth"))
                    b.js("""window.fetch = async (url) => {
                      const response = await original(url);
                      await new Promise(resolve => window.resume = resolve);
                      return response;
                    }; document.querySelector('input[value=home]').click()""")
                    b.wait("typeof resume === 'function'")
                    b.js("""window.fetch = original;
                      document.querySelectorAll('input[value=open]')[1].dispatchEvent(new PointerEvent('pointerdown',{bubbles:true}));
                      resume();""")
                    b.js("new Promise(resolve => setTimeout(resolve, 80))")
                    self.assertEqual(b.js("document.querySelector('#slate-form').getAttribute('aria-busy')"), "true")
                    b.js("""window.dispatchEvent(new PointerEvent('pointerup'));
                      document.querySelectorAll('input[value=open]')[1].click()""")
                    b.wait("document.querySelector('#slate-form [role=status]').textContent === '1 pick'")
                    self.assertTrue(b.js("document.querySelector('input[value=home]').checked"))
                    self.assertEqual(b.js("location.search.match(/pick_/g).length"), 1)
                    b.click("#slate-reset")
                    b.wait("location.search === '' && document.querySelector('#slate-form [role=status]').textContent === '0 picks'")
                    b.js("history.back()")
                    b.wait("document.querySelector('#slate-form [role=status]').textContent === '1 pick'")
                    b.js("history.forward()")
                    b.wait("document.querySelector('#slate-form [role=status]').textContent === '0 picks'")
                    self.assertEqual(b.errors, [])
