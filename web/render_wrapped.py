"""Season Wrapped: the chooser at /wrapped and one shareable page per team season.

A shared page depends only on its address. The visitor's followed schools are read by ``wrapped.js`` on
``/wrapped`` alone, inside the browser, so they never reach the server, a share link or a share image.
"""

from __future__ import annotations

from collections.abc import Mapping
from html import escape
import sqlite3

from .legacy import PUBLIC_ORIGIN
from .render import _layout, _mark_img, _team_heading, _team_label, _updated_time, _versioned_asset, sport_crumbs
from .render_conferences import _Record
from .render_wire import WIRE_PATH, _story_card_html
from .share_card import feature_card_head_html, share_card_controls
from .team_file import CARD_TEXT_LIMIT, _file_html, _filename, _signed
from .wrapped_index import (
    PATH,
    SPORTS,
    Choice,
    Featured,
    Pick,
    RankMove,
    SeasonGame,
    WrappedSeason,
    featured_seasons,
    graded,
    load_wrapped,
    resolve_choice,
    sport_schools,
    sport_seasons,
    wrapped_path,
    wrapped_target,
)

__all__ = ["PATH", "SCRIPT", "render_team_wrapped", "render_wrapped_landing", "wrapped_target"]

SCRIPT = "/cfb/assets/wrapped.js"
_SPORT_NAMES = {"cfb": "College football", "cbb": "Men’s basketball"}
_NOUNS = {"cfb": "football", "cbb": "basketball"}

_STYLES = """<style>
.wr-hero{margin:0 0 1.2rem;padding:.3rem 0}
.wr-hero h1{margin:.15em 0 .2em}
.wr-kicker{display:flex;flex-wrap:wrap;align-items:center;gap:.3rem .8rem;margin:0;color:var(--rust);font:700 .75rem/1.3 Arial,Helvetica,sans-serif;letter-spacing:.06em;text-transform:uppercase}
.wr-status{padding:.15rem .5rem;border:1px solid var(--rule-strong);color:var(--ink);background:var(--stripe);letter-spacing:.03em;text-transform:none}
.wr-status-active{border-color:var(--link);color:var(--link);background:var(--badge-true-bg)}
.wr-lede{max-width:62ch;margin:.3rem 0 .6rem;font-size:1.1rem;line-height:1.45}
.wr-section{margin:0 0 1.6rem}
.wr-section>h2{margin:0 0 .6rem;padding-bottom:.3rem;border-bottom:2px solid var(--ink);font-size:1.4rem}
.wr-section>.wr-kicker{margin:0 0 .6rem}
.wr-note{max-width:70ch;margin:.5rem 0 0;color:var(--muted);font-size:.8125rem}
.wr-arc{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,9rem),1fr));margin:0;border-bottom:1px solid var(--rule)}
.wr-arc>div{min-width:0;padding:.45rem .75rem .6rem;border-left:1px solid var(--rule)}
.wr-arc>div:first-child{padding-left:0;border-left:0}
.wr-arc dt,.wr-label{color:var(--muted);font:700 .75rem/1.3 Arial,Helvetica,sans-serif}
.wr-arc dd{margin:.1rem 0 0;color:var(--muted);font-size:.8125rem}
.wr-arc dd strong{display:block;color:var(--ink);font:700 1.7rem/1.15 var(--headline);font-variant-numeric:lining-nums tabular-nums}
.wr-moves{margin:.7rem 0 0;padding:0;list-style:none}
.wr-moves li{padding:.15rem 0}
.wr-rise{color:var(--link)}
.wr-fall{color:var(--rust)}
.wr-games,.wr-featured{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,17rem),1fr));gap:.9rem 1.2rem;margin:0;padding:0;list-style:none}
.wr-game,.wr-pick{min-width:0;padding:.7rem .85rem .75rem;border:1px solid var(--rule);border-top:3px solid var(--ink);background:var(--stripe);overflow-wrap:anywhere}
.wr-game h3{margin:0;color:var(--muted);font:700 .75rem/1.3 Arial,Helvetica,sans-serif;letter-spacing:0}
.wr-score{margin:.2rem 0 .1rem;font:700 1.6rem/1.15 var(--headline);font-variant-numeric:lining-nums tabular-nums}
.wr-game p,.wr-pick p{margin:.25rem 0 0;font-size:.9rem;line-height:1.4}
.wr-game .wr-score{margin:.2rem 0 .1rem;font-size:1.6rem;line-height:1.15}
.wr-game .wr-when{color:var(--muted);font-size:.8125rem}
.wr-pick>a{font:700 1.15rem/1.25 var(--headline)}
.wr-choosers{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,20rem),1fr));gap:1rem 1.5rem;margin:1rem 0 1.6rem}
.wr-chooser{min-width:0;margin:0;padding:.75rem .9rem .95rem;border:1px solid var(--rule-strong);border-top:3px solid var(--rust);background:var(--stripe)}
.wr-chooser h2{margin:0 0 .5rem;font-size:1.25rem}
.wr-fields{display:flex;flex-wrap:wrap;align-items:end;gap:.6rem .8rem}
.wr-fields label{display:grid;gap:.2rem;min-width:0;font-size:.8125rem;font-weight:700}
.wr-fields label:first-child{flex:1 1 11rem}
.wr-fields :is(input,select){width:100%;max-width:100%;min-height:2.5rem;padding:.3rem .5rem;border:1px solid var(--rule-strong);border-radius:0;color:var(--ink);background:var(--paper);font:inherit;font-size:1rem;font-weight:400}
.wr-fields button{min-height:2.5rem;padding:.3rem .9rem;border:1px solid var(--ink);border-radius:0;color:var(--paper);background:var(--ink);font:700 .875rem/1.3 Arial,Helvetica,sans-serif;cursor:pointer}
.wr-fields button:focus-visible{outline:2px solid var(--rust);outline-offset:2px}
.wr-message{max-width:62ch;padding:.55rem .75rem;border:1px solid var(--rust);background:var(--stripe)}
.wr-mine{margin:0 0 1.6rem;padding:.7rem .9rem .85rem;border:1px solid var(--rule-strong);background:var(--badge-true-bg)}
.wr-mine[hidden]{display:none}
.wr-mine h2{margin:0 0 .4rem;font-size:1.25rem}
.wr-mine ul{display:flex;flex-wrap:wrap;gap:.5rem;margin:0;padding:0;list-style:none}
.wr-mine li{min-width:0}
.wr-mine li a{display:block;padding:.5rem .75rem;border:1px solid var(--link);background:var(--paper);font-weight:700;overflow-wrap:anywhere}
.wr-mine li span{display:block;color:var(--muted);font-size:.8125rem;font-weight:400}
.wr-links{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,15rem),1fr));gap:.1rem 1.5rem;margin:0;padding:0;list-style:none}
.wr-links li{padding:.45rem 0;border-bottom:1px solid var(--rule)}
@media (max-width:40rem){.wr-arc{grid-template-columns:repeat(2,minmax(0,1fr))}.wr-arc>div{padding-left:.6rem}.wr-arc>div:nth-child(odd){padding-left:0;border-left:0}}
@media (hover:hover){.wr-fields button:hover{border-color:var(--rust);background:var(--rust)}}
</style>"""


