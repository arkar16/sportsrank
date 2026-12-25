"""A Google scheduled cycle verifies, promotes and publishes one private archive pair."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import date
import json
import os
from pathlib import Path
import re
import sys
from time import monotonic
from types import SimpleNamespace

from scripts import hosted_archives, hosted_update, verified_web_release
from scripts.hosted_state import GcsStore, StateError
from web.archive_weekly import BasketballFixtureConflict
from web.release_binding import candidate_id

CONTROL = "state/native/control.json"
LOCK = "state/native/lock.json"
JOBS = {"update": "sportsrank-archive-update", "publish": "sportsrank-archive-publish"}


def read(store, key):
    obj = store.read(key)
    return (json.loads(obj.body) if obj.body is not None else {}), obj.generation


def write(store, key, payload, generation):
    return store.write(key, json.dumps(payload, sort_keys=True, separators=(",", ":")).encode(), generation)


def enabled(store, revision):
    control, _ = read(store, CONTROL)
    if control != {"owner": "cloud-run", "revision": revision}:
        raise StateError("Native scheduling is inactive for this source revision")


@contextmanager
def timed_step(name, cycle):
    context = {"step": name, "sport": cycle["sport"], "date": cycle["date"]}
    print(json.dumps({**context, "status": "started"}), flush=True)
    started = monotonic()
    try:
        yield
    except Exception as exc:
        print(json.dumps({**context, "status": "failed", "error_type": type(exc).__name__,
                          "seconds": round(monotonic() - started, 2)}), flush=True)
        raise
    print(json.dumps({**context, "status": "completed", "seconds": round(monotonic() - started, 2)}),
          flush=True)


def execution_finished(job, execution):
    import google.auth
    from google.auth.transport.requests import AuthorizedSession

    if job not in JOBS.values() or not re.fullmatch(re.escape(job) + r"-[a-z0-9-]+", execution):
        raise StateError("Invalid recorded Cloud Run execution")
    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    endpoint = f"https://run.googleapis.com/v2/projects/sportsrank-837af/locations/us-central1/jobs/{job}/executions/{execution}"
    with AuthorizedSession(creds) as session:
        response = session.get(endpoint, timeout=30, allow_redirects=False)
        if response.status_code != 200:
            raise StateError("Unable to establish whether the previous Google execution finished")
        return bool(response.json().get("completionTime"))


def cycle_key(cycle):
    if cycle.get("publish_current"):
        return f"state/native/cycles/bootstrap/{cycle['revision']}.json"
    if cycle.get("replay_date"):
        return f"state/native/cycles/{cycle['sport']}/replay-{cycle['replay_date']}.json"
    return f"state/native/cycles/{cycle['sport']}/{cycle['date']}.json"


def take_lock(store, cycle, mode, execution, finished):
    lock, gen = read(store, LOCK)
    if lock:
        same_cycle = cycle_key(lock) == cycle_key(cycle) and lock["revision"] == cycle["revision"]
        if lock["phase"] in ("updating", "publishing") and not finished(lock["job"], lock["execution"]):
            raise StateError("Another SportsRank execution is still active")
        if not same_cycle:
            previous, _ = read(store, cycle_key(lock))
            if previous and previous.get("phase") != "done":
                raise StateError("Another verified cycle still needs publication")
    phase = "updating" if mode == "update" else "publishing"
    payload = dict(cycle, phase=phase, job=JOBS[mode], execution=execution)
    return write(store, LOCK, payload, gen)


def prepare(store, root, sport, day, *, replay_date=None):
    args = SimpleNamespace(sport=sport, mode="auto", force=False, dry_run=False, replay_date=replay_date,
                           timer_date=day if replay_date is None else None, no_contest=False, data=root / "data",
                           archive_manifest=root / ".sportsrank/hosted/archives.json")
    timer_owner = None
    if replay_date is None:
        if not os.environ.get("CFBD_API") or (sport == "cfb" and not os.environ.get("CFBD_PRED_API")):
            raise StateError("Required job-scoped sports credential unavailable")
        timer_owner = f"gcp:{sport}:{day.isoformat()}"
    result = hosted_update.prepare_updates(args, store, timer_owner=timer_owner)
    for update in result.get("updates", []):
        for change in update.get("resolved_opponents", []):
            print(json.dumps(dict(event="basketball_fixture_review", decision="staged",
                                  date=day.isoformat(), **change)), flush=True)
        net = update.get("net")
        if isinstance(net, dict) and (net.get("status") != "ok" or net.get("errors")):
            report = dict(
                event="cbb_net_update",
                severity="ERROR" if net.get("status") == "error" else "WARNING",
                sport=update.get("sport", sport),
                date=day.isoformat(),
                status=net.get("status", "unknown"),
            )
            if net.get("reason"):
                report["reason"] = net["reason"]
            if net.get("errors"):
                report["error_count"] = len(net["errors"])
                report["errors"] = list(net["errors"])[:20]
            for key in ("games_counted", "box_score_games", "imported", "fetched", "missing_source_ids"):
                if key in net:
                    report[key] = net[key]
            print(json.dumps(report, sort_keys=True), file=sys.stderr, flush=True)
    if result.get("status") == "duplicate timer delivery":
        raise StateError("The previous clock already claimed this cycle")
    if not result["changed"]:
        return None
    return json.loads(args.archive_manifest.read_bytes())


def run(store, root, mode, revision, sport, day, dispatch, execution, *,
        publish_current=False, replay_date=None, verified_candidate=None, acquire=prepare,
        seal=verified_web_release.seal, publish=None, finished=execution_finished):
    if (not re.fullmatch(r"[0-9a-f]{40}", revision) or sport not in hosted_archives.SPORTS
            or not re.fullmatch(r"[0-9a-fA-F-]{32,36}", dispatch)):
        raise StateError("Invalid Google cycle identity")
    if mode not in JOBS or not re.fullmatch(re.escape(JOBS[mode]) + r"-[a-z0-9-]+", execution):
        raise StateError("A named SportsRank Cloud Run Job execution is required")
    if replay_date is not None:
        if publish_current:
            raise StateError("Cannot combine a retained replay with publish_current")
        today = hosted_update.utcnow().astimezone(hosted_update.EASTERN).date()
        hosted_update.validate_replay(sport, replay_date, today, "auto", False)
        day = replay_date
    if sport == "cbb" and replay_date is not None:
        if not isinstance(verified_candidate, str) or not re.fullmatch(
            r"candidate-[a-f0-9]{64}", verified_candidate
        ):
            raise StateError("Basketball replay requires a verified candidate identifier")
    elif verified_candidate is not None:
        raise StateError("A verified candidate is only allowed for basketball replay")
    enabled(store, revision)
    cycle = dict(sport=sport, date=day.isoformat(), revision=revision, publish_current=publish_current)
    if replay_date is not None:
        cycle["replay_date"] = day.isoformat()
    if verified_candidate is not None:
        cycle["verified_candidate"] = verified_candidate
    key = cycle_key(cycle)
    journal, gen = read(store, key)
    if publish_current and journal:
        cycle["date"] = journal["date"]
        cycle["sport"] = journal["sport"]
    if journal and any(journal.get(k) != v for k, v in cycle.items()):
        raise StateError("This cycle belongs to another source revision or verified candidate")
    if journal.get("phase") == "done":
        # A crash can occur after recording success and before releasing the matching lock.
        lock, lock_gen = read(store, LOCK)
        if lock and all(lock.get(k) == v for k, v in cycle.items()):
            store.discard(LOCK, lock_gen)
        return journal
    if mode == "publish" and journal.get("phase") != "ready":
        raise StateError("No verified archive promotion is ready for publication")
    if mode == "update" and journal.get("phase") == "ready":
        return journal
    if (mode == "update" and not journal and not publish_current and replay_date is None and
            day != hosted_update.utcnow().astimezone(hosted_update.EASTERN).date()):
        raise StateError("A new acquisition requires today's Eastern date")
    lock_gen = take_lock(store, dict(cycle, dispatch=dispatch), mode, execution, finished)
    try:
        enabled(store, revision)
        if read(store, key)[1] != gen:
            raise StateError("Cycle advanced while awaiting the archive lock")
        if mode == "update":
            if journal.get("phase") != "verified":
                if publish_current:
                    manifest = hosted_archives.download_archives(store, root / "data", resume=False)
                    manifest["candidates"] = {s: e["sha256"] for s, e in manifest["archives"].items()}
                else:
                    with timed_step("acquisition", cycle):
                        if replay_date is None:
                            manifest = acquire(store, root, sport, day)
                        else:
                            manifest = acquire(store, root, sport, day, replay_date=replay_date)
                if manifest is None:
                    result = dict(cycle, phase="done", status="no change", dispatch=dispatch)
                    write(store, key, result, gen)
                    store.discard(LOCK, lock_gen)
                    return result
                if (verified_candidate is not None
                        and candidate_id(revision, manifest["candidates"]) != verified_candidate):
                    raise StateError("Archive pair differs from the fully verified basketball candidate")
                with timed_step("verify_and_seal", cycle):
                    seal(store, root, revision, manifest["candidates"])
                staged = hosted_archives.stage_verified_archives(store, root / "data", manifest)
                journal = dict(cycle, phase="verified", staged=staged, dispatch=dispatch)
                gen = write(store, key, journal, gen)
            enabled(store, revision)
            with timed_step("promote_archives", cycle):
                pair = hosted_archives.promote_staged(store, journal["staged"])
            result = dict(cycle, phase="ready", archive_pair=pair, dispatch=dispatch)
            write(store, key, result, gen)
            write(store, LOCK, dict(cycle, phase="ready", dispatch=dispatch), lock_gen)
        else:
            if publish is None:
                from scripts.native_publisher import publish
            pair = journal["archive_pair"]
            with timed_step("deploy_and_check_live", cycle):
                release = publish(store, root, revision, pair)
            if release != f"{revision}-{pair}":
                raise StateError("Live service did not confirm the requested release")
            published, _ = read(store, hosted_archives.RELEASE)
            if "pending" in published:
                raise StateError("Another private promotion has started")
            verified_web_release.acknowledge(store, revision, published["archives"], pair)
            result = dict(cycle, phase="done", release=release, archive_pair=pair, dispatch=dispatch)
            write(store, key, result, gen)
            store.discard(LOCK, lock_gen)
        return result
    except Exception:
        # Ordinary acquisition errors release the shared writer, including independent data conflicts.
        # An accepted candidate survives failures and can resume without another acquisition.
        current, _ = read(store, key)
        if current.get("phase") in ("verified", "ready"):
            write(store, LOCK, dict(cycle, phase=current["phase"], dispatch=dispatch), lock_gen)
        else:
            store.discard(LOCK, lock_gen)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=JOBS)
    parser.add_argument("--sport", choices=hosted_archives.SPORTS, required=True)
    parser.add_argument("--date", type=date.fromisoformat, required=True)
    parser.add_argument("--replay-date", type=date.fromisoformat, default=None)
    parser.add_argument("--verified-candidate", help="Candidate identifier from full basketball recovery verification")
    parser.add_argument("--dispatch", required=True)
    parser.add_argument("--publish-current", action="store_true")
    args = parser.parse_args()
    try:
        if os.environ.get("CLOUD_RUN_JOB") != JOBS[args.mode]:
            raise StateError("Incorrect SportsRank job identity for this operation")
        if args.mode == "publish" and any(os.environ.get(k) for k in ("CFBD_API", "CFBD_API_KEY", "CFBD_PRED_API")):
            raise StateError("Public release job received an unexpected sports credential")
        result = run(GcsStore("gs://sportsrank-private-inputs"), Path.cwd(), args.mode,
                     os.environ.get("SPORTSRANK_CODE_SHA", ""), args.sport, args.date, args.dispatch,
                     os.environ.get("CLOUD_RUN_EXECUTION", ""), publish_current=args.publish_current,
                     replay_date=args.replay_date, verified_candidate=args.verified_candidate)
    except Exception as exc:
        message = str(exc) if isinstance(exc, StateError) else type(exc).__name__
        failure = dict(status="failed", error=message)
        if isinstance(exc, BasketballFixtureConflict):
            failure.update(event="basketball_fixture_review", decision="blocked",
                           date=args.date.isoformat(), **exc.review)
        print(json.dumps(failure), file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
