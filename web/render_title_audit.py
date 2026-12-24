"""Title Audit and Dead Heat: what CORS's own uncertainty says about claimed titles and about #1."""

from __future__ import annotations

from html import escape
import json
from urllib.parse import urlencode

from .archive_forms import form, lookup_program, select
from .legacy import PUBLIC_ORIGIN
from .render import _layout, _team_label, plural, sport_crumbs
from .title_audit_index import (
    CALIBRATED_SCALE, CALIBRATED_SCALE_RANGE, CALIBRATION_FIRST_WEEK, CALIBRATION_YEARS, CLAIM_NOTES, CLAIMED_TITLES,
    CLAIMS_AS_OF, CLAIMS_CHECK, CLAIMS_SCOPE, CLAIMS_SOURCES, DEAD_HEAT_PATH, DRAWS, FIRST_SEASON, FIXED_NOISE_SCALE,
    TITLE_AUDIT_PATH, available_checkpoints, band_text, best_team_chances, pair_chances, percent, program_audits,
    season_certainty,
)

TOP_ROWS = 12
LIST_ROWS = 10
POLL_ERA = 1936
MIN_CREDITS = 0.5  # Schools without a claim are listed from here.
MIN_CASE = 0.1  # A school's unclaimed seasons are listed from here.

_ESTIMATE_NOTE = (
    "<p><strong>Approximate:</strong> this release does not store CORS’s full uncertainty, so these chances are "
    "estimated from the published ratings alone. For #1 teams since 1936, that is off by about one percentage point "
    "on average and by less than five at most.</p>"
)


def _error_bars(example: str = "") -> str:
    low, high = CALIBRATED_SCALE_RANGE
    first, last = CALIBRATION_YEARS
    return (
        '<section id="error-bars"><h2>Honest error bars</h2>'
        f"<p>CORS keeps track of how uncertain its ratings are. To draw these chances, it generates {DRAWS:,} sets of "
        "team strengths that fit the results and counts how often each team comes out on top.</p>"
        "<p>The answer depends on whether that uncertainty is the right size. CORS’s own pregame misses can check it, using "
        f"games from Week {CALIBRATION_FIRST_WEEK} on in {first}–{last}, after the seasons that set the model’s constants. "
        "A wrong rating carries over into a team’s next game and a lucky bounce does not, which separates the two. "
        f"The best fit is <strong>{CALIBRATED_SCALE:.2f} times</strong> the variance the raw "
        f"model states, and the main percentages here use it. The plausible range runs from {low:.2f} to {high:.2f}. That "
        "includes the raw model, so its figures are shown too.</p>"
        f"<p>Less uncertainty helps a clear leader and hurts everyone else. {example}"
        "Assuming that every game’s luck is exactly the 15 points CORS uses would shrink the variance to "
        f"{FIXED_NOISE_SCALE:.2f} times the raw figure and make leaders look surer still. That shortcut is not used. In "
        "simulated seasons it was far too confident whenever luck was even slightly smaller than that.</p>"
        "<p>The check covers recent seasons late in the year. Using the same scale for older seasons and early weeks is "
        "an assumption.</p></section>"
    )


def _share_bar(con, card_id: str, path: str, eyebrow: str, title: str, headline: str, rows) -> tuple[str, tuple[str, ...]]:
    """The shared receipt-card controls, or a plain link with the same card data when they are not installed."""
    url = PUBLIC_ORIGIN + path
    try:
        from .share_card import feature_card_head_html, share_card_controls
    except ModuleNotFoundError:
        spec = {"id": card_id, "filename": f"{card_id}.png", "url": url, "eyebrow": eyebrow, "title": title,
                "headline": headline, "rows": [{"label": label, "value": value} for label, value in rows]}
        return (f'<div class="share-card-bar" id="{escape(card_id)}" data-card-spec="{escape(json.dumps(spec))}">'
                f'<a data-share-link href="{escape(url)}">Link to this view</a></div>'), ()
    return share_card_controls(card_id, filename=f"{card_id}.png", canonical_url=url, eyebrow=eyebrow, title=title,
                               headline=headline, rows=rows), (feature_card_head_html(con),)


