# Full-archive game excitement coverage

## What the archives cover

Every normalized fixture in this snapshot has BEV. Every row with both final scores has AEV. The final-only estimates carry appreciable uncertainty, especially in the upper error tail. The separate early football table contributes to the totals. These counts supersede the smaller historical guide inventory in [#185](https://github.com/arkar16/sportsrank/issues/185).

| Sport | Rows | BEV | Prior BEV | Two scores | AEV | PBP | Period* | Final* |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| CFB | 85170 | 85170 | 19504 | 85098 | 85098 | 16904 | 4118 | 64076 |
| CBB | 285733 | 285733 | 39906 | 280141 | 280141 | 79985 | 57662 | 142494 |

The unit is an archive game row, including rematches and retained fixtures awaiting a verified final. ‘Two scores’ counts the archived finals. SQLite lacks a complete disposition history to independently certify every provider record as played, cancelled, postponed or forfeited. Missing scores establish only that a final is unavailable. Do not infer additional games from standing totals. PBP means measured play-by-play. A star denotes an estimate. [Archive writer and fixed-point units](../../web/archive.py)

## Accuracy with the timeline hidden

Three predetermined estimators use only earlier measured, decided games of the same sport. Mask period scores, overtime and play-by-play for every test game. The first tier also hides pregame information and targets total measured AEV. The second subtracts the frozen pregame quality bonus and the spread-based surprise bonus before fitting, then restores the held-out game's bonuses using its retained checkpoint and observed winner. A pregame baseline supplies quality and zero spread-based surprise. Rows without a retained bonus are eligible only for the first tier.

Both nearest-neighbour candidates average at least 50 games (or all if fewer), retaining everyone tied at the cutoff. The first uses absolute final margin. The second adds combined final points with training-only IQR scaling. The smooth candidate fits an intercept and two exponential margin curves by least squares, at the sport's closeness scale and twice that scale. All predictions are bounded to 0–100. These are validation candidates, separate from the frozen published references. [Accepted scoring calculations](../plans/2026-game-excitement-scoring-v1.md)

Each test fold is an entire season. Pool held-out games for the table. Bias is predicted minus measured AEV in points. Spearman ρ uses average ranks for ties. P80 and P95 are empirical absolute errors in AEV points.

| Sport | Masked input tier | Estimator | Test games | MAE | Bias | ρ | P80 | P95 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| CFB | Final only | Margin kNN | 2528 | 8.27 | -0.47 | 0.834 | 13.52 | 20.41 |
| CFB | Final only | Margin + total kNN | 2528 | 8.33 | -0.40 | 0.835 | 13.55 | 20.36 |
| CFB | Final only | Smooth margin | 2528 | 8.34 | -0.50 | 0.833 | 13.52 | 20.49 |
| CFB | Final + pregame | Margin kNN | 2528 | 8.22 | -0.55 | 0.841 | 13.37 | 20.37 |
| CFB | Final + pregame | Margin + total kNN | 2528 | 8.28 | -0.48 | 0.839 | 13.31 | 20.47 |
| CFB | Final + pregame | Smooth margin | 2528 | 8.28 | -0.57 | 0.837 | 13.29 | 20.47 |
| CBB | Final only | Margin kNN | 15354 | 10.01 | +0.24 | 0.758 | 15.88 | 24.13 |
| CBB | Final only | Margin + total kNN | 15354 | 10.06 | +0.05 | 0.756 | 16.00 | 24.10 |
| CBB | Final only | Smooth margin | 15354 | 10.01 | +0.21 | 0.758 | 15.90 | 24.04 |
| CBB | Final + pregame | Margin kNN | 15354 | 9.95 | +0.20 | 0.762 | 15.70 | 23.92 |
| CBB | Final + pregame | Margin + total kNN | 15354 | 10.00 | -0.00 | 0.760 | 15.84 | 23.94 |
| CBB | Final + pregame | Smooth margin | 15354 | 9.95 | +0.17 | 0.762 | 15.77 | 23.77 |

### Margin-only results by season

| Sport | Test season | Earlier training games | Test games | MAE | Bias | ρ | P80 | P95 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| CFB | 2017 | 8974 | 839 | 8.42 | -0.10 | 0.827 | 13.62 | 21.36 |
| CFB | 2024 | 14410 | 848 | 8.07 | -0.52 | 0.840 | 13.43 | 19.26 |
| CFB | 2025 | 15258 | 841 | 8.33 | -0.80 | 0.841 | 13.48 | 20.38 |
| CBB | 2017 | 32101 | 5147 | 10.20 | +0.19 | 0.740 | 16.14 | 24.20 |
| CBB | 2025 | 68413 | 5219 | 9.99 | +0.31 | 0.756 | 15.84 | 24.04 |
| CBB | 2026 | 73632 | 4988 | 9.82 | +0.22 | 0.778 | 15.61 | 24.13 |

Basketball uses season-ending years. Each fold fits on years strictly before its test year. The previously inspected 2025 panel is chronological, and cannot serve as a new prospective confirmation. Partial active seasons supply no test games.

### Limits by evidence tier

Play-by-play supplies the target. The archives store one published AEV per game. They do not contain matched quarter/halftime scorelines and play-by-play targets to rerun a period-masking trial. MAE, bias, ρ, P80 and P95 for that tier are consequently unavailable here. Treating published period or final estimates as ground truth would understate uncertainty. ADR-0021 separately qualified football quarters at MAE ≤5, |bias| ≤2 and ρ ≥0.90 and basketball halftime at MAE ≤7, |bias| ≤2 and ρ ≥0.85. Those are release thresholds specific to each period tier. The final-only rows above have their own observed error distributions. [Accepted tier decisions](../adr/0021-define-versioned-game-excitement-scores.md)

| Sport | First measured season | Measured games | Missing frozen bonus | Decided final-only games | Outside measured margin or total range |
| --- | --- | --- | --- | --- | --- |
| CFB | 2003 | 16904 | 0 | 61514 | 333 |
| CBB | 2003 | 79985 | 0 | 142494 | 104 |

Range checks use the full measured archive to describe historical support. They are separate from model fitting. Even an in-range scoreline can conceal very different game paths. There is no per-game overtime flag in the normalized inventory for a reliable OT-only error estimate.

| Historical football final | Games | Numeric AEV | Measured PBP |
| --- | --- | --- | --- |
| 0–0 tie | 889 | 889 | 0 |
| Scoring tie | 1673 | 1673 | 0 |

For verified 0–0 regulation finals the path gives 80 suspense points plus 0–3 pregame quality points. All archived scoreless AEVs fit that range. Retained quality inputs reproduce 856/856 scoreless values where available, at their stored precision. This is an arithmetic check. No measured historical tied final supplies a rank-correlation or error bound. For scoring ties use a regulation-only reference, with verified overtime sequences truncated at the end of regulation. A modern OT winner must never be relabelled as a historical tied final. Preserve published starred tie scores pending richer evidence.

## Coverage by era, opponent classification and result

Football breaks at the ranked archive, the modern overtime era and the first measured seasons. Historical FBS labels use the fixture's classification flags. When both flags are blank, the opening roster identifies ranked pairs. Early rows have no stored division. Basketball uses the season-opening roster and the source IDs in retained ledgers where available. The classifications describe that season. ‘No final’ includes still-scheduled fixtures and unresolved historical rows. Each row contributes to exactly one stratum.

| Sport | Era | Opponent classification | Result | Rows | BEV | Prior BEV | Two scores | AEV | PBP | Period* | Final* |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| CFB | 1869–96 | Pre-ranking / unclassified | 0–0 tie | 49 | 49 | 33 | 49 | 49 | 0 | 0 | 49 |
| CFB | 1869–96 | Pre-ranking / unclassified | Decided | 1784 | 1784 | 1342 | 1784 | 1784 | 0 | 0 | 1784 |
| CFB | 1869–96 | Pre-ranking / unclassified | Scoring tie | 48 | 48 | 37 | 48 | 48 | 0 | 0 | 48 |
| CFB | 1897–1995 | FBS–FBS | 0–0 tie | 539 | 539 | 0 | 539 | 539 | 0 | 0 | 539 |
| CFB | 1897–1995 | FBS–FBS | Decided | 41218 | 41218 | 0 | 41218 | 41218 | 0 | 0 | 41218 |
| CFB | 1897–1995 | FBS–FBS | Scoring tie | 1324 | 1324 | 0 | 1324 | 1324 | 0 | 0 | 1324 |
| CFB | 1897–1995 | FBS–FCS | Decided | 127 | 127 | 127 | 127 | 127 | 0 | 0 | 127 |
| CFB | 1897–1995 | Other / unspecified opponent | 0–0 tie | 301 | 301 | 301 | 301 | 301 | 0 | 0 | 301 |
| CFB | 1897–1995 | Other / unspecified opponent | Decided | 14621 | 14621 | 14621 | 14621 | 14621 | 0 | 0 | 14621 |
| CFB | 1897–1995 | Other / unspecified opponent | Scoring tie | 301 | 301 | 301 | 301 | 301 | 0 | 0 | 301 |
| CFB | 1996–2002 | FBS–FBS | Decided | 4484 | 4484 | 0 | 4484 | 4484 | 0 | 1074 | 3410 |
| CFB | 1996–2002 | FBS–FCS | Decided | 1 | 1 | 1 | 1 | 1 | 0 | 0 | 1 |
| CFB | 1996–2002 | Other / unspecified opponent | Decided | 386 | 386 | 386 | 386 | 386 | 0 | 63 | 323 |
| CFB | 2003–16 | FBS–FBS | Decided | 10068 | 10068 | 0 | 10068 | 10068 | 8061 | 1991 | 16 |
| CFB | 2003–16 | FBS–FCS | Decided | 1247 | 1247 | 1247 | 1247 | 1247 | 906 | 332 | 9 |
| CFB | 2003–16 | Other / unspecified opponent | Decided | 14 | 14 | 14 | 14 | 14 | 7 | 7 | 0 |
| CFB | 2017–26 | FBS–FBS | Decided | 7497 | 7497 | 0 | 7497 | 7497 | 6953 | 539 | 5 |
| CFB | 2017–26 | FBS–FBS | No final | 72 | 72 | 5 | 0 | 0 | 0 | 0 | 0 |
| CFB | 2017–26 | FBS–FCS | Decided | 1089 | 1089 | 1089 | 1089 | 1089 | 977 | 112 | 0 |
| CBB | 1949–80 | D-I–D-I | Decided | 43973 | 43973 | 0 | 43973 | 43973 | 0 | 0 | 43973 |
| CBB | 1949–80 | D-I–other | Decided | 9636 | 9636 | 9636 | 9636 | 9636 | 0 | 0 | 9636 |
| CBB | 1949–80 | Outside D-I roster | Decided | 5373 | 5373 | 5373 | 5373 | 5373 | 0 | 0 | 5373 |
| CBB | 1981–2002 | D-I–D-I | Decided | 70322 | 70322 | 0 | 70322 | 70322 | 0 | 0 | 70322 |
| CBB | 1981–2002 | D-I–other | Decided | 8508 | 8508 | 8508 | 8508 | 8508 | 0 | 0 | 8508 |
| CBB | 1981–2002 | Outside D-I roster | Decided | 4125 | 4125 | 4125 | 4125 | 4125 | 0 | 0 | 4125 |
| CBB | 2003–16 | D-I–D-I | Decided | 70979 | 70979 | 0 | 70979 | 70979 | 30094 | 40461 | 424 |
| CBB | 2003–16 | D-I–D-I | No final | 355 | 355 | 131 | 0 | 0 | 0 | 0 | 0 |
| CBB | 2003–16 | D-I–other | Decided | 6454 | 6454 | 6454 | 6454 | 6454 | 1968 | 4393 | 93 |
| CBB | 2003–16 | D-I–other | No final | 39 | 39 | 39 | 0 | 0 | 0 | 0 | 0 |
| CBB | 2003–16 | Outside D-I roster | Decided | 290 | 290 | 290 | 290 | 290 | 39 | 248 | 3 |
| CBB | 2003–16 | Outside D-I roster | No final | 3 | 3 | 3 | 0 | 0 | 0 | 0 | 0 |
| CBB | 2017–27 | D-I–D-I | Decided | 55436 | 55436 | 0 | 55436 | 55436 | 44010 | 11391 | 35 |
| CBB | 2017–27 | D-I–D-I | No final | 4894 | 4894 | 1 | 0 | 0 | 0 | 0 | 0 |
| CBB | 2017–27 | D-I–other | Decided | 5045 | 5045 | 5045 | 5045 | 5045 | 3874 | 1169 | 2 |
| CBB | 2017–27 | D-I–other | No final | 301 | 301 | 301 | 0 | 0 | 0 | 0 | 0 |

## Owner decision

Keep the richest evidence for each game and its basis label. Use the per-sport margin reference as the simple final-only comparator. Combined final points offer no pooled MAE improvement over margin alone in either sport. Restoring known pregame bonuses helps both sports, while the largest errors remain material. Historical accuracy remains open. Set any new final-tier release bounds on a separately reserved sample with appropriate historical and overtime support. [Proposed coverage ADR](../adr/0035-full-archive-excitement-coverage.md)

## Reproduction

```sh
uv run --locked python scripts/evaluate_full_excitement_coverage.py --check
```

Omit `--check` to regenerate. The script opens only these data sources, read-only.

| Archive | SHA-256 |
| --- | --- |
| cfb-archive.sqlite3 | dc6debf26bb7bef73ad7ac915a35b4134e233c84754a1070088e0ff7336b2db1 |
| cbb-archive.sqlite3 | 183babdd36621ce684c8cc5a34d859b6ad34666824de16a7f39f3b6595c6d540 |
