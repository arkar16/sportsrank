"""Cross-Era Bracket Builder: a playable 4-, 8- or 16-team bracket of historical team-seasons."""

from __future__ import annotations

from html import escape
import sqlite3
from typing import Mapping

from .archive_forms import programs
from .cross_era_bracket import (
    PRESETS, SIZES, CrossEraBracket, TeamSeason, build_bracket, program_seasons,
)
from .legacy import PUBLIC_ORIGIN
from .render import _layout, _versioned_asset, plural, sport_crumbs
from .share_card import feature_card_head_html, share_card_controls

SCRIPT = "/cfb/assets/cross-era-bracket.js"
TITLE = "Cross-Era Bracket Builder"
_PRESET_NAMES = {
    "modern-champions": {"cfb": "Modern No. 1s", "cbb": "NCAA champions"},
    "all-time-giants": "All-time giants",
    "program-best": "Best of one school",
    "dream-4": {"cfb": "Dream playoff", "cbb": "Dream Final Four"},
    "mega-16": "All-time 16",
}
_PRESET_NOTES = {
    "modern-champions": {
        "cfb": "The highest-rated teams to finish #1 in CORS since 1998. CORS #1 is not the official national championship.",
        "cbb": "The highest-rated NCAA tournament champions since 1985.",
    },
    "all-time-giants": "The highest final CORS ratings in the archive, one season per school.",
    "program-best": "The highest-rated seasons of {school}.",
    "dream-4": "The most recent teams to finish #1 in CORS, one season per school.",
    "mega-16": "The highest final CORS ratings in the archive, however often a school appears.",
}

# Colors come from the record book's own tokens, so both editions follow the masthead switch.
_STYLE = """<style>
.ceb-presets, .ceb-sizes { display: flex; flex-wrap: wrap; gap: .4rem; align-items: center; }
.ceb-presets { margin: .5rem 0; }
.ceb-presets a, .ceb button {
  display: inline-block; padding: .4rem .65rem; border: 1px solid var(--rule-strong); border-radius: .2rem;
  color: var(--link); background: var(--paper); font: 700 .8125rem/1.2 Arial, Helvetica, sans-serif;
  text-decoration: none; cursor: pointer;
}
.ceb-presets a:hover, .ceb button:hover { border-color: var(--rust); color: var(--rust); background: var(--stripe); }
.ceb-presets a[aria-current], .ceb-sizes button[aria-pressed=true] {
  border-color: var(--link); color: var(--paper); background: var(--link);
}
.ceb [hidden] { display: none; }
.ceb-note { margin: .3rem 0 .5rem; color: var(--muted); font-size: .875rem; }
.ceb-program { display: flex; flex-wrap: wrap; gap: .4rem; align-items: center; margin-bottom: .6rem; font-size: .8125rem; }
.ceb :is(input:not([type=radio]), select) {
  min-width: 0; padding: .34rem .4rem; border: 1px solid var(--rule-strong); border-radius: .2rem;
  color: var(--ink); background: var(--paper); font: inherit;
}
.ceb-program input { width: 11rem; }
.ceb-tools { gap: .3rem .5rem; padding-block: .35rem; }
.ceb-count { margin-right: auto; font-weight: 700; }
.ceb-tools a { padding: .4rem .3rem; }
.ceb-tools .ceb-error { color: var(--rust); font-weight: 700; }
.ceb-sizes { margin: .6rem 0; font-size: .8125rem; }
.ceb-edit { margin: .4rem 0 .7rem; border-block: 1px solid var(--rule); }
.ceb-edit > summary { padding: .5rem 0; color: var(--link); font-weight: 700; cursor: pointer; }
.ceb-slots { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 26rem), 1fr)); gap: .35rem 1.75rem; margin: 0 0 .6rem; }
.ceb-slot { display: grid; grid-template-columns: 3.4rem minmax(0, 1fr) minmax(0, 1fr); gap: .4rem; font-size: .8125rem; }
.ceb-slot label { display: grid; gap: .1rem; min-width: 0; color: var(--muted); font-size: .6875rem; }
.ceb-slot :is(input, select) { width: 100%; font-size: .8125rem; }
.ceb-notes { margin: .5rem 0; padding: .45rem .6rem .45rem 1.6rem; border-left: 3px solid var(--rust); background: var(--stripe); font-size: .8125rem; }
html .ceb-champion { margin: .7rem 0 .2rem; padding: .5rem .7rem; border-block: 2px solid var(--ink); background: var(--stripe); }
.ceb-champion strong { font: 700 1.35rem/1.2 var(--headline); }
.ceb-side { border-bottom: 1px solid var(--rule); }
.ceb .ceb-side label { min-height: 1.75rem; padding-bottom: 0; border-bottom: 0; font-weight: 700; }
.ceb-seed { flex: none; min-width: 1.1rem; color: var(--muted); font-size: .6875rem; font-weight: 400; text-align: right; }
.ceb .ceb-side label:has(input:checked) { background: none; }
.ceb-side:has(input:checked) { background: var(--badge-true-bg); }
.ceb-out label { color: var(--muted); font-weight: 400; }
.ceb-meta { display: inline-block; padding: .1rem .25rem .35rem 2.95rem; font-size: .75rem; }
.ceb-open { min-height: 1.75rem; padding: .4rem .25rem; border-bottom: 1px solid var(--rule); color: var(--muted); font-size: .8125rem; }
html .ceb .ceb-line { margin: .15rem 0 0; padding-left: .25rem; }
.ceb[aria-busy=true] :is(.ceb-side small, .bracket-odds td, .ceb-line) { opacity: .5; }
.ceb .bracket-odds th small { display: block; color: var(--muted); font-weight: 400; }
.ceb-status { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
@media (pointer: coarse), (max-width: 40rem) {
  .ceb-presets a, .ceb button { padding-block: .6rem; }
  .ceb .ceb-side label { min-height: 2.5rem; font-size: .9375rem; }
  .ceb-meta { padding-bottom: .5rem; }
  .ceb-tools { column-gap: .35rem; font-size: .75rem; }
  .ceb .ceb-tools button { padding-inline: .5rem; font-size: .75rem; }
  .ceb :is(input:not([type=radio]), select) { font-size: 1rem; }
}
</style>"""


