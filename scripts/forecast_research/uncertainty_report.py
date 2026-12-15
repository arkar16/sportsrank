"""Reproduce the pregame CORS uncertainty and prediction interval study."""
from . import dispersion, ledger, study, uncertainty
from .ledger import bounds, ci, table

REPORT = study.ROOT / "docs/evidence/2026-12-rating-uncertainty.md"


def _primary(d):
    rows = []
    for k, item in d["changes"].items():
        for key, label in (("wis", "WIS vs fixed"), ("nested", "WIS vs prior RMSE"), ("loss", "Log loss")):
            v = item[key]
            rows.append([k, label, f"{v['mean']:+.6f}", f"{v['wins']}/{v['years']}",
                         *[bounds(v[x], 6) for x in ("simultaneous", "exact", "season", "week", "loo")]])
    return table(["Scale", "Measure", "Δ", "Better years", "Family 95%", "Exact check",
                  "Season 95%", "Week 95%", "Omit one year"], rows)


def _odds(d):
    return table(["Scale", "Brier", "Δ Brier [95%]", "Log loss", "AUC", "Intercept",
                  "Slope", "ECE (%)", "Advance ranges / odds"],
                 [(name, f"{s['brier'][0]:.6f}",
                   ci([r["brier"]["mean"], *r["brier"]["season"]], 6) if r else "Control",
                   f"{s['loss'][0]:.6f}", ci(s["auc"]), ci(s["intercept"]), ci(s["slope"]),
                   ci(s["ece"], 2, 100), " / ".join("Yes" if r[k] else "No" for k in ("ranges", "odds"))
                   if r else "Control")
                  for name, values in d["pooled"].items()
                  for s, r in [(values["scores"], d["changes"].get(name))]])


def _periods(groups):
    return table(["Group", "Games", "Actual RMSE", "80% fixed", "80% Add", "80% State", "80% Context",
                  "Δ WIS RMSE scale", "Δ WIS Add", "Δ WIS State", "Δ WIS Context", "Δ LL Context"],
                 [(k, f["n"], f"{f['rmse']:.3f}", f"{f['coverage'][1]:.2%}",
                   *(f"{row[m]['coverage'][1]:.2%}" for m in dispersion.MODELS),
                   *(f"{row[m]['wis']-f['wis']:+.5f}" for m in ("RMSE scale", *dispersion.MODELS)),
                   f"{row['Context']['loss']-f['loss']:+.6f}")
                  for k, row in groups.items() for f in [row["Fixed"]]])


def _details(title, d):
    c, impact, p = d["control"], d["intervention"], d["points"]
    pieces = [
        f"## {title}",
        f"All {d['coverage']['admitted']:,} paired lines matched. The score intervention preserved "
        f"{impact['before']:,} earlier pairs and changed {impact['later']:,} later variances in 2024. "
        f"Each method retains RMSE {p['rmse']:.5f}, MAE {p['mae']:.5f} and {p['correct']:,} correct "
        f"picks on {p['decided']:,} decisions.",
        table(["Scale", "WIS [95%]", "50% covered", "80% covered", "90% covered", "95% covered"],
              [(k, ci(r["wis"], 5), *(f"{v['coverage'][0]:.2%}" for v in r["ranges"].values()))
               for k, r in d["pooled"].items()]),
        f"Prior RMSE minus fixed WIS was {c['mean']:+.6f}, season 95% {bounds(c['season'])}, "
        f"week 95% {bounds(c['week'])}, better in {c['wins']}/{c['years']} seasons.",
        _primary(d), _odds(d),
        "<details><summary>Interval widths, coverage and missed tails</summary>",
        table(["Scale", "Target", "Width in points", "Coverage, % [95%]", "Below", "Above"],
              [(k, f"{level}%", f"{v['width']:.3f}", ci(v["coverage"], 2, 100),
                f"{v['below']:.2%}", f"{v['above']:.2%}")
               for k, r in d["pooled"].items() for level, v in r["ranges"].items()]),
        "</details>",
        "### Annual and conditional diagnostics",
        _periods({**d["years"], **d["slices"]}),
    ]
    if d["sensitivity"]:
        pieces += [
            "### Omitting both copies of ambiguous fixtures from the state replay",
            table(["Scale", "Δ WIS", "Δ log loss", "Largest absolute probability change (pp)"],
                  [(k, f"{r['wis']:+.9f}", f"{r['loss']:+.9f}", f"{100*r['max_p']:.6f}")
                   for k, r in d["sensitivity"].items()]),
        ]
    return "\n\n".join(pieces)


def render(results):
    sources = ["cfb/cors_v1.py", "cbb/cors_v1.py", "cbb/replay.py", "cbb/source.py",
               "web/archive.py", "web/archive_basketball.py", "scripts/evaluate_cors_v12_challengers.py"]
    return "\n\n".join([_details("Football", results["cfb"]), _details("Basketball", results["cbb"]),
                        ledger.identity(results, ("calibration", "rating_variance", "state_inputs",
                                                  "dispersion", "intervals", "uncertainty", "uncertainty_report")),
                        f"Replay and input reader SHA-256 `{study.source_digest(sources)}`"])


if __name__ == "__main__":
    ledger.main(__doc__, REPORT, uncertainty.run, render)
