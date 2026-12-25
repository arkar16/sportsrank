"""Title Audit and Dead Heat read CORS's uncertainty without changing a rating."""

from dataclasses import fields, replace
import json
import math
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from lxml import html
import numpy as np

from cfb import cors_v1, uncertainty
from cfb.cors_v1 import SeasonInput, replay_seasons
from cfb.uncertainty import (
    CALIBRATED_SCALE, CALIBRATED_SCALE_RANGE, FIXED_NOISE_SCALE, PRESEASON_WEEK, calibrate, draw_rank_probabilities,
    rank_probabilities_at,
    iter_posteriors, pack_posterior_snapshot, pairwise_strength_vs_game, unpack_posterior_snapshot,
)
from cfb.win_probability import win_probability
from tests.archive_site import ROOT, private_archive
from tests.test_old_money import synthetic_seasons
from web import title_audit_index as index
from web.legacy import PUBLIC_ORIGIN
from web.render_title_audit import render_dead_heat, render_title_audit
from web.schema import connect_readonly, init_database

TOLERANCE = 1e-9
PANEL_KEYS = {"key", "category", "label", "headline", "verdict", "href", "accent", "card_text"}
EVIL = '<img src=x onerror=alert(1)> & "H"'
# Synthetic teams borrow real slugs, so 2002-2004 include claimed and unclaimed seasons.
SLUGS = {"Team A": "ohio-state", "Team B": "lsu", "Team C": "usc", "Team D": "auburn", "Team E": "texas", EVIL: "evil"}


def seasons_with_hostile_name():
    def rename(name):
        return EVIL if name == "Team H" else name

    return [replace(
        s, members=tuple((rename(name), conference) for name, conference in s.members),
        completed_games=tuple(replace(g, home_team=rename(g.home_team), away_team=rename(g.away_team))
                              for g in s.completed_games))
        for s in synthetic_seasons()]


def serving_database(seasons):
    """The published tables these pages read, filled from the official replay."""
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    init_database(con)
    con.execute("INSERT INTO sports(sport_id,slug,name,classification,current_season) VALUES (1,'cfb','College football','FBS',?)",
                (seasons[-1].year,))
    ids = {}
    for name in sorted({name for s in seasons for name, _ in s.members}):
        slug = SLUGS.get(name, name.lower().replace(" ", "-"))
        ids[name] = con.execute("INSERT INTO programs(sport_id,slug,canonical_name) VALUES (1,?,?)", (slug, name)).lastrowid
    for season, replay in zip(seasons, replay_seasons(seasons)[0]):
        latest = "FINAL" if season.is_final else f"W{replay.max_completed_week}"
        season_id = con.execute(
            "INSERT INTO seasons(sport_id,year,label,is_final,latest_checkpoint) VALUES (1,?,?,?,?)",
            (season.year, str(season.year), season.is_final, latest)).lastrowid
        tables = {"PRESEASON": replay.preseason, **{f"W{w}": rows for w, rows in replay.weekly_rankings.items()}}
        if replay.final_ranking:
            tables["FINAL"] = replay.final_ranking
        for order, (code, rows) in enumerate(tables.items()):
            checkpoint = con.execute("INSERT INTO checkpoints(season_id,code,label,sort_order) VALUES (?,?,?,?)",
                                     (season_id, code, code.title(), order)).lastrowid
            con.executemany(
                "INSERT INTO rankings(checkpoint_id,program_id,rank,rating,rating_num,record_text) VALUES (?,?,?,?,?,?)",
                [(checkpoint, ids[r["school"]], r["rank"], r["cors"], float(r["cors"]), r["record"]) for r in rows])
        con.executemany("INSERT INTO season_records_summary VALUES (1,?,?,?,?,?,?,'East',6,5,0,NULL,NULL,NULL)", [
            (season.year, ids[r["school"]], season.is_final, r["rank"], float(r["cors"]), r["record"]) for r in tables[latest]])
    con.commit()
    return con


def random_covariance(k, seed=5):
    root = np.random.default_rng(seed).standard_normal((k, k)) * 0.4
    return root @ root.T + 20 * np.eye(k)


def page(text):
    return html.fromstring(text)


class ReplayParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.seasons = synthetic_seasons()
        cls.official, _ = replay_seasons(cls.seasons)
        cls.recorded = list(iter_posteriors(cls.seasons, weekly_years=[s.year for s in cls.seasons]))

    def test_the_recorded_replay_is_the_official_replay(self):
        for official, (recorded, _) in zip(self.official, self.recorded, strict=True):
            for field in fields(official):
                self.assertEqual(getattr(recorded, field.name), getattr(official, field.name), field.name)

    def test_snapshots_match_unrounded_ratings_and_uncertainty(self):
        """Stop the official replay after each week. Its carryover state then holds that week's exact ratings."""
        compared = 0
        for position, (_, snapshots) in enumerate(self.recorded):
            season = self.seasons[position]
            for week, snapshot in snapshots.items():
                games = tuple(g for g in season.completed_games if g.week <= week)
                if week not in {g.week for g in games}:
                    continue
                stopped, state = replay_seasons([*self.seasons[:position], replace(season, completed_games=games)])
                self.assertEqual(snapshot.teams, tuple(sorted(name for name, _ in season.members)))
                for i, team in enumerate(snapshot.teams):
                    self.assertLess(abs(snapshot.mu[i] - state.prev_fast[team]), TOLERANCE)
                    self.assertLess(abs(math.sqrt(snapshot.cov[i, i]) - stopped[-1].final_uncertainty[team]), TOLERANCE)
                    compared += 1
        self.assertGreater(compared, 180)

    def test_covariance_is_symmetric_and_positive(self):
        for _, snapshots in self.recorded:
            for snapshot in snapshots.values():
                np.testing.assert_allclose(snapshot.cov, snapshot.cov.T, atol=TOLERANCE)
                self.assertGreater(np.linalg.eigvalsh(snapshot.cov).min(), 0)

    def test_an_idle_week_only_adds_variance(self):
        for _, snapshots in self.recorded:
            np.testing.assert_allclose(snapshots[4].mu, snapshots[3].mu, atol=TOLERANCE)
            np.testing.assert_allclose(snapshots[4].cov - snapshots[3].cov,
                                       cors_v1.SIGMA_WK ** 2 * np.eye(len(snapshots[4].teams)), atol=TOLERANCE)

    def test_preseason_teams_are_independent(self):
        for season, (_, snapshots) in zip(self.seasons, self.recorded):
            before = snapshots[PRESEASON_WEEK]
            np.testing.assert_array_equal(before.cov, np.diag(np.diag(before.cov)))
            stopped, _ = replay_seasons([s if s.year < season.year else replace(s, completed_games=())
                                         for s in self.seasons if s.year <= season.year])
            for i, team in enumerate(before.teams):
                self.assertLess(abs(math.sqrt(before.cov[i, i]) - stopped[-1].final_uncertainty[team]), TOLERANCE)

    def test_a_season_that_starts_late_or_has_no_games(self):
        last = self.seasons[-1]
        late = replace(last, completed_games=tuple(g for g in last.completed_games if g.week >= 3))
        *_, (_, snapshots) = iter_posteriors([*self.seasons[:-1], late], weekly_years=[last.year])
        rise = np.diag(snapshots[2].cov) - np.diag(snapshots[PRESEASON_WEEK].cov)
        np.testing.assert_allclose(rise, 2 * cors_v1.SIGMA_WK ** 2, atol=TOLERANCE)
        *_, (replay, snapshots) = iter_posteriors([*self.seasons[:-1], replace(last, completed_games=())],
                                                  weekly_years=[last.year])
        self.assertEqual(sorted(snapshots), [PRESEASON_WEEK, 0])
        for snapshot in snapshots.values():
            for i, team in enumerate(snapshot.teams):
                self.assertAlmostEqual(math.sqrt(snapshot.cov[i, i]), replay.final_uncertainty[team], delta=TOLERANCE)

    def test_only_the_last_week_is_kept_by_default(self):
        for replay, snapshots in iter_posteriors(self.seasons):
            self.assertEqual(list(snapshots), [replay.max_completed_week])

    def test_the_model_module_is_not_patched(self):
        fit, rows = cors_v1._fit_week, cors_v1._build_ranking_rows
        for _ in iter_posteriors(self.seasons):
            self.assertIs(cors_v1._fit_week, fit)
            self.assertIs(cors_v1._build_ranking_rows, rows)


