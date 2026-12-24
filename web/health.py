"""Release identity and per-sport data freshness for the health endpoint."""

from datetime import datetime, timezone


def health_payload(con, release_id, now=None):
    now = now or datetime.now(timezone.utc)
    if now.utcoffset() is None:
        raise ValueError("Health check time requires a UTC offset")
    stamps = dict(con.execute("SELECT slug,updated_at FROM sports"))
    sports = {}
    for slug in ("cfb", "cbb"):
        stamp = stamps.get(slug)
        age = None
        if stamp:
            try:
                updated = datetime.fromisoformat(stamp)
                if updated.utcoffset() is not None:
                    age = max(0, int((now - updated).total_seconds()))
            except ValueError:
                pass  # A malformed source timestamp has unknown freshness.
        sports[slug] = dict(updated_at=stamp, age_seconds=age)
    return dict(status="ok", release_id=release_id, sports=sports)
