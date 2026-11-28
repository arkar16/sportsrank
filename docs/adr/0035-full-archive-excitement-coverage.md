---
status: proposed
---

# Preserve evidence tiers across the full game excitement archive

## Decision for owner review

Use the CollegeFootballData and CollegeBasketballData fixture inventories as the denominators for excitement coverage, including games outside the ranked weekly guides. A scheduled fixture qualifies for Before Excitement Value (BEV). A verified played final qualifies for After Excitement Value (AEV). The 0–100 scale, frozen pregame editions and existing measured scores carry forward under [ADR-0021](0021-define-versioned-game-excitement-scores.md).

The current archives already have numerical BEV for every fixture row and AEV for every row with two final scores. Older seasons depend heavily on final-score estimates. A reader comparing two close finals needs to know which game's drama was observed. [Offline coverage and masking study](../evidence/2026-11-full-excitement-coverage.md)

## Before the game

Use the retained pregame checkpoint and Model Spread when available. Reconstruct a missing checkpoint only from information available strictly before kickoff or tipoff. When only the season is known, use the season-opening baseline and label that cutoff. Record the model version, fixture identity, checkpoint and basis with the score. Preserve a previously issued BEV when later evidence arrives.

If either team is unrated, use the rated side's pregame information and the missing side's sport- and classification-appropriate prior. This includes FCS or historically unclassified football opponents and non-Division I basketball opponents. If neither side has a rating, integrate both missing ranks and strengths over their season-opening priors. Use the known pregame venue, keep the upset bonus at zero without a qualified spread and label the result **Pregame baseline**. A prior supplies anticipated appeal without assigning a fictional team rank. [Pregame prior calculation](../plans/2026-game-excitement-scoring-v1.md#games-with-incomplete-pregame-information-or-only-a-final)

## After the game

Select the richest qualified evidence for the same fixture and official score. Carry the basis beside the number and grade on each reader surface, including combined rankings. An estimate displays its asterisk on the numeric score, for example `62.4* · Final-score estimate`.

| Evidence | Public basis | Rule |
| --- | --- | --- |
| Verified score-and-clock timeline | Play-by-play | Preserve the measured AEV, scoring version and source. A fallback never replaces this value. |
| Verified period totals and overtime status | Quarter scores* (football) or Halftime score* (basketball) | Use the sport's qualified, frozen period reference. |
| Verified ordinary final | Final-score estimate* | Estimate drama from comparable measured games in the same sport. Apply known pregame quality and surprise separately. Record the reference version, support and overtime basis. |

A verified historical football tie has no winning side. A regulation 0–0 final fixes sustained suspense at 80 points, plus the known pregame quality component. Lead-change, winner-comeback, upset and overtime bonuses are zero. Keep the starred final-score label. For other regulation ties, match on the tied score using verified regulation-only paths, including modern games tied at the end of regulation with all overtime action removed. The archive has no measured historical tied-final sample to validate their relative ordering.

A modern game that went to overtime retains its verified winner and actual overtime evidence. Apply the overtime bonus once where the method calls for it. With unknown overtime status, use the average overtime contribution across comparable measured games in the all-status reference. A close or high-scoring final alone cannot establish overtime. A tied basketball score requires disposition or score verification. [Scoring and tie rules](../plans/2026-game-excitement-scoring-v1.md)

Exclude provider-confirmed Canceled Games, outstanding postponements, administrative forfeits, conflicting identities or scores, and games without a verified played final from AEV. Retain any legitimate pregame BEV and the source disposition. A rescheduled fixture can qualify after its actual game is verified. Reconcile provider identity, sides, date and rematches before counting it. An aggregate team record cannot establish an individual game.

## Acceptance and authority

- **Coverage.** Account for every identified scheduled fixture and every verified played final. Require numerical BEV for 100% of the former and numerical AEV with basis for 100% of the latter. Reconcile game, team, season and leader surfaces using stable fixture identity. Report unmatched identities and disposition gaps separately.
- **Accuracy.** Mask richer evidence on whole held-out seasons, fitting each reference only on earlier measured games of the same sport. Report sample sizes, MAE, signed bias, Spearman correlation and 80th/95th percentile absolute errors. Check eras, ties, verified overtime and the support of the reference. A missing comparison sample leaves the error bound unknown. The football quarter gates are MAE ≤5, absolute bias ≤2 and rank correlation ≥0.90. The basketball halftime gates are MAE ≤7, absolute bias ≤2 and rank correlation ≥0.85. Final-score estimates need a separate accuracy decision. [ADR-0021](0021-define-versioned-game-excitement-scores.md)
- **Owner decision.** Review the wording of the final-score label, uncertainty presentation and release bounds for a future replacement reference. The held-out results characterize the candidate estimators. They do not certify an error range for every historical game. Changes to published scores, frozen references, production parameters or publication require their own authorized delivery. [Investigation #185](https://github.com/arkar16/sportsrank/issues/185)
