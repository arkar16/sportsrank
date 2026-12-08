---
status: accepted
---

# Evaluate CORS forecasts against outcomes and market lines

The owner selected scoring-margin accuracy as the first measure of CORS improvement. MAE expresses the typical error in points. RMSE gives larger misses more weight. Straight-up results, coverage of CORS's own line and Market ATS answer separate questions. Improving on the existing model is worthwhile even before CORS beats a bookmaker. Probability calibration and tuning the ratings were deferred. [Original decisions and examples](https://github.com/arkar16/sportsrank/blob/1066999ae3f7d00527032b5b00b3f9d18368d422/docs/adr/0019-evaluate-predictions-against-market-lines.md)

## Which forecast to grade

The issued record uses the last verified forecast published before kickoff, including a documented pregame correction. Keep the original forecast when a final score changes. The owner attested to the exact retained 2026 weekly spread pages for the initial upgrade. Other issued forecasts require their own evidence. [Forecast records](../../cfb/forecast_record.py) · [Issued forecast acceptance](../../tests/test_forecast_acceptance_independent.py)

Recreational performance also covers completed historical games. Preserve a saved spread at its original precision. Fill a gap from the eligible preceding checkpoint using the archived precision. Keep provenance available internally. The owner selected ordinary dated reference pages without a reconstruction banner. [Pregame boundary](0020-preserve-pregame-boundaries-for-matchup-estimates.md) · [Offline performance tests](../../tests/test_backforecast.py) · [Presentation decision](https://github.com/arkar16/sportsrank/issues/71)

## Comparison population

The original football evaluation covers FBS opponents, including Week 0 and postseason. Natural margins preserve small advantages and real pushes. An exact pick’em has no selected winner and still contributes to margin error. An unknown winner on a retained rounded-zero forecast has its own disposition. Missing forecasts and unfinished games stay visible. Weekly and season metrics aggregate individual games. [Independent grading cases](../../tests/test_forecast_record.py)

A consistent bookmaker series matters more than filling every gap. Use teamrankings in 2013–2020 and Bovada from 2021, taking the selected provider's returned spread. Retrieval time records provenance. An equal line gives no pick. Every nonzero advantage selects a side. Pushes are counted separately. Compare CORS and bookmaker errors on the same completed games. Excitement scoring has its own market policy. [Provider survey](../evidence/2026-10-01-market-provider-coverage.md) · [Comparison and stress cases](../../tests/test_market_lines.py)
