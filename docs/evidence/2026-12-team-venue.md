# Should home advantage change by team each week?

**Keep the current treatment in both sports.** Updating each host's estimated advantage was feasible. It moved the line by an average of 0.58 points on football home dates and 0.38 on basketball home dates, including the common league correction. The changes made margin RMSE, MAE, Brier and log loss worse in both sports. None of the [registered alternatives](https://github.com/arkar16/sportsrank/issues/326) qualifies for independent evaluation.

![Point changes and simultaneous 95% intervals for four adjustments in each sport](2026-12-team-venue.png)

## What the adjustments would have changed

- **Football.** Weekly updates switched 65 picks from wrong to right and 49 from right to wrong among 6,797 common decisions. Net picks improved in seven of nine seasons. The ordinary season interval for the 0.24 percentage point gain narrowly excludes zero. Both the week and multiple-comparison intervals include zero. The same forecasts increased margin RMSE by 0.00256 points. The preseason host adjustment reduced RMSE by 0.00210, about a tenth of the minimum gain, and worsened log loss. The 2023–25 margin gains are worth watching on new evidence. Choosing those years after inspecting the results would overstate performance.
- **Basketball.** The current model already includes a team-specific home court. Updating residual home advantage weekly lost 17 net common decisions and raised margin RMSE by 0.00617 points. It helped on large mismatches but added 0.0126 RMSE in the 30,617 smaller non-neutral conference matchups. In 12,791 games with an earlier visit to the opponent that season, it added 0.0072 RMSE. Football had only 12 comparable games.
- **Visitor adjustment.** Adding the visitor term to the weekly host increased RMSE by 0.01331 points in football and 0.00884 in basketball. The basketball result was worse in all ten years. Avoid a persistent road penalty based on these residuals.
- **Next evidence.** Preserve genuinely future forecasts before play. If the question is reopened, first check whether the football pick gain survives and whether venue labels distinguish true home games from relocated or nearby neutral dates. In basketball, separate team strength and schedule selection from venue before trying another home adjustment. The present study cannot identify a causal stadium or travel effect.

## Experiment ledger

The [football filter](../../cfb/cors_v1.py) starts at 3.0 points and updates the common field estimate between years with 0.65 memory. The [basketball filter](../../cbb/cors_v1.py) starts at 3.6, updates a league component weekly, and adds a preseason host component with 0.95 memory and 40 pseudo-games. [ADR-0030](../adr/0030-adopt-kalman-two-scale-basketball-cors-v1.md) reports a cost to removing that host term. The [November benchmark](2026-11-cors-v12-benchmarks.md) tested stronger shrinkage. Here the hypothesis is that **additional** team variation remains after the archived price, and that later results within a season help distinguish it.

