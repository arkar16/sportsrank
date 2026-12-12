"""Reproduce the distribution shape and three-season window comparison."""
from . import ledger, shape, shape_study, study
from .ledger import bounds, ci, table

REPORT = study.ROOT / "docs/evidence/2026-12-error-shape.md"


def _changes(d):
    rows = []
    for name, item in d["changes"].items():
        for ref in ("fixed", "prior"):
            for key, label in (("wis", "WIS"), ("loss", "Log loss")):
                delta = item[ref][key]
                rows.append([name, ref, label, f"{delta['mean']:+.6f}", f"{delta['wins']}/{delta['years']}",
                             *(bounds(delta[k]) for k in ("simultaneous", "exact", "week", "loo"))])
    return table(["Model", "Control", "Measure", "Δ", "Better years", "Family 95%",
                  "Exact check", "Week 95%", "Omit one year"], rows)


def _pooled(d):
    return table(["Method", "WIS", "Brier", "Log loss", "AUC", "Intercept", "Slope", "ECE (%)",
                  "Advance ranges / odds"],
                 [(name, f"{r['wis'][0]:.6f}", f"{s['brier'][0]:.6f}", f"{s['loss'][0]:.6f}",
                   ci(s["auc"]), ci(s["intercept"]), ci(s["slope"]), ci(s["ece"], 2, 100),
                   " / ".join("Yes" if change[k] else "No" for k in ("ranges", "odds"))
                   if change else "Control")
                  for name, r in d["pooled"].items()
                  for s, change in [(r["scores"], d["changes"].get(name))]])


def _periods(d):
    return table(["Group", "Games", "Realized RMSE", "Earlier RMSE", "3-year RMSE",
                  *(f"{k} Δ WIS" for k in shape.MODELS), *(f"{k} Δ LL" for k in shape.MODELS)],
                 [(label, ref["n"], f"{ref['rmse']:.3f}", f"{r['RMSE scale']['sd']:.3f}",
                   f"{r['Recent t']['sd']:.3f}",
                   *(f"{r[k][metric]-ref[metric]:+.6f}" for metric in ("wis", "loss") for k in shape.MODELS))
                  for label, r in {**d["years"], **d["slices"]}.items() for ref in [r["Fixed"]]])


def _summary(v):
    return ci([v["mean"], *v["season"]], 6)


def details(title, d):
    point = d["points"]
    return "\n\n".join([
        f"## {title}",
        f"All methods retain RMSE {point['rmse']:.5f}, MAE {point['mae']:.5f} and "
        f"{point['correct']:,} correct picks from {point['decided']:,} decisions. Changing "
        f"{d['intervention']} margins in 2024 moved both 2025 estimates and no earlier ones.",
        _pooled(d), _changes(d),
        "### Change one factor at a time",
        table(["Contrast", "Δ WIS [95%]", "Δ log loss [95%]", "Δ Brier [95%]"],
              [(k, *(_summary(r[m]) for m in ("wis", "loss", "brier"))) for k, r in d["paired"].items()]),
        "<details><summary>Central ranges and the two tails</summary>",
        table(["Scale", "Target", "Width in points", "Coverage, % [95%]", "Below", "Above"],
              [(k, f"{level}%", f"{v['width']:.3f}", ci(v["coverage"], 2, 100),
                f"{v['below']:.2%}", f"{v['above']:.2%}")
               for k, r in d["pooled"].items() for level, v in r["ranges"].items()]),
        "</details>",
        "### Earlier estimates, actual errors and changes from fixed",
        _periods(d),
    ])


def render(results):
    return "\n\n".join([details("Football", results["cfb"]), details("Basketball", results["cbb"]),
                        ledger.identity(results, ("calibration", "intervals", "uncertainty",
                                                  "shape", "shape_study", "shape_report"))])


if __name__ == "__main__":
    ledger.main(__doc__, REPORT, shape_study.run, render)
