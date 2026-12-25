"""Old Money splits a football rating into inherited and earned points without changing the rating."""

from contextlib import closing
import copy
from dataclasses import astuple, replace
import pickle
from pathlib import Path
import random
import re
import shutil
import sqlite3
import unittest
from unittest import mock
from xml.etree import ElementTree

from lxml import html
import numpy as np

from cfb import cors_v1
from cfb.cors_v1 import CompletedGame, KalmanState, ScheduledGame, SeasonInput, replay_seasons, rounded
from tests.archive_site import ASSETS, private_archive
from tests.test_archive_pipeline import ArchiveCase, connect
from tests.test_web_site import _build_fixture_site, _wsgi_call
from web.app import create_app
from web.archive import backfill_cfb_sources, load_cfb_season_inputs, reconstruct_cfb_archive, update_cfb_archive
from web.export_db import export_database, export_from_archives
from web.render_old_money import CLARITY
from web.schema import has_rating_sources

TOLERANCE = 1e-9


def synthetic_seasons():
    """Four seasons across the FCS start, with entrants, a returning team, byes and capped blowouts."""
    rng = random.Random(20261224)
    names = [f"Team {c}" for c in "ABCDEFGHIJ"]
    rosters = {2002: names[:8], 2003: names[:9], 2004: names[:7] + names[8:], 2005: names}
    strength = {name: 24 - 5 * i for i, name in enumerate(names)}
    seasons = []
    for year, roster in rosters.items():
        games = []
        for week in (0, 1, 2, 3, 5, 6):  # Nobody plays in week 4.
            order = roster[:]
            rng.shuffle(order)
            field = order[:2] if week == 0 else order[:-3]  # At least three teams are off each week.
            for home, away in zip(field[::2], field[1::2]):
                margin = round(strength[home] - strength[away] + rng.gauss(3, 13))
                games.append(CompletedGame(week, home, "fbs", 40 + margin, away, "fbs", 40, rng.random() < .3))
            if week in (1, 3, 5):
                # The favorite's margin passes the FCS ceiling. An underdog's never does.
                games.append(CompletedGame(week, "Team A", "fbs", 77, f"FCS {week}", "fcs", 0, week == 3))
                games.append(CompletedGame(week, f"FCS {week + 1}", "fcs", 31, order[-1], "fbs", 10, False))
            if week == 2:
                games.append(CompletedGame(week, order[-2], "fbs", 45, "College", "ii", 3, False))
        final = year != 2005
        seasons.append(SeasonInput(
            year, tuple((name, "East") for name in roster), tuple(games), is_final=final,
            upcoming_games=() if final else (ScheduledGame(7, "Team A", "fbs", "Team B", "fbs", False),),
            existing_ranking_weeks=(0, 1, 2, 3, 4, 5, 6, 7, 8) if year == 2003 else ()))
    return seasons


class Reference:
    """Refit each week in information form, carrying preseason points and results as separate states.

    The model adds one gain per game. This solves the whole week at once and gives the
    results' share its own equation, so nothing here is a rating minus something else.
    """

    def __init__(self):
        self.fit, self.prior_mean, self.weeks, self.capped = cors_v1._fit_week, None, {}, 0

    def __call__(self, mu, cov, observations):
        k = len(mu) - 2
        if not self.weeks:
            self.state = mu.copy(), np.eye(len(mu), k), np.zeros(len(mu))
            self.weeks["PRESEASON"] = self.centered(mu, k)
        # A second fit from the same mean is the capped one. It keeps the uncapped fit's
        # FCS mean, measured from that fit's FBS average.
        second = mu is self.prior_mean
        before = self.before if second else self.state
        after, after_cov, noise = self.fit(mu, cov, observations)
        design = np.zeros((len(observations), len(mu)))
        for row, (_, home, away, _, _) in zip(design, observations):
            row[home], row[away] = 1, -1
        margins = np.array([margin for *_, margin, _ in observations])
        prior = np.linalg.inv(cov)
        posterior = np.linalg.inv(prior + design.T @ (design / np.array(noise)[:, None]))
        inherited, own, earned = (posterior @ (prior @ part) for part in before)
        state = inherited, own, earned + posterior @ (design.T @ (margins / noise))
        if second:
            self.capped += 1
            for part, uncapped in zip(state, self.state):
                part[k] = uncapped[k] - uncapped[:k].mean(axis=0) + part[:k].mean(axis=0)
        self.before, self.state, self.prior_mean = before, state, mu
        self.weeks[f"W{observations[0][0].week}"] = self.centered(after, k)
        return after, after_cov, noise

    def centered(self, mu, k):
        inherited, own, earned = (part[:k] - part[:k].mean(axis=0) for part in self.state)
        return mu[:k] - mu[:k].mean(), inherited, earned, np.diag(own)


