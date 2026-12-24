"""Poll Mixer ("Build Your Own CORS"): interactive client-side CFB ranking tuner.

Uses the packed season archive from ``rewrite-history-data.js`` and the parameterized
CORS v1.1.0 browser engine in ``rewrite-history-engine.js`` so every dial change
replays a full season locally in tens of milliseconds without altering published CORS.
"""
from __future__ import annotations

from collections.abc import Mapping
from html import escape
import math

from .render import _layout, _versioned_asset, sport_crumbs
from .rewrite_history_facts import FACTS

PATH = "/cfb/poll-mixer"
TITLE = "Poll Mixer"
HEADLINE = "Build Your Own CORS"
# Defer preserves execution order: archive data, replay engine, then page controller.
SCRIPTS = ("rewrite-history-data.js", "rewrite-history-engine.js", "poll-mixer.js")

_ALLOWED_CAPS = frozenset({7, 14, 21, 28})

PRESETS: tuple[tuple[str, str, str], ...] = (
    ("standard", "Standard CORS", "Published CORS v1.1.0 settings"),
    ("zero-preseason", "Zero Preseason", "Blank slate — no carry-over from prior seasons"),
    ("cap-14", "No Style Points (Cap 14)", "Margins capped at 14 points — blowouts don’t run up the score"),
    ("recency", "What Have You Done Lately?", "Heavy late-season recency weighting"),
    ("win-only", "Win/Loss Only", "Binary wins and losses only — margin of victory ignored"),
    ("zero-pre-cap-14", "Zero Preseason + Cap 14", "Blank slate plus a 14-point blowout cap"),
)

STYLE_MODES: tuple[tuple[str, str], ...] = (
    ("win", "Win/Loss only"),
    ("7", "Cap 7"),
    ("14", "Cap 14"),
    ("21", "Cap 21"),
    ("28", "Cap 28"),
    ("full", "Full Margin"),
)


def _latest_year() -> int:
    live = FACTS.get("live")
    if isinstance(live, Mapping) and isinstance(live.get("year"), int):
        return max(int(FACTS["last_final"]), int(live["year"]))
    return int(FACTS["last_final"])


def _sanitize_query(query: Mapping[str, object] | None) -> dict[str, str]:
    """Extract strictly validated initial dial hints from query parameters.

    Any malformed, out-of-range, or hostile value is silently ignored so untrusted
    input is never reflected into HTML or script state.
    """
    if not isinstance(query, Mapping):
        return {}
    out: dict[str, str] = {}
    first_year = int(FACTS["first"])
    last_year = _latest_year()

    raw_year = query.get("year")
    if isinstance(raw_year, (str, int)):
        try:
            year = int(str(raw_year).strip())
        except ValueError:
            year = -1
        if first_year <= year <= last_year:
            out["year"] = str(year)

    raw_pre = query.get("pre")
    if isinstance(raw_pre, (str, int, float)):
        try:
            pre_f = float(str(raw_pre).strip())
        except ValueError:
            pre = -1
        else:
            pre = int(round(pre_f)) if math.isfinite(pre_f) else -1
        if 0 <= pre <= 150:
            out["pre"] = str(pre)

    raw_win = query.get("win")
    if isinstance(raw_win, (str, int, bool)):
        token = str(raw_win).strip().lower()
        if token in ("1", "true", "yes"):
            out["win"] = "1"

    if "win" not in out:
        raw_cap = query.get("cap")
        if isinstance(raw_cap, (str, int)):
            try:
                cap = int(str(raw_cap).strip())
            except ValueError:
                cap = -1
            if cap in _ALLOWED_CAPS:
                out["cap"] = str(cap)

    raw_rec = query.get("rec")
    if isinstance(raw_rec, (str, int, float)):
        try:
            rec = float(str(raw_rec).strip())
        except ValueError:
            rec = -1.0
        if math.isfinite(rec) and 0.0 <= rec <= 4.0:
            out["rec"] = f"{rec:.1f}"

    raw_hfa = query.get("hfa")
    if isinstance(raw_hfa, (str, int, float)):
        token = str(raw_hfa).strip().lower()
        if token not in ("", "std", "auto", "default"):
            try:
                hfa = float(token)
            except ValueError:
                hfa = -1.0
            if math.isfinite(hfa) and 0.0 <= hfa <= 6.0:
                out["hfa"] = f"{hfa:.2f}"

    raw_fcs = query.get("fcs")
    if isinstance(raw_fcs, (str, int, bool)):
        token = str(raw_fcs).strip().lower()
        if token in ("0", "false", "no"):
            out["fcs"] = "0"
        elif token in ("1", "true", "yes"):
            out["fcs"] = "1"

    return out


