# When a football favorite travels

**Keep the current conversion.** Road favorites in football fell further short of their win probabilities than home favorites did, even within the same seasons and confidence bands. A model that learned a separate adjustment for each site from earlier seasons did worse on average than a common adjustment. The basketball forecasts showed little difference by site.

![Matched favorite calibration contrasts and whole-season intervals](2026-12-venue-reliability.png)

## Why the apparent gap is hard to use

- **Road games.** Football road favorites won 67.76% against 71.48% predicted. Home favorites won 75.76% against 76.80% predicted. Matching by year and confidence leaves a difference of −2.37 percentage points (pp) in those gaps. All 90 season-by-band cells contain both groups. The regular subset gives −2.82 pp. Matchups, selection into travel and within-band differences remain uncontrolled.
- **Neutral games.** Of 533 football games on neutral fields, 382 carry the postseason flag. The neutral contrast changes sign when excluding those flags. Uncertainty is wide in both estimates. Only 151 neutral games remain, and a calendar-based flag cannot cleanly identify competition phase. Neither a neutral penalty nor a claim that playing away causes the shortfall follows from these data.
- **A poor forecast correction.** In 2017 the pooled fit assigned road favorites a multiplier above one. By 2025 it had fallen to 0.918. Across the test years, pooling still left a 3.19 pp road shortfall, compared with 2.90 pp under the single multiplier. It improved overall football log loss versus the archived conversion in six seasons, but lost to the common multiplier in five. Dropping any one season still favored the common multiplier on average. The basketball version lost to the archived probabilities every year.

