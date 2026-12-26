"""Rewrite History: the games that decided the football CORS #1, and a lab that replays any season.

``scripts/rewrite_history.py`` builds the data file and the counts offline. The browser runs the
replays, so a request here costs no more than a page of text.
"""
from __future__ import annotations

from html import escape

from .legacy import PUBLIC_ORIGIN
from .render import _layout, _versioned_asset, sport_crumbs
from .rewrite_history_facts import FACTS, REWRITE_DATA
from .share_card import FEATURE_CARD_ASSETS, share_card_controls

PATH = "/cfb/rewrite-history"
METHOD_PATH = PATH + "/method"
TITLE = "Rewrite History"
SCRIPTS = (REWRITE_DATA, "rewrite-history-engine.js", "replay-seasons.js", "shortest-path.js", "rewrite-history.js")
DEFINITION = (
    "“#1” means first place in the final CORS ranking. It is not the official or AP national champion."
)


def _head(con, *scripts: str) -> tuple[str, ...]:
    # After record-book.css, because these styles adjust it.
    style = _versioned_asset(con, "/cfb/assets/rewrite-history.css")
    return (
        f'<link rel="stylesheet" href="{escape(style)}">',
        *(f'<script src="{escape(_versioned_asset(con, "/cfb/assets/" + name))}" defer></script>' for name in scripts),
    )


def _eras() -> str:
    first, last = FACTS["first"], FACTS["last_final"]
    spans = ((first, 1935), (1936, 1968), (1969, 1997), (1998, last))
    return "".join(f'<option value="{a}-{b}">{a}–{b}</option>' for a, b in spans)