class SamplingTests(unittest.TestCase):
    def test_draws_repeat_exactly_and_share_one_credit(self):
        mu, cov = np.linspace(20, -20, 30), random_covariance(30)
        first, again = (draw_rank_probabilities(mu, cov, scale=0.8, seed=11) for _ in range(2))
        for field in fields(first):
            np.testing.assert_array_equal(getattr(first, field.name), getattr(again, field.name))
        self.assertAlmostEqual(first.p_first.sum(), 1.0, places=12)
        self.assertTrue((first.rank_p10 <= first.rank_p50).all() and (first.rank_p50 <= first.rank_p90).all())
        self.assertGreaterEqual(first.rank_p10.min(), 1)
        self.assertLessEqual(first.rank_p90.max(), 30)
        other = draw_rank_probabilities(mu, cov, scale=0.8, seed=12)
        self.assertFalse(np.array_equal(first.p_first, other.p_first))
        np.testing.assert_allclose(first.p_first, other.p_first, atol=0.02)

    def test_batches_do_not_change_the_draws(self):
        mu, cov = np.linspace(8, -8, 12), random_covariance(12)
        for scale, shared in zip((0.0, 0.81, 1.0), rank_probabilities_at(mu, cov, (0.0, 0.81, 1.0), draws=7001)):
            alone = draw_rank_probabilities(mu, cov, scale=scale, draws=7001)
            for name in ("p_first", "rank_p10", "rank_p50", "rank_p90"):
                np.testing.assert_array_equal(getattr(shared, name), getattr(alone, name))
        whole = draw_rank_probabilities(mu, cov, draws=7001)
        with mock.patch.object(uncertainty, "_DRAW_BATCH", 640):
            np.testing.assert_array_equal(draw_rank_probabilities(mu, cov, draws=7001).p_first, whole.p_first)

    def test_two_teams_match_the_closed_form(self):
        mu, cov = np.array([3.0, 0.0]), np.array([[20.0, 6.0], [6.0, 25.0]])
        for scale in (0.5, 1.0):
            exact = pairwise_strength_vs_game(mu, cov, 0, 1, scale=scale).p_stronger
            self.assertAlmostEqual(draw_rank_probabilities(mu, cov, scale=scale).p_first[0], exact, delta=0.012)

    def test_shared_error_does_not_blur_the_order(self):
        """Two teams whose errors move together are easier to separate than their own error bars suggest."""
        mu = np.array([2.0, 0.0])
        together = draw_rank_probabilities(mu, np.array([[25.0, 24.0], [24.0, 25.0]])).p_first[0]
        apart = draw_rank_probabilities(mu, 25.0 * np.eye(2)).p_first[0]
        self.assertGreater(together, apart + 0.2)

    def test_scale_sets_how_sure_the_leader_is(self):
        mu, cov = np.array([10.0, 6.0, 2.0, -4.0]), 25.0 * np.eye(4)
        chances = [draw_rank_probabilities(mu, cov, scale=s).p_first[0] for s in (0.0, 0.47, 0.81, 1.0)]
        self.assertEqual(chances[0], 1.0)
        self.assertEqual(chances, sorted(chances, reverse=True))
        certain = draw_rank_probabilities(mu, cov, scale=0.0)
        self.assertEqual(certain.rank_p10.tolist(), [1, 2, 3, 4])
        self.assertEqual(certain.rank_p90.tolist(), [1, 2, 3, 4])

    def test_bad_input_is_rejected(self):
        for arguments in ((np.zeros(3), np.eye(2)), (np.zeros(2), np.ones((2, 3)))):
            with self.assertRaises(ValueError):
                draw_rank_probabilities(*arguments)
        with self.assertRaises(ValueError):
            draw_rank_probabilities(np.zeros(2), np.eye(2), scale=-1)
        self.assertEqual(len(draw_rank_probabilities([], np.zeros((0, 0))).p_first), 0)


class PairwiseTests(unittest.TestCase):
    mu, cov = np.array([12.0, 5.0]), np.array([[30.0, 4.0], [4.0, 28.0]])

    def test_strength_and_game_are_separate_questions(self):
        raw = pairwise_strength_vs_game(self.mu, self.cov, 0, 1)
        fitted = pairwise_strength_vs_game(self.mu, self.cov, 0, 1, scale=0.5)
        self.assertAlmostEqual(raw.gap_sd, math.sqrt(50), places=12)
        self.assertAlmostEqual(raw.p_stronger, 0.5 * (1 + math.erf(7 / math.sqrt(100))), places=12)
        self.assertGreater(fitted.p_stronger, raw.p_stronger)
        self.assertEqual(fitted.p_wins_game, raw.p_wins_game)
        self.assertEqual(raw.p_wins_game, win_probability(7.0, sport="football"))
        self.assertGreater(raw.p_stronger, raw.p_wins_game)

    def test_the_two_sides_add_to_one(self):
        there, back = (pairwise_strength_vs_game(self.mu, self.cov, *pair, scale=0.81) for pair in ((0, 1), (1, 0)))
        self.assertAlmostEqual(there.p_stronger + back.p_stronger, 1, places=12)
        self.assertAlmostEqual(there.p_wins_game + back.p_wins_game, 1, places=12)

    def test_no_uncertainty_is_certain(self):
        self.assertEqual(pairwise_strength_vs_game(self.mu, self.cov, 0, 1, scale=0).p_stronger, 1.0)
        self.assertEqual(pairwise_strength_vs_game(self.mu, self.cov, 1, 1).p_stronger, 0.5)


