---
status: accepted
---

# Adopt two-timescale Bayesian state-space football CORS v1.0.0

SportsRank promotes the locked two-timescale Bayesian state-space multi-tier
Kalman model (`kalman-2scale (+Other)`) as college football **CORS v1.0.0**,
replacing football v0.4.0 across the full 1897–2026 static archive.

## Context

In the November 2026 model study ([football experiment #102](https://github.com/arkar16/sportsrank/issues/102)),
opponent-adjusted margin models reduced 2024–25 spread RMSE from **18.312**
(football v0.4.0) to **15.662** (`0/fcs`). An independent pre-adoption audit
identified two structural defects in unmodified `0/fcs` for a 130-year replay:

1. Its `carry = 1.1` offseason carryover diverges exponentially when replayed
   from 1897 (reaching 73.95 RMSE in 2017–26).
2. Its three-band step-function spread scaling (`stage = 1`) causes teams on a
   bye week to jump by 3–4 points between Week 8 and Week 9 without playing.

A locked 3-way offline experiment selected all hyperparameters strictly on
2010–16 before touching 2017–26, comparing `0/fcs`, a repaired `0/fcs-clean`,
and `kalman-2scale (+Other)`.

## Decision

Freeze `kalman-2scale (+Other)` in `cfb/cors_v1.py` as college football
**CORS v1.0.0** (`cors-kalman-2scale/v1`) and replay the entire football archive
chronologically from 1897 through the active 2026 season (including weekly
rankings, final standings, national champions, worst teams, team histories,
conference histories, model performance reports, and weekly spreads through the
current upcoming slate).

The original model was frozen at v1.0.0. The versioned implementation and independent replay cases define its arithmetic. [Model](../../cfb/cors_v1.py) · [Replay cases](../../tests/test_cors_v1.py) · [Frozen v1.0.0 specification](https://github.com/arkar16/sportsrank/blob/1066999ae3f7d00527032b5b00b3f9d18368d422/docs/adr/0029-adopt-kalman-two-scale-football-cors-v1.md#frozen-specification)

## Evidence

- **Out-of-sample 2017–26 (7,495 FBS–FBS games, 2002 start):**
  - RMSE **15.9766** vs `16.0630` for `0/fcs` (`-0.0864`, 95% weekly block
    bootstrap CI `[-0.1498, -0.0288]`, `P(<0) = 0.999`), beating `0/fcs` in
    9 of 10 seasons and closing 14.5% of the remaining gap to closing market
    lines.
  - Neutral-field higher-rated winner accuracy improved by `+21` wins.
  - Bye-week rating jump (2024 W8→W9 for `|r| > 15`) dropped from `3.27` pts
    mean (`4.08` max) under `0/native` to `0.44` pts mean (`0.88` max).
- **Full 1897–2026 replay (130 seasons, 65,128 FBS–FBS games):**
  - Beats stable `0/fcs-clean (carry=1.0)` in all 8 historical eras
    (**15.6974** vs `15.8710` RMSE, **74.30%** vs `73.87%` straight-up, `+279`
    winners).
  - Start-year invariance: replaying from 1897 vs 2002 shifts 2017–26 RMSE by
    only `+0.0011` (`mean |Δspread| = 0.023` pts).

## Consequences

- `cfb/ranking_engine.py` remains intact for historical v0.4.0 contract tests.
- Historical public URLs and retained 2026 `forecasts/` issued-edition ledgers
  remain preserved; reader-facing rankings, spreads (including the current
  week), performance reports, honors, team pages, conference pages, and
  homepages are rebuilt under CORS v1.0.0 (`python -m cfb.cors_v1`).
- Individual FCS team rankings remain out of scope until FCS-vs-FCS schedules
  are ingested; the Kalman state-space graph accommodates them natively on the
  same Comparable Scale (ADR-0005) when data is added.
