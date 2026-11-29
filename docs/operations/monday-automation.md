# Football model contest

GitHub Actions is the current writer. The
[hosted archive runbook](../plans/hosted-weekly-archive-pipeline.md) owns the
schedule, source accounting and archive promotion. The October T3 Monday
operation is historical. [Original operation #48](https://github.com/arkar16/sportsrank/issues/48)

## Submit the model contest

The hosted acquisition step uses the separate `CFBD_PRED_API` credential.
It matches provider game ID, season, phase, provider week, teams and known
future kickoff against the retained source. The contest uses the signed home
handicap, the negative of the predicted home margin. The market ATS
comparison is a separate evaluation. [Sign and mapping evidence](https://github.com/arkar16/sportsrank/issues/47)

[scripts/hosted_contest.py](../../scripts/hosted_contest.py) reads the slate
and submits only missing eligible picks to the authenticated CFBD contest.
Identical existing picks survive and conflicts stop the submission. The
season coordinator and `state/contest/{year}/{date}.json` record intent
before the POST. The writer rechecks kickoff immediately before sending picks.

## Verify or resume

Exact GET readback establishes the result for each intended pick. A timeout
or uncertain submission is reconciled by reading the remote slate. The
coordinator resolves a pending attempt before any later submission. Keep
request and contest evidence in private state.

Report the exact contest result and the verified public release as separate
outcomes in the delivery issue. For a website failure after contest acceptance,
reconcile the release and reuse the retained input without repeating the
confirmed submission. [Publication runbook](direct-publication.md)
