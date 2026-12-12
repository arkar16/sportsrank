"""Common tables for paired, walk-forward margin studies."""
from .ledger import bounds, ci, table


def _comparison(deltas):
    return table(["Candidate", "Δ RMSE", "Better years", "Family 95%", "Season 95%",
                  "Week 95%", "Omit one year", "Advance?"],
                 [(name, f"{r['mean']:+.6f}", f"{r['wins']}/{r['years']}", bounds(r["simultaneous"], 5),
                   bounds(r["season"], 5), bounds(r["week"], 5), bounds(r["loo"], 5),
                   "Yes" if item["advance"] else "No")
                  for name, item in deltas.items() for r in [item["rmse"]]])


def _pooled(scores):
    return table(["Model", "RMSE", "MAE", "Correct / decided", "Brier", "Log loss", "AUC",
                  "Intercept", "Slope", "ECE"],
                 [(name, f"{v['rmse']:.5f}", f"{v['mae']:.5f}", f"{v['correct']}/{v['decided']}",
                   *(f"{v[k][0]:.6f}" for k in ("brier", "loss", "auc", "intercept", "slope")),
                   f"{v['ece'][0]:.2%}") for name, v in scores.items()])


def _other(deltas):
    return table(["Model", "Δ MAE", "Δ Brier", "Δ log loss", "Common picks",
                  "Gained / lost", "Added / dropped"],
                 [(name, *(ci([item[k]["mean"], *item[k]["season"]], 6)
                           for k in ("mae", "brier", "loss")),
                   v["common"], f"{v['gains']}/{v['losses']}", f"{v['added']}/{v['dropped']}")
                  for name, item in deltas.items() for v in [item["picks"]]])


def _periods(groups, names):
    return table(["Group", "Games", "Archived RMSE", *(f"Δ {k}" for k in names)],
                 [(k, r["Archived"]["n"], f"{r['Archived']['rmse']:.5f}",
                   *(f"{r[m]['rmse']-r['Archived']['rmse']:+.5f}" for m in names))
                  for k, r in groups.items()])


def _season_detail(years):
    rows = [[year, k, f"{r['rmse']:.5f}", f"{r['mae']:.5f}", f"{r['correct']}/{r['decided']}",
             f"{r['brier']:.6f}", f"{r['loss']:.6f}"]
            for year, scores in years.items() for k, r in scores.items()]
    return "\n\n".join(["<details><summary>Annual scores on identical games</summary>",
                        table(["Year", "Method", "RMSE", "MAE", "Picks", "Brier", "Log loss"], rows),
                        "</details>"])


def performance(d):
    return "\n\n".join([_comparison(d["deltas"]), _pooled(d["pooled"]), _other(d["deltas"]),
                        "### Paired RMSE changes by season and group",
                        _periods({**d["years"], **d["slices"]}, d["deltas"]), _season_detail(d["years"])])
