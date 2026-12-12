# Do independent ratings improve CORS forecasts?

**Keep the existing ratings and forecasts.** Neither a win-only Elo nor a regularized point rating improved pooled forecast accuracy over CORS v1.1.0. A fitted blend had no effect in football. In basketball its RMSE gain was 0.0023 points, about one ninth of the [registered minimum](https://github.com/arkar16/sportsrank/issues/315). No recipe advances.

![Independent rating and blend errors relative to CORS](2026-12-independent-forecasts.png)

## What the comparisons tell us

- **Keep the scores in the model.** The win-only model lost ground in every season. With much less information about the size of a win, Elo's RMSE penalty in large mismatches exceeded six points in football and three in basketball. This comparison does not isolate the effect of margin alone. The priors, home adjustments, coverage and update rules differ too.
- **Retain Ridge for research.** It recovered much of that difference, but lagged CORS in eight of nine football seasons and all ten basketball seasons. Ridge lost the most ground early. Both independent ratings also made fewer correct winner selections and had lower accuracy when predicting from pregame rating order alone. These results apply to these specifications and team pools.
- **Reject this blend.** In football the earlier seasons consistently assigned zero weight to Ridge. In basketball the weight ranged from 16.5% to 21.8%. On common decisions the blend gained 17 net picks. Its RMSE deteriorated slightly through 2020 and improved slightly thereafter. It did worse when either team had at most one prior result, the very group where the [Form correction](2026-12-forecast-margins.md) helped. Form beat the blend by 0.0147 points overall.
- **Disagreement offers little guidance on its own.** When CORS and Ridge picked opposite winners, CORS won 205 of 402 football decisions and 1,523 of 2,879 basketball decisions. On the 473 basketball games where the lines differed by at least 5.5 points, the blend reduced RMSE by 0.135. Those games made up less than 1% of the panel. Favorite calibration intervals in that group include zero, and in football even broad agreement left a substantial gap. Treat these cuts as descriptive. They cannot justify a new switching rule.

## Experiment ledger

This [third study](https://github.com/arkar16/sportsrank/issues/315) uses the [same archive hashes, CORS source, game clocks, exclusions and coverage](2026-12-forecast-calibration.md#cohort-and-interpretation) and the [paired margin scoring](2026-12-forecast-margins.md#experiment-ledger) from [#316](https://github.com/arkar16/sportsrank/pull/316). These are previously examined reconstructions. They do not establish what users received on a given date.

Start in 2008 with zero ratings. Only eligible FBS or D-I pairs supply scores. The two independent forecasts use game ID, sides, season, checkpoint, release, site and earlier eligible results. No archived line, ranking, conference, market, phase or future roster enters either rating. Add 3 football or 3.5 basketball points to the home side on non-neutral sites. Process all results eligible at a checkpoint before making its forecasts. Release delayed games as specified in the panel and finish outstanding releases before starting next season. Teams absent the previous year start at zero.

| Forecast | Recipe fixed before grading |
| --- | --- |
| Elo | Carry 70% of the last final rating. With unrounded home margin m and SD 15 or 11, save q = logistic(m × π / (SD × √3)). At release add 0.2 × SD × (win − q) to home and subtract it from away. |
| Ridge | Center ratings on 80% of last season's final estimates. Minimize the sum of squared margin errors after accounting for site plus four times squared distance from those priors. Solve only over teams in released results. |
| Blend | For each target season fit a single least-squares coefficient of actual minus CORS on Ridge minus CORS from 2010 through the previous year. Clip to [0, 1], with zero for no variation away from CORS. Add this fraction of Ridge minus CORS to the original line. |

Report margins and rating gaps at hundredths, half away from zero. Remove numerical noise within 5×10⁻¹² points of an exact half-cent. Keep unrounded ratings internally and blend the rounded Ridge line. Use the same t(14) odds for every method, including Elo. Ranking order uses the higher pregame rating without the venue increment, with ties omitted. Blend is forecast-only. No game credit changes.

Score 2017–25 football and 2017–26 basketball, one game one vote. Negative changes favor the candidate. Require RMSE improvement of at least 0.020 points, a negative upper bound after Bonferroni adjustment for six comparisons, lower RMSE in at least two thirds of seasons and no worse MAE or log loss. Compare 50,000 paired season draws and 4,000 paired week draws within seasons, seed 311312. Other intervals are descriptive, conditional on fixed forecasts. The disagreement and Form comparisons were registered after the primary results. Same and opposite picks exclude either line at zero. Far apart includes absolute differences of at least half a sport SD regardless of pick. The two splits overlap. Home error is actual minus CORS. Favorite gaps are observed minus predicted percentage points.

## Verification and reproduction

The in-memory check flips the first 2024 Week 3 outcome, reverses input order and verifies all earlier lines and all blend weights through 2024. An independent calculation using sequential inverse updates, the hyperbolic tangent identity for Elo, decimal rounding and a separate least-squares fit reproduced all 115,207 games' lines and rating gaps, plus the blend. Exact rational arithmetic resolved three half-cent cases in 2008 basketball. The ledger hashes each sport's ordered game IDs and four independent outputs in hundredths along with the annual blend weights.

With the [private archives and locked environment](2026-12-forecast-calibration.md#reproduce-offline), run the commands below. Omit `--check` to refresh the computed section or use `--json` for aggregate diagnostics. One single-threaded integrated WSL run used 16.1 CPU seconds of user time and 375,080 KiB peak resident memory. The separate numerical check used 25.3 seconds and 366,996 KiB. No cloud submissions for this study.

```sh
uv run --locked python -m unittest tests.test_independent_forecasts
uv run --locked python -m scripts.forecast_research.benchmark_report --check
```

<!-- computed -->
## Football

Reversing the result and input order preserved 11,952 forecasts through the last ineligible checkpoint, including development. Within 2024, 133 later Elo and 260 later Ridge lines changed.

| Higher pregame rating | Correct | Decided | Accuracy |
| --- | --- | --- | --- |
| Archived | 4872 | 6797 | 71.68% |
| Elo | 4656 | 6797 | 68.50% |
| Ridge | 4821 | 6796 | 70.94% |

| Target season | Ridge weight |
| --- | --- |
| 2017 | 0.000000 |
| 2018 | 0.000000 |
| 2019 | 0.000000 |
| 2020 | 0.000000 |
| 2021 | 0.000000 |
| 2022 | 0.000000 |
| 2023 | 0.000000 |
| 2024 | 0.000000 |
| 2025 | 0.000000 |

| Candidate | Δ RMSE | Better years | Family 95% | Season 95% | Week 95% | Omit one year | Advance? |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Elo | +1.690112 | 0/9 | [+1.43127, +1.95042] | [+1.49462, +1.88469] | [+1.46480, +1.92628] | [+1.62791, +1.74010] | No |
| Ridge | +0.248989 | 1/9 | [+0.13290, +0.33176] | [+0.16730, +0.31431] | [+0.16958, +0.33346] | [+0.23386, +0.27774] | No |
| Blend | +0.000000 | 0/9 | [+0.00000, +0.00000] | [+0.00000, +0.00000] | [+0.00000, +0.00000] | [+0.00000, +0.00000] | No |

| Model | RMSE | MAE | Correct / decided | Brier | Log loss | AUC | Intercept | Slope | ECE |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Archived | 16.02476 | 12.70116 | 4885/6800 | 0.180022 | 0.532863 | 0.798413 | 0.062049 | 0.895604 | 2.35% |
| Elo | 17.71488 | 13.96943 | 4680/6797 | 0.196258 | 0.574710 | 0.756635 | -0.067062 | 1.242915 | 2.78% |
| Ridge | 16.27375 | 12.89341 | 4875/6796 | 0.182351 | 0.538868 | 0.791681 | -0.001698 | 0.950164 | 1.30% |
| Blend | 16.02476 | 12.70116 | 4885/6800 | 0.180022 | 0.532863 | 0.798413 | 0.062049 | 0.895604 | 2.35% |

| Model | Δ MAE | Δ Brier | Δ log loss | Common picks | Gained / lost | Added / dropped |
| --- | --- | --- | --- | --- | --- | --- |
| Elo | 1.268269 [1.073151, 1.453877] | 0.016236 [0.013560, 0.019129] | 0.041847 [0.034777, 0.049244] | 6797 | 471/673 | 0/3 |
| Ridge | 0.192249 [0.124318, 0.252030] | 0.002329 [0.001261, 0.003375] | 0.006004 [0.003458, 0.008352] | 6796 | 197/205 | 0/4 |
| Blend | 0.000000 [0.000000, 0.000000] | 0.000000 [0.000000, 0.000000] | 0.000000 [0.000000, 0.000000] | 6800 | 0/0 | 0/0 |

### Paired RMSE changes by season and group

| Group | Games | Archived RMSE | Δ Elo | Δ Ridge | Δ Blend |
| --- | --- | --- | --- | --- | --- |
| 2017 | 776 | 16.13466 | +2.06448 | +0.35584 | +0.00000 |
| 2018 | 772 | 16.43967 | +1.54050 | +0.15860 | +0.00000 |
| 2019 | 774 | 15.86048 | +2.17209 | +0.36763 | +0.00000 |
| 2020 | 534 | 16.66715 | +1.11744 | -0.07772 | +0.00000 |
| 2021 | 770 | 16.10366 | +1.53203 | +0.33824 | +0.00000 |
| 2022 | 776 | 15.88118 | +1.51600 | +0.29123 | +0.00000 |
| 2023 | 792 | 15.94848 | +1.41254 | +0.15937 | +0.00000 |
| 2024 | 798 | 15.91930 | +1.73767 | +0.26489 | +0.00000 |
| 2025 | 808 | 15.47159 | +1.93880 | +0.29040 | +0.00000 |
| 2017–20 | 2856 | 16.24504 | +1.77280 | +0.22268 | +0.00000 |
| 2021+ | 3944 | 15.86334 | +1.62887 | +0.26850 | +0.00000 |
| Omit 2020–21 | 5496 | 15.94984 | +1.76932 | +0.26917 | +0.00000 |
| Early | 1192 | 16.45664 | +3.65274 | +0.92315 | +0.00000 |
| Middle | 2329 | 15.89411 | +1.18714 | +0.08142 | +0.00000 |
| Late | 3279 | 15.95793 | +1.26275 | +0.10865 | +0.00000 |
| 0–1 prior games | 1345 | 16.51002 | +3.21588 | +0.73849 | +0.00000 |
| 2+ prior games | 5455 | 15.90284 | +1.28006 | +0.12146 | +0.00000 |
| Non-neutral | 6267 | 15.99575 | +1.72650 | +0.25609 | +0.00000 |
| Home favorite | 3832 | 15.79686 | +1.94315 | +0.30713 | +0.00000 |
| Road favorite | 2435 | 16.30384 | +1.39044 | +0.17800 | +0.00000 |
| Neutral | 533 | 16.36200 | +1.26586 | +0.16716 | +0.00000 |
| Large mismatch | 771 | 15.95891 | +6.03486 | +0.72862 | +0.00000 |
| Other margins | 6029 | 16.03317 | +1.05743 | +0.18691 | +0.00000 |
| Conference | 4716 | 15.78654 | +1.07823 | +0.08470 | +0.00000 |
| Nonconference | 1619 | 16.63275 | +3.00661 | +0.58041 | +0.00000 |
| Regular subset | 6044 | 15.97576 | +1.73799 | +0.26460 | +0.00000 |
| Postseason flag | 436 | 16.99322 | +0.92271 | +0.10614 | +0.00000 |
| Phase uncertain | 320 | 15.58337 | +1.87527 | +0.15832 | +0.00000 |
| Independent involved | 465 | 16.26410 | +2.75325 | +0.66320 | +0.00000 |
| Same pick | 6394 | 16.05639 | +1.71933 | +0.22645 | +0.00000 |
| Opposite picks | 402 | 15.45039 | +1.20019 | +0.60422 | +0.00000 |
| Far apart | 144 | 15.61917 | +7.39914 | +3.16404 | +0.00000 |
| Closer lines | 6656 | 16.03342 | +1.54904 | +0.18174 | +0.00000 |

<details><summary>Annual scores on identical games</summary>

| Year | Method | RMSE | MAE | Picks | Brier | Log loss |
| --- | --- | --- | --- | --- | --- | --- |
| 2017 | Archived | 16.13466 | 12.72559 | 565/776 | 0.173296 | 0.513991 |
| 2017 | Elo | 18.19914 | 14.42443 | 523/775 | 0.198417 | 0.578793 |
| 2017 | Ridge | 16.49049 | 13.05262 | 563/775 | 0.177860 | 0.525963 |
| 2017 | Blend | 16.13466 | 12.72559 | 565/776 | 0.173296 | 0.513991 |
| 2018 | Archived | 16.43967 | 12.92166 | 566/772 | 0.170663 | 0.508323 |
| 2018 | Elo | 17.98016 | 14.31133 | 539/771 | 0.187035 | 0.552156 |
| 2018 | Ridge | 16.59826 | 13.07826 | 564/771 | 0.171113 | 0.510840 |
| 2018 | Blend | 16.43967 | 12.92166 | 566/772 | 0.170663 | 0.508323 |
| 2019 | Archived | 15.86048 | 12.50514 | 577/774 | 0.167072 | 0.500631 |
| 2019 | Elo | 18.03257 | 14.14260 | 561/773 | 0.183998 | 0.546419 |
| 2019 | Ridge | 16.22811 | 12.78934 | 570/774 | 0.171483 | 0.510367 |
| 2019 | Blend | 15.86048 | 12.50514 | 577/774 | 0.167072 | 0.500631 |
| 2020 | Archived | 16.66715 | 13.30792 | 386/534 | 0.186652 | 0.553805 |
| 2020 | Elo | 17.78459 | 14.06708 | 372/534 | 0.198899 | 0.582061 |
| 2020 | Ridge | 16.58943 | 13.26824 | 388/534 | 0.186585 | 0.551065 |
| 2020 | Blend | 16.66715 | 13.30792 | 386/534 | 0.186652 | 0.553805 |
| 2021 | Archived | 16.10366 | 13.11534 | 534/770 | 0.185191 | 0.546810 |
| 2021 | Elo | 17.63569 | 14.06175 | 537/770 | 0.195540 | 0.572984 |
| 2021 | Ridge | 16.44190 | 13.27223 | 549/770 | 0.186918 | 0.553596 |
| 2021 | Blend | 16.10366 | 13.11534 | 534/770 | 0.185191 | 0.546810 |
| 2022 | Archived | 15.88118 | 12.50465 | 530/776 | 0.196659 | 0.574313 |
| 2022 | Elo | 17.39718 | 13.57599 | 512/776 | 0.209132 | 0.605946 |
| 2022 | Ridge | 16.17242 | 12.74271 | 534/776 | 0.199050 | 0.580649 |
| 2022 | Blend | 15.88118 | 12.50465 | 530/776 | 0.196659 | 0.574313 |
| 2023 | Archived | 15.94848 | 12.65504 | 579/792 | 0.177256 | 0.529824 |
| 2023 | Elo | 17.36101 | 13.63229 | 555/792 | 0.194762 | 0.573030 |
| 2023 | Ridge | 16.10784 | 12.73021 | 578/792 | 0.180040 | 0.536126 |
| 2023 | Blend | 15.94848 | 12.65504 | 579/792 | 0.177256 | 0.529824 |
| 2024 | Archived | 15.91930 | 12.63272 | 567/798 | 0.187432 | 0.548812 |
| 2024 | Elo | 17.65697 | 13.97247 | 518/798 | 0.207207 | 0.598285 |
| 2024 | Ridge | 16.18419 | 12.91929 | 540/797 | 0.191120 | 0.556938 |
| 2024 | Blend | 15.91930 | 12.63272 | 567/798 | 0.187432 | 0.548812 |
| 2025 | Archived | 15.47159 | 12.16059 | 581/808 | 0.177937 | 0.525599 |
| 2025 | Elo | 17.41038 | 13.59267 | 563/808 | 0.191971 | 0.564593 |
| 2025 | Ridge | 15.76199 | 12.33396 | 589/807 | 0.178228 | 0.527958 |
| 2025 | Blend | 15.47159 | 12.16059 | 581/808 | 0.177937 | 0.525599 |

</details>

### When Ridge disagreed with CORS

| Group | Games | Home error | CORS picks | Ridge picks | CORS favorite | Won | Gap in pp [95%] | Blend Δ MAE |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Same pick | 6394 | +0.119 | 4678/6394 | 4678/6394 | 75.40% | 73.16% | -2.24 [-3.33, -1.24] | +0.00000 |
| Opposite picks | 402 | +0.121 | 205/402 | 197/402 | 55.09% | 51.00% | -4.09 [-11.03, 4.33] | +0.00000 |
| Far apart | 144 | +0.062 | 124/144 | 118/144 | 87.38% | 86.11% | -1.26 [-4.62, 1.25] | +0.00000 |
| Closer lines | 6656 | +0.123 | 4761/6656 | 4757/6652 | 73.90% | 71.53% | -2.37 [-3.59, -1.34] | +0.00000 |

The correlation between Ridge minus CORS and Form minus CORS was +0.044. Blend minus Form RMSE was +0.00150 points, season 95% [-0.00576, +0.00900], week 95% [-0.00865, +0.01215]. Blend had lower RMSE in 4/9 seasons.

## Basketball

Reversing the result and input order preserved 85,842 forecasts through the last ineligible checkpoint, including development. Within 2024, 764 later Elo and 721 later Ridge lines changed.

| Higher pregame rating | Correct | Decided | Accuracy |
| --- | --- | --- | --- |
| Archived | 38374 | 54292 | 70.68% |
| Elo | 37222 | 54294 | 68.56% |
| Ridge | 38262 | 54288 | 70.48% |

| Target season | Ridge weight |
| --- | --- |
| 2017 | 0.217600 |
| 2018 | 0.202958 |
| 2019 | 0.197193 |
| 2020 | 0.199095 |
| 2021 | 0.173184 |
| 2022 | 0.177435 |
| 2023 | 0.165281 |
| 2024 | 0.186600 |
| 2025 | 0.174465 |
| 2026 | 0.170580 |

| Candidate | Δ RMSE | Better years | Family 95% | Season 95% | Week 95% | Omit one year | Advance? |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Elo | +0.827526 | 0/10 | [+0.71046, +0.96001] | [+0.73536, +0.92611] | [+0.73410, +0.92662] | [+0.79207, +0.85146] | No |
| Ridge | +0.100319 | 0/10 | [+0.06770, +0.12946] | [+0.07651, +0.12281] | [+0.07719, +0.12576] | [+0.09439, +0.10942] | No |
| Blend | -0.002292 | 6/10 | [-0.00877, +0.00358] | [-0.00704, +0.00213] | [-0.00622, +0.00185] | [-0.00367, -0.00054] | No |

| Model | RMSE | MAE | Correct / decided | Brier | Log loss | AUC | Intercept | Slope | ECE |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Archived | 11.40538 | 8.97471 | 39382/54292 | 0.179269 | 0.530488 | 0.779760 | 0.003694 | 0.978843 | 0.67% |
| Elo | 12.23291 | 9.58274 | 38494/54288 | 0.189097 | 0.556983 | 0.750888 | 0.033602 | 0.971438 | 0.56% |
| Ridge | 11.50570 | 9.06028 | 39217/54305 | 0.180553 | 0.533884 | 0.776360 | 0.013908 | 0.925630 | 1.38% |
| Blend | 11.40309 | 8.97439 | 39394/54300 | 0.179159 | 0.530177 | 0.780000 | 0.001273 | 0.976690 | 0.68% |

| Model | Δ MAE | Δ Brier | Δ log loss | Common picks | Gained / lost | Added / dropped |
| --- | --- | --- | --- | --- | --- | --- |
| Elo | 0.608024 [0.545521, 0.670786] | 0.009828 [0.008929, 0.010697] | 0.026494 [0.023824, 0.029109] | 54258 | 2568/3452 | 30/34 |
| Ridge | 0.085569 [0.062340, 0.108796] | 0.001284 [0.000680, 0.001838] | 0.003396 [0.001970, 0.004728] | 54275 | 1356/1523 | 30/17 |
| Blend | -0.000320 [-0.004244, 0.003340] | -0.000110 [-0.000225, -0.000004] | -0.000311 [-0.000592, -0.000053] | 54270 | 275/258 | 30/22 |

### Paired RMSE changes by season and group

| Group | Games | Archived RMSE | Δ Elo | Δ Ridge | Δ Blend |
| --- | --- | --- | --- | --- | --- |
| 2017 | 5520 | 11.17040 | +0.82170 | +0.10010 | +0.00124 |
| 2018 | 5501 | 11.27952 | +0.78367 | +0.08523 | -0.00215 |
| 2019 | 5597 | 11.36433 | +0.65064 | +0.07786 | -0.00631 |
| 2020 | 5328 | 11.33961 | +0.73029 | +0.15509 | +0.01047 |
| 2021 | 3944 | 11.76729 | +0.81737 | +0.10944 | -0.00906 |
| 2022 | 5475 | 11.16894 | +0.77163 | +0.14693 | +0.00271 |
| 2023 | 5715 | 11.40604 | +0.62206 | +0.02265 | -0.01723 |
| 2024 | 5726 | 11.38035 | +0.89703 | +0.13203 | +0.00430 |
| 2025 | 5764 | 11.55503 | +1.02455 | +0.10055 | -0.00116 |
| 2026 | 5752 | 11.68932 | +1.11581 | +0.08169 | -0.00625 |
| 2017–20 | 21946 | 11.28854 | +0.74614 | +0.10412 | +0.00070 |
| 2021+ | 32376 | 11.48391 | +0.88156 | +0.09779 | -0.00429 |
| Omit 2020–21 | 45050 | 11.38093 | +0.83989 | +0.09303 | -0.00318 |
| Early | 14764 | 12.09397 | +1.46578 | +0.17830 | -0.00329 |
| Middle | 22492 | 11.24827 | +0.67120 | +0.08391 | -0.00224 |
| Late | 17066 | 10.98978 | +0.41263 | +0.04814 | -0.00142 |
| 0–1 prior games | 5189 | 12.56363 | +2.04318 | +0.30491 | +0.01431 |
| 2+ prior games | 49133 | 11.27612 | +0.67859 | +0.07611 | -0.00425 |
| Non-neutral | 47819 | 11.39087 | +0.86111 | +0.10676 | -0.00107 |
| Home favorite | 34943 | 11.43073 | +0.99798 | +0.12579 | +0.00127 |
| Road favorite | 12850 | 11.28353 | +0.47614 | +0.05229 | -0.00782 |
| Neutral | 6503 | 11.51158 | +0.58021 | +0.05337 | -0.01122 |
| Large mismatch | 5353 | 12.53562 | +3.13765 | +0.22319 | +0.00519 |
| Other margins | 48969 | 11.27497 | +0.52118 | +0.08538 | -0.00320 |
| Conference | 34398 | 11.08077 | +0.40769 | +0.07439 | -0.00012 |
| Nonconference | 19924 | 11.94507 | +1.47627 | +0.14193 | -0.00577 |
| Regular subset | 37256 | 11.59079 | +1.00428 | +0.12296 | -0.00267 |
| Postseason flag | 533 | 11.57043 | +1.44875 | +0.07584 | +0.00137 |
| Phase uncertain | 16533 | 10.97055 | +0.37590 | +0.04720 | -0.00152 |
| Same pick | 51396 | 11.40780 | +0.84877 | +0.09887 | -0.00149 |
| Opposite picks | 2879 | 11.35013 | +0.45450 | +0.12235 | -0.01738 |
| Far apart | 473 | 12.16248 | +2.33660 | +0.95313 | -0.13519 |
| Closer lines | 53849 | 11.39851 | +0.81263 | +0.09205 | -0.00105 |

<details><summary>Annual scores on identical games</summary>

| Year | Method | RMSE | MAE | Picks | Brier | Log loss |
| --- | --- | --- | --- | --- | --- | --- |
| 2017 | Archived | 11.17040 | 8.73128 | 4035/5517 | 0.175202 | 0.520848 |
| 2017 | Elo | 11.99210 | 9.38663 | 3960/5518 | 0.185303 | 0.548667 |
| 2017 | Ridge | 11.27050 | 8.81859 | 4025/5519 | 0.176783 | 0.524875 |
| 2017 | Blend | 11.17164 | 8.73319 | 4035/5520 | 0.175201 | 0.520809 |
| 2018 | Archived | 11.27952 | 8.87839 | 4075/5499 | 0.174441 | 0.519419 |
| 2018 | Elo | 12.06319 | 9.45942 | 3949/5498 | 0.184208 | 0.545814 |
| 2018 | Ridge | 11.36475 | 8.94021 | 4034/5500 | 0.175389 | 0.522272 |
| 2018 | Blend | 11.27737 | 8.87590 | 4073/5499 | 0.174312 | 0.519139 |
| 2019 | Archived | 11.36433 | 8.94618 | 4076/5596 | 0.177527 | 0.525633 |
| 2019 | Elo | 12.01497 | 9.41201 | 4004/5593 | 0.185292 | 0.547300 |
| 2019 | Ridge | 11.44219 | 9.00234 | 4081/5593 | 0.178384 | 0.528323 |
| 2019 | Blend | 11.35802 | 8.93944 | 4082/5597 | 0.177328 | 0.525201 |
| 2020 | Archived | 11.33961 | 8.89601 | 3879/5328 | 0.177654 | 0.527393 |
| 2020 | Elo | 12.06989 | 9.44735 | 3785/5326 | 0.187748 | 0.553706 |
| 2020 | Ridge | 11.49469 | 9.00982 | 3865/5328 | 0.179895 | 0.533889 |
| 2020 | Blend | 11.35007 | 8.90338 | 3873/5326 | 0.177777 | 0.527758 |
| 2021 | Archived | 11.76729 | 9.28586 | 2795/3941 | 0.187366 | 0.548133 |
| 2021 | Elo | 12.58466 | 9.85552 | 2709/3939 | 0.197492 | 0.575619 |
| 2021 | Ridge | 11.87673 | 9.40506 | 2784/3941 | 0.188513 | 0.551025 |
| 2021 | Blend | 11.75822 | 9.28574 | 2801/3944 | 0.187080 | 0.547333 |
| 2022 | Archived | 11.16894 | 8.76323 | 3993/5472 | 0.178123 | 0.528465 |
| 2022 | Elo | 11.94057 | 9.34367 | 3891/5470 | 0.187854 | 0.554169 |
| 2022 | Ridge | 11.31587 | 8.91775 | 3931/5474 | 0.180532 | 0.534442 |
| 2022 | Blend | 11.17166 | 8.77091 | 3978/5473 | 0.178148 | 0.528446 |
| 2023 | Archived | 11.40604 | 9.04378 | 4083/5707 | 0.185520 | 0.547738 |
| 2023 | Elo | 12.02810 | 9.51216 | 4027/5712 | 0.192772 | 0.566009 |
| 2023 | Ridge | 11.42869 | 9.05616 | 4093/5713 | 0.184829 | 0.546562 |
| 2023 | Blend | 11.38880 | 9.03109 | 4100/5713 | 0.185062 | 0.546574 |
| 2024 | Archived | 11.38035 | 9.02187 | 4128/5726 | 0.181699 | 0.538273 |
| 2024 | Elo | 12.27738 | 9.71597 | 4013/5721 | 0.192691 | 0.566094 |
| 2024 | Ridge | 11.51237 | 9.12833 | 4112/5724 | 0.184159 | 0.544013 |
| 2024 | Blend | 11.38464 | 9.02704 | 4126/5723 | 0.181829 | 0.538435 |
| 2025 | Archived | 11.55503 | 9.03439 | 4184/5758 | 0.177556 | 0.524545 |
| 2025 | Elo | 12.57958 | 9.74582 | 4127/5761 | 0.187720 | 0.553452 |
| 2025 | Ridge | 11.65557 | 9.11696 | 4174/5764 | 0.178218 | 0.526239 |
| 2025 | Blend | 11.55387 | 9.03424 | 4187/5759 | 0.177326 | 0.523974 |
| 2026 | Archived | 11.68932 | 9.21368 | 4134/5748 | 0.179604 | 0.528813 |
| 2026 | Elo | 12.80513 | 9.99497 | 4029/5750 | 0.191943 | 0.563500 |
| 2026 | Ridge | 11.77101 | 9.28899 | 4118/5749 | 0.180889 | 0.531739 |
| 2026 | Blend | 11.68307 | 9.21134 | 4139/5746 | 0.179497 | 0.528397 |

</details>

### When Ridge disagreed with CORS

| Group | Games | Home error | CORS picks | Ridge picks | CORS favorite | Won | Gap in pp [95%] | Blend Δ MAE |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Same pick | 51396 | +0.057 | 37853/51396 | 37853/51396 | 74.02% | 73.65% | -0.37 [-0.70, -0.08] | -0.00045 |
| Opposite picks | 2879 | -0.214 | 1523/2879 | 1356/2879 | 53.79% | 52.90% | -0.88 [-2.91, 1.42] | +0.00120 |
| Far apart | 473 | +0.441 | 378/473 | 383/473 | 82.37% | 79.92% | -2.46 [-7.05, 1.61] | -0.09499 |
| Closer lines | 53849 | +0.038 | 39004/53819 | 38834/53832 | 72.86% | 72.47% | -0.39 [-0.72, -0.07] | +0.00051 |

The correlation between Ridge minus CORS and Form minus CORS was +0.135. Blend minus Form RMSE was +0.01470 points, season 95% [+0.00442, +0.02442], week 95% [+0.00708, +0.02354]. Blend had lower RMSE in 2/10 seasons.

## Reproduction identifiers

Research source, conversion and lockfile SHA-256 `863d6adae6bb8627bba745dfe5b0784bf21a6209cf1c70aaa346b1e003a46d22`

| Sport | Archive SHA-256 | All fold parameters SHA-256 |
| --- | --- | --- |
| CFB | dc6debf26bb7bef73ad7ac915a35b4134e233c84754a1070088e0ff7336b2db1 | 427e9b5fdcaa266c77bcbc286cbdd894f464c74acd5117e67b66832cc1678983 |
| CBB | 9b3e435edb833db512a98d7294ef98969326ae5761281562e7d34688c730c57d | 63db759dbcb72e1bbc142f9aea32b7b091fa78c3fe7d5428016020fbb6614f30 |