class SnapshotTests(unittest.TestCase):
    def test_round_trip_is_accurate_and_small(self):
        k = 138
        mu, cov = np.random.default_rng(3).normal(0, 12, k), random_covariance(k)
        blob = pack_posterior_snapshot(mu, cov)
        self.assertEqual(blob, pack_posterior_snapshot(mu, cov))
        self.assertLess(len(blob), 40_000)
        loaded_mu, loaded_cov = unpack_posterior_snapshot(blob)
        np.testing.assert_allclose(loaded_mu, mu, rtol=1e-7, atol=1e-6)
        np.testing.assert_allclose(loaded_cov, cov, rtol=1e-7, atol=1e-6)
        np.testing.assert_array_equal(loaded_cov, loaded_cov.T)
        np.testing.assert_allclose(draw_rank_probabilities(loaded_mu, loaded_cov).p_first,
                                   draw_rank_probabilities(mu, cov).p_first, atol=0.001)

    def test_damaged_snapshots_are_rejected(self):
        blob = pack_posterior_snapshot(np.zeros(3), np.eye(3))
        for damaged in (b"", b"not a snapshot at all", blob[:8] + b"\x04" + blob[9:]):
            with self.assertRaises(ValueError):
                unpack_posterior_snapshot(damaged)
        with self.assertRaises(ValueError):
            pack_posterior_snapshot([math.nan], [[1.0]])


class CalibrationTests(unittest.TestCase):
    def test_the_estimator_separates_rating_error_from_luck(self):
        """Simulate seasons where both are exactly 0.89 of what the filter states."""
        true_scale, k, rng = 0.89, 40, np.random.default_rng(8)
        luck, moments = true_scale * cors_v1.SIGMA_G ** 2, []
        for _ in range(160):
            cov = np.diag(np.r_[np.full(k, 80.0), 20.0, 20.0])
            mu, truth = np.zeros(k + 2), rng.standard_normal(k + 2) * np.sqrt(true_scale * np.diag(cov))
            season = uncertainty._Moments()
            for week in range(1, 15):
                cov[np.arange(k), np.arange(k)] += cors_v1.SIGMA_WK ** 2
                truth[:k] += rng.standard_normal(k) * math.sqrt(true_scale) * cors_v1.SIGMA_WK
                order = rng.permutation(k)
                games = [(None, h, a, truth[h] - truth[a] + rng.standard_normal() * math.sqrt(luck), cors_v1.SIGMA_G ** 2)
                         for h, a in zip(order[::2], order[1::2])]
                before = mu, cov.copy()
                mu, cov, noise = cors_v1._fit_week(mu, cov, games)
                season.week(week, *before, games, noise, 10)
            moments.append(season)
        scale, noise = np.linalg.solve(sum(m.normal for m in moments), sum(m.target for m in moments))
        self.assertAlmostEqual(scale, true_scale, delta=0.08)
        self.assertAlmostEqual(noise, luck, delta=8)
        shortcut = (sum(m.miss for m in moments) - 225 * sum(m.games for m in moments)) / sum(m.stated for m in moments)
        self.assertLess(shortcut, 0.6)  # Assuming 15 points of luck misses the right answer by far.

    def test_no_games_in_range(self):
        with self.assertRaises(ValueError):
            calibrate(synthetic_seasons())


class ClaimTests(unittest.TestCase):
    def test_counts_match_what_schools_claim(self):
        claims = index.CLAIMED_TITLES
        expected = {"princeton": 28, "yale": 27, "alabama": 18, "michigan": 12, "notre-dame": 11, "usc": 11, "auburn": 9,
                    "ohio-state": 9, "pittsburgh": 9, "oklahoma": 7, "minnesota": 7, "army": 5, "miami": 5, "nebraska": 5,
                    "georgia": 4, "texas": 4, "missouri": 1, "indiana": 1, "ucf": 1}
        self.assertEqual({slug: len(claims[slug]) for slug in expected}, expected)
        self.assertEqual((len(claims), sum(map(len, claims.values()))), (56, 275))
        self.assertEqual(sum(year <= 2020 for years in claims.values() for year in years), 270)

    def test_entries_are_ordered_and_plausible(self):
        for slug, years in index.CLAIMED_TITLES.items():
            self.assertEqual(list(years), sorted(set(years)), slug)
            self.assertGreaterEqual(years[0], 1869)
            self.assertLessEqual(years[-1], 2025)

    def test_notes_belong_to_claims_and_sources_are_links(self):
        for slug, year in index.CLAIM_NOTES:
            self.assertIn(year, index.CLAIMED_TITLES[slug])
        unselected = [key for key, note in index.CLAIM_NOTES.items() if "no major selector" in note]
        self.assertEqual(len(unselected), 270 - 262)
        self.assertTrue(all(url.startswith("https://") for _, url in index.CLAIMS_SOURCES))


class ServingCase(unittest.TestCase):
    def setUp(self):
        self.seasons = seasons_with_hostile_name()
        self.con = serving_database(self.seasons)
        self.addCleanup(self.con.close)
        self.ids = {r["slug"]: r["program_id"] for r in self.con.execute("SELECT slug,program_id FROM programs")}

    def export(self, **options):
        stats = index.export_uncertainty_tables(self.con, season_inputs=self.seasons, draws=4000, **options)
        self.con.commit()
        return stats


