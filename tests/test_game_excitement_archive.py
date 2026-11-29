"""Reader-visible game excitement, pregame cutoffs and retained evidence."""
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest
import zlib

from lxml import html

from cfb.cfbd_appeal import fingerprint
from cfb.excitement import QualifiedFinal, normalize_timeline
from cfb.reference_archive import Game, Season, Standing
from cfb.excitement_pages import add_score_columns, season_guide
from cfb.game_excitement import (
    Forecast, GameAppeal, Matchup, flow_inputs, frozen_forecasts, read_forecasts, retain_baseline_quality,
    score_for, season_scores, site_reference,
)
from cfb.reference_markup import source_bytes
from scripts.prepare_game_drama import cumulative_quarters, scoring_states, supports_regulation


def sheet(path, title, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    headers = rows[0]
    body = "<tr>" + "".join(f"<th>{h}</th>" for h in headers) + "</tr>" + "".join(
        "<tr>" + "".join(f"<td>{row[k]}</td>" for k in headers) + "</tr>" for row in rows)
    raw = f"<html><head><title>{title}</title></head><body><h1>{title}</h1><table>{body}</table></body></html>".encode()
    path.write_bytes(raw)
    return raw


def stage_archived_forecast(directory, year, key):
    """Feed the historical reader its actual pregame ranks and spread from SQLite."""
    from tests.archive_site import ROOT, app
    db = app()._db()
    cp = f"W{key.week-1}" if key.week else "PRESEASON"
    for code in {cp, "PRESEASON"}:
        rows = db.execute(
            "SELECT p.canonical_name AS school,r.rank,r.rating AS cors,s.model_version FROM rankings r "
            "JOIN programs p USING(program_id) JOIN checkpoints c USING(checkpoint_id) JOIN seasons s USING(season_id) "
            "JOIN sports sp ON sp.sport_id=s.sport_id WHERE sp.slug='cfb' AND s.year=? AND c.code=? "
            "AND p.canonical_name IN (?,?)", (year, code, key.home, key.away),
        ).fetchall()
        version = rows[0]["model_version"]
        sheet(directory / "rankings" / f"{year}_{code}_FBS_cors.html",
              f"{year} {code} CORS {version} rankings",
              [dict(school=r["school"],rank=r["rank"],cors=r["cors"]) for r in rows])
        if code == cp:
            teams = {r["school"]: r["cors"] for r in rows}
    handicap, = db.execute(
        "SELECT home_handicap_num FROM games JOIN seasons USING(season_id) JOIN sports USING(sport_id) "
        "WHERE slug='cfb' AND year=? AND week=? AND home_school=? AND away_school=? AND neutral_site=?",
        (year,key.week,key.home,key.away,key.neutral)).fetchone()
    game = dict(week=key.week,home_team=key.home,away_team=key.away,neutral_site=str(key.neutral),
                home_cors=teams[key.home],away_cors=teams[key.away],home_margin=-handicap,
                spread=f"{key.home} {handicap:+.2f}")
    sheet(directory / "spread" / f"{year}_W{key.week}_FBS_spread.html", f"{year} W{key.week} CORS {version} spreads", [game])
    ledger = directory / "excitement/bev-v1.json"
    ledger.parent.mkdir(exist_ok=True)
    archive = sqlite3.connect((ROOT / "data/cfb-archive.sqlite3").as_uri() + "?mode=ro", uri=True)
    try:
        saved = archive.execute("SELECT data_zlib FROM provenance_blobs WHERE path=?",
                                (f"/cfb/years/{year}/excitement/bev-v1.json",)).fetchone()
        ledger.write_bytes(zlib.decompress(saved[0]))
    finally:
        archive.close()


class ArchiveExcitementTests(unittest.TestCase):
    def test_weekly_rematches_ties_and_missing_ranks_keep_their_own_finals(self):
        from decimal import Decimal
        games = [Game(2, "Chicago", "Visitor", h, a, None) for h, a in ((18, 0), (9, 0))]
        games += [Game(2, "A", "B", n, n, None) for n in (0, 7)]
        games.append(Game(2, "A", "Pending", None, None, None))
        prior = Standing("A", 1, Decimal("10"), "1–0", "")
        later = Standing("B", 1, Decimal("40"), "2–0", "")
        with TemporaryDirectory() as tmp:
            season = Season(1898, {"W1": [prior], "W2": [later]}, games)
            policy = site_reference()
            scores, ledger = season_scores(Path(tmp), season, policy)
            self.assertEqual(len(scores), 5)
            for g in games[:-1]:
                score = score_for(scores, Matchup(g.week, g.home, g.away, False), (g.home_score, g.away_score))
                self.assertEqual(score.final, (g.home_score, g.away_score))
                self.assertEqual(score.tier, "final")
                self.assertTrue(0 <= score.aev <= 100)
            self.assertEqual(score_for(scores, Matchup(2, "A", "B", False), (0, 0)).aev, 83)
            self.assertIsNone(score_for(scores, Matchup(2, "A", "Pending", False)).aev)
            self.assertEqual({r["checkpoint"] for r in ledger["pregame_baselines_v1"]}, {"W1"})
            del season.rankings["W2"]
            self.assertEqual(season_scores(Path(tmp), season, policy)[0], scores)

    def test_early_forecasts_and_historical_quarter_estimates_use_their_own_seasons(self):
        years = Path(self.enterContext(TemporaryDirectory()))
        early_key = Matchup(3, "Brown", "Tufts", False)
        stage_archived_forecast(years / "1897",1897,early_key)
        tufts = read_forecasts(years / "1897",1897)[early_key]
        self.assertEqual((tufts.checkpoint, tufts.bev()), ("W2", "85.9"))
        final = Game(9, "Tennessee", "South Carolina", 15, 16, None)
        stage_archived_forecast(years / "2005",2005,Matchup(9,final.home,final.away,False))
        scores, _ = season_scores(years / "2005", Season(2005, {}, [final]), site_reference())
        score = scores[Matchup(9, "Tennessee", "South Carolina", False)]
        self.assertEqual((score.bev, f"{score.aev:.1f}", score.tier), ("39.7", "76.5", "full"))

    def test_forecast_uses_only_previous_checkpoint_and_remains_frozen(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            game = dict(week="0", home_team="H", away_team="A", neutral_site="False",
                        spread="H -2", home_cors="20", away_cors="18")
            sheet(base / "spread/2026_W0_FBS_spread.html", "2026 W0 CORS v1.0.0 spreads", [game])
            pre = base / "rankings/2026_PRESEASON_FBS_cors.html"
            teams = [dict(school="H", rank=1, cors=20), dict(school="A", rank=2, cors=18)]
            sheet(pre, "2026 PRESEASON CORS v1.0.0 rankings", teams)
            sheet(base / "rankings/2026_FINAL_FBS_cors.html", "2026 FINAL CORS v1.0.0 rankings",
                  [dict(school="H", rank=93, cors=-27), dict(school="A", rank=1, cors=91)])
            key = Matchup(0, "H", "A", False)
            current = read_forecasts(base, 2026)
            self.assertEqual(current[key].bev(), "98.6")
            path = base / "bev-v1.json"
            frozen, ledger = frozen_forecasts(path, 2026, current)
            path.write_text(json.dumps(ledger))
            pre.write_bytes(pre.read_bytes() + b"\n")
            self.assertEqual(frozen_forecasts(path, 2026, read_forecasts(base, 2026)), (frozen, ledger))
            sheet(pre, "2026 PRESEASON CORS v1.0.0 rankings", [teams[0], dict(school="A", rank=99, cors=18)])
            with self.assertRaisesRegex(ValueError, "frozen BEV"):
                frozen_forecasts(path, 2026, read_forecasts(base, 2026))
            pre.unlink()
            self.assertEqual(read_forecasts(base, 2026), {})  # FINAL never fills a missing checkpoint.

    def test_model_transition_retains_original_forecasts_and_baselines_and_admits_new_games(self):
        from decimal import Decimal
        year = 2026
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            game = Game(0, "H", "A", 21, 7, None)
            baseline = Game(0, "H", "Spiders", 70, 0, None, home_division="fbs", away_division="fcs")
            season = Season(year, {}, [game, baseline])
            def edition(version, values, fixtures):
                pre = [dict(school=team, rank=i, cors=rating) for i, (team, rating) in enumerate(values, 1)]
                ranks = {r["school"]: r["cors"] for r in pre}
                season.rankings = {"PRESEASON": [Standing(r["school"], r["rank"], Decimal(r["cors"]), "0–0", "") for r in pre]}
                sheet(base / "rankings/2026_PRESEASON_FBS_cors.html", f"2026 PRESEASON CORS {version} rankings", pre)
                sheet(base / "spread/2026_W0_FBS_spread.html", f"2026 W0 CORS {version} spreads",
                      [dict(week=0, home_team=h, away_team=a, neutral_site="False", home_cors=ranks[h],
                            away_cors=ranks[a], home_margin=ranks[h]-ranks[a], spread=f"{h} {ranks[a]-ranks[h]:+d}")
                       for h, a in fixtures])

            edition("v1.0.0", [("H", 15), ("A", 4)], [("H", "A")])
            old_scores, ledger = season_scores(base, season, site_reference())
            del ledger["pregame_baselines_v1"][0]["quality"]  # First-release ledger format.
            path = base / "excitement/bev-v1.json"
            path.parent.mkdir()
            path.write_text(json.dumps(ledger))
            retain_baseline_quality(base, year)
            old_games = ledger["games"].copy()

            season.games.append(Game(0, "B", "H", None, None, None))
            edition("v1.1.0", [("B", 22), ("A", 3), ("H", 1)], [("H", "A"), ("B", "H")])
            new_scores, revised = season_scores(base, season, site_reference())
            for key, score in old_scores.items():
                self.assertEqual(new_scores[key], score)
            self.assertEqual(revised["games"][1], old_games[0])
            self.assertEqual(revised["games"][0]["forecast"]["model_version"], "v1.1.0")
            self.assertEqual(new_scores[Matchup(0, "B", "H", False)].bev, revised["games"][0]["bev"])
            self.assertIsNone(new_scores[Matchup(0, "B", "H", False)].aev)
            path.write_text(json.dumps(revised))
            self.assertEqual(season_scores(base, season, site_reference()), (new_scores, revised))
            edition("v1.1.0", [("B", 23), ("A", 3), ("H", 1)], [("H", "A"), ("B", "H")])
            with self.assertRaisesRegex(ValueError, "frozen BEV"):
                season_scores(base, season, site_reference())

    def test_score_sheet_preserves_original_and_marks_estimates_and_missing_inputs(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            path = base / "data/results/2026_FBS_results.html"
            rows = [dict(week=1, home_team="H", away_team="A", neutral_site="False", home_score=27, away_score=24),
                    dict(week=2, home_team="H", away_team="B", neutral_site="False", home_score=3, away_score=7)]
            raw = sheet(path, "Scores", rows)
            key = Matchup(1, "H", "A", False)
            scores = {key: GameAppeal("89.1", (27, 24), 77.25, "quarter")}
            page = add_score_columns(raw, base, path, scores, 2026)
            self.assertEqual(source_bytes(page), raw)
            table = html.fromstring(page).xpath("//table")[0]
            self.assertEqual(table.xpath(".//tr[1]/th/abbr/text()"), ["BEV", "AEV"])
            self.assertEqual(table.xpath(".//tr[2]/td/text()")[-2:], ["89.1 (A)", "77.2* (A)"])
            self.assertEqual(table.xpath(".//tr[3]/td/text()")[-2:], ["—", "—"])
            changed = {key: GameAppeal("89.1", (27, 21), 44, "full")}
            with self.assertRaisesRegex(ValueError, "displayed"):
                add_score_columns(raw, base, path, changed, 2026)
            scores[Matchup(3, "A", "H", False)] = GameAppeal("94.0", None)
            guide = html.fromstring(season_guide(2026, scores, {}))
            self.assertEqual(len(guide.xpath("//table")), 2)
            self.assertNotIn("AEV", guide.xpath("(//table)[1]//th/text()"))
            self.assertIn("77.2* (A)", guide.xpath("(//table)[2]//td/text()"))

    def test_future_game_gets_no_aev_even_if_the_evidence_directory_has_its_later_final(self):
        key = Matchup(0, "Home", "Away", False)
        evidence = {"matchup": list(key), "game_id": "101", "final": [3, 0],
                    "quarters": [[0, 0], [3, 0], [3, 0]], "overtime": False,
                    "states": [[0, 0, 0, 1], [900, 3, 0, 2], [3600, 3, 0, 4]]}
        ref = site_reference()
        facts = {fingerprint(2026,key,(3,0)): ["101",False,"full",75.0,None]}
        with TemporaryDirectory() as tmp, patch.object(ref, "season", return_value=facts), patch(
            "cfb.game_excitement.read_forecasts",
            return_value={key: Forecast("PRESEASON", 1, 2, "2", "forecast", "rankings")},
        ):
            base = Path(tmp)
            season = Season(2026, {}, [Game(0, "Home", "Away", None, None, None)])
            before, _ = season_scores(base, season, ref)
            self.assertEqual(before[key].bev, "98.6")
            self.assertIsNone(before[key].aev)
            season.games = [Game(0, "Home", "Away", 3, 0, None)]
            after, _ = season_scores(base, season, ref)
            self.assertEqual(after[key].bev, before[key].bev)
            self.assertEqual(after[key].tier, "full")
            self.assertTrue(0 < after[key].aev < 100)
            # At 15:00 of Q2 the Q1 score was still 0–0.
            final, points = flow_inputs(evidence, 2026, "revision")
            normalize_timeline(points, final)
            wrong = QualifiedFinal("101", 2026, 3, 0, "revision", overtime=False,
                                   quarter_scores=((3, 0), (3, 0), (3, 0)))
            with self.assertRaisesRegex(ValueError, "quarter"):
                normalize_timeline(points, wrong)
            season.games = [Game(0, "Home", "Away", 0, 3, None)]
            corrected, _ = season_scores(base, season, ref)
            self.assertEqual(corrected[key].tier, "final")
            self.assertNotEqual(corrected[key].aev, after[key].aev)

    def test_released_reference_preserves_quarter_scores_and_estimates_from_finals(self):
        base = Path(self.enterContext(TemporaryDirectory()))
        duke = Game(2, "Northwestern", "Duke", 20, 26, None, neutral_site=True)
        policy = site_reference()
        self.assertEqual(set(policy.tiers), {"quarter", "final"})
        key = Matchup(2, "Northwestern", "Duke", True)
        stage_archived_forecast(base,2024,key)
        scores, _ = season_scores(base, Season(2024, {}, [duke]), policy)
        self.assertEqual((scores[key].tier, scores[key].source_game), ("quarter","401635533"))
        with patch.object(policy, "season", return_value={}):
            limited, _ = season_scores(base, Season(2024, {}, [duke]), policy)
        self.assertEqual(limited[key].tier, "final")
        self.assertGreater(limited[key].aev, 0)

    def test_scoring_summary_checks_scorer_clock_event_order_and_box_score(self):
        teams = [{"linescores": [{"displayValue": str(s)} for s in vals]} for vals in ((0, 7, 0, 0), (0, 0, 0, 3))]
        totals = cumulative_quarters(teams, [7, 3])
        events = [dict(id="a", period={"number": 2}, clock={"value": 600, "displayValue": "10:00"},
                       homeScore=7, awayScore=0, team={"id": "1"}, scoringType={"name": "touchdown"}),
                  dict(id="b", period={"number": 4}, clock={"value": 5, "displayValue": "0:05"},
                       homeScore=7, awayScore=3, team={"id": "2"}, scoringType={"name": "field-goal"})]
        self.assertEqual(scoring_states(events, totals, ["1", "2"]),
                         [[0, 0, 0, 1], [1200, 7, 0, 2], [3595, 7, 3, 4], [3600, 7, 3, 4]])
        for bad in (events[:1], events[::-1], [dict(events[0], team={"id": "2"}), events[1]],
                    [dict(events[0], clock={"value": 500, "displayValue": "10:00"}), events[1]]):
            with self.assertRaises(ValueError):
                scoring_states(bad, totals, ["1", "2"])
        with self.assertRaises(ValueError):
            cumulative_quarters(teams, [8, 3])
        short = {"drives": {"previous": [{"plays": [
            {"period": {"number": q}, "clock": {"displayValue": clock}}
            for q in range(1, 5) for clock in ("10:00" if q == 4 else "15:00", "0:00")
        ]}]}}
        self.assertFalse(supports_regulation(short))
