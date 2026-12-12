# Do the error distribution and history window matter?

**Retain the current t(14) for win odds.** All three [registered alternatives](https://github.com/arkar16/sportsrank/issues/320) lowered average football log loss. All three lost ground outside 2020–24 when comparing the years before and after that period separately. Better pooled scores alone would give a misleading impression of stability. None passes the screen for either probability or margin range research advancement.

![Football log loss changes across three periods](2026-12-error-shape.png)

## Findings

- **Football.** With the earlier-season RMSE as its standard deviation, the Gaussian puts 50.47%, 80.10%, 90.07% and 94.91% of games inside the intended 50%, 80%, 90% and 95% ranges. Its weighted interval score (WIS) improves by 0.02057 points vs the public scale but just 0.00150 vs t(14) at the same estimated scale. The latter adjusted interval spans zero. All three alternatives lose on win odds in 2025. Most of the range gain is available by estimating the scale alone. Keep the expanding t(14) as a simple research comparison. No evidence here warrants replacing the distribution.
- **Basketball.** Actual RMSE exceeded the expanding estimate in every evaluation year. Giving each season equal weight, the average absolute miss in predicting that year's RMSE dropped from 0.403 to 0.220 points with the shorter window. With t(14), this helped WIS by 0.00251 points relative to the expanding scale, yet the gain over the public scale was only 0.00282. Win log loss increased slightly across 2025–26. With a Gaussian, shortening the window increased pooled log loss. A recent window is useful for monitoring changes in spread error. It does not establish better odds.
- **Limits.** The separated time periods follow the predeclared three-season window. The 2020–24 group includes both pandemic seasons and any test year whose three preceding seasons include 2020 or 2021. Expanding fits retain older seasons throughout. This split shows concentration in time. It cannot identify a pandemic effect. Only one later football season and two later basketball seasons are available. The evidence is reconstructed and previously examined.

## Experiment ledger

Use [#314's immutable cohorts](2026-12-forecast-calibration.md#cohort-and-interpretation), [#319's scoring rules](2026-12-rating-uncertainty.md#scores-and-decision-rules) and all existing pregame boundaries. The earlier control is t(14) scaled to the root mean squared error of complete seasons from 2008 through the year preceding each test. The public control uses the fixed SDs of 15 football and 11 basketball. Require both controls' WIS, Brier and log loss to match the previous study within 5×10⁻⁹. No new rating replay is needed. Fit once before each evaluation year. No fitting to the current season.

| Forecast | Error shape | Eligible seasons for game-weighted RMSE |
| --- | --- | --- |
| Fixed, control | Variance-matched Student t(14) | None |
| RMSE scale, prior control | Same t(14) | All earlier seasons from 2008 |
| Normal | Gaussian | All earlier seasons from 2008 |
| Recent t | Same t(14) | Immediately preceding three |
| Recent normal | Gaussian | Immediately preceding three |

All distributions are symmetric around the archived expected margin. The three-season windows contain at least 2,078 football games and 14,747 basketball games. Changing all Week 3 margins in 2024 by 60 points tests when those scores first enter the scale.

Deltas subtract the named control. Lower scores are better. WIS measures interval width and the size of misses. LL denotes natural log loss. Use 50,000 paired season draws and 4,000 paired whole-week draws within season with seed 311312. Compare exact weighted season enumeration with simulated tails. Apply 95% Bonferroni bounds across two sports, three alternatives, two controls and two primary outcomes, 24 comparisons. The single-factor contrast intervals are ordinary descriptive season intervals. Omitted years do not trigger refitting. No adjustment across earlier research families. No independent holdout claim.

For either target, both adjusted upper bounds must be negative and at least two thirds of seasons must improve over Fixed. For ranges also require a WIS gain of 0.010 points vs Fixed and no worse absolute coverage error at 80% or 90%. For odds require log loss improvement of at least 0.0005 nats and lower Brier vs Fixed. No threshold or forecast decision changes for subgroup results.

### Reproduce offline

Use the [locked environment and private archives](2026-12-forecast-calibration.md#reproduce-offline). Omit `--check` to regenerate. Use `--json` for annual scales, diagnostics, group sizes and paired changes. First scoring run on WSL took 5.39 seconds of user CPU with 354,056 KiB peak RSS. No new cloud reservation. Separate raw SQL, integer hundredths, numerical integration of both densities and the nine quantile losses reproduced annual scores for all 305,610 game-model pairs within 5×10⁻¹².

```sh
uv run --locked python -m unittest tests.test_error_distribution
uv run --locked python -m scripts.forecast_research.shape_report --check
```

<!-- computed -->
## Football

All methods retain RMSE 16.02476, MAE 12.70116 and 4,885 correct picks from 6,800 decisions. Changing 52 margins in 2024 moved both 2025 estimates and no earlier ones.

| Method | WIS | Brier | Log loss | AUC | Intercept | Slope | ECE (%) | Advance ranges / odds |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Fixed | 6.108900 | 0.180022 | 0.532863 | 0.7984 [0.7827, 0.8142] | 0.0620 [0.0136, 0.1105] | 0.8956 [0.8318, 0.9594] | 2.35 [1.77, 3.55] | Control |
| RMSE scale | 6.089835 | 0.179708 | 0.531912 | 0.7984 [0.7827, 0.8142] | 0.0621 [0.0136, 0.1106] | 0.9616 [0.8941, 1.0291] | 1.56 [1.35, 2.71] | Control |
| Normal | 6.088334 | 0.179620 | 0.531763 | 0.7984 [0.7827, 0.8142] | 0.0618 [0.0133, 0.1102] | 0.9974 [0.9262, 1.0687] | 1.33 [1.04, 2.35] | No / No |
| Recent t | 6.088506 | 0.179704 | 0.531959 | 0.7984 [0.7826, 0.8141] | 0.0620 [0.0137, 0.1103] | 0.9747 [0.9009, 1.0484] | 1.58 [1.28, 2.63] | No / No |
| Recent normal | 6.088372 | 0.179650 | 0.531911 | 0.7984 [0.7826, 0.8141] | 0.0617 [0.0134, 0.1100] | 1.0117 [0.9338, 1.0896] | 1.39 [1.13, 2.42] | No / No |

| Model | Control | Measure | Δ | Better years | Family 95% | Exact check | Week 95% | Omit one year |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Normal | fixed | WIS | -0.020566 | 8/9 | [-0.034366, -0.006982] | [-0.034389, -0.006553] | [-0.029439, -0.011848] | [-0.023896, -0.018394] |
| Normal | fixed | Log loss | -0.001100 | 6/9 | [-0.003349, +0.000494] | [-0.003337, +0.000519] | [-0.002279, +0.000003] | [-0.001379, -0.000573] |
| Normal | prior | WIS | -0.001501 | 6/9 | [-0.005418, +0.002087] | [-0.005412, +0.002130] | [-0.003556, +0.000557] | [-0.002305, -0.000855] |
| Normal | prior | Log loss | -0.000149 | 4/9 | [-0.000952, +0.000417] | [-0.000962, +0.000421] | [-0.000585, +0.000266] | [-0.000256, +0.000052] |
| Recent t | fixed | WIS | -0.020394 | 9/9 | [-0.032731, -0.009116] | [-0.032797, -0.008728] | [-0.028972, -0.012050] | [-0.022933, -0.018343] |
| Recent t | fixed | Log loss | -0.000904 | 6/9 | [-0.002545, +0.000340] | [-0.002561, +0.000355] | [-0.001847, -0.000015] | [-0.001135, -0.000544] |
| Recent t | prior | WIS | -0.001329 | 6/9 | [-0.004023, +0.000876] | [-0.004060, +0.000888] | [-0.003438, +0.000616] | [-0.001789, -0.000695] |
| Recent t | prior | Log loss | +0.000047 | 4/9 | [-0.000191, +0.000309] | [-0.000192, +0.000314] | [-0.000180, +0.000270] | [-0.000012, +0.000092] |
| Recent normal | fixed | WIS | -0.020528 | 8/9 | [-0.035488, -0.006777] | [-0.035629, -0.006377] | [-0.030706, -0.010501] | [-0.023585, -0.018215] |
| Recent normal | fixed | Log loss | -0.000953 | 4/9 | [-0.003431, +0.000869] | [-0.003404, +0.000897] | [-0.002286, +0.000302] | [-0.001307, -0.000385] |
| Recent normal | prior | WIS | -0.001463 | 5/9 | [-0.006397, +0.003054] | [-0.006441, +0.003031] | [-0.005031, +0.001934] | [-0.002351, -0.000710] |
| Recent normal | prior | Log loss | -0.000002 | 4/9 | [-0.001041, +0.000836] | [-0.001038, +0.000845] | [-0.000602, +0.000564] | [-0.000184, +0.000240] |

### Change one factor at a time

| Contrast | Δ WIS [95%] | Δ log loss [95%] | Δ Brier [95%] |
| --- | --- | --- | --- |
| Normal minus RMSE scale | -0.001501 [-0.004023, 0.000872] | -0.000149 [-0.000644, 0.000256] | -0.000088 [-0.000240, 0.000055] |
| Recent normal minus Recent t | -0.000134 [-0.002601, 0.001950] | -0.000049 [-0.000568, 0.000387] | -0.000054 [-0.000214, 0.000095] |
| Recent t minus RMSE scale | -0.001329 [-0.003040, 0.000190] | 0.000047 [-0.000114, 0.000217] | -0.000005 [-0.000041, 0.000035] |
| Recent normal minus Normal | 0.000038 [-0.001314, 0.001748] | 0.000147 [-0.000071, 0.000386] | 0.000029 [-0.000018, 0.000084] |

<details><summary>Central ranges and the two tails</summary>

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
| Normal | 50% | 21.644 | 50.47 [49.11, 51.57] | 24.46% | 25.07% |
| Normal | 80% | 41.123 | 80.10 [79.28, 80.94] | 9.87% | 10.03% |
| Normal | 90% | 52.781 | 90.07 [89.45, 90.67] | 4.82% | 5.10% |
| Normal | 95% | 62.893 | 94.91 [94.48, 95.33] | 2.41% | 2.68% |
| Recent t | 50% | 20.839 | 49.04 [47.85, 50.01] | 25.10% | 25.85% |
| Recent t | 80% | 40.479 | 79.50 [78.73, 80.26] | 10.10% | 10.40% |
| Recent t | 90% | 53.008 | 90.13 [89.70, 90.54] | 4.82% | 5.04% |
| Recent t | 95% | 64.548 | 95.50 [95.14, 95.84] | 2.15% | 2.35% |
| Recent normal | 50% | 21.926 | 50.96 [49.56, 52.08] | 24.24% | 24.81% |
| Recent normal | 80% | 41.659 | 80.56 [79.92, 81.20] | 9.62% | 9.82% |
| Recent normal | 90% | 53.469 | 90.51 [89.99, 91.03] | 4.65% | 4.84% |
| Recent normal | 95% | 63.712 | 95.19 [94.78, 95.57] | 2.31% | 2.50% |

</details>

### Earlier estimates, actual errors and changes from fixed

| Group | Games | Realized RMSE | Earlier RMSE | 3-year RMSE | Normal Δ WIS | Recent t Δ WIS | Recent normal Δ WIS | Normal Δ LL | Recent t Δ LL | Recent normal Δ LL |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2017 | 776 | 16.135 | 15.996 | 16.528 | -0.028258 | -0.030760 | -0.029216 | -0.000030 | +0.000288 | +0.000598 |
| 2018 | 772 | 16.440 | 16.010 | 16.535 | -0.033821 | -0.036409 | -0.036389 | -0.000212 | -0.000112 | +0.000263 |
| 2019 | 774 | 15.860 | 16.052 | 16.554 | -0.014880 | -0.012419 | -0.009221 | +0.001070 | +0.000895 | +0.001803 |
| 2020 | 534 | 16.667 | 16.035 | 16.146 | -0.046049 | -0.039892 | -0.047677 | -0.002780 | -0.002341 | -0.002890 |
| 2021 | 770 | 16.104 | 16.071 | 16.286 | -0.033334 | -0.028582 | -0.034138 | -0.002672 | -0.002598 | -0.002896 |
| 2022 | 776 | 15.881 | 16.074 | 16.161 | -0.006321 | -0.007761 | -0.005056 | -0.005188 | -0.003700 | -0.005359 |
| 2023 | 792 | 15.948 | 16.060 | 16.168 | -0.018785 | -0.015238 | -0.017929 | +0.000232 | -0.000220 | +0.000313 |
| 2024 | 798 | 15.919 | 16.053 | 15.978 | -0.017032 | -0.018078 | -0.016985 | -0.001718 | -0.001194 | -0.001703 |
| 2025 | 808 | 15.472 | 16.044 | 15.917 | +0.004132 | -0.001564 | +0.002142 | +0.000784 | +0.000335 | +0.000619 |
| 2017–20 | 2856 | 16.245 | 16.022 | 16.466 | -0.029463 | -0.029024 | -0.029188 | -0.000295 | -0.000147 | +0.000182 |
| 2021+ | 3944 | 15.863 | 16.060 | 16.100 | -0.014123 | -0.014145 | -0.014258 | -0.001683 | -0.001452 | -0.001775 |
| Omit 2020–21 | 5496 | 15.950 | 16.041 | 16.259 | -0.016301 | -0.017353 | -0.015984 | -0.000717 | -0.000527 | -0.000492 |
| Early | 1192 | 16.457 | 16.045 | 16.260 | -0.040296 | -0.034300 | -0.039232 | -0.001337 | -0.000602 | -0.000987 |
| Middle | 2329 | 15.894 | 16.044 | 16.259 | -0.017680 | -0.019263 | -0.018274 | -0.002413 | -0.002260 | -0.002523 |
| Late | 3279 | 15.958 | 16.044 | 16.247 | -0.015444 | -0.016143 | -0.015330 | -0.000081 | -0.000050 | +0.000175 |
| 0–1 prior games | 1345 | 16.510 | 16.044 | 16.250 | -0.040944 | -0.035973 | -0.040531 | -0.002646 | -0.001857 | -0.002511 |
| 2+ prior games | 5455 | 15.903 | 16.044 | 16.254 | -0.015542 | -0.016553 | -0.015596 | -0.000719 | -0.000669 | -0.000569 |
| Non-neutral | 6267 | 15.996 | 16.044 | 16.254 | -0.020878 | -0.020532 | -0.020607 | -0.001006 | -0.000863 | -0.000847 |
| Home favorite | 3832 | 15.797 | 16.044 | 16.251 | -0.016078 | -0.014975 | -0.014004 | -0.000045 | -0.000078 | +0.000223 |
| Road favorite | 2435 | 16.304 | 16.044 | 16.259 | -0.028433 | -0.029276 | -0.030998 | -0.002517 | -0.002098 | -0.002531 |
| Neutral | 533 | 16.362 | 16.045 | 16.245 | -0.016896 | -0.018777 | -0.019602 | -0.002212 | -0.001387 | -0.002200 |
| Large mismatch | 771 | 15.959 | 16.043 | 16.280 | -0.027491 | -0.020487 | -0.023052 | +0.000490 | +0.000379 | +0.000898 |
| Other margins | 6029 | 16.033 | 16.045 | 16.250 | -0.019680 | -0.020382 | -0.020206 | -0.001303 | -0.001068 | -0.001189 |
| Conference | 4716 | 15.787 | 16.044 | 16.251 | -0.012647 | -0.013086 | -0.011239 | -0.001070 | -0.000955 | -0.000957 |
| Nonconference | 1619 | 16.633 | 16.044 | 16.250 | -0.043157 | -0.041703 | -0.047478 | -0.001448 | -0.001078 | -0.001363 |
| Regular subset | 6044 | 15.976 | 16.044 | 16.259 | -0.020261 | -0.019813 | -0.019751 | -0.001132 | -0.000963 | -0.000988 |
| Postseason flag | 436 | 16.993 | 16.046 | 16.234 | -0.043442 | -0.047216 | -0.053923 | -0.003752 | -0.002557 | -0.004009 |
| Phase uncertain | 320 | 15.583 | 16.042 | 16.181 | +0.004845 | +0.005165 | +0.010299 | +0.003118 | +0.002454 | +0.003867 |
| Independent involved | 465 | 16.264 | 16.046 | 16.293 | -0.022227 | -0.020321 | -0.020907 | -0.000201 | +0.000223 | +0.000520 |
| Before 2020 | 2322 | 16.146 | 16.019 | 16.539 | -0.025648 | -0.026524 | -0.024936 | +0.000276 | +0.000358 | +0.000889 |
| 2020–24 | 3670 | 16.067 | 16.060 | 16.147 | -0.022788 | -0.020661 | -0.022731 | -0.002386 | -0.001975 | -0.002464 |
| After 2024 | 808 | 15.472 | 16.044 | 15.917 | +0.004132 | -0.001564 | +0.002142 | +0.000784 | +0.000335 | +0.000619 |

## Basketball

All methods retain RMSE 11.40538, MAE 8.97471 and 39,382 correct picks from 54,292 decisions. Changing 294 margins in 2024 moved both 2025 estimates and no earlier ones.

| Method | WIS | Brier | Log loss | AUC | Intercept | Slope | ECE (%) | Advance ranges / odds |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Fixed | 4.340180 | 0.179269 | 0.530488 | 0.7798 [0.7738, 0.7858] | 0.0037 [-0.0218, 0.0292] | 0.9788 [0.9550, 1.0027] | 0.67 [0.51, 1.09] | Control |
| RMSE scale | 4.339875 | 0.179263 | 0.530475 | 0.7798 [0.7738, 0.7858] | 0.0037 [-0.0218, 0.0292] | 0.9797 [0.9567, 1.0028] | 0.67 [0.51, 1.08] | Control |
| Normal | 4.338346 | 0.179238 | 0.530437 | 0.7798 [0.7738, 0.7858] | 0.0056 [-0.0201, 0.0313] | 1.0148 [0.9901, 1.0395] | 0.47 [0.41, 0.87] | No / No |
| Recent t | 4.337360 | 0.179239 | 0.530438 | 0.7798 [0.7738, 0.7858] | 0.0036 [-0.0219, 0.0292] | 1.0025 [0.9791, 1.0260] | 0.54 [0.41, 1.00] | No / No |
| Recent normal | 4.337417 | 0.179267 | 0.530559 | 0.7798 [0.7738, 0.7858] | 0.0054 [-0.0203, 0.0311] | 1.0396 [1.0143, 1.0649] | 0.64 [0.50, 1.06] | No / No |

| Model | Control | Measure | Δ | Better years | Family 95% | Exact check | Week 95% | Omit one year |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Normal | fixed | WIS | -0.001834 | 8/10 | [-0.003842, +0.000184] | [-0.003851, +0.000179] | [-0.002651, -0.000997] | [-0.002226, -0.001461] |
| Normal | fixed | Log loss | -0.000052 | 5/10 | [-0.000317, +0.000151] | [-0.000314, +0.000149] | [-0.000218, +0.000118] | [-0.000088, -0.000005] |
| Normal | prior | WIS | -0.001529 | 9/10 | [-0.002754, -0.000372] | [-0.002760, -0.000357] | [-0.002203, -0.000821] | [-0.001785, -0.001302] |
| Normal | prior | Log loss | -0.000038 | 4/10 | [-0.000290, +0.000132] | [-0.000285, +0.000131] | [-0.000199, +0.000124] | [-0.000066, +0.000009] |
| Recent t | fixed | WIS | -0.002821 | 8/10 | [-0.005614, +0.000188] | [-0.005656, +0.000229] | [-0.004126, -0.001502] | [-0.003478, -0.002353] |
| Recent t | fixed | Log loss | -0.000051 | 5/10 | [-0.000219, +0.000117] | [-0.000215, +0.000115] | [-0.000170, +0.000071] | [-0.000087, -0.000017] |
| Recent t | prior | WIS | -0.002515 | 8/10 | [-0.004683, -0.000535] | [-0.004651, -0.000527] | [-0.003613, -0.001407] | [-0.002932, -0.002106] |
| Recent t | prior | Log loss | -0.000037 | 6/10 | [-0.000173, +0.000094] | [-0.000170, +0.000092] | [-0.000135, +0.000066] | [-0.000065, -0.000010] |
| Recent normal | fixed | WIS | -0.002764 | 8/10 | [-0.006351, +0.000855] | [-0.006408, +0.000847] | [-0.004622, -0.000873] | [-0.003471, -0.002165] |
| Recent normal | fixed | Log loss | +0.000070 | 4/10 | [-0.000247, +0.000383] | [-0.000247, +0.000379] | [-0.000182, +0.000326] | [+0.000007, +0.000123] |
| Recent normal | prior | WIS | -0.002458 | 8/10 | [-0.005590, +0.000570] | [-0.005612, +0.000586] | [-0.004119, -0.000708] | [-0.003167, -0.001844] |
| Recent normal | prior | Log loss | +0.000084 | 3/10 | [-0.000213, +0.000364] | [-0.000214, +0.000360] | [-0.000155, +0.000328] | [+0.000029, +0.000137] |

### Change one factor at a time

| Contrast | Δ WIS [95%] | Δ log loss [95%] | Δ Brier [95%] |
| --- | --- | --- | --- |
| Normal minus RMSE scale | -0.001529 [-0.002296, -0.000782] | -0.000038 [-0.000185, 0.000081] | -0.000026 [-0.000076, 0.000016] |
| Recent normal minus Recent t | 0.000057 [-0.000761, 0.001044] | 0.000121 [-0.000012, 0.000238] | 0.000028 [-0.000018, 0.000069] |
| Recent t minus RMSE scale | -0.002515 [-0.003833, -0.001253] | -0.000037 [-0.000124, 0.000046] | -0.000024 [-0.000051, 0.000000] |
| Recent normal minus Normal | -0.000929 [-0.002114, 0.000249] | 0.000122 [0.000033, 0.000219] | 0.000030 [0.000004, 0.000057] |

<details><summary>Central ranges and the two tails</summary>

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
| Normal | 50% | 14.853 | 50.27 [49.69, 50.86] | 24.99% | 24.74% |
| Normal | 80% | 28.222 | 79.44 [79.05, 79.78] | 10.09% | 10.46% |
| Normal | 90% | 36.223 | 88.97 [88.70, 89.20] | 5.26% | 5.77% |
| Normal | 95% | 43.162 | 93.90 [93.74, 94.05] | 2.87% | 3.23% |
| Recent t | 50% | 14.434 | 48.99 [48.48, 49.60] | 25.65% | 25.35% |
| Recent t | 80% | 28.038 | 79.15 [78.60, 79.70] | 10.24% | 10.61% |
| Recent t | 90% | 36.716 | 89.40 [89.01, 89.76] | 5.04% | 5.56% |
| Recent t | 95% | 44.710 | 94.63 [94.37, 94.87] | 2.52% | 2.85% |
| Recent normal | 50% | 15.187 | 51.19 [50.70, 51.80] | 24.53% | 24.28% |
| Recent normal | 80% | 28.855 | 80.41 [79.87, 80.95] | 9.59% | 10.00% |
| Recent normal | 90% | 37.035 | 89.66 [89.27, 90.03] | 4.91% | 5.43% |
| Recent normal | 95% | 44.130 | 94.37 [94.09, 94.62] | 2.63% | 2.99% |

</details>

### Earlier estimates, actual errors and changes from fixed

| Group | Games | Realized RMSE | Earlier RMSE | 3-year RMSE | Normal Δ WIS | Recent t Δ WIS | Recent normal Δ WIS | Normal Δ LL | Recent t Δ LL | Recent normal Δ LL |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2017 | 5520 | 11.170 | 10.870 | 10.803 | +0.001628 | +0.002991 | +0.002380 | +0.000064 | +0.000004 | +0.000028 |
| 2018 | 5501 | 11.280 | 10.902 | 10.978 | -0.000232 | +0.000284 | -0.000814 | +0.000122 | +0.000003 | +0.000154 |
| 2019 | 5597 | 11.364 | 10.938 | 11.158 | -0.000545 | -0.001640 | -0.001815 | -0.000099 | +0.000011 | +0.000057 |
| 2020 | 5328 | 11.340 | 10.976 | 11.272 | -0.000574 | -0.002135 | -0.001008 | +0.000197 | -0.000021 | +0.000344 |
| 2021 | 3944 | 11.767 | 11.004 | 11.328 | -0.004543 | -0.007853 | -0.010419 | -0.000645 | -0.000203 | -0.000599 |
| 2022 | 5475 | 11.169 | 11.046 | 11.464 | +0.000430 | -0.000220 | +0.003542 | +0.000061 | +0.000131 | +0.000475 |
| 2023 | 5715 | 11.406 | 11.055 | 11.393 | -0.003764 | -0.004926 | -0.005538 | -0.000179 | -0.000337 | -0.000253 |
| 2024 | 5726 | 11.380 | 11.079 | 11.417 | -0.003272 | -0.004344 | -0.004325 | -0.000040 | -0.000235 | -0.000012 |
| 2025 | 5764 | 11.555 | 11.098 | 11.321 | -0.002910 | -0.004611 | -0.004281 | +0.000258 | +0.000255 | +0.000602 |
| 2026 | 5752 | 11.689 | 11.126 | 11.448 | -0.004984 | -0.006771 | -0.007037 | -0.000410 | -0.000150 | -0.000266 |
| 2017–20 | 21946 | 11.289 | 10.921 | 11.051 | +0.000073 | -0.000113 | -0.000313 | +0.000069 | -0.000000 | +0.000144 |
| 2021+ | 32376 | 11.484 | 11.072 | 11.398 | -0.003127 | -0.004656 | -0.004425 | -0.000134 | -0.000085 | +0.000020 |
| Omit 2020–21 | 45050 | 11.381 | 11.016 | 11.250 | -0.001746 | -0.002461 | -0.002301 | -0.000029 | -0.000041 | +0.000096 |
| Early | 14764 | 12.094 | 11.011 | 11.260 | -0.006302 | -0.009741 | -0.013685 | -0.000273 | -0.000138 | -0.000247 |
| Middle | 22492 | 11.248 | 11.008 | 11.253 | -0.000717 | -0.000993 | -0.000009 | -0.000211 | -0.000126 | -0.000152 |
| Late | 17066 | 10.990 | 11.014 | 11.263 | +0.000557 | +0.000758 | +0.003054 | +0.000350 | +0.000124 | +0.000638 |
| 0–1 prior games | 5189 | 12.564 | 11.006 | 11.251 | -0.008621 | -0.012956 | -0.019660 | -0.000161 | -0.000111 | -0.000125 |
| 2+ prior games | 49133 | 11.276 | 11.011 | 11.259 | -0.001118 | -0.001750 | -0.000979 | -0.000040 | -0.000044 | +0.000091 |
| Non-neutral | 47819 | 11.391 | 11.010 | 11.257 | -0.001751 | -0.002644 | -0.002490 | -0.000050 | -0.000035 | +0.000087 |
| Home favorite | 34943 | 11.431 | 11.010 | 11.256 | -0.001783 | -0.002862 | -0.002736 | -0.000114 | -0.000052 | +0.000018 |
| Road favorite | 12850 | 11.284 | 11.011 | 11.260 | -0.001708 | -0.002081 | -0.001876 | +0.000122 | +0.000012 | +0.000275 |
| Neutral | 6503 | 11.512 | 11.014 | 11.264 | -0.002447 | -0.004122 | -0.004776 | -0.000060 | -0.000167 | -0.000053 |
| Large mismatch | 5353 | 12.536 | 11.011 | 11.254 | -0.009849 | -0.012215 | -0.019539 | -0.000011 | +0.000087 | +0.000041 |
| Other margins | 48969 | 11.275 | 11.011 | 11.258 | -0.000958 | -0.001794 | -0.000930 | -0.000056 | -0.000066 | +0.000073 |
| Conference | 34398 | 11.081 | 11.012 | 11.262 | +0.000075 | -0.000025 | +0.001866 | +0.000003 | -0.000041 | +0.000153 |
| Nonconference | 19924 | 11.945 | 11.009 | 11.251 | -0.005132 | -0.007646 | -0.010756 | -0.000146 | -0.000068 | -0.000073 |
| Regular subset | 37256 | 11.591 | 11.009 | 11.256 | -0.002930 | -0.004460 | -0.005429 | -0.000236 | -0.000131 | -0.000190 |
| Postseason flag | 533 | 11.570 | 11.015 | 11.250 | -0.005918 | -0.008982 | -0.012328 | +0.000494 | -0.000201 | +0.000369 |
| Phase uncertain | 16533 | 10.971 | 11.014 | 11.263 | +0.000766 | +0.001072 | +0.003549 | +0.000345 | +0.000135 | +0.000647 |
| Before 2020 | 16618 | 11.272 | 10.903 | 10.980 | +0.000280 | +0.000535 | -0.000090 | +0.000028 | +0.000006 | +0.000079 |
| 2020–24 | 26188 | 11.393 | 11.035 | 11.379 | -0.002248 | -0.003688 | -0.003188 | -0.000092 | -0.000132 | +0.000021 |
| After 2024 | 11516 | 11.622 | 11.112 | 11.384 | -0.003946 | -0.005690 | -0.005657 | -0.000076 | +0.000053 | +0.000169 |

## Reproduction identifiers

Research source, conversion and lockfile SHA-256 `bcf714b892e82a2f565716939f7ce04c94879231b30e5be5cfebbd34c821fcd7`

| Sport | Archive SHA-256 | All fold parameters SHA-256 |
| --- | --- | --- |
| CFB | dc6debf26bb7bef73ad7ac915a35b4134e233c84754a1070088e0ff7336b2db1 | c78216356c2c5cf2820cc56a03c91d79cb53d737386605c9d5bd7f9745d019ac |
| CBB | 9b3e435edb833db512a98d7294ef98969326ae5761281562e7d34688c730c57d | eae62f47faa0c1d4f8a6a7a21d245142b93f9ce8d3d556238f0a9ff7a9b1b258 |