# Shared words.

def _count(n: int, noun: str) -> str:
    return f"{n:,} {noun}{'' if n == 1 else 's'}"


def _status(is_final: bool) -> str:
    return ('<span class="wr-status">Completed season</span>' if is_final
            else '<span class="wr-status wr-status-active">In progress: season to date</span>')


def _section(key: str, heading: str, body: str) -> str:
    return f'<section class="wr-section" aria-labelledby="wr-{key}"><h2 id="wr-{key}">{escape(heading)}</h2>{body}</section>'


def _latest_name(w: WrappedSeason) -> str:
    """Where the newest ranking stands: "Final", "Current", or "Last" for a finished season without a final ranking."""
    if w.latest.code == "FINAL":
        return "Final"
    return "Last" if w.is_final else "Current"


# One season.

def _lede(w: WrappedSeason) -> str:
    noun = _NOUNS[w.sport]
    if w.latest is None:
        return f"{w.school} {noun} went {w.record} in the results listed for {w.label}, a season without CORS rankings."
    if w.is_final:
        return f"{w.school} finished {w.record} and #{w.latest.rank} in CORS with a {w.latest.rating} rating."
    return f"{w.school} is {w.record} and #{w.latest.rank} in CORS with a {w.latest.rating} rating, as of the {w.latest.name}."