def _by_sport(copy, slug):
    return copy[slug] if isinstance(copy, dict) else copy


def _record(team: TeamSeason) -> str:
    return team.record.replace("-", "–")


def _facts(team: TeamSeason) -> str:
    return f"#{team.rank} · {team.rating:+.1f} · {_record(team)}" + ("" if team.final else " · in progress")


def _season_file(slug: str, team: TeamSeason) -> str:
    return f"/{slug}/teams/{escape(team.slug)}/{team.year}"


def _line(bracket: CrossEraBracket, a: int, b: int) -> str:
    margin, _ = bracket.price(a, b)
    if abs(margin) < 0.05:
        return "Pick’em"
    return f"{(bracket.teams[a] if margin > 0 else bracket.teams[b]).name} by {abs(margin):.1f}"


def _side(bracket: CrossEraBracket, game: str, i: int, chance: float | None) -> str:
    team, pick = bracket.teams[i], bracket.picks.get(game)
    odds = "" if chance is None else f" <small>{chance:.1%}</small>"
    return (
        f'<div class="ceb-side{" ceb-out" if pick and pick != team.key else ""}">'
        f'<label><input type="radio" name="{game}" value="{escape(team.key)}"{" checked" if pick == team.key else ""}>'
        f'<span class="ceb-seed">{i + 1}</span> <span>{escape(team.name)}</span>{odds}</label>'
        f'<a class="ceb-meta" href="{_season_file(bracket.slug, team)}" '
        f'aria-label="{escape(team.name)} Season File, {_facts(team)}">{_facts(team)}</a></div>'
    )


def _game(bracket: CrossEraBracket, node: int) -> str:
    count = len(bracket.teams)
    match = bracket.field.matches[node - count]
    a, b = bracket.sides(node)
    chance = bracket.price(a, b)[1] if a is not None and b is not None else None
    out = [f'<fieldset id="{match.key}"><legend>{bracket.labels[match.key]}</legend>']
    for i, feeder, odds in ((a, match.left, chance), (b, match.right, None if chance is None else 1 - chance)):
        if i is None:
            source = bracket.field.matches[feeder - count].key
            out.append(f'<p class="ceb-open">Winner of <a href="#{source}">{bracket.labels[source]}</a></p>')
        else:
            out.append(_side(bracket, match.key, i, odds))
    if chance is not None:
        out.append(f'<p class="ceb-line">CORS spread: {escape(_line(bracket, a, b))}</p>')
    if match.key in bracket.picks:
        out.append(f'<label class="bracket-clear"><input type="radio" name="{match.key}" value=""> Clear</label>')
    return "".join(out) + "</fieldset>"


