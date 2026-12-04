# History storage and replay

The owner wants formula changes to be replayable over historical inputs. Presentation changes should be able to render stored results without acquiring new data. A correction to program identity or a source input changes which prior results can be reused. [Import proposal](../adr/0022-import-legacy-history-with-explicit-provenance.md) · [Reuse proposal](../adr/0023-reuse-versioned-inputs-and-ranking-results.md)

The internal representation for season-scoped aliases and provider IDs, and the workload threshold for cross-run checkpoint reuse, were left open. Public program identity has its own decision. [Program histories](../adr/0027-preserve-program-history-across-seasons.md)

The September measurements and the original MacBook and Pi planning assumptions remain available for historical comparison. The subsequent serving release decision records the adoption of SQLite. [Original measurements](https://github.com/arkar16/sportsrank/blob/1066999ae3f7d00527032b5b00b3f9d18368d422/docs/plans/history-storage-and-performance.md) · [Serving architecture](../adr/0033-serve-dynamic-html-from-sqlite.md)