def _head(con, *scripts: str) -> tuple[str, ...]:
    style = _versioned_asset(con, "/cfb/assets/poll-mixer.css")
    return (
        f'<link rel="stylesheet" href="{escape(style, quote=True)}">',
        *(
            f'<script src="{escape(_versioned_asset(con, "/cfb/assets/" + name), quote=True)}" defer></script>'
            for name in scripts
        ),
    )


def render_poll_mixer(con, query: Mapping[str, object] | None = None) -> str:
    f = FACTS
    first_year = int(f["first"])
    last_year = _latest_year()
    init = _sanitize_query(query)
    init_attrs = "".join(
        f' data-init-{escape(key, quote=True)}="{escape(val, quote=True)}"'
        for key, val in sorted(init.items())
    )

    preset_buttons = "".join(
        f'<button type="button" class="pm-preset" data-preset="{escape(pid, quote=True)}" '
        f'title="{escape(tip, quote=True)}" aria-pressed="{"true" if pid == "standard" else "false"}">'
        f"{escape(label)}</button>"
        for pid, label, tip in PRESETS
    )

    style_buttons = "".join(
        f'<button type="button" class="pm-seg" data-style="{escape(val, quote=True)}" '
        f'aria-pressed="{"true" if val == "full" else "false"}">{escape(label)}</button>'
        for val, label in STYLE_MODES
    )

    body = f"""<div id="pm-app" class="pm-app"{init_attrs}>
<p class="edition">College football · Interactive poll lab</p>
<h1>{HEADLINE}</h1>
<p class="pm-deck">Argue with the computer, then make it agree with you. Dial preseason memory, style points, recency, home-field boost and FCS games up or down to replay any FBS season since {first_year} right in your browser.</p>
<p class="pm-fine">Published CORS ({escape(str(f['model']))}) is never modified. Every reshuffle runs locally against the official archive so you can compare your poll side-by-side with standard CORS.</p>

<noscript><p class="pm-warning">Poll Mixer replays the season in your browser, so it requires JavaScript.</p></noscript>

<section class="pm-studio" aria-labelledby="pm-controls-h">
  <div class="pm-studio-bar">
    <h2 id="pm-controls-h">Tune your poll</h2>
    <div class="pm-season-picker" aria-label="Choose a season">
      <button type="button" class="pm-btn quiet" id="pm-prev-year" aria-label="Previous season">‹</button>
      <label class="pm-season-label">Season
        <select id="pm-season" name="season" aria-label="Season"></select>
      </label>
      <button type="button" class="pm-btn quiet" id="pm-next-year" aria-label="Next season">›</button>
    </div>
  </div>
  <p class="pm-note" id="pm-season-note">Loading archive ({first_year}–{last_year})…</p>

  <div class="pm-presets-wrap">
    <span class="pm-kicker">One-tap presets</span>
    <div class="pm-presets" id="pm-presets" role="group" aria-label="Poll presets">{preset_buttons}</div>
  </div>

  <div class="pm-dials" role="region" aria-label="Poll parameters">
    <div class="pm-dial">
      <div class="pm-dial-head">
        <label for="pm-preseason">1. Preseason memory</label>
        <output id="pm-preseason-out" for="pm-preseason">100% · Standard</output>
      </div>
      <input type="range" id="pm-preseason" min="0" max="150" step="5" value="100">
      <div class="pm-scale" aria-hidden="true"><span>0% Blank slate</span><span>100% Standard</span><span>150% Sticky</span></div>
      <p class="pm-dial-help">How much last season’s reputation carries into Week 1.</p>
    </div>

    <div class="pm-dial pm-dial-wide">
      <div class="pm-dial-head">
        <span class="pm-dial-title" id="pm-style-label">2. Style points / blowout cap</span>
        <output id="pm-style-out">Full Margin</output>
      </div>
      <div class="pm-seg-group" id="pm-style-group" role="group" aria-labelledby="pm-style-label">{style_buttons}</div>
      <p class="pm-dial-help">Reward big margins, cap blowouts at a score limit, or judge games strictly on winning and losing.</p>
    </div>

    <div class="pm-dial">
      <div class="pm-dial-head">
        <label for="pm-recency">3. Recent games matter more</label>
        <output id="pm-recency-out" for="pm-recency">Standard</output>
      </div>
      <input type="range" id="pm-recency" min="0" max="40" step="1" value="13">
      <div class="pm-scale" aria-hidden="true"><span>Steady</span><span>Standard</span><span>Heavy recency</span></div>
      <p class="pm-dial-help">How fast early-season results fade as November and bowl games arrive.</p>
    </div>

    <div class="pm-dial">
      <div class="pm-dial-head">
        <label for="pm-hfa">4. Home-field boost</label>
        <output id="pm-hfa-out" for="pm-hfa">Season standard</output>
      </div>
      <div class="pm-hfa-row">
        <label class="pm-check"><input type="checkbox" id="pm-hfa-auto" checked> Use season standard</label>
        <input type="range" id="pm-hfa" min="0" max="6" step="0.25" value="2.5" aria-label="Custom home-field points">
      </div>
      <div class="pm-scale" aria-hidden="true"><span>0 pts (Neutral)</span><span>3 pts</span><span>6 pts (Huge edge)</span></div>
      <p class="pm-dial-help">Expected points given to the home team on non-neutral fields.</p>
    </div>

    <div class="pm-dial">
      <div class="pm-dial-head">
        <span class="pm-dial-title" id="pm-fcs-label">5. FCS games</span>
        <output id="pm-fcs-out">Included</output>
      </div>
      <div class="pm-seg-group pm-seg-binary" id="pm-fcs-group" role="group" aria-labelledby="pm-fcs-label">
        <button type="button" class="pm-seg" data-fcs="1" aria-pressed="true">Include</button>
        <button type="button" class="pm-seg" data-fcs="0" aria-pressed="false">Exclude</button>
      </div>
      <p class="pm-dial-help">Count or ignore games against FCS and lower-division opponents.</p>
    </div>
  </div>

  <div class="pm-actions">
    <button type="button" class="pm-btn" id="pm-copy-link">Copy link</button>
    <button type="button" class="pm-btn quiet" id="pm-save-card" hidden>Save image</button>
    <button type="button" class="pm-btn quiet" id="pm-share-card" hidden>Share image</button>
    <button type="button" class="pm-btn quiet" id="pm-reset">Reset to Standard CORS</button>
    <span class="pm-status" id="pm-status" role="status" aria-live="polite"></span>
  </div>
</section>

<section class="pm-highlights" aria-labelledby="pm-verdict-h">
  <div class="pm-verdict" id="pm-verdict" aria-live="polite">
    <div class="pm-verdict-top">
      <span class="pm-badge" id="pm-top1-badge">Standard CORS</span>
      <span class="pm-recipe" id="pm-recipe"></span>
    </div>
    <h2 id="pm-verdict-h">Loading rankings…</h2>
    <p id="pm-verdict-sub"></p>
  </div>

  <div class="pm-cards">
    <article class="pm-card" aria-labelledby="pm-risers-h">
      <h3 id="pm-risers-h">Biggest Risers</h3>
      <p class="pm-card-sub">Largest jumps into or within your Top 25.</p>
      <ol class="pm-movers" id="pm-risers"></ol>
    </article>

    <article class="pm-card" aria-labelledby="pm-fallers-h">
      <h3 id="pm-fallers-h">Biggest Fallers / Frauds</h3>
      <p class="pm-card-sub">Standard CORS Top-25 teams punished most by your rules.</p>
      <ol class="pm-movers" id="pm-fallers"></ol>
    </article>

    <article class="pm-card" aria-labelledby="pm-churn-h">
      <h3 id="pm-churn-h">Top-12 Playoff Churn</h3>
      <p class="pm-card-sub" id="pm-churn-summary"></p>
      <div class="pm-churn-lists" id="pm-churn-lists"></div>
    </article>
  </div>
</section>

<section class="pm-table-section" aria-labelledby="pm-table-h">
  <div class="pm-table-head">
    <div>
      <h2 id="pm-table-h">Top 25 Reshuffle</h2>
      <p class="pm-note" id="pm-table-note"></p>
    </div>
    <div class="pm-table-tools">
      <label class="pm-search-label">Find a team
        <input type="search" id="pm-team-search" placeholder="Filter by school…" autocomplete="off">
      </label>
      <button type="button" class="pm-btn quiet" id="pm-toggle-all" aria-pressed="false">Show all FBS</button>
    </div>
  </div>
  <div class="table-scroll pm-table-wrap" tabindex="0" role="region" aria-label="Reshuffled Top 25 rankings">
    <table class="pm-table" id="pm-table">
      <thead>
        <tr>
          <th scope="col" class="num">Rank</th>
          <th scope="col" class="num">Δ vs. CORS</th>
          <th scope="col">Team</th>
          <th scope="col" class="num">Record</th>
          <th scope="col" class="num">Your Rating</th>
          <th scope="col" class="num">Δ Rating</th>
          <th scope="col" class="num">Std. CORS</th>
        </tr>
      </thead>
      <tbody id="pm-tbody"></tbody>
    </table>
  </div>
  <p class="pm-note" id="pm-cfp-footnote">The dashed rule marks the 12-team CFP cutline. Ratings are neutral-field points above an average FBS team in the selected season.</p>
</section>

<details class="pm-method" id="pm-method">
  <summary>How the dials map to CORS</summary>
  <div class="pm-method-body">
    <p>Every season starts from the exact archive state carried into Week 0 by published CORS {escape(str(f['model']))}, then replays the season’s schedule in your browser through the same multivariate Kalman filter.</p>
    <ul>
      <li><strong>Preseason memory (<code>preseasonWeight</code>, default 1.0):</strong> At 100%, teams start at their standard carried prior (<code>CARRY_TOTAL = 0.96</code>, <code>W_SLOW = 0.50</code>, <code>ENTRANT_PRIOR = -10.0</code>). Lowering toward 0% shrinks preseason ratings toward zero and widens initial variance toward <code>INITIAL_SD² = 144</code> (a blank slate). Raising above 100% tightens prior variance (<code>var0 / preseasonWeight</code>) so preseason expectations resist in-season results more strongly.</li>
      <li><strong>Style points / blowout cap (<code>marginCap</code>, <code>winOnly</code>):</strong> Capping margins clips raw game score differentials to <code>±cap</code> points before subtracting home-field advantage (season win–loss records remain unchanged). <em>Win/Loss only</em> replaces margin observations with a pre-week probit Kalman update (Assumed Density Filtering on <code>sign(margin)</code>) using CORS’s game variance (<code>SIGMA_G = 15</code>), so winning never penalizes a team regardless of margin.</li>
      <li><strong>Recent games matter more (<code>sigmaWk</code>, default 1.3):</strong> Controls the weekly process-noise standard deviation (<code>VAR_WEEK = sigmaWk²</code>) added to each FBS team’s variance every week after Week 0. Zero drift (<code>0.0</code>) weights all weeks equally; heavy recency (<code>3.5</code>) increases weekly drift so late-season results carry larger Kalman gains.</li>
      <li><strong>Home-field boost (<code>hfaOverride</code>, default season HFA):</strong> Replaces the adaptive multi-year league home-field estimate (<code>HFA_MEMORY = 0.65</code>) with a fixed point adjustment on all non-neutral games.</li>
      <li><strong>FCS games (<code>useFcs</code>, default <code>true</code>):</strong> Toggles whether games against FCS and lower-division opponents enter the Kalman update (season W–L records still count all games played).</li>
    </ul>
    <p>Related tools: <a href="/cfb/rewrite-history">Rewrite History</a> (flip individual game scores) · <a href="/cfb/old-money">Old Money</a> (split published CORS into inherited vs. earned points).</p>
  </div>
</details>
</div>"""

    return _layout(
        con,
        f"{TITLE}: {HEADLINE} | SportsRank",
        body,
        active="poll-mixer",
        body_class="record-book poll-mixer",
        description=(
            f"Build your own college football CORS poll. Tune preseason memory, blowout caps, "
            f"recency, home field and FCS games across any season since {first_year}."
        ),
        canonical_path=PATH,
        extra_head=_head(con, *SCRIPTS),
        breadcrumbs=sport_crumbs("cfb", (PATH, TITLE)),
    )
