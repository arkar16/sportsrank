"""Reproduce the offline forecasts from two independent ratings and a CORS blend."""
from . import benchmark, ledger, spread_tables, study
from .ledger import bounds, ci, table

REPORT = study.ROOT / "docs/evidence/2026-12-independent-forecasts.md"


def details(sport, d):
    impact, contrast = d["intervention"], d["contrast"]
    return "\n\n".join([
        f"## {sport}",
        f"Reversing the result and input order preserved {impact['pre_release']:,} forecasts "
        f"through the last ineligible checkpoint, including development. Within 2024, "
        f"{impact['Elo']} later Elo and {impact['Ridge']} later Ridge lines changed.",
        table(["Higher pregame rating", "Correct", "Decided", "Accuracy"],
              [(k, r["correct"], r["decided"], f"{r['correct']/r['decided']:.2%}")
               for k, r in d["rating_order"].items()]),
        table(["Target season", "Ridge weight"],
              [(y, f"{w:.6f}") for y, w in d["fits"]["weights"].items()]),
        spread_tables.performance(d),
        "### When Ridge disagreed with CORS",
        table(["Group", "Games", "Home error", "CORS picks", "Ridge picks",
               "CORS favorite", "Won", "Gap in pp [95%]", "Blend Δ MAE"],
              [(k, r["n"], f"{r['bias'][0]:+.3f}", f"{r['correct']}/{r['decided']}",
                f"{s['Ridge']['correct']}/{s['Ridge']['decided']}", f"{r['favorite']:.2%}",
                f"{r['correct']/r['decided']:.2%}", ci(r["favorite_gap"], 2, 100),
                f"{s['Blend']['mae']-r['mae']:+.5f}")
               for k, r in d["disagreement"].items() for s in [d["slices"][k]]]),
        f"The correlation between Ridge minus CORS and Form minus CORS was {d['correlation']:+.3f}. "
        f"Blend minus Form RMSE was {contrast['mean']:+.5f} points, season 95% "
        f"{bounds(contrast['season'], 5)}, week 95% {bounds(contrast['week'], 5)}. "
        f"Blend had lower RMSE in {contrast['wins']}/{contrast['years']} seasons.",
    ])


def render(results):
    return "\n\n".join([details("Football", results["cfb"]), details("Basketball", results["cbb"]),
                        ledger.identity(results, ("independent", "benchmark", "benchmark_report",
                                                  "adjustments", "spreads", "spread_tables"))])


if __name__ == "__main__":
    ledger.main(__doc__, REPORT, benchmark.run, render)