def _arc_html(w: WrappedSeason) -> str:
    if w.latest is None:
        return ""
    final = w.latest.code == "FINAL"
    cells = []
    if w.opening is not w.latest:
        cells.append((w.opening.label if w.opening.label == "Preseason" else "First ranking",
                      f"#{w.opening.rank}", "Where it started" if w.opening.label == "Preseason" else w.opening.label))
        for name, point in (("Peak", w.peak), ("Low", w.low)):
            cells.append((f"{name} rank", f"#{point.rank}", point.label if point is w.opening else f"Reached in the {point.name}"))
    cells.append((f"{_latest_name(w)} rank", f"#{w.latest.rank}", "Season complete" if final else f"The {w.latest.name}"))
    cells.append((f"{_latest_name(w)} rating", w.latest.rating, "CORS points"))
    cells.append(("Record", w.record, "Overall"))
    if w.league_record:
        cells.append((f"Against {w.conference} teams", w.league_record, "Same conference"))
    grid = "".join(f"<div><dt>{escape(name)}</dt><dd><strong>{escape(value)}</strong>{escape(note)}</dd></div>"
                   for name, value, note in cells)
    moves = "".join(_move_html(move, name) for name, move in (("Biggest one-week climb", w.climb), ("Biggest one-week drop", w.drop)) if move)
    notes = []
    if w.league_record:
        notes.append("Games against conference teams include conference tournaments and title games.")
    if w.record_scope == "division":
        notes.append("The record counts games against Division I opponents.")
    elif w.record_scope == "partial":
        notes.append("The record leaves out some of the season’s listed games.")
    elif w.record_scope == "ranking":
        notes.append("The record covers the newest ranking and can trail the latest results below.")
    note = f'<p class="wr-note">{" ".join(notes)}</p>' if notes else ""
    return _section("arc", "Season arc", f'<dl class="wr-arc">{grid}</dl>' + (f'<ul class="wr-moves">{moves}</ul>' if moves else "") + note)


def _move_html(move: RankMove, name: str) -> str:
    up = move.spots > 0
    return (
        f'<li><strong>{name}:</strong> <span class="wr-{"rise" if up else "fall"}">{"up" if up else "down"} '
        f'{_count(abs(move.spots), "spot")}</span>, from #{move.before.rank} in the {escape(move.before.name)} '
        f'to #{move.after.rank} in the {escape(move.after.name)}</li>'
    )


def _reason(w: WrappedSeason, pick: Pick) -> str:
    """Why this win or loss was picked, in one sentence that its own row can prove."""
    game, won = pick.game, pick.game.margin > 0
    if pick.basis == "rating":
        live = " This live estimate can still change." if game.delta_live else ""
        return (f"Worth {_signed(game.delta)} CORS points, the largest recorded gain from a win.{live}" if won
                else f"It cost {abs(game.delta):.2f} CORS points, the largest recorded drop from a loss.{live}")
    if pick.basis == "spread":
        return f"{w.school} was favored by {game.favored_by:.1f} on the CORS spread, its biggest upset loss."
    if pick.basis == "rank":
        when = "at season’s end" if w.is_final else "in the newest ranking"
        return (f"The highest-ranked team it beat: #{game.opponent_rank} {when}." if won
                else f"The lowest-ranked team it lost to: #{game.opponent_rank} {when}.")
    return f"Its widest margin in a {'win' if won else 'loss'}."


def _game_links(game: SeasonGame) -> str:
    links = []
    if game.card_href:
        links.append(f'<a href="{escape(game.card_href)}">Game card</a>')
    if game.excitement_href:
        links.append(f'<a href="{escape(game.excitement_href)}">Excitement grades</a>')
    return f'<p>{" · ".join(links)}</p>' if links else ""


def _game_html(key: str, heading: str, game: SeasonGame, detail: str) -> str:
    result = "Won" if game.margin > 0 else "Lost" if game.margin < 0 else "Tied"
    when = " · ".join(filter(None, (game.when, game.event)))
    return (
        f'<article class="wr-game" data-wrapped-game="{key}"><h3>{escape(heading)}</h3>'
        f'<p class="wr-score">{result} {game.score}</p>'
        f'<p>{game.site} {_team_label(game.opponent, game.opponent_href or None, game.opponent_mark or None)}</p>'
        f'<p class="wr-when">{escape(when)}</p><p>{detail}</p>{_game_links(game)}</article>'
    )


