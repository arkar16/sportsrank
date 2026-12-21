---
status: accepted
---

# Publish Estimated NET alongside men’s basketball CORS

SportsRank labels this independent estimate of NCAA NET wherever it appears.
It has no role in CORS ratings, spreads, forecasts, CORS WAB, CORS quadrant
records, bracket selection or conference rules. The NET table and team summary
use opponents’ Estimated NET ranks for their own quadrants. The default Bubble
Watch retains its CORS quadrants and shows Estimated NET for comparison.

`net-est-v1` follows [@bchare’s 2026–27 reconstruction](https://github.com/bchare/ncaabball/blob/fd6a18509d68489f70dc0aef4c0533c3cdb849cd/Estimate_NET.py).
Both perspectives of each visible D-I final enter the team value fit. Games
with two validated boxes also enter efficiency. Each side’s possessions equal
FGA − ORB + TOV + 0.475 × FTA. Centered ridge regression with unit penalty
fits the scoring difference per 100 possessions against team, opponent and
site indicators with an unpenalized intercept.

Team value uses Bradley–Terry logistic regression with a site term, no
intercept and C = 10. Each team also wins and loses once on a neutral court
against a shared fictional team, each observation weighted by games played
divided by 30. NumPy solves the weighted loss by damped Newton steps with
backtracking until every absolute gradient component is below 1e-10. Rank
the blend of 30% efficiency and 70% value, sharing the best place on ties.

`net-est-v2` adds [Estimated NCAA WAB](https://github.com/bchare/ncaabball/blob/fd6a18509d68489f70dc0aef4c0533c3cdb849cd/Estimate_WAB.py).
Separate unit-penalty ridge fits for offense and defense use the same validated
boxes without a site term. Order the efficiency pairs by Pythagorean strength
(exponent 11.5), then assign them by Estimated NET rank. For every counted
game, apply the 1.013 and 0.987 site factors and use Log5 to compare the
opponent with the 55th-strongest team. The `/cbb/bubble?view=net` comparison
orders the at-large pool by these wins above bubble and shows Estimated NET
quadrants, keeping the conference leaders and bid count fixed.

The [hosted update](0036-run-scheduled-updates-on-google.md) reuses retained
fixture identifiers and fetches missing boxes from unmetered ESPN summaries.
Staging also accepts local sportsdataverse team boxes. No extra CBBD requests
are needed. Check team identities and both scores before accepting a pair.
Keep source IDs, boxes and dated fits in optional private v3 archive tables.
The [serving export](0033-serve-dynamic-html-from-sqlite.md) publishes only
the latest estimate per season, movement since the previous date, coverage
and records. Same-day reruns share a baseline. Each fit also exports the
bubble strength (`bubble_pythag`) and each team’s rank-assigned efficiencies
(`net_off_eff`, `net_def_eff`). Team schedules and Bubble Watch NET scenarios
use these values for per-game Log5 credit without refitting at request time.

Keep the last good estimate when coverage is below 95%, any participating
team lacks a box, or a fit fails. Disclose partial coverage and the date of
the estimate. Acquisition failures are recorded separately so grading and
publication can continue.