class ExportTests(ServingCase):
    def test_finals_and_every_open_week_are_stored(self):
        self.assertFalse(index.has_uncertainty_tables(self.con))
        self.assertEqual(self.export(), {"cfb_posteriors": 11, "cfb_posteriors_skipped": 0})
        self.assertTrue(index.has_uncertainty_tables(self.con))
        stored = index.available_checkpoints(self.con)
        self.assertEqual([[code for _, code, _ in stored[year]] for year in (2002, 2003, 2004)], [["FINAL"]] * 3)
        self.assertEqual([code for _, code, _ in stored[2005]], ["PRESEASON", *(f"W{w}" for w in range(7))])
        for (total,) in self.con.execute("SELECT SUM(p_first) FROM rank_certainty GROUP BY checkpoint_id"):
            self.assertAlmostEqual(total, 1.0, places=9)

    def test_stored_snapshots_are_the_published_ratings(self):
        self.export()
        for checkpoint, ids, blob in self.con.execute("SELECT checkpoint_id,program_ids,snapshot FROM rating_posteriors").fetchall():
            published = dict(self.con.execute("SELECT program_id,rating_num FROM rankings WHERE checkpoint_id=?", (checkpoint,)).fetchall())
            mu, cov = unpack_posterior_snapshot(blob)
            self.assertEqual(set(json.loads(ids)), set(published))
            for program, value in zip(json.loads(ids), mu, strict=True):
                self.assertLessEqual(abs(value - published[program]), 0.005 + 1e-6)
            self.assertEqual(cov.shape, (len(mu), len(mu)))

    def test_export_changes_no_rating_and_can_repeat(self):
        before = self.con.execute("SELECT * FROM rankings ORDER BY 1,2").fetchall()
        self.export()
        first = self.con.execute("SELECT * FROM rank_certainty").fetchall()
        self.export()
        self.assertEqual(self.con.execute("SELECT * FROM rank_certainty").fetchall(), first)
        self.assertEqual(self.con.execute("SELECT * FROM rankings ORDER BY 1,2").fetchall(), before)

    def test_a_checkpoint_from_another_replay_is_skipped(self):
        final = self.con.execute("SELECT checkpoint_id FROM checkpoints JOIN seasons USING(season_id) "
                                 "WHERE year=2003 AND code='FINAL'").fetchone()[0]
        self.con.execute("UPDATE rankings SET rating_num=rating_num+0.01 WHERE checkpoint_id=? AND rank=1", (final,))
        self.assertEqual(self.export(), {"cfb_posteriors": 10, "cfb_posteriors_skipped": 1})
        self.assertEqual(index.best_team_chances(self.con)[1], {2003})
        self.assertTrue(index.season_certainty(self.con, 2003).estimated)
        self.assertFalse(index.season_certainty(self.con, 2004).estimated)
        self.assertIn("1 season without stored uncertainty uses an estimate", render_title_audit(self.con))

    def test_an_archive_is_required(self):
        with self.assertRaises(ValueError):
            index.export_uncertainty_tables(self.con)


