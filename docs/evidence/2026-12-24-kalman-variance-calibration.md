# Should a CORS spread carry a different amount of uncertainty each week?

**Hold the published win chances in both sports.** Football log loss fell by 0.000953 nats per game and Brier fell by 0.000314. The simultaneous interval still includes zero. Refitting just the constant SD captured almost the entire gain. Basketball log loss rose by 0.000018 despite a small Brier improvement. Neither result clears the [December calibration screen](2026-12-forecast-calibration.md).

The distinction matters for [One Season, One Team](2026-12-24-one-season-one-team.md). A team can surprise us for several games in a row even if its individual game prices need little adjustment. Nothing here changes a published spread, probability, ranking or game credit.

## What did the filter know?

The [roadmap](../plans/2026-12-24-roadmap-committee.md) cites an exploratory football result of 0.531783. It also cites a fall in stated team-gap variance from 158 to 57 points² while miss-implied variance stayed around 17–32. The two observations are compatible.

- Across 1960–2025, stated variance fell from 160.09 to 57.57. The excess of observed error variance over 15² ranged from 15.69 to 34.34. This check counts a week once even if the [football cap](../adr/0032-limit-football-credit-for-fcs-blowouts.md) triggers a second fit. It excludes open 2026. Those choices explain why the counts differ from the preliminary replay.
- In the nine held-out football seasons the excess ranged from 22.70 to 39.17. The slope fitted to earlier squared errors hit zero in the first four folds. Basketball showed a much steeper early decline in error variance. Its fitted SD still failed to improve pooled game log loss.
- “Miss minus fixed SD²” uses the population variance of signed margin errors in each bucket. This is a diagnostic conditional on the assumed noise floor. It mixes schedule, venue, bias and model errors and cannot identify the true uncertainty of team strength.

## Design

Replay the production v1.1.0 filters from archive genesis with local observers. For each game take `V = P[h,h] + P[a,a] − 2P[h,a]`. Football uses the pre-fit matrix including weekly innovation, before any result in that week. Basketball uses the preceding Monday's covariance, including only released observations. The common court node affects the filter, but V measures the team contrast alone. All eligible replay lines must equal the archived lines to the hundredth. A separate 48-node integration checks the published probabilities on all evaluation games.

Using only completed 2008 through year − 1 games in each sport, regress squared home-margin errors on 1 and V by nonnegative least squares. The intercept is s₀² and slope is c. Price that year's unchanged lines with a variance-matched t(14) of SD `sqrt(s₀² + cV)`. The baseline uses SD 15 (football) or 11 (basketball). The RMSE control uses the same prior data and c = 0. All estimates are out of sample by season. No candidate is chosen using the evaluation scores.

Score one decided FBS–FBS or D-I–D-I final per row in 2017–2025 football and 2017–2026 basketball, including the pandemic seasons to match the earlier game study. Exclude both rows of 42 duplicate basketball fixtures in 2012–13 from fitting. Earlier roster gaps, missing neutral-site flags and duplicate results can still affect carried ratings. The December 24 snapshots differ from the November hashes, including slight football line revisions. These historical reconstructions cannot establish what the site displayed before kickoff or tipoff.

Use the [same paired protocol](../../scripts/forecast_research/metrics.py) with 50,000 whole-season draws and 4,000 whole-week draws within seasons, seed 311312. Preserve game weights, clamp logs at 10⁻¹² and keep fits fixed in resamples. Deltas subtract the fixed baseline. Omit-one ranges drop each evaluation season in turn. Require at least 0.0005 nats improvement, lower Brier, improvements in at least two thirds of seasons and a negative upper log-loss endpoint. Retain the prior 12-comparison Bonferroni threshold (two-sided tails 0.025/12) and check the exact multinomial season mixtures too. Other intervals are descriptive. Overlapping training histories and prior exploration limit independent inference.

## Reproduce offline

Use the two SHA-256-pinned December archives below. Both open with `mode=ro&immutable=1`. The script makes no network calls. Omit `--check` to regenerate the tables or use `--json` for the unrounded aggregates.

```sh
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
DATA="$HOME/dev/sportsrank/.sportsrank/native-backups/pre-old-money-20261224"
PY="$HOME/dev/sportsrank/.venv/bin/python"
"$PY" -m scripts.forecast_research.kalman_variance_winprob --data "$DATA" --check
```

<!-- computed -->
## Paired held-out games

### Football

6,800 games. Lower loss in 7/9 seasons. Family screen **miss**.

| Score | Fixed | Fitted | Change | Season 95% | Week 95% | Omit one |
| --- | --- | --- | --- | --- | --- | --- |
| Log loss | 0.532864 | 0.531910 | -0.000953 | [-0.001867, -0.000170] | [-0.001732, -0.000223] | [-0.001138, -0.000627] |
| Brier | 0.180022 | 0.179708 | -0.000314 | [-0.000548, -0.000104] | [-0.000521, -0.000114] | [-0.000365, -0.000229] |

Bonferroni log-loss interval [-0.002304, +0.000079], exact [-0.002311, +0.000083]. Against a refitted constant SD (prior RMSE), the log-loss change is -0.000003, season 95% [-0.000008, +0.000002].

