"""Reproduce the offline test of dynamic team home advantage (#326)."""
from . import ledger, spread_tables, study, team_venue_study
from .ledger import bounds, table

REPORT = study.ROOT / "docs/evidence/2026-12-team-venue.md"


def contrasts(d):
    rows = []
    for name, item in d["deltas"].items():
        for ref, r in {"Archived": item["rmse"], **item["other_controls"]}.items():
            rows.append([name, ref, f"{r['mean']:+.6f}", f"{r['wins']}/{r['years']}",
                         bounds(r["exact"], 5), bounds(r["simultaneous"], 5), bounds(r["season"], 5),
                         bounds(r["week"], 5), bounds(r["loo"], 5)])
    return table(["Candidate", "Reference", "Δ RMSE", "Better years", "Exact family 95%",
                  "Drawn family 95%", "Season 95%", "Week 95%", "Omit one year"], rows)


def detail(sport, d):
    move, impact = d["movement"], d["intervention"]
    rep, hindsight = d["repeatability"], d["hindsight"]
    return "\n\n".join([
        f"## {sport}",
        f"The independent calculation matched {d['checked']:,} lines on {d['coverage']['validation']:,} "
        f"games. The result perturbation preserved all {impact['before']:,} lines before release "
        f"and changed {impact['later']:,} subsequent non-neutral host terms that year.",
        f"Of {move['n']:,} non-neutral games, {move['host']:,} had prior home and road history for "
        f"the host and {move['both']:,} for both teams. Median host support was {move['median']:.1f} "
        f"effective games on the less common side.",
        table(["Method", "Moved vs archived", "Moved vs league", "Mean absolute change",
               "95th percentile", "Max"],
              [(k, v["moved"], v["vs_league"], f"{v['mean']:.3f}", f"{v['p95']:.2f}", f"{v['max']:.2f}")
               for k, v in move["models"].items()]),
        "### Registered comparisons",
        contrasts(d),
        f"The unshrunk team signal has {rep['n']:,} adjacent team-year pairs. Its pooled correlation "
        f"is {rep['raw']:+.4f}. After centering each season it is {rep['centered']:+.4f}, "
        f"95% {bounds(rep['interval'], 4)}. Dropping both transitions involving any one year gives "
        f"{bounds(rep['omitted'], 4)}.",
        "### Additional diagnostics",
        table(["Method", "Shared picks", "Net correct", "Δ accuracy (pp)", "Season 95% (pp)",
               "Week 95% (pp)", "Eight comparisons 95% (pp)"],
              [(k, v["common"], f"{v['net']:+d}", f"{100*v['mean']:+.3f}",
                *(bounds(100*v[key], 3) for key in ("interval", "week", "simultaneous")))
               for k, v in d["common"].items()]),
        table(["Target year", "Signal correlation", *[f"Net {k}" for k in d["common"]]],
              [(y, f"{r:+.4f}", *(f"{v['years'][y]:+d}" for v in d["common"].values()))
               for y, r in rep["by_year"].items()]),
        table(["Team role", "Team appearances", "Error slope", "Season 95%"],
              [(k, v["n"], f"{v['mean']:+.4f}", bounds(v["interval"], 4)) for k, v in d["roles"].items()]),
        table(["Method", "Mean squared change", "Twice mean error × change", "Δ MSE"],
              [(k, f"{v['cost']:.5f}", f"{v['alignment']:+.5f}", f"{v['delta']:+.5f}")
               for k, v in hindsight["models"].items()]),
        f"Maximum possible RMSE reduction from fixed linear combinations of these changes with "
        f"hindsight on these games is **{hindsight['gain']:.6f} points**.",
        "### Scores versus archived CORS",
        spread_tables.performance(d),
    ])


def render(results):
    modules = ("spreads", "references", "spread_tables", "team_venue", "team_venue_checks",
               "team_venue_audit", "team_venue_study", "team_venue_report")
    helpers = study.source_digest(["cfb/cors_v1.py", "cbb/cors_v1.py", "cbb/replay.py", "cbb/source.py",
                                   "web/archive.py", "scripts/evaluate_full_excitement_coverage.py"])
    return "\n\n".join([detail("Football", results["cfb"]), detail("Basketball", results["cbb"]),
                        ledger.identity(results, modules), f"Additional archive and model helpers SHA-256 `{helpers}`"])


if __name__ == "__main__":
    ledger.main(__doc__, REPORT, team_venue_study.run, render)