def compare(test, seasons, state=None, genesis=None):
    """Replay season by season beside the reference and return (values checked, largest error, capped weeks)."""
    checked = capped = 0
    worst = 0.0
    genesis = genesis or seasons[0].year
    for season in seasons:
        reference = Reference()
        with mock.patch.object(cors_v1, "_fit_week", reference):
            (replay,), state = replay_seasons([season], state=state, genesis_year=genesis, track_sources=True)
        capped += reference.capped
        teams = sorted(dict(season.members))
        published = {"PRESEASON": replay.preseason, **{f"W{w}": rows for w, rows in replay.weekly_rankings.items()}}
        test.assertEqual(replay.rating_sources.keys(), published.keys())
        expected = reference.weeks["PRESEASON"]
        for code, rows in published.items():
            expected = reference.weeks.get(code, expected)  # A week without games keeps the ratings before it.
            shown = {row["school"]: row["cors"] for row in rows}
            test.assertEqual(replay.rating_sources[code].keys(), shown.keys())
            for team, rating, inherited, earned, own in zip(teams, *expected, strict=True):
                stored, weight = replay.rating_sources[code][team]
                test.assertEqual(f"{rounded(rating):.2f}", shown[team])
                worst = max(worst, abs(stored + earned - rating), abs(stored - inherited), abs(weight - own))
                checked += 1
    return checked, worst, capped


class ModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.seasons = synthetic_seasons()
        cls.off = replay_seasons(cls.seasons)
        cls.on = replay_seasons(cls.seasons, track_sources=True)

    def test_inherited_and_earned_add_up_to_every_unrounded_rating(self):
        checked, worst, capped = compare(self, self.seasons)
        self.assertGreater(checked, 250)
        self.assertGreaterEqual(capped, 4)
        self.assertLess(worst, TOLERANCE)

    def test_final_ratings_match_the_state_carried_into_the_next_season(self):
        """The carried state holds unrounded ratings, so one season's preseason inheritance is known exactly."""
        *_, last = self.seasons
        _, state = replay_seasons(self.seasons[:-1])
        (replay,), _ = replay_seasons([last], state=copy.deepcopy(state), genesis_year=2002, track_sources=True)
        prior = {}
        for school, _ in last.members:
            if state.last_seen_yr[school] == 2004:
                prior[school] = .96 * (.5 * state.prev_fast[school] + .5 * state.prev_slow[school])
            else:
                prior[school] = .96 ** 2 * state.prev_slow[school]
        average = sum(prior.values()) / len(prior)
        for school, (inherited, own) in replay.rating_sources["PRESEASON"].items():
            self.assertAlmostEqual(inherited, prior[school] - average, delta=TOLERANCE)
            self.assertAlmostEqual(own, 1 - 1 / len(prior), delta=TOLERANCE)

    def test_inheritance_is_what_vanishes_when_the_preseason_does(self):
        """With equal game weights the filter is linear, so replaying from zero removes exactly the inherited part."""
        games = tuple(g for g in self.seasons[-1].completed_games if {g.home_division, g.away_division} == {"fbs"})
        season = replace(self.seasons[-1], completed_games=games, upcoming_games=())
        teams = dict(season.members)
        state = KalmanState(prev_fast={t: 3.0 * i - 9 for i, t in enumerate(teams)},
                            prev_slow={t: 14 - 2.5 * i for i, t in enumerate(teams)},
                            prev_var={t: 40.0 + i for i, t in enumerate(teams)},
                            last_seen_yr=dict.fromkeys(teams, 2004))
        blank = replace(state, prev_fast=dict.fromkeys(teams, 0.0), prev_slow=dict.fromkeys(teams, 0.0))
        with mock.patch.object(cors_v1, "NU", 1e18):
            (replay,), after = replay_seasons([season], state=copy.deepcopy(state), genesis_year=2002, track_sources=True)
            _, empty = replay_seasons([season], state=blank, genesis_year=2002)
        for school, (inherited, _) in replay.rating_sources["W6"].items():
            self.assertAlmostEqual(inherited, after.prev_fast[school] - empty.prev_fast[school], delta=TOLERANCE)

    def test_tracking_changes_no_published_output(self):
        (off, off_state), (on, on_state) = self.off, self.on
        self.assertTrue(all(replay.rating_sources == {} for replay in off))
        self.assertTrue(all(replay.rating_sources for replay in on))
        for plain, tracked in zip(off, on, strict=True):
            for name in ("preseason", "weekly_rankings", "final_ranking", "weekly_spreads", "upcoming_spreads",
                         "final_uncertainty", "game_impacts", "hfa_used", "fcs_rating_end", "other_rating_end"):
                self.assertEqual(getattr(plain, name), getattr(tracked, name), name)
        bare = [astuple(replace(replay, rating_sources={})) for replay in on]
        self.assertEqual(pickle.dumps(bare), pickle.dumps([astuple(replay) for replay in off]))
        self.assertEqual(pickle.dumps(astuple(on_state)), pickle.dumps(astuple(off_state)))

    def test_inheritance_fades_and_byes_and_empty_weeks_are_covered(self):
        replay = self.on[0][1]  # 2003 keeps two ranking weeks after its last game.
        self.assertEqual(replay.rating_sources["W8"], replay.rating_sources["W6"])
        self.assertEqual(replay.rating_sources["W4"], replay.rating_sources["W3"])
        weights = [np.mean([own for _, own in replay.rating_sources[code].values()])
                   for code in ("PRESEASON", "W1", "W3", "W6")]
        self.assertEqual(weights, sorted(weights, reverse=True))
        self.assertLess(weights[-1], .5)


