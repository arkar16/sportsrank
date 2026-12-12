# How much confidence should a CORS spread carry?

**Keep the current win probabilities for now.** On reconstructed forecasts, football favorites won less often than their estimates suggested. Basketball probabilities tracked results much more closely. None of the twelve alternatives passed the registered screen for an independent evaluation. All rankings, margins, picks and game credits stay fixed.

![Paired changes in log loss with simultaneous season intervals](2026-12-forecast-calibration.png)

## What a reader would notice

- **Football.** A road favorite given 71.5% on average won 67.8% of its games. Neutral favorites won 62.3% against 67.7% expected. This matters most away from the extreme spreads. Favorites by at least 22.5 points won 96.4% against 96.6% expected. Neutral sites and the postseason flag overlap. These comparisons alone cannot identify a venue effect.
- **Basketball.** The overall slope is close to one. When either team had at most one eligible D-I result, home margins exceeded the forecast by 1.23 points on average. Errors also grew early in the season. A single change in confidence could conceal opposing biases across schedules.
- **Next evidence.** Separate how teams are paired and where they play from how much we know about them. Preserve the owner’s [basketball](../adr/0031-weight-basketball-outcomes-by-pregame-spread.md) and [football](../adr/0032-limit-football-credit-for-fcs-blowouts.md) game-credit decisions.

## What the alternatives teach us