def _grid(bracket: CrossEraBracket) -> str:
    """Rounds as columns on a wide screen, stacked in order on a phone. The tournament pages' grid."""
    count, matches = len(bracket.teams), bracket.field.matches
    out = [f'<div class="bracket-grid" style="--cols:{len(bracket.rounds)}">']
    for stage, name in enumerate(bracket.rounds):
        out.append(f'<h3 class="bracket-round-head" style="--col:{stage + 1}">{name}</h3>')
        nodes = [node for node, match in enumerate(matches, count) if match.stage == stage]
        span = 2 ** (stage + 1)
        for place, node in enumerate(nodes):
            joint = " bracket-join" if stage else ""
            out.append(f'<div class="bracket-game{joint}" style="--col:{stage + 1};--row:{2 + place * span};--span:{span}">'
                       f"{_game(bracket, node)}</div>")
    return "".join(out) + "</div>"


def _editor(con, sport_id: int, bracket: CrossEraBracket) -> str:
    seasons, out = {}, []
    for i, team in enumerate(bracket.teams):
        if team.program_id not in seasons:
            seasons[team.program_id] = program_seasons(con, sport_id, team.program_id)
        years = "".join(
            f'<option value="{t.year}"{" selected" if t.year == team.year else ""}>{t.year} · #{t.rank} · {escape(_record(t))}</option>'
            for t in seasons[team.program_id])
        seeds = "".join(f"<option{' selected' if n == i else ''}>{n + 1}</option>" for n in range(len(bracket.teams)))
        slot = i + 1
        out.append(
            f'<div class="ceb-slot" role="group" aria-label="Slot {slot}: {escape(team.name)}">'
            f'<label>Seed <select name="n{slot}">{seeds}</select></label>'
            f'<label>School <input name="s{slot}" value="{escape(team.school)}" list="ceb-schools"></label>'
            f'<label>Season <select name="y{slot}">{years}</select></label></div>')
    return (
        '<details class="ceb-edit" id="ceb-edit"><summary>Edit teams and seeds</summary>'
        '<p class="ceb-note">Choose any school, then any of its ranked seasons. A new seed trades places with the team that has it. '
        "Picks that still fit stay.</p>"
        f'<div class="ceb-slots">{"".join(out)}</div>'
        '<p><button type="submit" name="seed" value="cors">Seed by CORS rating</button></p></details>')


def _odds_table(bracket: CrossEraBracket) -> str:
    heads = ("Team", *bracket.rounds[1:], "Champion")
    rows = []
    for i in sorted(range(len(bracket.teams)), key=lambda i: (-bracket.odds[i][-1], i)):
        team = bracket.teams[i]
        rows.append(
            f'<tr><th scope="row"><a href="{_season_file(bracket.slug, team)}">{escape(team.name)}</a>'
            f"<small>{_facts(team)}</small></th>"
            + "".join(f'<td data-probability="{p:.12g}">{p:.1%}</td>' for p in bracket.odds[i]) + "</tr>")
    return (
        '<h2 id="ceb-odds">Advancement odds</h2>'
        "<p class=\"ceb-note\">Each team’s chance to reach each round and win the title. Your picks count as decided.</p>"
        '<div class="table-scroll"><table class="bracket-odds"><thead><tr>'
        + "".join(f'<th scope="col">{head}</th>' for head in heads)
        + f"</tr></thead><tbody>{''.join(rows)}</tbody></table></div>")


def _champion_path(bracket: CrossEraBracket) -> list[tuple[str, str]]:
    """The champion's games, round by round, as picked."""
    path, count = [], len(bracket.teams)
    for node, match in enumerate(bracket.field.matches, count):
        a, b = bracket.sides(node)
        winner = bracket.winner(node)
        if winner is None or bracket.teams[winner] != bracket.champion:
            continue
        other = b if winner == a else a
        label = bracket.labels[match.key].removesuffix(" " + match.key.partition("g")[2]).removesuffix(" game")
        if other is None:
            path.append((label, "Opponent open"))
        else:
            path.append((f"{label} over {bracket.teams[other].name}", f"{bracket.price(winner, other)[1]:.1%}"))
    return path