def render_rewrite_history(con) -> str:
    f = FACTS
    body = f"""<p class="edition">College football</p>
<h1>{TITLE}</h1>
<p class="rh-deck">Swap the final score of one game and CORS replays the season. We tried it on every decided game between FBS teams since {f['first']} to find the results that decided who finished #1.</p>
<p class="rh-fine">{DEFINITION} <a href="{METHOD_PATH}">How it works</a></p>
<div class="rh-stats">
<p><strong>{f['flips']:,}</strong> results flipped, {f['first']}–{f['last_final']}</p>
<p><strong>{f['deciders']:,}</strong> put a different team at #1</p>
<p><strong>{f['seasons_with']} of {f['final_seasons']}</strong> seasons had at least one</p>
<p><strong>{f['without']:,}</strong> times, the #1 was not playing</p>
</div>
<nav class="archive-nav rh-jump" aria-label="On this page">
<a href="#deciders">Games that decided #1</a>
<a href="#shortest-path">Shortest Path to #1</a>
<a href="#lab">Flip any game</a>
<a href="#seasons">Season by season</a>
<a href="#aftershocks">Aftershocks</a>
</nav>
<noscript><p class="rh-warning">This page reruns the model in your browser, so it needs JavaScript.</p></noscript>

<section id="deciders" aria-labelledby="deciders-h">
<h2 id="deciders-h">The games that decided #1</h2>
<p class="rh-sub">Swap the score of any game below and a different team finishes first. The closest games come first, with the seasons mixed.</p>
<div class="rh-chips" id="rh-chips" role="group" aria-label="Who was playing in the game">
<button type="button" class="rh-chip" data-kind="all" aria-pressed="true">Every game</button>
<button type="button" class="rh-chip" data-kind="0" aria-pressed="false" title="The #1 against the team that takes its place">Head to head</button>
<button type="button" class="rh-chip" data-kind="1" aria-pressed="false" title="The #1 played, and a third team takes its place">#1 vs. someone else</button>
<button type="button" class="rh-chip" data-kind="away" aria-pressed="false" title="The #1 was not in the game">#1 was not playing</button>
<button type="button" class="rh-chip" data-kind="3" aria-pressed="false" title="Neither the #1 nor the team that takes its place was in the game">Neither was playing</button>
</div>
<form class="rh-controls" id="rh-filters" aria-label="Filter the games">
<label>Era
<select name="era"><option value="all">All seasons</option>{_eras()}</select></label>
<label>Season
<select name="year"><option value="all">Any</option></select></label>
<label>Team
<input type="search" name="team" placeholder="Any team" autocomplete="off" list="rh-teams"></label>
<label>Sort by
<select name="sort">
<option value="mixed">Closest games, seasons mixed</option>
<option value="close">Closest final score</option>
<option value="small">Smallest change needed</option>
<option value="lead">Biggest lead erased</option>
<option value="new">Newest first</option>
<option value="old">Oldest first</option>
</select></label>
<button type="reset" class="rh-btn quiet">Clear</button>
</form>
<datalist id="rh-teams"></datalist>
<p class="rh-count" id="rh-count" role="status">Loading seasons…</p>
<ol class="rh-cards" id="rh-cards"></ol>
<p><button type="button" class="rh-btn" id="rh-more">Show more</button></p>
</section>

<section id="shortest-path" aria-labelledby="rh-path-h">
<h2 id="rh-path-h">Shortest Path to #1</h2>
<p class="rh-sub">How many results would have to change for your team to top CORS? Start with the real season and flip up to six games. Each flip swaps the two final scores.</p>
<form class="rh-controls" id="rh-path-controls" aria-label="Find a path to first place">
<label>Season <select id="rh-path-season"></select></label>
<label>Team <select id="rh-path-team"></select></label>
<label>Games <select id="rh-path-mode" aria-describedby="rh-path-rule">
<option value="plausible">Plausible flips</option>
<option value="any">Any FBS flip</option>
</select></label>
<button type="submit" class="rh-btn" id="rh-path-go">Find path</button>
<button type="button" class="rh-btn quiet" id="rh-path-cancel" hidden>Cancel</button>
<button type="button" class="rh-btn quiet" id="rh-path-reset">Reset</button>
</form>
<p class="rh-note" id="rh-path-rule">Decided FBS games with a final margin of 14 points or fewer.</p>
<p class="rh-note" id="rh-path-status" role="status"></p>
<div id="rh-path-result" aria-live="polite"></div>
</section>

<section id="lab" aria-labelledby="lab-h">
<h2 id="lab-h">Flip any game</h2>
<p class="rh-sub">Pick a season, then a game. Your browser reruns that season with the CORS model. Flip as many games as you like.</p>
<div class="rh-lab">
<div class="rh-picker">
<h3>1. Pick a game</h3>
<form class="rh-controls" id="rh-lab-controls" aria-label="Choose a season and a team">
<div class="rh-season-row">
<button type="button" class="rh-btn quiet" id="rh-prev" aria-label="Previous season">‹</button>
<label>Season <select name="season" id="rh-season"></select></label>
<button type="button" class="rh-btn quiet" id="rh-next" aria-label="Next season">›</button>
</div>
<label>Team <select name="team" id="rh-team"></select></label>
<label>Order <select name="order" id="rh-order">
<option value="threat">Biggest threat to #1</option>
<option value="week">By week</option>
<option value="close">Closest games</option>
</select></label>
</form>
<p class="rh-note" id="rh-season-note"></p>
<div class="table-scroll rh-games" id="rh-games" tabindex="0" role="region" aria-label="Games in this season"></div>
<p class="rh-note" id="rh-games-note"></p>
</div>
<div class="rh-result" id="rh-result" aria-live="polite"></div>
</div>
</section>

<section id="seasons" aria-labelledby="seasons-h">
<h2 id="seasons-h">Paper crowns and iron crowns</h2>
<p class="rh-sub" id="rh-seasons-sub"></p>
<figure class="rh-chart" aria-labelledby="rh-chart-cap">
<figcaption id="rh-chart-cap">Deciding games in each season</figcaption>
<ul class="rh-legend" aria-hidden="true">
<li><i class="played"></i>The #1 was playing</li>
<li><i class="absent"></i>The #1 was not playing</li>
<li><i class="none"></i>No game changes #1</li>
</ul>
<div class="rh-chart-scroll" id="rh-chart" tabindex="0" role="group" aria-label="Chart of deciding games by season. Arrow keys move between seasons."></div>
<p class="rh-note" id="rh-chart-note"></p>
</figure>
<div class="rh-season-card" id="rh-season-card" role="status"></div>
<div class="rh-pair">
<div><h3>Paper crowns</h3><p class="rh-note">The seasons with the most deciding games.</p><ol id="rh-paper"></ol></div>
<div><h3>Iron crowns</h3><p class="rh-note">No single flip changes #1. Listed by the lead left after the worst one.</p><ol id="rh-iron"></ol><p class="rh-note" id="rh-iron-note"></p></div>
</div>
<details id="rh-season-table-box">
<summary>Every season as a table</summary>
<div class="table-scroll" tabindex="0" role="region" aria-label="Every season" id="rh-season-table"></div>
</details>
</section>

<section id="aftershocks" aria-labelledby="aftershocks-h">
<h2 id="aftershocks-h">Aftershocks</h2>
<p class="rh-sub" id="rh-after-sub"></p>
<form class="rh-controls" id="rh-after-filters" aria-label="Filter the aftershocks">
<label>Show
<select name="view">
<option value="best">Longest reach into each season</option>
<option value="reach">Every aftershock, longest reach first</option>
<option value="clear">No dead heats, longest reach first</option>
<option value="close">Every aftershock, closest games first</option>
<option value="multi">Changed #1 in more than one season</option>
</select></label>
<label>Season it lands in
<select name="lands"><option value="all">Any</option></select></label>
</form>
<p class="rh-count" id="rh-after-count" role="status"></p>
<ol class="rh-cards" id="rh-after"></ol>
<p><button type="button" class="rh-btn" id="rh-after-more">Show more</button></p>
</section>
<div class="rh-tip" id="rh-tip" hidden></div>"""
    share = share_card_controls(
        "rewrite-history-card",
        filename="sportsrank-cfb-rewrite-history.png",
        canonical_url=PUBLIC_ORIGIN + PATH,
        eyebrow="College football · Rewrite History",
        title="Games that decided CORS #1",
        headline=f"{f['deciders']:,} season-deciding games",
        subtitle=f"Flip any result since {f['first']} and CORS replays the year.",
        rows=(("Seasons", f"{f['first']}–present"), ("Deciders", f"{f['deciders']:,}")),
    )
    head = (
        *_head(con, *SCRIPTS),
        *(f'<script src="{escape(_versioned_asset(con, p))}" defer></script>'
          for p in FEATURE_CARD_ASSETS if p.endswith(".js")),
        f'<link rel="stylesheet" href="{escape(_versioned_asset(con, FEATURE_CARD_ASSETS[0]))}">',
    )
    return _layout(
        con, f"{TITLE}: the games that decided CORS #1 | SportsRank", share + body,
        active="rewrite-history", body_class="record-book rewrite-history",
        description=(
            f"Flip one college football result and CORS replays the season. {f['deciders']:,} games since "
            f"{f['first']} decided who finished #1."
        ),
        canonical_path=PATH, extra_head=head,
        breadcrumbs=sport_crumbs("cfb", (PATH, TITLE)),
    )