| Year | Train | Test | s₀ | c | Fixed LL | Fitted LL | Δ LL | Fixed Brier | Fitted Brier |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2017 | 6618 | 776 | 15.995 | 0.0000 | 0.514010 | 0.513961 | -0.000049 | 0.173302 | 0.173109 |
| 2018 | 7394 | 772 | 16.010 | 0.0000 | 0.508330 | 0.508004 | -0.000326 | 0.170665 | 0.170436 |
| 2019 | 8166 | 774 | 16.051 | 0.0000 | 0.500621 | 0.501007 | +0.000386 | 0.167068 | 0.167147 |
| 2020 | 8940 | 534 | 16.035 | 0.0000 | 0.553804 | 0.551624 | -0.002180 | 0.186649 | 0.186240 |
| 2021 | 9474 | 770 | 16.023 | 0.0184 | 0.546809 | 0.544514 | -0.002295 | 0.185192 | 0.184533 |
| 2022 | 10244 | 776 | 16.004 | 0.0267 | 0.574308 | 0.570819 | -0.003489 | 0.196657 | 0.195682 |
| 2023 | 11020 | 792 | 15.949 | 0.0427 | 0.529820 | 0.529577 | -0.000243 | 0.177255 | 0.177293 |
| 2024 | 11812 | 798 | 16.031 | 0.0082 | 0.548809 | 0.547561 | -0.001248 | 0.187431 | 0.186916 |
| 2025 | 12610 | 808 | 15.898 | 0.0560 | 0.525602 | 0.526017 | +0.000415 | 0.177938 | 0.177928 |

**Held-out variance in points squared**

| Weeks | N | Stated V | Miss variance | Miss minus fixed SD² |
| --- | --- | --- | --- | --- |
| 0–2 | 774 | 154.31 | 264.17 | 39.17 |
| 3–5 | 1354 | 105.32 | 256.59 | 31.59 |
| 6–8 | 1393 | 78.39 | 256.96 | 31.96 |
| 9–11 | 1470 | 65.91 | 247.70 | 22.70 |
| 12+ | 1809 | 58.57 | 260.17 | 35.17 |

**1960–2025 football replay variance in points squared**

| Weeks | N | Stated V | Miss variance | Miss minus fixed SD² |
| --- | --- | --- | --- | --- |
| 0–2 | 3900 | 160.09 | 253.18 | 28.18 |
| 3–5 | 9785 | 116.93 | 259.34 | 34.34 |
| 6–8 | 10387 | 80.38 | 245.02 | 20.02 |
| 9–11 | 10354 | 63.18 | 240.69 | 15.69 |
| 12+ | 8704 | 57.57 | 251.21 | 26.21 |

Archive SHA-256 `c705abf38b94312e4bb62295027f9949011d86187f1d847df24490bd3d59faff`

### Basketball

54,322 games. Lower loss in 6/10 seasons. Family screen **miss**.

| Score | Fixed | Fitted | Change | Season 95% | Week 95% | Omit one |
| --- | --- | --- | --- | --- | --- | --- |
| Log loss | 0.530488 | 0.530506 | +0.000018 | [-0.000151, +0.000192] | [-0.000153, +0.000193] | [-0.000035, +0.000071] |
| Brier | 0.179269 | 0.179259 | -0.000010 | [-0.000062, +0.000043] | [-0.000058, +0.000035] | [-0.000027, +0.000008] |

Bonferroni log-loss interval [-0.000219, +0.000271], exact [-0.000222, +0.000273]. Against a refitted constant SD (prior RMSE), the log-loss change is +0.000031, season 95% [-0.000133, +0.000209].

| Year | Train | Test | s₀ | c | Fixed LL | Fitted LL | Δ LL | Fixed Brier | Fitted Brier |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2017 | 47467 | 5520 | 9.883 | 1.2061 | 0.520848 | 0.520732 | -0.000116 | 0.175202 | 0.175166 |
| 2018 | 52987 | 5501 | 9.916 | 1.2104 | 0.519419 | 0.519731 | +0.000312 | 0.174441 | 0.174514 |
| 2019 | 58488 | 5597 | 9.954 | 1.2144 | 0.525633 | 0.525467 | -0.000166 | 0.177527 | 0.177470 |
| 2020 | 64085 | 5328 | 9.993 | 1.2180 | 0.527393 | 0.527325 | -0.000068 | 0.177654 | 0.177645 |
| 2021 | 69413 | 3944 | 9.984 | 1.2653 | 0.548133 | 0.548510 | +0.000377 | 0.187366 | 0.187422 |
| 2022 | 73357 | 5475 | 10.002 | 1.2893 | 0.528465 | 0.528202 | -0.000263 | 0.178123 | 0.178028 |
| 2023 | 78832 | 5715 | 9.990 | 1.3128 | 0.547738 | 0.547303 | -0.000434 | 0.185520 | 0.185355 |
| 2024 | 84547 | 5726 | 10.029 | 1.2998 | 0.538273 | 0.538240 | -0.000033 | 0.181699 | 0.181730 |
| 2025 | 90273 | 5764 | 10.076 | 1.2714 | 0.524545 | 0.524744 | +0.000199 | 0.177556 | 0.177538 |
| 2026 | 96037 | 5752 | 10.096 | 1.2849 | 0.528813 | 0.529276 | +0.000463 | 0.179604 | 0.179743 |

**Held-out variance in points squared**

| Weeks | N | Stated V | Miss variance | Miss minus fixed SD² |
| --- | --- | --- | --- | --- |
| 0–3 | 12199 | 29.67 | 148.53 | 27.53 |
| 4–7 | 8761 | 18.51 | 134.76 | 13.76 |
| 8–11 | 13017 | 14.26 | 122.39 | 1.39 |
| 12–15 | 13173 | 11.00 | 121.02 | 0.02 |
| 16+ | 7172 | 9.78 | 122.08 | 1.08 |

Archive SHA-256 `c9804222ae81777b20db8d6e77dd1f70f1004ee03c3bdd229230b010853cf3aa`
