---
status: accepted
---

# Bind publication to verified live content

For the first recovery, the owner accepted a complete verified Firebase capture as the publication baseline even when the deployed source commit was unknown. A later import commit identifies the capture. The first capture remains the authority for historical public bytes. Each successor needs its own verified package and current live identity. [Historical decision and amendments](https://github.com/arkar16/sportsrank/blob/1066999ae3f7d00527032b5b00b3f9d18368d422/docs/adr/0016-bind-publication-to-verified-live-content.md) · [Baseline verification](../../tests/test_baseline_publication.py) · [Successor verification](../../tests/test_successor_baseline.py)

A provider can deploy successfully before a later check fails. The owner accepted that a suspect release may stay live while the operator reconciles it and obtains a recovery decision. The October credential repair allowed long verifications to renew the same protected identity. Its authorization applied to that recovery. [Credential repair](https://github.com/arkar16/sportsrank/issues/66) · [Routine weekly authority](0025-authorize-routine-weekly-publication.md)

The sealed procedure was superseded. Current publication and owner approval are described in the operating runbook. [Publication decision](0026-restore-direct-static-publication.md) · [Publication runbook](../operations/direct-publication.md)
