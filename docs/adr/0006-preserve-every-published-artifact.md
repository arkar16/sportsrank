---
status: accepted
---

# Preserve every published artifact

Every published weekly and final ranking, spread, result, and supporting page will remain publicly addressable indefinitely at one canonical URL with its last-update timestamp. Corrected upstream data may update the page at that URL; immutable Release archives retain earlier revisions. Storage and release-generation mechanisms may change, but migrations must preserve the complete public record and URL compatibility rather than retaining only final rankings or recent seasons.

[ADR-0033](0033-serve-dynamic-html-from-sqlite.md) preserves published HTML
addresses through permanent redirects to the corresponding archive views.
Its public data amendment governs retired machine-readable downloads.

When the provider confirms an unplayed men's basketball game was cancelled, preserve its recorded pick and pregame BEV as history. Label the game **Cancelled** in forecasts and on both teams’ schedules. A cancellation ends pricing and removes the game from projections and grading. Keep earlier dated editions as issued. This lets readers see what SportsRank picked even though the game produced no result. [Owner decision](https://github.com/arkar16/sportsrank/issues/211)
