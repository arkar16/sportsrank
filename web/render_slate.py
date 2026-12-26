"""Server-rendered winner ballot and before/after comparisons for both sports."""

from __future__ import annotations

from html import escape
import sqlite3
from typing import Mapping
from urllib.parse import urlencode

from .archive_forms import select
from .legacy import PUBLIC_ORIGIN
from .render import SPORT_NAMES, _layout, _versioned_asset, plural, sport_crumbs
from .render_bubble import _place
from .render_conferences import _UNAFFILIATED, conference_slug
from .render_simulator import _odds, _record
from .render_watch import _day_text, _when
from .share_card import feature_card_head_html, share_card_controls
from .slate_engine import MARGINS, PAGE_SIZE, load_slate, project_slate
from .team_sheets import format_wab

_STYLE = """<style>
.slate-columns {display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:clamp(1rem,3vw,3rem)}
.slate-columns>* {min-width:0}
.slate-columns h2 {font-size:1.5rem;margin-top:1rem}
.slate-columns h3 {margin-top:1.25rem}
.slate-note,.slate-game small,.slate-table small {color:var(--muted);font-size:.82rem;font-weight:400}
.slate-controls,.slate-actions {display:flex;align-items:end;flex-wrap:wrap;gap:.6rem;padding:.7rem 0}
.slate-controls label {display:grid;gap:.15rem;max-width:100%;font-weight:700;font-size:.82rem}
.slate-controls select,.slate-columns button {font:inherit;font-size:.92rem;min-height:2.55rem;padding:.35rem;
  color:var(--ink);background:var(--paper);border:1px solid var(--rule-strong);border-radius:.2rem;max-width:100%}
.slate-columns button {padding-inline:.8rem;cursor:pointer;background:var(--ink);color:var(--paper)}
.slate-actions {position:sticky;top:0;z-index:3;align-items:center;justify-content:space-between;
  background:var(--paper);border-block:2px solid var(--ink);font-weight:700;font-size:.9rem}
.slate-actions [role=status] {color:var(--rust)}
.slate-game {padding:.65rem 0;border-bottom:1px solid var(--rule)}
.slate-game small,.slate-table small {display:block}
.slate-options {display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr) auto;gap:.3rem;margin:.3rem 0}
.slate-options label {display:flex;align-items:center;gap:.32rem;min-height:2.8rem;padding:.3rem .45rem;
  border:1px solid var(--rule-strong);cursor:pointer;font-weight:700;line-height:1.25;border-radius:.2rem}
.slate-options label:last-child {font-size:.82rem;font-weight:400}
.slate-options label:has(:checked) {border-color:var(--link);background:var(--badge-true-bg);color:var(--link)}
.slate-options input {flex:none;margin:0;accent-color:var(--link)}
.slate-columns summary {cursor:pointer;font-weight:bold;margin:.65rem 0;color:var(--link)}
.slate-results {scroll-margin-top:1rem}
.slate-flip {display:inline-block;padding:.45rem 0;font-weight:700}
.slate-results .share-card-bar {margin:.6rem 0}
.slate-table {white-space:normal;overflow-wrap:anywhere;margin-top:.5rem;table-layout:fixed}
.slate-table :is(th,td) {padding:.4rem .25rem}
.slate-table :is(th,td):not(:first-child) {text-align:right}
.slate-table td span {display:inline-block;max-width:100%}
.slate-table td strong {color:var(--link)}
.slate-finals {padding:0;list-style:none}
.slate-finals li {border-bottom:1px solid var(--rule);padding:.35rem 0}
@media(max-width:55rem){.slate-columns {display:block}.slate-results {border-top:4px double var(--ink);margin-top:1rem}}
@media(max-width:30rem){.slate-options label {font-size:.84rem;padding:.3rem}.slate-options label:last-child {max-width:4.7rem}
.slate-controls {gap:.4rem}.slate-table {font-size:.8rem}.slate-table small {font-size:.75rem}}
</style>"""


def _address(slate, *, flip=None):
    season = slate.season
    params = {}
    if slate.window and (slate.picks or slate.window != next(iter(season.windows))):
        params["date" if season.slug == "cbb" else "week"] = slate.window
    if slate.conference:
        params["conf"] = slate.conference
    if slate.focus:
        params["focus"] = slate.focus
    if slate.team:
        params["team"] = slate.team
    if slate.page > 1:
        params["page"] = slate.page
    if slate.mode != "expected":
        params["margin"] = slate.mode
    for pick in slate.picks.values():
        side = pick.side
        if pick is flip:
            side = "away" if side == "home" else "home"
        params["pick_" + pick.game.key] = side
    return f"/{season.slug}/slate" + ("?" + urlencode(params) if params else "")