def _share(con, sport, bracket: CrossEraBracket, path: str, preset: str) -> str:
    champion = bracket.champion
    leaders = sorted(range(len(bracket.teams)), key=lambda i: (-bracket.odds[i][-1], i))
    lead = champion or bracket.teams[leaders[0]]
    rows = _champion_path(bracket) if champion else [
        (bracket.teams[i].name + f" · {_facts(bracket.teams[i])}", f"{bracket.odds[i][-1]:.1%}") for i in leaders[:4]]
    mark = con.execute("SELECT mark_path FROM programs WHERE program_id=?", (lead.program_id,)).fetchone()
    query = bracket.query()
    url = PUBLIC_ORIGIN + path + ("?" + query if query else "")
    bar = share_card_controls(
        "ceb-share",
        filename=f"sportsrank-{bracket.slug}-cross-era-bracket.png",
        canonical_url=url,
        eyebrow=f"{sport['name']} · Cross-era bracket",
        title=preset + (" · edited" if bracket.custom else ""),
        headline=f"{lead.name} wins it all" if champion else f"{lead.name} is the favorite",
        subtitle=f"{_facts(lead)} · {len(bracket.teams)}-team bracket",
        rows=rows,
        footer="sportsrank.top" + path,
        mark_path=(mark and mark[0]) or "",
    )
    # The image prints its spec's address, and a whole bracket is too long to print. Without one
    # in the spec, Copy link takes the button's own full address and the footer names the page.
    return bar.replace(f"&quot;url&quot;:&quot;{escape(url)}&quot;", "&quot;url&quot;:&quot;&quot;")


def _app(con, sport, bracket: CrossEraBracket, path: str) -> str:
    slug, size, games = bracket.slug, len(bracket.teams), len(bracket.field.matches)
    query, reset = bracket.query(), bracket.reset_query()

    def href(params):
        return escape(path + ("?" + params if params else ""))

    links = []
    for key in PRESETS:
        current = ' aria-current="true"' if key == bracket.preset else ""
        links.append(f'<a id="ceb-{key}" data-ceb-nav href="{path}?preset={key}"{current}>{_by_sport(_PRESET_NAMES[key], slug)}</a>')
    school = bracket.program["canonical_name"] if bracket.program else ""
    preset = _by_sport(_PRESET_NAMES[bracket.preset], slug)
    if school:
        preset = f"Best of {school}"
    note = _by_sport(_PRESET_NOTES[bracket.preset], slug).format(school=school)
    if bracket.custom:
        note = f"Your own lineup, starting from {preset}. Reset brings the original back."
    elif school and any(t.program_id != bracket.program["program_id"] for t in bracket.teams):
        note += " All-time giants fill the other slots."
    count = f"{len(bracket.picks)} of {games} picks"
    if bracket.picks:
        chance = bracket.picks_chance()
        count += f" · {chance:.1%} chance" if chance >= 0.001 else " · <0.1% chance"
    champion = ""
    if team := bracket.champion:
        champion = (
            f'<p class="ceb-champion" id="ceb-champion">Your champion<br><strong>{escape(team.name)}</strong><br>'
            f'<a href="{_season_file(slug, team)}">{_facts(team)}</a></p>')
    notes = "".join(f"<li>{escape(text)}</li>" for text in bracket.notes)
    program_size = f'<input type="hidden" name="size" value="{size}">' if bracket.program and size != PRESETS["program-best"] else ""
    sizes = "".join(f'<button type="submit" name="size" value="{n}" aria-pressed="{"true" if n == size else "false"}">{n} teams</button>'
                    for n in SIZES)
    hidden = f'<input type="hidden" name="preset" value="{bracket.preset}">'
    if bracket.program:
        hidden += f'<input type="hidden" name="program" value="{escape(bracket.program["slug"])}">'
    hidden += f'<input type="hidden" name="teams" value="{escape(",".join(t.key for t in bracket.teams))}">'
    status = " ".join([count + ".", *(f"Your champion is {bracket.champion.name}." for _ in [0] if bracket.champion), *bracket.notes])
    return (
        f'<div class="ceb" id="ceb-app" data-url="{href(query)}" data-status="{escape(status)}">'
        f'<nav class="ceb-presets" aria-label="Starting brackets">{"".join(links)}</nav>'
        f'<form class="ceb-program" data-ceb-nav action="{path}" method="get" autocomplete="off">'
        f'<input type="hidden" name="preset" value="program-best">{program_size}'
        f'<label>Best seasons of <input name="program" value="{escape(school)}" list="ceb-schools" placeholder="Any school" required></label>'
        '<button type="submit">Build bracket</button></form>'
        f'<h2 id="ceb-bracket">{escape(preset)}{" · edited" if bracket.custom else ""}</h2>'
        f'<p class="ceb-note">{escape(note)}</p>'
        f'<form id="ceb-form" action="{path}" method="get" autocomplete="off">{hidden}'
        f'<div class="bracket-tools ceb-tools"><span class="ceb-count">{escape(count)}</span>'
        '<button type="submit" id="ceb-update">Update bracket</button>'
        '<span class="ceb-error" hidden>Odds are out of date <button type="button">Retry</button></span>'
        '<button type="submit" id="ceb-clear" name="clear" value="picks">Clear picks</button>'
        f'<a id="ceb-reset" data-ceb-nav href="{href(reset)}">Reset</a></div>'
        + (f'<ul class="ceb-notes">{notes}</ul>' if notes else "")
        + f'<div class="ceb-sizes" role="group" aria-label="Bracket size">{sizes}</div>'
        + _editor(con, sport["sport_id"], bracket) + champion + _grid(bracket) + "</form>"
        + _share(con, sport, bracket, path, preset)
        + _odds_table(bracket) + "</div>")