class PageTests(ServingCase):
    def renders(self):
        for exact in (False, True):
            if exact:
                self.con.close()
                self.con = serving_database(self.seasons)
                self.export()
            yield exact

    def test_both_pages_work_with_and_without_stored_uncertainty(self):
        for exact in self.renders():
            for render, path in ((render_title_audit, "/cfb/title-audit"), (render_dead_heat, "/cfb/dead-heat")):
                with self.subTest(path=path, exact=exact):
                    text = render(self.con)
                    document = page(text)
                    self.assertEqual(document.xpath("//link[@rel='canonical']/@href"), [PUBLIC_ORIGIN + path])
                    self.assertEqual(len(document.xpath("//h1")), 1)
                    self.assertEqual("estimated from the published ratings alone" in text, not exact)
                    self.assertIn("Honest error bars", text)
                    self.assertIn(f"{CALIBRATED_SCALE:.2f} times", text)
                    for table in document.xpath("//table"):
                        widths = {len(row.xpath("./th|./td")) for row in table.xpath(".//tr")}
                        self.assertEqual(len(widths), 1, table.xpath("string(.//thead)"))

    def test_hostile_names_and_queries_are_escaped(self):
        for _ in self.renders():
            for render, query in (
                (render_title_audit, {}), (render_title_audit, {"team": "evil"}), (render_title_audit, {"team": "<script>x"}),
                (render_dead_heat, {"a": "evil"}), (render_dead_heat, {"a": "<script>x", "season": "<b>", "week": '"><i>'}),
            ):
                text = render(self.con, query)
                self.assertNotIn("<img src=x", text)
                self.assertNotIn("<script>x", text)
                self.assertNotIn('"><i>', text)
            self.assertIn("&lt;img src=x", render_dead_heat(self.con, {"a": "evil"}))

    def test_share_cards_hold_valid_data(self):
        self.export()
        for text, path in ((render_title_audit(self.con, {"team": "lsu"}), "/cfb/title-audit?team=lsu"),
                           (render_dead_heat(self.con, {"season": "2005", "week": "w3"}), "/cfb/dead-heat?season=2005&week=w3")):
            bar, = page(text).xpath("//div[contains(@class,'share-card-bar')]")
            spec = json.loads(bar.get("data-card-spec"))
            self.assertEqual(spec["url"], PUBLIC_ORIGIN + path)
            self.assertTrue(spec["headline"] and spec["title"] and spec["filename"].endswith(".png"))
            self.assertTrue(1 <= len(spec["rows"]) <= 4 and all(r["label"] and r["value"] for r in spec["rows"]))

    def test_claims_and_credits_cover_the_same_finished_seasons(self):
        self.export()
        audits = index.program_audits(self.con)
        self.assertAlmostEqual(sum(a.credits for a in audits.values()), 3, places=9)
        self.assertAlmostEqual(sum(a.raw_credits for a in audits.values()), 3, places=9)
        self.assertEqual({s: (audits[s].claimed, audits[s].claimed_total) for s in ("ohio-state", "lsu", "usc", "auburn")},
                         {"ohio-state": (1, 9), "lsu": (1, 4), "usc": (2, 11), "auburn": (1, 9)})
        self.assertEqual(audits["texas"].claimed, 0)  # Its 2005 claim falls in the open season.
        self.assertEqual(audits["usc"].weakest_claimed.year in (2003, 2004), True)
        self.assertEqual(audits["usc"].strongest_unclaimed.year, 2002)
        text = render_title_audit(self.con, {"team": "auburn"})
        section, = page(text).xpath("//section[@id='school']")
        self.assertIn("2004: The 2021 NCAA record book lists no major selector", section.text_content())
        self.assertIn("Claimed, but not a season CORS rates for Team D: 1910", section.text_content())

    def test_dead_heat_shows_the_chosen_week_and_pair(self):
        self.export()
        document = page(render_dead_heat(self.con, {"season": "2005", "week": "w2", "a": "lsu", "b": "usc"}))
        self.assertEqual(document.xpath("//select[@name='week']/option[@selected]/@value"), ["w2"])
        self.assertEqual(document.xpath("//form[contains(@action,'#compare')]//input[@type='hidden']/@value"), ["2005", "w2"])
        season = index.season_certainty(self.con, 2005, "W2")
        a, b = (next(t for t in season.teams if t.slug == slug) for slug in ("lsu", "usc"))
        fitted, raw = index.pair_chances(self.con, season, a, b)
        rows = document.xpath("//section[@id='compare']//tbody/tr/td[1]/text()")
        self.assertEqual(rows, [index.percent(p) for p in (fitted.p_stronger, raw.p_stronger, fitted.p_wins_game)])
        self.assertAlmostEqual(fitted.gap, a.rating - b.rating, delta=0.011)
        published = [(r["rank"], r["rating_num"]) for r in self.con.execute(
            "SELECT rank,rating_num FROM rankings WHERE checkpoint_id=? ORDER BY rank", (season.checkpoint_id,))]
        self.assertEqual([(t.rank, t.rating) for t in season.teams], published)

    def test_a_team_is_never_compared_with_itself(self):
        for query in ({"a": "lsu", "b": "lsu"}, {"b": "ohio-state"}, {"a": "nobody", "b": "nobody"}):
            document = page(render_dead_heat(self.con, query))
            first, second = document.xpath("//section[@id='compare']//option[@selected]/@value")
            self.assertNotEqual(first, second)

    def test_only_a_finished_season_counts_as_a_final_number_one(self):
        self.export()
        document = page(render_dead_heat(self.con))
        years = document.xpath("//section[@id='surest']//tbody/tr/td[1]/a/text()")
        self.assertEqual(sorted(years), ["2002", "2003", "2004"])

    def test_missing_data_is_explained(self):
        empty = sqlite3.connect(":memory:")
        empty.row_factory = sqlite3.Row
        self.addCleanup(empty.close)
        init_database(empty)
        self.assertIsNone(render_title_audit(empty, {}))
        self.assertIsNone(render_dead_heat(empty, {}))
        empty.execute("INSERT INTO sports(slug,name,classification,current_season) VALUES ('cfb','College football','FBS',2026)")
        for drop in (False, True):
            if drop:
                empty.execute("DROP TABLE season_records_summary")
                index.available_checkpoints.cache_clear()
                index.best_team_chances.cache_clear()
            self.assertIn("nothing to audit", render_title_audit(empty, None))
            self.assertIn("No football ratings are stored yet", render_dead_heat(empty, None))