def _table(label: str, heads, body, *, sortable: bool = False) -> str:
    """``heads`` holds (text, extra attributes). Cells arrive as finished markup."""
    if not body:
        return "<p>No qualifying teams.</p>"
    mode = ' data-sortable="rankings"' if sortable else ""
    head = "".join(f'<th scope="col"{extra}>{text}</th>' for text, extra in heads)
    return (f'<div class="table-scroll" role="region" aria-label="{escape(label)}" tabindex="0">'
            f'<table class="movers-table"{mode}><thead><tr>{head}</tr></thead>'
            f'<tbody>{"".join(f"<tr>{row}</tr>" for row in body)}</tbody></table></div>')


_NUM = ' class="num"'
_HIGH_FIRST = ' class="num" data-sort-field="rating change"'


def _num(text: str, value: float | None = None, tone: str = "") -> str:
    sort = "" if value is None else f' data-sort-value="{value:.6f}"'
    return f'<td class="{f"num {tone}".strip()}"{sort}>{text}</td>'


def _chance(value: float) -> str:
    return _num(escape(percent(value)), value)


def _team(entry) -> str:
    return f'<th scope="row">{_team_label(entry.school, f"/cfb/teams/{entry.slug}", entry.mark_path)}</th>'


def _season_link(year: int) -> str:
    return f'<a href="{DEAD_HEAT_PATH}?season={year}">{year}</a>'


def _signed(value: float) -> str:
    text = f"{value:+.1f}"
    return "0.0" if float(text) == 0 else text.replace("-", "−")


def _panel(key: str, title: str, note: str, table: str) -> str:
    return f'<section class="movers-panel" id="{key}"><h2>{title}</h2><p>{note}</p>{table}</section>'


# --- Title Audit --------------------------------------------------------------------------------


def _case(chance) -> str:
    """A season cell. It sorts by the chance of being the best team."""
    if chance is None:
        return '<td class="num">—</td>'
    return _num(f"{_season_link(chance.year)}, #{chance.rank}, {escape(percent(chance.p_first))}", chance.p_first)


def _audit_table(audits) -> str:
    heads = (("School", ""), ("Claimed", _HIGH_FIRST), ("CORS credits", _HIGH_FIRST), ("Gap", _HIGH_FIRST),
             ("Strongest unclaimed season", _HIGH_FIRST), ("Weakest claimed season", _HIGH_FIRST))
    body = []
    for a in audits:
        total = f" <small>of {a.claimed_total}</small>" if a.claimed_total != a.claimed else ""
        tone = "fall" if a.gap >= 0.05 else "rise" if a.gap <= -0.05 else ""
        body.append(_team(a) + _num(f"{a.claimed}{total}", a.claimed) + _num(f"{a.credits:.1f}", a.credits)
                    + _num(_signed(a.gap), a.gap, tone) + _case(a.strongest_unclaimed) + _case(a.weakest_claimed))
    return _table("Claimed national titles and CORS credits by school", heads, body, sortable=True)


def _raw_table(audits) -> str:
    heads = (("School", ""), ("Calibrated credits", _HIGH_FIRST), ("Raw model credits", _HIGH_FIRST),
             ("Raw gap", _HIGH_FIRST))
    body = [_team(a) + _num(f"{a.credits:.2f}", a.credits) + _num(f"{a.raw_credits:.2f}", a.raw_credits)
            + _num(_signed(a.claimed - a.raw_credits), a.claimed - a.raw_credits) for a in audits]
    return ('<details><summary>Credits under the raw model</summary><p>The raw model spreads each season’s credit a '
            f"little wider.</p>{_table('Calibrated and raw credits by school', heads, body, sortable=True)}</details>")


