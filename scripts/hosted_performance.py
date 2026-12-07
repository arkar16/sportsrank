"""Build the active football report from compact archive finals and retained pregame lines."""
from collections import defaultdict
from decimal import Decimal
import json
import zlib

from cfb import market_lines, performance
from cfb.forecast_record import ForecastSelection, GameIdentity, grade_margin


def _store_blob(db, name, content_type, data):
    db.execute("INSERT OR REPLACE INTO performance_blobs VALUES (?,?,?)",
               (name, content_type, zlib.compress(data, 9)))


def _merge_quotes(db, market):
    blob = db.execute("SELECT data_zlib FROM performance_blobs WHERE name='market-lines.json'").fetchone()
    rows = market_lines.MarketLines(json.loads(zlib.decompress(blob[0]))).observations if blob else []
    quotes = {(r["season"], r["game_id"]): r for r in rows}
    for r in market.observations:
        key = r["season"], r["game_id"]
        if key not in quotes or (quotes[key]["home_handicap"] is None and r["home_handicap"] is not None):
            quotes[key] = r
    return quotes


def refresh_performance(db, year, market, previously_priced):
    quotes = _merge_quotes(db, market)
    last = db.execute("SELECT report_json_zlib FROM performance_seasons WHERE year=?", (year,)).fetchone()
    old = json.loads(zlib.decompress(last[0])) if last and last[0] else {}
    retained = {(r["week"], r["home"], r["away"]): r for r in old.get("games", [])}
    games, upcoming, grades = [], [], []
    by_week = defaultdict(list)
    counts = defaultdict(lambda: dict.fromkeys(performance.COUNTS, 0))
    for g in db.execute("""
        SELECT g.*,h.canonical_name AS home,a.canonical_name AS away FROM games g
        JOIN schools h ON h.school_id=g.home_school_id JOIN schools a ON a.school_id=g.away_school_id
        WHERE year=? ORDER BY week,g.game_id
    """, (year,)):
        week, home, away = g["week"], g["home"], g["away"]
        final = g["home_score"] is not None
        if (g["home_division"], g["away_division"]) != ("fbs", "fbs"):
            if final:
                counts[week]["non_fbs_games"] += 1
            continue
        pid = g["provider_game_id"] or g["excitement_source_game"] or f"archive:{g['game_id']}"
        handicap = g["home_handicap"]
        prior = retained.get((week, home, away), {})
        row = dict.fromkeys(performance.GAME_COLUMNS)
        row.update(week=week, home=home, away=away, game_id=pid, neutral_site=bool(g["neutral_site"]),
                   game_date=g["game_date"], home_score=g["home_score"], away_score=g["away_score"])
        if handicap is not None:
            margin = -Decimal(handicap).scaleb(-2)
            source = prior.get("prediction_source") or ("Saved spread" if g["game_id"] in previously_priced else "Reconstructed")
            row.update(home_handicap=str(-margin), prediction_source=source, rating_checkpoint=prior.get("rating_checkpoint"),
                       predicted_winner=home if margin > 0 else away if margin < 0 else prior.get("predicted_winner") or "Pick'em")
        if not final:
            if handicap is None:
                continue
            row["status"] = "Pending result"
        elif handicap is None:
            counts[week]["missing_predictions"] += 1
            row["status"] = "Missing prediction / preceding rating"
        else:
            ident = GameIdentity(pid, year, week, home, away, "fbs", "fbs", row["neutral_site"])
            actual = Decimal(g["home_score"] - g["away_score"])
            selection = (ForecastSelection.HOME if margin > 0 else ForecastSelection.AWAY if margin < 0
                         else ForecastSelection.LEGACY_UNKNOWN if row["predicted_winner"] == "Unknown (zero line)"
                         else ForecastSelection.PICKEM)
            grade = grade_margin(ident, margin, actual, selection)
            grades.append(grade)
            by_week[week].append(grade)
            counts[week]["saved_predictions" if source == "Saved spread" else "reconstructed_predictions"] += 1
            row.update(actual_home_margin=str(actual), absolute_error=str(grade.absolute_error), status="Evaluated",
                       straight_up=grade.straight_up.value, cors_line_coverage=grade.coverage.value)
        quote_key = (year, pid)
        quote = quotes.get(quote_key)
        if quote and (home, away) != (quote["home"], quote["away"]):
            if (home, away) != (quote["away"], quote["home"]):
                raise ValueError("Market quotation and fixture identities differ")
            # Compare and publish the quote in the same orientation as the archive.
            line = quote["home_handicap"]
            quote = quotes[quote_key] = dict(quote, home=home, away=away,
                                            home_handicap=str(Decimal(line).copy_negate()) if line is not None else None)
        row.update(market_lines.compare(row, quote, year))
        (games if final else upcoming).append(row)
    weekly = [dict(week=w, **performance._summary(by_week[w]), **counts[w],
                   **market_lines.summarize([g for g in games if g["week"] == w])) for w in sorted(counts)]
    summary = {**performance._summary(grades), **market_lines.summarize(games),
               **{k: sum(c[k] for c in counts.values()) for k in performance.COUNTS}}
    report = dict(schema_version=performance.SCHEMA, market_policy=market_lines.POLICY, season=year,
                  from_week=min(counts, default=0), through_week=max(counts, default=0), summary=summary,
                  weekly=weekly, games=games, upcoming=upcoming, sources=old.get("sources", []))
    merged = market_lines.MarketLines(dict(schema=market_lines.SCHEMA, policy=market_lines.POLICY,
                                          observations=list(quotes.values())))
    _store_blob(db, "market-lines.json", "application/json; charset=utf-8", merged.to_bytes())
    db.execute("INSERT OR REPLACE INTO performance_seasons VALUES (?,?,?)",
               (year, json.dumps(summary), zlib.compress(json.dumps(report, separators=(",", ":")).encode(), 9)))
    summaries = [dict(season=y, **json.loads(raw)) for y,raw in
                 db.execute("SELECT year,summary_json FROM performance_seasons ORDER BY year")]
    columns = ("season", *performance.WEEK_COLUMNS[1:], *market_lines.SUMMARY_COLUMNS)
    _store_blob(db, "seasons.csv", "text/csv; charset=utf-8", performance._csv(summaries, columns).encode())
    return {"graded": len(grades), "upcoming": len(upcoming)}
