# Walk-forward CORS v1.2 challenger scorecard

## Decision

**Retain v1.1.0 for both sports. None of the six challengers earns a promotion ADR on this evidence.**

Basketball's mismatch rule reduces the incidence of a weak opponent supplying the best win, but increases margin error in all six holdout seasons. The combined rule has the same trade-off. Stronger team-court shrinkage alone has an RMSE interval spanning zero against both baselines. Adopting extra mismatch discounting would require the owner to value the change in win credit over the lost forecast accuracy.

Football's +14 ceiling yields the lowest pooled holdout RMSE, with a paired interval spanning zero. It reverses the accepted NC State ordering, giving more credit for the Richmond blowout than the Louisville win. The stage taper offers no consistent improvement. The more conservative preseason prior improves winner accuracy slightly and raises margin RMSE in eight of nine holdout seasons.

## Frozen comparison

Each candidate was fixed before this run. No settings were selected on these panels. The football development reference covers 2010–16 and the holdout covers 2017–25. Basketball uses ending years 2021–26. Earlier studies inspected some of these seasons. These are reconstructed pregame forecasts. An issued edition answers a different question. [Basketball study](https://github.com/arkar16/sportsrank/issues/100) · [Football study](https://github.com/arkar16/sportsrank/issues/102)

- **Basketball mismatch.** Multiply the robust margin observation variance by `1 + (pregame spread / 30)²` in D-I games. Keep the winner likelihood and its pregame mixture share.
- **Basketball court.** Shrink prior-season team home/away residual effects toward league HFA with 80 pseudo-games (frozen setting 40). Keep the league update and 0.95 annual residual memory. Combined applies both changes.
- **Football stage.** Multiply the neutral rating gap by `1 − 0.08 exp(−week / 4)` for the spread. Keep the venue term and rating update. The smooth taper avoids a discrete jump between stage bands.
- **Football prior.** Change slow share, total carryover and offseason SD from 0.50 / 0.96 / 7.5 to 0.60 / 0.92 / 8.5.
- **Football FCS +14.** Increase only the headroom in the favorite's ceiling from 7 to 14. Carry forward the centered shared FCS mean from the uncapped weekly fit whenever the ceiling binds.

All replays start at archive genesis (1949 ending year for basketball, 1897 for ranked football) and carry state forward. The production filters execute with private research settings. Football forecasts precede the entire week's update. Basketball uses the Monday 06:00 Eastern checkpoint strictly before tipoff. A final enters after its latest possible start plus the production six-hour buffer. Classification comes from the season roster. Market lines, archived spreads, ranks and game deltas are grading data. No challenger uses them to fit ratings. [Football filter](../../cfb/cors_v1.py) · [Basketball filter](../../cbb/cors_v1.py) · [Archive schema](../../web/archive.py)

## Baseline fidelity

The archived column grades the actual retained v1.1.0 margins (hundredths) and signed win contributions (ten-thousandths). The replay column applies the same equations as the challengers on the available inputs. Basketball supplemental non-D-I rows can retain only the Eastern date and default designated-home venue. Their exact tipoffs and neutral-site flags cannot be recovered from these archives. Use the end of the date before applying the result buffer. Both baselines are shown so the input discrepancy is visible.

| Sport / comparison years | Paired | Margins identical to 0.01 | Mean absolute Δ spread | Max absolute Δ |
| --- | --- | --- | --- | --- |
| CBB 2021–26 | 32376 | 28905 | 0.0014 | 0.07 |
| CFB 2010–25 | 11987 | 11987 | 0.0000 | 0.00 |

## Basketball

| Model | Games | RMSE | MAE | Correct / decided | Δ RMSE vs archived | 95% interval vs archived | 95% interval vs replay |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Archived v1.1.0 | 32376 | 11.4839 | 9.0505 | 23317/32352 (72.07%) | +0.0000 | — | — |
| Replay v1.1.0 | 32376 | 11.4839 | 9.0504 | 23318/32353 (72.07%) | -0.0000 | [-0.0001, +0.0000] | — |
| Mismatch | 32376 | 11.5023 | 9.0620 | 23321/32361 (72.07%) | +0.0184 | [+0.0140, +0.0227] | [+0.0141, +0.0227] |
| Court | 32376 | 11.4842 | 9.0508 | 23311/32355 (72.05%) | +0.0003 | [-0.0010, +0.0016] | [-0.0010, +0.0017] |
| Combined | 32376 | 11.5028 | 9.0624 | 23314/32365 (72.03%) | +0.0188 | [+0.0142, +0.0234] | [+0.0142, +0.0234] |

Signed season differences are candidate minus archived RMSE, in points.

| Season | Games | Archived RMSE | Δ Replay v1.1.0 | Δ Mismatch | Δ Court | Δ Combined |
| --- | --- | --- | --- | --- | --- | --- |
| 2021 | 3944 | 11.7673 | -0.0000 | +0.0147 | +0.0008 | +0.0158 |
| 2022 | 5475 | 11.1689 | -0.0001 | +0.0088 | +0.0000 | +0.0088 |
| 2023 | 5715 | 11.4060 | -0.0001 | +0.0110 | -0.0011 | +0.0100 |
| 2024 | 5726 | 11.3803 | +0.0000 | +0.0177 | +0.0030 | +0.0206 |
| 2025 | 5764 | 11.5550 | +0.0000 | +0.0275 | -0.0001 | +0.0276 |
| 2026 | 5752 | 11.6893 | -0.0001 | +0.0287 | -0.0006 | +0.0283 |

For team-seasons with wins over both a pregame top-50 and a 201st-or-lower D-I opponent, compare the winner's centered rating contribution at its first eligible update. Use identical archived pregame ranks for every model. The overall comparison includes intermediate-ranked opponents. Compare at the archive's four-decimal impact precision. [Basketball game-credit decision](../adr/0031-weight-basketball-outcomes-by-pregame-spread.md)

| Model | Eligible team-seasons | Best weak > best top-50 | Weak is sole best group | Weak tied for overall best |
| --- | --- | --- | --- | --- |
| Archived v1.1.0 | 669 | 216 | 112 | 0 |
| Replay v1.1.0 | 669 | 216 | 112 | 0 |
| Mismatch | 669 | 172 | 83 | 0 |
| Court | 669 | 218 | 114 | 0 |
| Combined | 669 | 175 | 83 | 0 |

## Football

### Development reference, 2010–16

| Model | Games | RMSE | MAE | Correct / decided | Δ RMSE vs archived | 95% interval vs archived | 95% interval vs replay |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Archived v1.1.0 | 5187 | 16.1263 | 12.7825 | 3866/5184 (74.58%) | +0.0000 | — | — |
| Replay v1.1.0 | 5187 | 16.1263 | 12.7825 | 3866/5184 (74.58%) | +0.0000 | [+0.0000, +0.0000] | — |
| Stage | 5187 | 16.1317 | 12.7798 | 3866/5187 (74.53%) | +0.0054 | [-0.0044, +0.0151] | [-0.0044, +0.0151] |
| Prior | 5187 | 16.1464 | 12.8080 | 3871/5181 (74.72%) | +0.0201 | [+0.0009, +0.0393] | [+0.0009, +0.0393] |
| FCS +14 | 5187 | 16.1256 | 12.7805 | 3870/5187 (74.61%) | -0.0006 | [-0.0073, +0.0065] | [-0.0073, +0.0065] |

| Model | Lined | W | L | Push | No edge | ATS | Model MAE | Market MAE | Model RMSE | Market RMSE |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Archived v1.1.0 | 2979 | 1447 | 1485 | 41 | 6 | 49.35% | 12.9329 | 12.5656 | 16.3869 | 15.9454 |
| Replay v1.1.0 | 2979 | 1447 | 1485 | 41 | 6 | 49.35% | 12.9329 | 12.5656 | 16.3869 | 15.9454 |
| Stage | 2979 | 1446 | 1489 | 41 | 3 | 49.27% | 12.9314 | 12.5656 | 16.3961 | 15.9454 |
| Prior | 2979 | 1431 | 1500 | 41 | 7 | 48.82% | 12.9619 | 12.5656 | 16.4110 | 15.9454 |
| FCS +14 | 2979 | 1450 | 1484 | 41 | 4 | 49.42% | 12.9301 | 12.5656 | 16.3857 | 15.9454 |

### Chronological holdout, 2017–25

| Model | Games | RMSE | MAE | Correct / decided | Δ RMSE vs archived | 95% interval vs archived | 95% interval vs replay |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Archived v1.1.0 | 6800 | 16.0248 | 12.7012 | 4885/6800 (71.84%) | +0.0000 | — | — |
| Replay v1.1.0 | 6800 | 16.0248 | 12.7012 | 4885/6800 (71.84%) | +0.0000 | [+0.0000, +0.0000] | — |
| Stage | 6800 | 16.0293 | 12.7015 | 4887/6800 (71.87%) | +0.0045 | [-0.0051, +0.0141] | [-0.0051, +0.0141] |
| Prior | 6800 | 16.0523 | 12.7168 | 4889/6798 (71.92%) | +0.0275 | [+0.0103, +0.0445] | [+0.0103, +0.0445] |
| FCS +14 | 6800 | 16.0206 | 12.6997 | 4881/6798 (71.80%) | -0.0041 | [-0.0095, +0.0015] | [-0.0095, +0.0015] |

| Model | Lined | W | L | Push | No edge | ATS | Model MAE | Market MAE | Model RMSE | Market RMSE |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Archived v1.1.0 | 6758 | 3247 | 3369 | 134 | 8 | 49.08% | 12.7055 | 12.2496 | 16.0316 | 15.5159 |
| Replay v1.1.0 | 6758 | 3247 | 3369 | 134 | 8 | 49.08% | 12.7055 | 12.2496 | 16.0316 | 15.5159 |
| Stage | 6758 | 3263 | 3356 | 134 | 5 | 49.30% | 12.7057 | 12.2496 | 16.0360 | 15.5159 |
| Prior | 6758 | 3254 | 3358 | 134 | 12 | 49.21% | 12.7204 | 12.2496 | 16.0585 | 15.5159 |
| FCS +14 | 6758 | 3249 | 3371 | 133 | 5 | 49.08% | 12.7044 | 12.2496 | 16.0279 | 15.5159 |

A positive model edge selects the home side when its predicted home margin exceeds the market's implied margin. Equal forecasts pass. A selected side landing exactly on the line pushes. ATS uses wins and losses. Both error columns use all lined games, including pushes and passes. Each line comes from the archive's resolved provider comparison for that fixture. Quote time is unavailable. [Market decision](../adr/0019-evaluate-predictions-against-market-lines.md)

| Season | Games | Archived RMSE | Δ Replay v1.1.0 | Δ Stage | Δ Prior | Δ FCS +14 |
| --- | --- | --- | --- | --- | --- | --- |
| 2010 | 718 | 16.0791 | +0.0000 | +0.0118 | +0.0232 | -0.0056 |
| 2011 | 715 | 15.5249 | +0.0000 | +0.0013 | +0.0378 | -0.0048 |
| 2012 | 732 | 15.7398 | +0.0000 | -0.0135 | -0.0095 | +0.0112 |
| 2013 | 737 | 15.8613 | +0.0000 | +0.0238 | +0.0299 | -0.0156 |
| 2014 | 760 | 16.1029 | +0.0000 | +0.0004 | +0.0049 | -0.0058 |
| 2015 | 765 | 16.3808 | +0.0000 | +0.0028 | +0.0106 | +0.0037 |
| 2016 | 760 | 17.0852 | +0.0000 | +0.0108 | +0.0432 | +0.0109 |
| 2017 | 776 | 16.1347 | +0.0000 | +0.0220 | -0.0022 | -0.0061 |
| 2018 | 772 | 16.4397 | +0.0000 | +0.0035 | +0.0338 | -0.0113 |
| 2019 | 774 | 15.8605 | +0.0000 | +0.0189 | +0.0288 | +0.0052 |
| 2020 | 534 | 16.6671 | +0.0000 | -0.0165 | +0.0139 | -0.0017 |
| 2021 | 770 | 16.1037 | +0.0000 | -0.0095 | +0.0514 | +0.0027 |
| 2022 | 776 | 15.8812 | +0.0000 | -0.0012 | +0.0308 | +0.0056 |
| 2023 | 792 | 15.9485 | +0.0000 | +0.0051 | +0.0401 | +0.0026 |
| 2024 | 798 | 15.9193 | +0.0000 | -0.0007 | +0.0127 | -0.0216 |
| 2025 | 808 | 15.4716 | +0.0000 | +0.0129 | +0.0349 | -0.0112 |

### FCS ceiling and game credit

Weak means an FCS opponent here. The denominator consists of FBS team-seasons with at least one FCS win and one pregame top-50 FBS win in the holdout. Other unclassified opponents are outside this comparison.

| Model | Eligible team-seasons | Best weak > best top-50 | Weak is sole best group | Weak tied for overall best |
| --- | --- | --- | --- | --- |
| Archived v1.1.0 | 503 | 28 | 5 | 0 |
| Replay v1.1.0 | 503 | 28 | 5 | 0 |
| Stage | 503 | 28 | 5 | 0 |
| Prior | 503 | 31 | 6 | 0 |
| FCS +14 | 503 | 48 | 11 | 0 |

The NC State cases are an external 2026 product check. The forecast holdout ends in 2025. The last column is the pooled tier's end-of-season rating relative to average FBS strength. [Football ceiling decision](../adr/0032-limit-football-credit-for-fcs-blowouts.md)

| Model | Richmond win impact | Louisville win impact | 2025 FCS rating |
| --- | --- | --- | --- |
| Replay v1.1.0 | +0.9247 | +1.2176 | -31.1082 |
| Stage | +0.9247 | +1.2176 | -31.1082 |
| Prior | +1.0381 | +1.3078 | -31.0126 |
| FCS +14 | +1.7305 | +1.1322 | -31.1471 |

## Uncertainty and cutoff checks

Winner accuracy excludes pick’ems and tied finals. MAE and RMSE pool every scored game. Intervals are paired percentile intervals for the RMSE difference from 2,000 resamples of whole weeks within each season (seed 185100102). They condition on the observed seasons and do not adjust for multiple comparisons.

Warm each model on 2023, then add 60 home points to one real 2024 Week 3 final in memory. Verify every earlier **and same-slate** forecast stays equal at published precision and require at least one subsequent forecast to change. The perturbation never alters a database row.

| Sport | Model | Earlier / same slate identical | Later forecasts changed |
| --- | --- | --- | --- |
| CFB | Replay v1.1.0 | 140 | 58 |
| CFB | Stage | 140 | 53 |
| CFB | Prior | 140 | 63 |
| CFB | FCS +14 | 140 | 55 |
| CBB | Replay v1.1.0 | 1295 | 395 |
| CBB | Mismatch | 1295 | 395 |
| CBB | Court | 1295 | 399 |
| CBB | Combined | 1295 | 396 |

## Reproduction

```sh
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 uv run --locked python scripts/evaluate_cors_v12_challengers.py --check
```

Omit `--check` to regenerate this report. The only data inputs are the committed archives.

| Archive | SHA-256 |
| --- | --- |
| cfb-archive.sqlite3 | dc6debf26bb7bef73ad7ac915a35b4134e233c84754a1070088e0ff7336b2db1 |
| cbb-archive.sqlite3 | 9b3e435edb833db512a98d7294ef98969326ae5761281562e7d34688c730c57d |
