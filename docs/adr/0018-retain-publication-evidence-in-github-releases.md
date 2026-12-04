---
status: accepted
---

# Retain evidence for sealed historical releases

The owner selected immutable GitHub releases for the public evidence of the September 2026 sealed publication procedure. A runner could disappear between a provider write and its receipt. A durable attempt identity and an independent readback made that outcome recoverable. The operator accepted the additional dispatch and evidence cost for that procedure. [Original decision, amendments and alternative storage designs](https://github.com/arkar16/sportsrank/blob/1066999ae3f7d00527032b5b00b3f9d18368d422/docs/adr/0018-retain-publication-evidence-in-github-releases.md)

The owner chose local private retention for raw snapshots, original prepared packages and provider records. A public receipt may identify the private evidence by digest. The same season can have multiple verified source versions. A successor baseline and the original historical capture have distinct provenance and both can be needed to validate a corrected release. These choices retain auditability without publishing licensed raw inputs. [Private-input checks](../../tests/test_private_inputs.py) · [Successor baseline checks](../../tests/test_successor_baseline.py)

The sealed procedure remains relevant to historical inspection. Direct publication replaced it for routine operations. [Change of publication authority](0026-restore-direct-static-publication.md) · [Current procedure](../operations/direct-publication.md)