def _school_section(audit, seasons) -> str:
    shown = [c for c in seasons if c.claimed or c.p_first >= MIN_CASE]
    heads = (("Season", ""), ("Claimed", ""), ("Record", ""), ("CORS rank", _NUM), ("Truly the best", _NUM), ("Raw model", _NUM))
    flagged, body = {}, []
    for c in shown:
        if note := CLAIM_NOTES.get((c.slug, c.year)):
            flagged.setdefault(note, []).append(str(c.year))
        body.append(f'<th scope="row">{_season_link(c.year)}</th><td>{"Yes" if c.claimed else "No"}</td>'
                    f"<td>{escape(c.record)}</td>{_num(str(c.rank))}{_chance(c.p_first)}{_chance(c.raw_p_first)}")
    notes = [f"<li>{', '.join(years)}: {escape(note)}</li>" for note, years in flagged.items()]
    rated = {c.year for c in seasons}
    outside = [y for y in CLAIMED_TITLES.get(audit.slug, ()) if y not in rated]
    if outside:
        notes.append(f"<li>Claimed, but not a season CORS rates for {escape(audit.school)}: "
                     f"{', '.join(map(str, outside))}.</li>")
    return (
        f'<section id="school"><h2>{escape(audit.school)}, season by season</h2>'
        f"<p>{escape(audit.school)} claims {plural(audit.claimed, 'title')} that CORS can check, and CORS credits it with "
        f"{audit.credits:.1f}. The raw model says {audit.raw_credits:.1f}. The table lists every claimed season, and any "
        f"other with at least a {MIN_CASE:.0%} chance of being the best team.</p>"
        f"{_table(f'{audit.school} title cases by season', heads, body)}"
        f'{f"<ul>{''.join(notes)}</ul>" if notes else ""}</section>'
    )


def _season_panels(chances) -> str:
    heads = (("Season", ""), ("Team", ""), ("Record", ""), ("CORS rank", _NUM), ("Truly the best", _NUM), ("Raw model", _NUM))

    def table(label, chosen):
        return _table(label, heads, [
            f"<td>{_season_link(c.year)}</td>{_team(c)}<td>{escape(c.record)}</td>{_num(str(c.rank))}"
            f"{_chance(c.p_first)}{_chance(c.raw_p_first)}" for c in chosen])

    strongest = sorted((c for c in chances if not c.claimed), key=lambda c: (-c.p_first, c.year))[:LIST_ROWS]
    weakest = sorted((c for c in chances if c.claimed), key=lambda c: (c.p_first, -c.rank, c.year))[:LIST_ROWS]
    return ('<div class="movers-grid">'
            + _panel("unclaimed", "Best cases left unclaimed", "The seasons most likely to have been the best team that "
                     "the school does not count as a title.", table("Strongest unclaimed seasons", strongest))
            + _panel("weakest", "Weakest claims", "The claimed seasons CORS finds hardest to believe.",
                     table("Weakest claimed seasons", weakest)) + "</div>")


def _sources(audited: int) -> str:
    links = "".join(f'<li><a href="{escape(url)}">{escape(name)}</a></li>' for name, url in CLAIMS_SOURCES)
    outside = sum(map(len, CLAIMED_TITLES.values())) - audited
    return (
        f'<section id="sources"><h2>Where the claims come from</h2><p>{CLAIMS_SCOPE} This list is current as of '
        f"{CLAIMS_AS_OF}.</p><p>{CLAIMS_CHECK}</p><ul>{links}</ul>"
        f"<p>{plural(outside, 'claim')} cannot be checked, nearly all because they come before {FIRST_SEASON}, the first "
        "season CORS rates. Claims and credits in the tables cover the same finished seasons.</p></section>"
    )


