"""Reproduce the offline CORS venue, matchup and form scorecard."""
from . import ledger, margin_study, spread_tables, study
from .ledger import bounds, table

REPORT = study.ROOT / "docs/evidence/2026-12-forecast-margins.md"


def details(sport, d):
    impact = d["intervention"]
    rank, nested = d["rating_order"], d["nested"]
    pieces = [
        f"## {sport}",
        f"Picking the higher pregame rating without the venue term gives {rank['correct']:,} correct "
        f"out of {rank['decided']:,} decisions. All candidates preserve this ordering. "
        f"The cutoff intervention preserved all {impact['pre_release']:,} forecasts before the "
        f"altered result became eligible. Form alone moved {impact['later']} later lines that year.",
        spread_tables.performance(d),
        f"Form minus Context gives {nested['mean']:+.6f} points RMSE, season 95% "
        f"{bounds(nested['season'])} and week 95% {bounds(nested['week'])}, with improvements in "
        f"{nested['wins']}/{nested['years']} seasons.",
        "### Where Form gained or lost",
        table(["Non-overlapping group", "Games", "Home error", "After Form", "Δ RMSE", "Squared points saved"],
              [(k, v["n"], f"{v['bias']:+.3f}", f"{v['adjusted']:+.3f}", f"{v['rmse']:+.5f}",
                f"{v['saved']:+.2f}") for k, v in d["overlap"].items()]),
        table(["Group", "Home error", "After Venue", "After Gap", "After Context", "After Form",
               "Δ Form log loss"],
              [(k, *(f"{v['bias']:+.3f}" for v in d["slices"][k].values()),
                f"{d['slices'][k]['Form']['loss'] - d['slices'][k]['Archived']['loss']:+.6f}")
               for k in ("0–1 prior games", "Early", "Middle", "Late", "Large mismatch",
                         "Home favorite", "Road favorite", "Neutral", "Conference", "Nonconference")]),
    ]
    if "market" in d:
        pieces += [
            "### Archived provider comparison on the same 6,758 lined games",
            table(["Method", "RMSE", "MAE", "Picks", "Δ RMSE from archived", "Season 95%"],
                  [(k, f"{m['rmse']:.5f}", f"{m['mae']:.5f}", f"{m['correct']}/{m['decided']}",
                    f"{m['change']['mean']:+.5f}", bounds(m["change"]["season"], 5))
                   for k, m in d["market"].items()]),
        ]
    return "\n\n".join(pieces)


def render(results):
    return "\n\n".join([details("Football", results["cfb"]), details("Basketball", results["cbb"]),
                        ledger.identity(results, ("adjustments", "spreads", "references", "margin_study",
                                                  "margin_report", "spread_tables"))])


if __name__ == "__main__":
    ledger.main(__doc__, REPORT, margin_study.run, render)
