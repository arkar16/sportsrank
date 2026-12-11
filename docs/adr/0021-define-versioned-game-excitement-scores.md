---
status: accepted
---

# Define versioned game-excitement scores

The owner chose Before Excitement Value (BEV) to help readers choose a game and After Excitement Value (AEV) to describe how it unfolded. SportsRank owns both formulas. Relying on an undocumented provider index would have made cross-season comparisons sensitive to the provider's 2025 model change. For BEV, an elite, close matchup should be appealing even without bookmaker disagreement. For AEV, sustained tension matters alongside reversals, comebacks and surprise. [Reader methodology](../plans/2026-game-excitement-scoring-v1.md) · [Provider investigation](../evidence/2026-09-28-cfbd-game-drama.md) · [Original decision and dated amendments](https://github.com/arkar16/sportsrank/blob/1066999ae3f7d00527032b5b00b3f9d18368d422/docs/adr/0021-define-versioned-game-excitement-scores.md)

The accepted scale is fixed from 0 to 100. An issued pregame score preserves what the reader could see then. An estimated AEV can appear beside a measured AEV when its evidence level is visible and its reference has qualified on held-out games. A final score supports an estimate of typical drama. A claim about what actually happened during play needs the game timeline. [Scoring examples](../../tests/test_excitement_scoring.py) · [Reference evaluation](../../tests/test_excitement_evaluation.py)

The owner chose CollegeFootballData and CollegeBasketballData as public sources. Basketball keeps the same viewing preferences with point scales based on possessions and its own reference population. Football quarter-score and basketball halftime estimates were qualified on separate reserved seasons. Replacing either reference or the score version requires a new decision. [Football confirmation](https://github.com/arkar16/sportsrank/issues/179) · [Basketball confirmation](https://github.com/arkar16/sportsrank/issues/181) · [Coverage decision under review](0035-full-archive-excitement-coverage.md)

The workbook's common letter cutoffs gave no measured game in the archive an A-range AEV. The owner chose a fixed reference distribution for each sport and metric, with A+ near the top one percent. The number and evidence label stay visible beside the grade. [Reference seasons and cutoffs](../plans/2026-game-excitement-scoring-v1.md#letter-grade-calibration) · [Calibration checks](../../tests/test_excitement_grades.py)

## Amendment: Public web presentation of estimated AEV

As authorized by the owner, public web pages served from SQLite omit the `*`
suffix and the `* AEV estimated from the available scoring totals and comparable
games.` footnote. Underlying `aev_estimated` and `aev_evidence` provenance stay
stored in the database and available on hover tooltips and the leaderboards'
Evidence column.