def dump(path, *, without=()):
    with connect(path) as db:
        tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        return {t: db.execute(f"SELECT * FROM {t}").fetchall() for t in tables if t not in without}


class ArchiveTests(ArchiveCase):
    SCORES = {"1": (31, 7), "2": (10, 24)}

    def setUp(self):
        super().setUp()
        self.path = self.small_archive("cfb", 2026, "PRESEASON", "2026-08-01T00:00:00Z")

    def update(self, *finals):
        games = [dict(week=1, home_team="Home", away_team="Away", neutral_site=False, provider_game_id="1"),
                 dict(week=2, home_team="Away", away_team="Home", neutral_site=True, provider_game_id="2")]
        for game in games:
            if game["provider_game_id"] in finals:
                game["home_score"], game["away_score"] = self.SCORES[game["provider_game_id"]]
        return update_cfb_archive(self.path, games_json=self.batch(2026, games), updated_at=self.next_update())

    def sources(self):
        with connect(self.path) as db:
            return db.execute("SELECT code,canonical_name,inherited,own_prior_weight FROM rating_sources "
                              "JOIN checkpoints USING(checkpoint_id) JOIN schools USING(school_id) ORDER BY 1,2").fetchall()

    def test_updates_store_every_checkpoint_beside_its_ranking(self):
        self.update("1")
        self.update("1", "2")
        rows = self.sources()
        self.assertEqual([(r[0], r[1]) for r in rows],
                         [(code, team) for code in ("PRESEASON", "W1", "W2") for team in ("Away", "Home")])
        replay = replay_seasons(load_cfb_season_inputs(self.path), track_sources=True)[0][-1]
        for code, team, inherited, weight in rows:
            exact = replay.rating_sources[code][team]
            self.assertAlmostEqual(inherited / 10000, exact[0], delta=.00005001)
            self.assertAlmostEqual(weight / 10000, exact[1], delta=.00005001)
        self.assertEqual(rows[0][3], 5000)  # Two teams, so a point of prior is half a point above average.

    def test_backfill_only_adds_the_breakdown(self):
        self.update("1", "2")
        expected = self.sources()
        with connect(self.path) as db, db:
            db.execute("DROP TABLE rating_sources")
        before = dump(self.path)
        self.assertEqual(backfill_cfb_sources(self.path), {"seasons": 1, "rating_sources": 6})
        self.assertEqual(self.sources(), expected)
        self.assertEqual(dump(self.path, without=("rating_sources",)), before)
        backfill_cfb_sources(self.path)
        self.assertEqual(self.sources(), expected)

    def test_backfill_refuses_ratings_from_another_replay(self):
        self.update("1", "2")
        with connect(self.path) as db, db:
            db.execute("DROP TABLE rating_sources")
            db.execute("UPDATE rankings SET rating=rating+1 WHERE checkpoint_id=(SELECT checkpoint_id FROM checkpoints WHERE code='W1')")
        before = dump(self.path)
        with self.assertRaisesRegex(ValueError, "2026 W1"):
            backfill_cfb_sources(self.path)
        self.assertEqual(dump(self.path), before)

    def test_reconstruction_refreshes_a_stored_breakdown_and_leaves_older_archives_alone(self):
        self.update("1", "2")
        expected = self.sources()
        with connect(self.path) as db, db:
            db.execute("UPDATE rating_sources SET inherited=99")
        reconstruct_cfb_archive(self.path)
        self.assertEqual(self.sources(), expected)
        with connect(self.path) as db, db:
            db.execute("DROP TABLE rating_sources")
        reconstruct_cfb_archive(self.path)
        self.assertNotIn("rating_sources", dump(self.path))

    def test_export_copies_the_breakdown_and_skips_older_archives(self):
        self.update("1", "2")
        stored = self.sources()
        data = self.work / "data"
        data.mkdir()
        basketball = self.small_archive("cbb", 2027, "W0", "2026-11-02T11:00:00+00:00")
        for path in (self.path, basketball):
            with connect(path) as db, db:
                db.execute("INSERT OR REPLACE INTO meta VALUES ('built_at_utc','2026-11-03T12:00:00Z')")
            shutil.copy(path, data / f"{path.stem}-archive.sqlite3")

        def export():
            release = self.work / "release.sqlite3"
            export_from_archives(data, ASSETS, release, release_id="old-money")
            app = create_app(release, ASSETS)
            self.addCleanup(app.close)
            return app

        app = export()
        served = app._db().execute(
            "SELECT code,canonical_name,inherited,own_prior_weight FROM rating_sources JOIN checkpoints USING(checkpoint_id) "
            "JOIN programs USING(program_id) ORDER BY 1,2").fetchall()
        self.assertEqual([tuple(r) for r in served], [(c, t, i / 10000, w / 10000) for c, t, i, w in stored])
        self.assertIn(b"<svg", _wsgi_call(app, "/cfb/teams/11/2026")[2])

        with connect(data / "cfb-archive.sqlite3") as db, db:
            db.execute("DROP TABLE rating_sources")
        app = export()
        self.assertFalse(has_rating_sources(app._db()))
        self.assertEqual(_wsgi_call(app, "/cfb/old-money")[0], 200)
        self.assertNotIn(b"inherited-and-earned", _wsgi_call(app, "/cfb/teams/11/2026")[2])