def _drama_detail(w: WrappedSeason, game: SeasonGame) -> str:
    parts = [f'{"Estimated AEV" if game.aev_estimated else "AEV"} <strong>{graded(w.sport, "AEV", game.aev)}</strong>']
    if game.bev is not None:
        parts.append(f'BEV {graded(w.sport, "BEV", game.bev)}')
    text = " · ".join(parts) + ". "
    if game.aev_estimated:
        source = game.aev_evidence[:1].lower() + game.aev_evidence[1:]
        return text + "Its highest estimated postgame drama score" + (f", from the {escape(source)}." if source else ".")
    skipped = any(g.aev_estimated and g.aev is not None and g.aev > game.aev for g in w.games)
    return text + "Its highest play-by-play drama score." + (" Another game has a higher estimate." if skipped else "")


def _games_html(w: WrappedSeason) -> str:
    cards = []
    record = _Record()
    for g in w.games:
        record.add_game(g.margin)
    if w.defining_win:
        cards.append(_game_html("win", "Defining win", w.defining_win.game, escape(_reason(w, w.defining_win))))
    if w.toughest_loss:
        cards.append(_game_html("loss", "Toughest loss", w.toughest_loss.game, escape(_reason(w, w.toughest_loss))))
    elif record.games:
        cards.append('<article class="wr-game" data-wrapped-game="unbeaten"><h3>Toughest loss</h3><p class="wr-score">None</p>'
                     f'<p>{escape(w.school)} {"did not lose" if w.is_final else "has not lost"} in '
                     f'{_count(record.games, "completed game")}.</p></article>')
    if w.drama:
        cards.append(_game_html("drama", "Game of the year", w.drama, _drama_detail(w, w.drama)))
    if not cards:
        return ""
    note = ('<p class="wr-note">AEV grades how dramatic a game was, and BEV grades its appeal beforehand. '
            '<a href="/excitement/grades">Letter grade scale</a></p>') if w.drama else ""
    return _section("games", "The games that made it" if w.is_final else "The games so far", f'<div class="wr-games">{"".join(cards)}</div>{note}')


def _wire_html(w: WrappedSeason) -> str:
    if not w.wire:
        return ""
    cards = "".join(_story_card_html(story, compact=True) for story in w.wire)
    return _section("wire", "From The Wire", f'<div class="wire-grid">{cards}</div><p class="wr-note"><a href="{WIRE_PATH}">All daily stories</a></p>')


def _links_html(w: WrappedSeason) -> str:
    noun, history = _NOUNS[w.sport], f"/{w.sport}/teams/{w.slug}"
    links = []
    if w.is_ranked:
        links.append((f"{history}/{w.year}", f"{w.label} {w.school} Season File"))
    links.append((history, f"{w.school} {noun} history"))
    for season, word in ((w.previous, "Previous"), (w.following, "Next")):
        if season:
            links.append((wrapped_path(w.sport, w.slug, season[0]), f"{word} season wrapped: {season[1]}"))
    links.append((PATH, "Wrap another school’s season"))
    return _section("more", "Keep going", '<ul class="wr-links">' + "".join(
        f'<li><a href="{escape(href)}">{escape(label)}</a></li>' for href, label in links) + "</ul>")


def _card_value(*options: str) -> str:
    """The fullest wording that stays readable in the image's value column."""
    return next((text for text in options if len(text) <= CARD_TEXT_LIMIT), options[-1])


def _card_rows(w: WrappedSeason) -> list[dict[str, str]]:
    """The four facts on the share image, each of which the page also shows."""
    rows = []

    def add(label, value, tone=""):
        rows.append({"label": label, "value": value, "tone": tone})

    if w.latest and w.opening is not w.latest:
        start = "Preseason" if w.opening.label == "Preseason" else w.opening.label
        change = w.opening.rank - w.latest.rank
        add(f'{start} to {"final" if w.is_final else "now"}', f"#{w.opening.rank} to #{w.latest.rank}",
            "rise" if change > 0 else "fall" if change < 0 else "")
    if w.defining_win:
        game = w.defining_win.game
        add("Defining win", _card_value(f"{game.score} over {game.opponent}", game.opponent), "rise")
    if w.toughest_loss:
        game = w.toughest_loss.game
        add("Toughest loss", _card_value(f"{game.score} to {game.opponent}", game.opponent), "fall")
    if w.drama:
        game, label = w.drama, "Est. AEV" if w.drama.aev_estimated else "AEV"
        add("Game of the year", _card_value(f"{game.opponent} ({label} {game.aev:.1f})", f"{game.opponent} ({game.score})", game.opponent))
    if w.peak and w.opening is not w.latest:
        add("Peak CORS rank", f"#{w.peak.rank} ({w.peak.label})")
    if w.latest:
        add("CORS rating", w.latest.rating)
    if w.games:
        add("Games played", str(len(w.games)))
    return rows[:4]


