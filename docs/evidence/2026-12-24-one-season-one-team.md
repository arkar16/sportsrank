# One Season, One Team

**Keep this opt-in.** A team that beats expectations in September can still surprise us in November. Allowing that persistence improved forecasts of final win counts in **9 of 9 football seasons** and **8 of 8 basketball seasons**. All three alternatives beat independence on win-count log loss with season intervals below zero after Bonferroni correction. Dropping 2020 from both football scale fitting and scoring preserved the result.

The total record and its extremes tell different stories.

- **Football.** Shared draws cut loss from 2.398 to 2.181 nats per team-season. Yet 28 teams went unbeaten against 17.55 expected independently, 42.25 with tuned draws and 30.18 with weekly updating. Independence had the best unbeaten Brier score. Updating came closest to the 156 teams with 10+ wins and improved their Brier score.
- **Basketball.** Shared draws cut loss from 3.218 to 2.881. Among 2,867 teams, 543 reached 20 wins. Independence expected 440, shared draws 605 and updating 536. Only one team went unbeaten in this schedule window.
- **Decision.** Raw variance narrowly beat the fitted scale on pooled log loss in both sports. The paired comparisons below test each model against independence only. Small differences among alternatives could reflect simulation error. Freeze a prospective comparison on schedules and fields known at forecast time before changing any defaults. The [single-game study](2026-12-24-kalman-variance-calibration.md) also recommends holding the published conversion.

## What gets forecast

Start from each season's opening CORS means, covariance and home advantages. Use the same retrospective schedule for all methods, without the later weekly lines or closing court estimates. The [replay](../../scripts/forecast_research/kalman_variance_winprob.py) checks each archived in-tier pregame line and uses the [December archive hashes](2026-12-24-kalman-variance-calibration.md). The forecasts condition on which fixtures were actually played, their venue and result-release calendar. Cancellations, schedule changes and phase labels were not all knowable at the season opener.

- **Football** fits first on 2008–16 and grades 2017–25. Count completed unflagged games involving FBS members, including games against the pooled lower tiers. The archive's postseason boundary can follow a calendar rule. Six wins is a bowl-eligibility proxy. It ignores opponent-count restrictions, transition status and waivers. A short 2020 schedule changes the meaning of all record thresholds.
- **Basketball** uses ending years. Start fitting on 2014–16 and grade 2017–19 and 2022–26. Skip 2020–21 for scale fitting and grading. Count completed, unflagged D-I pairs through week 16, a common cutoff before the national tournament. It can include conference tournament fixtures and omit late regular games. The 20-win event refers to that window. Starting in 2014 avoids scoring the pre-1997 roster gaps, 2003–07 venue anomalies and 42 duplicate pairs from 2012–13. Full historical CORS carryover can still reflect those seasons and the pandemic years in both sports.
- **League play** uses same-conference football pairs excluding independents and the archived basketball indicator. The 75% event requires four or more league games. Updating expected 277 football teams against 280 observed and 377 basketball teams against 396 observed. This measures league records. The archive does not provide a consistent prospective field or tiebreaker history for title calibration.

## Four ways to run a season

1. **Independent.** Price each opening line with the published variance-matched t(14), SD 15 or 11. Draw games independently. This isolates the current independence assumption on a common forecast date.
2. **Shared.** Draw one Gaussian vector U with opening covariance P. For each game add independent standard normal noise E. Let V = Pₕₕ + Pₐₐ − 2Pₕₐ. The quantity `(sqrt(c_team) × (Uₕ − Uₐ) + SD × E) / sqrt(SD² + c_team × V)` is standard normal. It exceeds `−Φ⁻¹(p)` with probability p exactly. Thus the same shocks can affect a whole schedule without changing a single matchup's marginal price.
3. **Raw.** Set c_team = 1 in that same construction. The scale multiplies covariance before normalization. It is distinct from the slope fitted to squared misses in the single-game study.
4. **Updating.** Each simulated path carries its own full mean and covariance. Draw t(14) scoring errors. Within batches of 32 paths, rank the updated forecasts plus their errors and assign the sorted original opening-line margins in that order. Exchangeability preserves each fixture's unconditional margin distribution and the batch's exact number of home wins. Conditional odds can move. Only simulated margins enter subsequent weekly CORS fits, including [basketball winner evidence](../adr/0031-weight-basketball-outcomes-by-pregame-spread.md), delayed releases, court learning and the [football FCS cap](../adr/0032-limit-football-credit-for-fcs-blowouts.md). This arm uses feedback alone. The batch size affects the strength of the dependence.

For each held-out year lock the shared scale minimizing summed win-count log loss over earlier eligible team-seasons. Search 0, 0.125, 0.25, 0.5, 0.75, 1, 1.5 and 2 with 8,192 trials per prior season. Break ties toward the smaller scale. Use separate random streams for fitting and grading, seed 24122026 plus year and stream. Grade each method on 512 paths per season. Estimate the probability of the actual record with half a count added to each possible win total. Use unsmoothed frequencies for tail Brier scores and expected counts. A 50% event has roughly 2.2 percentage points of Monte Carlo standard error under independent paths. Updating couples paths within batches.