def _assumptions(slug: str) -> str:
    division, error = ("FBS", "a 15") if slug == "cfb" else ("Division I", "an 11")
    season = "" if slug == "cfb" else " Seasons go by the year they end, so 2024 means 2023–24."
    return (
        '<section class="ceb-method" id="assumptions"><h2>Cross-era assumptions</h2><ul>'
        f"<li><strong>Each team is measured against its own season.</strong> CORS is points better than the average {division} team that year, "
        "and that average is always 0. A +30 team from 1950 and one from 2020 stood equally far above their own seasons. "
        "CORS does not claim the 1950 team would match modern size, speed or rules.</li>"
        "<li><strong>Every game is on a neutral site.</strong> The spread is one rating minus the other.</li>"
        f"<li><strong>Ratings are final for completed seasons.</strong> A season still being played uses its latest rating and says “in progress.”{season}</li>"
        f"<li><strong>Win chances allow for upsets.</strong> They use Student’s t with 14 degrees of freedom and {error}-point standard deviation, "
        f'the same as the <a href="/{slug}/matchup">matchup calculator</a>. Later rounds weigh every possible opponent exactly.</li></ul></section>')


def render_cross_era_bracket(con: sqlite3.Connection, slug: str, query: Mapping[str, str]) -> str | None:
    sport = con.execute("SELECT * FROM sports WHERE slug=?", (slug,)).fetchone()
    if sport is None or slug not in ("cfb", "cbb"):
        return None
    path = f"/{slug}/cross-era-bracket"
    other, other_name = ("cbb", "men’s basketball") if slug == "cfb" else ("cfb", "college football")
    bracket = build_bracket(con, sport, query)
    body = [
        f'<p class="edition">{escape(sport["name"])}</p><h1>{TITLE}</h1>'
        "<p>Put great teams from different seasons in one bracket and pick it through to a champion. "
        f'<a href="#assumptions">How eras compare</a> · <a href="/{slug}/matchup">Matchup calculator</a> · '
        f'<a href="/{other}/cross-era-bracket">Switch to {other_name}</a></p>']
    if bracket is None:
        body.append("<p>A bracket needs at least four ranked team-seasons, and this archive has fewer.</p>")
    else:
        body.append('<p class="ceb-status" id="ceb-status" role="status"></p>')
        body.append(_app(con, sport, bracket, path))
        schools = "".join(f'<option value="{escape(p["canonical_name"])}"></option>' for p in programs(con, sport["sport_id"]))
        body.append(f'<datalist id="ceb-schools">{schools}</datalist>')
    body.append(_assumptions(slug))
    script = escape(_versioned_asset(con, SCRIPT))
    return _layout(
        con, f"{TITLE} · {sport['name']} | SportsRank", "".join(body), sport_slug=slug, active="cross-era-bracket",
        # Lineups and picks are view state. Every one of them shares this page's address in search results.
        canonical_path=path,
        description=(f"Build a 4, 8 or 16-team {sport['name'].lower().replace('men’s college', 'men’s')} bracket of teams from any season. "
                     "Pick every game through the final with exact CORS odds."),
        extra_head=(_STYLE, feature_card_head_html(con), f'<script src="{script}" defer></script>'),
        breadcrumbs=sport_crumbs(slug, (f"/{slug}/matchup", "Matchup calculator"), (path, "Cross-era bracket")),
    )