def _share_html(w: WrappedSeason) -> str:
    standing = [f"#{w.latest.rank} in CORS"] if w.latest else []
    return share_card_controls(
        "season-wrapped-card", filename=_filename("sportsrank", w.sport, w.slug, w.year, "wrapped"),
        canonical_url=PUBLIC_ORIGIN + w.path, eyebrow="Season Wrapped", title=f"{w.label} {_NOUNS[w.sport]}", headline=w.school,
        subtitle=" · ".join([*standing, w.record, "Completed season" if w.is_final else "Season to date"]),
        rows=_card_rows(w), mark_path=w.mark_path,
    )


def render_team_wrapped(con: sqlite3.Connection, sport_slug: str, team_slug: str, year: int) -> tuple[str | None, bool]:
    """One team season's page and whether that season is over. An alias or unknown season returns ``(None, False)``."""
    w = load_wrapped(con, sport_slug, team_slug, int(year)) if sport_slug in SPORTS else None
    if w is None:
        return None, False
    noun = _NOUNS[w.sport]
    subject = f"{w.label} {w.school} {noun}"
    file_html = _file_html("season", subject, list(w.panels), "") if w.panels else ""
    body = (
        f'{_STYLES}<div class="wr-page" data-wrapped="{escape(f"{w.sport}:{w.slug}:{w.year}")}">'
        f'<header class="wr-hero"><p class="wr-kicker">Season Wrapped · {_SPORT_NAMES[w.sport]} {_status(w.is_final)}</p>'
        f'<h1>{_team_heading(w.school, w.mark_path or None, w.label)}</h1>'
        f'<p class="wr-lede">{escape(_lede(w))}</p>{_share_html(w)}</header>'
        f"{_arc_html(w)}{_games_html(w)}{file_html}{_wire_html(w)}{_links_html(w)}</div>"
    )
    html = _layout(
        con, f'{subject} Season Wrapped{"" if w.is_final else " so far"} | SportsRank', body, active="wrapped",
        sport_slug=w.sport, canonical_path=w.path, extra_head=(feature_card_head_html(con),),
        footer=_updated_time(w.updated_at, "Rankings updated") if w.updated_at and w.latest else "",
        description=f'{_lede(w)} {"The season" if w.is_final else "The season so far"} in rank, defining games and ratings.',
        breadcrumbs=sport_crumbs(w.sport, (PATH, "Season Wrapped"), (w.path, f"{w.label} {w.school}")),
    )
    return html, w.is_final


# The chooser.

def _chooser_html(con, sport: str, choice: Choice) -> str:
    seasons = sport_seasons(con, sport)
    if not seasons:
        return ""
    mine = choice.sport == sport
    picked = choice.year if mine and any(str(s["year"]) == choice.year for s in seasons) else str(seasons[0]["year"])
    active = next((s["year"] for s in seasons if not s["is_final"]), "")
    options = "".join(
        f'<option value="{s["year"]}"{" selected" if str(s["year"]) == picked else ""}>'
        f'{escape(s["label"])}{"" if s["is_final"] else " (in progress)"}</option>' for s in seasons)
    schools = "".join(f'<option value="{escape(s["school"])}" data-slug="{escape(s["slug"])}" data-year="{s["year"]}"></option>'
                      for s in sport_schools(con, sport))
    value = escape(choice.school or choice.team) if mine else ""
    return (
        f'<form class="wr-chooser" method="get" action="{PATH}" aria-labelledby="wr-choose-{sport}">'
        f'<h2 id="wr-choose-{sport}">{_SPORT_NAMES[sport]}</h2><input type="hidden" name="sport" value="{sport}">'
        f'<div class="wr-fields"><label>School <input name="team" value="{value}" list="wr-schools-{sport}" required '
        f'autocomplete="off" placeholder="Type a school"></label>'
        f'<label>Season <select name="year">{options}</select></label><button type="submit">Wrap it</button></div>'
        f'<datalist id="wr-schools-{sport}" data-wrapped-sport="{sport}" data-active-year="{active}">{schools}</datalist></form>'
    )


