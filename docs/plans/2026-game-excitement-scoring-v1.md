# Game excitement: v1 calculations

Status: BEV, full-data AEV and the comparable-game estimated-AEV approach
accepted on 2026-09-29 under
[ADR-0021](../adr/0021-define-versioned-game-excitement-scores.md).
CollegeFootballData supplies the public football game inventory, scoring plays and
comparison sample. The 2025 confirmation season is held out from the frozen
2024 and 2026 sample. The public policy records its metrics and reference
checksum. [Football delivery](https://github.com/arkar16/sportsrank/issues/182)
The [product plan](https://github.com/arkar16/sportsrank/blob/1066999ae3f7d00527032b5b00b3f9d18368d422/docs/plans/2026-game-excitement.md) owns the accepted behavior.

## Shared definitions

`clip(x)` limits a value to 0-1. `rA` and `rB` are the teams' pregame CORS
rank positions, starting at 1. They are not public rankings or CORS Rating
values. No 0-100 scale is assumed for the underlying CORS Ratings.

Matchup quality used by accepted BEV and full-data AEV v1:

```text
Q = exp(-(rA + rB - 2) / 100)
```

This is a fixed function of mean CORS rank, not a percentile recalculated for
each week's slate. Same ranks produce the same quality component across
seasons. Model Spread separately accounts for the strength gap and site.
The rank horizon is 50 places per team.

## BEV

The owner accepted the revised BEV formula below on 2026-09-29 after
challenging the initial numerical scale. The prior `60*Q + 35*C + B`, with
`C = exp(-abs(s)/14)`, produced 89.7 for #1 versus #2 by two points. Even a
pick'em between those teams reached only 94.4 without a market boost. The
accepted revision removes that dependency on bookmaker disagreement and
reduces the penalty on already-close forecasts. It does not change AEV.

Let `s` be CORS's predicted margin for Team A and `m` the market's predicted
margin for that same team. Positive means Team A is favored; this internal
notation does not change the site's home-handicap display convention.

```text
C = exp(-(abs(s) / 14)^2)
closer = clip((abs(m) - abs(s)) / 14)
upset = clip(abs(s) / 2) if s * m < 0, otherwise 0
B = C * (3 * closer + 2 * upset)
base = 60 * Q + 40 * C
remaining = 100 - base
BEV = base + B * remaining / (5 + remaining)
```

When the market reference is absent, set `B = 0` and record that it is missing;
do not substitute the CORS forecast as its own market reference. A zero CORS
margin receives maximum closeness but no predicted-upset bonus. A zero market
margin identifies no market underdog and contributes no boost.

Quality supplies up to 60 base points and predicted closeness up to 40. The
market comparison adds a small bonus that tapers as the base approaches 100.
An elite close matchup can therefore reach the high 90s without a market
bonus, while adding one cannot overflow the scale. Multiplying `B` by `C`
limits the attraction of an
expected blowout even when CORS picks the opposite winner from the market.
The additional upset component reaches its two-point cap at a two-point CORS
underdog-win forecast; it tapers to zero near Pick'em rather than jumping when
the forecast changes sign by a hundredth of a point.
All components are bounded; missing CORS inputs cannot be converted to zeros
and passed off as a calculated BEV.

The expected scores for ten reference matchups and the side-swap checks are executable. [BEV cases](../../tests/test_excitement_scoring.py)

## Full-data AEV

Definition accepted for v1 on 2026-09-29:

```text
AEV = 80 * T + 8 * L + 4 * R + 2 * O + 3 * Q + 3 * U
```

All components range from 0 to 1:

- **T, sustained tension:** let `d(t)` be the home-minus-away score margin
  during regulation at elapsed minute `t`. Average `exp(-abs(d(t))/14)` over
  game-clock time with weight `1 + 3*t/60`. The denominator is 150 weighted
  minutes for a normal 60-minute game. Later intervals count more heavily;
  additional plays at the same score and clock cannot inflate this component.
  Integrate the linear weight exactly over each constant-margin interval,
  equivalently evaluating it at that interval's midpoint.
- **L, lead changes:** `clip(lead_changes / 3)`. Track the last nonzero lead
  across ties: home lead, tie, away lead counts once; home lead, tie, home lead
  counts zero. Do not count taking the first lead as a lead change.
- **R, comeback:** `clip(eventual_winner_max_deficit / 21)`. A winner that
  never trailed receives zero. This is the largest observed deficit, not the
  expected margin or a deficit inferred from the final score.
- **O, overtime:** 1 if verified overtime occurred, otherwise 0. Additional
  overtime periods do not stack this bonus. Overtime events contribute to L
  and R; do not fabricate elapsed regulation time for untimed overtime.
- **Q, quality:** the same pregame CORS-rank component used in BEV, contributing
  at most three points. Postgame rankings do not replace its pregame basis.
- **U, actual upset:** if the eventual winner was the underdog on the accepted
  market reference, `clip(underdog_margin / 14)`; otherwise zero. Apply the
  owner's market-first, pregame-CORS-second fallback. If neither reference
  exists, award no surprise bonus and record the missing basis.

Normalize and validate the score timeline before calculation: ordering,
home/away orientation, score-change timing, clock/period interpretation,
duplicate events and final-score agreement matter. A verified 60-minute
timeline is needed for the full T calculation. Partial or shortened timelines
need the estimated-data path rather than invented regulation intervals.

Sustained closeness can earn a high score even when the lead never changes. The synthetic lead-change, comfortable upset, close finish and routine win examples are retained as independent tests. [Timeline cases](../../tests/test_excitement_scoring.py)

## Men’s basketball point and clock scales

For `sportsrank-mbb-excitement-v1`, keep the 60/40 BEV and 80/8/4/2/3/3 AEV
weights. Use six points for the two-possession competitiveness, sustained
tension and upset scales and nine points for a three-possession comeback.
The pregame market sign-change taper keeps the same fraction of the closeness
scale, or 6/7 of a basketball point. Eligible market inputs are currently
absent. Pregame quality uses the same CORS-rank horizon as football.

Use 40 regulation minutes and a denominator of 100 weighted minutes for
two 20-minute halves. Five-minute overtimes preserve the order of score
changes and add to lead reversals and comeback evidence. The regulation
tension integral ends at 40:00. Each game can receive at most two points
for overtime. The [basketball build instructions](../operations/game-excitement.md#build-and-verify-basketball-pages)
describe the pregame ledger and evidence qualification.

When only the halftime and final scores qualify, the accepted basketball
reference matches on absolute final margin, combined final points and the
eventual winner’s halftime margin. Use the regulation or overtime pool
matching the verified period count. Divide each feature difference by that
pool’s frozen interquartile range, with a one-point minimum divisor. Average
the observed drama of the 50 nearest games, including all ties at the cutoff
and excluding the target game. Add the known overtime, pregame quality and
upset bonuses. Mark the result with an asterisk. A final alone or an unknown
overtime status uses the final-only estimate.

Historical basketball games outside the weekly CORS archive get a pregame
baseline. At the start of each Eastern calendar day, shrink each team's mean
scoring margin toward its prior with eight games of prior weight. Carry 65%
of the previous consecutive season's shrunk margin into the next season.
Rank the available teams by these point ratings, sharing ranks for ties.
Use the six-point basketball closeness scale and the recorded venue. The score
ledger preserves the date, team identities, pregame quality and BEV.
[Basketball delivery](https://github.com/arkar16/sportsrank/issues/181)

## Estimated AEV: comparable-game method

The owner accepted this approach on 2026-09-29. See the
[reproduction command](../operations/game-excitement.md#acquire-and-prepare-football-evidence)
for the frozen football quarter-score reference.
Estimate typical drama from complete reference games with similar results.
Use quarter scores when available and final scores otherwise. Two games with
the same limited evidence can receive the same estimate even if their actual
drama differed. The estimate does not assert that any particular comeback or
lead change occurred.

Keep the observed quality and surprise bonuses separate from the estimated
drama. For every validated full-data reference game, retain both targets:

```text
D = 80*T + 8*L + 4*R
M = D + 2*O

Known overtime status: AEV* = mean(neighbor D) + 2*O + 3*Q + 3*U
Unknown overtime status: AEV* = mean(neighbor M) + 3*Q + 3*U
```

Unknown overtime is not treated as zero. The second branch estimates its
contribution along with the drama and adds no separate overtime bonus. Q and U
use the same pregame evidence rules as full AEV; neither is a matching feature.
Thus missing flow cannot enlarge the permitted quality or surprise bonuses.
An average of bounded reference targets preserves the 0-100 range.

The reference matches final margin and combined points, plus cumulative margins when all period checkpoints qualify. It compares within the observed overtime group when possible. The 50 nearest eligible games contribute equal weight, including all ties at the cutoff. The target game is excluded. Scaling, distance, missing-data cases and tie behavior can be reproduced from the frozen inputs. [Reference algorithm](../../cfb/excitement_reference.py) · [Boundary cases](../../tests/test_excitement_reference.py)

The held-out season measures the error against games with complete timelines. The public policies record reference checksums, errors and qualification thresholds. [Football policy](../../cfb/cfbd_excitement/policy.json) · [Basketball policy](../../cbb/cbbd_excitement/policy.json) · [Evaluation cases](../../tests/test_excitement_evaluation.py)

## Market evidence

A retrieval timestamp establishes when SportsRank obtained a line. Establishing a pregame market reference also requires evidence that the line was available before play. Excitement and forecast evaluation use their respective accepted policies. [Provider survey](../evidence/2026-10-01-market-provider-coverage.md) · [Original method and comparison design](https://github.com/arkar16/sportsrank/blob/1066999ae3f7d00527032b5b00b3f9d18368d422/docs/plans/2026-game-excitement-scoring-v1.md)

## Official basketball evidence

CollegeBasketballData supplies the games, rosters, scoring plays and both
comparison seasons. The 2024–25 season is reserved for confirmation. A
halftime estimate qualifies for display when its mean absolute error is at
most 7 AEV points, its absolute signed bias is at most 2 points, and
Spearman rank correlation is at least 0.85. Basketball uses a 40-minute clock,
six points for closeness and nine points for a full comeback bonus.
Every verified final can use the final-margin reference. Each public score
shows its evidence level. The versioned reference policy retains the measured
errors and checksum. [Basketball delivery](https://github.com/arkar16/sportsrank/issues/181)


## Games with incomplete pregame information or only a final

Where a qualified pregame spread exists, keep its frozen BEV. Otherwise show
“Pregame baseline”. Use the available pregame team ratings. Integrate a
missing rank uniformly over the pregame field, and average predicted closeness
over the rating prior and values one close-game margin on either side of it.
A qualified football lower-division classification selects that population's
CORS prior. The fallback awards zero upset bonus without a pregame spread.

The “Final score only” estimate averages the drama of reference games nearest
in absolute final margin. Include all ties at the 50th neighbour, omit the
target game, and use verified overtime when known. With unknown overtime the
reference averages the overtime contribution across comparable games. Mean
absolute error is the average distance to the play-by-play AEV, in points on
the same 0–100 scale.

A 0–0 football final determines the regulation score path throughout. For
other football ties, use verified games tied after regulation, remove overtime,
and match on the tied score. The tied score alone has little power to order
those games. Labels distinguish measured play-by-play, period-score estimates
and final-only estimates on the same scale.

## Letter grade calibration

The four [frozen grade scales](../../excitement_grades.py) use reference games
from the ten seasons starting in autumn 2014 through autumn 2023. Football
uses CollegeFootballData and men's basketball uses CollegeBasketballData.
BEV calibration uses qualified pregame CORS spreads and ranks. AEV calibration
uses play-by-play. Baselines and estimates receive grades on the same scale as
the better-documented games in their sport. The AEV asterisk applies to both
the number and its letter.

Sort the reference scores at their published one-decimal precision. For
percentile p and N games, take the score at position ⌈pN/100⌉, counting from one.
The inclusive lower bounds for A+, A, A−, B+, B, B−, C+, C, C−, D+, D, and D−
use percentiles 99, 95, 90, 85, 75, 65, 55, 40, 30, 20, 15, and 10.
Lower scores receive F. The next two completed seasons in each sport were
reserved to check transfer. Ordinary builds reuse the frozen cutoffs.
Changes to the grading scale require a new decision. Exact letter frequencies
can vary by season and by evidence tier.
