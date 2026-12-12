"""Reproduce the favorite-site reliability and partially pooled calibration study."""
from . import ledger, study, venue_study
from .ledger import bounds, ci, table

REPORT = study.ROOT / "docs/evidence/2026-12-venue-reliability.md"


def _matches(items):
    def pair(nums):
        return " / ".join(f"{n:,}" for n in nums)

    return table(["First − second", "Games", "On support", "Years", "Cells", "Weight",
                  "Raw (pp)", "Matched (pp) [95%]"],
                 [(name, pair(r["total"]), pair(r["supported"]), r["years"], r["cells"], r["weight"],
                   f"{100*r['raw']:+.2f}", ci(r["matched"], 2, 100)) for name, r in items.items()])


def _changes(items):
    rows = []
    for name, change in items.items():
        loss, brier = change["loss"], change["brier"]
        rows.append([name, f"{loss['mean']:+.6f}", f"{loss['wins']}/{loss['years']}",
                     bounds(loss["simultaneous"]), bounds(change["exact"]),
                     bounds(loss["week"]), bounds(loss["loo"]),
                     ci([brier["mean"], *brier["season"]], 6)])
    return table(["Pooled vs", "Δ log loss", "Better years", "Family 95%", "Exact check",
                  "Week 95%", "Omit one year", "Δ Brier [95%]"], rows)


def _folds(d):
    rows = []
    for year, fit in d["fits"].items():
        score = d["slices"][str(year)]
        methods = score["methods"]
        rows.append([year, fit["n"], score["n"],
                     *(f"{x:.4f}" for x in (fit["temperature"], fit["common"], *fit["slopes"])),
                     fit["clipped"], *(f"{methods['Pooled']['loss'] - methods[k]['loss']:+.6f}"
                                       for k in ("Archived", "Temperature"))])
    return table(["Year", "Fit N", "Test N", "Temperature", "Common", "Home", "Road", "Neutral",
                  "Clips", "Δ vs archived", "Δ vs temperature"], rows)


def _slices(items):
    return table(["Group", "Games", "Decisions", "Archived gap", "Temperature gap", "Pooled gap",
                  "Δ log loss", "Δ Brier"],
                 [(name, s["n"], s["decided"], *(f"{100*r[k]['gap']:+.2f}" for k in
                   ("Archived", "Temperature", "Pooled")),
                   *(f"{r['Pooled'][k]-r['Archived'][k]:+.6f}" for k in ("loss", "brier")))
                  for name, s in items.items() if not name.isnumeric() for r in [s["methods"]]])


def details(title, d):
    p = d["points"]
    return "\n\n".join([
        f"## {title}",
        _matches(d["matches"]),
        "### Out-of-season prediction",
        _changes(d["changes"]),
        f"Advance pooled calibration? **{'Yes' if d['advance'] else 'No'}.** "
        f"All three methods retain {p['correct']:,} correct among {p['decided']:,} decided, "
        f"margin MAE {p['mae']:.4f} and RMSE {p['rmse']:.4f}. "
        f"Flipping {d['intervention']} week 3 outcomes in 2024 first affected the 2025 fit.",
        table(["Method", "Log loss", "Brier", "AUC", "Intercept", "Slope", "ECE (%)"],
              [(name, f"{r['loss'][0]:.6f}", f"{r['brier'][0]:.6f}", ci(r["auc"]),
                ci(r["intercept"]), ci(r["slope"]), ci(r["ece"], 2, 100))
               for name, r in d["scores"].items()]),
        "### Earlier-season coefficients and annual log loss changes",
        _folds(d),
        "<details><summary>Favorite gaps in percentage points and changes from archived scores</summary>",
        _slices(d["slices"]), "</details>",
    ])


def render(results):
    return "\n\n".join([details("Football", results["cfb"]), details("Basketball", results["cbb"]),
                        ledger.identity(results, ("calibration", "venue", "venue_study", "venue_report"))])


if __name__ == "__main__":
    ledger.main(__doc__, REPORT, venue_study.run, render)
