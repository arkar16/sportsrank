---
status: accepted
---

# Rank impactful games using a separate measure for each question

The football and men’s basketball record books rank completed games. All-time uses the FINAL checkpoint of each closed season. Selecting the active season uses its latest available ranking. A conference filter uses membership in the game’s season. The historical filter treats a program as an entrant in its first ranked season after the sport’s initial archive season. The entrant filter removes games involving either such team.

| Table | Measure, in descending order |
| --- | --- |
| Best wins | Opponent’s closing CORS plus `4 × log10(1 + winning margin)`. Both teams must have individual ratings. The log term limits blowout credit. Historical neutral-site flags are uneven, so this measure has no venue term. |
| Worst losses | Loser’s closing CORS minus winner’s closing CORS, plus league home advantage when the loser hosted, minus it when the loser visited, zero on a neutral site. Both teams must have individual ratings. |
| Non-FBS losses | For football, rank the FBS loser by its closing rating when the winning opponent played outside that season’s rated field. |
| Biggest pregame CORS upsets | The eventual winner’s positive pregame handicap. Use the archived forecast at the eligible pregame checkpoint, including early weeks. Guide-only early football seasons qualify when their preserved spread exists. Missing forecasts, pick’ems and ties are ineligible. |
| Marquee matchups | Sum of both closing ratings. Ties qualify. The score and venue do not enter the measure. |
| Biggest single-game rating swings | Maximum absolute individual Kalman change recorded for the game. Display both available signed changes. No weekly rating difference substitutes for a missing observation. |

Ties in a metric resolve by archived game order. Show 25 games per table by default, expandable to 50 or 100. Keep BEV, AEV, grade and game-guide links alongside the measures when available. Historical benchmarks in the [design study](https://github.com/arkar16/sportsrank/blob/1066999ae3f7d00527032b5b00b3f9d18368d422/docs/plans/impactful-cors-games.md) identify matchups and their model vintage. A new model release may change values or their order.

Pregame reconstruction follows [ADR-0020](0020-preserve-pregame-boundaries-for-matchup-estimates.md). FINAL is a retrospective measure of quality. A separately labeled hypothetical pairing may compare archived checkpoints across eras.
