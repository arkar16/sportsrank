"""Offline acceptance for the hosted writer, using synthetic provider traffic and temporary archives."""
from contextlib import closing, redirect_stderr, redirect_stdout
from datetime import date, datetime, timezone
from decimal import Decimal
import gzip
import hashlib
import io
import json
import math
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from types import SimpleNamespace
from unittest import mock
import zlib

from lxml import html

from cfb.game_excitement import grade_appeal
from cfb.request_meter import MeteredRequestFailed, RequestBudgetExhausted, RequestMeter
from scripts import hosted_archives as archives, hosted_contest, hosted_update as hosted
from scripts import check_hosted_timers as freshness
from ops.scheduler import jobs as cloud_jobs
from scripts.hosted_state import DirectoryStore, GcsStore, HostedMeter, LEDGERS, StateError, seed_ledger
from scripts.verify_web_parity import _call
from tests.test_archive_pipeline import ArchiveCase, ROOT, connect
from web.app import create_app
from web.archive import update_cbb_archive
from web.export_db import export_from_archives


def when(value):
    return datetime.fromisoformat(value).astimezone(timezone.utc)


def snapshot(db, sql, params=()):
    return [tuple(r) for r in db.execute(sql, params)]


def official(db):
    return (snapshot(db, "SELECT * FROM checkpoints WHERE code LIKE 'W%' ORDER BY sort_order"),
            snapshot(db, """SELECT r.* FROM rankings r JOIN checkpoints USING(checkpoint_id)
                            WHERE code LIKE 'W%' ORDER BY checkpoint_id,school_id"""),
            snapshot(db, "SELECT * FROM editions ORDER BY slug"))


class HostedCase(ArchiveCase):
    def setUp(self):
        super().setUp()
        self.data = self.work / "data"
        self.data.mkdir()
        self.store = DirectoryStore(self.work / "private")
        self.ledger = self.work / "old.sqlite3"
        RequestMeter(self.ledger)
        seed_ledger(self.store, self.ledger, "cfb")

    def archive(self, sport, cutoff):
        year = 2027 if sport == "cbb" else 2026
        path = self.small_archive(sport, year, "W0" if sport == "cbb" else "PRESEASON", cutoff)
        with connect(path) as db:
            db.execute("INSERT INTO meta VALUES ('built_at_utc',?)", (cutoff,))
            db.execute("UPDATE seasons SET label=?", ("2026–27" if sport == "cbb" else "2026",))
            db.execute("UPDATE conferences SET name='ACC' WHERE conf_id=0")
            db.commit()
        return path.rename(self.data / (sport + "-archive.sqlite3"))