These findings finish the [registered site comparison](https://github.com/arkar16/sportsrank/issues/322) under [#311](https://github.com/arkar16/sportsrank/issues/311). For future evidence, record prior forecasts, actual venue and phase as known at issuance. Avoid fitting further adjustments to these subgroups.

## Design and decision

Use the [baseline study](2026-12-forecast-calibration.md) for clocks, exclusions, source revision, fixed point margins, competition definitions and uncertainty conventions. All games are reconstructions on previously inspected seasons. Fit separately by sport on 2008 onward through the previous complete season, then evaluate from 2017 through 2025 football or 2026 basketball. Outcomes enter only after the season for these fits. Rankings, points, winners and game credits stay fixed.

The favorite gap is the fraction of decided games won by the favorite minus its mean predicted chance. The underdog gap has the opposite sign. Exclude pick’ems only from favorite comparisons. Match on season and five-point probability bands with left endpoints included, from 50% to 100%. Use all decided games in a shared cell. Weight each difference of group means by the smaller count. The weight column sums these counts and does not count distinct matched pairs. Resample whole seasons 50,000 times with seed 311312, recomputing the ratio of summed contributions to summed weights and dropping draws with zero support. Limits on these overlapping diagnostic contrasts are descriptive.

The two controls are the archived t(14) probability and Temperature, a single fitted log odds multiplier. Pooled adds one deviation to a common multiplier for each of home favorite, road favorite and neutral. The objective is summed home log loss plus 25/2 times the sum of squared deviations. The unpenalized common term equals the mean of the three multipliers. Clip the totals to [0.35, 2] for prediction. At 50% the log odds are zero and the choice of group has no effect. The fit sees only probability, site and earlier winners. Phase is diagnostic only.

Negative changes favor Pooled. Require at least 0.0005 nats per game improvement over archived, lower Brier and better log loss in two thirds of seasons. Require negative upper limits against **both** controls using a Bonferroni family of four log loss comparisons across sports. Check 50,000 paired season draws against exact multinomial weights and 4,000 within-season week draws. Omit one season at a time without refitting. Use the baseline jackknife for discrimination and logistic calibration. Few seasons, shared training history and previous inspection limit generalization. There is no adjustment across studies.

## Reproduce offline

Use the [pinned inputs and environment](2026-12-forecast-calibration.md#reproduce-offline). The measured study run on 5070-WSL took 5.89 seconds elapsed and 4.97 user CPU seconds with 356,212 KiB peak memory. One low-priority thread, 180 CPU seconds and 2 GiB per process. This comparison used no cloud slots.

```sh
uv run --locked python -m unittest tests.test_forecast_research tests.test_venue_reliability
uv run --locked python -m scripts.forecast_research.venue_report --check
```

Use `--json` for the aggregate ledger including all coefficients and subgroup scores. The report checks both controls against the prior study. A separate four-coefficient fit by augmented least squares matched all 61,122 pooled probabilities within 5 × 10⁻¹⁶. Joining group summaries on year and confidence band reproduced the ten matched gap differences within 10⁻¹².

<!-- computed -->
## Football

| First − second | Games | On support | Years | Cells | Weight | Raw (pp) | Matched (pp) [95%] |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Road − home | 2,435 / 3,832 | 2,435 / 3,832 | 9 | 90 | 2379 | -2.68 | -2.37 [-4.10, -0.47] |
| Neutral − others | 533 / 6,267 | 533 / 6,015 | 9 | 86 | 533 | -3.38 | -3.28 [-7.80, 0.95] |
| Road − home, regular subset | 2,295 / 3,622 | 2,295 / 3,622 | 9 | 90 | 2228 | -3.12 | -2.82 [-4.44, -0.96] |
| Neutral − others, unflagged | 151 / 6,213 | 151 / 4,931 | 9 | 69 | 151 | +2.10 | 1.61 [-7.27, 9.79] |
| Flagged − unflagged, neutral | 382 / 151 | 295 / 136 | 9 | 58 | 116 | -7.65 | -6.88 [-13.96, 2.79] |

### Out-of-season prediction

| Pooled vs | Δ log loss | Better years | Family 95% | Exact check | Week 95% | Omit one year | Δ Brier [95%] |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Archived | -0.000667 | 6/9 | [-0.001545, +0.000197] | [-0.001550, +0.000201] | [-0.001372, -0.000019] | [-0.000892, -0.000462] | -0.000263 [-0.000449, -0.000073] |
| Temperature | +0.000146 | 4/9 | [-0.000180, +0.000524] | [-0.000183, +0.000525] | [-0.000152, +0.000440] | [+0.000042, +0.000229] | 0.000004 [-0.000070, 0.000090] |

Advance pooled calibration? **No.** All three methods retain 4,885 correct among 6,800 decided, margin MAE 12.7012 and RMSE 16.0248. Flipping 52 week 3 outcomes in 2024 first affected the 2025 fit.

| Method | Log loss | Brier | AUC | Intercept | Slope | ECE (%) |
| --- | --- | --- | --- | --- | --- | --- |
| Archived | 0.532863 | 0.180022 | 0.7984 [0.7827, 0.8142] | 0.0620 [0.0136, 0.1105] | 0.8956 [0.8318, 0.9594] | 2.35 [1.77, 3.55] |
| Temperature | 0.532050 | 0.179755 | 0.7984 [0.7826, 0.8141] | 0.0622 [0.0136, 0.1108] | 0.9474 [0.8795, 1.0154] | 1.69 [1.45, 2.85] |
| Pooled | 0.532196 | 0.179759 | 0.7984 [0.7826, 0.8142] | 0.0693 [0.0231, 0.1154] | 0.9454 [0.8773, 1.0135] | 1.67 [1.45, 2.86] |

### Earlier-season coefficients and annual log loss changes

| Year | Fit N | Test N | Temperature | Common | Home | Road | Neutral | Clips | Δ vs archived | Δ vs temperature |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2017 | 6618 | 776 | 0.9570 | 0.9371 | 0.9431 | 1.0046 | 0.8635 | 0 | +0.000056 | +0.000226 |
| 2018 | 7394 | 772 | 0.9574 | 0.9400 | 0.9448 | 0.9995 | 0.8759 | 0 | -0.000200 | +0.000151 |
| 2019 | 8166 | 774 | 0.9560 | 0.9308 | 0.9502 | 0.9863 | 0.8558 | 0 | +0.001079 | +0.000961 |
| 2020 | 8940 | 534 | 0.9589 | 0.9389 | 0.9596 | 0.9696 | 0.8875 | 0 | -0.001421 | +0.000002 |
| 2021 | 9474 | 770 | 0.9516 | 0.9357 | 0.9475 | 0.9711 | 0.8887 | 0 | -0.001931 | -0.000220 |
| 2022 | 10244 | 776 | 0.9419 | 0.9180 | 0.9417 | 0.9573 | 0.8550 | 0 | -0.002257 | +0.000719 |
| 2023 | 11020 | 792 | 0.9286 | 0.9136 | 0.9301 | 0.9343 | 0.8764 | 0 | -0.000700 | -0.000482 |
| 2024 | 11812 | 798 | 0.9300 | 0.9035 | 0.9338 | 0.9379 | 0.8388 | 0 | -0.001306 | -0.000004 |
| 2025 | 12610 | 808 | 0.9270 | 0.8972 | 0.9393 | 0.9177 | 0.8346 | 0 | +0.000411 | -0.000057 |

<details><summary>Favorite gaps in percentage points and changes from archived scores</summary>

| Group | Games | Decisions | Archived gap | Temperature gap | Pooled gap | Δ log loss | Δ Brier |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2017–20 | 2856 | 2856 | -1.61 | -0.96 | -0.97 | -0.000012 | -0.000099 |
| 2021+ | 3944 | 3944 | -2.89 | -1.92 | -1.89 | -0.001142 | -0.000381 |
| Omit 2020–21 | 5496 | 5496 | -2.03 | -1.16 | -1.15 | -0.000417 | -0.000212 |
| Early | 1192 | 1192 | -2.58 | -1.71 | -1.71 | -0.000770 | -0.000349 |
| Middle | 2329 | 2329 | -2.71 | -1.88 | -1.95 | -0.001242 | -0.000314 |
| Late | 3279 | 3279 | -2.01 | -1.18 | -1.12 | -0.000222 | -0.000195 |
| 0–1 prior games | 1345 | 1345 | -3.01 | -2.17 | -2.17 | -0.001265 | -0.000445 |
| 2+ prior games | 5455 | 5455 | -2.19 | -1.35 | -1.34 | -0.000520 | -0.000218 |
| Non-neutral | 6267 | 6267 | -2.08 | -1.24 | -1.33 | -0.000605 | -0.000191 |
| Home favorite | 3832 | 3832 | -1.04 | -0.19 | -0.16 | -0.000168 | -0.000074 |
| Road favorite | 2435 | 2435 | -3.72 | -2.90 | -3.19 | -0.001292 | -0.000374 |
| Neutral | 533 | 533 | -5.46 | -4.70 | -3.53 | -0.001399 | -0.001108 |
| Large mismatch | 771 | 771 | -0.28 | +0.33 | +0.32 | +0.000930 | +0.000098 |
| Other margins | 6029 | 6029 | -2.62 | -1.75 | -1.74 | -0.000872 | -0.000309 |
| Conference | 4716 | 4716 | -2.21 | -1.37 | -1.44 | -0.000574 | -0.000187 |
| Nonconference | 1619 | 1619 | -2.48 | -1.64 | -1.43 | -0.001113 | -0.000542 |
| Regular subset | 6044 | 6044 | -2.16 | -1.31 | -1.37 | -0.000577 | -0.000190 |
| Postseason flag | 436 | 436 | -7.02 | -6.29 | -5.35 | -0.004183 | -0.002028 |
| Phase uncertain | 320 | 320 | +0.38 | +1.21 | +1.23 | +0.002419 | +0.000764 |
| Independent involved | 465 | 465 | -3.30 | -2.51 | -2.46 | -0.000060 | -0.000055 |

</details>

## Basketball

| First − second | Games | On support | Years | Cells | Weight | Raw (pp) | Matched (pp) [95%] |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Road − home | 12,850 / 34,943 | 12,850 / 34,943 | 10 | 100 | 12835 | +0.08 | 0.06 [-0.81, 0.87] |
| Neutral − others | 6,499 / 47,793 | 6,499 / 47,793 | 10 | 100 | 6499 | +0.16 | 0.25 [-0.77, 1.09] |
| Road − home, regular subset | 8,401 / 25,460 | 8,401 / 25,460 | 10 | 100 | 8390 | +0.52 | 0.51 [-0.86, 1.82] |
| Neutral − others, unflagged | 5,966 / 47,793 | 5,966 / 47,793 | 10 | 100 | 5966 | +0.16 | 0.26 [-0.84, 1.24] |
| Flagged − unflagged, neutral | 533 / 5,966 | 533 / 5,026 | 8 | 80 | 525 | -0.04 | -0.71 [-3.32, 2.51] |

### Out-of-season prediction

| Pooled vs | Δ log loss | Better years | Family 95% | Exact check | Week 95% | Omit one year | Δ Brier [95%] |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Archived | +0.000107 | 0/10 | [+0.000070, +0.000146] | [+0.000069, +0.000146] | [+0.000033, +0.000180] | [+0.000100, +0.000115] | 0.000031 [0.000017, 0.000049] |
| Temperature | +0.000038 | 1/10 | [+0.000007, +0.000071] | [+0.000007, +0.000072] | [+0.000001, +0.000077] | [+0.000030, +0.000045] | 0.000007 [-0.000003, 0.000016] |

Advance pooled calibration? **No.** All three methods retain 39,382 correct among 54,292 decided, margin MAE 8.9747 and RMSE 11.4054. Flipping 294 week 3 outcomes in 2024 first affected the 2025 fit.

| Method | Log loss | Brier | AUC | Intercept | Slope | ECE (%) |
| --- | --- | --- | --- | --- | --- | --- |
| Archived | 0.530488 | 0.179269 | 0.7798 [0.7738, 0.7858] | 0.0037 [-0.0218, 0.0292] | 0.9788 [0.9550, 1.0027] | 0.67 [0.51, 1.09] |
| Temperature | 0.530558 | 0.179293 | 0.7798 [0.7738, 0.7858] | 0.0037 [-0.0218, 0.0292] | 0.9652 [0.9419, 0.9885] | 0.84 [0.69, 1.16] |
| Pooled | 0.530595 | 0.179300 | 0.7798 [0.7738, 0.7858] | -0.0027 [-0.0281, 0.0226] | 0.9673 [0.9439, 0.9908] | 0.83 [0.68, 1.17] |

### Earlier-season coefficients and annual log loss changes

| Year | Fit N | Test N | Temperature | Common | Home | Road | Neutral | Clips | Δ vs archived | Δ vs temperature |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2017 | 47467 | 5520 | 1.0257 | 1.0187 | 1.0331 | 0.9854 | 1.0377 | 0 | +0.000133 | +0.000110 |
| 2018 | 52987 | 5501 | 1.0239 | 1.0219 | 1.0280 | 0.9935 | 1.0441 | 0 | +0.000104 | +0.000020 |
| 2019 | 58488 | 5597 | 1.0211 | 1.0199 | 1.0245 | 0.9939 | 1.0413 | 0 | +0.000165 | +0.000102 |
| 2020 | 64085 | 5328 | 1.0189 | 1.0206 | 1.0198 | 1.0022 | 1.0396 | 0 | +0.000149 | +0.000049 |
| 2021 | 69413 | 3944 | 1.0161 | 1.0143 | 1.0185 | 0.9995 | 1.0250 | 0 | +0.000198 | +0.000010 |
| 2022 | 73357 | 5475 | 1.0125 | 1.0108 | 1.0148 | 0.9972 | 1.0202 | 0 | +0.000031 | +0.000001 |
| 2023 | 78832 | 5715 | 1.0112 | 1.0077 | 1.0143 | 0.9957 | 1.0132 | 0 | +0.000128 | -0.000026 |
| 2024 | 84547 | 5726 | 1.0062 | 1.0017 | 1.0099 | 0.9882 | 1.0070 | 0 | +0.000081 | +0.000017 |
| 2025 | 90273 | 5764 | 1.0026 | 0.9977 | 1.0063 | 0.9870 | 0.9998 | 0 | +0.000045 | +0.000059 |
| 2026 | 96037 | 5752 | 1.0041 | 1.0017 | 1.0062 | 0.9939 | 1.0050 | 0 | +0.000064 | +0.000029 |

<details><summary>Favorite gaps in percentage points and changes from archived scores</summary>

| Group | Games | Decisions | Archived gap | Temperature gap | Pooled gap | Δ log loss | Δ Brier |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2017–20 | 21946 | 21940 | -0.08 | -0.40 | -0.38 | +0.000138 | +0.000036 |
| 2021+ | 32376 | 32352 | -0.63 | -0.75 | -0.74 | +0.000086 | +0.000028 |
| Omit 2020–21 | 45050 | 45023 | -0.34 | -0.53 | -0.51 | +0.000094 | +0.000023 |
| Early | 14764 | 14759 | -0.60 | -0.80 | -0.82 | +0.000152 | +0.000039 |
| Middle | 22492 | 22474 | -0.70 | -0.91 | -0.87 | +0.000182 | +0.000060 |
| Late | 17066 | 17059 | +0.14 | -0.06 | -0.04 | -0.000031 | -0.000013 |
| 0–1 prior games | 5189 | 5188 | -0.68 | -0.88 | -0.91 | +0.000068 | +0.000020 |
| 2+ prior games | 49133 | 49104 | -0.38 | -0.58 | -0.56 | +0.000111 | +0.000032 |
| Non-neutral | 47819 | 47793 | -0.43 | -0.63 | -0.60 | +0.000102 | +0.000029 |
| Home favorite | 34943 | 34943 | -0.45 | -0.66 | -0.71 | +0.000127 | +0.000038 |
| Road favorite | 12850 | 12850 | -0.37 | -0.55 | -0.29 | +0.000034 | +0.000005 |
| Neutral | 6503 | 6499 | -0.27 | -0.45 | -0.56 | +0.000144 | +0.000045 |
| Large mismatch | 5353 | 5353 | -0.04 | -0.18 | -0.20 | +0.000051 | +0.000004 |
| Other margins | 48969 | 48939 | -0.45 | -0.66 | -0.64 | +0.000113 | +0.000034 |
| Conference | 34398 | 34373 | -0.34 | -0.54 | -0.50 | +0.000090 | +0.000025 |
| Nonconference | 19924 | 19919 | -0.52 | -0.72 | -0.75 | +0.000136 | +0.000042 |
| Regular subset | 37256 | 37233 | -0.66 | -0.86 | -0.85 | +0.000170 | +0.000051 |
| Postseason flag | 533 | 533 | -0.30 | -0.49 | -0.59 | +0.000282 | +0.000082 |
| Phase uncertain | 16533 | 16526 | +0.15 | -0.04 | -0.02 | -0.000041 | -0.000016 |

</details>

## Reproduction identifiers

Research source, conversion and lockfile SHA-256 `8e0726a2173cf894bcdbaa9fb6dbbc864c04d7798a0f0a16092535d64202fccd`

| Sport | Archive SHA-256 | All fold parameters SHA-256 |
| --- | --- | --- |
| CFB | dc6debf26bb7bef73ad7ac915a35b4134e233c84754a1070088e0ff7336b2db1 | ca27210131ec39fef2ed5022f27d473c8e4e91c7bbe19fd9c1e94c05ff6cb631 |
| CBB | 9b3e435edb833db512a98d7294ef98969326ae5761281562e7d34688c730c57d | ccf0fbf05e9b9380fc3792e723bd3cf6627ed6d16933805202e3ff56f99f6495 |
