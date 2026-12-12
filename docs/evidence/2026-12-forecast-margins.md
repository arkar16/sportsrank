# Where the archived margins miss

**Keep CORS v1.1.0 and its game credits.** The strongest forecast-only correction lowered basketball RMSE from 11.40538 to 11.38839 points. It missed the [registered](https://github.com/arkar16/sportsrank/issues/313) 0.020 point improvement criterion. Football showed little evidence for any of the four corrections. No specification advances.

![Margin changes for four paired corrections in each sport](2026-12-forecast-margins.png)

## Interpretation

- **Football.** The [road favorite probability gap](2026-12-forecast-calibration.md) does not establish that the home-field estimate is too small. Fitting the historical venue correction made road-favorite RMSE 0.014 points worse and barely changed the overall score. The best alternative, Gap, gained 0.005 points overall, with a season interval crossing zero. Context and Form increased MAE and log loss. Reject the extra terms for this purpose.
- **Basketball.** Venue and Gap each reduced RMSE in nine of ten seasons, but both worsened log loss. With few results available, errors can reflect the schedule, the preseason rating gap and the venue together. Context improved spread accuracy further but lost 18 net picks on common decisions. Form improved RMSE by another 0.00423 points and slightly lowered log loss relative to CORS. Keep it as a research comparator. Its 10/10 nominal season wins include a gain of only 0.00002 points in 2019. It gained a net two correct picks on 54,259 shared decisions.
- **Where to investigate.** Of basketball's 54,322 games, 1,303 had both a large mismatch and at least one team with at most one eligible result. Those 2.4% of games supplied 34.8% of Form's total reduction in squared error. Their average home margin exceeded CORS by 2.45 points and still exceeded Form by 1.06. The broader 0–1 prior group gained 0.086 points RMSE but lost probability accuracy. Late-season RMSE also deteriorated slightly. The overlap breakdown is a descriptive follow-up after seeing group results. Selection into early home schedules prevents a causal claim.
- **Reference.** On the common football lines the market RMSE advantage was 0.516 points. The [ADR-0019](../adr/0019-evaluate-predictions-against-market-lines.md) series uses teamrankings through 2020 and Bovada thereafter. All 6,800 fixtures, sides, providers and outcomes must match, including 42 without a quote. Quote timing is unknown. Lines enter only after forecasting, so the difference cannot be interpreted as an achievable weekly improvement.

## Experiment ledger

Use the [calibration study's data, environment, time boundaries, coverage and uncertainties](2026-12-forecast-calibration.md). These previously examined reconstructions start with 2008–16 and test one following season per fit, ending in 2025 for football and 2026 for basketball. The live reference is `c439bfe9ca` and the panel comes from [#314](https://github.com/arkar16/sportsrank/pull/314). Regress the signed margin residual on prior complete seasons separately by sport. Fit without an intercept by minimizing total squared error plus 100 times squared coefficient norm. Each alternative adds its fitted correction, clipped to one sport SD in either direction, then rounds to hundredths, half away from zero.

Let v indicate a non-neutral site, d be the archived pregame rating gap divided by the sport SD (15 or 11), and e be `4/(4+n) − 0.25` with n the smaller prior eligible game count. Let c indicate different known pregame conferences or an independent. Missing affiliation contributes zero. This predictor uses checkpoint affiliation, while the basketball conference reporting group uses the archived game flag.

| Correction | Features | Question |
| --- | --- | --- |
| Venue | v, v×e | Does home advantage vary with experience? |
| Gap | d, d×e | Do rating gaps need a different scale at the start? |
| Context | Both pairs plus v×abs(d), v×c and d×c | Can venue and strength together account for differences across schedules? |
| Form | Context plus relative earlier margin surprises | Is there useful evidence left after the rating update? |

Form sums each team's signed residuals on earlier eligible in-tier games this season, divides by four plus that team's count, subtracts the away estimate from the home estimate and divides by sport SD. The archived prediction stays fixed for every prior residual. Basketball's result buffer still applies. Changing one 2024 Week 3 score by 60 points tests availability while holding all archived rating inputs fixed.

All corrections are separate forecasts. Neutral adjustments reverse when teams swap. Straight-up picks use the adjusted line, with no pick at zero. Higher-rated accuracy uses pregame ratings at archive precision without the venue term. The read-only checks also verify the archived [NC State](../adr/0032-limit-football-credit-for-fcs-blowouts.md) Louisville/Richmond credits (+1.2176/+0.9247) and the [basketball](../adr/0031-weight-basketball-outcomes-by-pregame-spread.md) Duke/Morgan State (+1.2194/+1.1309) and Coppin State/Houston (−0.9293/−0.6884) examples. The football example is external to fitting and evaluation.

Deltas subtract the archived score. Use paired 50,000 whole-season and 4,000 within-season whole-week draws with seed 311312. Take each RMSE root after resampling. Only the primary RMSE intervals across eight candidates use Bonferroni family adjustment. Other 95% intervals are descriptive, with season intervals for MAE, Brier and log loss. Require an RMSE reduction of 0.020 or more, a negative family upper bound, improvement in at least two thirds of seasons, and no worse MAE or log loss. The odds use the same fixed t(14). No tuning on this panel.

With the [private archives and locked environment](2026-12-forecast-calibration.md#reproduce-offline) in place, use the commands below. Omit `--check` to regenerate or use `--json` for fold parameters and full diagnostics. Archives, raw rows and fitted state remain private.

```sh
uv run --locked python -m unittest tests.test_forecast_margins
uv run --locked python -m scripts.forecast_research.margin_report --check
```

<!-- computed -->
## Football

Picking the higher pregame rating without the venue term gives 4,872 correct out of 6,797 decisions. All candidates preserve this ordering. The cutoff intervention preserved all 5,334 forecasts before the altered result became eligible. Form alone moved 21 later lines that year.

| Candidate | Δ RMSE | Better years | Family 95% | Season 95% | Week 95% | Omit one year | Advance? |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Venue | +0.003958 | 4/9 | [-0.00299, +0.01107] | [-0.00118, +0.00913] | [-0.00071, +0.00862] | [+0.00235, +0.00515] | No |
| Gap | -0.004928 | 6/9 | [-0.01247, +0.00292] | [-0.01047, +0.00079] | [-0.00978, -0.00013] | [-0.00636, -0.00314] | No |
| Context | -0.001866 | 5/9 | [-0.01136, +0.00749] | [-0.00878, +0.00501] | [-0.01198, +0.00775] | [-0.00412, -0.00021] | No |
| Form | -0.001497 | 5/9 | [-0.01191, +0.00837] | [-0.00900, +0.00576] | [-0.01215, +0.00865] | [-0.00369, +0.00032] | No |

| Model | RMSE | MAE | Correct / decided | Brier | Log loss | AUC | Intercept | Slope | ECE |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Archived | 16.02476 | 12.70116 | 4885/6800 | 0.180022 | 0.532863 | 0.798413 | 0.062049 | 0.895604 | 2.35% |
| Venue | 16.02872 | 12.70501 | 4884/6798 | 0.180186 | 0.533268 | 0.798236 | 0.082952 | 0.894668 | 2.30% |
| Gap | 16.01983 | 12.69383 | 4886/6797 | 0.179941 | 0.532656 | 0.798358 | 0.058449 | 0.908225 | 2.08% |
| Context | 16.02290 | 12.70419 | 4879/6800 | 0.180086 | 0.533053 | 0.798247 | 0.076645 | 0.903862 | 2.43% |
| Form | 16.02327 | 12.70367 | 4882/6798 | 0.180080 | 0.533057 | 0.798262 | 0.076697 | 0.903716 | 2.30% |

| Model | Δ MAE | Δ Brier | Δ log loss | Common picks | Gained / lost | Added / dropped |
| --- | --- | --- | --- | --- | --- | --- |
| Venue | 0.003853 [0.000791, 0.006732] | 0.000164 [0.000102, 0.000227] | 0.000405 [0.000232, 0.000591] | 6798 | 17/17 | 0/2 |
| Gap | -0.007328 [-0.013150, -0.001308] | -0.000081 [-0.000138, -0.000018] | -0.000208 [-0.000426, 0.000035] | 6797 | 3/1 | 0/3 |
| Context | 0.003029 [-0.001941, 0.007733] | 0.000064 [-0.000023, 0.000169] | 0.000190 [0.000018, 0.000384] | 6800 | 25/31 | 0/0 |
| Form | 0.002509 [-0.003289, 0.007730] | 0.000058 [-0.000039, 0.000171] | 0.000194 [0.000017, 0.000386] | 6798 | 27/29 | 0/2 |

### Paired RMSE changes by season and group

| Group | Games | Archived RMSE | Δ Venue | Δ Gap | Δ Context | Δ Form |
| --- | --- | --- | --- | --- | --- | --- |
| 2017 | 776 | 16.13466 | +0.01501 | -0.00132 | +0.01551 | +0.01541 |
| 2018 | 772 | 16.43967 | -0.00506 | -0.00766 | -0.01443 | -0.01527 |
| 2019 | 774 | 15.86048 | +0.00802 | +0.00274 | +0.00693 | +0.00581 |
| 2020 | 534 | 16.66715 | -0.00791 | +0.01014 | -0.01909 | -0.02071 |
| 2021 | 770 | 16.10366 | -0.00415 | -0.00693 | -0.01248 | -0.01206 |
| 2022 | 776 | 15.88118 | -0.00003 | -0.01897 | -0.00597 | -0.00363 |
| 2023 | 792 | 15.94848 | +0.00589 | -0.01013 | +0.00795 | +0.01069 |
| 2024 | 798 | 15.91930 | +0.01617 | -0.01388 | -0.00368 | -0.00673 |
| 2025 | 808 | 15.47159 | +0.00411 | +0.00612 | +0.00358 | +0.00759 |
| 2017–20 | 2856 | 16.24504 | +0.00327 | +0.00022 | -0.00158 | -0.00245 |
| 2021+ | 3944 | 15.86334 | +0.00447 | -0.00875 | -0.00208 | -0.00079 |
| Omit 2020–21 | 5496 | 15.94984 | +0.00631 | -0.00618 | +0.00138 | +0.00195 |
| Early | 1192 | 16.45664 | +0.00570 | -0.00052 | +0.00183 | +0.00516 |
| Middle | 2329 | 15.89411 | +0.00055 | -0.01284 | -0.00679 | -0.00387 |
| Late | 3279 | 15.95793 | +0.00572 | -0.00099 | +0.00023 | -0.00232 |
| 0–1 prior games | 1345 | 16.51002 | +0.00539 | +0.00050 | +0.00529 | +0.00857 |
| 2+ prior games | 5455 | 15.90284 | +0.00359 | -0.00632 | -0.00370 | -0.00408 |
| Non-neutral | 6267 | 15.99575 | +0.00430 | -0.00492 | -0.00164 | -0.00102 |
| Home favorite | 3832 | 15.79686 | -0.00209 | -0.00319 | -0.01196 | -0.01194 |
| Road favorite | 2435 | 16.30384 | +0.01404 | -0.00755 | +0.01408 | +0.01561 |
| Neutral | 533 | 16.36200 | +0.00000 | -0.00504 | -0.00448 | -0.00699 |
| Large mismatch | 771 | 15.95891 | +0.00160 | -0.01739 | -0.01692 | -0.01210 |
| Other margins | 6029 | 16.03317 | +0.00426 | -0.00334 | +0.00005 | -0.00015 |
| Conference | 4716 | 15.78654 | +0.00349 | -0.00519 | -0.00237 | -0.00288 |
| Nonconference | 1619 | 16.63275 | +0.00460 | -0.00464 | -0.00270 | +0.00040 |
| Regular subset | 6044 | 15.97576 | +0.00510 | -0.00794 | -0.00099 | -0.00038 |
| Postseason flag | 436 | 16.99322 | +0.00644 | -0.00471 | -0.01009 | -0.01337 |
| Phase uncertain | 320 | 15.58337 | -0.02193 | +0.05287 | -0.00656 | -0.00542 |
| Independent involved | 465 | 16.26410 | +0.00631 | -0.00339 | +0.00605 | +0.00537 |

<details><summary>Annual scores on identical games</summary>

| Year | Method | RMSE | MAE | Picks | Brier | Log loss |
| --- | --- | --- | --- | --- | --- | --- |
| 2017 | Archived | 16.13466 | 12.72559 | 565/776 | 0.173296 | 0.513991 |
| 2017 | Venue | 16.14966 | 12.73006 | 562/776 | 0.173543 | 0.514619 |
| 2017 | Gap | 16.13334 | 12.72240 | 565/776 | 0.173224 | 0.513825 |
| 2017 | Context | 16.15016 | 12.74009 | 566/776 | 0.173206 | 0.513951 |
| 2017 | Form | 16.15007 | 12.73823 | 566/776 | 0.173171 | 0.513899 |
| 2018 | Archived | 16.43967 | 12.92166 | 566/772 | 0.170663 | 0.508323 |
| 2018 | Venue | 16.43461 | 12.91911 | 564/772 | 0.170748 | 0.508581 |
| 2018 | Gap | 16.43201 | 12.91100 | 567/772 | 0.170612 | 0.508320 |
| 2018 | Context | 16.42524 | 12.91940 | 564/772 | 0.170639 | 0.508314 |
| 2018 | Form | 16.42440 | 12.92378 | 567/772 | 0.170711 | 0.508441 |
| 2019 | Archived | 15.86048 | 12.50514 | 577/774 | 0.167072 | 0.500631 |
| 2019 | Venue | 15.86851 | 12.50819 | 576/773 | 0.167409 | 0.501498 |
| 2019 | Gap | 15.86323 | 12.50791 | 578/773 | 0.167032 | 0.500506 |
| 2019 | Context | 15.86742 | 12.50997 | 575/774 | 0.167107 | 0.500931 |
| 2019 | Form | 15.86630 | 12.50572 | 577/774 | 0.167113 | 0.500990 |
| 2020 | Archived | 16.66715 | 13.30792 | 386/534 | 0.186652 | 0.553805 |
| 2020 | Venue | 16.65924 | 13.30361 | 387/534 | 0.186709 | 0.553950 |
| 2020 | Gap | 16.67729 | 13.31798 | 386/533 | 0.186806 | 0.554480 |
| 2020 | Context | 16.64806 | 13.31551 | 385/534 | 0.186921 | 0.554418 |
| 2020 | Form | 16.64644 | 13.31380 | 384/533 | 0.186849 | 0.554298 |
| 2021 | Archived | 16.10366 | 13.11534 | 534/770 | 0.185191 | 0.546810 |
| 2021 | Venue | 16.09951 | 13.12260 | 534/770 | 0.185406 | 0.547193 |
| 2021 | Gap | 16.09673 | 13.11249 | 534/770 | 0.185040 | 0.546312 |
| 2021 | Context | 16.09118 | 13.12030 | 531/770 | 0.185404 | 0.546852 |
| 2021 | Form | 16.09160 | 13.11725 | 531/770 | 0.185465 | 0.547041 |
| 2022 | Archived | 15.88118 | 12.50465 | 530/776 | 0.196659 | 0.574313 |
| 2022 | Venue | 15.88116 | 12.51599 | 533/776 | 0.196816 | 0.574537 |
| 2022 | Gap | 15.86221 | 12.49048 | 530/776 | 0.196443 | 0.573567 |
| 2022 | Context | 15.87521 | 12.51273 | 530/776 | 0.196604 | 0.574108 |
| 2022 | Form | 15.87756 | 12.51585 | 530/776 | 0.196572 | 0.574040 |
| 2023 | Archived | 15.94848 | 12.65504 | 579/792 | 0.177256 | 0.529824 |
| 2023 | Venue | 15.95437 | 12.66306 | 579/791 | 0.177367 | 0.529991 |
| 2023 | Gap | 15.93835 | 12.63831 | 579/792 | 0.177176 | 0.529526 |
| 2023 | Context | 15.95643 | 12.66179 | 580/792 | 0.177594 | 0.530530 |
| 2023 | Form | 15.95917 | 12.66481 | 578/792 | 0.177598 | 0.530556 |
| 2024 | Archived | 15.91930 | 12.63272 | 567/798 | 0.187432 | 0.548812 |
| 2024 | Venue | 15.93546 | 12.63749 | 566/798 | 0.187650 | 0.549606 |
| 2024 | Gap | 15.90542 | 12.61043 | 566/798 | 0.187243 | 0.548262 |
| 2024 | Context | 15.91562 | 12.62188 | 562/798 | 0.187447 | 0.549144 |
| 2024 | Form | 15.91257 | 12.61796 | 563/797 | 0.187367 | 0.548948 |
| 2025 | Archived | 15.47159 | 12.16059 | 581/808 | 0.177937 | 0.525599 |
| 2025 | Venue | 15.47570 | 12.16071 | 583/808 | 0.177957 | 0.525706 |
| 2025 | Gap | 15.47770 | 12.15762 | 581/807 | 0.177923 | 0.525713 |
| 2025 | Context | 15.47517 | 12.15627 | 586/808 | 0.177877 | 0.525691 |
| 2025 | Form | 15.47918 | 12.15552 | 586/808 | 0.177879 | 0.525726 |

</details>

Form minus Context gives +0.000370 points RMSE, season 95% [-0.001034, +0.001811] and week 95% [-0.002040, +0.002896], with improvements in 5/9 seasons.

### Where Form gained or lost

| Non-overlapping group | Games | Home error | After Form | Δ RMSE | Squared points saved |
| --- | --- | --- | --- | --- | --- |
| 0–1 prior, large | 246 | +2.700 | +2.875 | +0.01340 | -108.08 |
| 0–1 prior, other | 1099 | +0.103 | +0.010 | +0.00750 | -272.80 |
| 2+ prior, large | 525 | -0.514 | +0.188 | -0.02454 | +405.75 |
| 2+ prior, other | 4930 | +0.065 | +0.291 | -0.00192 | +301.29 |

| Group | Home error | After Venue | After Gap | After Context | After Form | Δ Form log loss |
| --- | --- | --- | --- | --- | --- | --- |
| 0–1 prior games | +0.578 | +0.638 | +0.569 | +0.535 | +0.534 | +0.000411 |
| Early | +0.831 | +0.901 | +0.824 | +0.736 | +0.736 | +0.000012 |
| Middle | -0.185 | +0.016 | -0.174 | +0.109 | +0.107 | +0.000306 |
| Late | +0.082 | +0.325 | +0.098 | +0.342 | +0.343 | +0.000180 |
| Large mismatch | +0.512 | +0.698 | +0.635 | +1.044 | +1.046 | +0.000536 |
| Home favorite | -0.310 | -0.101 | -0.185 | -0.012 | -0.014 | +0.000148 |
| Road favorite | +0.696 | +0.920 | +0.526 | +0.811 | +0.813 | +0.000549 |
| Neutral | +0.606 | +0.606 | +0.612 | +0.612 | +0.616 | -0.001102 |
| Conference | -0.107 | +0.131 | -0.106 | +0.277 | +0.278 | +0.000446 |
| Nonconference | +0.785 | +0.870 | +0.812 | +0.619 | +0.620 | -0.000330 |

### Archived provider comparison on the same 6,758 lined games

| Method | RMSE | MAE | Picks | Δ RMSE from archived | Season 95% |
| --- | --- | --- | --- | --- | --- |
| Archived | 16.03162 | 12.70550 | 4855/6758 | +0.00000 | [+0.00000, +0.00000] |
| Venue | 16.03529 | 12.70922 | 4854/6756 | +0.00366 | [-0.00135, +0.00866] |
| Gap | 16.02660 | 12.69805 | 4856/6755 | -0.00502 | [-0.01052, +0.00066] |
| Context | 16.02928 | 12.70802 | 4849/6758 | -0.00234 | [-0.00946, +0.00450] |
| Form | 16.02958 | 12.70744 | 4852/6756 | -0.00204 | [-0.00981, +0.00525] |
| Market | 15.51589 | 12.24963 | 4955/6746 | -0.51573 | [-0.60207, -0.44162] |

## Basketball

Picking the higher pregame rating without the venue term gives 38,374 correct out of 54,292 decisions. All candidates preserve this ordering. The cutoff intervention preserved all 38,375 forecasts before the altered result became eligible. Form alone moved 53 later lines that year.

| Candidate | Δ RMSE | Better years | Family 95% | Season 95% | Week 95% | Omit one year | Advance? |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Venue | -0.007806 | 9/10 | [-0.01182, -0.00350] | [-0.01073, -0.00472] | [-0.01235, -0.00382] | [-0.00861, -0.00676] | No |
| Gap | -0.008644 | 9/10 | [-0.01563, -0.00224] | [-0.01361, -0.00392] | [-0.01424, -0.00387] | [-0.01030, -0.00684] | No |
| Context | -0.012763 | 9/10 | [-0.02208, -0.00471] | [-0.01927, -0.00675] | [-0.01881, -0.00742] | [-0.01469, -0.01016] | No |
| Form | -0.016996 | 10/10 | [-0.03042, -0.00635] | [-0.02634, -0.00869] | [-0.02341, -0.01102] | [-0.01894, -0.01329] | No |

| Model | RMSE | MAE | Correct / decided | Brier | Log loss | AUC | Intercept | Slope | ECE |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Archived | 11.40538 | 8.97471 | 39382/54292 | 0.179269 | 0.530488 | 0.779760 | 0.003694 | 0.978843 | 0.67% |
| Venue | 11.39758 | 8.96950 | 39373/54293 | 0.179271 | 0.530507 | 0.779746 | 0.009864 | 0.972117 | 0.72% |
| Gap | 11.39674 | 8.97047 | 39399/54296 | 0.179334 | 0.530710 | 0.779637 | 0.003469 | 0.972483 | 0.73% |
| Context | 11.39262 | 8.96767 | 39371/54299 | 0.179311 | 0.530658 | 0.779666 | 0.015536 | 0.976801 | 0.63% |
| Form | 11.38839 | 8.96639 | 39385/54289 | 0.179192 | 0.530369 | 0.779946 | 0.016910 | 0.975261 | 0.61% |

| Model | Δ MAE | Δ Brier | Δ log loss | Common picks | Gained / lost | Added / dropped |
| --- | --- | --- | --- | --- | --- | --- |
| Venue | -0.005211 [-0.007452, -0.002533] | 0.000002 [-0.000037, 0.000049] | 0.000019 [-0.000084, 0.000135] | 54268 | 170/186 | 25/24 |
| Gap | -0.004243 [-0.008007, -0.000707] | 0.000065 [0.000021, 0.000110] | 0.000222 [0.000080, 0.000366] | 54272 | 51/35 | 24/20 |
| Context | -0.007046 [-0.012199, -0.001789] | 0.000043 [-0.000006, 0.000085] | 0.000169 [0.000027, 0.000297] | 54273 | 133/151 | 26/19 |
| Form | -0.008323 [-0.015548, -0.000929] | -0.000076 [-0.000171, 0.000021] | -0.000120 [-0.000415, 0.000174] | 54259 | 348/346 | 30/33 |

### Paired RMSE changes by season and group

| Group | Games | Archived RMSE | Δ Venue | Δ Gap | Δ Context | Δ Form |
| --- | --- | --- | --- | --- | --- | --- |
| 2017 | 5520 | 11.17040 | -0.00381 | -0.00420 | -0.00826 | -0.00568 |
| 2018 | 5501 | 11.27952 | -0.00840 | -0.01149 | -0.01244 | -0.02281 |
| 2019 | 5597 | 11.36433 | -0.00078 | -0.00318 | -0.00201 | -0.00002 |
| 2020 | 5328 | 11.33961 | -0.00671 | -0.00909 | -0.01208 | -0.00634 |
| 2021 | 3944 | 11.76729 | +0.00127 | -0.01757 | -0.01408 | -0.01664 |
| 2022 | 5475 | 11.16894 | -0.01042 | -0.00390 | -0.01202 | -0.01252 |
| 2023 | 5715 | 11.40604 | -0.00741 | +0.00539 | +0.00361 | -0.00401 |
| 2024 | 5726 | 11.38035 | -0.01066 | -0.00796 | -0.01500 | -0.02090 |
| 2025 | 5764 | 11.55503 | -0.01151 | -0.01251 | -0.02021 | -0.03047 |
| 2026 | 5752 | 11.68932 | -0.01641 | -0.02349 | -0.03413 | -0.04751 |
| 2017–20 | 21946 | 11.28854 | -0.00489 | -0.00696 | -0.00863 | -0.00867 |
| 2021+ | 32376 | 11.48391 | -0.00975 | -0.00977 | -0.01552 | -0.02254 |
| Omit 2020–21 | 45050 | 11.38093 | -0.00876 | -0.00778 | -0.01273 | -0.01828 |
| Early | 14764 | 12.09397 | -0.02407 | -0.02908 | -0.03413 | -0.04237 |
| Middle | 22492 | 11.24827 | -0.00328 | -0.00114 | -0.01008 | -0.01266 |
| Late | 17066 | 10.98978 | +0.00153 | +0.00064 | +0.00390 | +0.00123 |
| 0–1 prior games | 5189 | 12.56363 | -0.05704 | -0.07615 | -0.07991 | -0.08564 |
| 2+ prior games | 49133 | 11.27612 | -0.00203 | -0.00073 | -0.00489 | -0.00895 |
| Non-neutral | 47819 | 11.39087 | -0.00888 | -0.01123 | -0.01558 | -0.01907 |
| Home favorite | 34943 | 11.43073 | -0.01239 | -0.01662 | -0.02301 | -0.02439 |
| Road favorite | 12850 | 11.28353 | +0.00088 | +0.00354 | +0.00494 | -0.00438 |
| Neutral | 6503 | 11.51158 | +0.00000 | +0.01016 | +0.00772 | -0.00191 |
| Large mismatch | 5353 | 12.53562 | -0.03904 | -0.06959 | -0.08162 | -0.08251 |
| Other margins | 48969 | 11.27497 | -0.00402 | -0.00126 | -0.00443 | -0.00907 |
| Conference | 34398 | 11.08077 | -0.00089 | -0.00033 | -0.00338 | -0.00491 |
| Nonconference | 19924 | 11.94507 | -0.01890 | -0.02199 | -0.02782 | -0.03641 |
| Regular subset | 37256 | 11.59079 | -0.01187 | -0.01268 | -0.02001 | -0.02493 |
| Postseason flag | 533 | 11.57043 | +0.00000 | +0.01701 | +0.00766 | +0.00705 |
| Phase uncertain | 16533 | 10.97055 | +0.00158 | +0.00009 | +0.00377 | +0.00103 |

<details><summary>Annual scores on identical games</summary>

| Year | Method | RMSE | MAE | Picks | Brier | Log loss |
| --- | --- | --- | --- | --- | --- | --- |
| 2017 | Archived | 11.17040 | 8.73128 | 4035/5517 | 0.175202 | 0.520848 |
| 2017 | Venue | 11.16659 | 8.72947 | 4036/5517 | 0.175217 | 0.520924 |
| 2017 | Gap | 11.16620 | 8.73151 | 4037/5519 | 0.175279 | 0.521074 |
| 2017 | Context | 11.16214 | 8.73102 | 4035/5517 | 0.175295 | 0.521101 |
| 2017 | Form | 11.16472 | 8.73295 | 4039/5516 | 0.175328 | 0.521255 |
| 2018 | Archived | 11.27952 | 8.87839 | 4075/5499 | 0.174441 | 0.519419 |
| 2018 | Venue | 11.27112 | 8.87084 | 4070/5498 | 0.174393 | 0.519269 |
| 2018 | Gap | 11.26803 | 8.86617 | 4078/5499 | 0.174464 | 0.519492 |
| 2018 | Context | 11.26708 | 8.86794 | 4069/5498 | 0.174500 | 0.519578 |
| 2018 | Form | 11.25671 | 8.86108 | 4067/5499 | 0.174279 | 0.519014 |
| 2019 | Archived | 11.36433 | 8.94618 | 4076/5596 | 0.177527 | 0.525633 |
| 2019 | Venue | 11.36355 | 8.94774 | 4075/5592 | 0.177581 | 0.525845 |
| 2019 | Gap | 11.36114 | 8.94968 | 4079/5594 | 0.177628 | 0.525991 |
| 2019 | Context | 11.36232 | 8.95309 | 4076/5596 | 0.177648 | 0.526050 |
| 2019 | Form | 11.36431 | 8.95878 | 4081/5597 | 0.177695 | 0.526238 |
| 2020 | Archived | 11.33961 | 8.89601 | 3879/5328 | 0.177654 | 0.527393 |
| 2020 | Venue | 11.33290 | 8.89026 | 3866/5327 | 0.177675 | 0.527429 |
| 2020 | Gap | 11.33051 | 8.89430 | 3881/5324 | 0.177697 | 0.527532 |
| 2020 | Context | 11.32753 | 8.89107 | 3874/5325 | 0.177738 | 0.527639 |
| 2020 | Form | 11.33326 | 8.89424 | 3878/5325 | 0.177755 | 0.527743 |
| 2021 | Archived | 11.76729 | 9.28586 | 2795/3941 | 0.187366 | 0.548133 |
| 2021 | Venue | 11.76856 | 9.28941 | 2795/3943 | 0.187569 | 0.548601 |
| 2021 | Gap | 11.74972 | 9.27606 | 2799/3942 | 0.187341 | 0.548008 |
| 2021 | Context | 11.75321 | 9.27685 | 2792/3941 | 0.187290 | 0.547897 |
| 2021 | Form | 11.75065 | 9.27845 | 2793/3943 | 0.187144 | 0.547412 |
| 2022 | Archived | 11.16894 | 8.76323 | 3993/5472 | 0.178123 | 0.528465 |
| 2022 | Venue | 11.15852 | 8.75656 | 3998/5473 | 0.178036 | 0.528379 |
| 2022 | Gap | 11.16505 | 8.76356 | 3991/5472 | 0.178281 | 0.529005 |
| 2022 | Context | 11.15693 | 8.75563 | 3999/5472 | 0.178176 | 0.528748 |
| 2022 | Form | 11.15642 | 8.75491 | 3995/5472 | 0.178096 | 0.528706 |
| 2023 | Archived | 11.40604 | 9.04378 | 4083/5707 | 0.185520 | 0.547738 |
| 2023 | Venue | 11.39863 | 9.03788 | 4081/5709 | 0.185432 | 0.547505 |
| 2023 | Gap | 11.41143 | 9.04620 | 4086/5712 | 0.185712 | 0.548374 |
| 2023 | Context | 11.40965 | 9.04711 | 4076/5712 | 0.185652 | 0.548229 |
| 2023 | Form | 11.40203 | 9.04510 | 4095/5708 | 0.185434 | 0.547676 |
| 2024 | Archived | 11.38035 | 9.02187 | 4128/5726 | 0.181699 | 0.538273 |
| 2024 | Venue | 11.36969 | 9.01428 | 4129/5721 | 0.181724 | 0.538411 |
| 2024 | Gap | 11.37239 | 9.01654 | 4128/5725 | 0.181720 | 0.538497 |
| 2024 | Context | 11.36535 | 9.00987 | 4129/5725 | 0.181662 | 0.538398 |
| 2024 | Form | 11.35945 | 9.00785 | 4121/5722 | 0.181532 | 0.537975 |
| 2025 | Archived | 11.55503 | 9.03439 | 4184/5758 | 0.177556 | 0.524545 |
| 2025 | Venue | 11.54352 | 9.02476 | 4186/5762 | 0.177525 | 0.524404 |
| 2025 | Gap | 11.54252 | 9.02720 | 4189/5760 | 0.177644 | 0.524716 |
| 2025 | Context | 11.53482 | 9.01964 | 4181/5763 | 0.177614 | 0.524623 |
| 2025 | Form | 11.52455 | 9.01324 | 4190/5758 | 0.177246 | 0.523728 |
| 2026 | Archived | 11.68932 | 9.21368 | 4134/5748 | 0.179604 | 0.528813 |
| 2026 | Venue | 11.67291 | 9.20422 | 4137/5751 | 0.179622 | 0.528820 |
| 2026 | Gap | 11.66584 | 9.19978 | 4131/5749 | 0.179551 | 0.528688 |
| 2026 | Context | 11.65519 | 9.19207 | 4140/5750 | 0.179514 | 0.528586 |
| 2026 | Form | 11.64181 | 9.18624 | 4126/5749 | 0.179399 | 0.528209 |

</details>

Form minus Context gives -0.004233 points RMSE, season 95% [-0.008019, -0.000320] and week 95% [-0.007152, -0.001338], with improvements in 7/10 seasons.

### Where Form gained or lost

| Non-overlapping group | Games | Home error | After Form | Δ RMSE | Squared points saved |
| --- | --- | --- | --- | --- | --- |
| 0–1 prior, large | 1303 | +2.446 | +1.058 | -0.20642 | +7333.24 |
| 0–1 prior, other | 3886 | +0.823 | +0.412 | -0.04027 | +3794.95 |
| 2+ prior, large | 4050 | +0.761 | +0.413 | -0.03777 | +3703.47 |
| 2+ prior, other | 45083 | -0.160 | -0.051 | -0.00616 | +6212.75 |

| Group | Home error | After Venue | After Gap | After Context | After Form | Δ Form log loss |
| --- | --- | --- | --- | --- | --- | --- |
| 0–1 prior games | +1.231 | +0.580 | +0.698 | +0.567 | +0.575 | +0.000315 |
| Early | +0.657 | +0.320 | +0.402 | +0.281 | +0.274 | -0.000005 |
| Middle | -0.332 | -0.252 | -0.336 | -0.228 | -0.226 | -0.000570 |
| Late | +0.002 | +0.171 | +0.026 | +0.198 | +0.201 | +0.000375 |
| Large mismatch | +1.172 | +0.961 | +0.714 | +0.591 | +0.570 | +0.000157 |
| Home favorite | +0.019 | -0.013 | -0.075 | +0.019 | +0.008 | -0.000147 |
| Road favorite | +0.018 | +0.081 | -0.015 | +0.007 | +0.029 | -0.000136 |
| Neutral | +0.228 | +0.228 | +0.268 | +0.268 | +0.281 | +0.000074 |
| Conference | -0.301 | -0.171 | -0.293 | -0.109 | -0.111 | -0.000068 |
| Nonconference | +0.634 | +0.395 | +0.447 | +0.309 | +0.310 | -0.000209 |

## Reproduction identifiers

Research source, conversion and lockfile SHA-256 `5e5953815f7b69393edf406f1b6bb00da3b5eeb1bfdb532b5a3813389781d853`

| Sport | Archive SHA-256 | All fold parameters SHA-256 |
| --- | --- | --- |
| CFB | dc6debf26bb7bef73ad7ac915a35b4134e233c84754a1070088e0ff7336b2db1 | 1a2c415221b0518960b1be6c1c5b657185725e077bfd92c0dfffb5ac1e00d7ef |
| CBB | 9b3e435edb833db512a98d7294ef98969326ae5761281562e7d34688c730c57d | bbc46eae2b5a36b5c752700ae4cb44b286c764ef41e4aaecb218b4ec1933ce17 |