# Season, checkpoint -> inherited points and own prior weight. Ratings come from the fixture site.
STORED = {
    (2026, "PRESEASON"): {"Oregon": (25.0, .5), "Alabama": (23.0, .5)},
    (2026, "W1"): {"Oregon": (20.004, .41), "Alabama": (18.25, .39)},
    (2025, "W1"): {"Oregon": (15.0, .4), "Alabama": (-4.0, .4)},
    (2025, "FINAL"): {"Oregon": (15.0, .4), "Alabama": (-4.0, .4)},
}


class PageTests(ArchiveCase):
    def setUp(self):
        super().setUp()
        site, self.database = self.work / "website", self.work / "release.sqlite3"
        _build_fixture_site(site)
        export_database(site, self.database, release_id="test")
        self.app = create_app(self.database, site)
        self.addCleanup(self.app.close)

    def store(self):
        with closing(sqlite3.connect(self.database)) as db, db:
            for (year, code), teams in STORED.items():
                for team, values in teams.items():
                    self.assertEqual(db.execute(
                        "INSERT INTO rating_sources SELECT cp.checkpoint_id,p.program_id,?,? FROM checkpoints cp "
                        "JOIN seasons s USING(season_id) JOIN programs p USING(sport_id) "
                        "WHERE s.year=? AND cp.code=? AND p.canonical_name=?", (*values, year, code, team)).rowcount, 1)

    def page(self, url):
        status, _, body = _wsgi_call(self.app, url)
        self.assertEqual(status, 200, url)
        return html.fromstring(body.decode(), parser=html.HTMLParser(encoding="utf-8"))

    def rows(self, page, section):
        return [[re.sub(r"\s+", " ", cell.text_content()).strip() for cell in row]
                for row in page.xpath(f"//section[@id='{section}']//tbody/tr")]

    def sitemap(self):
        return {loc.text for loc in ElementTree.fromstring(_wsgi_call(self.app, "/sitemap.xml")[2]).iter() if loc.text}

    def test_page_without_a_breakdown_explains_itself_and_stays_out_of_navigation(self):
        page = self.page("/cfb/old-money?season=2026&week=w1")
        self.assertIn("No rating breakdowns are stored yet.", page.text_content())
        self.assertIn(CLARITY, page.text_content())
        self.assertEqual(page.xpath("//link[@rel='canonical']/@href"), ["https://sportsrank.top/cfb/old-money"])
        self.assertTrue(page.xpath("string(//meta[@name='description']/@content)"))
        self.assertEqual(page.xpath("//a[@href='/cfb/old-money']"), [])
        self.assertNotIn("https://sportsrank.top/cfb/old-money", self.sitemap())
        self.assertEqual(self.page("/cfb/teams/alabama/2025").xpath("//section[@id='inherited-and-earned']"), [])

    def test_a_release_without_the_table_still_serves(self):
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("DROP TABLE rating_sources")
        self.assertIn("No rating breakdowns are stored yet.", self.page("/cfb/old-money").text_content())
        self.page("/cfb/teams/alabama/2025")
        self.assertNotIn("https://sportsrank.top/cfb/old-money", self.sitemap())

    def test_standings_split_each_rating_and_rank_the_earned_part(self):
        self.store()
        page = self.page("/cfb/old-money")
        self.assertEqual(page.xpath("//header//a[@aria-current='page']/@href"), ["/cfb/old-money"])
        self.assertIn("https://sportsrank.top/cfb/old-money", self.sitemap())
        self.assertEqual(page.xpath("string(//p[@class='edition'])"), "2026 · Week 1")
        # Ratings 25.50 and 24.20, so Alabama earned 7.25 and Oregon 4.20.
        self.assertEqual(self.rows(page, "teams"), [
            ["1", "Alabama", "1", "25.50", "+18.25", "+7.25", "0", "39%"],
            ["2", "Oregon", "2", "24.20", "+20.00", "+4.20", "0", "41%"]])
        self.assertEqual([r[1] for r in self.rows(page, "old-money")], ["Oregon", "Alabama"])
        self.assertIn(CLARITY, page.xpath("string(//section[@id='how'])"))
        table, = page.xpath("//section[@id='teams']//table")
        self.assertEqual(table.get("data-sortable"), "rankings")

    def test_filters_and_highlight_lists(self):
        self.store()
        page = self.page("/cfb/old-money?season=2025&week=w1")
        self.assertEqual(page.xpath("//select/option[@selected]/@value"), ["2025", "w1"])
        # Oregon is first in CORS at 25.10. Alabama's 21.00 is 25.00 earned less 4.00 inherited.
        self.assertEqual(self.rows(page, "self-made"), [["2", "Alabama", "1", "+1", "+25.00"]])
        self.assertEqual(self.rows(page, "living-down"), [["2", "Alabama", "21.00", "−4.00", "+25.00"]])
        self.assertEqual([r[1] for r in self.rows(page, "most-earned")], ["Alabama", "Oregon"])
        self.assertEqual(self.rows(page, "teams")[0][5:7], ["+10.10", "−1"])

    def test_preseason_ranks_no_earned_points(self):
        self.store()
        page = self.page("/cfb/old-money?season=2026&week=preseason")
        self.assertIn("every point is Inherited", page.text_content())
        self.assertEqual(self.rows(page, "teams")[0], ["1", "Oregon", "—", "25.00", "+25.00", "0.00", "—", "50%"])
        self.assertEqual(page.xpath("//section[@id='self-made' or @id='most-earned']"), [])

    def test_bad_filters_fall_back_without_echoing_input(self):
        self.store()
        attack = "%22%3E%3Cscript%3Ealert(1)%3C/script%3E"
        for query in (f"season={attack}&week={attack}", "season=99999&week=w99", "season=-1&week=", "week=%00&season=２０２５"):
            with self.subTest(query=query):
                body = _wsgi_call(self.app, f"/cfb/old-money?{query}")[2].decode()
                self.assertNotIn("alert(1)", body)
                self.assertIn("2026 · Week 1", body)
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("DELETE FROM rating_sources WHERE checkpoint_id IN (SELECT checkpoint_id FROM checkpoints "
                       "JOIN seasons USING(season_id) WHERE year=2025)")
        page = self.page("/cfb/old-money?season=2025")
        self.assertIn("No rating breakdown is stored for 2025.", page.text_content())
        self.assertEqual(page.xpath("string(//p[@class='edition'])"), "2026 · Week 1")
        self.assertEqual(_wsgi_call(self.app, "/cbb/old-money")[0], 404)

    def test_team_season_charts_inherited_and_earned_points_by_week(self):
        self.store()
        page = self.page("/cfb/teams/alabama/2026")
        section, = page.xpath("//section[@id='inherited-and-earned']")
        self.assertEqual(section.xpath(".//a/@href"), ["/cfb/old-money?season=2026&week=w1"])
        self.assertEqual([[c.text_content() for c in row] for row in section.xpath(".//tbody/tr")], [
            ["Preseason", "23.00", "+23.00", "0.00", "50%"], ["Week 1", "25.50", "+18.25", "+7.25", "39%"]])
        svg, = section.xpath(".//svg")
        self.assertEqual(svg.get("role"), "img")
        self.assertEqual(len(svg.xpath(".//rect")), 3)
        bars = svg.xpath("./g[2]/rect")
        self.assertEqual([bar.get("class") for bar in bars], ["compare-1", "compare-2"])
        inherited, earned = ([float(bar.get(name)) for name in ("y", "height")] for bar in bars)
        self.assertLessEqual(sum(earned), inherited[0])  # Earned points sit on top of inherited ones.
        self.assertAlmostEqual(inherited[1] / 18.25, (inherited[1] + earned[1] + 2) / 25.5, delta=.02)
        self.assertNotRegex(html.tostring(svg).decode(), r"#[0-9a-fA-F]{3,6}\b")

        # Opposite signs stack away from zero, and the final rankings do not repeat the last week.
        section, = self.page("/cfb/teams/alabama/2025").xpath("//section[@id='inherited-and-earned']")
        self.assertEqual([row[0].text_content() for row in section.xpath(".//tbody/tr")], ["Week 1"])
        below, above = section.xpath(".//svg/g[1]/rect")
        self.assertAlmostEqual(float(below.get("y")), float(above.get("y")) + float(above.get("height")), delta=.11)


class RealArchiveTests(ArchiveCase):
    def test_backfilled_football_history_is_exact(self):
        path = self.copy("cfb")
        with connect(path) as db, db:
            db.execute("DROP TABLE IF EXISTS rating_sources")
        before = dump(path, without=("provenance_blobs",))
        result = backfill_cfb_sources(path)
        self.assertEqual(dump(path, without=("provenance_blobs", "rating_sources")), before)
        with connect(path) as db:
            self.assertEqual(result["rating_sources"], db.execute("SELECT count(*) FROM rankings").fetchone()[0])
        # Check two seasons against the reference. Its matrix inverses are too slow for all of history.
        inputs = load_cfb_season_inputs(path)
        _, state = replay_seasons(inputs[:-2])
        checked, worst, capped = compare(self, inputs[-2:], state, inputs[0].year)
        self.assertGreater(checked, 2000)
        self.assertGreater(capped, 5)
        self.assertLess(worst, TOLERANCE)


if __name__ == "__main__":
    unittest.main()