Use the [same closed, SHA-verified reconstruction panel and cutoff rules](2026-12-forecast-calibration.md#cohort-and-interpretation) and [paired margin tools](2026-12-forecast-margins.md) at [#316](https://github.com/arkar16/sportsrank/pull/316), revision `332afa714cf4742cc30da0fcdeadb0f8259d0bb6`. The archived model is CORS v1.1.0. Learn from 2008 onward and score 2017–25 FBS pairs and 2017–26 Division I basketball pairs. These seasons were examined previously. The reconstructed lines do not certify what was issued at game time. The sports use different calendar and conference rules as documented with the panel.

For each non-neutral game, r is actual home margin minus the archived home margin. Update only after release. All games at the same checkpoint see the same state. Complete pending results before starting the next closed season. Neutral games contribute no history and receive no change. Never use final home-court values, final ratings or future roster membership. The archived lines stay fixed when computing later residuals.

| Method | Add to the archived line |
| --- | --- |
| League | Sum of eligible r divided by count plus s², with s = 15 or 11. Decay both totals by 0.5 per year. |
| Season host | League plus the host's term frozen at the start of this season. |
| Live host | League plus the host's current term at this checkpoint. |
| Both teams | Live host plus the visitor's current term. A team that does worse on the road increases its opponent's expected home margin. |

Track each team's mean error at home (+r) and away (−r). Decay sums and counts by 0.85 per year. Use n equal to the smaller count. Multiply half the difference of the two means by n/(n+40), then subtract the n-weighted mean across historically supported teams. A team missing either side gets zero. Clip each total correction to ±3 points before rounding the final margin to hundredths, half away from zero. Convert with the unchanged Student's t distribution with 14 degrees of freedom. All changes are forecast-only. Game credits, pregame rating order and official picks are untouched. The study rechecks the [basketball](../adr/0031-weight-basketball-outcomes-by-pregame-spread.md) and [football](../adr/0032-limit-football-credit-for-fcs-blowouts.md) game-credit examples.

Negative score changes favor the candidate. Compare each candidate against the archive, each team method against League, weekly against preseason, and both teams against weekly. Use paired 50,000 season draws and 4,000 within-season week draws, seed 311312. Recompute each RMSE from game-weighted squares in every draw. Enumerate whole-season multiplicities independently of Monte Carlo error. Report 95% Bonferroni limits over 18 RMSE comparisons and the range after omitting each year. These are intervals conditional on the frozen forecasts and a small number of years.

Advancement requires at least 0.020 points less RMSE than archived, lower RMSE in at least two thirds of years, no worse MAE or log loss, and negative adjusted upper bounds against the archive and each applicable comparator, including the simpler nested method. Both enumerated and simulated upper bounds must pass. The other scores and subgroups are descriptive. For adjacent-year repeatability, use the unshrunk half-difference with both roles observed in each year. Resample complete target years and also omit both transitions involving each single year. Adjacent transitions share teams and results.

## Checks after scoring

These exploratory checks were recorded in #326 after the primary results. They cannot advance a specification.

- Compare winners on the exact games where both versions made a pick. Also report newly made and dropped picks. Net accuracy intervals use whole seasons, whole weeks and a separate eight-comparison adjustment across these winner comparisons.
- Within each season and role, center the team's pregame term and its actual margin error in team orientation. The slope is the change in error per extra point of estimated team advantage. A home-specific signal would suggest a positive home slope and little neutral association. Count both supported sides of neutral games and resample them together. Basketball's neutral association was larger than its home association. Opponent mix, tournament selection and unmeasured strength can all affect it. No neutral forecast was changed.
- For correction c, the change in squared error is c² − 2rc. Even with outcomes known, the largest possible RMSE reduction from a fixed linear combination of these four rounded corrections was 0.00635 points in football and 0.00086 in basketball. Compute the length of the error projection onto the four columns and verify via their Gram matrix. This optimistic, in-sample bound applies only to the span of those changes. It produces no forecasts and says nothing about a different signal or a refitted rating system.

## Reproduce offline

Use the [private inputs and locked environment](2026-12-forecast-calibration.md#reproduce-offline). The audit independently reselects eligible rows and weights them by age at every checkpoint. It checks every term, reverse fixture and predicted hundredth. A separate probe adds 60 points to one non-neutral Week 3 result in 2024 while keeping archived inputs fixed. Report only aggregate scores and hashes. The fit digest includes each season's ordered game IDs, applicable terms, support counts and forecasts quantized to nine decimal places.

```sh
uv run --locked python -m unittest tests.test_team_venue tests.test_forecast_margins tests.test_forecast_research
uv run --locked python -m scripts.forecast_research.team_venue_report --check
```

Omit `--check` to regenerate the tables or use `--json` for aggregates. The registered run used 7.42 CPU seconds and 354 MiB peak memory on one low-priority thread. The full diagnostic run used about 8 CPU seconds and 370 MiB under the 180 CPU-second and 2 GiB per-process limits. Both stored cloud diagnostics matched. This study used zero new reservations or metered data requests.

<!-- computed -->
## Football

The independent calculation matched 27,200 lines on 6,800 games. The result perturbation preserved all 5,334 lines before release and changed 591 subsequent non-neutral host terms that year.

Of 6,267 non-neutral games, 6,259 had prior home and road history for the host and 6,249 for both teams. Median host support was 26.1 effective games on the less common side.

| Method | Moved vs archived | Moved vs league | Mean absolute change | 95th percentile | Max |
| --- | --- | --- | --- | --- | --- |
| League | 6108 | 0 | 0.275 | 0.72 | 0.79 |
| Season host | 6235 | 6153 | 0.563 | 1.37 | 2.29 |
| Live host | 6222 | 6225 | 0.578 | 1.41 | 2.70 |
| Both teams | 6235 | 6244 | 0.787 | 1.91 | 3.00 |

### Registered comparisons

| Candidate | Reference | Δ RMSE | Better years | Exact family 95% | Drawn family 95% | Season 95% | Week 95% | Omit one year |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| League | Archived | -0.001465 | 5/9 | [-0.01244, +0.00656] | [-0.01235, +0.00662] | [-0.00826, +0.00432] | [-0.00883, +0.00626] | [-0.00281, +0.00062] |
| Season host | Archived | -0.002103 | 4/9 | [-0.02157, +0.01977] | [-0.02146, +0.01974] | [-0.01523, +0.01181] | [-0.01714, +0.01304] | [-0.00763, +0.00242] |
| Season host | League | -0.000638 | 5/9 | [-0.01667, +0.01821] | [-0.01658, +0.01825] | [-0.01155, +0.01132] | [-0.01427, +0.01323] | [-0.00486, +0.00320] |
| Live host | Archived | +0.002559 | 4/9 | [-0.01772, +0.02780] | [-0.01756, +0.02791] | [-0.01157, +0.01862] | [-0.01305, +0.01808] | [-0.00375, +0.00640] |
| Live host | League | +0.004024 | 4/9 | [-0.01229, +0.02654] | [-0.01216, +0.02653] | [-0.00784, +0.01829] | [-0.01029, +0.01838] | [-0.00098, +0.00715] |
| Live host | Season host | +0.004662 | 2/9 | [-0.00146, +0.01000] | [-0.00156, +0.01004] | [+0.00060, +0.00847] | [-0.00045, +0.00990] | [+0.00388, +0.00602] |
| Both teams | Archived | +0.015867 | 4/9 | [-0.01313, +0.05317] | [-0.01300, +0.05300] | [-0.00522, +0.03999] | [-0.00749, +0.04007] | [+0.00715, +0.02057] |
| Both teams | League | +0.017331 | 5/9 | [-0.00883, +0.05110] | [-0.00859, +0.05065] | [-0.00181, +0.03925] | [-0.00499, +0.03977] | [+0.00993, +0.02133] |
| Both teams | Live host | +0.013308 | 2/9 | [-0.00408, +0.03208] | [-0.00387, +0.03217] | [+0.00120, +0.02593] | [-0.00207, +0.02897] | [+0.00973, +0.01666] |

The unshrunk team signal has 1,158 adjacent team-year pairs. Its pooled correlation is +0.0289. After centering each season it is +0.0294, 95% [-0.0373, +0.1008]. Dropping both transitions involving any one year gives [-0.0073, +0.0668].

### Additional diagnostics

| Method | Shared picks | Net correct | Δ accuracy (pp) | Season 95% (pp) | Week 95% (pp) | Eight comparisons 95% (pp) |
| --- | --- | --- | --- | --- | --- | --- |
| League | 6796 | -5 | -0.074 | [-0.190, +0.057] | [-0.284, +0.133] | [-0.227, +0.103] |
| Season host | 6798 | +5 | +0.074 | [-0.128, +0.295] | [-0.176, +0.322] | [-0.200, +0.385] |
| Live host | 6797 | +16 | +0.235 | [+0.016, +0.424] | [-0.031, +0.504] | [-0.082, +0.483] |
| Both teams | 6799 | +0 | +0.000 | [-0.230, +0.213] | [-0.294, +0.268] | [-0.320, +0.294] |

| Target year | Signal correlation | Net League | Net Season host | Net Live host | Net Both teams |
| --- | --- | --- | --- | --- | --- |
| 2017 | -0.1096 | +0 | +1 | +1 | -2 |
| 2018 | +0.0724 | -2 | +1 | +4 | +2 |
| 2019 | -0.0773 | +1 | +6 | +5 | +1 |
| 2020 | -0.1009 | +0 | -2 | -3 | -3 |
| 2021 | -0.0092 | -2 | +0 | +1 | -1 |
| 2022 | +0.0541 | +2 | -3 | -1 | -4 |
| 2023 | +0.1360 | +0 | -1 | +3 | +0 |
| 2024 | +0.1679 | -2 | +2 | +4 | +4 |
| 2025 | +0.1883 | -2 | +1 | +2 | +3 |

| Team role | Team appearances | Error slope | Season 95% |
| --- | --- | --- | --- |
| Home | 6259 | +0.3028 | [-0.3530, +0.8295] |
| Road | 6257 | +0.0246 | [-0.4809, +0.5424] |
| Neutral | 1065 | -1.3361 | [-2.9938, +0.4976] |

| Method | Mean squared change | Twice mean error × change | Δ MSE |
| --- | --- | --- | --- |
| League | 0.11576 | +0.16270 | -0.04694 |
| Season host | 0.44999 | +0.51738 | -0.06740 |
| Live host | 0.48111 | +0.39909 | +0.08202 |
| Both teams | 0.89102 | +0.38225 | +0.50877 |

Maximum possible RMSE reduction from fixed linear combinations of these changes with hindsight on these games is **0.006346 points**.

### Scores versus archived CORS

| Candidate | Δ RMSE | Better years | Family 95% | Season 95% | Week 95% | Omit one year | Advance? |
| --- | --- | --- | --- | --- | --- | --- | --- |
| League | -0.001465 | 5/9 | [-0.01235, +0.00662] | [-0.00826, +0.00432] | [-0.00883, +0.00626] | [-0.00281, +0.00062] | No |
| Season host | -0.002103 | 4/9 | [-0.02146, +0.01974] | [-0.01523, +0.01181] | [-0.01714, +0.01304] | [-0.00763, +0.00242] | No |
| Live host | +0.002559 | 4/9 | [-0.01756, +0.02791] | [-0.01157, +0.01862] | [-0.01305, +0.01808] | [-0.00375, +0.00640] | No |
| Both teams | +0.015867 | 4/9 | [-0.01300, +0.05300] | [-0.00522, +0.03999] | [-0.00749, +0.04007] | [+0.00715, +0.02057] | No |

| Model | RMSE | MAE | Correct / decided | Brier | Log loss | AUC | Intercept | Slope | ECE |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Archived | 16.02476 | 12.70116 | 4885/6800 | 0.180022 | 0.532863 | 0.798413 | 0.062049 | 0.895604 | 2.35% |
| League | 16.02330 | 12.70548 | 4878/6796 | 0.180099 | 0.532966 | 0.798280 | 0.065290 | 0.895182 | 2.43% |
| Season host | 16.02266 | 12.70269 | 4889/6798 | 0.180198 | 0.533227 | 0.798076 | 0.065539 | 0.893096 | 2.31% |
| Live host | 16.02732 | 12.70933 | 4899/6797 | 0.180273 | 0.533416 | 0.797925 | 0.065989 | 0.892035 | 2.17% |
| Both teams | 16.04063 | 12.71329 | 4884/6799 | 0.180370 | 0.533747 | 0.797729 | 0.066017 | 0.890935 | 2.40% |

| Model | Δ MAE | Δ Brier | Δ log loss | Common picks | Gained / lost | Added / dropped |
| --- | --- | --- | --- | --- | --- | --- |
| League | 0.004319 [-0.000311, 0.009095] | 0.000077 [0.000002, 0.000160] | 0.000103 [-0.000085, 0.000302] | 6796 | 25/30 | 0/4 |
| Season host | 0.001537 [-0.006173, 0.008290] | 0.000176 [-0.000031, 0.000402] | 0.000364 [-0.000165, 0.000921] | 6798 | 55/50 | 0/2 |
| Live host | 0.008172 [-0.001118, 0.016778] | 0.000251 [0.000006, 0.000515] | 0.000553 [-0.000100, 0.001214] | 6797 | 65/49 | 0/3 |
| Both teams | 0.012132 [-0.001601, 0.026748] | 0.000348 [0.000046, 0.000668] | 0.000884 [0.000068, 0.001720] | 6799 | 72/72 | 0/1 |

### Paired RMSE changes by season and group

| Group | Games | Archived RMSE | Δ League | Δ Season host | Δ Live host | Δ Both teams |
| --- | --- | --- | --- | --- | --- | --- |
| 2017 | 776 | 16.13466 | +0.00862 | +0.04044 | +0.05111 | +0.08282 |
| 2018 | 772 | 16.43967 | -0.00071 | +0.00024 | -0.00537 | -0.00400 |
| 2019 | 774 | 15.86048 | +0.00455 | +0.00738 | +0.01688 | +0.05520 |
| 2020 | 534 | 16.66715 | -0.02490 | +0.00217 | +0.01412 | +0.03056 |
| 2021 | 770 | 16.10366 | -0.00067 | -0.00379 | +0.00074 | -0.01212 |
| 2022 | 776 | 15.88118 | +0.00912 | +0.00461 | +0.01047 | +0.00197 |
| 2023 | 792 | 15.94848 | +0.00575 | -0.00810 | -0.00731 | +0.03329 |
| 2024 | 798 | 15.91930 | -0.00660 | -0.03640 | -0.02629 | -0.01962 |
| 2025 | 808 | 15.47159 | -0.01488 | -0.02359 | -0.02714 | -0.02049 |
| 2017–20 | 2856 | 16.24504 | -0.00144 | +0.01335 | +0.01951 | +0.04176 |
| 2021+ | 3944 | 15.86334 | -0.00149 | -0.01358 | -0.01002 | -0.00336 |
| Omit 2020–21 | 5496 | 15.94984 | +0.00080 | -0.00230 | +0.00164 | +0.01833 |
| Early | 1192 | 16.45664 | +0.00375 | +0.01590 | +0.01384 | +0.01891 |
| Middle | 2329 | 15.89411 | -0.00498 | -0.00837 | -0.00301 | +0.02546 |
| Late | 3279 | 15.95793 | -0.00093 | -0.00442 | +0.00227 | +0.00794 |
| 0–1 prior games | 1345 | 16.51002 | +0.00158 | +0.02262 | +0.02114 | +0.03530 |
| 2+ prior games | 5455 | 15.90284 | -0.00224 | -0.00844 | -0.00220 | +0.01089 |
| Non-neutral | 6267 | 15.99575 | -0.00159 | -0.00229 | +0.00278 | +0.01725 |
| Home favorite | 3832 | 15.79686 | -0.00513 | -0.00654 | -0.00114 | +0.00792 |
| Road favorite | 2435 | 16.30384 | +0.00380 | +0.00420 | +0.00877 | +0.03146 |
| Neutral | 533 | 16.36200 | +0.00000 | +0.00000 | +0.00000 | +0.00000 |
| Large mismatch | 771 | 15.95891 | -0.01652 | -0.00776 | +0.00900 | +0.02343 |
| Other margins | 6029 | 16.03317 | +0.00045 | -0.00138 | +0.00174 | +0.01490 |
| Conference | 4716 | 15.78654 | -0.00202 | -0.00361 | +0.00174 | +0.01592 |
| Nonconference | 1619 | 16.63275 | +0.00153 | +0.01150 | +0.01093 | +0.02468 |
| Regular subset | 6044 | 15.97576 | -0.00184 | -0.00164 | +0.00401 | +0.01769 |
| Postseason flag | 436 | 16.99322 | -0.00886 | -0.00919 | -0.00959 | -0.00991 |
| Phase uncertain | 320 | 15.58337 | +0.01672 | -0.00050 | -0.00753 | +0.01879 |
| Independent involved | 465 | 16.26410 | -0.00667 | -0.03572 | -0.01922 | -0.01603 |
| Earlier reverse fixture | 12 | 13.03248 | -0.13340 | -0.32119 | -0.32327 | -0.14998 |
| Non-neutral conference, smaller margins | 4202 | 15.77785 | -0.00035 | -0.00457 | -0.00083 | +0.01380 |

<details><summary>Annual scores on identical games</summary>

| Year | Method | RMSE | MAE | Picks | Brier | Log loss |
| --- | --- | --- | --- | --- | --- | --- |
| 2017 | Archived | 16.13466 | 12.72559 | 565/776 | 0.173296 | 0.513991 |
| 2017 | League | 16.14328 | 12.72530 | 564/775 | 0.173257 | 0.513959 |
| 2017 | Season host | 16.17509 | 12.73197 | 566/776 | 0.173935 | 0.515580 |
| 2017 | Live host | 16.18577 | 12.74659 | 565/775 | 0.174119 | 0.516073 |
| 2017 | Both teams | 16.21748 | 12.76497 | 563/776 | 0.174123 | 0.516244 |
| 2018 | Archived | 16.43967 | 12.92166 | 566/772 | 0.170663 | 0.508323 |
| 2018 | League | 16.43896 | 12.92315 | 564/772 | 0.170719 | 0.508480 |
| 2018 | Season host | 16.43990 | 12.93777 | 567/772 | 0.170495 | 0.508176 |
| 2018 | Live host | 16.43429 | 12.93886 | 570/772 | 0.170595 | 0.508298 |
| 2018 | Both teams | 16.43566 | 12.94356 | 568/772 | 0.170732 | 0.508326 |
| 2019 | Archived | 15.86048 | 12.50514 | 577/774 | 0.167072 | 0.500631 |
| 2019 | League | 15.86504 | 12.51006 | 578/774 | 0.166987 | 0.500382 |
| 2019 | Season host | 15.86786 | 12.50276 | 583/774 | 0.167128 | 0.500696 |
| 2019 | Live host | 15.87736 | 12.51963 | 582/774 | 0.167156 | 0.500585 |
| 2019 | Both teams | 15.91568 | 12.54727 | 578/774 | 0.167593 | 0.501950 |
| 2020 | Archived | 16.66715 | 13.30792 | 386/534 | 0.186652 | 0.553805 |
| 2020 | League | 16.64225 | 13.29685 | 386/534 | 0.186822 | 0.554073 |
| 2020 | Season host | 16.66932 | 13.31515 | 384/534 | 0.187023 | 0.554926 |
| 2020 | Live host | 16.68127 | 13.33384 | 383/534 | 0.187030 | 0.554873 |
| 2020 | Both teams | 16.69771 | 13.34833 | 383/534 | 0.187456 | 0.555950 |
| 2021 | Archived | 16.10366 | 13.11534 | 534/770 | 0.185191 | 0.546810 |
| 2021 | League | 16.10299 | 13.13135 | 532/769 | 0.185483 | 0.547334 |
| 2021 | Season host | 16.09987 | 13.12192 | 534/770 | 0.185862 | 0.548292 |
| 2021 | Live host | 16.10440 | 13.13516 | 535/770 | 0.186075 | 0.548739 |
| 2021 | Both teams | 16.09154 | 13.12021 | 533/770 | 0.185165 | 0.546628 |
| 2022 | Archived | 15.88118 | 12.50465 | 530/776 | 0.196659 | 0.574313 |
| 2022 | League | 15.89030 | 12.52097 | 532/776 | 0.196895 | 0.574829 |
| 2022 | Season host | 15.88579 | 12.51101 | 527/776 | 0.196694 | 0.574162 |
| 2022 | Live host | 15.89165 | 12.50870 | 529/776 | 0.196921 | 0.574835 |
| 2022 | Both teams | 15.88316 | 12.48360 | 526/776 | 0.196271 | 0.573350 |
| 2023 | Archived | 15.94848 | 12.65504 | 579/792 | 0.177256 | 0.529824 |
| 2023 | League | 15.95423 | 12.65678 | 579/792 | 0.177347 | 0.530083 |
| 2023 | Season host | 15.94037 | 12.64101 | 577/791 | 0.177664 | 0.530513 |
| 2023 | Live host | 15.94116 | 12.64260 | 582/792 | 0.177606 | 0.530419 |
| 2023 | Both teams | 15.98177 | 12.65883 | 579/792 | 0.178376 | 0.532484 |
| 2024 | Archived | 15.91930 | 12.63272 | 567/798 | 0.187432 | 0.548812 |
| 2024 | League | 15.91270 | 12.63333 | 564/796 | 0.187414 | 0.548651 |
| 2024 | Season host | 15.88290 | 12.61381 | 569/798 | 0.187278 | 0.548796 |
| 2024 | Live host | 15.89300 | 12.61741 | 570/796 | 0.187375 | 0.549223 |
| 2024 | Both teams | 15.89968 | 12.63005 | 571/798 | 0.187858 | 0.550348 |
| 2025 | Archived | 15.47159 | 12.16059 | 581/808 | 0.177937 | 0.525599 |
| 2025 | League | 15.45671 | 12.16516 | 579/808 | 0.177958 | 0.525318 |
| 2025 | Season host | 15.44800 | 12.16955 | 582/807 | 0.177747 | 0.524547 |
| 2025 | Live host | 15.44445 | 12.16631 | 583/808 | 0.177615 | 0.524288 |
| 2025 | Both teams | 15.45110 | 12.15139 | 583/807 | 0.177855 | 0.525162 |

</details>

## Basketball

The independent calculation matched 217,288 lines on 54,322 games. The result perturbation preserved all 38,375 lines before release and changed 3,996 subsequent non-neutral host terms that year.

Of 47,819 non-neutral games, 47,800 had prior home and road history for the host and 47,736 for both teams. Median host support was 61.9 effective games on the less common side.

| Method | Moved vs archived | Moved vs league | Mean absolute change | 95th percentile | Max |
| --- | --- | --- | --- | --- | --- |
| League | 46421 | 0 | 0.098 | 0.26 | 0.33 |
| Season host | 47350 | 47095 | 0.367 | 0.89 | 1.99 |
| Live host | 47436 | 47382 | 0.378 | 0.91 | 1.96 |
| Both teams | 47567 | 47556 | 0.552 | 1.33 | 2.93 |

### Registered comparisons

| Candidate | Reference | Δ RMSE | Better years | Exact family 95% | Drawn family 95% | Season 95% | Week 95% | Omit one year |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| League | Archived | +0.001477 | 0/10 | [+0.00095, +0.00216] | [+0.00096, +0.00214] | [+0.00109, +0.00191] | [+0.00019, +0.00281] | [+0.00132, +0.00156] |
| Season host | Archived | +0.006766 | 1/10 | [+0.00116, +0.01287] | [+0.00118, +0.01289] | [+0.00298, +0.01076] | [+0.00273, +0.01076] | [+0.00529, +0.00798] |
| Season host | League | +0.005290 | 1/10 | [-0.00017, +0.01138] | [-0.00013, +0.01145] | [+0.00161, +0.00923] | [+0.00148, +0.00908] | [+0.00377, +0.00649] |
| Live host | Archived | +0.006166 | 2/10 | [-0.00103, +0.01318] | [-0.00096, +0.01318] | [+0.00152, +0.01081] | [+0.00209, +0.01024] | [+0.00446, +0.00788] |
| Live host | League | +0.004689 | 2/10 | [-0.00237, +0.01173] | [-0.00232, +0.01176] | [+0.00012, +0.00930] | [+0.00084, +0.00857] | [+0.00294, +0.00638] |
| Live host | Season host | -0.000600 | 6/10 | [-0.00267, +0.00127] | [-0.00266, +0.00125] | [-0.00193, +0.00066] | [-0.00177, +0.00056] | [-0.00100, -0.00010] |
| Both teams | Archived | +0.015008 | 1/10 | [+0.00651, +0.02164] | [+0.00656, +0.02170] | [+0.00955, +0.01981] | [+0.00904, +0.02108] | [+0.01388, +0.01698] |
| Both teams | League | +0.013532 | 1/10 | [+0.00519, +0.02020] | [+0.00528, +0.02021] | [+0.00817, +0.01830] | [+0.00777, +0.01945] | [+0.01237, +0.01548] |
| Both teams | Live host | +0.008842 | 0/10 | [+0.00519, +0.01398] | [+0.00520, +0.01394] | [+0.00621, +0.01204] | [+0.00510, +0.01253] | [+0.00758, +0.00943] |

The unshrunk team signal has 3,536 adjacent team-year pairs. Its pooled correlation is +0.0112. After centering each season it is +0.0138, 95% [-0.0221, +0.0469]. Dropping both transitions involving any one year gives [+0.0041, +0.0228].

### Additional diagnostics

| Method | Shared picks | Net correct | Δ accuracy (pp) | Season 95% (pp) | Week 95% (pp) | Eight comparisons 95% (pp) |
| --- | --- | --- | --- | --- | --- | --- |
| League | 54274 | +6 | +0.011 | [-0.045, +0.066] | [-0.035, +0.058] | [-0.067, +0.087] |
| Season host | 54259 | -50 | -0.092 | [-0.172, +0.000] | [-0.183, -0.008] | [-0.196, +0.039] |
| Live host | 54270 | -17 | -0.031 | [-0.121, +0.058] | [-0.131, +0.062] | [-0.154, +0.091] |
| Both teams | 54271 | -55 | -0.101 | [-0.245, +0.057] | [-0.227, +0.017] | [-0.288, +0.121] |

| Target year | Signal correlation | Net League | Net Season host | Net Live host | Net Both teams |
| --- | --- | --- | --- | --- | --- |
| 2017 | +0.0724 | -1 | -13 | -12 | -14 |
| 2018 | -0.0649 | +5 | -4 | -5 | -21 |
| 2019 | +0.0568 | +4 | -14 | +0 | +4 |
| 2020 | +0.0575 | -9 | -9 | -6 | -5 |
| 2021 | -0.0795 | +1 | -7 | -5 | -15 |
| 2022 | +0.0498 | -2 | +3 | +8 | +18 |
| 2023 | -0.0373 | +2 | +12 | +6 | +17 |
| 2024 | +0.0726 | -2 | -1 | +11 | -10 |
| 2025 | +0.0288 | +10 | -7 | +0 | -15 |
| 2026 | -0.0046 | -2 | -10 | -14 | -14 |

| Team role | Team appearances | Error slope | Season 95% |
| --- | --- | --- | --- |
| Home | 47800 | +0.2107 | [-0.0939, +0.5131] |
| Road | 47755 | -0.0551 | [-0.2237, +0.1440] |
| Neutral | 12993 | +0.6409 | [+0.3587, +0.9575] |

| Method | Mean squared change | Twice mean error × change | Δ MSE |
| --- | --- | --- | --- |
| League | 0.01299 | -0.02070 | +0.03368 |
| Season host | 0.18478 | +0.03039 | +0.15439 |
| Live host | 0.19535 | +0.05466 | +0.14069 |
| Both teams | 0.41524 | +0.07267 | +0.34257 |

Maximum possible RMSE reduction from fixed linear combinations of these changes with hindsight on these games is **0.000864 points**.

### Scores versus archived CORS

| Candidate | Δ RMSE | Better years | Family 95% | Season 95% | Week 95% | Omit one year | Advance? |
| --- | --- | --- | --- | --- | --- | --- | --- |
| League | +0.001477 | 0/10 | [+0.00096, +0.00214] | [+0.00109, +0.00191] | [+0.00019, +0.00281] | [+0.00132, +0.00156] | No |
| Season host | +0.006766 | 1/10 | [+0.00118, +0.01289] | [+0.00298, +0.01076] | [+0.00273, +0.01076] | [+0.00529, +0.00798] | No |
| Live host | +0.006166 | 2/10 | [-0.00096, +0.01318] | [+0.00152, +0.01081] | [+0.00209, +0.01024] | [+0.00446, +0.00788] | No |
| Both teams | +0.015008 | 1/10 | [+0.00656, +0.02170] | [+0.00955, +0.01981] | [+0.00904, +0.02108] | [+0.01388, +0.01698] | No |

| Model | RMSE | MAE | Correct / decided | Brier | Log loss | AUC | Intercept | Slope | ECE |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Archived | 11.40538 | 8.97471 | 39382/54292 | 0.179269 | 0.530488 | 0.779760 | 0.003694 | 0.978843 | 0.67% |
| League | 11.40686 | 8.97657 | 39385/54299 | 0.179319 | 0.530633 | 0.779644 | -0.006374 | 0.976863 | 0.73% |
| Season host | 11.41215 | 8.98105 | 39327/54285 | 0.179508 | 0.531128 | 0.779199 | -0.000684 | 0.965762 | 0.82% |
| Live host | 11.41155 | 8.98046 | 39367/54296 | 0.179528 | 0.531173 | 0.779165 | -0.000672 | 0.965476 | 0.86% |
| Both teams | 11.42039 | 8.98607 | 39334/54297 | 0.179712 | 0.531624 | 0.778735 | 0.001031 | 0.963660 | 0.86% |

| Model | Δ MAE | Δ Brier | Δ log loss | Common picks | Gained / lost | Added / dropped |
| --- | --- | --- | --- | --- | --- | --- |
| League | 0.001854 [0.001156, 0.002515] | 0.000051 [0.000018, 0.000087] | 0.000145 [0.000066, 0.000236] | 54274 | 87/81 | 25/18 |
| Season host | 0.006336 [0.002979, 0.009773] | 0.000239 [0.000140, 0.000332] | 0.000639 [0.000400, 0.000868] | 54259 | 317/367 | 26/33 |
| Live host | 0.005748 [0.001377, 0.010024] | 0.000259 [0.000133, 0.000377] | 0.000685 [0.000384, 0.000975] | 54270 | 340/357 | 26/22 |
| Both teams | 0.011362 [0.007522, 0.014785] | 0.000443 [0.000258, 0.000636] | 0.001135 [0.000679, 0.001603] | 54271 | 533/588 | 26/21 |

### Paired RMSE changes by season and group

| Group | Games | Archived RMSE | Δ League | Δ Season host | Δ Live host | Δ Both teams |
| --- | --- | --- | --- | --- | --- | --- |
| 2017 | 5520 | 11.17040 | +0.00110 | +0.00885 | +0.00637 | +0.01563 |
| 2018 | 5501 | 11.27952 | +0.00091 | +0.00382 | +0.00313 | +0.02330 |
| 2019 | 5597 | 11.36433 | +0.00100 | +0.00590 | +0.00882 | +0.01319 |
| 2020 | 5328 | 11.33961 | +0.00069 | +0.00073 | -0.00017 | +0.00370 |
| 2021 | 3944 | 11.76729 | +0.00124 | +0.00659 | +0.00597 | +0.01814 |
| 2022 | 5475 | 11.16894 | +0.00237 | +0.00322 | +0.00387 | +0.01231 |
| 2023 | 5715 | 11.40604 | +0.00116 | +0.01933 | +0.02069 | +0.02457 |
| 2024 | 5726 | 11.38035 | +0.00132 | -0.00359 | -0.00841 | -0.00177 |
| 2025 | 5764 | 11.55503 | +0.00201 | +0.00960 | +0.00996 | +0.02241 |
| 2026 | 5752 | 11.68932 | +0.00278 | +0.01221 | +0.01047 | +0.01861 |
| 2017–20 | 21946 | 11.28854 | +0.00093 | +0.00485 | +0.00459 | +0.01402 |
| 2021+ | 32376 | 11.48391 | +0.00184 | +0.00804 | +0.00722 | +0.01567 |
| Omit 2020–21 | 45050 | 11.38093 | +0.00159 | +0.00749 | +0.00693 | +0.01606 |
| Early | 14764 | 12.09397 | -0.00203 | -0.00059 | -0.00205 | +0.00525 |
| Middle | 22492 | 11.24827 | +0.00465 | +0.01156 | +0.01228 | +0.02114 |
| Late | 17066 | 10.98978 | +0.00054 | +0.00732 | +0.00575 | +0.01605 |
| 0–1 prior games | 5189 | 12.56363 | -0.00125 | -0.01542 | -0.01629 | -0.01032 |
| 2+ prior games | 49133 | 11.27612 | +0.00180 | +0.00938 | +0.00881 | +0.01799 |
| Non-neutral | 47819 | 11.39087 | +0.00168 | +0.00770 | +0.00701 | +0.01707 |
| Home favorite | 34943 | 11.43073 | +0.00138 | +0.00503 | +0.00345 | +0.00980 |
| Road favorite | 12850 | 11.28353 | +0.00241 | +0.01510 | +0.01682 | +0.03743 |
| Neutral | 6503 | 11.51158 | +0.00000 | +0.00000 | +0.00000 | +0.00000 |
| Large mismatch | 5353 | 12.53562 | -0.00945 | -0.02537 | -0.02814 | -0.01643 |
| Other margins | 48969 | 11.27497 | +0.00281 | +0.01067 | +0.01033 | +0.01883 |
| Conference | 34398 | 11.08077 | +0.00442 | +0.01146 | +0.01142 | +0.02309 |
| Nonconference | 19924 | 11.94507 | -0.00324 | -0.00075 | -0.00225 | +0.00207 |
| Regular subset | 37256 | 11.59079 | +0.00189 | +0.00653 | +0.00635 | +0.01456 |
| Postseason flag | 533 | 11.57043 | +0.00000 | +0.00000 | +0.00000 | +0.00000 |
| Phase uncertain | 16533 | 10.97055 | +0.00056 | +0.00757 | +0.00595 | +0.01660 |
| Earlier reverse fixture | 12791 | 10.99486 | +0.00171 | +0.00800 | +0.00722 | +0.01799 |
| Non-neutral conference, smaller margins | 30617 | 11.05337 | +0.00466 | +0.01262 | +0.01263 | +0.02415 |

<details><summary>Annual scores on identical games</summary>

| Year | Method | RMSE | MAE | Picks | Brier | Log loss |
| --- | --- | --- | --- | --- | --- | --- |
| 2017 | Archived | 11.17040 | 8.73128 | 4035/5517 | 0.175202 | 0.520848 |
| 2017 | League | 11.17151 | 8.73264 | 4034/5518 | 0.175252 | 0.520990 |
| 2017 | Season host | 11.17925 | 8.74102 | 4021/5513 | 0.175510 | 0.521646 |
| 2017 | Live host | 11.17677 | 8.74105 | 4024/5516 | 0.175543 | 0.521730 |
| 2017 | Both teams | 11.18603 | 8.74571 | 4021/5516 | 0.175703 | 0.522144 |
| 2018 | Archived | 11.27952 | 8.87839 | 4075/5499 | 0.174441 | 0.519419 |
| 2018 | League | 11.28043 | 8.87999 | 4080/5499 | 0.174404 | 0.519367 |
| 2018 | Season host | 11.28334 | 8.88156 | 4071/5496 | 0.174599 | 0.519852 |
| 2018 | Live host | 11.28265 | 8.88057 | 4069/5497 | 0.174585 | 0.519800 |
| 2018 | Both teams | 11.30282 | 8.89340 | 4054/5498 | 0.174986 | 0.520829 |
| 2019 | Archived | 11.36433 | 8.94618 | 4076/5596 | 0.177527 | 0.525633 |
| 2019 | League | 11.36533 | 8.94833 | 4076/5592 | 0.177554 | 0.525705 |
| 2019 | Season host | 11.37022 | 8.95715 | 4061/5594 | 0.177797 | 0.526221 |
| 2019 | Live host | 11.37314 | 8.96071 | 4076/5597 | 0.177893 | 0.526455 |
| 2019 | Both teams | 11.37752 | 8.96292 | 4081/5597 | 0.177948 | 0.526602 |
| 2020 | Archived | 11.33961 | 8.89601 | 3879/5328 | 0.177654 | 0.527393 |
| 2020 | League | 11.34030 | 8.89759 | 3870/5328 | 0.177657 | 0.527400 |
| 2020 | Season host | 11.34034 | 8.89863 | 3869/5325 | 0.177613 | 0.527284 |
| 2020 | Live host | 11.33944 | 8.89547 | 3873/5326 | 0.177631 | 0.527313 |
| 2020 | Both teams | 11.34331 | 8.89793 | 3874/5325 | 0.177738 | 0.527560 |
| 2021 | Archived | 11.76729 | 9.28586 | 2795/3941 | 0.187366 | 0.548133 |
| 2021 | League | 11.76852 | 9.28590 | 2796/3943 | 0.187400 | 0.548235 |
| 2021 | Season host | 11.77388 | 9.28699 | 2788/3943 | 0.187662 | 0.548885 |
| 2021 | Live host | 11.77326 | 9.28478 | 2791/3944 | 0.187681 | 0.548923 |
| 2021 | Both teams | 11.78543 | 9.29273 | 2780/3941 | 0.187843 | 0.549095 |
| 2022 | Archived | 11.16894 | 8.76323 | 3993/5472 | 0.178123 | 0.528465 |
| 2022 | League | 11.17132 | 8.76551 | 3990/5472 | 0.178210 | 0.528675 |
| 2022 | Season host | 11.17217 | 8.76525 | 3994/5470 | 0.178297 | 0.528940 |
| 2022 | Live host | 11.17282 | 8.76565 | 4000/5471 | 0.178281 | 0.528896 |
| 2022 | Both teams | 11.18125 | 8.76970 | 4011/5471 | 0.178483 | 0.529480 |
| 2023 | Archived | 11.40604 | 9.04378 | 4083/5707 | 0.185520 | 0.547738 |
| 2023 | League | 11.40720 | 9.04597 | 4087/5710 | 0.185550 | 0.547855 |
| 2023 | Season host | 11.42537 | 9.05980 | 4097/5713 | 0.185944 | 0.548949 |
| 2023 | Live host | 11.42673 | 9.06019 | 4091/5709 | 0.186006 | 0.549118 |
| 2023 | Both teams | 11.43061 | 9.05993 | 4104/5712 | 0.186012 | 0.549242 |
| 2024 | Archived | 11.38035 | 9.02187 | 4128/5726 | 0.181699 | 0.538273 |
| 2024 | League | 11.38167 | 9.02184 | 4123/5723 | 0.181738 | 0.538397 |
| 2024 | Season host | 11.37676 | 9.02001 | 4125/5721 | 0.181708 | 0.538529 |
| 2024 | Live host | 11.37194 | 9.01601 | 4137/5724 | 0.181611 | 0.538262 |
| 2024 | Both teams | 11.37858 | 9.02384 | 4117/5724 | 0.181614 | 0.538173 |
| 2025 | Archived | 11.55503 | 9.03439 | 4184/5758 | 0.177556 | 0.524545 |
| 2025 | League | 11.55703 | 9.03744 | 4194/5762 | 0.177641 | 0.524774 |
| 2025 | Season host | 11.56463 | 9.04004 | 4179/5761 | 0.177952 | 0.525507 |
| 2025 | Live host | 11.56499 | 9.04006 | 4187/5763 | 0.178055 | 0.525772 |
| 2025 | Both teams | 11.57743 | 9.04952 | 4172/5764 | 0.178647 | 0.527215 |
| 2026 | Archived | 11.68932 | 9.21368 | 4134/5748 | 0.179604 | 0.528813 |
| 2026 | League | 11.69210 | 9.21740 | 4135/5752 | 0.179779 | 0.529278 |
| 2026 | Season host | 11.70153 | 9.22561 | 4122/5749 | 0.179997 | 0.529810 |
| 2026 | Live host | 11.69979 | 9.22515 | 4119/5749 | 0.179987 | 0.529804 |
| 2026 | Both teams | 11.70793 | 9.23069 | 4120/5749 | 0.180133 | 0.530148 |

</details>

## Reproduction identifiers

Research source, conversion and lockfile SHA-256 `92356f007aea5b8e177efe672dea40d09e53c3e569fea1e32abb8f6d82ab0e48`

| Sport | Archive SHA-256 | All fold parameters SHA-256 |
| --- | --- | --- |
| CFB | dc6debf26bb7bef73ad7ac915a35b4134e233c84754a1070088e0ff7336b2db1 | 0c737aad82e6ea237da35c6ba5e748ba1783ac74ca6d1e8f6f92eca96fd34dfe |
| CBB | 9b3e435edb833db512a98d7294ef98969326ae5761281562e7d34688c730c57d | 366076adc2fb1613f9dd8d261e6fc427210d0d5535f653567243b83574c38bbf |

Additional archive and model helpers SHA-256 `7808509b48a08db38116c2d24cc78526ff0ea7753ef7f51f148e447d89b9e844`
