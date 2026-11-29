---
status: superseded by ADR-0033
---

# Use SQLite behind static Releases

[ADR-0033](0033-serve-dynamic-html-from-sqlite.md) supersedes this decision.
The read-only release database now supplies the public runtime.

SportsRank will move structured source data, calculated rankings, spreads, and publication metadata into SQLite on the Raspberry Pi while continuing to publish static files to Firebase. The database is generation-time state rather than a website runtime dependency; generated HTML will leave Git only after database backups, immutable Release archives, Firebase publication, and URL compatibility have been proven end to end.
