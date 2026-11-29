"""Audit archived BEV/AEV and mask measured games to evaluate final-score fallbacks."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import closing
import csv
from dataclasses import dataclass, field
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import sys
import zlib

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))
from cfb.excitement import matchup_quality

DATA = ROOT / "data"
REPORT = ROOT / "docs/evidence/2026-11-full-excitement-coverage.md"
HOLDOUTS = {"cfb": (2017, 2024, 2025), "cbb": (2017, 2025, 2026)}
CLOSE = {"cfb": 14, "cbb": 6}
METHODS = ("Margin kNN", "Margin + total kNN", "Smooth margin")


def archive(path):
    con = sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    con.row_factory = sqlite3.Row
    return con


def ledger(db, path):
    r = db.execute("SELECT data_zlib FROM provenance_blobs WHERE path=?", (path,)).fetchone()
    if r is None:
        raise ValueError(f"Missing retained pregame ledger {path}")
    return zlib.decompress(r[0]).decode()


def basketball_ledger(db, year, filename):
    path = f"/cbb/seasons/{year}/excitement/{filename}-v1.csv"
    # Multiple schedule projections can coexist. Use the game's own source ID,
    # not a later schedule projection or a display-name/date approximation.
    records = {}
    for row in csv.DictReader(io.StringIO(ledger(db, path))):
        if row["game"] in records:
            raise ValueError(f"Ambiguous pregame edition for {row['game']} in {path}")
        records[row["game"]] = row
    return records


def md_table(header, rows):
    def line(values):
        return "| " + " | ".join(map(str, values)) + " |"
    return "\n".join([line(header), line(["---"] * len(header)), *(line(r) for r in rows)])


def fingerprints(data):
    rows = []
    for sport in ("cfb", "cbb"):
        path = data / f"{sport}-archive.sqlite3"
        with path.open("rb") as f:
            rows.append((path.name, hashlib.file_digest(f, "sha256").hexdigest()))
    return md_table(("Archive", "SHA-256"), rows)


def era(sport, year):
    if sport == "cfb":
        for end, label in ((1896, "1869–96"), (1995, "1897–1995"), (2002, "1996–2002"),
                           (2016, "2003–16"), (2026, "2017–26")):
            if year <= end:
                return label
    else:
        for end, label in ((1980, "1949–80"), (2002, "1981–2002"), (2016, "2003–16"), (2027, "2017–27")):
            if year <= end:
                return label
    return f"{year}"


@dataclass
class Inventory:
    groups: dict = field(default_factory=lambda: defaultdict(Counter))
    measured: list = field(default_factory=list)
    final_only: list = field(default_factory=list)
    scoreless_known_quality: int = 0
    scoreless_mismatch: int = 0


def record(inventory, *, sport, year, division, home, away, bev, prior, aev, tier,
           quality=None, forecast=None, display_precision=.0001):
    final = home is not None and away is not None
    if final and (min(home, away) < 0 or (sport == "cbb" and home == away)):
        raise ValueError("Invalid played final")
    if (home is None) != (away is None) or (aev is not None and not final):
        raise ValueError("Partial or unplayed final with scoring evidence")
    if (aev is not None) != (tier in ("f", "q", "h", "s")):
        raise ValueError("Unlabelled AEV or evidence without a score")
    if any(value is not None and not 0 <= value <= 100 for value in (bev, aev)):
        raise ValueError("Score outside the 0–100 range")
    status = "No final" if not final else "Decided"
    if final and home == away:
        status = "0–0 tie" if home == 0 else "Scoring tie"
    counts = inventory.groups[era(sport, year), division, status]
    counts.update(dict(rows=1, bev=int(bev is not None), prior=int(prior and bev is not None),
                       finals=int(final), aev=int(aev is not None), pbp=int(tier == "f"),
                       period=int(tier in ("q", "h")), sparse=int(tier == "s")))
    if not final:
        return
    margin, total = abs(home - away), home + away
    if tier == "s" and margin:
        inventory.final_only.append((margin, total))
    if sport == "cfb" and home == away == 0 and aev is not None:
        # A 0–0 path fixes regulation suspense at 80. It has no lead changes,
        # winner comeback, surprise or overtime. Only prior matchup quality varies.
        if not 80 <= aev <= 83:
            raise ValueError("Scoreless final outside its analytic range")
        if quality is not None:
            inventory.scoreless_known_quality += 1
            inventory.scoreless_mismatch += int(abs(aev - (80 + 3 * quality)) > display_precision / 2 + 1e-8)
    if tier == "f":
        bonus = np.nan
        if quality is not None:
            winner_spread = (forecast or 0.) * np.sign(home - away)
            surprise = np.clip(-winner_spread / CLOSE[sport], 0, 1) if home != away else 0.
            bonus = 3 * (quality + surprise)
        inventory.measured.append((year, margin, total, aev, bonus, prior))


def inspect_archive(db, sport):
    out = Inventory()
    schools = {r["school_id"]: r for r in db.execute("SELECT * FROM schools")}
    seasons = list(db.execute("SELECT year,is_ranked FROM seasons ORDER BY year"))
    for year, ranked in seasons:
        if sport == "cfb":
            football = json.loads(ledger(db, f"/cfb/years/{year}/excitement/bev-v1.json"))
            if not ranked:
                early = {str(r["game"]): r for r in football["games"]}
                for g in db.execute("SELECT * FROM early_excitement_games WHERE year=? ORDER BY entry_id", (year,)):
                    pre = early[g["source_game"]]
                    hr, ar = pre["home_rank"], pre["away_rank"]
                    quality = matchup_quality(hr, ar) if hr and ar else None
                    record(out, sport=sport, year=year, division="Pre-ranking / unclassified",
                           home=g["home_score"], away=g["away_score"], bev=g["bev"], prior=bool(g["bev_basis"]),
                           aev=g["aev"], tier="s" if g["aev_evidence"] == "Final score only" else "",
                           quality=quality, forecast=pre["home_margin"], display_precision=.1)
                continue
            qualified = {tuple(r["matchup"][:4]): r["forecast"] for r in football["games"]}
            baselines = {tuple(r["matchup"][:4]): r for r in football.get("pregame_baselines_v1", ())}
        else:
            qualified = basketball_ledger(db, year, "bev")
            baselines = basketball_ledger(db, year, "baselines")
        roster = {r[0] for r in db.execute("""SELECT school_id FROM checkpoints JOIN rankings USING(checkpoint_id)
                                              WHERE year=? AND code=?""", (year, "PRESEASON" if sport == "cfb" else "W0"))}
        source_roster = {schools[s]["provider_id"] for s in roster}
        for g in db.execute("SELECT * FROM games WHERE year=? ORDER BY game_id", (year,)):
            home, away = g["home_school_id"], g["away_school_id"]
            prior = g["bev_basis"] == "b"
            if sport == "cfb":
                key = g["week"], schools[home]["canonical_name"], schools[away]["canonical_name"], bool(g["neutral_site"])
                sides = (g["home_division"], g["away_division"])
                if sides == ("fbs", "fbs") or (sides == ("", "") and home in roster and away in roster):
                    division = "FBS–FBS"
                elif "fcs" in sides:
                    division = "FBS–FCS"
                else:
                    division = "Other / unspecified opponent"
            else:
                key = g["provider_game_id"]
                source = baselines.get(key) if prior else qualified.get(key)
                if source and source["home_id"].isdecimal() and source["away_id"].isdecimal():
                    n = int(int(source["home_id"]) in source_roster) + int(int(source["away_id"]) in source_roster)
                else:
                    n = int(home in roster) + int(away in roster)
                division = ("Outside D-I roster", "D-I–other", "D-I–D-I")[n]
            score = g["aev"]
            tier = g["aev_evidence"]
            if bool(g["aev_estimated"]) != (tier in ("q", "h", "s")):
                raise ValueError(f"Star/evidence disagreement at game {g['game_id']}")
            quality = forecast = None
            if tier == "f" or g["home_score"] == g["away_score"] == 0:
                pre = baselines.get(key) if prior else qualified.get(key)
                if pre:
                    if prior:
                        quality = float(pre["quality"]) if pre.get("quality") is not None else None
                    else:
                        quality = matchup_quality(int(pre["home_rank"]), int(pre["away_rank"]))
                        forecast = float(pre["home_margin"])
            record(out, sport=sport, year=year, division=division, home=g["home_score"], away=g["away_score"],
                   bev=g["bev"] / 10 if g["bev"] is not None else None, prior=prior,
                   aev=score / 10000 if score is not None else None, tier=tier, quality=quality, forecast=forecast)
    return out


def neighbors(train, targets, query, dimensions):
    """50 nearest games, including every point tied at the cutoff distance."""
    train = train[:, :dimensions]
    query = query[:, :dimensions]
    scale = np.maximum(1., np.diff(np.percentile(train, [25, 75], axis=0), axis=0)[0])
    locations, groups, counts = np.unique(train, axis=0, return_inverse=True, return_counts=True)
    sums = np.bincount(groups, weights=targets)
    unique, inverse = np.unique(query, axis=0, return_inverse=True)
    means = []
    for point in unique:
        distances = (((locations - point) / scale) ** 2).sum(axis=1)
        order = np.argsort(distances, kind="stable")
        i = np.searchsorted(np.cumsum(counts[order]), min(50, len(targets)))
        boundary = distances[order[i]]
        take = (distances < boundary) | np.isclose(distances, boundary, rtol=1e-12, atol=1e-15)
        means.append(sums[take].sum() / counts[take].sum())
    return np.array(means)[inverse]


def smooth_basis(points, close):
    margin = points[:, 0]
    return np.column_stack((np.ones(len(margin)), np.exp(-margin / close), np.exp(-margin / (2 * close))))


def fold(data, year, sport, known_bonus):
    # Only measured, decided games provide a label. Earlier held-out seasons
    # may enter a later fold once complete. Never fit a scale on the test rows.
    population = data[data.margin > 0]
    if known_bonus:
        population = population.dropna(subset=["bonus"])
    train, test = population[population.year < year], population[population.year == year]
    if train.empty or test.empty:
        raise ValueError(f"Insufficient measured support for {sport} {year}")
    features = ["margin", "total"]
    x, query = train[features].to_numpy(), test[features].to_numpy()
    target = train.aev.to_numpy() - (train.bonus.to_numpy() if known_bonus else 0)
    coeff = np.linalg.lstsq(smooth_basis(x, CLOSE[sport]), target, rcond=None)[0]
    estimates = (neighbors(x, target, query, 1), neighbors(x, target, query, 2), smooth_basis(query, CLOSE[sport]) @ coeff)
    predictions = test[["year", "aev"]].copy()
    for method, values in zip(METHODS, estimates, strict=True):
        predictions[method] = np.clip(values + (test.bonus.to_numpy() if known_bonus else 0), 0, 100)
    return predictions, len(train)


def error_stats(test, method):
    signed = test[method] - test.aev
    absolute = signed.abs()
    # Average ranks give tied margins/predictions equal rank. No SciPy required.
    rho = test[method].rank().corr(test.aev.rank())
    p80, p95 = np.percentile(absolute, [80, 95])
    return (len(test), f"{absolute.mean():.2f}", f"{signed.mean():+.2f}", f"{rho:.3f}", f"{p80:.2f}", f"{p95:.2f}")


COLUMNS = ("rows", "bev", "prior", "finals", "aev", "pbp", "period", "sparse")
HEADERS = ("Rows", "BEV", "Prior BEV", "Two scores", "AEV", "PBP", "Period*", "Final*")


def evaluate(data=DATA):
    summaries, inventory_rows, pooled_rows, years, tail_rows = [], [], [], [], []
    support, ties = [], None
    for sport, tag in (("cfb", "CFB"), ("cbb", "CBB")):
        with closing(archive(data / f"{sport}-archive.sqlite3")) as db:
            audit = inspect_archive(db, sport)
        total = sum(audit.groups.values(), Counter())
        summaries.append((tag, *(total[k] for k in COLUMNS)))
        for key, counts in sorted(audit.groups.items()):
            inventory_rows.append((tag, *key, *(counts[k] for k in COLUMNS)))
        measured = pd.DataFrame(audit.measured, columns=["year", "margin", "total", "aev", "bonus", "prior"])
        for known_bonus, tier in ((False, "Final only"), (True, "Final + pregame")):
            held = []
            for year in HOLDOUTS[sport]:
                test, ntrain = fold(measured, year, sport, known_bonus)
                held.append(test)
                if not known_bonus:
                    years.append((tag, year, ntrain, *error_stats(test, METHODS[0])))
            pooled = pd.concat(held, ignore_index=True)
            for method in METHODS:
                pooled_rows.append((tag, tier, method, *error_stats(pooled, method)))
        pairs = np.array(audit.final_only)
        ref = measured[measured.margin > 0][["margin", "total"]].to_numpy()
        outside = ((pairs < ref.min(axis=0)) | (pairs > ref.max(axis=0))).any(axis=1)
        support.append((tag, int(measured.year.min()), len(measured), int(measured.bonus.isna().sum()),
                        len(pairs), int(outside.sum())))
        for status in ("0–0 tie", "Scoring tie"):
            tied = sum((v for k, v in audit.groups.items() if k[2] == status), Counter())
            if sport == "cfb":
                tail_rows.append((status, tied["rows"], tied["aev"], tied["pbp"]))
        if sport == "cfb":
            ties = audit.scoreless_known_quality, audit.scoreless_mismatch
    covered = all(rows == bev and finals == aev for _, rows, bev, _, finals, aev, *_ in summaries)
    headline = ("Every normalized fixture in this snapshot has BEV. Every row with both final scores has AEV."
                if covered else "The archived fixture and score counts below identify remaining coverage gaps.")
    return "\n\n".join([
        "# Full-archive game excitement coverage",
        "## What the archives cover",
        headline + " The final-only estimates carry appreciable uncertainty, especially in the upper error tail. "
        "The separate early football table contributes to the totals. These counts supersede the smaller historical "
        "guide inventory in [#185](https://github.com/arkar16/sportsrank/issues/185).",
        md_table(("Sport", *HEADERS), summaries),
        "The unit is an archive game row, including rematches and retained fixtures awaiting a verified final. "
        "‘Two scores’ counts the archived finals. SQLite lacks a complete disposition history to independently certify every "
        "provider record as played, cancelled, postponed or forfeited. Missing scores establish only that a final is unavailable. "
        "Do not infer additional games from standing totals. PBP means measured play-by-play. A star denotes an estimate. "
        "[Archive writer and fixed-point units](../../web/archive.py)",
        "## Accuracy with the timeline hidden",
        "Three predetermined estimators use only earlier measured, decided games of the same sport. Mask period scores, overtime "
        "and play-by-play for every test game. The first tier also hides pregame information and targets total measured AEV. "
        "The second subtracts the frozen pregame quality bonus and the spread-based surprise bonus before fitting, then restores "
        "the held-out game's bonuses using its retained checkpoint and observed winner. A pregame baseline supplies quality "
        "and zero spread-based surprise. Rows without a retained bonus are eligible only for the first tier.",
        "Both nearest-neighbour candidates average at least 50 games (or all if fewer), retaining everyone tied at the cutoff. "
        "The first uses absolute final margin. The second adds combined final points with training-only IQR scaling. The smooth "
        "candidate fits an intercept and two exponential margin curves by least squares, at the sport's closeness scale and "
        "twice that scale. All predictions are bounded to 0–100. These are validation candidates, separate from the frozen "
        "published references. [Accepted scoring calculations](../plans/2026-game-excitement-scoring-v1.md)",
        "Each test fold is an entire season. Pool held-out games for the table. Bias is predicted minus measured AEV in points. "
        "Spearman ρ uses average ranks for ties. P80 and P95 are empirical absolute errors in AEV points.",
        md_table(("Sport", "Masked input tier", "Estimator", "Test games", "MAE", "Bias", "ρ", "P80", "P95"), pooled_rows),
        "### Margin-only results by season",
        md_table(("Sport", "Test season", "Earlier training games", "Test games", "MAE", "Bias", "ρ", "P80", "P95"), years),
        "Basketball uses season-ending years. Each fold fits on years strictly before its test year. The previously inspected "
        "2025 panel is chronological, and cannot serve as a new prospective confirmation. Partial active seasons supply no test games.",
        "### Limits by evidence tier",
        "Play-by-play supplies the target. The archives store one published AEV per game. They do not contain matched quarter/halftime "
        "scorelines and play-by-play targets to rerun a period-masking trial. MAE, bias, ρ, P80 and P95 for that tier are consequently "
        "unavailable here. Treating published period or final estimates as ground truth would understate uncertainty. "
        "ADR-0021 separately qualified football quarters at MAE ≤5, |bias| ≤2 and ρ ≥0.90 and basketball halftime at MAE ≤7, "
        "|bias| ≤2 and ρ ≥0.85. Those are release thresholds specific to each period tier. The final-only rows above have their "
        "own observed error distributions. [Accepted tier decisions](../adr/0021-define-versioned-game-excitement-scores.md)",
        md_table(("Sport", "First measured season", "Measured games", "Missing frozen bonus", "Decided final-only games",
                  "Outside measured margin or total range"), support),
        "Range checks use the full measured archive to describe historical support. They are separate from model fitting. "
        "Even an in-range scoreline can conceal very different game paths. There is no per-game overtime flag in the normalized "
        "inventory for a reliable OT-only error estimate.",
        md_table(("Historical football final", "Games", "Numeric AEV", "Measured PBP"), tail_rows),
        f"For verified 0–0 regulation finals the path gives 80 suspense points plus 0–3 pregame quality points. "
        f"All archived scoreless AEVs fit that range. Retained quality inputs reproduce "
        f"{ties[0] - ties[1]:,}/{ties[0]:,} scoreless values where available, at their stored precision. "
        "This is an arithmetic check. No measured historical tied final supplies a rank-correlation or error bound. For scoring "
        "ties use a regulation-only reference, with verified overtime sequences truncated at the end of regulation. A modern OT "
        "winner must never be relabelled as a historical tied final. Preserve published starred tie scores pending richer evidence.",
        "## Coverage by era, opponent classification and result",
        "Football breaks at the ranked archive, the modern overtime era and the first measured seasons. Historical FBS labels "
        "use the fixture's classification flags. When both flags are blank, the opening roster identifies ranked pairs. "
        "Early rows have no stored division. Basketball uses the "
        "season-opening roster and the source IDs in retained ledgers where available. The classifications describe that season. "
        "‘No final’ includes still-scheduled fixtures and unresolved historical rows. Each row contributes to exactly one stratum.",
        md_table(("Sport", "Era", "Opponent classification", "Result", *HEADERS), inventory_rows),
        "## Owner decision",
        "Keep the richest evidence for each game and its basis label. Use the per-sport margin reference as the simple final-only "
        "comparator. Combined final points offer no pooled MAE improvement over margin alone in either sport. Restoring "
        "known pregame bonuses helps both sports, while the largest errors remain material. Historical accuracy remains open. "
        "Set any new final-tier release bounds on a separately reserved sample with appropriate historical and overtime support. "
        "[Proposed coverage ADR](../adr/0035-full-archive-excitement-coverage.md)",
        "## Reproduction",
        "```sh\nuv run --locked python scripts/evaluate_full_excitement_coverage.py --check\n```",
        "Omit `--check` to regenerate. The script opens only these data sources, read-only.",
        fingerprints(data),
    ]) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="compare generated Markdown to the checked-in evidence")
    args = parser.parse_args()
    report = evaluate()
    if args.check:
        if REPORT.read_bytes() != report.encode():
            raise SystemExit("Excitement evidence differs. Regenerate and review.")
        print("Excitement evidence matches", REPORT.name)
    else:
        REPORT.write_text(report, encoding="utf-8")
        print("Wrote", REPORT.name)


if __name__ == "__main__":
    main()