class BasketballUpdates(HostedCase):
    def test_retained_december_sunday_and_monday_recover_live_then_week_six(self):
        path = self.archive("cbb", "2026-10-26T10:00:00Z")
        opener = dict(provider_game_id=1, home_team="Home", away_team="Away",
                      start_utc="2026-11-01T19:00:00Z", neutral_site=False, home_score=75, away_score=70)
        update_cbb_archive(path, games_json=self.batch(2027, [opener]), updated_at="2026-11-30T11:00:00Z")
        row = dict(id=1, season=2027, homeTeam="Home", awayTeam="Away", homeTeamId=11, awayTeamId=12,
                   startDate=opener["start_utc"], startTimeTbd=False, neutralSite=False,
                   status="final", homePoints=75, awayPoints=70)
        for day, expected_mode, checkpoint in [(date(2026, 12, 6), "daily", "LIVE"),
                                               (date(2026, 12, 7), "monday", "W6")]:
            stamp = f"{day}T11:01:00Z"
            capture = dict(as_of=stamp, pending=None, windows=[{}], responses={"games-0": dict(
                url=f"https://{hosted.BASKETBALL_HOST}/games", params={"season": 2027},
                retrieved_at=stamp, body=json.dumps([row]))})
            self.store.write(f"state/snapshots/cbb/2027/{day}.json.gz", gzip.compress(json.dumps(capture).encode()), 0)
            options = dict(data=self.data, store=self.store, replay_date=day, transport=self.fail, contest=self.fail,
                           clock=lambda: when("2026-12-08T12:00:00Z"))
            with self.assertRaisesRegex(StateError, "scheduled mode"):
                hosted.run_update("cbb", mode="daily" if expected_mode == "monday" else "monday", **options)
            result = hosted.run_update("cbb", **options)
            self.assertEqual((result["mode"], result["checkpoint"], result["source_calls"]),
                             (expected_mode, checkpoint, 0))
        with connect(path) as db:
            cutoff, = db.execute("SELECT cutoff_utc FROM checkpoints WHERE code='W6'").fetchone()
            self.assertEqual(when(cutoff), when("2026-12-07T11:00:00Z"))

    def test_confirmed_cancellation_keeps_issued_pick_and_both_schedules(self):
        self.archive("cfb", "2026-08-01T00:00:00Z")
        path = self.archive("cbb", "2026-10-26T10:00:00Z")
        opener = dict(provider_game_id=1, home_team="Home", away_team="Away",
                      start_utc="2026-11-01T19:00:00Z", neutral_site=False)
        issued = dict(opener, provider_game_id=2, start_utc="2026-11-10T19:00:00Z")
        dated = dict(opener, provider_game_id=5, start_utc="2026-11-07T18:00:00Z", neutral_site=True)
        update_cbb_archive(path, games_json=self.batch(2027, [opener, issued, dated]), updated_at="2026-11-02T11:00:00Z")
        pick_sql = "SELECT home_handicap,bev,home_score,away_score,aev FROM games WHERE provider_game_id='2'"
        with connect(path) as db:
            frozen = official(db)
            original = db.execute(pick_sql).fetchone()
        self.assertIn(b"Nov 07", zlib.decompress(frozen[2][-1][-1]))
        self.assertNotIn(b"Cancelled", zlib.decompress(frozen[2][-1][-1]))
        line, bev, *results = original
        self.assertIsNotNone(line)
        self.assertIsNotNone(bev)
        self.assertEqual(results, [None, None, None])

        provider = dict(season=2027, homeTeamId=11, homeTeam="Home", awayTeamId=12, awayTeam="Away",
                        neutralSite=False, startTimeTbd=False)
        rows = [dict(provider, id=1, startDate=opener["start_utc"], status="final", homePoints=81, awayPoints=66),
                dict(provider, id=2, startDate=issued["start_utc"], status="cancelled", homePoints=0, awayPoints=0),
                dict(provider, id=3, startDate="2026-11-06T22:00:00Z", status="canceled"),
                dict(provider, id=4, startDate="2026-11-07T22:00:00Z", status="postponed"),
                dict(provider, id=5, startDate=dated["start_utc"], status="cancelled", neutralSite=True)]
        for stamp in ("2026-11-04T11:00:00Z", "2026-11-05T11:00:00Z"):
            result = hosted.run_update("cbb", data=self.data, store=self.store, clock=lambda: when(stamp),
                                       transport=lambda *a, **kw: json.dumps(rows).encode())
            self.assertEqual(result["checkpoint"], "LIVE")
            with connect(path) as db:
                self.assertEqual(official(db), frozen)
                self.assertEqual(db.execute(pick_sql).fetchone(), original)
                self.assertEqual(db.execute("SELECT provider_game_id FROM cancelled_games JOIN games USING(game_id) "
                                            "ORDER BY provider_game_id").fetchall(), [("2",), ("3",), ("5",)])
                self.assertEqual(db.execute("SELECT home_handicap,bev FROM games WHERE provider_game_id='3'").fetchone(),
                                 (None, None))
                self.assertIsNone(db.execute("SELECT 1 FROM games WHERE provider_game_id='4'").fetchone())
                self.assertEqual(db.execute("SELECT record_text FROM rankings JOIN checkpoints USING(checkpoint_id) "
                                            "WHERE code='LIVE' ORDER BY school_id").fetchall(), [("1–0",), ("0–1",)])

        release = self.work / "serving.sqlite3"
        export_from_archives(self.data, ROOT / "website", release)
        app = create_app(release, ROOT / "website")
        self.addCleanup(app.close)
        home_line = Decimal(line) / 100
        favorite = "Home" if line < 0 else "Away"
        for route, pick in [("/cbb/current", f"{favorite} by {abs(home_line):.2f}"),
                            ("/cbb/teams/home/2027", f"{home_line:+.2f}"),
                            ("/cbb/teams/away/2027", f"{-home_line:+.2f}")]:
            status, _, body = _call(app, route)
            self.assertEqual(status, 200, route)
            page = html.fromstring(body.decode())
            cancelled = page.xpath('//tr[td[normalize-space(.)="Cancelled"]]')
            self.assertEqual(len(cancelled), 3, route)
            priced = [r for r in cancelled if r.xpath("td[normalize-space(.)=$pick]", pick=pick)]
            self.assertEqual(len(priced), 1, route)
            card_link, = priced[0].xpath('.//a[contains(@href,"/picks/")]/@href')
            card_status, _, card = _call(app, card_link)
            self.assertEqual(card_status, 200)
            self.assertIn("Cancelled", html.fromstring(card.decode()).text_content())
            if "/teams/" in route:
                expected = "1.0–0.0" if "/home/" in route else "0.0–1.0"
                self.assertEqual(page.xpath('//*[@id="projected-season-record"]/strong/text()'), [expected])
        redir_status, redir_headers, _ = _call(app, "/cbb/teams/11/2027")
        self.assertEqual(redir_status, 301)
        self.assertEqual(dict(redir_headers)["Location"], "/cbb/teams/home/2027")
        status, _, performance = _call(app, "/cbb/performance/2027")
        self.assertEqual(status, 200)
        self.assertNotIn(b"Pending forecasts", performance)

        batch = hosted.basketball_batch(rows, {11: "Home", 12: "Away"}, 2027)["games"]
        update_cbb_archive(path, games_json=self.batch(2027, batch), updated_at="2026-11-09T11:00:00Z")
        with connect(path) as db:
            self.assertEqual(db.execute(pick_sql).fetchone(), original)
            editions = official(db)[2]
            self.assertEqual(editions[:-1], frozen[2])
            self.assertIn(b"Cancelled", zlib.decompress(editions[-1][-1]))

    def test_scheduled_tbd_slots_resolve_and_reprice_without_changing_issued_history(self):
        path = self.archive("cbb", "2026-10-26T10:00:00Z")
        opener = dict(provider_game_id=1, home_team="Home", away_team="Away",
                      start_utc="2026-11-01T19:00:00Z", neutral_site=False)
        home_slot = dict(opener, provider_game_id=2, home_team="TBD", start_utc="2026-11-07T19:00:00Z")
        away_slot = dict(home_slot, provider_game_id=3, home_team="Home", away_team="TBD")
        sql = """SELECT g.game_id,h.canonical_name,a.canonical_name,g.home_handicap,g.bev
                 FROM games g JOIN schools h ON h.school_id=g.home_school_id
                 JOIN schools a ON a.school_id=g.away_school_id
                 WHERE provider_game_id IN ('2','3') ORDER BY provider_game_id"""
        update_cbb_archive(path, games_json=self.batch(2027, [opener, home_slot, away_slot]),
                           updated_at="2026-11-02T11:00:00Z")
        with connect(path) as db, db:
            prior = snapshot(db, sql)
            self.assertEqual([row[3:] for row in prior], [(None, None), (None, None)])
            frozen = official(db)
            # An older worker already priced the home placeholder.
            db.execute("UPDATE games SET home_handicap=3650,bev=222 WHERE provider_game_id='2'")
        final = dict(opener, home_score=72, away_score=65)
        games = [dict(home_slot, home_team="Home"), dict(away_slot, away_team="Away"), final]
        def update(batch):
            return update_cbb_archive(path, games_json=self.batch(2027, batch),
                                      updated_at="2026-11-03T11:00:00Z", mode="daily")
        for bad in [dict(games[0], away_team="Elsewhere"),
                    dict(games[0], start_utc="2026-11-03T10:00:00Z", home_score=81, away_score=72)]:
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "Game identity changed for 2"):
                update([bad])
        with connect(path) as db, db:
            db.execute("UPDATE games SET pick_path='/issued/2' WHERE provider_game_id='2'")
        with self.assertRaisesRegex(ValueError, "Game identity changed for 2"):
            update(games)
        with connect(path) as db, db:
            db.execute("UPDATE games SET pick_path='' WHERE provider_game_id='2'")
        audit = update(games)["resolved_opponents"]
        self.assertEqual([(r["provider_game_id"], r["previous"], r["incoming"]) for r in audit],
                         [("2", ["TBD", "Away"], ["Home", "Away"]),
                          ("3", ["Home", "TBD"], ["Home", "Away"])])
        self.assertNotIn("resolved_opponents", update(games))
        with connect(path) as db:
            after = snapshot(db, sql)
            self.assertEqual([r[0] for r in after], [r[0] for r in prior])
            self.assertEqual(after[0][1:], after[1][1:])
            self.assertIsNotNone(after[0][3])
            self.assertNotEqual(after[0][3], 3650)
            self.assertTrue(db.execute("SELECT 1 FROM retained_projections WHERE game_id=? AND home_handicap=3650",
                                       (after[0][0],)).fetchone())
            self.assertEqual(db.execute("SELECT home_score FROM games WHERE provider_game_id='1'").fetchone(), (72,))
            self.assertEqual(official(db), frozen)
        with self.assertRaisesRegex(ValueError, "Game identity changed for 2") as blocked:
            update([dict(games[0], home_team="Different")])
        self.assertEqual(blocked.exception.review["previous"], ["Home", "Away"])
        self.assertEqual(blocked.exception.review["incoming"], ["Different", "Away"])

    def test_late_tbd_final_requires_an_unissued_placeholder_and_matching_provider(self):
        path = self.archive("cbb", "2026-10-26T10:00:00Z")
        opener = dict(provider_game_id=1, home_team="Home", away_team="Away",
                      start_utc="2026-11-01T19:00:00Z", neutral_site=False)
        slot = dict(opener, provider_game_id=2, home_team="TBD", start_utc="2026-11-07T19:00:00Z")
        update_cbb_archive(path, games_json=self.batch(2027, [opener, slot]), updated_at="2026-11-02T11:00:00Z")
        final = dict(slot, home_team="Home", start_utc="2026-11-07T19:30:00Z", home_score=71, away_score=64)

        def update(game):
            return update_cbb_archive(path, games_json=self.batch(2027, [game]),
                                      updated_at="2026-11-08T11:00:00Z", mode="daily")

        for line, pick, incoming in [(0, "", final), (None, "/issued/2", final),
                                     (None, "", dict(final, away_team="Elsewhere")),
                                     (None, "", dict(final, provider_game_id=20))]:
            with connect(path) as db, db:
                db.execute("UPDATE games SET home_handicap=?,pick_path=?,excitement_source_game='20' "
                           "WHERE provider_game_id='2'", (line, pick))
            with self.subTest(line=line, pick=pick, incoming=incoming), self.assertRaisesRegex(
                    ValueError, "Game identity changed"):
                update(incoming)
        with connect(path) as db:
            gid, = db.execute("SELECT game_id FROM games WHERE provider_game_id='2'").fetchone()
        audit, = update(final)["resolved_opponents"]
        self.assertEqual((audit["provider_game_id"], audit["previous"], audit["incoming"]),
                         ("2", ["TBD", "Away"], ["Home", "Away"]))
        with connect(path) as db:
            row = db.execute("""SELECT h.canonical_name,a.canonical_name,home_score,away_score FROM games g
                JOIN schools h ON h.school_id=g.home_school_id JOIN schools a ON a.school_id=g.away_school_id
                WHERE game_id=?""", (gid,)).fetchone()
            self.assertEqual(row, ("Home", "Away", 71, 64))

    def test_non_d1_opponent_correction_preserves_forecast_and_rejects_d1_or_scored_swaps(self):
        path = self.archive("cbb", "2026-10-26T10:00:00Z")
        opener = dict(provider_game_id=1, home_team="Home", away_team="Away",
                      start_utc="2026-11-01T19:00:00Z", neutral_site=False)
        non_d1 = dict(opener, provider_game_id=2, home_team="Home", away_team="Arlington Baptist",
                      away_division="non-d1", start_utc="2026-11-07T19:00:00Z")
        update_cbb_archive(path, games_json=self.batch(2027, [opener, non_d1]), updated_at="2026-11-02T11:00:00Z")
        with connect(path) as db:
            gid, prior_line, prior_bev, prior_basis = db.execute(
                "SELECT game_id,home_handicap,bev,bev_basis FROM games WHERE provider_game_id='2'"
            ).fetchone()
            self.assertIsNotNone(prior_line)
            self.assertIsNotNone(prior_bev)
            frozen = official(db)

        corrected = dict(non_d1, away_team="Arkansas Baptist", home_score=81, away_score=63)

        def update(game):
            return update_cbb_archive(path, games_json=self.batch(2027, [game]),
                                      updated_at="2026-11-08T11:00:00Z", mode="daily")

        for bad in [
            dict(corrected, away_team="Away", away_division="d1"),
            dict(corrected, away_team="TBD", away_division="non-d1"),
            dict(corrected, home_team="Away", away_team="Arlington Baptist"),
            dict(corrected, away_division="d1"),
        ]:
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "Game identity changed for 2"):
                update(bad)

        with connect(path) as db, db:
            db.execute("UPDATE games SET pick_path='/issued/2' WHERE game_id=?", (gid,))
        with self.assertRaisesRegex(ValueError, "Game identity changed for 2"):
            update(corrected)
        with connect(path) as db, db:
            db.execute("UPDATE games SET pick_path='', excitement_source_game='20' WHERE game_id=?", (gid,))
        with self.assertRaisesRegex(ValueError, "Game identity changed for 20"):
            update(dict(corrected, provider_game_id=20))

        audit, = update(corrected)["resolved_opponents"]
        self.assertEqual(
            audit,
            dict(provider_game_id="2", previous=["Home", "Arlington Baptist"],
                 incoming=["Home", "Arkansas Baptist"], previous_home_handicap_hundredths=prior_line),
        )
        self.assertNotIn("resolved_opponents", update(corrected))
        with connect(path) as db:
            row = db.execute("""SELECT h.canonical_name,a.canonical_name,g.away_division,
                g.home_score,g.away_score,g.home_handicap,g.bev,g.bev_basis,g.aev
                FROM games g JOIN schools h ON h.school_id=g.home_school_id
                JOIN schools a ON a.school_id=g.away_school_id WHERE g.game_id=?""", (gid,)).fetchone()
            self.assertEqual(row[:8], ("Home", "Arkansas Baptist", "non-d1", 81, 63, prior_line, prior_bev, prior_basis))
            self.assertIsNotNone(row[8])
            self.assertEqual(official(db), frozen)

        # Once archived as final, even another non-D1 opponent change must block.
        with self.assertRaisesRegex(ValueError, "Game identity changed for 2"):
            update(dict(corrected, away_team="Another Non-D1"))

    def test_date_only_monday_can_gain_an_evening_tipoff_across_the_weekly_cutoff(self):
        path = self.archive("cbb", "2026-10-26T10:00:00Z")
        opener = dict(provider_game_id=1, home_team="Home", away_team="Away",
                      start_utc="2026-11-01T19:00:00Z", neutral_site=False)
        monday = dict(opener, provider_game_id=2, date_only=True, start_utc="2026-11-16T00:00:00Z")
        update_cbb_archive(path, games_json=self.batch(2027, [opener, monday]), updated_at="2026-11-02T11:00:00Z")
        query = "SELECT game_date,date_only,week,home_handicap FROM games WHERE provider_game_id='2'"
        with connect(path) as db:
            before = db.execute(query).fetchone()
            self.assertEqual(before[:3], ("2026-11-16", 1, 2))
            self.assertIsNotNone(before[3])

        def set_tip(stamp):
            return update_cbb_archive(path, games_json=self.batch(2027, [dict(monday, date_only=False, start_utc=stamp)]),
                                      updated_at="2026-11-03T11:00:00Z", mode="daily")

        with self.assertRaisesRegex(ValueError, "Reschedule crossed a retained forecast cutoff"):
            set_tip("2026-11-17T19:00:00Z")
        set_tip("2026-11-17T01:30:00Z")
        with connect(path) as db:
            self.assertEqual(db.execute(query).fetchone()[:3], ("2026-11-16", 0, 3))
            self.assertEqual(db.execute("SELECT start_utc FROM games WHERE provider_game_id='2'").fetchone(),
                             ("2026-11-17T01:30",))

    def test_conflicting_cancellation_evidence_rolls_back(self):
        path = self.archive("cbb", "2026-10-26T10:00:00Z")
        final = dict(provider_game_id=1, home_team="Home", away_team="Away", neutral_site=True,
                     start_utc="2026-11-01T19:00:00Z", home_score=75, away_score=70)
        future = dict(provider_game_id=2, home_team="Home", away_team="Away", neutral_site=False,
                      start_utc="2026-11-07T19:00:00Z")
        cancelled = dict(future, provider_game_id=3, disposition="cancelled")
        update_cbb_archive(path, games_json=self.batch(2027, [final, future, cancelled]), updated_at="2026-11-02T11:00:00Z")
        with connect(path) as db, db:
            db.execute("UPDATE games SET excitement_source_game='20' WHERE provider_game_id='2'")
        saved = path.read_bytes()
        scored_cancellation = dict(final, disposition="cancelled", home_score=None, away_score=None)
        for conflict in [scored_cancellation, dict(future, disposition="postponed"),
                         dict(future, canceled=True), dict(future, provider_game_id=3),
                         dict(cancelled, home_team="Away", away_team="Home")]:
            with self.subTest(conflict=conflict), self.assertRaises(ValueError):
                update_cbb_archive(path, games_json=self.batch(2027, [dict(future, provider_game_id=4), conflict]),
                                   updated_at="2026-11-04T11:00:00Z", mode="daily")
            self.assertEqual(path.read_bytes(), saved)
        with self.assertRaisesRegex(ValueError, "Duplicate fixture"):
            aliases = [dict(future, disposition="cancelled"), dict(future, provider_game_id=20)]
            update_cbb_archive(path, games_json=self.batch(2027, aliases), updated_at="2026-11-04T11:00:00Z", mode="daily")
        self.assertEqual(path.read_bytes(), saved)
        with self.assertRaisesRegex(StateError, "reported points"):
            hosted.basketball_batch([dict(id=99, season=2027, homeTeamId=11, homeTeam="Home", awayTeamId=12,
                                         awayTeam="Away", neutralSite=True, startDate=future["start_utc"],
                                         startTimeTbd=False, status="cancelled", homePoints=42, awayPoints=40)],
                                    {11: "Home", 12: "Away"}, 2027)

    def test_invalid_provider_finals_remain_unscored_until_corrected(self):
        path = self.archive("cbb", "2026-10-26T10:00:00Z")
        opener = dict(provider_game_id=100, home_team="Home", away_team="Away",
                      start_utc="2026-10-30T18:00:00Z", neutral_site=True)
        update_cbb_archive(path, games_json=self.batch(2027, [opener]), updated_at="2026-11-02T11:00:00Z")
        base = dict(season=2027, homeTeamId=11, homeTeam="Home", awayTeamId=12, awayTeam="Away",
                    startDate="2026-11-03T09:00:00Z", neutralSite=True, startTimeTbd=False, status="final")
        scores = [(0, 0), (65, 65), (None, 65), (67, -1), (True, 65), (67.5, 65), (67, 65)]
        rows = [dict(base, id=i, homePoints=h, awayPoints=a) for i, (h, a) in enumerate(scores, 1)]

        def refresh(stamp):
            hosted.run_update("cbb", data=self.data, store=self.store, clock=lambda: when(stamp),
                              transport=lambda *args, **kwargs: json.dumps(rows).encode())

        refresh("2026-11-03T12:00:00Z")
        sql = "SELECT home_score,away_score FROM games WHERE provider_game_id != '100' ORDER BY provider_game_id"
        with connect(path) as db:
            self.assertEqual(db.execute(sql).fetchall(), [(None, None)] * 6 + [(67, 65)])
            self.assertEqual(db.execute("SELECT provider_game_id FROM verified_finals").fetchall(), [("7",)])

        rows[0].update(homePoints=71, awayPoints=64)
        rows[-1].update(homePoints=0, awayPoints=0)
        refresh("2026-11-04T12:00:00Z")
        with connect(path) as db:
            self.assertEqual(db.execute(sql).fetchall(), [(71, 64)] + [(None, None)] * 5 + [(67, 65)])

    def test_three_complete_date_ranges_and_saturated_range_abort(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE games(year, start_utc)")
            for month in ("2026-11", "2026-12", "2027-01"):
                db.executemany("INSERT INTO games VALUES (2027,?)", [(f"{month}-10T20:00",)] * 1100)
            windows = hosted.basketball_windows(db, 2027)
        self.assertEqual(len(windows), 3)
        self.assertEqual(windows[0]["startDateRange"], "2026-07-01T00:00:00Z")
        self.assertEqual(windows[-1]["endDateRange"], "2027-07-01T00:00:00Z")
        self.assertTrue(all(a["endDateRange"] == b["startDateRange"] for a, b in zip(windows, windows[1:])))
        path = self.archive("cbb", "2026-10-26T10:00:00Z")
        before = path.read_bytes()
        calls = []
        def saturated(method, url, *, params):
            calls.append(params)
            return json.dumps([{"id": i, "status": "scheduled"} for i in range(3000)]).encode()
        with self.assertRaisesRegex(StateError, "row cap"):
            hosted.run_update("cbb", data=self.data, store=self.store, transport=saturated,
                              clock=lambda: when("2026-11-25T11:00:00Z"))
        self.assertEqual(len(calls), 3)
        self.assertEqual(path.read_bytes(), before)

    def test_weekly_daily_and_freeze_render_offline(self):
        self.archive("cfb", "2026-08-01T00:00:00Z")
        path = self.archive("cbb", "2026-10-26T10:00:00Z")
        def game(pid, start, **extra):
            return dict(provider_game_id=pid, home_team="Home", away_team="Away",
                        neutral_site=True, start_utc=start, **extra)
        opening = game(1, "2026-11-01T20:00:00Z", home_score=60, away_score=64)
        issued = game(2, "2026-11-24T20:00:00Z")
        update_cbb_archive(path, games_json=self.batch(2027, [opening, issued]), updated_at="2026-11-23T11:00:00Z")
        reference = self.work / "monday-only.sqlite3"
        shutil.copyfile(path, reference)
        with connect(path) as db:
            before = official(db)
            self.assertEqual([r[2] for r in before[0]], ["W0", "W1", "W2", "W3", "W4"])
            original_line = db.execute("SELECT home_handicap,bev FROM games WHERE provider_game_id='2'").fetchone()
        def provider_game(pid, stamp, **extra):
            return dict(id=pid, season=2027, homeTeamId=11, homeTeam="Home", awayTeamId=12, awayTeam="Away",
                        startDate=stamp, neutralSite=True, startTimeTbd=False, status="scheduled", **extra)
        rows = [
            {**provider_game(2, issued["start_utc"]), "status": "final", "homePoints": 104, "awayPoints": 60},
            provider_game(3, "2026-11-26T20:00:00Z", tournament="MTE"),
            {**provider_game(4, "2026-11-27T00:00:00Z", tournament="NCAA", gameNotes="NCAA - First Round"),
             "startTimeTbd": True, "awayTeam": "Visitor", "awayTeamId": 2000},
            provider_game(5, "2026-12-01T21:00:00Z", conferenceGame=True,
                          gameNotes="Conference Championship - Semifinal"),
        ]
        clock = lambda: when("2026-11-25T11:00:00Z")
        def transport(method, url, *, params):
            self.assertEqual((method, url, params), ("GET", "https://api.collegebasketballdata.com/games", {"season": 2027}))
            return json.dumps(rows).encode()
        result = hosted.run_update("cbb", data=self.data, store=self.store, transport=transport, clock=clock)
        self.assertEqual((result["checkpoint"], result["source_calls"], result["mode"]), ("LIVE", 1, "daily"))
        self.assertFalse(hosted.run_update("cbb", data=self.data, store=self.store, transport=self.fail, clock=clock)["changed"])
        with connect(path) as db:
            self.assertEqual(official(db), before)
            self.assertEqual(db.execute("SELECT label,sort_order,cutoff_utc FROM checkpoints WHERE code='LIVE'").fetchone(),
                             ("Live", 9990, clock().isoformat()))
            self.assertEqual(db.execute("SELECT home_handicap,bev FROM games WHERE provider_game_id='2'").fetchone(), original_line)
            self.assertGreater(db.execute("SELECT aev FROM games WHERE provider_game_id='2'").fetchone()[0], 0)
            live = snapshot(db, """SELECT school_id,rank,rating,record_text FROM rankings JOIN checkpoints USING(checkpoint_id)
                                    WHERE code='LIVE' ORDER BY school_id""")
            self.assertEqual(live[0][3], "1–1")
            projected, bev = db.execute("SELECT home_handicap,bev FROM games WHERE provider_game_id='3'").fetchone()
            self.assertAlmostEqual(projected, live[1][2] - live[0][2], delta=1)
            self.assertGreater(bev, 0)
            self.assertEqual(db.execute("SELECT date_only,away_division,postseason,ncaa_round FROM games WHERE provider_game_id='4'").fetchone(),
                             (1, "non-d1", 1, "First Round"))
            self.assertEqual(db.execute("""SELECT provider_game_id,tournament,conference_tournament FROM
                game_tournaments JOIN games USING(game_id) ORDER BY game_id""").fetchall(),
                             [("3", "MTE", 0), ("4", "NCAA", 0), ("5", "", 1)])
        release = self.work / "release.sqlite3"
        stats = export_from_archives(self.data, ROOT / "website", release)
        self.assertEqual(stats["stored_pages"], 0)
        self.assert_live_routes(release, projected)
        # A fresh job can reconstruct the same candidate after a failed export or parity gate.
        restored = self.work / "fresh"
        restored.mkdir()
        shutil.copyfile(reference, restored / path.name)
        cached = hosted.run_update("cbb", data=restored, store=self.store, transport=self.fail, clock=clock)
        self.assertEqual(cached["source_calls"], 0)
        self.assertEqual((restored/path.name).read_bytes(), path.read_bytes())

        supplied = self.batch(2027, hosted.basketball_batch(rows, {11: "Home", 12: "Away"}, 2027)["games"])
        monday = "2026-11-30T11:00:00Z"
        for copy in (reference, path):
            update_cbb_archive(copy, games_json=supplied, updated_at=monday)
        with connect(reference) as control, connect(path) as db:
            after = official(db)
            self.assertEqual(after[0][:-1], before[0])
            self.assertEqual(after[2][:-1], before[2])
            self.assertEqual(db.execute("SELECT latest_checkpoint FROM seasons").fetchone(), ("W5",))
            self.assertFalse(db.execute("SELECT 1 FROM checkpoints WHERE code='LIVE'").fetchone())
            sql = """SELECT school_id,rank,rating,record_text FROM rankings JOIN checkpoints USING(checkpoint_id)
                     WHERE code='W5' ORDER BY school_id"""
            self.assertEqual(snapshot(db, sql), snapshot(control, sql))
            self.assertEqual(snapshot(db, sql), live)
            slug, _, cutoff, prepared, _, digest, _, _, raw = after[2][-1]
            self.assertEqual(hashlib.sha256(zlib.decompress(raw)).hexdigest(), digest)
            self.assertIn(b"Dec 01", zlib.decompress(raw))
            self.assertEqual(json.loads(zlib.decompress(after[2][-1][7]))[0]["home"], "Home")
            self.assertEqual((slug, cutoff, prepared), ("2026-11-30T110000Z", when(monday).isoformat(), when(monday).isoformat()))
        update_cbb_archive(path, games_json=supplied, updated_at=monday)
        with connect(path) as db:
            self.assertEqual(official(db), after)

    def assert_live_routes(self, release, projected):
        shutil.copytree(ROOT/"web", self.work/"web", ignore=shutil.ignore_patterns("__pycache__"))
        script = """
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from web.app import create_app
app = create_app(Path(sys.argv[2]), Path(sys.argv[1]))
assert app._db().execute('SELECT count(*) FROM pages').fetchone()[0] == 0
for url in ('/cbb','/cbb/current','/cbb/seasons/2027','/cbb/seasons/2027/progression',
            '/cbb/seasons/2027/weeks/4','/cbb/conferences/acc/2027'):
    status = []
    raw = b''.join(app(dict(PATH_INFO=url, QUERY_STRING='', REQUEST_METHOD='GET'), lambda s,h: status.append(s)))
    assert status == ['200 OK'] and b'.html"' not in raw, (url,status)
    if url in ('/cbb', '/cbb/current'):
        assert b'Visitor' in raw and sys.argv[3].encode() in raw, url
    if url == '/cbb/seasons/2027':
        assert b'/cbb/seasons/2027/weeks/4' in raw and b'/weeks/9990' not in raw
    if url == '/cbb/seasons/2027/progression':
        assert b'Live' in raw and b'progression.json' not in raw
status = []
b''.join(app(dict(PATH_INFO='/api/v1/cbb/rankings/current', QUERY_STRING='', REQUEST_METHOD='GET'), lambda s,h: status.append(s)))
assert status == ['404 Not Found'], status
assert not set(sys.modules).intersection(('cbb','cfb','numpy','requests','web.archive','web.export_db'))
app.close()
"""
        subprocess.run([sys.executable, "-IS", "-c", script, str(self.work), str(release), f"{abs(projected)/100:.2f}"],
                       cwd=self.work, check=True)

    def test_live_buffer_date_only_and_late_arrival_preserve_official_prior(self):
        path = self.archive("cbb", "2026-10-26T10:00:00Z")
        def fixture(pid, tip, **kwargs):
            return dict(provider_game_id=pid, home_team="Home", away_team="Away", neutral_site=True, start_utc=tip, **kwargs)
        update_cbb_archive(path, games_json=self.batch(2027, [fixture(1, "2026-10-30T18:00:00Z")]),
                           updated_at="2026-11-02T11:00:00Z")
        with connect(path) as db:
            saved = official(db)
        batch = self.batch(2027, [
            fixture(1, "2026-10-30T18:00:00Z", home_score=90, away_score=40),
            fixture(2, "2026-11-03T05:00:00Z", home_score=40, away_score=90),
            fixture(3, "2026-11-02T00:00:00Z", date_only=True, home_score=40, away_score=90)])
        for stamp, expected in (("2026-11-03T11:00:00Z", "1–0"), ("2026-11-03T11:00:01Z", "1–2")):
            update_cbb_archive(path, games_json=batch, updated_at=stamp, mode="daily")
            with connect(path) as db:
                self.assertEqual(official(db), saved)
                self.assertEqual(db.execute("""SELECT record_text FROM rankings JOIN checkpoints USING(checkpoint_id)
                                               WHERE code='LIVE' AND school_id=1""").fetchone()[0], expected)

    def test_verified_final_can_enter_live_before_six_hours(self):
        path = self.archive("cbb", "2026-10-26T10:00:00Z")
        opening = dict(provider_game_id=1, home_team="Home", away_team="Away", neutral_site=True,
                       start_utc="2026-10-30T18:00:00Z")
        update_cbb_archive(path, games_json=self.batch(2027, [opening]), updated_at="2026-11-02T11:00:00Z")
        final = dict(opening, provider_game_id=2, start_utc="2026-11-03T08:00:00Z",
                     home_score=80, away_score=65, verified_at="2026-11-03T11:00:00Z")
        update_cbb_archive(path, games_json=self.batch(2027, [final]), updated_at=final["verified_at"], mode="daily")
        with connect(path) as db:
            rows = dict(db.execute("""SELECT code,record_text FROM rankings JOIN checkpoints USING(checkpoint_id)
                WHERE school_id=1"""))
            self.assertEqual(rows, {"W0": "0–0", "W1": "0–0", "LIVE": "1–0"})


class FootballUpdates(HostedCase):
    def test_retained_replay_aligns_swapped_final_periods_and_market_quote(self):
        path = self.archive("cfb", "2026-08-01T00:00:00Z")
        kickoff = "2026-11-20T18:00:00Z"
        with connect(path) as db:
            db.execute("""
                INSERT INTO games(game_id,year,week,home_school_id,away_school_id,home_division,away_division,
                                  neutral_site,start_utc,provider_game_id,home_handicap)
                VALUES (700,2026,12,1,2,'fbs','fbs',1,?,'701',600)
            """, (kickoff,))
            db.commit()
        final = dict(id=701, season=2026, seasonType="regular", week=12, neutralSite=True,
                     homeTeam="Away", awayTeam="Home", homeClassification="fbs", awayClassification="fbs",
                     startTimeTBD=False, startDate=kickoff, completed=True, homePoints=28, awayPoints=17,
                     homeLineScores=[0, 14, 7, 7], awayLineScores=[7, 3, 0, 7])
        day = date(2026, 11, 22)
        acquired = when("2026-11-22T17:00:00Z")
        cycle = hosted.Cycle(self.store, "cfb", 2026, day, acquired, cache_only=True)
        for endpoint, rows, params in (
            ("games", [final], {"year": 2026, "classification": "fbs", "seasonType": "both"}),
            ("lines", [dict(final, lines=[dict(provider="Bovada", spread=-7.5)])],
             {"year": 2026, "seasonType": "both"}),
        ):
            cycle.doc["responses"][endpoint] = dict(url=f"https://api.collegefootballdata.com/{endpoint}",
                                                    params=params, retrieved_at=acquired.isoformat(), body=json.dumps(rows))
        cycle.save()

        with mock.patch("web.archive_football_appeal.grade_appeal", wraps=grade_appeal) as grade:
            result = hosted.run_update("cfb", data=self.data, store=self.store, replay_date=day,
                                       clock=lambda: when("2026-11-23T17:00:00Z"),
                                       transport=self.fail, contest=self.fail)
        self.assertEqual((result["checkpoint"], result["source_calls"], result["graded"]), ("W12", 0, 1))
        grade.assert_called_once()
        self.assertEqual(grade.call_args.kwargs["ends"], ((7, 0), (10, 14), (10, 21), (17, 28)))
        self.assertEqual(grade.call_args.args[3], -6)
        with connect(path) as db:
            self.assertEqual(db.execute("""
                SELECT game_id,home_school_id,away_school_id,home_score,away_score,home_handicap,neutral_site,aev_tier
                FROM games
            """).fetchall(), [(700, 1, 2, 17, 28, 600, 1, "quarter")])
            self.assertEqual(db.execute("""
                SELECT canonical_name,record_text FROM rankings JOIN schools USING(school_id)
                JOIN checkpoints USING(checkpoint_id) WHERE code='W12' ORDER BY school_id
            """).fetchall(), [("Home", "0-1"), ("Away", "1-0")])
            report = json.loads(zlib.decompress(db.execute("SELECT report_json_zlib FROM performance_seasons").fetchone()[0]))
            game, = report["games"]
            self.assertEqual((game["predicted_winner"], game["actual_home_margin"], game["straight_up"],
                              game["market_home_handicap"], game["market_ats"]),
                             ("Away", "-11", "correct", "7.5", "Loss"))
            quote, = json.loads(zlib.decompress(db.execute(
                "SELECT data_zlib FROM performance_blobs WHERE name='market-lines.json'").fetchone()[0]))["observations"]
            self.assertEqual((quote["home"], quote["away"], quote["home_handicap"]), ("Home", "Away", "7.5"))

    def test_swapped_neutral_future_game_negates_contest_pick_and_rejects_non_neutral(self):
        path = self.archive("cfb", "2026-08-01T00:00:00Z")
        with connect(path) as db, db:
            db.execute("""
                INSERT INTO games(game_id,year,week,home_school_id,away_school_id,home_division,away_division,
                                  neutral_site,start_utc,provider_game_id,postseason)
                VALUES (800,2026,16,1,2,'fbs','fbs',1,'2026-12-16T02:00:00Z','801',1)
            """)
        final = dict(id=800, season=2026, seasonType="regular", week=15, neutralSite=True,
                     homeTeam="Home", awayTeam="Away", homeClassification="fbs", awayClassification="fbs",
                     startTimeTBD=False, startDate="2026-12-12T20:00:00Z", completed=True,
                     homePoints=28, awayPoints=14)
        flipped_bowl = dict(id=801, season=2026, seasonType="postseason", week=1, neutralSite=True,
                            homeTeam="Away", awayTeam="Home", homeClassification="fbs", awayClassification="fbs",
                            startTimeTBD=False, startDate="2026-12-16T02:00:00Z", completed=False)
        slate = [{k: flipped_bowl[k] for k in ("id", "season", "seasonType", "week", "homeTeam", "awayTeam")}
                 | {"startDate": flipped_bowl["startDate"], "pick": None}]
        posts = []

        def acquire(method, url, *, params):
            return json.dumps([final, flipped_bowl] if url.endswith("/games") else []).encode()

        def contest(method, url, *, payload=None):
            if method == "POST":
                posts.extend(payload["picks"])
                slate[0]["pick"] = payload["picks"][0]["pick"]
            return json.dumps(slate).encode()

        result = hosted.run_update("cfb", data=self.data, store=self.store,
                                   clock=lambda: when("2026-12-14T13:00:00Z"),
                                   transport=acquire, contest=contest)
        self.assertEqual((result["checkpoint"], result["contest_verified"]), ("W15", 1))
        with connect(path) as db:
            archived_home, archived_away, handicap = db.execute("""
                SELECT h.canonical_name, a.canonical_name, home_handicap FROM games
                JOIN schools h ON home_school_id=h.school_id JOIN schools a ON away_school_id=a.school_id
                WHERE provider_game_id='801'
            """).fetchone()
        self.assertEqual((archived_home, archived_away), ("Home", "Away"))
        self.assertNotEqual(handicap, 0)
        expected_pick = Decimal(-handicap).scaleb(-2)
        self.assertEqual(posts, [{"gameId": 801, "pick": float(expected_pick)}])
        self.assertEqual(Decimal(str(slate[0]["pick"])), expected_pick)

        # Next catch-up day accepts the verified negated pick and skips acquisition.
        catchup = hosted.run_update("cfb", data=self.data, store=self.store,
                                    clock=lambda: when("2026-12-15T13:00:00Z"),
                                    transport=self.fail, contest=contest)
        self.assertEqual((catchup["changed"], catchup["status"]), (False, "no catch-up due"))

        # An un-negated pick on Pick'em is still caught as a conflict.
        slate[0]["pick"] = float(Decimal(handicap).scaleb(-2))
        with self.assertRaisesRegex(StateError, "Conflicting existing contest pick"):
            hosted.run_update("cfb", data=self.data, store=self.store,
                              clock=lambda: when("2026-12-15T13:00:00Z"),
                              transport=self.fail, contest=contest)

        # Zero handicap never emits negative zero; non-neutral or mismatched sides fail closed.
        slate[0]["pick"] = float(expected_pick)
        cycle = SimpleNamespace(year=2026, doc=dict(responses=dict(games=dict(body=json.dumps([flipped_bowl])))))
        with connect(path) as db:
            db.execute("UPDATE games SET home_handicap=0 WHERE provider_game_id='801'")
            self.assertEqual(hosted.contest_candidates(db, cycle)[801]["pick"], "0.00")
            db.execute("UPDATE games SET home_handicap=? WHERE provider_game_id='801'", (handicap,))
            for bad_remote in (dict(flipped_bowl, neutralSite=False), {k: v for k, v in flipped_bowl.items() if k != "neutralSite"},
                               dict(flipped_bowl, homeTeam="Other")):
                bad_cycle = SimpleNamespace(year=2026, doc=dict(responses=dict(games=dict(body=json.dumps([bad_remote])))))
                with self.subTest(bad_remote=bad_remote), self.assertRaisesRegex(StateError, "Contest model sides differ"):
                    hosted.contest_candidates(db, bad_cycle)
            db.execute("UPDATE games SET neutral_site=0 WHERE provider_game_id='801'")
            with self.assertRaisesRegex(StateError, "Contest model sides differ"):
                hosted.contest_candidates(db, cycle)
            with self.assertRaisesRegex(StateError, "Contest model sides differ"):
                hosted.football_catchup_due(db, 2026, when("2026-12-15T13:00:00Z"), contest)

    def test_contest_aligns_neutral_slate_that_kept_original_sides_and_rejects_non_neutral(self):
        clock = lambda: when("2026-12-14T18:00:00Z")
        candidate = dict(id=401874404, season=2026, seasonType="postseason", week=1,
                         homeTeam="North Texas", awayTeam="Buffalo",
                         kickoff="2026-12-16T02:00:00Z", pick="-10.77", neutral=True)
        remote = [dict(id=401874404, season=2026, seasonType="postseason", week=1,
                       homeTeam="Buffalo", awayTeam="North Texas",
                       startDate="2026-12-16T02:00:00Z", pick=None)]
        posted = []

        def contest(method, url, *, payload=None):
            if method == "POST":
                posted.extend(payload["picks"])
                remote[0]["pick"] = payload["picks"][0]["pick"]
            return json.dumps(remote).encode()

        self.assertEqual(hosted_contest.submit(self.store, 2026, "2026-12-14", {401874404: candidate}, contest, clock), 1)
        self.assertEqual(posted, [{"gameId": 401874404, "pick": 10.77}])
        journal = json.loads(self.store.read("state/contest/2026/2026-12-14.json").body)
        self.assertNotIn("neutral", journal["intended"][0])
        self.assertEqual((journal["intended"][0]["homeTeam"], journal["intended"][0]["pick"]), ("Buffalo", "10.77"))

        # Non-neutral mismatch still fails closed with game id and field names.
        with self.assertRaisesRegex(StateError, r"Contest fixture differs from retained source \(401874404: homeTeam, awayTeam\)"):
            hosted_contest.submit(self.store, 2026, "2026-12-15",
                                  {401874404: dict(candidate, neutral=False)}, contest, clock)

    def test_sunday_update_catches_late_final_and_new_contest_games(self):
        path = self.archive("cfb", "2026-08-01T00:00:00Z")
        def fixture(gid, week, kickoff):
            return dict(id=gid, season=2026, seasonType="regular", week=week,
                        homeTeam="Home" if gid % 2 else "Away", awayTeam="Away" if gid % 2 else "Home",
                        homeClassification="fbs", awayClassification="fbs", startDate=kickoff,
                        startTimeTBD=False, completed=False, neutralSite=False)

        saturday = dict(fixture(1, 12, "2026-11-21T18:00:00Z"), completed=True, homePoints=24, awayPoints=14)
        sunday = fixture(2, 12, "2026-11-22T23:00:00Z")
        next_week = fixture(3, 13, "2026-11-28T17:00:00Z")
        rows, slate, posts = [saturday, sunday, next_week], [], []

        def acquire(method, url, *, params):
            return json.dumps(rows if url.endswith("/games") else []).encode()

        def contest(method, url, *, payload=None):
            if method == "POST":
                for pick in payload["picks"]:
                    row = next(r for r in slate if r["id"] == pick["gameId"])
                    self.assertIsNone(row["pick"])
                    row["pick"] = pick["pick"]
                    posts.append(row["id"])
            return json.dumps(slate).encode()

        def run(stamp, source=acquire):
            return hosted.run_update("cfb", data=self.data, store=self.store, clock=lambda: when(stamp),
                                     transport=source, contest=contest)

        slate.append(dict(sunday, pick=None))
        first = run("2026-11-22T17:00:00Z")
        self.assertEqual((first.get("checkpoint"), posts), ("PRESEASON", [2]))
        sunday.update(completed=True, homePoints=20, awayPoints=16)
        monday = run("2026-11-23T13:00:00Z")
        self.assertEqual((monday["checkpoint"], monday["source_calls"], posts), ("W12", 2, [2]))
        with connect(path) as db:
            issued = db.execute("SELECT home_handicap FROM games WHERE provider_game_id='3'").fetchone()[0]
        # The next spread is ready, but CFBD still shows only the previous game.
        self.assertFalse(run("2026-11-24T13:00:00Z", self.fail)["changed"])
        before = path.read_bytes()
        announced = fixture(4, 13, "2026-11-28T20:00:00Z")
        rows.append(announced)
        slate.append(dict(next_week, pick=None))
        slate.append(dict(announced, pick=None))
        self.assertEqual(run("2026-11-25T13:00:00Z")["contest_verified"], 2)
        self.assertEqual((posts, Decimal(str(slate[1]["pick"]))), ([2, 3, 4], Decimal(issued).scaleb(-2)))
        # A failed site promotion leaves the previous archive on the next runner.
        after = path.read_bytes()
        self.assertNotEqual(before, after)
        path.write_bytes(before)
        replay = run("2026-11-25T16:00:00Z", self.fail)
        self.assertEqual((replay["source_calls"], posts, path.read_bytes()), (0, [2, 3, 4], after))
        self.assertFalse(run("2026-11-26T13:00:00Z", self.fail)["changed"])
        slate[1]["pick"] += 1
        with self.assertRaisesRegex(StateError, "Conflicting"):
            run("2026-11-27T13:00:00Z", self.fail)

    def test_kickoff_during_journaling_excludes_only_that_pick(self):
        start = when("2026-12-01T12:00:00Z")
        later = when("2026-12-01T12:01:00Z")
        key = "state/contest/2026/bowl.json"
        picks = {gid: dict(id=gid, season=2026, seasonType="postseason", week=1, homeTeam="H", awayTeam="A",
                           kickoff=tip, pick="-2.50") for gid, tip in
                 ((1, "2026-12-01T12:01:00Z"), (2, "2026-12-02T12:00:00Z"))}
        remote = {gid: dict(p, pick=None) for gid,p in picks.items()}
        def transport(method, url, **args):
            if method == "POST":
                self.assertEqual(args["payload"]["picks"], [{"gameId": 2, "pick": -2.5}])
                self.assertEqual([p["id"] for p in json.loads(self.store.read(key).body)["intended"]], [2])
                remote[2]["pick"] = -2.5
            return json.dumps(list(remote.values())).encode()
        self.assertEqual(hosted_contest.submit(self.store, 2026, "bowl", picks, transport,
                                               lambda: later if self.store.read(key).body else start), 1)

    def test_metered_acquisition_grading_and_exact_contest_receipt(self):
        path = self.archive("cfb", "2026-08-01T00:00:00Z")
        year, day = 2026, "2026-11-22"
        clock = lambda: when(day + "T17:00:00Z")
        def fixture(gid, week, home, away, tip, **extra):
            return dict(id=gid, season=year, seasonType="regular", week=week, neutralSite=False,
                        homeTeam=home, awayTeam=away, homeClassification="fbs", awayClassification="fbs",
                        startTimeTBD=False, startDate=tip, completed=False, **extra)
        final = {**fixture(101, 12, "Home", "Away", "2026-11-20T18:00:00Z"),
                 "completed": True, "homePoints": 55, "awayPoints": 0,
                 "homeLineScores": [14, 17, 17, 7], "awayLineScores": [0, 0, 0, 0]}
        future = fixture(102, 13, "Home", "Away", "2026-11-25T18:00:00Z")
        past = fixture(103, 13, "Away", "Home", "2026-11-22T16:59:59Z")
        src = [final, future, past]
        journal_key = f"state/contest/{year}/{day}.json"
        calls, posts = [], []
        def acquire(method, url, *, params):
            endpoint = url.rsplit("/", 1)[-1]
            self.assertEqual(params["seasonType"], "both")
            with closing(sqlite3.connect(":memory:")) as db:
                db.deserialize(self.store.read(LEDGERS["cfb"]).body)
                self.assertEqual(db.execute("SELECT endpoint,outcome FROM request_audit ORDER BY id DESC").fetchone(),
                                 (endpoint, "started"))
            calls.append(endpoint)
            return json.dumps(src if endpoint == "games" else [dict(final, lines=[
                dict(provider="other", spread=19), dict(provider="Bovada", spread=-7.5)])]).encode()

        remote = [{k: r[k] for k in ("id", "season", "seasonType", "week", "homeTeam", "awayTeam")} | {"pick": None} for r in src]
        def contest(method, url, *, payload=None):
            self.assertEqual(url, hosted_contest.URL)
            if method == "POST":
                self.assertEqual([p["gameId"] for p in payload["picks"]], [102])
                self.assertEqual(json.loads(self.store.read(journal_key).body)["post"], payload["picks"])
                posts.append(payload)
                remote[1]["pick"] = payload["picks"][0]["pick"]
                raise TimeoutError("response lost after acceptance")
            return json.dumps(remote).encode()
        def run():
            return hosted.run_update("cfb", data=self.data, store=self.store, clock=clock, transport=acquire, contest=contest)
        predecessor = path.read_bytes()
        result = run()
        self.assertEqual((result["source_calls"], result["graded"], result["contest_verified"]), (2, 1, 1))
        journal = json.loads(self.store.read(journal_key).body)
        self.assertEqual((journal["status"], journal["readback"][0]["id"]), ("verified", 102))
        with connect(path) as db:
            report = json.loads(zlib.decompress(db.execute("SELECT report_json_zlib FROM performance_seasons").fetchone()[0]))
            self.assertEqual((report["summary"]["game_count"], report["games"][0]["market_home_handicap"]), (1, "-7.5"))
            self.assertEqual({r[0] for r in db.execute("SELECT name FROM performance_blobs")}, {"seasons.csv","market-lines.json"})
            hc = db.execute("SELECT home_handicap FROM games WHERE provider_game_id='102'").fetchone()[0]
            self.assertEqual(Decimal(journal["readback"][0]["pick"]), Decimal(hc).scaleb(-2))
            # The approved held-out quarter reference gives 14.706 drama for this scoring line.
            # Home was favored, and the two pregame ranks were 1 and 2.
            aev, tier, estimated = db.execute("SELECT aev,aev_tier,aev_estimated FROM games "
                                               "WHERE provider_game_id='101'").fetchone()
            self.assertEqual((tier, estimated), ("quarter", 1))
            self.assertAlmostEqual(aev / 10000, 14.7059778 + 3 * math.exp(-.01), places=3)
        data = path.read_bytes()
        self.assertFalse(run()["changed"])
        self.assertEqual((calls, len(posts), path.read_bytes() == data), (["games", "lines"], 1, True))

        # The website gate failed on Sunday. Recover the same archive on a later day
        # without touching either provider, the request ledger, or the verified contest journal.
        path.write_bytes(predecessor)
        ledger = self.store.read(LEDGERS["cfb"])
        receipt = self.store.read(journal_key)
        def replay(day):
            return hosted.run_update("cfb", data=self.data, store=self.store, replay_date=day,
                                     clock=lambda: when("2026-11-30T17:00:00Z"), transport=self.fail, contest=self.fail)
        with self.assertRaisesRegex(StateError, "complete retained"):
            replay(date(2026, 11, 29))
        self.assertEqual(path.read_bytes(), predecessor)
        recovered = replay(date(2026, 11, 22))
        self.assertEqual((recovered["cycle"], recovered["source_calls"], path.read_bytes() == data),
                         ("2026-11-22", 0, True))
        self.assertEqual((self.store.read(LEDGERS["cfb"]), self.store.read(journal_key)), (ledger, receipt))

    def test_conflicting_or_unconfirmed_attempt_across_cycles_never_reposts(self):
        clock = lambda: when("2026-12-01T12:00:00Z")
        pick = dict(id=1, season=2026, seasonType="postseason", week=1, homeTeam="A", awayTeam="B",
                    kickoff="2026-12-20T18:00:00Z", pick="-3.50")
        remote = dict(pick, pick=None)
        writes = []
        def contest(method, url, **kwargs):
            if method == "POST":
                writes.append(kwargs)
                raise TimeoutError()
            return json.dumps([remote]).encode()
        def send(cycle):
            return hosted_contest.submit(self.store, 2026, cycle, {1: pick}, contest, clock)
        for cycle in ("monday", "thursday"):
            with self.assertRaisesRegex(StateError, "readback"):
                send(cycle)
        self.assertEqual(len(writes), 1)
        remote["pick"] = -3.5
        self.assertEqual(send("thursday"), 1)
        self.assertEqual(len(writes), 1)
        remote["pick"] = -3.51
        with self.assertRaisesRegex(StateError, "Conflicting"):
            send("next")
        self.assertEqual(len(writes), 1)


class RequestSafety(HostedCase):
    def test_timer_claims_one_run_per_sport_and_eastern_day(self):
        day = date(2026, 11, 30)
        self.assertEqual(hosted.claim_timer(self.store, "cbb", day, "501"), "501")
        self.assertEqual(hosted.claim_timer(self.store, "cbb", day, "502"), "501")
        self.assertEqual(hosted.claim_timer(self.store, "cbb", day, "501"), "501")
        self.assertEqual(hosted.claim_timer(self.store, "cfb", day, "502"), "502")
        self.assertEqual(hosted.claim_timer(self.store, "cbb", date(2026, 12, 1), "503"), "503")

    def test_timer_probe_stale_and_duplicate_dispatches_at_cli(self):
        self.archive("cbb", "2026-10-26T10:00:00Z")
        self.archive("cfb", "2026-08-01T00:00:00Z")
        archives.seed_archives(self.store, self.data)
        out = self.work / "output"
        args = ["--state-dir", str(self.store.path.parent), "--data", str(self.work / "runner"),
                "--sport", "cbb", "--timer-date"]
        with (mock.patch.object(hosted, "utcnow", return_value=when("2026-11-30T11:00:00Z")),
              mock.patch.object(hosted, "http_transport", side_effect=AssertionError("unexpected transport")),
              mock.patch.dict(os.environ, GITHUB_RUN_ID="201", GITHUB_OUTPUT=str(out), CFBD_PRED_API="unused"),
              redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO())):
            self.assertEqual(hosted.main([*args, "2026-11-30", "--dry-run"]), 0)
            self.assertIn("would acquire", out.read_text())
            self.assertIn("timer_handled=true", out.read_text())
            claim_key = "state/timers/cbb/2026-11-30.json"
            self.assertIsNone(self.store.read(claim_key).body)
            self.assertEqual(hosted.main([*args, "2026-11-29"]), 1)
            self.assertIsNone(self.store.read("state/timers/cbb/2026-11-29.json").body)
            hosted.claim_timer(self.store, "cbb", date(2026, 11, 30), "199")
            out.write_text("")
            with mock.patch.object(archives, "download_archives", side_effect=AssertionError("duplicate download")):
                self.assertEqual(hosted.main([*args, "2026-11-30"]), 0)
            self.assertIn('"owner_run_id":"199"', out.read_text())
            self.assertNotIn("timer_handled=true", out.read_text())
            self.assertIsNone(self.store.read("state/quota/2026-11.json").body)

    def test_timer_monitor_requires_a_handled_and_successful_live_run(self):
        day = "2026-11-30"
        title = "Google timer cbb " + day
        def run(identity, name, conclusion):
            return dict(id=identity, html_url=f"run/{identity}", display_title=name, status="completed", conclusion=conclusion)
        runs = [run(1, "Timer probe cbb example", "success"), run(2, title, "failure"), run(3, title, "success")]
        def pages(path, **params):
            if path.endswith("/runs"):
                self.assertEqual(params["event"], "workflow_dispatch")
                return [{"workflow_runs": runs}]
            handled = path.endswith("/4/jobs")
            return [{"jobs": [{"steps": [{"name": "Confirm timer handled", "conclusion": "success" if handled else "skipped"}]}]}]
        with mock.patch.object(freshness, "pages", side_effect=pages):
            self.assertFalse(freshness.completed_runs(title, day)[0])
            runs.append(run(4, title, "success"))
            self.assertEqual(freshness.completed_runs(title, day), (True, "run/4"))
            self.assertFalse(freshness.completed_runs("Google timer cfb " + day, day)[0])
        self.assertEqual(freshness.last_deadline(when("2026-12-01T06:30:00Z")), date(2026, 11, 30))
        for month in range(1, 13):
            d = date(2026, month, 10)
            expected = [sport for sport in ("cbb", "cfb") if hosted.cycle_mode(sport, d, "auto", False)]
            self.assertEqual(freshness.due_sports(d), expected)

    def test_publisher_downloads_exact_generations_and_rejects_a_corrupt_pair(self):
        remote = self.work / "remote"
        remote.mkdir()
        entries = {}
        for index, sport in enumerate(archives.SPORTS):
            generation = 9007199254740993 + index
            body = f"private fixture {sport}".encode()
            (remote / f"{archives.name(sport)}#{generation}").write_bytes(body)
            entries[sport] = dict(generation=generation, sha256=hashlib.sha256(body).hexdigest())
        (remote / "release.json").write_text(json.dumps({"archives": entries}))
        fake = self.work / "gcloud"
        fake.write_text('#!/usr/bin/env bash\nset -eu\ntest "$1 $2" = "storage cp"\ncp "$MOCK_REMOTE/${3##*/}" "$4"\n')
        fake.chmod(0o700)
        out = self.work / "outputs"
        env = {**os.environ, "PATH": str(self.work) + os.pathsep + os.environ["PATH"], "MOCK_REMOTE": str(remote),
               "GITHUB_OUTPUT": str(out), "EXPECTED_ARCHIVE_PAIR": "9007199254740993-9007199254740994"}
        cmd = ["bash", str(ROOT / "scripts/download_release_archives.sh")]
        subprocess.run(cmd, cwd=self.work, env=env, check=True)
        self.assertEqual(out.read_text().strip(), "archive_pair=" + env["EXPECTED_ARCHIVE_PAIR"])
        before = [(self.data/archives.name(s)).read_bytes() for s in archives.SPORTS]
        (remote / "cbb-archive.sqlite3#9007199254740994").write_bytes(b"bad")
        self.assertNotEqual(subprocess.run(cmd, cwd=self.work, env=env, capture_output=True).returncode, 0)
        self.assertEqual([(self.data/archives.name(s)).read_bytes() for s in archives.SPORTS], before)

    def test_seed_download_and_recover_verified_pair_after_interrupted_upload(self):
        for sport, stamp in (("cbb", "2026-10-26T10:00:00Z"), ("cfb", "2026-08-01T00:00:00Z")):
            self.archive(sport, stamp)
        self.assertEqual(archives.seed_archives(self.store, self.data), "1-1")
        self.assertEqual(archives.seed_archives(self.store, self.data), "1-1")
        dest = self.work / "downloaded"
        manifest = archives.download_archives(self.store, dest)
        for sport in archives.SPORTS:
            with connect(dest / archives.name(sport)) as db:
                db.execute("INSERT INTO meta VALUES ('fixture','verified')")
                db.commit()
        manifest["candidates"] = {s: hashlib.sha256((dest/archives.name(s)).read_bytes()).hexdigest()
                                  for s in archives.SPORTS}
        write = self.store.write
        def interrupted(key, body, gen):
            if key == archives.archive_key("cbb"):
                raise TimeoutError()
            return write(key, body, gen)
        with mock.patch.object(self.store, "write", side_effect=interrupted), self.assertRaises(TimeoutError):
            archives.upload_archives(self.store, dest, manifest)
        with self.assertRaisesRegex(StateError, "pending"):
            archives.download_archives(self.store, dest)
        new = archives.download_archives(self.store, dest, resume=True)
        self.assertTrue(new["recovered"])
        self.assertEqual({s: e["generation"] for s,e in new["archives"].items()}, {"cfb": 2, "cbb": 2})
        self.assertEqual({s: e["sha256"] for s,e in new["archives"].items()}, manifest["candidates"])
        with self.assertRaisesRegex(StateError, "generation"):
            archives.upload_archives(self.store, dest, manifest)
        with self.assertRaisesRegex(StateError, "different contents"):
            archives.seed_archives(self.store, self.data)
        with self.assertRaisesRegex(StateError, "changed after staging"):
            archives.upload_archives(self.store, self.data, dict(new, candidates=manifest["candidates"]))

    def test_interrupted_acquisition_is_never_reissued(self):
        self.archive("cbb", "2026-10-26T10:00:00Z")
        clock = lambda: when("2026-11-25T11:00:00Z")
        def timeout(*args, **kwargs):
            raise TimeoutError()
        with self.assertRaises(MeteredRequestFailed):
            hosted.run_update("cbb", data=self.data, store=self.store, clock=clock, transport=timeout)
        with self.assertRaisesRegex(StateError, "unresolved attempt"):
            hosted.run_update("cbb", data=self.data, store=self.store, clock=clock, transport=self.fail)

    def test_account_and_run_caps_and_generation_conflicts(self):
        clock = lambda: when("2026-12-02T12:00:00Z")
        football = HostedMeter(self.store, self.work, "cfb", clock)
        for _ in range(3):
            football.execute("games", 2026, lambda: None)
        with self.assertRaises(RequestBudgetExhausted):
            football.execute("lines", 2026, self.fail)
        # Spend the remaining shared allowance in the historical football seed.
        with connect(self.ledger) as db:
            db.executemany("""INSERT INTO request_audit(requested_at,month,category,endpoint,season,outcome,budget_impact)
                              VALUES ('old','2026-12','historical','games',2026,'failed',1)""", [()] * 2999)
            db.commit()
        with self.assertRaisesRegex(StateError, "already exists"):
            seed_ledger(self.store, self.ledger, "cfb")
        seed_ledger(self.store, self.ledger, "cfb", force=True)
        basketball = HostedMeter(self.store, self.work, "cbb", clock)
        with self.assertRaises(MeteredRequestFailed):
            basketball.execute("games", 2027, lambda: 1/0)
        with self.assertRaises(RequestBudgetExhausted):
            football.execute("games", 2026, self.fail)
        with self.assertRaisesRegex(RequestBudgetExhausted, "monthly"):
            basketball.execute("games", 2027, self.fail)
        # Simulate two writers reading the same generation before either reserves its transport.
        other = self.work/"concurrent"
        other.mkdir()
        january = lambda: when("2027-01-09T12:00:00Z")
        stale = HostedMeter(self.store, other, "cbb", january)
        basketball = HostedMeter(self.store, self.work, "cbb", january)
        basketball.execute("games", 2027, lambda: b"[]")
        with self.assertRaisesRegex(StateError, "generation"):
            stale.execute("games", 2027, self.fail)

    def test_gcs_conditional_upload_and_pinned_media_read(self):
        session = mock.Mock()
        backend = GcsStore("gs://sportsrank-private-inputs", session)
        session.get.return_value = mock.Mock(status_code=200, headers={"x-goog-generation": "123"}, content=b"before")
        self.assertEqual(backend.read("state/test").generation, 123)
        self.assertTrue(session.get.call_args.args[0].endswith("state%2Ftest"))
        session.post.return_value = mock.Mock(status_code=412)
        with self.assertRaisesRegex(StateError, "generation"):
            backend.write("state/test", b"next", 123)
        self.assertEqual(session.post.call_args.kwargs["params"]["ifGenerationMatch"], 123)
        session.get.return_value.status_code = 404
        self.assertEqual(backend.read("state/new").generation, 0)

    def test_cadence_and_dry_run_without_source_or_contest_traffic(self):
        self.assertIsNone(hosted.cycle_mode("cbb", date(2027,5,1), "auto", False))
        self.assertEqual(hosted.cycle_mode("cfb", date(2026,11,26), "auto", False), "catchup")
        self.assertIsNone(hosted.cycle_mode("cfb", date(2027,3,1), "auto", False))
        for day in (date(2026,9,6), date(2026,11,29), date(2026,12,6), date(2026,12,17), date(2027,1,4)):
            self.assertEqual(hosted.cycle_mode("cfb", day, "auto", False), "weekly", day)
        self.assertEqual(hosted.cycle_mode("cbb", date(2026,11,23), "auto", False), "monday")
        path = self.archive("cfb", "2026-08-01T00:00:00Z")
        initial = path.read_bytes()
        result = hosted.run_update("cfb", data=self.data, store=self.store, clock=lambda: when("2026-11-22T17:00:00Z"),
                                   dry_run=True, force=True, transport=self.fail, contest=self.fail)
        self.assertEqual((result["status"], path.read_bytes()), ("would acquire", initial))

    def test_cli_errors_and_outputs_exclude_credentials_and_raw_payloads(self):
        secret = "test-bearer-not-for-output"
        output, stdout, stderr = self.work/"output", io.StringIO(), io.StringIO()
        with (mock.patch.dict(os.environ, CFBD_API=secret, CFBD_PRED_API=secret, GITHUB_OUTPUT=str(output)),
              mock.patch.object(hosted, "prepare_updates", side_effect=ValueError(secret)),
              redirect_stdout(stdout), redirect_stderr(stderr)):
            self.assertEqual(hosted.main(["--state-dir", str(self.work/"state")]), 1)
        self.assertNotIn(secret, stdout.getvalue() + stderr.getvalue())
        with mock.patch.dict(os.environ, GITHUB_OUTPUT=str(output)), redirect_stdout(stdout):
            self.assertEqual(hosted.main(["--state-dir", str(self.work/"state"), "--seed-ledger", str(self.ledger)]), 0)
        self.assertEqual(output.read_text().splitlines()[0], "changed=false")
        self.assertEqual(json.loads(output.read_text().split("summary=")[1])["status"], "ledger seeded")

    def test_workflows_parse_and_bind_the_verified_archive_pair(self):
        # Ubuntu's system YAML parser, independent of the locked application environment.
        workflows = ROOT / ".github/workflows"
        paths = [str(workflows/n) for n in ("hosted-live-updates.yml", "firebase-hosting-publish.yml",
                                            "cloud-run-staging.yml", "portable-checks.yml")]
        if Path("/usr/bin/python3").is_file() and subprocess.run(
                ["/usr/bin/python3", "-c", "import yaml"], capture_output=True).returncode == 0:
            parse = ["/usr/bin/python3", "-c",
                     "import sys,json,yaml; print(json.dumps([yaml.load(open(p),Loader=yaml.BaseLoader) for p in sys.argv[1:]]))"]
        elif shutil.which("ruby"):
            parse = ["ruby", "-ryaml", "-rjson", "-e",
                     "puts JSON.generate(ARGV.map { |p| d=YAML.load_file(p); d['on'] ||= d.delete(true); d })"]
        else:
            parse = ["node", "-e", "console.log(JSON.stringify(process.argv.slice(1).map(p=>require('yaml').parse(require('fs').readFileSync(p,'utf8')))))"]
        update, publish, staging, portable, relay, monitor = json.loads(subprocess.check_output([
            *parse, *paths, str(ROOT/"ops/scheduler/dispatch.yaml"), str(workflows/"check-hosted-timers.yml")], cwd=ROOT))
        self.assertEqual(update["on"]["schedule"], [
            {"cron": "0 11 * 1-4,11-12 *"},
            {"cron": "0 12 * 1,8-12 0", "timezone": "America/New_York"},
            {"cron": "0 8 * 1,8-12 1-6", "timezone": "America/New_York"},
        ])
        timers = [(sport, cron, zone) for _, sport, cron, zone in cloud_jobs.schedules()]
        self.assertEqual(timers, [(sport, entry["cron"], entry.get("timezone", "Etc/UTC"))
                                  for sport, entry in zip(("cbb", "cfb", "cfb"), update["on"]["schedule"])])
        self.assertEqual(update["concurrency"], {"group": "sportsrank-live-update", "queue": "max"})
        self.assertIn("inputs.dry_run && inputs.timer_date && format('Timer probe", update["run-name"])
        self.assertIn("vars.SPORTSRANK_TIMER_SOURCE != 'gcp'", update["jobs"]["update"]["if"])
        self.assertIn("vars.SPORTSRANK_TIMER_SOURCE == 'gcp'", update["jobs"]["update"]["if"])
        dispatch = next(step["dispatch"] for step in relay["main"]["steps"] if "dispatch" in step)["args"]
        self.assertEqual(dispatch["url"], "https://api.github.com/repos/arkar16/sportsrank/actions/workflows/hosted-live-updates.yml/dispatches")
        self.assertEqual(dispatch["body"]["ref"], "main")
        self.assertEqual(set(dispatch["body"]["inputs"]), {"sport", "timer_date", "timer_probe", "dry_run"})
        self.assertEqual(monitor["permissions"], {"actions": "read", "contents": "read"})
        self.assertEqual(update["permissions"], {"contents": "read"})
        self.assertEqual(update["jobs"]["publish"]["with"]["archive_pair"], "${{ needs.update.outputs.archive_pair }}")
        self.assertEqual(publish["on"]["workflow_call"]["inputs"]["ref"]["default"], "main")
        checks = "\n".join(s.get("run", "") for s in update["jobs"]["update"]["steps"])
        self.assertLess(checks.index("scripts.verified_web_release"), checks.index("--upload-archives"))
        self.assertNotIn("git push", checks)
        gates = (ROOT / "scripts/verify_private_release.sh").read_text()
        self.assertIn("84341", gates)
        self.assertIn("verify_web_parity.py", gates)
        self.assertIn("unittest discover", gates)
        for workflow, job in ((publish, "publish"), (staging, "deploy-staging")):
            steps = str(workflow["jobs"][job]["steps"])
            self.assertLess(steps.index("google-github-actions/auth@"), steps.index("download_release_archives.sh"))
            self.assertLess(steps.index("download_release_archives.sh"), steps.index("verify_private_release.sh"))
            self.assertLess(steps.index("verify_private_release.sh"), steps.index("docker push"))
        public = str(portable["jobs"]["checks"]["steps"])
        self.assertIn("-m scripts.run_tests --shard", public)
        self.assertIn("test_frozen_legacy_manifest", str(portable["jobs"]["public-assets"]["steps"]))
        self.assertNotIn("google-github-actions/auth", public)

    def test_quiet_single_sport_cfb_check_performs_zero_cbb_archive_reads(self):
        self.archive("cfb", "2026-08-01T00:00:00Z")
        self.archive("cbb", "2026-10-26T10:00:00Z")
        archives.seed_archives(self.store, self.data)
        runner_data = self.work / "runner-quiet"
        manifest_path = self.work / "archives-quiet.json"
        read_keys = []
        orig_read = self.store.read

        def spy_read(key):
            read_keys.append(key)
            return orig_read(key)

        args = SimpleNamespace(
            sport="cfb", mode="auto", force=False, dry_run=False, replay_date=None,
            timer_date=None, no_contest=True, data=runner_data, archive_manifest=manifest_path,
        )
        with (mock.patch.object(self.store, "read", side_effect=spy_read),
              mock.patch.object(hosted, "utcnow", return_value=when("2026-11-24T13:00:00Z"))):
            result = hosted.prepare_updates(args, self.store)

        self.assertFalse(result["changed"])
        self.assertIn(archives.archive_key("cfb"), read_keys)
        self.assertNotIn(archives.archive_key("cbb"), read_keys)
        self.assertTrue((runner_data / archives.name("cfb")).is_file())
        self.assertFalse((runner_data / archives.name("cbb")).exists())
        self.assertFalse(manifest_path.exists())

    def test_changed_single_sport_cfb_update_lazily_fetches_pinned_cbb_archive(self):
        self.archive("cfb", "2026-08-01T00:00:00Z")
        self.archive("cbb", "2026-10-26T10:00:00Z")
        archives.seed_archives(self.store, self.data)
        runner_data = self.work / "runner-changed"
        manifest_path = self.work / "archives-changed.json"
        read_keys = []
        orig_read = self.store.read

        def spy_read(key):
            read_keys.append(key)
            return orig_read(key)

        games_payload = [
            dict(id=101, season=2026, seasonType="regular", week=1, neutralSite=False,
                 homeTeam="Home", awayTeam="Away", homeClassification="fbs", awayClassification="fbs",
                 startTimeTBD=False, startDate="2026-09-05T18:00:00Z", completed=True,
                 homePoints=28, awayPoints=14),
        ]

        def transport(method, url, *, params=None, payload=None):
            return json.dumps(games_payload if url.endswith("/games") else []).encode()

        args = SimpleNamespace(
            sport="cfb", mode="auto", force=False, dry_run=False, replay_date=None,
            timer_date=None, no_contest=True, data=runner_data, archive_manifest=manifest_path,
        )
        with (mock.patch.object(self.store, "read", side_effect=spy_read),
              mock.patch.object(hosted, "utcnow", return_value=when("2026-11-22T17:00:00Z")),
              mock.patch.object(hosted, "http_transport", return_value=transport)):
            result = hosted.prepare_updates(args, self.store)

        self.assertTrue(result["changed"])
        self.assertIn(archives.archive_key("cfb"), read_keys)
        self.assertIn(archives.archive_key("cbb"), read_keys)
        self.assertLess(read_keys.index(archives.archive_key("cfb")), read_keys.index(archives.archive_key("cbb")))
        self.assertTrue((runner_data / archives.name("cbb")).is_file())
        self.assertTrue(manifest_path.is_file())
        manifest = json.loads(manifest_path.read_text())
        self.assertEqual(manifest["candidates"]["cbb"], manifest["archives"]["cbb"]["sha256"])
        self.assertEqual(archives.upload_archives(self.store, runner_data, manifest), "2-1")

    def test_ensure_archives_pins_generation_and_sha256_and_resume_recovers_both(self):
        self.archive("cfb", "2026-08-01T00:00:00Z")
        self.archive("cbb", "2026-10-26T10:00:00Z")
        archives.seed_archives(self.store, self.data)
        dest = self.work / "ensure"
        manifest = archives.download_archives(self.store, dest, sports=("cfb",))
        self.assertFalse((dest / archives.name("cbb")).exists())

        # Fetch missing cbb archive pinned to manifest.
        archives.ensure_archives(self.store, dest, manifest, sports=("cbb",))
        self.assertTrue((dest / archives.name("cbb")).is_file())

        # Re-checking when matching sha256 already exists on disk does not read store.
        with mock.patch.object(self.store, "read", side_effect=AssertionError("unexpected store read")):
            archives.ensure_archives(self.store, dest, manifest, sports=("cbb",))

        # Generation or sha256 mismatch in store fails closed.
        (dest / archives.name("cbb")).unlink()
        bad_gen = json.loads(json.dumps(manifest))
        bad_gen["archives"]["cbb"]["generation"] += 1
        with self.assertRaisesRegex(StateError, "published release"):
            archives.ensure_archives(self.store, dest, bad_gen, sports=("cbb",))

        bad_sha = json.loads(json.dumps(manifest))
        bad_sha["archives"]["cbb"]["sha256"] = "0" * 64
        with self.assertRaisesRegex(StateError, "published release"):
            archives.ensure_archives(self.store, dest, bad_sha, sports=("cbb",))

        # Interrupted promotion recovery downloads both sports even if only one was requested.
        archives.ensure_archives(self.store, dest, manifest, sports=("cbb",))
        with connect(dest / archives.name("cbb")) as db, db:
            db.execute("INSERT INTO meta VALUES ('fixture', 'resumed')")
        manifest["candidates"] = {
            s: archives.digest((dest / archives.name(s)).read_bytes()) for s in archives.SPORTS
        }
        orig_write = self.store.write

        def interrupt_cbb(key, body, gen):
            if key == archives.archive_key("cbb"):
                raise TimeoutError()
            return orig_write(key, body, gen)

        with mock.patch.object(self.store, "write", side_effect=interrupt_cbb), self.assertRaises(TimeoutError):
            archives.upload_archives(self.store, dest, manifest)

        dest_resume = self.work / "resumed-single"
        recovered = archives.download_archives(self.store, dest_resume, resume=True, sports=("cfb",))
        self.assertTrue(recovered["recovered"])
        for sport in archives.SPORTS:
            self.assertTrue((dest_resume / archives.name(sport)).is_file())
            self.assertEqual(
                archives.digest((dest_resume / archives.name(sport)).read_bytes()),
                recovered["archives"][sport]["sha256"],
            )