def render_title_audit(con, query=None) -> str | None:
    sport = con.execute("SELECT sport_id FROM sports WHERE slug='cfb'").fetchone()
    if sport is None:
        return None
    query = query or {}
    chances, estimated = best_team_chances(con)
    content, head = ["<h1>Title Audit</h1>"], ()
    if not chances:
        content.append("<p>No finished football seasons are stored yet, so there is nothing to audit.</p>")
    else:
        audits = program_audits(con)
        seasons, claims = len({c.year for c in chances}), sum(a.claimed for a in audits.values())
        listed = sorted((a for a in audits.values() if a.claimed or a.credits >= MIN_CREDITS),
                        key=lambda a: (-a.claimed, -a.credits, a.school))
        content.append(
            f"<p>Schools claim {plural(claims, 'national title')} from the {plural(seasons, 'finished season')} CORS rates. "
            "CORS gives out one credit per season and splits it by each team’s chance of truly being the best. "
            "A credit measures strength. It is not a trophy.</p>")
        if claims > seasons:
            content.append("<p>Several schools can claim the same season, so claims outnumber credits. "
                           "A positive gap means more claims than credits.</p>")
        if len(estimated) == seasons:
            content.append(_ESTIMATE_NOTE)
        elif estimated:
            content.append(f"<p>{plural(len(estimated), 'season')} without stored uncertainty "
                           f"{'uses' if len(estimated) == 1 else 'use'} an estimate from ratings alone.</p>")
        team = lookup_program(con, sport["sport_id"], query.get("team", ""))
        chosen = audits.get(team["slug"]) if team else None
        if query.get("team", "").strip() and chosen is None:
            content.append("<p>No finished CORS season matches that school. Choose one from the list.</p>")
        featured = chosen or max(listed, key=lambda a: a.gap, default=None)
        if featured:
            path = f"{TITLE_AUDIT_PATH}?{urlencode({'team': featured.slug})}" if chosen else TITLE_AUDIT_PATH
            rows = [("Titles claimed", str(featured.claimed)), ("CORS credits", f"{featured.credits:.1f}")]
            if featured.strongest_unclaimed:
                best = featured.strongest_unclaimed
                rows.append((f"Best unclaimed case: {best.year}", percent(best.p_first)))
            if featured.weakest_claimed:
                worst = featured.weakest_claimed
                rows.append((f"Weakest claim: {worst.year}", percent(worst.p_first)))
            bar, head = _share_bar(
                con, "title-audit", path, "College football", "Title Audit",
                f"{featured.school}: {plural(featured.claimed, 'title')} claimed, {featured.credits:.1f} credited", rows)
            content.append(bar)
        content.append(form(TITLE_AUDIT_PATH + "#school", [select(
            "team", "School", [("", "Choose a school"), *((a.slug, a.school) for a in sorted(listed, key=lambda a: a.school))],
            chosen.slug if chosen else "")], "Audit"))
        if chosen:
            content.append(_school_section(chosen, [c for c in chances if c.slug == chosen.slug]))
        best = max((c for c in chances if not c.claimed), key=lambda c: c.p_first, default=None)
        example = (f"{escape(best.school)} in {best.year} is at {escape(percent(best.p_first))} here and "
                   f"{escape(percent(best.raw_p_first))} under the raw model. ") if best else ""
        content += [
            '<section id="schools"><h2>Claims against credits</h2>'
            f"<p>Season columns show the year, the CORS rank and the chance that team was truly the best. Schools without "
            f"a claim appear if CORS credits them with at least {MIN_CREDITS:g}.</p>",
            _audit_table(listed), _raw_table(listed), "</section>",
            _season_panels(chances), _error_bars(example), _sources(claims),
        ]
    return _layout(
        con, "Title Audit: Claimed National Championships vs. CORS | SportsRank", "".join(content),
        sport_slug="cfb", active="title-audit", canonical_path=TITLE_AUDIT_PATH, sortable=bool(chances), extra_head=head,
        description="College football’s claimed national titles, checked against the chance that each team was truly the "
                    "best that season.",
        breadcrumbs=sport_crumbs("cfb", (TITLE_AUDIT_PATH, "Title Audit")),
        related_nav=[(DEAD_HEAT_PATH, "Dead Heat"), ("/cfb/history/champions", "CORS champions"),
                     ("/cfb/records", "All-time records")],
    )


# --- Dead Heat ----------------------------------------------------------------------------------


