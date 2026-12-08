---
status: accepted
---

# Adopt two-timescale Bayesian state-space basketball CORS v1.0.0

SportsRank promotes the locked two-timescale Bayesian state-space Kalman model
(`cbb-kalman-2scale`) as men's Division I basketball **CORS v1.0.0**, replacing
basketball v0.6.0 across the 1980–81 through 2026–27 static archive.

## Context

Basketball v0.6.0 was the opponent-adjusted margin blend selected by the
20-parameter search (configuration `3578`). It inherited the season and forecast
boundaries in [ADR-0028](0028-start-basketball-cors-in-2019-20.md). Four properties
limited its use for a long replay.

1. Its `carry = 1.0261 > 1.0` amplifies the previous season's state before new
   results enter.
2. Its fixed league home-court advantage (`HFA = 3.5`) cannot adapt to changes
   such as the empty arenas in 2020–21.
3. Its schedule filter omits roughly 450–550 Division I vs. non-Division I
   games per season from the rating updates.
4. Its carryover resets teams to `0.0` after a season away, including the Ivy
   League teams that missed 2020–21 and returned in 2021–22.

The locked offline study paired the new model's forecasts with the frozen
baselines on the same games. The promotion brings basketball to architectural
and predictive parity with football CORS v1.0.0 by using the shared state-space
approach and requiring a predictive improvement on held-out games.
[Basketball experiment #100](https://github.com/arkar16/sportsrank/issues/100) ·
[ADR-0029](0029-adopt-kalman-two-scale-football-cors-v1.md)

## Decision

Freeze `cbb-kalman-2scale` in `cbb/cors_v1.py` as basketball **CORS v1.0.0**
(`cbb-kalman-2scale/v1`). Use it for the weekly rankings, reconstructed spreads,
final standings, honors, team histories, and model performance in the static
basketball record book.

The original model was frozen at v1.0.0. The versioned implementation and independent replay cases define its arithmetic. [Model](../../cbb/cors_v1.py) · [Replay cases](../../tests/test_cbb_cors_v1.py) · [Frozen v1.0.0 specification](https://github.com/arkar16/sportsrank/blob/1066999ae3f7d00527032b5b00b3f9d18368d422/docs/adr/0030-adopt-kalman-two-scale-basketball-cors-v1.md#frozen-specification)

## Evidence

The retained offline study is in `.sportsrank/cbb-kalman-experiment/results.json`.
Its companion `run_experiment.py` records the grid, reference scores, bootstrap,
and invariant checks. Years below refer to season ending years. Confidence
intervals use 5,000 paired weekly block bootstrap draws stratified by season.

- **Strict 2010–16 lock (38,163 games).** The pre-specified 24-point grid
  selected **10.7971** RMSE and **74.17%** straight-up accuracy before any
  held-out evaluation. The reference RMSEs were `10.8323` for `3578` and
  `10.8375` for `4605`.
- **Unseen 2017–19 (16,493 games).** RMSE **11.2833** vs. `11.3257` for
  `3578` (`-0.0424`, 95% CI `[-0.0596, -0.0250]`, `P(<0) = 1.000`) and
  `13.2509` for v0.4.0.
- **Unseen 2022–26 (28,432 games).** RMSE **11.4256** vs. `11.4745` for
  `3578` (`-0.0489`, 95% CI `[-0.0674, -0.0315]`, `P(<0) = 1.000`) and
  `13.3157` for v0.4.0.
- **Pooled unseen 2017–26 (54,197 games).** RMSE **11.3971**, MAE **8.9739**,
  and **72.47%** straight-up accuracy. Compared with `3578`, the model picked
  `87` more winners and had lower RMSE in nine of ten seasons. The pooled
  RMSE difference was `-0.0462` (95% CI `[-0.0583, -0.0345]`,
  `P(<0) = 1.000`).
- **Track B cold start from 2019–20.** Without `hoopR` warmup, 2022–26 RMSE
  was **11.4553**, a difference of `-0.0597` points against cold-start `3578`
  (`11.5150`). It also beat `3578` with the 2002–19 warmup (`11.4745`).
- **March Madness 2022–26 (335 games).** RMSE **11.6112** with `242/335`
  winners (**72.24%**), vs. `11.7896` with `240/335` winners for `3578`
  and `14.8112` RMSE for v0.4.0.
- **Prospective Nov. 19–23, 2026 ledger (153 games).** On the ledger's games,
  reconstructed RMSE was **13.2489** with a 2002 start and **13.2150** with
  a 2020 start, vs. `13.4827` for `3578` and `16.7659` for issued v0.4.0.
- **Ablations and invariants.** Against the pooled 2017–26 RMSE of `11.3971`,
  removing two-timescale carryover raised RMSE to `11.4512` (`+0.0541`),
  removing team HFA raised it to `11.4100` (`+0.0129`), and removing the
  `Non-D1` node raised it to `11.4072` (`+0.0101`). These differences use
  the displayed four-decimal scores. The Division I and `Non-D1` score
  perturbations passed the cutoff checks. Shuffling the 2024 observation
  batches produced a maximum forecast difference of `0.00e+00` points.

## Consequences

- `cbb/replay.py` and `cbb/blend.py` remain intact for historical v0.4.0 and
  v0.6.0 contract tests respectively.
- The rebuild covers all 47 CORS seasons from 1980–81 through 2026–27. Historical
  public URLs and the issued editions at
  `website/cbb/editions/2026-11-19T185800Z.html` and
  `website/cbb/editions/2026-11-23T161743Z.html` are preserved.


## Source decision on 26 November 2026

The public replay starts at the first retained CollegeBasketballData season.
Season rosters and stable provider team IDs define the field. A cold initial
state and chronological carryover implement the adopted CORS model across this
archive. The earlier research seed remains an evaluation artifact. Date-only
games use the beginning of the listed local date for the pregame checkpoint and
the end of that date plus the completion buffer for result observations.
The source decision and excitement scoring policy are recorded in ADR-0021.

## November 27, 2026 amendment

Basketball v1.1.0 adds winner evidence to the weekly Division I game update.
ADR-0031 records the weighting rule and its forecast trade-off.
[ADR-0031](0031-weight-basketball-outcomes-by-pregame-spread.md)