class ContainerTests(ServingCase):
    def test_pages_and_panels_need_only_web_and_the_standard_library(self):
        """The serving image copies web/ alone and installs neither numpy nor cfb."""
        check = """
import sqlite3, sys
sys.path.insert(0, sys.argv[1])
from web.render_title_audit import render_dead_heat, render_title_audit
from web.title_audit_index import dead_heat_season_panel, title_audit_history_panel
for path in sys.argv[2:]:
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    team = con.execute("SELECT program_id FROM programs WHERE slug='usc'").fetchone()[0]
    assert render_title_audit(con, {'team': 'usc'}) and render_dead_heat(con, {'season': '2003', 'a': 'usc', 'b': 'lsu'})
    assert dead_heat_season_panel(con, 'cfb', team, 2003) and title_audit_history_panel(con, 'cfb', team)
assert not {'cfb', 'cbb', 'numpy', 'lxml', 'PIL'} & set(sys.modules)
"""
        with tempfile.TemporaryDirectory() as folder:
            shutil.copytree(ROOT / "web", Path(folder) / "web", ignore=shutil.ignore_patterns("__pycache__"))
            paths = []
            for name in ("ratings-only", "exact"):
                paths.append(str(Path(folder) / f"{name}.sqlite3"))
                copy = sqlite3.connect(paths[-1])
                self.con.backup(copy)
                copy.close()
                self.export()
            result = subprocess.run([sys.executable, "-IS", "-c", check, folder, *paths],
                                    text=True, capture_output=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_copied_constants_match_the_model(self):
        for name in ("CALIBRATED_SCALE", "RAW_SCALE", "CALIBRATED_SCALE_RANGE", "FIXED_NOISE_SCALE", "CALIBRATION_YEARS",
                     "CALIBRATION_FIRST_WEEK", "DRAWS"):
            self.assertEqual(getattr(index, name), getattr(uncertainty, name), name)

    def test_the_pair_reader_matches_numpy(self):
        k = 137
        mu, cov = np.random.default_rng(4).normal(0, 12, k), random_covariance(k)
        blob = pack_posterior_snapshot(mu, cov)
        for i, j in ((0, 1), (1, 0), (0, 136), (136, 0), (57, 91), (136, 135), (60, 60)):
            gap, variance = index._read_pair(blob, k, i, j)
            self.assertAlmostEqual(gap, mu[i] - mu[j], delta=1e-5)
            self.assertAlmostEqual(variance, cov[i, i] + cov[j, j] - 2 * cov[i, j], delta=1e-4)
        with self.assertRaises(ValueError):
            index._read_pair(blob, k - 1, 0, 1)

    def test_the_estimate_matches_the_sampler_for_independent_teams(self):
        ratings, variance = [18.0, 15.5, 15.0, 9.0, 2.0, 1.5, -4.0, -30.0], 30.0
        bands = index._estimated_bands(ratings, variance, (0.81, 1.0))
        for scale, band in zip((0.81, 1.0), bands):
            exact = draw_rank_probabilities(ratings, variance * np.eye(8), scale=scale, draws=100_000)
            chances = index._estimated_first(ratings, math.sqrt(scale * variance))
            self.assertAlmostEqual(sum(chances), 1, places=12)
            np.testing.assert_allclose(chances, exact.p_first, atol=0.006)
            self.assertLessEqual(np.abs(np.array(band) - np.column_stack((exact.rank_p10, exact.rank_p90))).max(), 1)


class FilePanelTests(ServingCase):
    def check(self, panel):
        self.assertEqual(set(panel), PANEL_KEYS)
        self.assertTrue(all(isinstance(value, str) for value in panel.values()))
        self.assertTrue(panel["headline"] and panel["verdict"] and panel["href"].startswith("/cfb/"))
        self.assertIn(panel["accent"], {"", "rise", "fall", "true", "myth", "mixed"})
        self.assertLessEqual(len(panel["card_text"]), 28)

    def test_panels_for_every_team(self):
        for exact in (False, True):
            if exact:
                self.con.close()
                self.con = serving_database(self.seasons)
                self.export()
            for program in self.ids.values():
                for year in range(2002, 2006):
                    panel = index.dead_heat_season_panel(self.con, "cfb", program, year)
                    if panel:
                        self.check(panel)
                        self.assertEqual("estimated" in panel["verdict"], not exact)
                if panel := index.title_audit_history_panel(self.con, "cfb", program):
                    self.check(panel)
            self.assertIsNotNone(index.title_audit_history_panel(self.con, "cfb", self.ids["usc"]))

    def test_nothing_to_say(self):
        team = self.ids["lsu"]
        self.assertIsNone(index.dead_heat_season_panel(self.con, "cbb", team, 2003))
        self.assertIsNone(index.dead_heat_season_panel(self.con, "cfb", team, 1999))
        self.assertIsNone(index.dead_heat_season_panel(self.con, "cfb", -1, 2003))
        self.assertIsNone(index.title_audit_history_panel(self.con, "cbb", team))
        self.assertIsNone(index.title_audit_history_panel(self.con, "cfb", -1))


class TextTests(unittest.TestCase):
    def test_percentages_never_claim_certainty(self):
        self.assertEqual([index.percent(p) for p in (0, .0004, .0014, .0994, .0996, .5, .986, .996, 1)],
                         ["<0.1%", "<0.1%", "0.1%", "9.9%", "10%", "50%", "99%", ">99%", ">99%"])
        self.assertEqual((index.band_text((1, 1)), index.band_text((2, 9))), ("#1", "#2–#9"))


class RealArchiveTests(unittest.TestCase):
    """The December 2026 football archive, with a serving database when SPORTSRANK_TEST_SERVING_DB names one."""

    @classmethod
    def setUpClass(cls):
        from web.archive import _read_cfb_inputs

        archive = sqlite3.connect(private_archive("cfb").as_uri() + "?mode=ro&immutable=1", uri=True)
        archive.row_factory = sqlite3.Row
        cls.addClassCleanup(archive.close)
        cls.inputs = _read_cfb_inputs(archive)
        cls.seasons = {replay.year: (replay, snapshots) for replay, snapshots in iter_posteriors(cls.inputs)}

    def chances(self, year, *teams):
        snapshot = next(iter(self.seasons[year][1].values()))
        fitted, raw = (draw_rank_probabilities(snapshot.mu, snapshot.cov, scale=s).p_first for s in (CALIBRATED_SCALE, 1.0))
        places = [snapshot.teams.index(team) for team in teams]
        return [(fitted[i], raw[i]) for i in places]

    def test_every_season_matches_the_official_replay(self):
        official, state = replay_seasons(self.inputs)
        for replay in official:
            recorded, snapshots = self.seasons[replay.year]
            self.assertEqual(recorded.weekly_rankings, replay.weekly_rankings)
            self.assertEqual(recorded.final_uncertainty, replay.final_uncertainty)
            snapshot = snapshots[replay.max_completed_week]
            for i, team in enumerate(snapshot.teams):
                self.assertLess(abs(math.sqrt(snapshot.cov[i, i]) - replay.final_uncertainty[team]), TOLERANCE)
                if state.last_seen_yr[team] == replay.year:
                    self.assertLess(abs(snapshot.mu[i] - state.prev_fast[team]), TOLERANCE)

    def test_the_frozen_calibration_still_holds(self):
        result = calibrate(self.inputs)
        self.assertAlmostEqual(result.scale, CALIBRATED_SCALE, delta=0.02)
        self.assertAlmostEqual(result.scale_low, CALIBRATED_SCALE_RANGE[0], delta=0.03)
        self.assertAlmostEqual(result.scale_high, CALIBRATED_SCALE_RANGE[1], delta=0.03)
        self.assertAlmostEqual(result.fixed_noise_scale, FIXED_NOISE_SCALE, delta=0.02)
        self.assertEqual(result.seasons, 9)

    def test_landmark_seasons(self):
        for year, team, fitted, raw in ((1937, "Pittsburgh", .155, .139), (1944, "Army", .977, .957),
                                        (1983, "Nebraska", .871, .81), (1986, "Oklahoma", .869, .81),
                                        (2007, "West Virginia", .202, .187), (2025, "Indiana", .639, .581)):
            (calibrated, stated), = self.chances(year, team)
            self.assertAlmostEqual(calibrated, fitted, delta=0.02, msg=f"{year} {team}")
            self.assertAlmostEqual(stated, raw, delta=0.02, msg=f"{year} {team}")

    def test_serving_pages(self):
        candidate = os.environ.get("SPORTSRANK_TEST_SERVING_DB")
        if not candidate or not Path(candidate).is_file():
            self.skipTest("SPORTSRANK_TEST_SERVING_DB is not set")
        con = connect_readonly(Path(candidate), immutable=True)
        self.addCleanup(con.close)
        slugs = {r[0] for r in con.execute("SELECT p.slug FROM programs p JOIN sports USING(sport_id) WHERE sports.slug='cfb'")}
        self.assertLessEqual(index.CLAIMED_TITLES.keys(), slugs)
        audits = index.program_audits(con)
        self.assertEqual(sum(a.claimed for a in audits.values()), 232)
        self.assertEqual((audits["alabama"].claimed, audits["oklahoma"].claimed), (18, 7))
        self.assertAlmostEqual(audits["alabama"].credits, 8.7, delta=0.4)
        self.assertAlmostEqual(audits["oklahoma"].credits, 8.9, delta=0.4)
        text = page(render_title_audit(con, {"team": "alabama"})).text_content()
        self.assertIn("Alabama claims 18 titles", text)
        text = page(render_dead_heat(con, {"season": "2007"})).text_content()
        self.assertIn("West Virginia was #1", text)


if __name__ == "__main__":
    unittest.main()