def _answer(season) -> str:
    """One plain answer to the page's question."""
    top, likeliest = season.teams[0], max(season.teams, key=lambda t: t.p_first)
    verb = "was" if season.is_final else "is"
    text = (f"<p><strong>{escape(top.school)}</strong> {verb} #1, with a {escape(percent(top.p_first))} chance of truly being "
            f"the best team in the country. The raw model says {escape(percent(top.raw_p_first))}.")
    if likeliest.p_first - top.p_first >= 0.01:
        text += (f" <strong>{escape(likeliest.school)}</strong> {verb} rated lower but {verb} likelier to be the best, at "
                 f"{escape(percent(likeliest.p_first))}. That can happen when CORS is less certain about the lower-rated team.")
    return text + "</p>"


def _top_table(season) -> str:
    heads = (("Rank", _NUM), ("Team", ""), ("Record", ""), ("CORS rating", _NUM), ("Truly #1", _NUM),
             ("Middle 80% of ranks", _NUM), ("Raw model: truly #1", _NUM), ("Raw model: middle 80%", _NUM))
    return _table(f"{season.label} {season.checkpoint}: chances of truly being #1", heads, [
        f"{_num(str(t.rank))}"
        f'<th scope="row">{_team_label(t.school, f"/cfb/teams/{t.slug}/{season.year}", t.mark_path)}</th>'
        f"<td>{escape(t.record)}</td>{_num(f'{t.rating:.2f}'.replace('-', '−'))}{_chance(t.p_first)}{_num(band_text(t.band))}"
        f"{_chance(t.raw_p_first)}{_num(band_text(t.raw_band))}" for t in season.teams[:TOP_ROWS]])


def _pick(season, value: str, default: int, other=None):
    key = value.strip().casefold()
    found = next((t for t in season.teams if key and key in (t.slug, t.school.casefold())), None)
    if found and found is not other:
        return found
    return next((t for t in season.teams[default:] if t is not other), None)


def _comparison(con, season, code: str, query) -> str:
    if len(season.teams) < 2:
        return ""
    a = _pick(season, query.get("a", ""), 0)
    b = _pick(season, query.get("b", ""), 0 if a.rank > 1 else 1, other=a)
    fitted, raw = pair_chances(con, season, a, b)
    choices = [(t.slug, t.school) for t in sorted(season.teams, key=lambda t: t.school)]
    keep = f'<input type="hidden" name="season" value="{season.year}">'
    if code:
        keep += f'<input type="hidden" name="week" value="{escape(code.lower())}">'
    heads = (("Chance", ""), (escape(a.school), _NUM), (escape(b.school), _NUM))
    body = [f'<th scope="row">{label}</th>{_chance(p)}{_chance(1 - p)}' for label, p in (
        ("Truly the stronger team", fitted.p_stronger),
        ("Truly the stronger team, raw model", raw.p_stronger),
        ("Wins a neutral-site game", fitted.p_wins_game))]
    return (
        '<section id="compare"><h2>Better team or likely winner?</h2>'
        "<p>Being the stronger team and winning one game are different questions. A single game adds a lot of luck, so "
        "its chances sit closer to even.</p>"
        + form(DEAD_HEAT_PATH + "#compare", [keep, select("a", "Team", choices, a.slug), select("b", "Against", choices, b.slug)],
               "Compare")
        + f"<p>CORS puts {escape(a.school)} {abs(fitted.gap):.1f} points {'ahead of' if fitted.gap >= 0 else 'behind'} "
          f"{escape(b.school)} on a neutral field.</p>"
        + _table(f"{a.school} against {b.school}", heads, body)
        + '<p>Game chances match the <a href="/cfb/matchup">matchup calculator</a>.</p></section>'
    )