def _message_html(con, choice: Choice) -> str:
    """Why a submitted form didn't lead to a page, with the nearest season that would."""
    if not (choice.team or choice.year or choice.sport):
        return ""
    if not choice.sport:
        text = "Choose a sport, a school and a season below."
    elif not choice.team:
        text = "Choose a school below."
    elif not choice.slug:
        text = f'No {_NOUNS[choice.sport]} school matched “{escape(choice.team)}”. Try another spelling, or pick one from the list.'
    elif not choice.years:
        text = f'{escape(choice.school)} has no {_NOUNS[choice.sport]} seasons to wrap.'
    else:
        wanted = int(choice.year) if choice.year.isascii() and choice.year.isdigit() else choice.years[-1][0]
        year, label = min(choice.years, key=lambda y: (abs(y[0] - wanted), -y[0]))
        text = (f'{escape(choice.school)} has no {_NOUNS[choice.sport]} season like that to wrap. The closest is '
                f'<a href="{escape(wrapped_path(choice.sport, choice.slug, year))}">{escape(label)}</a>.')
    return f'<p class="wr-message" role="status">{text}</p>'


_FEATURED_KIND = {"top": "Top of the ratings", "climb": "Biggest climb into the top 25", "drama": "Most dramatic game"}


def _featured_text(f: Featured) -> str:
    facts = f.facts
    if f.kind == "top":
        return f'#1 in CORS {"at season’s end" if f.is_final else "right now"} with a {facts["rating"]} rating.'
    if f.kind == "climb":
        return f'From #{facts["opening"]} in the {facts["since"] if facts["since"].startswith("Week") else facts["since"].lower()} to #{facts["rank"]}{"" if f.is_final else " so far"}.'
    verb = "Beat" if facts["margin"] > 0 else "Lost to" if facts["margin"] < 0 else "Tied"
    return f'{verb} {facts["opponent"]} {facts["score"]} for the season’s highest play-by-play AEV{"" if f.is_final else " so far"}, {graded(f.sport, "AEV", facts["aev"])}.'


def _featured_html(con) -> str:
    sections = []
    for sport in SPORTS:
        for season, teams in featured_seasons(con, sport):
            cards = "".join(
                f'<li class="wr-pick" data-featured="{f.kind}"><span class="wr-label">{_FEATURED_KIND[f.kind]}</span><br>'
                f'<a href="{escape(wrapped_path(f.sport, f.slug, f.year))}">{_mark_img(f.mark_path or None)}{escape(f.label)} {escape(f.school)}</a>'
                f'<p>{escape(f.facts["record"])}. {escape(_featured_text(f))}</p></li>' for f in teams)
            key, final = f'{sport}-{season["year"]}', bool(season["is_final"])
            sections.append(
                f'<section class="wr-section" aria-labelledby="wr-{key}"><h2 id="wr-{key}">'
                f'{escape(season["label"])} {_NOUNS[sport]}</h2><p class="wr-kicker">{_status(final)}</p>'
                f'<ul class="wr-featured">{cards}</ul></section>')
    return "".join(sections)


def render_wrapped_landing(con: sqlite3.Connection, query: Mapping[str, str] | None = None) -> str:
    """The public chooser. A matching ``?sport=&team=&year=`` shows that season, under its own shareable address."""
    choice = resolve_choice(con, query or {})
    if choice.path:
        html, _ = render_team_wrapped(con, choice.sport, choice.slug, int(choice.path.rsplit("/", 1)[1]))
        if html:
            return html
    submitted = bool(choice.sport or choice.team or choice.year)
    body = (
        f'{_STYLES}<div class="wr-page"><h1>Season Wrapped</h1>'
        '<p class="wr-lede">One school, one season: where it started, how high it climbed, the win that defined it, '
        "the loss that hurt most and its most dramatic game. Pick any season, then share it.</p>"
        f"{_message_html(con, choice)}"
        '<section class="wr-mine" id="wrapped-my-teams" aria-labelledby="wr-mine-heading" hidden>'
        '<h2 id="wr-mine-heading">Your My Teams</h2><ul></ul>'
        '<p class="wr-note">Only you see this list. It stays in this browser. <a href="/my-teams">Edit teams</a></p></section>'
        f'<div class="wr-choosers">{"".join(_chooser_html(con, sport, choice) for sport in SPORTS)}</div>'
        f"{_featured_html(con)}</div>"
    )
    return _layout(
        con, "Season Wrapped: any team’s season in one page | SportsRank", body, active="wrapped", canonical_path=PATH,
        noindex=submitted, extra_head=(f'<script src="{escape(_versioned_asset(con, SCRIPT))}" defer></script>',),
        description="Wrap any college football or men’s basketball season: rank arc, defining win, toughest loss and "
                    "most dramatic game, with a card to share.",
    )