Lower scores are better. Weight teams equally and resample entire seasons in pairs. The family intervals use the exact multinomial distribution of all season resamples with two-sided tails 0.025/6 for three comparisons in two sports. The 2020 omission is a sensitivity check. These intervals condition on fitted simulations, omit Monte Carlo uncertainty and assume exchangeable seasons despite shared history. Tail comparisons are descriptive. This exploratory record study has no pre-registered adoption threshold.

## Bracket and conference paths

The final table exercises the [opt-in web engine](../../web/correlated_sim.py) on the last held-out Big Ten league slates. It gives the opening leader's chance of taking a hypothetical neutral-site title. Rank each simulated table by win percentage, breaking ties by opening rank. The top two play a football final. Basketball seeds 1–4 and 2–3 play semifinals, then the winners meet. Carry each path's same strength or learned CORS state into those games, with one observation period per round. These are illustrative rules and 512-trial estimates. They offer no evidence that official championship probabilities are calibrated.

The preview takes an optional checkpoint covariance. Without it the serving database supports only an illustration, using equal per-team variances of 29 and 5 points², about half the late team-gap estimates. It uses the final held-out scales of 1 and 1.5. Keep the panel behind explicit opt-in and show it before picks only. This study leaves the serving schema, routes and existing simulator unchanged.

## Reproduce offline

Run from the repository root with the two pinned archives. The season study runs three simulation workers with single-threaded BLAS. Omit `--check` to regenerate tables or use `--json` for unrounded results.

```sh
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
DATA="$HOME/dev/sportsrank/.sportsrank/native-backups/pre-old-money-20261224"
PY="$HOME/dev/sportsrank/.venv/bin/python"
"$PY" -m scripts.forecast_research.correlated_season_sim --data "$DATA" --check
"$PY" -m unittest tests.test_correlated_sim
```

<!-- computed -->
## Football

1,181 team-seasons over 7,323 fixtures.

| Model | Win-count LL | Δ LL | Better–worse years | Family 95% |
| --- | --- | --- | --- | --- |
| Independent | 2.39832 | — | — | — |
| Shared | 2.18115 | -0.21717 | 9–0 | [-0.25127, -0.17307] |
| Raw | 2.17738 | -0.22094 | 9–0 | [-0.25238, -0.18241] |
| Updating | 2.20120 | -0.19712 | 9–0 | [-0.22659, -0.15831] |

| Year | Teams | Games | c_team | Independent | Shared | Raw | Updating |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2017 | 130 | 833 | 1.5 | 2.44269 | 2.21562 | 2.21980 | 2.25538 |
| 2018 | 130 | 844 | 1.5 | 2.26162 | 2.13485 | 2.12000 | 2.15523 |
| 2019 | 130 | 837 | 1.5 | 2.37628 | 2.14555 | 2.14817 | 2.13794 |
| 2020 | 127 | 523 | 1.5 | 2.12501 | 1.98028 | 1.96467 | 1.95829 |
| 2021 | 130 | 837 | 1.5 | 2.42129 | 2.18052 | 2.16818 | 2.22591 |
| 2022 | 131 | 841 | 1.5 | 2.48414 | 2.24670 | 2.25580 | 2.26809 |
| 2023 | 133 | 867 | 1.5 | 2.38048 | 2.16225 | 2.15461 | 2.18985 |
| 2024 | 134 | 863 | 1.0 | 2.54371 | 2.29915 | 2.29915 | 2.31449 |
| 2025 | 136 | 878 | 1.0 | 2.53246 | 2.25375 | 2.25375 | 2.29209 |

Each model column gives the expected count and Brier score.

| Record | N | Observed | Independent | Shared | Raw | Updating |
| --- | --- | --- | --- | --- | --- | --- |
| Unbeaten | 1181 | 28 | 17.55 / 0.021319 | 42.25 / 0.022188 | 37.38 / 0.021927 | 30.18 / 0.021579 |
| 10+ | 1181 | 156 | 117.10 / 0.087513 | 182.82 / 0.088212 | 173.56 / 0.087610 | 157.38 / 0.086648 |
| 6+ | 1181 | 692 | 702.22 / 0.195658 | 673.24 / 0.185011 | 676.73 / 0.185377 | 683.67 / 0.187611 |
| 0–2 | 1181 | 119 | 92.12 / 0.071450 | 150.57 / 0.071912 | 141.96 / 0.071395 | 127.04 / 0.070560 |
| League ≥75% | 1128 | 280 | 235.04 / 0.162007 | 300.74 / 0.158197 | 291.44 / 0.158175 | 277.16 / 0.158069 |

## Football without 2020

1,054 team-seasons over 6,800 fixtures.

| Model | Win-count LL | Δ LL | Better–worse years | Family 95% |
| --- | --- | --- | --- | --- |
| Independent | 2.43125 | — | — | — |
| Shared | 2.20552 | -0.22573 | 8–0 | [-0.25559, -0.18001] |
| Raw | 2.20301 | -0.22825 | 8–0 | [-0.25667, -0.18788] |
| Updating | 2.23047 | -0.20078 | 8–0 | [-0.23048, -0.15761] |