def _all_time(chances) -> str:
    leaders = [c for c in chances if c.rank == 1 and c.year >= POLL_ERA]
    if not leaders:
        return ""
    heads = (("Season", ""), ("Final #1", ""), ("Record", ""), ("Truly #1", _NUM), ("Raw model", _NUM))

    def table(label, chosen):
        return _table(label, heads, [f"<td>{_season_link(c.year)}</td>{_team(c)}<td>{escape(c.record)}</td>"
                                     f"{_chance(c.p_first)}{_chance(c.raw_p_first)}" for c in chosen])

    surest = sorted(leaders, key=lambda c: (-c.p_first, c.year))[:LIST_ROWS]
    shakiest = sorted(leaders, key=lambda c: (c.p_first, c.year))[:LIST_ROWS]
    under, raw_under = (sum(p < 0.5 for p in ps) for ps in zip(*((c.p_first, c.raw_p_first) for c in leaders)))
    return (
        f'<section id="all-time"><h2>Every final #1 since {POLL_ERA}</h2><p>In {under} of {plural(len(leaders), "season")}, the '
        f"final #1 had less than an even chance of truly being the best team. The raw model says {raw_under}.</p>"
        '<div class="movers-grid">'
        + _panel("surest", "Surest #1s", "The final #1 teams with the least doubt.", table("Surest final #1 teams", surest))
        + _panel("shakiest", "Shakiest #1s", "The final #1 teams most likely to be the wrong answer.",
                 table("Shakiest final #1 teams", shakiest)) + "</div></section>"
    )


def render_dead_heat(con, query=None) -> str | None:
    sport = con.execute("SELECT current_season FROM sports WHERE slug='cfb'").fetchone()
    if sport is None:
        return None
    query = query or {}
    seasons, head = available_checkpoints(con), ()
    content = [
        "<h1>Dead Heat: How sure is #1?</h1>",
        "<p>A ranking has to put someone first. CORS also knows how uncertain each rating is, so it can say how likely "
        "each team is to truly be the best.</p>",
    ]
    if not seasons:
        content.append("<p>No football ratings are stored yet.</p>")
    else:
        requested = query.get("season", "").strip()
        year = next((y for y in seasons if str(y) == requested), None)
        if requested and year is None:
            content.append("<p>CORS has no ratings for that season, so this is the latest one.</p>")
        if year is None:
            year = sport["current_season"] if sport["current_season"] in seasons else max(seasons)
        stored = seasons[year]
        week = query.get("week", "").strip().upper()
        code = week if any(c == week for _, c, _ in stored) else ""
        season = season_certainty(con, year, code)
        controls = [select("season", "Season", [(y, y) for y in sorted(seasons, reverse=True)], year)]
        if len(stored) > 1:
            shown = next(c for i, c, _ in stored if i == season.checkpoint_id)
            controls.append(select("week", "Week", [(c.lower(), label) for _, c, label in stored], shown.lower()))
        top = season.teams[0]
        path = f"{DEAD_HEAT_PATH}?{urlencode({'season': year, **({'week': code.lower()} if code else {})})}"
        bar, head = _share_bar(
            con, "dead-heat", path, f"{season.label} college football", "Dead Heat",
            f"{top.school}: {percent(top.p_first)} likely the best team",
            [(f"#{t.rank} {t.school}", percent(t.p_first)) for t in season.teams[:4]])
        content += [
            form(DEAD_HEAT_PATH, controls, "Show"),
            f'<p class="edition">{escape(season.label)} · {escape(season.checkpoint)}</p>',
            _answer(season), _ESTIMATE_NOTE if season.estimated else "", bar,
            f'<section id="top"><h2>The top {min(TOP_ROWS, len(season.teams))}</h2>', _top_table(season),
            "<p>The middle 80% leaves out the best and worst 10% of each team’s likely true ranks.</p></section>",
            _comparison(con, season, code, query), _all_time(best_team_chances(con)[0]),
            _error_bars(f"{escape(top.school)} is at {escape(percent(top.p_first))} here and "
                        f"{escape(percent(top.raw_p_first))} under the raw model. "),
        ]
    return _layout(
        con, "Dead Heat: How Sure Is College Football’s #1? | SportsRank", "".join(content),
        sport_slug="cfb", active="dead-heat", canonical_path=DEAD_HEAT_PATH, extra_head=head,
        description="How likely the #1 college football team is to truly be the best, with rank ranges and head-to-head "
                    "chances for every season.",
        breadcrumbs=sport_crumbs("cfb", (DEAD_HEAT_PATH, "Dead Heat")),
        related_nav=[(TITLE_AUDIT_PATH, "Title Audit"), ("/cfb/matchup", "Matchup calculator"), ("/cfb", "Rankings")],
    )
