"""Reproduce the offline CORS win-probability scorecard."""
from . import ledger, study
from .ledger import bounds, ci, table

REPORT = study.ROOT / "docs/evidence/2026-12-forecast-calibration.md"


def comparison(models):
    rows = []
    for name, item in models.items():
        l, b = item["loss"], item["brier"]
        rows.append([name, f"{l['mean']:+.6f}", f"{b['mean']:+.6f}", f"{l['wins']}/{l['years']}",
                     bounds(l["simultaneous"]), bounds(item["exact"]), "Yes" if item["advance"] else "No"])
    return table(["Alternative", "Δ log loss", "Δ Brier", "Better years", "Family 95%",
                  "Exact bootstrap check", "Freeze?"], rows)


def _probabilities(scores):
    return table(["Conversion", "Log loss", "Brier", "AUC", "Intercept", "Slope", "ECE (%)", "Extra 50%"],
                 [(k, f"{v['scores']['loss'][0]:.6f}", f"{v['scores']['brier'][0]:.6f}",
                   ci(v["scores"]["auc"]), ci(v["scores"]["intercept"]), ci(v["scores"]["slope"]),
                   ci(v["scores"]["ece"], 2, 100), v["flattened"]) for k, v in scores.items()])


def _slices(groups):
    return table(["Group", "Games", "Fav. forecast", "Fav. wins", "Fav. gap (pp)", "Home error (pts)",
                  "RMSE", "Brier", "Log loss"],
                 [(k, r["n"], f"{r['favorite']:.2%}", f"{r['correct']/r['decided']:.2%}",
                   ci(r["favorite_gap"], 2, 100), ci(r["bias"], 2), f"{r['rmse']:.3f}",
                   f"{r['brier']:.5f}", f"{r['loss']:.5f}") for k, r in groups.items()])


def _annual(years):
    return table(["Season", "N", "MAE", "RMSE", "Picks", "Brier", "Log loss", "AUC",
                  "Intercept", "Slope", "ECE"],
                 [(year, r["n"], f"{r['mae']:.3f}", f"{r['rmse']:.3f}",
                   f"{r['correct']}/{r['decided']}", f"{r['brier']:.6f}", f"{r['loss']:.6f}",
                   f"{r['auc']:.4f}", *(f"{v:.4f}" for v in r["calibration"]), f"{r['ece']:.2%}")
                  for year, r in years.items()])


def _details(label, result):
    models, years = result["models"], result["years"]
    b, h = result["baseline"], result["nested"]
    parts = [
        f"## {label}",
        comparison(models),
        f"The exact check weights {result['exact_mixes']:,} distinct season combinations. "
        f"Adaptive minus temperature gives {h['mean']:+.6f} nats per game, "
        f"season 95% {bounds(h['season'])}, week 95% {bounds(h['week'])}.",
        "### Paired uncertainty",
        table(["Alternative", "Log loss by season", "By week", "Omit one season", "Brier by season", "By week"],
              [(k, bounds(v["loss"]["season"]), bounds(v["loss"]["week"]), bounds(v["loss"]["loo"]),
                bounds(v["brier"]["season"]), bounds(v["brier"]["week"])) for k, v in models.items()]),
        "### Probability diagnostics",
        _probabilities({"Archived": dict(scores=b, flattened=0), **models}),
        "Brier = uncertainty − resolution + reliability + within-band correction. "
        "The last term retains the variation lost when replacing forecasts with band means.",
        table(["Uncertainty", "Resolution", "Reliability", "Within"], [
            [f"{b['decomposition'][k]:.7f}" for k in ("uncertainty", "resolution", "reliability", "within")]]),
        "### Home win calibration",
        table(["Band", "Games", "Home wins", "Expected", "Observed", "Gap (pp)"],
              [(f"{k}–{k+10}%", v["n"], v["wins"], f"{v['p']:.2%}", f"{v['observed']:.2%}",
                ci(v["gap"], 2, 100)) for k, v in result["bands"].items()]),
        "### Archived forecasts by group",
        _slices(result["slices"]),
        "### Archived forecasts by season",
        _annual(years),
        "### Changes in log loss by season and era",
        table(["Period", *models],
              [(year, *(f"{r['changes'][k]:+.6f}" for k in models)) for year, r in years.items()]
              + [(s, *(f"{v['slices'][s]:+.6f}" for v in models.values()))
                 for s in ("2017–20", "2021+", "Omit 2020–21")]),
    ]
    return "\n\n".join(parts)


def render(results):
    return "\n\n".join([
        "## Baseline and 95% intervals",
        table(["Measure", "Football", "Basketball"], [
            [title, *(ci(d["baseline"][k], digits) for d in results.values())]
            for k, title, digits in (("brier", "Brier", 6), ("loss", "Log loss", 6),
                                     ("mae_interval", "MAE (pts)", 4), ("rmse_interval", "RMSE (pts)", 4),
                                     ("accuracy", "Straight up", 4))] + [
            ["Correct / decided", *(f"{d['baseline']['correct']}/{d['baseline']['decided']}"
                                    for d in results.values())]]),
        table(["Sport", "Rows", "Unfinished", "Other tier", "Conflicts", "Initial fit", "Validation",
               "Delayed (all / validation)"],
              [(s.upper(), *(d["coverage"][k] for k in ("rows", "unfinished", "other", "conflicts",
                                                        "training", "validation")),
                f"{d['coverage']['delayed']}/{d['coverage']['delayed_validation']}") for s, d in results.items()]),
        _details("Football", results["cfb"]),
        _details("Basketball", results["cbb"]),
        ledger.identity(results, ("calibration", "scorecard")),
    ])


if __name__ == "__main__":
    ledger.main(__doc__, REPORT, study.run, render)
