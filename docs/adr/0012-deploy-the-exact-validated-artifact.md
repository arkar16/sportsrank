---
status: accepted
---

# Deploy the exact validated artifact

The sealed static artifact procedure below was retired on October 20 under
[ADR-0026](0026-restore-direct-static-publication.md). Use the
[Cloud Run publication runbook](../operations/direct-publication.md) for
the current validation and deployment sequence under
[ADR-0033](0033-serve-dynamic-html-from-sqlite.md).


Production publication will deploy the same content-addressed static-site artifact that passed validation for an immutable commit SHA, with separate approval gates before remote review and before Firebase production. Mutable-ref re-checkouts and direct hosting commands are not publication paths because they can deploy content other than what reviewers and validators approved.