| Year | Teams | Games | c_team | Independent | Shared | Raw | Updating |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2017 | 130 | 833 | 1.5 | 2.44269 | 2.21562 | 2.21980 | 2.25538 |
| 2018 | 130 | 844 | 1.5 | 2.26162 | 2.13485 | 2.12000 | 2.15523 |
| 2019 | 130 | 837 | 1.5 | 2.37628 | 2.14555 | 2.14817 | 2.13794 |
| 2021 | 130 | 837 | 1.5 | 2.42129 | 2.18052 | 2.16818 | 2.22591 |
| 2022 | 131 | 841 | 1.0 | 2.48414 | 2.25580 | 2.25580 | 2.26809 |
| 2023 | 133 | 867 | 1.0 | 2.38048 | 2.15461 | 2.15461 | 2.18985 |
| 2024 | 134 | 863 | 1.0 | 2.54371 | 2.29915 | 2.29915 | 2.31449 |
| 2025 | 136 | 878 | 1.0 | 2.53246 | 2.25375 | 2.25375 | 2.29209 |

Each model column gives the expected count and Brier score.

| Record | N | Observed | Independent | Shared | Raw | Updating |
| --- | --- | --- | --- | --- | --- | --- |
| Unbeaten | 1054 | 20 | 11.65 / 0.017207 | 31.17 / 0.017928 | 28.50 / 0.017730 | 22.09 / 0.017375 |
| 10+ | 1054 | 152 | 115.34 / 0.094285 | 176.56 / 0.094740 | 170.69 / 0.094528 | 154.83 / 0.093480 |
| 6+ | 1054 | 655 | 668.44 / 0.201113 | 638.66 / 0.190044 | 641.08 / 0.190073 | 648.38 / 0.192412 |
| 0–2 | 1054 | 80 | 57.79 / 0.062093 | 109.03 / 0.062791 | 103.86 / 0.062601 | 89.69 / 0.061854 |
| League ≥75% | 1011 | 251 | 210.43 / 0.160791 | 267.19 / 0.156803 | 261.99 / 0.157072 | 248.51 / 0.157076 |

## Basketball

2,867 team-seasons over 41,248 fixtures.

| Model | Win-count LL | Δ LL | Better–worse years | Family 95% |
| --- | --- | --- | --- | --- |
| Independent | 3.21771 | — | — | — |
| Shared | 2.88102 | -0.33669 | 8–0 | [-0.38832, -0.29504] |
| Raw | 2.87797 | -0.33974 | 8–0 | [-0.39301, -0.29708] |
| Updating | 2.90719 | -0.31052 | 8–0 | [-0.36113, -0.26957] |

| Year | Teams | Games | c_team | Independent | Shared | Raw | Updating |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2017 | 351 | 5187 | 1.0 | 3.13695 | 2.84588 | 2.84588 | 2.88258 |
| 2018 | 351 | 5173 | 1.5 | 3.37133 | 2.92768 | 2.91752 | 2.95787 |
| 2019 | 353 | 4955 | 1.5 | 3.18147 | 2.83229 | 2.82274 | 2.87515 |
| 2022 | 358 | 5141 | 1.5 | 3.15763 | 2.87080 | 2.87209 | 2.86743 |
| 2023 | 363 | 5405 | 1.5 | 3.34506 | 2.97293 | 2.97766 | 3.01027 |
| 2024 | 362 | 5101 | 1.5 | 3.14602 | 2.86360 | 2.84550 | 2.88852 |
| 2025 | 364 | 5137 | 1.5 | 3.24113 | 2.87847 | 2.86874 | 2.88736 |
| 2026 | 365 | 5149 | 1.5 | 3.16271 | 2.85550 | 2.87225 | 2.88790 |

Each model column gives the expected count and Brier score.

| Record | N | Observed | Independent | Shared | Raw | Updating |
| --- | --- | --- | --- | --- | --- | --- |
| Unbeaten | 2867 | 1 | 0.31 / 0.000358 | 3.34 / 0.000402 | 2.03 / 0.000381 | 1.15 / 0.000371 |
| 20+ | 2867 | 543 | 440.21 / 0.119762 | 605.18 / 0.113683 | 570.90 / 0.113520 | 536.26 / 0.114461 |
| 0–2 | 2867 | 28 | 6.67 / 0.008815 | 41.81 / 0.009187 | 30.79 / 0.008980 | 20.96 / 0.008752 |
| League ≥75% | 2864 | 396 | 276.11 / 0.101507 | 454.92 / 0.099351 | 416.23 / 0.098769 | 376.96 / 0.098746 |

## Illustrative Big Ten tournament paths

| Year | Preseason leader | League games | Field | Independent | Shared | Raw | Updating |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2025 | Ohio State | 81 | 2 | 68.0% | 55.9% | 55.9% | 58.6% |
| 2026 | Michigan State | 162 | 4 | 29.7% | 19.1% | 22.1% | 22.3% |
