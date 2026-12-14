"""Submit the authenticated contest's missing future picks, reconciling uncertain writes read-only."""
from datetime import datetime
from decimal import Decimal
import json

from .hosted_state import StateError


URL = "https://predictionsapi.collegefootballdata.com/api/picks"


def read_slate(transport):
    rows = json.loads(transport("GET", URL), parse_float=Decimal)
    if not isinstance(rows, list):
        raise StateError("Unexpected contest slate")
    slate = {}
    for r in rows:
        if (not isinstance(r, dict) or type(r.get("id")) is not int or r["id"] in slate or
                any(k not in r for k in ("season", "seasonType", "week", "homeTeam", "awayTeam", "pick"))):
            raise StateError("Unexpected or ambiguous contest fixture")
        if r["pick"] is not None:
            if type(r["pick"]) not in (Decimal, int) or not Decimal(r["pick"]).is_finite():
                raise StateError("Unexpected contest pick")
            r["pick"] = str(r["pick"])
        slate[r["id"]] = r
    return slate


def _matches(expected, row):
    return row and all(row[k] == expected[k] for k in ("id", "season", "seasonType", "week", "homeTeam", "awayTeam"))


def _align(expected, row):
    if not row:
        return None
    if _matches(expected, row):
        return {k: v for k, v in expected.items() if k != "neutral"}
    if (expected.get("neutral") and row.get("neutralSite") is not False and
            all(row[k] == expected[k] for k in ("id", "season", "seasonType", "week")) and
            (row["homeTeam"], row["awayTeam"]) == (expected["awayTeam"], expected["homeTeam"])):
        spread = -Decimal(expected["pick"])
        aligned = {k: v for k, v in expected.items() if k != "neutral"}
        aligned.update(homeTeam=row["homeTeam"], awayTeam=row["awayTeam"],
                       pick=str(Decimal("0.00") if spread == 0 else spread))
        return aligned
    return None


def _verify(expected, slate):
    receipt = []
    for pick in expected:
        row = slate.get(pick["id"])
        if (not _matches(pick, row) or row["pick"] is None or Decimal(row["pick"]) != Decimal(pick["pick"])):
            raise StateError("Contest readback differs from the attempted slate; reconcile read-only")
        receipt.append({k: row[k] for k in ("id", "season", "seasonType", "week", "homeTeam", "awayTeam", "pick")})
    return receipt


def submit(store, year, cycle_id, candidates, transport, clock):
    prefix = f"state/contest/{year}/"
    key = prefix + cycle_id + ".json"
    # A new cycle cannot replay an uncertain POST from an earlier run.
    lock_key = prefix + "coordinator.json"
    lock = store.read(lock_key)
    coordinator = json.loads(lock.body) if lock.body else {"pending": None, "verified": {}}
    generation = lock.generation

    def save(name, data, old):
        return store.write(name, json.dumps(data, sort_keys=True, separators=(",", ":")).encode(), old)

    def finish(attempt_key, attempt, version, remote):
        receipt = _verify(attempt["intended"], remote)
        attempt.update(status="verified", readback=receipt, verified_at=clock().isoformat())
        save(attempt_key, attempt, version)
        coordinator["verified"].update({str(r["id"]): r["pick"] for r in receipt})
        coordinator["pending"] = None
        return save(lock_key, coordinator, generation)

    if coordinator["pending"]:
        pending = prefix + coordinator["pending"] + ".json"
        obj = store.read(pending)
        if obj.body is None:
            # The claim itself includes the intent if interrupted before the cycle journal.
            attempt = coordinator["attempt"]
        else:
            attempt = json.loads(obj.body)
        generation = finish(pending, attempt, obj.generation, read_slate(transport))
    old = store.read(key)
    if old.body:
        journal = json.loads(old.body)
        if journal["status"] != "verified":
            raise StateError("Contest journal requires read-only reconciliation")
        return len(journal["readback"])
    if not candidates:
        return 0
    remote = read_slate(transport)
    intended, missing = [], []
    for gid, r in remote.items():
        pick = candidates.get(gid)
        if pick is None or datetime.fromisoformat(pick["kickoff"]) <= clock():
            continue
        aligned = _align(pick, r)
        if not aligned or (r.get("startDate") and
                           datetime.fromisoformat(r["startDate"]) != datetime.fromisoformat(pick["kickoff"])):
            diffs = [k for k in ("season", "seasonType", "week", "homeTeam", "awayTeam") if r.get(k) != pick.get(k)]
            if r.get("startDate") and datetime.fromisoformat(r["startDate"]) != datetime.fromisoformat(pick["kickoff"]):
                diffs.append("startDate")
            raise StateError(f"Contest fixture differs from retained source ({gid}: {', '.join(diffs)})")
        known = coordinator["verified"].get(str(gid))
        if known is not None and (r["pick"] is None or Decimal(known) != Decimal(aligned["pick"])):
            raise StateError("Contest has lost or changed a verified pick")
        if r["pick"] is None:
            missing.append({"gameId": gid, "pick": float(aligned["pick"])})
        elif Decimal(r["pick"]) != Decimal(aligned["pick"]):
            raise StateError("Conflicting existing contest pick")
        intended.append(aligned)
    if not intended:
        return 0
    attempt = dict(status="attempted", attempted_at=clock().isoformat(), intended=intended, post=missing)
    coordinator.update(pending=cycle_id, attempt=attempt)
    generation = save(lock_key, coordinator, generation)
    version = save(key, attempt, old.generation)
    # A kickoff can pass while the private writes are in flight. Remove that pick
    # from the durable intent before sending any of the still-future fixtures.
    while missing:
        now = clock()
        expired = {p["gameId"] for p in missing if datetime.fromisoformat(candidates[p["gameId"]]["kickoff"]) <= now}
        if not expired:
            break
        missing = [p for p in missing if p["gameId"] not in expired]
        intended = [p for p in intended if p["id"] not in expired]
        attempt.update(intended=intended, post=missing)
        version = save(key, attempt, version)
    if missing:
        try:
            transport("POST", URL, payload={"picks": missing})
        except Exception:
            # Timeouts can follow server acceptance. Only the subsequent GET establishes success.
            pass
        remote = read_slate(transport)
    finish(key, attempt, version, remote)
    return len(intended)