def _filters(slate):
    season = slate.season
    basketball = season.slug == "cbb"
    if basketball:
        dates = [(day, f"{_day_text(day)} · {plural(len(games), 'game')}") for day, games in season.windows.items()]
        controls = [select("date", "Game day (ET)", dates, slate.window)]
        focus = [("", "All games"), ("top25", "Top 25 games")]
        if season.selection:
            focus.append(("bubble", "Bubble games"))
    else:
        weeks = [(w, "Bowls & playoff" if w == "postseason" else f"Week {w}") for w in season.windows]
        controls = [select("week", "Slate", weeks, slate.window)]
        focus = [("", "All games"), ("cfp", "Playoff"), ("bowls", "Other bowls")] if slate.window == "postseason" else []
    conferences = sorted({t.conference for t in season.teams.values()} - _UNAFFILIATED)
    controls.append(select("conf", "Conference", [("", "All conferences"),
                                                  *((conference_slug(c), c) for c in conferences)], slate.conference))
    if focus:
        controls.append(select("focus", "Show", focus, slate.focus))
    if basketball and slate.total > PAGE_SIZE:
        pages = [(i // PAGE_SIZE + 1, f"{i+1}–{min(i+PAGE_SIZE, slate.total)}") for i in range(0, slate.total, PAGE_SIZE)]
        controls.append(select("page", "Games by BEV", pages, slate.page))
    margins = MARGINS[season.slug]
    controls.append(select("margin", "Winning margin", [
        ("expected", "Expected"), ("close", f"Close · {margins['close']} pts"),
        ("solid", f"Decisive · {margins['solid']} pts"),
    ], slate.mode))
    return '<div class="slate-controls">' + "".join(controls) + '<button type="submit">Apply picks</button></div>'


def _game(g, pick):
    label = f"{g.away.name} {'vs.' if g.neutral else 'at'} {g.home.name}"
    info = [g.when]
    if g.label:
        info.append(g.label)
    elif g.league:
        info.append(g.home.conference)
    if g.bev is not None:
        info.append(f"BEV {g.bev:g}")
    controls = []
    for side, team in (("away", g.away), ("home", g.home), ("open", None)):
        checked = (pick and side == pick.side) or (not pick and side == "open")
        caption = f"#{team.rank} {escape(team.name)}" if team else "Leave open"
        controls.append(f'<label><input type="radio" name="pick_{g.key}" value="{side}"'
                        f'{" checked" if checked else ""}>{caption}</label>')
    favorite = g.home if g.line > 0 else g.away
    line = f"{escape(favorite.name)} by {abs(g.line):.2f}" if g.line else "Even"
    result = f" · <strong>Your pick · {escape(pick.winner.name)} by {pick.margin:.1f}</strong>" if pick else ""
    return (f'<div class="slate-game" data-game="{g.game_id}"><small>{escape(" · ".join(info))}</small>'
            f'<div class="slate-options" role="group" aria-label="Winner of {escape(label)}">{"".join(controls)}</div>'
            f'<small>{"Neutral site" if g.neutral else "Home · " + escape(g.home.name)} · CORS · {line}{result}</small></div>')


def _form(slate, url):
    season = slate.season
    path = f"/{season.slug}/slate"
    start = f'<form id="slate-form" method="get" action="{path}" data-url="{escape(url)}"><h2>Pick the winners</h2>'
    if slate.team:
        start += f'<input type="hidden" name="team" value="{escape(slate.team)}">'
    if not season.windows:
        return start + '<p>No upcoming games between ranked teams.</p></form>'
    count = plural(len(slate.picks), "pick")
    games = "".join(_game(g, slate.picks.get(g.game_id)) for g in slate.games)
    if not games:
        games = '<p>No games match these filters. Try another slate or conference.</p>'
    margins = MARGINS[season.slug]
    order = "Games are in order of pregame excitement (BEV). " if season.slug == "cbb" else ""
    return (start + _filters(slate) +
            f'<p class="slate-note">{order}Only games shown count. Changing the slate clears picks outside it.</p>'
            f'<div class="slate-actions"><span role="status">{count}</span>'
            '<a href="#slate-results">See impact ↓</a>'
            f'<a id="slate-reset" href="{path}">Reset picks</a></div>{games}'
            '<p class="slate-note"><strong>Assumptions.</strong> Expected is the average margin when your team wins, '
            'given the CORS spread, rounded to half a point. '
            f'Close means {margins["close"]} points and decisive means {margins["solid"]}. '
            'Margins affect CORS. Records and bracket advancement depend on the winner.</p>'
            '<noscript><button type="submit">Apply picks</button></noscript></form>')


def _table(label, headers, rows):
    heads = "".join(f'<th scope="col">{h}</th>' for h in headers)
    body = "".join(f'<tr><th scope="row">{team}</th>' + "".join(f"<td>{c}</td>" for c in cells) + "</tr>"
                   for team, *cells in rows)
    return (f'<table class="slate-table" aria-label="{label}"><thead><tr><th scope="col">Team</th>{heads}</tr></thead>'
            f'<tbody>{body}</tbody></table>')


def _pair(before, after):
    return f'<span>{before}</span> → <strong><span>{after}</span></strong>'


def _rankings(teams, after):
    rows = []
    for t in teams:
        a = after[t.slug]
        delta = round(a.rating - t.rating, 2) or 0.
        rows.append((escape(t.name), f"#{t.rank}<small>{t.rating:.2f}</small>",
                     f"<strong>#{a.rank}</strong><small>{a.rating:.2f}</small>",
                     f"{t.rank-a.rank:+d}<small>{delta:+.2f}</small>"))
    return _table("CORS rankings", ("Before<br>Rank · CORS", "After<br>Rank · CORS", "Δ rank<br>Δ CORS"), rows)


def _league(t, teams):
    if t.games is None or t.conference in _UNAFFILIATED:
        return "—"
    record = _record(t.wins, t.games)
    if not t.games:
        return record
    ahead = sum(1 for other in teams.values() if other.conference == t.conference and other.games
                and other.wins / other.games > t.wins / t.games)
    return f"{record} (#{ahead+1})"


def _standings(teams, season, effects):
    rows = []
    for t in teams:
        a = effects.after[t.slug]
        title = _pair(_odds(*t.title), _odds(*a.title)) if t.title and a.title else "—"
        rows.append((f"{escape(t.name)}<small>{escape(t.conference)}</small>",
                     _pair(escape(t.record or "—"), escape(a.record or "—")),
                     _pair(_league(t, season.teams), _league(a, effects.after)), title))
    text = ("Bowl and playoff results leave conference titles and league records unchanged."
            if season.slug == "cfb" and season.clock.games else
            "Conference place uses win percentage, with ties shared. League picks affect estimated title odds. "
            "Small shifts can reflect chance. Ranges reflect unresolved ties.")
    return ('<h3>Standings</h3>' + _table("Standings", ("Overall", "Conference", "League title"), rows) +
            f'<p class="slate-note">{text} <a href="/{season.slug}/simulator">Conference races</a></p>')


def _postseason(slate, effects, teams):
    season = slate.season
    if bubble := effects.bubble:
        cut = bubble.cut
        names = dict.fromkeys(t.slug for t in teams)
        for s, i in bubble.before.items():
            if (i < cut) != (bubble.after[s] < cut) or i in (cut - 1, cut) or bubble.after[s] in (cut - 1, cut):
                names[s] = None

        def bid(positions, s):
            return _place(positions[s], cut) if s in positions else "Auto bid"

        rows = [(escape(season.teams[s].name), _pair(*map(format_wab, bubble.wab[s])),
                 _pair(bid(bubble.before, s), bid(bubble.after, s)))
                for s in names if s in season.teams and s in bubble.wab]
        return ('<h3>Bubble Watch</h3><p class="slate-note">Wins above bubble (WAB) set the order for '
                f'{cut} at-large bids. Projected automatic bids stay fixed. '
                '<a href="/cbb/bubble">Full cut line</a></p>' +
                _table("Bubble Watch", ("WAB", "At-large place"), rows))
    if effects.advancement:
        rows = [(escape(season.teams[s].name), *(_pair(f"{before[i]:.1%}", f"{after[i]:.1%}") for i in (1, 2, 3)))
                for s, (before, after) in effects.advancement.items()]
        return ('<h3>College Football Playoff</h3><p class="slate-note">Playoff picks advance the winner along '
                'the <a href="/cfb/playoff">playoff bracket</a>. Other bowls leave these odds unchanged.</p>' +
                _table("Playoff advancement", ("Reach semifinal", "Reach final", "National title"), rows))
    if effects.seeds:
        def seed(n):
            return f"#{n}" if n else "Out"
        rows = [(escape(season.teams[s].name), seed(b), seed(a)) for s, (b, a) in effects.seeds.items()
                if a or b or season.teams[s] in teams]
        return ('<h3>Projected playoff field</h3><p class="slate-note">Conference leaders and CORS set the '
                '<a href="/cfb/playoff">projected seeds</a>.</p>' +
                _table("Projected playoff seeds", ("Before", "After"), rows))
    return '<p class="slate-note">No postseason projection is available for this slate.</p>'


def _results(slate, effects, url):
    season = slate.season
    games = [p.game for p in slate.picks.values()] or slate.games
    teams = sorted({t for g in games for t in (g.away, g.home)}, key=lambda t: effects.after[t.slug].rank)
    if not teams:
        return '<section id="slate-results" class="slate-results"><h2>Slate impact</h2><p>No games selected.</p></section>'
    picked = bool(slate.picks)
    count = plural(len(slate.picks), "pick")
    title = "Your slate" if picked else "Before your picks"
    summary = ("Before → after your picks. A positive rank change means a climb." if picked else
               "Choose a winner to see what changes. Both columns start with the published numbers.")
    # A rooting guide can point to a game the reader's team isn't playing.
    # Keep that team visible through winner changes, even when its rank stays put.
    rankings = teams
    if slate.team:
        followed = season.teams[slate.team]
        rankings = [followed] + [t for t in teams if t != followed]
        if len(slate.picks) == 1:
            pick, = slate.picks.values()
            other = pick.game.away if pick.side == "home" else pick.game.home
            flip = escape(_address(slate, flip=pick))
            summary = (f'{escape(pick.winner.name)} over {escape(other.name)} by {pick.margin:g} '
                       f'· {escape(pick.game.when)}<br><a class="slate-flip" href="{flip}#slate-results">'
                       f'See what changes if {escape(other.name)} wins</a>')
    tables = '<h3>CORS rankings</h3>' + _rankings(rankings, effects.after) + _standings(teams, season, effects)
    postseason = _postseason(slate, effects, teams)
    if picked:
        others = [t for t in season.teams.values() if t not in rankings and
                  (t.rank != effects.after[t.slug].rank or round(t.rating, 2) != round(effects.after[t.slug].rating, 2))]
        if others:
            tables += (f'<details id="slate-others"><summary>Other CORS changes ({len(others)})</summary>'
                       f'{_rankings(others, effects.after)}</details>')
        content = tables + postseason
    else:
        content = postseason + f'<details id="slate-baseline"><summary>Rankings and standings</summary>{tables}</details>'
    share = share_card_controls(
        "slate-card", filename=f"{season.slug}-slate.png", canonical_url=PUBLIC_ORIGIN + url,
        eyebrow=f"{SPORT_NAMES[season.slug]} · {season.label}", title="Play the Slate", headline=count,
        subtitle="Hypothetical CORS rankings" if picked else "Pick winners and see what changes",
        rows=[(t.name, f"#{t.rank} → #{effects.after[t.slug].rank}") for t in teams[:4]] if picked else (),
    )
    return (f'<section id="slate-results" class="slate-results" tabindex="-1"><h2>{title}</h2>'
            f'<p class="slate-note">{summary}</p>{share}{content}<p><a href="#slate-form">Back to picks ↑</a></p></section>')


def render_slate(con: sqlite3.Connection, slug: str, query: Mapping[str, str]) -> str | None:
    slate = load_slate(con, slug, query)
    if not slate:
        return None
    season = slate.season
    path, url = f"/{slug}/slate", _address(slate)
    effects = project_slate(con, slate)
    sport = SPORT_NAMES[slug]
    description = f"Pick {sport.lower()} winners and see how the results could change CORS rankings, standings and postseason chances."
    body = (f'<p class="edition">{escape(sport)} · {escape(season.label)}</p><h1>Play the Slate</h1>'
            '<p>Pick winners and see how the rankings, standings and postseason picture change. '
            'Your picks are hypothetical. Official ratings and confirmed results stay fixed.</p>'
            f'<div class="slate-columns">{_form(slate, url)}{_results(slate, effects, url)}</div>')
    if season.finals:
        scores = "".join(f'<li>{escape(_when(g))} · {escape(g["away_school"])} {g["away_score"]}–'
                         f'{g["home_score"]} {escape(g["home_school"])}</li>' for g in season.finals)
        body += f'<h2>Confirmed results</h2><p>Recent finals are locked.</p><ul class="slate-finals">{scores}</ul>'
    script = escape(_versioned_asset(con, "/cfb/assets/slate-picks.js"))
    return _layout(con, f"Play the Slate | {sport} | SportsRank", body, sport_slug=slug, active="slate",
                   canonical_path=path, description=description, breadcrumbs=sport_crumbs(slug, (path, "Play the Slate")),
                   extra_head=(_STYLE, feature_card_head_html(con), f'<script src="{script}" defer></script>'))