def render_rewrite_method(con) -> str:
    f = FACTS
    live = f["live"]
    live_note = (
        f"<li><strong>{live['year']}.</strong> The season is unfinished and the data here stops after Week {live['week']}. "
        "You can flip its games, but none of them count as deciding games.</li>"
        if live else ""
    )
    body = f"""<p class="edition">College football · CORS {escape(f['model'])}</p>
<h1>How {TITLE} works</h1>
<p class="rh-fine">{DEFINITION}</p>
<ul class="rh-method">
<li><strong>The flip.</strong> The two final scores trade places, so a 21–20 win becomes a 20–21 loss. Nothing else about the season changes. Ties have nothing to flip, and games against teams outside FBS are left alone.</li>
<li><strong>The replay.</strong> Each flipped season is replayed with the published CORS model, starting from the ratings it carried into that season. Replaying a season with no flip returns its final ranking exactly.</li>
<li><strong>Deciding games.</strong> A game decides #1 when swapping its score puts a different team first in that season’s final ranking.</li>
<li><strong>Order.</strong> Games decided by three points or fewer come first, then games decided by eight or fewer, then the rest by margin. Within a group, each season gets one game before any season gets a second. Games that change #1 even if the loser wins by only one point go ahead of those that need more.</li>
<li><strong>Smallest change.</strong> We gave the loser one more point at a time, up to the full swap, and noted when #1 first changed hands. CORS reads margins, so sometimes the winner only had to win by less. Sometimes a smaller change puts a different team first than the full swap does.</li>
<li><strong>Lead erased.</strong> How far the real #1 finished ahead of the team that takes its place at the smallest change, in CORS points.</li>
<li><strong>Dead heats.</strong> CORS is published to two decimals. When two teams finish level, the ranking lists the one with more wins first, then the one with fewer losses. A flip that changes #1 only on that tiebreak still counts, and is labeled a dead heat. That covers {f['dead_heats']:,} of the {f['deciders']:,} deciding games.</li>
<li><strong>Aftershocks.</strong> Every flip was followed into the next season, and further while the leftover change looked large enough to matter. That cut-off is a judgment, so there may be a few more than the {f['aftershocks']:,} listed.</li>
{live_note}
</ul>
<p class="rh-note">Built {escape(f['built'])}. {escape(f['verified'])}</p>
<p><a href="{PATH}">Back to {TITLE}</a></p>"""
    return _layout(
        con, f"How {TITLE} works | SportsRank", body,
        active="rewrite-history", body_class="record-book rewrite-history",
        description="How SportsRank flips one college football result, replays the season and finds the games that decided the CORS #1.",
        canonical_path=METHOD_PATH, extra_head=_head(con),
        breadcrumbs=sport_crumbs("cfb", (PATH, TITLE), (METHOD_PATH, "How it works")),
    )
