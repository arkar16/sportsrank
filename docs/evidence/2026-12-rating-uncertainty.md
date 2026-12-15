# Can CORS tell when a forecast is less certain?

**Keep current public win odds.** The spread error varies across sports and parts of the season. Its distribution supplies useful information about plausible final margins. A range that covers more final scores can still assign worse odds to the winner. None of the three new uncertainty estimates passed the [registered screen](https://github.com/arkar16/sportsrank/issues/318) for either research target.

![Observed coverage of central 80% prediction intervals for five scale estimates](2026-12-rating-uncertainty.png)

## What the results mean

- **Football ranges are too narrow.** Applying the current win probability distribution to final margins gives 75.94% coverage for an 80% range and 87.00% for a 90% range. Both tails miss more games than expected. Simply scaling by earlier complete seasons’ RMSE moves coverage to 78.85% and 89.71%. It improves the weighted interval score in all nine seasons, by 0.01907 points overall. The gain drops from 0.02646 through 2020 to 0.01371 thereafter and just 0.00033 in 2025. Use this simple scale as a comparator on future data. It was a control in this study. In the [original win probability study](2026-12-forecast-calibration.md) its improvement was inconclusive after multiple comparisons.
- **Extra football complexity adds little.** Rating uncertainty describes uncertainty about team strength. Historical spread error already includes that uncertainty. Adding both in full gives an 80% range covering 82.29%, and the interval score worsens relative to prior RMSE in every season. Estimating how much to add instead leaves State within 0.00001 points of the simple control. Reject Add for football and retain the simpler comparator.
- **Basketball uncertainty matters most with little evidence.** For 5,189 games where either team had at most one earlier eligible result, the 80% range covered just 74.45%. Add increased that to 79.67%, yet made log loss 0.00141 nats worse per game in that group. Actual margin RMSE was 12.56 points there and 10.99 late in the season. Add, State and Context improved interval score overall in all ten seasons, with weaker results late. Context gave the largest pooled improvement, 0.00709 points, short of the 0.010 criterion. Its overall log loss was 0.00013 higher. Keep uncertainty as an interval research lead. Do not use it to soften every favorite's odds.
- **Interpretation.** The probability that an underdog wins is only one point on the distribution of possible margins. Early large favorites can win as expected yet cover a wide range of winning margins. Home schedules, experience and large mismatches overlap. These observational comparisons cannot determine what caused the errors. All results use previously examined reconstructions. No new holdout or issued-forecast claim follows.

## Experiment ledger

This offline [follow-up](https://github.com/arkar16/sportsrank/issues/318) builds on the [fixed cohorts and calibration baseline](2026-12-forecast-calibration.md#cohort-and-interpretation) from [#314](https://github.com/arkar16/sportsrank/pull/314). For each target year from 2017 to 2025 football or 2026 basketball, estimate parameters from completed seasons starting in 2008 and ending before the target year. No new fitting within that year. Earlier eligible game totals and the pregame state may update between slates. The median, expected margin, game credit, rating order, winner selection and all production code stay unchanged.

Let s be 15 football or 11 basketball. V is the pregame variance of the difference in team ratings, equal to the sum of the two marginal variances minus twice their covariance. It excludes current-week innovations, game noise and uncertainty in home advantage. Every method keeps the variance-matched t(14) distribution and changes only its standard deviation.

| Scale | Predictive variance |
| --- | --- |
| Fixed | s² |
| RMSE scale | Mean squared margin error over earlier complete seasons |
| Add | s² + V |
| State | s² times a fitted variance ratio, using V/s² |
| Context | State features plus capped absolute margin and earlier scoring environment |

For State and Context regress the squared error divided by s² on the listed predictors and an unpenalized intercept. Minimize total squared error plus 25 times squared slope norm. Clip predicted ratios to [0.5, 2.5]. Cap absolute margin divided by s at 3. For each team, sum earlier eligible combined scores this season minus 50 per game in football or 140 in basketball, then divide by four plus its eligible game count. Average the estimates for the two teams and divide by s. This is a scoring proxy. The fixtures do not measure possessions. Context here estimates variance, independently of any point correction.

### State and cutoff audit

Use the frozen v1.1.0 filters from 1897 football and 1949 basketball. Private observers read the covariance before each batch of results. In football remove the diagonal innovation applied between forecasting and fitting. Check that the capped and uncapped fits agree on the prior. In basketball use the last completed update at or before each pregame cutoff, including weeks without a result. The filter skips preseason updates, including one 1951 supplemental observation at Week 0. A Division I result in that batch would fail verification.

The [November reader](../../scripts/evaluate_cors_v12_challengers.py) reproduced its published 28,905 exact basketball spreads in 32,376 games from 2021–26, with a maximum difference of 0.07 points. It resolves supplemental namesakes using source IDs only for rows missing a start time. The pinned snapshot contains starts, including on two unlined games in 2012 and 2013 whose opponents shared a Division I display name. The [canonical adapter](../../web/archive_basketball.py) resolves supplemental teams from provider IDs regardless of tipoff availability. With these inputs every paired spread matches the archive to the hundredth in both sports. Use this reader in future studies. The older challengers were not rerun.

The primary state reproduces the archive, including the 42 disputed basketball fixtures. Both copies are excluded from all fits, totals and scoring. A second run omits both copies from the state updates too, retaining the same evaluation centers and pairs. Increasing the first 2024 Week 3 home margin by 60 points in memory checks the release boundary. Only later eligible forecasts may respond. The pinned data cannot establish what revisions were known at historical issue time.

### Scores and decision rules

For the central 50%, 80%, 90% and 95% ranges, let h be the half-width, α the total uncovered probability and r the actual minus forecast margin. Each range contributes `α × h + max(0, abs(r) − h)`. Add half the absolute error at the median and divide by 4.5 for the [weighted interval score](https://journals.plos.org/ploscompbiol/article?id=10.1371/journal.pcbi.1008618) (WIS) in points. This penalizes wide ranges and misses. Count endpoints as covered. Lower WIS, log loss (LL) and Brier are better. Deltas subtract the named control, otherwise Fixed.

Use 50,000 paired whole-season and 4,000 paired within-season week draws, seed 311312. The primary family comprises three candidates × two sports × three contrasts, with Bonferroni 95% bounds. Check each adjusted interval against the exact multinomial distribution of whole-season resamples. Other intervals are descriptive, including the post-comparison contrast of the two controls. Preserve game weights. Omitted seasons leave predictions fixed. The small number of years and overlapping training histories limit generalization.

- For ranges require WIS improvement of at least 0.010 vs Fixed and improvements in at least two thirds of seasons. Both WIS upper bounds vs Fixed and RMSE scale must be negative. Pooled absolute coverage error at 80% and 90% must not increase vs Fixed.
- For odds independently require log loss improvement of at least 0.0005 nats vs Fixed, a negative adjusted upper bound, lower Brier and better log loss in at least two thirds of seasons. No control can qualify on retrospective diagnostics.

### Reproduce offline

Follow the [private archive and environment setup](2026-12-forecast-calibration.md#reproduce-offline). Omit `--check` to regenerate or use `--json` to inspect fold parameters, bounds, clipping counts and group metrics. The fit digest includes the ordered paired game IDs and pregame variances rounded to millionths. One integrated WSL run used 77.1 seconds of user CPU and 428,844 KiB peak RSS. A separate calculation using time-indexed team sums, augmented least squares, direct t density integration and nine quantile losses reproduced the annual scores on 305,610 game-model pairs. No new cloud submission.

```sh
uv run --locked python -m unittest tests.test_rating_uncertainty
uv run --locked python -m scripts.forecast_research.uncertainty_report --check
```

<!-- computed -->
## Football

All 13,418 paired lines matched. The score intervention preserved 11,952 earlier pairs and changed 658 later variances in 2024. Each method retains RMSE 16.02476, MAE 12.70116 and 4,885 correct picks on 6,800 decisions.

| Scale | WIS [95%] | 50% covered | 80% covered | 90% covered | 95% covered |
| --- | --- | --- | --- | --- | --- |
| Fixed | 6.10890 [6.03099, 6.19221] | 46.31% | 75.94% | 87.00% | 93.69% |
| RMSE scale | 6.08983 [6.01853, 6.16649] | 48.56% | 78.85% | 89.71% | 95.21% |
| Add | 6.10939 [6.04251, 6.18019] | 51.97% | 82.29% | 92.47% | 96.79% |
| State | 6.08984 [6.01817, 6.16683] | 48.53% | 78.81% | 89.75% | 95.22% |
| Context | 6.08994 [6.01933, 6.16502] | 48.35% | 78.59% | 89.43% | 95.16% |

Prior RMSE minus fixed WIS was -0.019065, season 95% [-0.025930, -0.012256], week 95% [-0.026259, -0.011980], better in 9/9 seasons.

| Scale | Measure | Δ | Better years | Family 95% | Exact check | Season 95% | Week 95% | Omit one year |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Add | WIS vs fixed | +0.000492 | 5/9 | [-0.020030, +0.019101] | [-0.020219, +0.019326] | [-0.013161, +0.013357] | [-0.016464, +0.017687] | [-0.003211, +0.004354] |
| Add | WIS vs prior RMSE | +0.019557 | 0/9 | [+0.007614, +0.029865] | [+0.007677, +0.029954] | [+0.011745, +0.026785] | [+0.009219, +0.030661] | [+0.017436, +0.022002] |
| Add | Log loss | -0.000724 | 4/9 | [-0.004099, +0.001839] | [-0.004136, +0.001867] | [-0.002922, +0.001140] | [-0.002469, +0.000985] | [-0.001146, -0.000052] |
| State | WIS vs fixed | -0.019056 | 9/9 | [-0.028744, -0.009377] | [-0.028817, -0.009148] | [-0.025625, -0.012576] | [-0.026376, -0.011941] | [-0.021440, -0.017532] |
| State | WIS vs prior RMSE | +0.000010 | 6/9 | [-0.000536, +0.000553] | [-0.000541, +0.000556] | [-0.000346, +0.000368] | [-0.000282, +0.000282] | [-0.000103, +0.000151] |
| State | Log loss | -0.000937 | 7/9 | [-0.002328, +0.000104] | [-0.002341, +0.000115] | [-0.001844, -0.000162] | [-0.001715, -0.000209] | [-0.001119, -0.000608] |
| Context | WIS vs fixed | -0.018956 | 9/9 | [-0.032165, -0.008043] | [-0.032222, -0.007862] | [-0.027415, -0.011373] | [-0.028017, -0.010262] | [-0.021434, -0.016374] |
| Context | WIS vs prior RMSE | +0.000110 | 6/9 | [-0.004884, +0.005066] | [-0.005024, +0.005044] | [-0.003284, +0.003398] | [-0.004856, +0.004922] | [-0.000970, +0.001274] |
| Context | Log loss | -0.000692 | 5/9 | [-0.002352, +0.000479] | [-0.002377, +0.000492] | [-0.001743, +0.000155] | [-0.001483, +0.000037] | [-0.000946, -0.000279] |

| Scale | Brier | Δ Brier [95%] | Log loss | AUC | Intercept | Slope | ECE (%) | Advance ranges / odds |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Fixed | 0.180022 | Control | 0.532863 | 0.7984 [0.7827, 0.8142] | 0.0620 [0.0136, 0.1105] | 0.8956 [0.8318, 0.9594] | 2.35 [1.77, 3.55] | Control |
| RMSE scale | 0.179708 | Control | 0.531912 | 0.7984 [0.7827, 0.8142] | 0.0621 [0.0136, 0.1106] | 0.9616 [0.8941, 1.0291] | 1.56 [1.35, 2.71] | Control |
| Add | 0.179664 | -0.000358 [-0.000925, 0.000155] | 0.532140 | 0.7985 [0.7828, 0.8142] | 0.0650 [0.0166, 0.1135] | 1.0536 [0.9812, 1.1260] | 1.81 [1.38, 2.72] | No / No |
| State | 0.179711 | -0.000311 [-0.000545, -0.000101] | 0.531926 | 0.7984 [0.7827, 0.8141] | 0.0621 [0.0136, 0.1106] | 0.9614 [0.8939, 1.0290] | 1.58 [1.35, 2.72] | No / No |
| Context | 0.179760 | -0.000262 [-0.000544, -0.000008] | 0.532171 | 0.7983 [0.7827, 0.8139] | 0.0621 [0.0141, 0.1102] | 0.9510 [0.8836, 1.0184] | 1.62 [1.29, 2.71] | No / No |

<details><summary>Interval widths, coverage and missed tails</summary>

| Scale | Target | Width in points | Coverage, % [95%] | Below | Above |
| --- | --- | --- | --- | --- | --- |
| Fixed | 50% | 19.232 | 46.31 [45.28, 47.21] | 26.46% | 27.24% |
| Fixed | 80% | 37.358 | 75.94 [75.04, 76.91] | 12.09% | 11.97% |
| Fixed | 90% | 48.920 | 87.00 [86.21, 87.69] | 6.43% | 6.57% |
| Fixed | 95% | 59.571 | 93.69 [93.27, 94.16] | 3.09% | 3.22% |
| RMSE scale | 50% | 20.571 | 48.56 [47.34, 49.59] | 25.31% | 26.13% |
| RMSE scale | 80% | 39.959 | 78.85 [77.93, 79.84] | 10.44% | 10.71% |
| RMSE scale | 90% | 52.326 | 89.71 [89.11, 90.27] | 4.99% | 5.31% |
| RMSE scale | 95% | 63.718 | 95.21 [94.77, 95.61] | 2.25% | 2.54% |
| Add | 50% | 22.398 | 51.97 [50.86, 52.90] | 23.79% | 24.24% |
| Add | 80% | 43.509 | 82.29 [81.59, 83.03] | 8.69% | 9.01% |
| Add | 90% | 56.975 | 92.47 [91.89, 93.00] | 3.68% | 3.85% |
| Add | 95% | 69.379 | 96.79 [96.61, 96.98] | 1.51% | 1.69% |
| State | 50% | 20.569 | 48.53 [47.30, 49.58] | 25.31% | 26.16% |
| State | 80% | 39.955 | 78.81 [77.86, 79.80] | 10.47% | 10.72% |
| State | 90% | 52.321 | 89.75 [89.15, 90.31] | 4.97% | 5.28% |
| State | 95% | 63.712 | 95.22 [94.75, 95.65] | 2.25% | 2.53% |
| Context | 50% | 20.530 | 48.35 [47.16, 49.42] | 25.44% | 26.21% |
| Context | 80% | 39.880 | 78.59 [77.85, 79.36] | 10.68% | 10.74% |
| Context | 90% | 52.223 | 89.43 [88.98, 89.86] | 5.18% | 5.40% |
| Context | 95% | 63.593 | 95.16 [94.77, 95.54] | 2.26% | 2.57% |

</details>

### Annual and conditional diagnostics

| Group | Games | Actual RMSE | 80% fixed | 80% Add | 80% State | 80% Context | Δ WIS RMSE scale | Δ WIS Add | Δ WIS State | Δ WIS Context | Δ LL Context |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2017 | 776 | 16.135 | 75.52% | 82.35% | 78.22% | 78.61% | -0.02681 | -0.00782 | -0.02693 | -0.02736 | +0.000083 |
| 2018 | 772 | 16.440 | 73.83% | 80.83% | 76.68% | 77.20% | -0.03013 | -0.02967 | -0.02924 | -0.03911 | +0.000220 |
| 2019 | 774 | 15.860 | 76.49% | 81.40% | 78.42% | 78.55% | -0.01467 | +0.01368 | -0.01480 | -0.00858 | +0.001284 |
| 2020 | 534 | 16.667 | 74.16% | 81.65% | 77.15% | 78.09% | -0.03773 | -0.03161 | -0.03693 | -0.04255 | -0.002528 |
| 2021 | 770 | 16.104 | 75.45% | 81.17% | 78.57% | 77.53% | -0.02678 | -0.01040 | -0.02679 | -0.01821 | -0.000605 |
| 2022 | 776 | 15.881 | 77.32% | 83.76% | 81.06% | 80.15% | -0.00858 | +0.02137 | -0.00878 | -0.00932 | -0.003903 |
| 2023 | 792 | 15.948 | 75.76% | 82.20% | 77.90% | 77.27% | -0.01499 | +0.02066 | -0.01458 | -0.01818 | +0.000118 |
| 2024 | 798 | 15.919 | 75.44% | 82.83% | 79.32% | 79.07% | -0.01838 | -0.01117 | -0.01859 | -0.01503 | -0.001235 |
| 2025 | 808 | 15.472 | 78.84% | 84.16% | 81.31% | 80.57% | -0.00033 | +0.02795 | -0.00137 | -0.00058 | -0.000248 |
| 2017–20 | 2856 | 16.245 | 75.07% | 81.55% | 77.66% | 78.12% | -0.02646 | -0.01235 | -0.02614 | -0.02829 | -0.000043 |
| 2021+ | 3944 | 15.863 | 76.57% | 82.83% | 79.64% | 78.93% | -0.01371 | +0.00979 | -0.01393 | -0.01220 | -0.001163 |
| Omit 2020–21 | 5496 | 15.950 | 76.18% | 82.51% | 79.00% | 78.78% | -0.01617 | +0.00514 | -0.01623 | -0.01677 | -0.000526 |
| Early | 1192 | 16.457 | 74.58% | 84.23% | 76.51% | 76.59% | -0.03366 | +0.01766 | -0.03370 | -0.03378 | -0.000985 |
| Middle | 2329 | 15.894 | 77.03% | 82.74% | 79.78% | 79.09% | -0.01775 | +0.00224 | -0.01747 | -0.01160 | -0.001069 |
| Late | 3279 | 15.958 | 75.66% | 81.27% | 78.96% | 78.96% | -0.01469 | -0.00699 | -0.01486 | -0.01879 | -0.000319 |
| 0–1 prior games | 1345 | 16.510 | 74.28% | 83.87% | 76.36% | 76.51% | -0.03489 | +0.01565 | -0.03477 | -0.03410 | -0.001833 |
| 2+ prior games | 5455 | 15.903 | 76.35% | 81.91% | 79.41% | 79.10% | -0.01516 | -0.00324 | -0.01518 | -0.01522 | -0.000411 |
| Non-neutral | 6267 | 15.996 | 75.95% | 82.35% | 78.81% | 78.55% | -0.01944 | -0.00047 | -0.01940 | -0.01855 | -0.000587 |
| Home favorite | 3832 | 15.797 | 76.36% | 82.91% | 79.44% | 79.20% | -0.01573 | +0.00909 | -0.01571 | -0.01819 | -0.000066 |
| Road favorite | 2435 | 16.304 | 75.32% | 81.48% | 77.82% | 77.54% | -0.02529 | -0.01551 | -0.02521 | -0.01912 | -0.001408 |
| Neutral | 533 | 16.362 | 75.80% | 81.61% | 78.80% | 78.99% | -0.01460 | +0.01175 | -0.01498 | -0.02371 | -0.001932 |
| Large mismatch | 771 | 15.959 | 74.45% | 81.84% | 77.04% | 76.26% | -0.02363 | +0.00286 | -0.02464 | -0.02003 | +0.000279 |
| Other margins | 6029 | 16.033 | 76.13% | 82.35% | 79.03% | 78.89% | -0.01848 | +0.00019 | -0.01834 | -0.01882 | -0.000817 |
| Conference | 4716 | 15.787 | 76.63% | 82.15% | 79.69% | 79.35% | -0.01306 | +0.00562 | -0.01309 | -0.01152 | -0.000667 |
| Nonconference | 1619 | 16.633 | 73.81% | 82.77% | 76.41% | 76.28% | -0.03637 | -0.01178 | -0.03663 | -0.03775 | -0.001095 |
| Regular subset | 6044 | 15.976 | 75.96% | 82.54% | 78.84% | 78.52% | -0.01890 | +0.00334 | -0.01886 | -0.01697 | -0.000657 |
| Postseason flag | 436 | 16.993 | 74.08% | 78.90% | 76.83% | 77.75% | -0.03566 | -0.04352 | -0.03623 | -0.04650 | -0.002751 |
| Phase uncertain | 320 | 15.583 | 78.12% | 82.19% | 80.94% | 80.94% | +0.00038 | +0.00668 | +0.00063 | -0.01901 | +0.001434 |
| Independent involved | 465 | 16.264 | 76.34% | 82.15% | 78.28% | 78.92% | -0.01971 | -0.00876 | -0.01839 | -0.02892 | +0.000454 |

## Basketball

All 101,789 paired lines matched. The score intervention preserved 85,842 earlier pairs and changed 4,431 later variances in 2024. Each method retains RMSE 11.40538, MAE 8.97471 and 39,382 correct picks on 54,292 decisions.

| Scale | WIS [95%] | 50% covered | 80% covered | 90% covered | 95% covered |
| --- | --- | --- | --- | --- | --- |
| Fixed | 4.34018 [4.29935, 4.38626] | 48.02% | 78.11% | 88.66% | 94.14% |
| RMSE scale | 4.33987 [4.29972, 4.38529] | 48.06% | 78.18% | 88.69% | 94.18% |
| Add | 4.33373 [4.29537, 4.37693] | 50.86% | 80.92% | 90.72% | 95.54% |
| State | 4.33584 [4.29593, 4.38065] | 48.08% | 78.06% | 88.69% | 94.23% |
| Context | 4.33309 [4.29361, 4.37724] | 48.52% | 78.49% | 89.06% | 94.47% |

Prior RMSE minus fixed WIS was -0.000306, season 95% [-0.001178, +0.000568], week 95% [-0.000647, +0.000023], better in 6/10 seasons.

| Scale | Measure | Δ | Better years | Family 95% | Exact check | Season 95% | Week 95% | Omit one year |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Add | WIS vs fixed | -0.006451 | 10/10 | [-0.010948, -0.002834] | [-0.011069, -0.002822] | [-0.009412, -0.003881] | [-0.009602, -0.003307] | [-0.006983, -0.005589] |
| Add | WIS vs prior RMSE | -0.006145 | 10/10 | [-0.010026, -0.003275] | [-0.010056, -0.003285] | [-0.008582, -0.004112] | [-0.009139, -0.003154] | [-0.006679, -0.005383] |
| Add | Log loss | +0.000219 | 2/10 | [-0.000222, +0.000585] | [-0.000217, +0.000588] | [-0.000063, +0.000474] | [-0.000063, +0.000517] | [+0.000137, +0.000326] |
| State | WIS vs fixed | -0.004339 | 10/10 | [-0.007041, -0.002118] | [-0.007037, -0.002124] | [-0.006070, -0.002772] | [-0.006692, -0.002209] | [-0.004720, -0.003684] |
| State | WIS vs prior RMSE | -0.004033 | 10/10 | [-0.005758, -0.002186] | [-0.005732, -0.002187] | [-0.005165, -0.002856] | [-0.006275, -0.001946] | [-0.004492, -0.003658] |
| State | Log loss | +0.000004 | 6/10 | [-0.000228, +0.000252] | [-0.000233, +0.000255] | [-0.000156, +0.000169] | [-0.000156, +0.000168] | [-0.000046, +0.000054] |
| Context | WIS vs fixed | -0.007088 | 10/10 | [-0.011389, -0.004041] | [-0.011417, -0.004048] | [-0.009791, -0.004922] | [-0.009581, -0.004746] | [-0.007656, -0.005958] |
| Context | WIS vs prior RMSE | -0.006782 | 10/10 | [-0.010143, -0.004041] | [-0.010131, -0.004041] | [-0.008905, -0.004912] | [-0.009191, -0.004476] | [-0.007287, -0.005933] |
| Context | Log loss | +0.000132 | 4/10 | [-0.000187, +0.000490] | [-0.000193, +0.000498] | [-0.000086, +0.000367] | [-0.000058, +0.000332] | [+0.000049, +0.000208] |

| Scale | Brier | Δ Brier [95%] | Log loss | AUC | Intercept | Slope | ECE (%) | Advance ranges / odds |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Fixed | 0.179269 | Control | 0.530488 | 0.7798 [0.7738, 0.7858] | 0.0037 [-0.0218, 0.0292] | 0.9788 [0.9550, 1.0027] | 0.67 [0.51, 1.09] | Control |
| RMSE scale | 0.179263 | Control | 0.530475 | 0.7798 [0.7738, 0.7858] | 0.0037 [-0.0218, 0.0292] | 0.9797 [0.9567, 1.0028] | 0.67 [0.51, 1.08] | Control |
| Add | 0.179267 | -0.000002 [-0.000069, 0.000057] | 0.530708 | 0.7798 [0.7738, 0.7858] | 0.0034 [-0.0218, 0.0285] | 1.0519 [1.0267, 1.0771] | 0.75 [0.63, 1.17] | No / No |
| State | 0.179256 | -0.000012 [-0.000062, 0.000037] | 0.530492 | 0.7798 [0.7738, 0.7858] | 0.0036 [-0.0214, 0.0287] | 0.9828 [0.9600, 1.0056] | 0.73 [0.52, 1.12] | No / No |
| Context | 0.179274 | 0.000006 [-0.000040, 0.000049] | 0.530621 | 0.7797 [0.7737, 0.7857] | 0.0027 [-0.0223, 0.0277] | 1.0046 [0.9792, 1.0301] | 0.70 [0.53, 1.06] | No / No |

<details><summary>Interval widths, coverage and missed tails</summary>

| Scale | Target | Width in points | Coverage, % [95%] | Below | Above |
| --- | --- | --- | --- | --- | --- |
| Fixed | 50% | 14.103 | 48.02 [47.37, 48.72] | 26.14% | 25.84% |
| Fixed | 80% | 27.396 | 78.11 [77.65, 78.53] | 10.76% | 11.13% |
| Fixed | 90% | 35.874 | 88.66 [88.39, 88.89] | 5.43% | 5.91% |
| Fixed | 95% | 43.685 | 94.14 [93.97, 94.30] | 2.76% | 3.10% |
| RMSE scale | 50% | 14.117 | 48.06 [47.48, 48.67] | 26.12% | 25.83% |
| RMSE scale | 80% | 27.423 | 78.18 [77.80, 78.53] | 10.74% | 11.08% |
| RMSE scale | 90% | 35.910 | 88.69 [88.43, 88.93] | 5.41% | 5.90% |
| RMSE scale | 95% | 43.728 | 94.18 [94.02, 94.31] | 2.74% | 3.08% |
| Add | 50% | 15.056 | 50.86 [50.24, 51.51] | 24.71% | 24.42% |
| Add | 80% | 29.247 | 80.92 [80.46, 81.37] | 9.31% | 9.76% |
| Add | 90% | 38.299 | 90.72 [90.51, 90.92] | 4.40% | 4.88% |
| Add | 95% | 46.638 | 95.54 [95.38, 95.68] | 2.09% | 2.37% |
| State | 50% | 14.109 | 48.08 [47.52, 48.67] | 26.13% | 25.80% |
| State | 80% | 27.407 | 78.06 [77.74, 78.39] | 10.83% | 11.11% |
| State | 90% | 35.889 | 88.69 [88.42, 88.95] | 5.47% | 5.84% |
| State | 95% | 43.703 | 94.23 [94.07, 94.37] | 2.74% | 3.03% |
| Context | 50% | 14.267 | 48.52 [47.93, 49.13] | 25.88% | 25.59% |
| Context | 80% | 27.713 | 78.49 [78.08, 78.81] | 10.59% | 10.92% |
| Context | 90% | 36.290 | 89.06 [88.74, 89.33] | 5.27% | 5.67% |
| Context | 95% | 44.192 | 94.47 [94.33, 94.59] | 2.65% | 2.88% |

</details>

### Annual and conditional diagnostics

| Group | Games | Actual RMSE | 80% fixed | 80% Add | 80% State | 80% Context | Δ WIS RMSE scale | Δ WIS Add | Δ WIS State | Δ WIS Context | Δ LL Context |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2017 | 5520 | 11.170 | 78.68% | 81.30% | 78.19% | 78.86% | +0.00182 | -0.00205 | -0.00195 | -0.00570 | -0.000043 |
| 2018 | 5501 | 11.280 | 78.64% | 81.37% | 78.35% | 79.15% | +0.00142 | -0.00221 | -0.00096 | -0.00594 | +0.000145 |
| 2019 | 5597 | 11.364 | 78.69% | 81.47% | 78.33% | 78.85% | +0.00093 | -0.00377 | -0.00270 | -0.00408 | +0.000054 |
| 2020 | 5328 | 11.340 | 78.64% | 81.55% | 78.28% | 78.42% | +0.00032 | -0.00362 | -0.00368 | -0.00186 | +0.000094 |
| 2021 | 3944 | 11.767 | 76.47% | 79.26% | 76.75% | 76.67% | -0.00012 | -0.01600 | -0.00581 | -0.00879 | +0.000590 |
| 2022 | 5475 | 11.169 | 79.14% | 82.16% | 79.14% | 79.07% | -0.00033 | -0.00171 | -0.00605 | -0.00722 | -0.000061 |
| 2023 | 5715 | 11.406 | 77.62% | 80.66% | 77.83% | 77.85% | -0.00104 | -0.00913 | -0.00534 | -0.00736 | -0.000509 |
| 2024 | 5726 | 11.380 | 77.82% | 80.46% | 77.91% | 78.24% | -0.00135 | -0.00546 | -0.00148 | -0.00385 | -0.000098 |
| 2025 | 5764 | 11.555 | 77.76% | 80.55% | 77.95% | 78.66% | -0.00175 | -0.00897 | -0.00574 | -0.00940 | +0.000838 |
| 2026 | 5752 | 11.689 | 77.28% | 80.09% | 77.59% | 78.63% | -0.00267 | -0.01373 | -0.00987 | -0.01662 | +0.000430 |
| 2017–20 | 21946 | 11.289 | 78.66% | 81.42% | 78.29% | 78.82% | +0.00113 | -0.00291 | -0.00231 | -0.00442 | +0.000062 |
| 2021+ | 32376 | 11.484 | 77.74% | 80.59% | 77.91% | 78.26% | -0.00128 | -0.00885 | -0.00571 | -0.00890 | +0.000180 |
| Omit 2020–21 | 45050 | 11.381 | 78.19% | 81.00% | 78.15% | 78.66% | -0.00040 | -0.00595 | -0.00429 | -0.00756 | +0.000097 |
| Early | 14764 | 12.094 | 75.58% | 80.07% | 77.74% | 77.95% | -0.00090 | -0.02553 | -0.02046 | -0.02420 | +0.000093 |
| Middle | 22492 | 11.248 | 78.80% | 81.19% | 78.37% | 78.84% | -0.00014 | -0.00034 | +0.00046 | -0.00171 | +0.000204 |
| Late | 17066 | 10.990 | 79.40% | 81.31% | 77.94% | 78.50% | -0.00000 | +0.00200 | +0.00329 | +0.00064 | +0.000072 |
| 0–1 prior games | 5189 | 12.564 | 74.45% | 79.67% | 77.66% | 77.49% | -0.00076 | -0.04408 | -0.03880 | -0.04344 | +0.000628 |
| 2+ prior games | 49133 | 11.276 | 78.50% | 81.06% | 78.11% | 78.59% | -0.00026 | -0.00248 | -0.00070 | -0.00325 | +0.000080 |
| Non-neutral | 47819 | 11.391 | 78.17% | 80.93% | 78.06% | 78.53% | -0.00034 | -0.00600 | -0.00434 | -0.00715 | +0.000214 |
| Home favorite | 34943 | 11.431 | 78.20% | 80.99% | 78.19% | 78.75% | -0.00042 | -0.00706 | -0.00579 | -0.00901 | +0.000322 |
| Road favorite | 12850 | 11.284 | 78.07% | 80.73% | 77.69% | 77.88% | -0.00013 | -0.00320 | -0.00039 | -0.00212 | -0.000080 |
| Neutral | 6503 | 11.512 | 77.64% | 80.92% | 78.09% | 78.23% | -0.00005 | -0.00975 | -0.00435 | -0.00662 | -0.000467 |
| Large mismatch | 5353 | 12.536 | 74.35% | 77.79% | 75.42% | 77.12% | -0.00108 | -0.04151 | -0.02091 | -0.04013 | +0.001076 |
| Other margins | 48969 | 11.275 | 78.52% | 81.27% | 78.35% | 78.64% | -0.00022 | -0.00262 | -0.00253 | -0.00348 | +0.000029 |
| Conference | 34398 | 11.081 | 79.25% | 81.39% | 78.30% | 78.76% | -0.00015 | +0.00136 | +0.00141 | -0.00039 | +0.000011 |
| Nonconference | 19924 | 11.945 | 76.14% | 80.13% | 77.66% | 78.02% | -0.00057 | -0.01994 | -0.01426 | -0.01864 | +0.000342 |
| Regular subset | 37256 | 11.591 | 77.52% | 80.75% | 78.12% | 78.49% | -0.00044 | -0.01032 | -0.00783 | -0.01063 | +0.000160 |
| Postseason flag | 533 | 11.570 | 75.80% | 78.05% | 75.23% | 75.80% | -0.00105 | -0.00906 | +0.01173 | +0.00793 | +0.000748 |
| Phase uncertain | 16533 | 10.971 | 79.51% | 81.42% | 78.03% | 78.58% | +0.00003 | +0.00236 | +0.00302 | +0.00040 | +0.000050 |

### Omitting both copies of ambiguous fixtures from the state replay

| Scale | Δ WIS | Δ log loss | Largest absolute probability change (pp) |
| --- | --- | --- | --- |
| Add | +0.000000003 | +0.000000008 | 0.000837 |
| State | +0.000017492 | -0.000000321 | 0.020210 |
| Context | +0.000011028 | -0.000000188 | 0.019247 |

## Reproduction identifiers

Research source, conversion and lockfile SHA-256 `e15c3896eeac452c62d476c5996ab20567e689c3708fe67adc8c355ae41415d6`

| Sport | Archive SHA-256 | All fold parameters SHA-256 |
| --- | --- | --- |
| CFB | dc6debf26bb7bef73ad7ac915a35b4134e233c84754a1070088e0ff7336b2db1 | 0463b850e159fd8155723ff0f2fef9c174527c250e9dab9d6462855af148a0b4 |
| CBB | 9b3e435edb833db512a98d7294ef98969326ae5761281562e7d34688c730c57d | 9554dc1a4d9208df5266d5df7ade3c07f02d4ec394e0c7a6000851f53f81bd7f |

Replay and input reader SHA-256 `5964ade89beca8e8ad2ebe78e094623146cd36bf58192dbb181454acf4932d80`
