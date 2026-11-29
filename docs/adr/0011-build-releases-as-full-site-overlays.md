---
status: accepted
---

# Build Releases as immutable full-site overlays

[ADR-0033](0033-serve-dynamic-html-from-sqlite.md) replaces this static
assembly procedure with a complete archive-backed serving release and a
legacy URL sweep. The overlay contract below documents historical releases.

Every candidate Release will begin as a complete overlay of the Published Site and may change only artifacts independently derived as owned by its Ranking Run. Validation will derive the expected graph from the trusted snapshot and run target rather than accepting the manifest's claims, preserving all prior public paths and unchanged legacy artifacts even when a current run generates only part of the site.

[ADR-0017](0017-preserve-firebase-managed-resource-behavior.md) defines the two
Firebase-managed resources whose availability and app identity are preserved
separately from application bytes. It permits no broader exclusion.