The [registered experiment](https://github.com/arkar16/sportsrank/issues/312) starts with [CORS v1.1.0](2026-11-cors-v12-benchmarks.md) and a variance-matched Student t with 14 degrees of freedom and SD 15 in football or 11 in basketball. A spread measures expected points. Its conversion to a probability also depends on how errors are distributed.

| Hypothesis and conversion | Fit in each sport using earlier seasons | Judgment |
| --- | --- | --- |
| H1 · RMSE scale | Keep t(14), replace the SD with prior root mean squared margin error | The simplest useful football comparison. The unadjusted interval favors it, but the simultaneous interval crosses zero. Little basketball gain. |
| H1 · Temperature | Multiply the baseline log odds by a positive fitted coefficient | Similar football pattern. Basketball lost ground in nine seasons. Keep as a control. |
| H2 · Logistic | Fit a positive slope to margin divided by fixed SD, without an intercept | Weak football consistency and higher basketball loss. Reject. |
| H2 · Empirical | Use residuals and their reflections in integer hundredths. Count half of ties and add a half success and half failure | Lowest pooled loss in both sports. The football improvement shrinks without 2020–21 and reverses in 2025. Basketball misses materiality. Retain as a diagnostic. |
| H2 · Isotonic | Bin favorite probabilities every five percentage points, add 100 trials at each bin center, then pool decreasing neighbors with their trial weights. Floor at 50% | Coarse probabilities lost discrimination. Worse pooled log loss in both sports. Reject. |
| H3 · Adaptive | Scale log odds by a linear function of early experience and absolute margin. Shrink toward the original conversion | No reliable gain over temperature. Do not add complexity on this evidence. |

The adaptive features are 1, `4/(4+n) − 0.5` and `min(abs(margin)/SD, 3) − 1`, where n is the smaller prior game count. Minimize total natural log loss plus 25/2 times squared distance from (1, 0, 0). Clip the fitted multiplier to [0.35, 2] when scoring. Temperature and logistic also minimize total log loss. Guard logs at 10⁻¹². Pick’ems always have 50% probability. Extra 50% counts show nonzero spreads flattened by a conversion. Straight-up decisions always use the original line.

## Cohort and interpretation

The live release checked on December 12 was `c439bfe9caf46da57717d6e42f1223e4ef3bcc1a`. The historical input is the exact November pair at `82807a3fffe6703dc0fc965c8aca9a1f5fde3adf`. The initial research code was locked at `ca17f38944`. Separately, the December [research job](https://github.com/arkar16/sportsrank/pull/306) reproduced the 2025 football and 2026 basketball Brier scores, home wins, game counts and expected wins in all ten bands per sport on the live archive generations. Agreement of aggregates does not prove identical rows.

These are **reconstructions** at the archived hundredth of a point. They do not establish what was issued before play, historical source revision times or forecast accuracy for active seasons. Provisional display lines and future participants never enter. [ADR-0019](../adr/0019-evaluate-predictions-against-market-lines.md) and [ADR-0020](../adr/0020-preserve-pregame-boundaries-for-matchup-estimates.md) distinguish this from grading retained editions. [#100](https://github.com/arkar16/sportsrank/issues/100), [#102](https://github.com/arkar16/sportsrank/issues/102) and later work already exposed the historical years. Reserve genuinely later, frozen predictions for independent evidence.

- Start each fit with completed seasons 2008–16 and expand one full season at a time. Score each final once from the home perspective, through 2025 football and 2026 basketball (ending years). Scored games are FBS pairs or Division I pairs. There were no tied finals in the admitted cohorts.
- Football uses the prior weekly checkpoint or preseason. For all 1,606 football games in 2024–25 only the archived week is recoverable. Basketball uses the Monday 06:00 Eastern checkpoint strictly before tipoff. Results enter counts at the first checkpoint strictly after the latest possible start plus six hours. Delayed results wait two checkpoints.
- Exclude both rows of 42 duplicate basketball fixtures from 2012–13, including one score disagreement. The archived ratings may already reflect these inputs. Two unlined lower-tier games mapped to a D-I namesake were resolved by the provider roster. No validation collision occurred.
- Early/middle/late use football weeks 0–3, 4–8, 9+ and basketball weeks 0–4, 5–12, 13+. A large mismatch starts at 1.5 fixed SD. Football conference is inferred from pregame affiliation with independents separate. Basketball uses the archived flag. Both validation panels have full coverage of those indicators.
- Phase is descriptive. Football's [postseason flag](../../cfb/reference_archive.py) can follow a calendar rule. Basketball flags identify a subset of NCAA games, with none in 2020 or 2021. Use unflagged weeks through 13 in football and 12 in basketball for the regular subset. Keep later unflagged games uncertain. Never infer tournament status from later outcomes.

## How to read the numbers

Lower Brier and log loss are better. Deltas subtract the archived score. AUC gives half credit for ties. The joint logistic calibration fit targets an intercept of zero and a slope of one. A slope below one suggests overconfidence. ECE is the game-weighted absolute gap in ten home probability bands, with each boundary included in the higher band. It depends on binning and has finite-sample bias. Gaps are observed minus predicted in percentage points (pp). The underdog gap is the negative favorite gap on the same decided games. Home error is actual minus predicted points for the listed home team, including designated sides on neutral courts. Groups can overlap.

Use paired whole seasons (50,000 draws) and whole weeks within season (4,000 draws), seed 311312, preserving game weights. Bootstrap percentiles condition on fitted forecasts. For subgroup means omit draws with no eligible games. For AUC, intercept and slope use a delete-one-season jackknife with a two-sided 95% t interval. The omit-one range excludes a different evaluation season each time without refitting. Nine or ten seasons provide limited evidence on future regimes. Folds share training history and may be serially dependent.

Only log loss has a family screen. Require an improvement of at least 0.0005 nats per game, lower Brier, improvement in at least two thirds of seasons, and a negative upper endpoint after Bonferroni adjustment across six alternatives and two sports. Check simulation error by summing the exact multinomial probabilities of all season mixtures. Coverage in future seasons remains uncertain. Other intervals are descriptive 95% limits. A pass would only freeze a specification for new data.

## Reproduce offline

Use authorized copies of the two hash-matched archives in a private directory. If the historical objects are available locally, the following commands populate the default ignored directory once. The script opens them read-only, checks the reference scorecard, and independently integrates the t density at 48 Gauss–Legendre nodes for every validation game.

```sh
unset CFBD_API CFBD_API_KEY CFBD_PRED_API CBBD_API CBBD_API_KEY
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
umask 077
mkdir -p .sportsrank/study/phase2
for sport in cfb cbb; do
  file=".sportsrank/study/phase2/$sport-archive.sqlite3"
  if [ ! -e "$file" ]; then
    git show "82807a3fffe6703dc0fc965c8aca9a1f5fde3adf:data/$sport-archive.sqlite3" > "$file" && chmod 400 "$file"
  fi
done
uv sync --locked
uv run --locked python -m unittest tests.test_forecast_research
uv run --locked python -m scripts.forecast_research.scorecard --check
```

Use `--data DIR` for another local directory. Omit `--check` to regenerate the computed section, or use `--json` to inspect all fold parameters and aggregate diagnostics. Fit digests use sorted JSON with coefficients rounded to nine decimals and a digest of the empirical residuals. Optionally pass `--cloud-result FILE` for each existing private result JSON obtained via the research CLI. No cloud call is made by this study.

<!-- computed -->
## Baseline and 95% intervals

| Measure | Football | Basketball |
| --- | --- | --- |
| Brier | 0.180022 [0.174396, 0.186081] | 0.179269 [0.177135, 0.181720] |
| Log loss | 0.532863 [0.518583, 0.548220] | 0.530488 [0.525152, 0.536701] |
| MAE (pts) | 12.7012 [12.5071, 12.9055] | 8.9747 [8.8789, 9.0749] |
| RMSE (pts) | 16.0248 [15.8326, 16.2279] | 11.4054 [11.2997, 11.5223] |
| Straight up | 0.7184 [0.7054, 0.7302] | 0.7254 [0.7204, 0.7303] |
| Correct / decided | 4885/6800 | 39382/54292 |

| Sport | Rows | Unfinished | Other tier | Conflicts | Initial fit | Validation | Delayed (all / validation) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| CFB | 15294 | 1 | 1875 | 0 | 6618 | 6800 | 0/0 |
| CBB | 112045 | 883 | 9289 | 84 | 47467 | 54322 | 7/2 |

## Football

| Alternative | Δ log loss | Δ Brier | Better years | Family 95% | Exact bootstrap check | Freeze? |
| --- | --- | --- | --- | --- | --- | --- |
| RMSE scale | -0.000951 | -0.000314 | 7/9 | [-0.002303, +0.000081] | [-0.002309, +0.000087] | No |
| Temperature | -0.000814 | -0.000267 | 7/9 | [-0.001890, +0.000032] | [-0.001905, +0.000032] | No |
| Logistic | -0.000568 | -0.000169 | 5/9 | [-0.001608, +0.000316] | [-0.001614, +0.000312] | No |
| Empirical | -0.001105 | -0.000386 | 7/9 | [-0.002888, +0.000202] | [-0.002906, +0.000214] | No |
| Isotonic | +0.000276 | -0.000038 | 5/9 | [-0.001456, +0.002655] | [-0.001458, +0.002648] | No |
| Adaptive | -0.000920 | -0.000365 | 6/9 | [-0.002213, +0.000070] | [-0.002219, +0.000069] | No |

The exact check weights 24,310 distinct season combinations. Adaptive minus temperature gives -0.000106 nats per game, season 95% [-0.000416, +0.000245], week 95% [-0.000512, +0.000318].

### Paired uncertainty

| Alternative | Log loss by season | By week | Omit one season | Brier by season | By week |
| --- | --- | --- | --- | --- | --- |
| RMSE scale | [-0.001866, -0.000166] | [-0.001730, -0.000224] | [-0.001138, -0.000625] | [-0.000547, -0.000105] | [-0.000522, -0.000115] |
| Temperature | [-0.001548, -0.000182] | [-0.001452, -0.000202] | [-0.000986, -0.000535] | [-0.000464, -0.000089] | [-0.000445, -0.000094] |
| Logistic | [-0.001285, +0.000074] | [-0.001260, +0.000105] | [-0.000757, -0.000327] | [-0.000327, -0.000037] | [-0.000303, -0.000042] |
| Empirical | [-0.002324, -0.000096] | [-0.002116, -0.000161] | [-0.001340, -0.000645] | [-0.000706, -0.000099] | [-0.000674, -0.000107] |
| Isotonic | [-0.001044, +0.001843] | [-0.001202, +0.001711] | [-0.000370, +0.000576] | [-0.000370, +0.000331] | [-0.000467, +0.000369] |
| Adaptive | [-0.001777, -0.000172] | [-0.001672, -0.000181] | [-0.001101, -0.000575] | [-0.000649, -0.000086] | [-0.000633, -0.000107] |

### Probability diagnostics

| Conversion | Log loss | Brier | AUC | Intercept | Slope | ECE (%) | Extra 50% |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Archived | 0.532863 | 0.180022 | 0.7984 [0.7827, 0.8142] | 0.0620 [0.0136, 0.1105] | 0.8956 [0.8318, 0.9594] | 2.35 [1.77, 3.55] | 0 |
| RMSE scale | 0.531912 | 0.179708 | 0.7984 [0.7827, 0.8142] | 0.0621 [0.0136, 0.1106] | 0.9616 [0.8941, 1.0291] | 1.56 [1.35, 2.71] | 0 |
| Temperature | 0.532050 | 0.179755 | 0.7984 [0.7826, 0.8141] | 0.0622 [0.0136, 0.1108] | 0.9474 [0.8795, 1.0154] | 1.69 [1.45, 2.85] | 0 |
| Logistic | 0.532296 | 0.179853 | 0.7984 [0.7826, 0.8141] | 0.0629 [0.0144, 0.1115] | 0.9471 [0.8806, 1.0136] | 1.91 [1.59, 3.11] | 0 |
| Empirical | 0.531758 | 0.179636 | 0.7984 [0.7827, 0.8142] | 0.0618 [0.0133, 0.1104] | 0.9823 [0.9134, 1.0512] | 1.42 [1.16, 2.47] | 0 |
| Isotonic | 0.533140 | 0.179985 | 0.7964 [0.7808, 0.8120] | 0.0624 [0.0151, 0.1097] | 0.9407 [0.8752, 1.0061] | 1.83 [1.35, 2.85] | 93 |
| Adaptive | 0.531943 | 0.179657 | 0.7983 [0.7826, 0.8141] | 0.0618 [0.0129, 0.1107] | 0.9470 [0.8768, 1.0172] | 1.27 [1.10, 2.51] | 0 |

Brier = uncertainty − resolution + reliability + within-band correction. The last term retains the variation lost when replacing forecasts with band means.

| Uncertainty | Resolution | Reliability | Within |
| --- | --- | --- | --- |
| 0.2433865 | 0.0632440 | 0.0008172 | -0.0009376 |

### Home win calibration

| Band | Games | Home wins | Expected | Observed | Gap (pp) |
| --- | --- | --- | --- | --- | --- |
| 0–10% | 309 | 26 | 5.94% | 8.41% | 2.47 [-0.03, 5.22] |
| 10–20% | 448 | 81 | 15.46% | 18.08% | 2.62 [0.22, 5.77] |
| 20–30% | 587 | 168 | 25.24% | 28.62% | 3.38 [0.75, 5.94] |
| 30–40% | 667 | 264 | 34.87% | 39.58% | 4.71 [0.98, 7.97] |
| 40–50% | 685 | 343 | 45.03% | 50.07% | 5.04 [0.93, 8.46] |
| 50–60% | 756 | 407 | 55.17% | 53.84% | -1.34 [-4.36, 1.59] |
| 60–70% | 748 | 463 | 64.86% | 61.90% | -2.97 [-6.20, 0.41] |
| 70–80% | 818 | 611 | 74.99% | 74.69% | -0.30 [-3.33, 2.20] |
| 80–90% | 853 | 709 | 85.18% | 83.12% | -2.06 [-5.16, 1.13] |
| 90–100% | 929 | 881 | 95.08% | 94.83% | -0.25 [-1.89, 1.11] |

### Archived forecasts by group

| Group | Games | Fav. forecast | Fav. wins | Fav. gap (pp) | Home error (pts) | RMSE | Brier | Log loss |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2017–20 | 2856 | 74.93% | 73.32% | -1.61 [-2.10, -0.80] | -0.20 [-1.37, 0.67] | 16.245 | 0.17339 | 0.51628 |
| 2021+ | 3944 | 73.65% | 70.77% | -2.89 [-4.92, -1.16] | 0.36 [-0.16, 0.84] | 15.863 | 0.18482 | 0.54487 |
| Omit 2020–21 | 5496 | 74.17% | 72.14% | -2.03 [-3.31, -1.08] | 0.40 [0.03, 0.76] | 15.950 | 0.17865 | 0.52887 |
| Early | 1192 | 77.91% | 75.34% | -2.58 [-4.44, -0.94] | 0.83 [-0.22, 1.67] | 16.457 | 0.16022 | 0.47933 |
| Middle | 2329 | 74.03% | 71.32% | -2.71 [-4.49, -1.09] | -0.19 [-0.71, 0.35] | 15.894 | 0.18603 | 0.55172 |
| Late | 3279 | 72.94% | 70.94% | -2.01 [-3.16, -0.83] | 0.08 [-0.58, 0.70] | 15.958 | 0.18295 | 0.53893 |
| 0–1 prior games | 1345 | 77.51% | 74.50% | -3.01 [-4.68, -1.37] | 0.58 [-0.60, 1.61] | 16.510 | 0.16790 | 0.50172 |
| 2+ prior games | 5455 | 73.37% | 71.18% | -2.19 [-3.39, -1.12] | 0.01 [-0.47, 0.45] | 15.903 | 0.18301 | 0.54054 |
| Non-neutral | 6267 | 74.74% | 72.65% | -2.08 [-3.34, -1.01] | 0.08 [-0.46, 0.51] | 15.996 | 0.17686 | 0.52565 |
| Home favorite | 3832 | 76.80% | 75.76% | -1.04 [-2.31, 0.12] | -0.31 [-1.00, 0.32] | 15.797 | 0.16195 | 0.48792 |
| Road favorite | 2435 | 71.48% | 67.76% | -3.72 [-5.35, -2.16] | 0.70 [-0.04, 1.40] | 16.304 | 0.20033 | 0.58502 |
| Neutral | 533 | 67.75% | 62.29% | -5.46 [-9.68, -1.67] | 0.61 [-0.68, 1.96] | 16.362 | 0.21717 | 0.61768 |
| Large mismatch | 771 | 96.64% | 96.37% | -0.28 [-1.72, 0.88] | 0.51 [-0.83, 1.79] | 15.959 | 0.03483 | 0.15341 |
| Other margins | 6029 | 71.32% | 68.70% | -2.62 [-3.90, -1.48] | 0.07 [-0.37, 0.44] | 16.033 | 0.19859 | 0.58139 |
| Conference | 4716 | 73.14% | 70.93% | -2.21 [-3.52, -0.91] | -0.11 [-0.62, 0.32] | 15.787 | 0.18622 | 0.54966 |
| Nonconference | 1619 | 76.11% | 73.63% | -2.48 [-3.97, -1.24] | 0.79 [-0.13, 1.55] | 16.633 | 0.16946 | 0.50346 |
| Regular subset | 6044 | 74.86% | 72.70% | -2.16 [-3.45, -0.99] | 0.20 [-0.30, 0.66] | 15.976 | 0.17678 | 0.52543 |
| Postseason flag | 436 | 65.96% | 58.94% | -7.02 [-11.51, -2.86] | 0.42 [-1.14, 2.05] | 16.993 | 0.23194 | 0.65216 |
| Phase uncertain | 320 | 72.74% | 73.12% | 0.38 [-3.20, 4.64] | -1.69 [-3.10, 0.65] | 15.583 | 0.17057 | 0.51073 |
| Independent involved | 465 | 78.14% | 74.84% | -3.30 [-7.03, 0.37] | 0.14 [-0.76, 1.14] | 16.264 | 0.15398 | 0.46484 |

### Archived forecasts by season

| Season | N | MAE | RMSE | Picks | Brier | Log loss | AUC | Intercept | Slope | ECE |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2017 | 776 | 12.726 | 16.135 | 565/776 | 0.173296 | 0.513991 | 0.8163 | -0.0505 | 0.9693 | 3.61% |
| 2018 | 772 | 12.922 | 16.440 | 566/772 | 0.170663 | 0.508323 | 0.8177 | 0.0627 | 0.9344 | 2.79% |
| 2019 | 774 | 12.505 | 15.860 | 577/774 | 0.167072 | 0.500631 | 0.8258 | 0.1658 | 0.9734 | 3.42% |
| 2020 | 534 | 13.308 | 16.667 | 386/534 | 0.186652 | 0.553805 | 0.7850 | -0.0598 | 0.8461 | 5.18% |
| 2021 | 770 | 13.115 | 16.104 | 534/770 | 0.185191 | 0.546810 | 0.7869 | 0.0683 | 0.8206 | 6.12% |
| 2022 | 776 | 12.505 | 15.881 | 530/776 | 0.196659 | 0.574313 | 0.7625 | 0.0796 | 0.7538 | 5.47% |
| 2023 | 792 | 12.655 | 15.948 | 579/792 | 0.177256 | 0.529824 | 0.8040 | 0.0784 | 0.9390 | 3.61% |
| 2024 | 798 | 12.633 | 15.919 | 567/798 | 0.187432 | 0.548812 | 0.7833 | 0.0741 | 0.8696 | 4.58% |
| 2025 | 808 | 12.161 | 15.472 | 581/808 | 0.177937 | 0.525599 | 0.8008 | 0.1007 | 0.9776 | 3.37% |

### Changes in log loss by season and era

| Period | RMSE scale | Temperature | Logistic | Empirical | Isotonic | Adaptive |
| --- | --- | --- | --- | --- | --- | --- |
| 2017 | -0.000048 | -0.000170 | +0.000393 | -0.000150 | +0.005292 | -0.000823 |
| 2018 | -0.000326 | -0.000351 | +0.000038 | -0.000297 | -0.000595 | -0.000610 |
| 2019 | +0.000385 | +0.000117 | +0.000180 | +0.000722 | +0.000628 | +0.000345 |
| 2020 | -0.002181 | -0.001424 | -0.001568 | -0.002544 | -0.000601 | -0.000578 |
| 2021 | -0.002297 | -0.001711 | -0.001703 | -0.002565 | -0.001817 | -0.001548 |
| 2022 | -0.003482 | -0.002976 | -0.002436 | -0.004675 | -0.002047 | -0.003595 |
| 2023 | -0.000252 | -0.000218 | -0.000419 | -0.000109 | +0.001159 | +0.000452 |
| 2024 | -0.001246 | -0.001302 | -0.000797 | -0.001428 | -0.001522 | -0.001888 |
| 2025 | +0.000435 | +0.000469 | +0.000832 | +0.000567 | +0.001672 | +0.000031 |
| 2017–20 | -0.000405 | -0.000375 | -0.000127 | -0.000401 | +0.001335 | -0.000403 |
| 2021+ | -0.001347 | -0.001131 | -0.000887 | -0.001615 | -0.000490 | -0.001294 |
| Omit 2020–21 | -0.000643 | -0.000629 | -0.000311 | -0.000761 | +0.000655 | -0.000865 |

## Basketball

| Alternative | Δ log loss | Δ Brier | Better years | Family 95% | Exact bootstrap check | Freeze? |
| --- | --- | --- | --- | --- | --- | --- |
| RMSE scale | -0.000013 | -0.000006 | 6/10 | [-0.000052, +0.000025] | [-0.000052, +0.000025] | No |
| Temperature | +0.000069 | +0.000024 | 1/10 | [+0.000025, +0.000123] | [+0.000025, +0.000123] | No |
| Logistic | +0.000235 | +0.000079 | 1/10 | [+0.000093, +0.000430] | [+0.000092, +0.000430] | No |
| Empirical | -0.000055 | -0.000023 | 7/10 | [-0.000136, +0.000024] | [-0.000137, +0.000025] | No |
| Isotonic | +0.000982 | +0.000182 | 0/10 | [+0.000485, +0.001596] | [+0.000482, +0.001602] | No |
| Adaptive | +0.000023 | -0.000020 | 6/10 | [-0.000189, +0.000242] | [-0.000192, +0.000247] | No |

The exact check weights 92,378 distinct season combinations. Adaptive minus temperature gives -0.000046 nats per game, season 95% [-0.000194, +0.000097], week 95% [-0.000197, +0.000109].

### Paired uncertainty

| Alternative | Log loss by season | By week | Omit one season | Brier by season | By week |
| --- | --- | --- | --- | --- | --- |
| RMSE scale | [-0.000041, +0.000014] | [-0.000046, +0.000019] | [-0.000022, -0.000006] | [-0.000015, +0.000002] | [-0.000015, +0.000003] |
| Temperature | [+0.000038, +0.000105] | [+0.000007, +0.000129] | [+0.000059, +0.000079] | [+0.000014, +0.000039] | [+0.000007, +0.000041] |
| Logistic | [+0.000134, +0.000360] | [+0.000124, +0.000342] | [+0.000193, +0.000264] | [+0.000053, +0.000114] | [+0.000042, +0.000115] |
| Empirical | [-0.000112, +0.000000] | [-0.000113, +0.000002] | [-0.000074, -0.000038] | [-0.000044, -0.000006] | [-0.000042, -0.000003] |
| Isotonic | [+0.000617, +0.001395] | [+0.000566, +0.001385] | [+0.000822, +0.001070] | [+0.000063, +0.000298] | [+0.000068, +0.000302] |
| Adaptive | [-0.000131, +0.000178] | [-0.000145, +0.000194] | [-0.000022, +0.000056] | [-0.000042, +0.000009] | [-0.000055, +0.000014] |

### Probability diagnostics

| Conversion | Log loss | Brier | AUC | Intercept | Slope | ECE (%) | Extra 50% |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Archived | 0.530488 | 0.179269 | 0.7798 [0.7738, 0.7858] | 0.0037 [-0.0218, 0.0292] | 0.9788 [0.9550, 1.0027] | 0.67 [0.51, 1.09] | 0 |
| RMSE scale | 0.530475 | 0.179263 | 0.7798 [0.7738, 0.7858] | 0.0037 [-0.0218, 0.0292] | 0.9797 [0.9567, 1.0028] | 0.67 [0.51, 1.08] | 0 |
| Temperature | 0.530558 | 0.179293 | 0.7798 [0.7738, 0.7858] | 0.0037 [-0.0218, 0.0292] | 0.9652 [0.9419, 0.9885] | 0.84 [0.69, 1.16] | 0 |
| Logistic | 0.530723 | 0.179348 | 0.7798 [0.7738, 0.7858] | 0.0020 [-0.0234, 0.0273] | 0.9662 [0.9434, 0.9889] | 1.04 [0.84, 1.43] | 0 |
| Empirical | 0.530433 | 0.179246 | 0.7798 [0.7738, 0.7858] | 0.0041 [-0.0214, 0.0296] | 0.9894 [0.9656, 1.0132] | 0.55 [0.42, 1.00] | 0 |
| Isotonic | 0.531470 | 0.179451 | 0.7783 [0.7723, 0.7844] | 0.0089 [-0.0170, 0.0349] | 0.9643 [0.9411, 0.9875] | 0.57 [0.45, 0.97] | 0 |
| Adaptive | 0.530511 | 0.179249 | 0.7797 [0.7738, 0.7857] | 0.0071 [-0.0185, 0.0327] | 0.9637 [0.9396, 0.9878] | 0.64 [0.53, 0.99] | 0 |

Brier = uncertainty − resolution + reliability + within-band correction. The last term retains the variation lost when replacing forecasts with band means.

| Uncertainty | Resolution | Reliability | Within |
| --- | --- | --- | --- |
| 0.2305650 | 0.0505486 | 0.0000728 | -0.0008205 |

### Home win calibration

| Band | Games | Home wins | Expected | Observed | Gap (pp) |
| --- | --- | --- | --- | --- | --- |
| 0–10% | 512 | 32 | 6.72% | 6.25% | -0.47 [-1.90, 1.01] |
| 10–20% | 1633 | 239 | 15.63% | 14.64% | -1.00 [-2.33, 0.56] |
| 20–30% | 3014 | 781 | 25.30% | 25.91% | 0.61 [-0.59, 1.90] |
| 30–40% | 4274 | 1591 | 35.28% | 37.23% | 1.94 [0.83, 2.99] |
| 40–50% | 5551 | 2519 | 45.31% | 45.38% | 0.07 [-0.83, 0.84] |
| 50–60% | 7031 | 3922 | 55.09% | 55.78% | 0.70 [-0.21, 1.58] |
| 60–70% | 7967 | 5115 | 65.04% | 64.20% | -0.84 [-2.07, 0.42] |
| 70–80% | 8369 | 6183 | 74.99% | 73.88% | -1.11 [-2.16, -0.07] |
| 80–90% | 7957 | 6733 | 84.98% | 84.62% | -0.37 [-0.92, 0.27] |
| 90–100% | 8014 | 7619 | 95.03% | 95.07% | 0.04 [-0.49, 0.49] |

### Archived forecasts by group

| Group | Games | Fav. forecast | Fav. wins | Fav. gap (pp) | Home error (pts) | RMSE | Brier | Log loss |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2017–20 | 21946 | 73.30% | 73.22% | -0.08 [-0.33, 0.35] | 0.06 [0.02, 0.11] | 11.289 | 0.17620 | 0.52330 |
| 2021+ | 32376 | 72.70% | 72.07% | -0.63 [-1.10, -0.17] | 0.03 [-0.14, 0.19] | 11.484 | 0.18135 | 0.53536 |
| Omit 2020–21 | 45050 | 72.99% | 72.65% | -0.34 [-0.73, 0.03] | 0.07 [-0.02, 0.17] | 11.381 | 0.17875 | 0.52931 |
| Early | 14764 | 76.55% | 75.95% | -0.60 [-1.27, 0.07] | 0.66 [0.47, 0.83] | 12.094 | 0.16011 | 0.48059 |
| Middle | 22492 | 72.57% | 71.87% | -0.70 [-1.05, -0.34] | -0.33 [-0.45, -0.23] | 11.248 | 0.18327 | 0.54058 |
| Late | 17066 | 70.32% | 70.46% | 0.14 [-0.78, 0.94] | 0.00 [-0.17, 0.20] | 10.990 | 0.19057 | 0.56035 |
| 0–1 prior games | 5189 | 79.07% | 78.39% | -0.68 [-1.75, 0.48] | 1.23 [0.82, 1.59] | 12.564 | 0.14361 | 0.43815 |
| 2+ prior games | 49133 | 72.30% | 71.92% | -0.38 [-0.75, -0.05] | -0.08 [-0.18, 0.02] | 11.276 | 0.18303 | 0.54024 |
| Non-neutral | 47819 | 73.58% | 73.16% | -0.43 [-0.76, -0.14] | 0.02 [-0.07, 0.10] | 11.391 | 0.17598 | 0.52233 |
| Home favorite | 34943 | 76.28% | 75.83% | -0.45 [-0.88, -0.06] | 0.02 [-0.06, 0.10] | 11.431 | 0.16328 | 0.49131 |
| Road favorite | 12850 | 66.26% | 65.89% | -0.37 [-0.88, 0.09] | 0.02 [-0.15, 0.19] | 11.284 | 0.21036 | 0.60634 |
| Neutral | 6503 | 68.25% | 67.98% | -0.27 [-1.32, 0.73] | 0.23 [-0.17, 0.59] | 11.512 | 0.20348 | 0.59046 |
| Large mismatch | 5353 | 96.77% | 96.73% | -0.04 [-0.73, 0.59] | 1.17 [0.71, 1.65] | 12.536 | 0.03122 | 0.13700 |
| Other margins | 48969 | 70.34% | 69.89% | -0.45 [-0.84, -0.09] | -0.08 [-0.20, 0.03] | 11.275 | 0.19545 | 0.57350 |
| Conference | 34398 | 70.61% | 70.27% | -0.34 [-0.92, 0.14] | -0.30 [-0.42, -0.19] | 11.081 | 0.19245 | 0.56496 |
| Nonconference | 19924 | 76.97% | 76.45% | -0.52 [-0.98, -0.06] | 0.63 [0.46, 0.84] | 11.945 | 0.15651 | 0.47098 |
| Regular subset | 37256 | 74.15% | 73.49% | -0.66 [-0.93, -0.32] | 0.06 [-0.06, 0.15] | 11.591 | 0.17409 | 0.51681 |
| Postseason flag | 533 | 72.16% | 71.86% | -0.30 [-2.16, 2.50] | -0.26 [-1.25, 0.64] | 11.570 | 0.18075 | 0.53501 |
| Phase uncertain | 16533 | 70.26% | 70.42% | 0.15 [-0.77, 0.94] | 0.01 [-0.17, 0.21] | 10.971 | 0.19089 | 0.56117 |

### Archived forecasts by season

| Season | N | MAE | RMSE | Picks | Brier | Log loss | AUC | Intercept | Slope | ECE |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2017 | 5520 | 8.731 | 11.170 | 4035/5517 | 0.175202 | 0.520848 | 0.7882 | 0.0006 | 1.0079 | 0.62% |
| 2018 | 5501 | 8.878 | 11.280 | 4075/5499 | 0.174441 | 0.519419 | 0.7847 | 0.0485 | 0.9761 | 1.57% |
| 2019 | 5597 | 8.946 | 11.364 | 4076/5596 | 0.177527 | 0.525633 | 0.7810 | -0.0075 | 0.9982 | 0.95% |
| 2020 | 5328 | 8.896 | 11.340 | 3879/5328 | 0.177654 | 0.527393 | 0.7808 | 0.0208 | 0.9748 | 0.90% |
| 2021 | 3944 | 9.286 | 11.767 | 2795/3941 | 0.187366 | 0.548133 | 0.7705 | -0.0572 | 0.9689 | 2.40% |
| 2022 | 5475 | 8.763 | 11.169 | 3993/5472 | 0.178123 | 0.528465 | 0.7892 | -0.0037 | 0.9952 | 1.53% |
| 2023 | 5715 | 9.044 | 11.406 | 4083/5707 | 0.185520 | 0.547738 | 0.7622 | 0.0672 | 0.9106 | 1.45% |
| 2024 | 5726 | 9.022 | 11.380 | 4128/5726 | 0.181699 | 0.538273 | 0.7743 | -0.0117 | 0.9560 | 1.21% |
| 2025 | 5764 | 9.034 | 11.555 | 4184/5758 | 0.177556 | 0.524545 | 0.7827 | 0.0028 | 1.0277 | 1.50% |
| 2026 | 5752 | 9.214 | 11.689 | 4134/5748 | 0.179604 | 0.528813 | 0.7805 | -0.0376 | 0.9736 | 1.78% |

### Changes in log loss by season and era

| Period | RMSE scale | Temperature | Logistic | Empirical | Isotonic | Adaptive |
| --- | --- | --- | --- | --- | --- | --- |
| 2017 | -0.000005 | +0.000024 | +0.000154 | -0.000039 | +0.002395 | -0.000050 |
| 2018 | +0.000020 | +0.000084 | +0.000124 | +0.000006 | +0.001594 | +0.000427 |
| 2019 | +0.000008 | +0.000063 | +0.000321 | -0.000022 | +0.000858 | -0.000263 |
| 2020 | +0.000008 | +0.000100 | +0.000129 | +0.000027 | +0.000505 | +0.000266 |
| 2021 | -0.000004 | +0.000188 | +0.000769 | -0.000179 | +0.000168 | -0.000329 |
| 2022 | -0.000003 | +0.000030 | +0.000144 | -0.000038 | +0.001175 | -0.000117 |
| 2023 | -0.000064 | +0.000155 | +0.000122 | -0.000119 | +0.001202 | +0.000239 |
| 2024 | -0.000069 | +0.000064 | -0.000015 | -0.000120 | +0.000235 | +0.000294 |
| 2025 | +0.000061 | -0.000014 | +0.000304 | +0.000104 | +0.000552 | -0.000243 |
| 2026 | -0.000078 | +0.000035 | +0.000445 | -0.000203 | +0.000932 | -0.000084 |
| 2017–20 | +0.000008 | +0.000067 | +0.000183 | -0.000007 | +0.001344 | +0.000092 |
| 2021+ | -0.000028 | +0.000070 | +0.000270 | -0.000088 | +0.000737 | -0.000024 |
| Omit 2020–21 | -0.000017 | +0.000055 | +0.000201 | -0.000054 | +0.001110 | +0.000025 |

## Reproduction identifiers

Research source, conversion and lockfile SHA-256 `2ac4a82eda80278ae533aea3bb7e9b1d21bc81d849dd871da5a15b55e10b941c`

| Sport | Archive SHA-256 | All fold parameters SHA-256 |
| --- | --- | --- |
| CFB | dc6debf26bb7bef73ad7ac915a35b4134e233c84754a1070088e0ff7336b2db1 | 86d2485f9e1408b6967d3075ef8053ab77c8e4a04c70b56e91bacc69385d6ec2 |
| CBB | 9b3e435edb833db512a98d7294ef98969326ae5761281562e7d34688c730c57d | 220edb8d51bfa0f3d75825fd383fc51c45bf728cebde502aba3b3d9a9a413206 |
