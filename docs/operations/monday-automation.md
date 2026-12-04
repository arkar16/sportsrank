# Football contest and weekly recovery

The original Monday T3 timer was retired. Current schedules and recovery procedures are documented with the archive jobs. [Hosted update procedure](../plans/hosted-weekly-archive-pipeline.md) · [Archive job operations](cloud-run-archive-jobs.md)

## Submit the model contest

The contest accepts the negative of the predicted home margin. The attempt journal records what was sent. After an uncertain submission, use authenticated readback to reconcile each intended pick. A conflicting pick or a game that has already begun requires an operator decision. [Contest implementation](../../scripts/hosted_contest.py) · [Sign and mapping evidence](https://github.com/arkar16/sportsrank/issues/47)

Website verification and contest readback have separate receipts. Reconcile the affected destination before authorizing a retry. [Original operating agreement](https://github.com/arkar16/sportsrank/blob/1066999ae3f7d00527032b5b00b3f9d18368d422/docs/operations/monday-automation.md)
