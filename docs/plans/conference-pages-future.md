# Conference pages follow-up roadmap

Conference pages use the SQLite serving release. For each sport, canonical
routes are `/{sport}/conferences` for the directory,
`/{sport}/conferences/{slug}` for league history,
`/{sport}/conferences/{year}` for the season comparison and
`/{sport}/conferences/{slug}/{year}` for one league season. Bookmarks to the
earlier HTML files redirect through the legacy route map.
[Serving architecture](../architecture/overview.md)

The season tables show Played SOS, Remaining SOS for active seasons, and
Wins vs. Expected where the archive supports them. Readers can simulate
active conference races and visit the separate playoff or basketball bracket
views. [Archive features #206](https://github.com/arkar16/sportsrank/pull/206) ·
[Conference race rules #218](https://github.com/arkar16/sportsrank/pull/218)

The original roadmap also proposed dedicated upcoming-game and upset lists,
conference postseason summaries, and small-screen standings and navigation
improvements. Scope any further work against the current renderer and a
delivery issue. [Conference renderer](../../web/render_conferences.py)
