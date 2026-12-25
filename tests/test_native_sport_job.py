from contextlib import closing, redirect_stderr, redirect_stdout
from datetime import date
import gzip
import io
import json
import sqlite3
from unittest.mock import Mock, patch

from scripts import hosted_archives
from scripts import native_sport_job as native
from scripts.hosted_state import LEDGERS, StateError
from tests.test_hosted_updates import HostedCase, when


class NativeCycleTests(HostedCase):
    revision = "12" * 20
    job_date = date(2026, 11, 30)
    dispatch = "f6cae242-7cb2-40f6-a3d2-777104a07039"

    def setUp(self):
        super().setUp()
        self.archive("cfb", "2026-08-01T00:00:00Z")
        self.archive("cbb", "2026-10-26T10:00:00Z")
        hosted_archives.seed_archives(self.store, self.data)
        self.root = self.work / "exec"
        self.root.mkdir()
        native.write(self.store, native.CONTROL, {"owner": "cloud-run", "revision": self.revision}, 0)
        clock = patch.object(native.hosted_update, "utcnow", return_value=when("2026-11-30T16:00:00Z"))
        clock.start()
        self.addCleanup(clock.stop)
        self.seal = Mock()
        self.publish = Mock(side_effect=lambda store, root, revision, pair: revision + "-" + pair)
        self.acquire = Mock(side_effect=self.changed)

    def changed(self, store, root, sport, day):
        manifest = hosted_archives.download_archives(store, root / "data")
        with closing(sqlite3.connect(root / "data" / hosted_archives.name(sport))) as db, db:
            db.execute("INSERT OR REPLACE INTO meta VALUES ('hosted_cycle',?)", (day.isoformat(),))
        manifest["candidates"] = native.verified_web_release.hashes(root / "data")
        return manifest

    def invoke(self, mode, sport="cbb", **kwargs):
        return native.run(self.store, self.root, mode, self.revision, sport, self.job_date,
                          self.dispatch, native.JOBS[mode] + "-abc12", acquire=self.acquire, seal=self.seal,
                          publish=self.publish, finished=lambda job, execution: False, **kwargs)

    def test_fixture_conflict_is_reviewable_in_the_failed_task_record(self):
        change = dict(provider_game_id="378738", previous=["Drexel", "La Salle"],
                      incoming=["Pennsylvania", "La Salle"])
        args = ["worker", "update", "--sport", "cbb", "--date", "2026-12-03", "--dispatch", self.dispatch]
        err = io.StringIO()
        with patch("sys.argv", args), patch.dict(native.os.environ, CLOUD_RUN_JOB=native.JOBS["update"]), \
                patch.object(native, "GcsStore"), patch.object(native, "run", side_effect=native.BasketballFixtureConflict(change)), \
                redirect_stderr(err):
            self.assertEqual(native.main(), 1)
        self.assertEqual(json.loads(err.getvalue()), dict(status="failed", error="BasketballFixtureConflict",
                         event="basketball_fixture_review", decision="blocked", date="2026-12-03", **change))

    def test_update_and_publisher_bind_pair_and_duplicate_does_no_work(self):
        result = self.invoke("update")
        self.assertEqual((result["phase"], result["archive_pair"]), ("ready", "1-2"))
        before = self.store.read(hosted_archives.RELEASE)
        with self.assertRaisesRegex(StateError, "still needs publication"):
            self.invoke("update", "cfb")
        self.assertEqual(self.invoke("update"), result)
        live = self.invoke("publish")
        self.assertEqual((live["phase"], live["release"]), ("done", self.revision + "-1-2"))
        self.assertEqual(self.invoke("publish"), live)
        self.assertEqual(self.store.read(hosted_archives.RELEASE), before)
        self.assertIsNone(self.store.read(native.LOCK).body)
        self.acquire.assert_called_once()
        self.seal.assert_called_once()
        self.publish.assert_called_once()

    def test_publisher_failure_resumes_the_accepted_pair_without_fetch_or_reverification(self):
        self.invoke("update")
        self.publish.side_effect = StateError("live origin failed")
        with self.assertRaisesRegex(StateError, "live origin failed"):
            self.invoke("publish")
        self.assertEqual(native.read(self.store, native.LOCK)[0]["phase"], "ready")
        self.publish.side_effect = lambda store, root, revision, pair: revision + "-" + pair
        self.invoke("publish")
        self.acquire.assert_called_once()
        self.seal.assert_called_once()

    def test_uncertain_promotion_resumes_even_if_named_archives_already_advanced(self):
        original = hosted_archives.promote_staged
        def crash_after(store, staged):
            original(store, staged)
            raise StateError("restart after publication receipt")
        with patch.object(hosted_archives, "promote_staged", side_effect=crash_after):
            with self.assertRaisesRegex(StateError, "restart"):
                self.invoke("update")
        self.assertEqual(self.invoke("update")["archive_pair"], "1-2")
        self.invoke("publish")
        self.acquire.assert_called_once()
        self.seal.assert_called_once()

    def test_failed_check_excludes_unsafe_data_and_releases_football(self):
        self.seal.side_effect = StateError("published edition conflict")
        before = self.store.read(hosted_archives.RELEASE)
        with self.assertRaisesRegex(StateError, "conflict"):
            self.invoke("update")
        self.assertEqual(self.store.read(hosted_archives.RELEASE), before)
        self.assertIsNone(self.store.read(native.LOCK).body)
        self.acquire.side_effect = lambda *args: None
        self.assertEqual(self.invoke("update", "cfb")["status"], "no change")
        self.assertEqual(self.invoke("publish", "cfb")["phase"], "done")
        self.publish.assert_not_called()

    def test_separate_current_pair_publication_leaves_daily_slot_and_archives_intact(self):
        before = self.store.read(hosted_archives.RELEASE)
        self.assertEqual(self.invoke("update", publish_current=True)["archive_pair"], "1-1")
        self.assertEqual(self.invoke("publish", publish_current=True)["release"], self.revision + "-1-1")
        self.acquire.assert_not_called()
        self.assertEqual(self.store.read(hosted_archives.RELEASE), before)
        self.assertIsNone(self.store.read("state/native/cycles/cbb/2026-11-30.json").body)
        self.invoke("update")
        self.acquire.assert_called_once()

    def test_retained_replay_promotes_and_publishes_across_delivery_dates_without_provider_calls(self):
        replay = date(2026, 11, 22)
        games = [dict(id=101, season=2026, seasonType="regular", week=12, neutralSite=False,
                      homeTeam="Home", awayTeam="Away", homeClassification="fbs", awayClassification="fbs",
                      startTimeTBD=False, startDate="2026-11-20T18:00:00Z", completed=True,
                      homePoints=55, awayPoints=0)]
        stamp = "2026-11-22T17:00:00+00:00"
        snapshot = f"state/snapshots/cfb/2026/{replay.isoformat()}.json.gz"
        trial = dict(as_of=stamp, pending=None, responses={
            "games": dict(url="https://api.collegefootballdata.com/games", retrieved_at=stamp,
                          params={"year": 2026, "classification": "fbs", "seasonType": "both"},
                          body=json.dumps(games)),
            "lines": dict(url="https://api.collegefootballdata.com/lines", retrieved_at=stamp,
                          params={"year": 2026, "seasonType": "both"}, body="[]"),
        })
        self.store.write(snapshot, gzip.compress(json.dumps(trial).encode()), 0)
        observed = (snapshot, LEDGERS["cfb"], f"state/contest/2026/{replay}.json",
                    f"state/timers/cfb/{replay}.json", f"state/timers/cfb/{self.job_date}.json")
        before = {key: self.store.read(key) for key in observed}
        cycle = "state/native/cycles/cfb/replay-2026-11-22.json"
        first_workspace = self.root
        self.acquire = Mock(wraps=native.prepare)
        with (patch.dict("os.environ", {"CFBD_API": "", "CFBD_API_KEY": "", "CFBD_PRED_API": ""}),
              patch.object(native.hosted_update, "http_transport", side_effect=AssertionError("provider transport")),
              patch.object(native.hosted_update, "claim_timer", side_effect=AssertionError("timer claim"))):
            with patch.object(hosted_archives, "promote_staged", side_effect=StateError("restart update")):
                with self.assertRaisesRegex(StateError, "restart update"):
                    self.invoke("update", "cfb", replay_date=replay)
            lock, _ = native.read(self.store, native.LOCK)
            self.assertEqual((lock["phase"], lock["date"], lock["replay_date"]),
                             ("verified", "2026-11-22", "2026-11-22"))
            self.assertEqual(native.read(self.store, cycle)[0]["phase"], "verified")
            self.job_date = date(2026, 12, 1)
            self.root = self.work / "recovery-exec"
            self.root.mkdir()
            with patch.object(native.hosted_update, "utcnow", return_value=when("2026-12-01T16:00:00Z")):
                ready = self.invoke("update", "cfb", replay_date=replay)
            self.assertEqual((ready["phase"], ready["archive_pair"], ready["date"]), ("ready", "2-1", "2026-11-22"))
            self.publish.side_effect = [StateError("restart publish"), f"{self.revision}-{ready['archive_pair']}"]
            with self.assertRaisesRegex(StateError, "restart publish"):
                self.invoke("publish", "cfb", replay_date=replay)
            self.assertEqual(native.read(self.store, native.LOCK)[0]["replay_date"], "2026-11-22")
            self.job_date = date(2026, 12, 2)
            with patch.object(native.hosted_update, "utcnow", return_value=when("2026-12-02T16:00:00Z")):
                live = self.invoke("publish", "cfb", replay_date=replay)
                self.assertEqual(self.invoke("update", "cfb", replay_date=replay), live)
                self.assertEqual(self.invoke("publish", "cfb", replay_date=replay), live)
        self.assertEqual(live, native.read(self.store, cycle)[0])
        self.assertEqual((live["phase"], live["release"], live["replay_date"]),
                         ("done", self.revision + "-2-1", "2026-11-22"))
        self.assertEqual({key: self.store.read(key) for key in observed}, before)
        self.assertIsNone(self.store.read(native.LOCK).body)
        result_data = self.work / "promoted"
        hosted_archives.download_archives(self.store, result_data, resume=False)
        with closing(sqlite3.connect(result_data / hosted_archives.name("cfb"))) as db:
            self.assertEqual(db.execute("SELECT home_score,away_score FROM games WHERE provider_game_id='101'").fetchone(),
                             (55, 0))
        for day in (replay, date(2026, 11, 30), date(2026, 12, 1), date(2026, 12, 2)):
            self.assertIsNone(self.store.read(f"state/native/cycles/cfb/{day}.json").body)
        self.acquire.assert_called_once_with(self.store, first_workspace, "cfb", replay, replay_date=replay)
        self.seal.assert_called_once()
        self.assertEqual(self.publish.call_count, 2)

    def test_replay_requires_compatible_bootstrap_mode_date_and_retained_inputs(self):
        past = date(2026, 11, 22)
        future = date(2026, 12, 1)
        with patch.object(native.hosted_update, "utcnow", return_value=when("2026-12-01T03:00:00Z")):
            for mode in ("update", "publish"):
                with self.subTest(mode=mode):
                    with self.assertRaisesRegex(StateError, "combine.*publish_current"):
                        self.invoke(mode, "cfb", replay_date=past, publish_current=True)
                    with self.assertRaisesRegex(StateError, "today's Eastern date"):
                        self.invoke(mode, "cfb", replay_date=future)
        self.acquire.assert_not_called()
        self.publish.assert_not_called()
        self.acquire = native.prepare
        before = self.store.read(hosted_archives.RELEASE)
        with (patch.dict("os.environ", {"CFBD_API": "", "CFBD_API_KEY": "", "CFBD_PRED_API": ""}),
              patch.object(native.hosted_update, "http_transport", side_effect=AssertionError("provider transport"))):
            with self.assertRaisesRegex(StateError, "requires a complete retained games and lines"):
                self.invoke("update", "cfb", replay_date=past)
            with self.assertRaisesRegex(StateError, "job-scoped sports credential"):
                self.invoke("update", "cfb")
        self.assertEqual(self.store.read(hosted_archives.RELEASE), before)
        self.assertIsNone(self.store.read("state/native/cycles/cfb/replay-2026-11-22.json").body)
        self.assertIsNone(self.store.read(native.LOCK).body)
        self.seal.assert_not_called()

    def test_unsupported_replay_requests_fail_before_reading_private_state(self):
        candidate = "candidate-" + "f" * 64
        cases = (
            ("cbb", date(2026, 11, 29), {}, "approved basketball replay date"),
            ("cbb", date(2026, 12, 2), {}, "approved basketball replay date"),
            ("cbb", date(2026, 11, 30), {}, "requires a verified candidate"),
            ("cbb", date(2026, 12, 1), {}, "requires a verified candidate"),
            ("cbb", date(2026, 12, 6), {}, "requires a verified candidate"),
            ("cbb", date(2026, 12, 7), {}, "requires a verified candidate"),
            ("cbb", date(2026, 12, 1), {"verified_candidate": "candidate-invalid"}, "requires a verified candidate"),
            ("cfb", date(2026, 11, 29), {"verified_candidate": candidate}, "only allowed for basketball replay"),
            ("cbb", None, {"verified_candidate": candidate}, "only allowed for basketball replay"),
            ("cbb", None, {"verified_candidate": candidate, "publish_current": True},
             "only allowed for basketball replay"),
        )
        with (patch.object(native.hosted_update, "utcnow", return_value=when("2026-12-08T16:00:00Z")),
              patch.object(self.store, "read", side_effect=AssertionError("unexpected private state read"))):
            for mode in ("update", "publish"):
                for sport, replay, options, error in cases:
                    with self.subTest(mode=mode, sport=sport, replay=replay, options=options):
                        with self.assertRaisesRegex(StateError, error):
                            self.invoke(mode, sport, replay_date=replay, **options)
        self.acquire.assert_not_called()
        self.seal.assert_not_called()
        self.publish.assert_not_called()

    def test_cli_passes_replay_date_and_verified_candidate_to_publisher(self):
        env = {"CLOUD_RUN_JOB": "sportsrank-archive-publish", "CLOUD_RUN_EXECUTION": "sportsrank-archive-publish-abc12",
               "SPORTSRANK_CODE_SHA": self.revision, "CFBD_API": "", "CFBD_API_KEY": "", "CFBD_PRED_API": ""}
        for sport, replay, candidate in (("cfb", date(2026, 11, 22), None),
                                         ("cbb", date(2026, 12, 1), "candidate-" + "e" * 64)):
            argv = ["native_sport_job.py", "publish", "--sport", sport, "--date", "2026-11-30",
                    "--replay-date", replay.isoformat(), "--dispatch", self.dispatch]
            if candidate is not None:
                argv += ["--verified-candidate", candidate]
            with (self.subTest(sport=sport), patch.dict("os.environ", env), patch("sys.argv", argv),
                  patch.object(native, "run", return_value={}) as run, redirect_stdout(io.StringIO())):
                self.assertEqual(native.main(), 0)
                self.assertEqual(run.call_args.args[4:6], (sport, self.job_date))
                self.assertEqual(run.call_args.kwargs, {"publish_current": False, "replay_date": replay,
                                                        "verified_candidate": candidate})

    def test_inactive_owner_and_busy_execution_block_sources(self):
        cycle = dict(sport="cfb", date=self.job_date.isoformat(), revision=self.revision,
                     publish_current=False, phase="updating", job=native.JOBS["update"],
                     execution=native.JOBS["update"] + "-other")
        native.write(self.store, native.LOCK, cycle, 0)
        with self.assertRaisesRegex(StateError, "still active"):
            self.invoke("update")
        old = self.store.read(native.CONTROL)
        native.write(self.store, native.CONTROL, {"owner": "paused", "revision": self.revision}, old.generation)
        with self.assertRaisesRegex(StateError, "inactive"):
            self.invoke("update")
        self.acquire.assert_not_called()

    def test_hard_stop_stranded_updating_and_publishing_locks_recover_once_execution_finished(self):
        self.acquire.side_effect = lambda *args, **kwargs: None
        # Case 1: stranded "updating" lock with receipt at "verified" (e.g. SIGKILL before promote_staged).
        replay = date(2026, 11, 22)
        manifest = hosted_archives.download_archives(self.store, self.root / "seed-data")
        manifest["candidates"] = native.verified_web_release.hashes(self.root / "seed-data")
        staged = hosted_archives.stage_verified_archives(self.store, self.root / "seed-data", manifest)
        replay_cycle = dict(sport="cfb", date=replay.isoformat(), revision=self.revision,
                            publish_current=False, replay_date=replay.isoformat(), dispatch=self.dispatch)
        replay_key = native.cycle_key(replay_cycle)
        native.write(self.store, replay_key, dict(replay_cycle, phase="verified", staged=staged), 0)
        native.write(self.store, native.LOCK,
                     dict(replay_cycle, phase="updating", job=native.JOBS["update"],
                          execution=native.JOBS["update"] + "-killed1"), 0)

        with self.assertRaisesRegex(StateError, "still active"):
            native.run(self.store, self.root, "update", self.revision, "cfb", self.job_date,
                       self.dispatch, native.JOBS["update"] + "-recover1", replay_date=replay,
                       acquire=self.acquire, seal=self.seal, publish=self.publish,
                       finished=lambda job, execution: False)

        # Once the killed execution finishes, another sport's update is blocked until recovery completes,
        # and recovering update + publish releases the lock for the other sport.
        with self.assertRaisesRegex(StateError, "still needs publication"):
            native.run(self.store, self.root, "update", self.revision, "cbb", self.job_date,
                       self.dispatch, native.JOBS["update"] + "-other", acquire=self.acquire,
                       seal=self.seal, publish=self.publish, finished=lambda job, execution: True)
        ready = native.run(self.store, self.root, "update", self.revision, "cfb", self.job_date,
                           self.dispatch, native.JOBS["update"] + "-recover2", replay_date=replay,
                           acquire=self.acquire, seal=self.seal, publish=self.publish,
                           finished=lambda job, execution: True)
        self.assertEqual(ready["phase"], "ready")
        done = native.run(self.store, self.root, "publish", self.revision, "cfb", self.job_date,
                          self.dispatch, native.JOBS["publish"] + "-recover3", replay_date=replay,
                          acquire=self.acquire, seal=self.seal, publish=self.publish,
                          finished=lambda job, execution: True)
        self.assertEqual(done["phase"], "done")
        self.assertIsNone(self.store.read(native.LOCK).body)

        # Case 2: stranded "publishing" lock with receipt at "ready" (e.g. publisher timeout/SIGKILL).
        daily_cycle = dict(sport="cfb", date=self.job_date.isoformat(), revision=self.revision,
                           publish_current=False, dispatch=self.dispatch)
        daily_key = native.cycle_key(daily_cycle)
        native.write(self.store, daily_key, dict(daily_cycle, phase="ready", archive_pair="1-1"), 0)
        native.write(self.store, native.LOCK,
                     dict(daily_cycle, phase="publishing", job=native.JOBS["publish"],
                          execution=native.JOBS["publish"] + "-killed2"), 0)

        with self.assertRaisesRegex(StateError, "still active"):
            native.run(self.store, self.root, "publish", self.revision, "cfb", self.job_date,
                       self.dispatch, native.JOBS["publish"] + "-recover4",
                       acquire=self.acquire, seal=self.seal, publish=self.publish,
                       finished=lambda job, execution: False)

        with self.assertRaisesRegex(StateError, "still needs publication"):
            native.run(self.store, self.root, "update", self.revision, "cbb", self.job_date,
                       self.dispatch, native.JOBS["update"] + "-other2", acquire=self.acquire,
                       seal=self.seal, publish=self.publish, finished=lambda job, execution: True)

        done_daily = native.run(self.store, self.root, "publish", self.revision, "cfb", self.job_date,
                                self.dispatch, native.JOBS["publish"] + "-recover5",
                                acquire=self.acquire, seal=self.seal, publish=self.publish,
                                finished=lambda job, execution: True)
        self.assertEqual(done_daily["phase"], "done")
        self.assertIsNone(self.store.read(native.LOCK).body)
        self.assertEqual(native.run(self.store, self.root, "update", self.revision, "cbb", self.job_date,
                                    self.dispatch, native.JOBS["update"] + "-other3",
                                    acquire=self.acquire, seal=self.seal, publish=self.publish,
                                    finished=lambda job, execution: True)["status"], "no change")
        self.seal.assert_not_called()

    def test_prepare_logs_net_failure_and_warning_reports_to_stderr(self):
        cases = (
            (dict(status="error", reason="espn timeout"), "ERROR", "error"),
            (dict(status="insufficient_coverage", reason="coverage 0.40 < 0.70", games_counted=100, box_score_games=40),
             "WARNING", "insufficient_coverage"),
            (dict(status="ok", imported=10, fetched=2, errors=["401234: HTTP 500"]), "WARNING", "ok"),
            (dict(status="ok", imported=10, fetched=2, errors=[]), None, None),
        )
        for net_stats, expected_severity, expected_status in cases:
            with self.subTest(net_stats=net_stats):
                err = io.StringIO()
                fake_result = dict(changed=False, updates=[dict(sport="cbb", checkpoint="LIVE", net=net_stats)])
                with (patch.dict("os.environ", {"CFBD_API": "test-key"}),
                      patch.object(native.hosted_update, "prepare_updates", return_value=fake_result),
                      redirect_stderr(err)):
                    self.assertIsNone(native.prepare(self.store, self.root, "cbb", self.job_date))
                logged = err.getvalue().strip()
                if expected_severity is None:
                    self.assertEqual(logged, "")
                else:
                    record = json.loads(logged)
                    self.assertEqual(record["event"], "cbb_net_update")
                    self.assertEqual(record["severity"], expected_severity)
                    self.assertEqual(record["status"], expected_status)
                    self.assertEqual(record["sport"], "cbb")
                    self.assertEqual(record["date"], self.job_date.isoformat())
                    if "reason" in net_stats:
                        self.assertEqual(record["reason"], net_stats["reason"])
                    if net_stats.get("errors"):
                        self.assertEqual(record["error_count"], len(net_stats["errors"]))
                        self.assertEqual(record["errors"], net_stats["errors"])

    def test_deploy_workflow_smoke_checks_fail_immediately_on_legacy_html_links(self):
        from pathlib import Path
        import subprocess

        root = Path(__file__).resolve().parents[1]
        for rel in (".github/workflows/cloud-run-staging.yml", ".github/workflows/firebase-hosting-publish.yml"):
            with self.subTest(workflow=rel):
                text = (root / rel).read_text(encoding="utf-8")
                self.assertNotIn('! grep -q \'\\.html"\'', text)
                self.assertIn('if grep -q \'\\.html"\' "$body"; then', text)
                self.assertIn("exit 1", text)

        # Verify bash semantics: a match on an early iteration must exit 1 even if a later iteration is clean.
        script = (
            'set -euo pipefail\n'
            'for content in \'<a href="/cfb/2026.html">bad</a>\' \'<a href="/cfb/2026">ok</a>\'; do\n'
            '  if printf "%s" "$content" | grep -q \'\\.html"\'; then\n'
            '    exit 1\n'
            '  fi\n'
            'done\n'
        )
        res = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=False)
        self.assertEqual(res.returncode, 1)
