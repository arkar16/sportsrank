"""Cliché Court: the verdict pages for one sport and for both."""

from __future__ import annotations

from html import escape

from .archive_forms import game_link
from .cliche_index import (
    KRYPTONITE_MEETINGS, KRYPTONITE_SINCE, MIN_GAMES, MIN_POINTS, MIN_Z, RARE_MEETINGS, RIVALRY_MEETINGS, TRAP_FAVORITE,
    TRAP_RANK, UPSET_LINE, Court, Trial, court,
)
from .forecast_cards import recap_path
from .render import _layout, _team_label, plural, sport_crumbs
from .render_fluke import share_card
from .render_moral import _panel, _table

_SPORTS = {"cfb": "Football", "cbb": "Basketball"}
_ORDER = ("trap", "rivalry", "three", "number", "bye", "letdown", "revenge")
_TONES = {"Myth": "myth", "Mixed": "mixed", "True": "true"}
_STYLE = """<style>
.verdict { display: inline-block; padding: .05rem .5rem; border: 2px solid currentColor; font: 700 .95rem var(--headline);
  text-transform: uppercase; letter-spacing: .04em; }
.verdict-true { color: var(--link); }
.verdict-myth { color: var(--rust); }
.verdict-mixed, .verdict-hung { color: var(--muted); }
.charge { margin-block: 1.6rem; }
.charge blockquote { margin: .3rem 0 .6rem; font-style: italic; }
</style>"""


def badge(verdict: str | None) -> str:
    key = _TONES.get(verdict, "hung")
    return f'<span class="verdict verdict-{key}">{verdict or "Hung jury"}</span>'


def _points(value: float) -> str:
    return "1 point" if f"{value:.1f}" == "1.0" else f"{value:.1f} points"


def _signed(value: float, digits: int = 1) -> str:
    text = f"{value:+.{digits}f}"
    return text.lstrip("+-") if not float(text) else text.replace("-", "−")


def _who(trial: Trial) -> tuple[str, str]:
    """(the teams on trial, the teams they are compared with), both plain text."""
    line, upset, famous = f"{TRAP_FAVORITE[trial.sport]:g}", f"{UPSET_LINE[trial.sport]:g}", RIVALRY_MEETINGS[trial.sport]
    return {
        "trap": (f"Favorites of {line} or more with a top-{TRAP_RANK} opponent up next", "favorites with an easier next game"),
        "rivalry": (f"Favorites in series with {famous} or more prior meetings", f"favorites in pairings with {RARE_MEETINGS} or fewer prior meetings"),
        "three": ("Teams up 2–0 on an opponent this season", "teams in the third meeting of a series split 1–1"),
        "bye": ("Teams off an idle week facing a team that played", "teams in games where neither side had that edge"),
        "letdown": (f"Teams that just won as an underdog of {upset} or more", "teams that did not"),
        "revenge": ("Teams that lost the last meeting", "teams with no meeting this season or last"),
    }[trial.key]


def finding(trial: Trial) -> str:
    """What the evidence says, in plain text."""
    if trial.verdict is None:
        return "Not enough games to reach a verdict."
    if trial.key == "number":
        return (f"In {trial.games:,} long series, beating expectations in the first half says "
                + ("almost nothing" if trial.verdict == "Myth" else "something")
                + f" about the second half (correlation {_signed(trial.effect, 2)}).")
    subject, others = _who(trial)
    text = f"{subject} won {trial.win_rate:.1%} of {trial.games:,} games. Their pregame lines expected {trial.expected_rate:.1%}. "
    clear = abs(trial.effect) >= MIN_Z * trial.error
    if trial.verdict == "Mixed" and not (clear and abs(trial.effect) >= MIN_POINTS):
        return text + (
            f"At the same line and site, they won {abs(trial.win_effect) * 100:.1f}% {'more' if trial.win_effect > 0 else 'less'} often than "
            f"{others}. The margin gap, {_points(abs(trial.effect))}, is not big or certain enough to back that up."
        )
    text += f"At the same line and site, they did {_points(abs(trial.effect))} {'better' if trial.effect > 0 else 'worse'} than {others}"
    if not clear:
        text += ", a gap chance can explain"
    elif trial.effect * trial.sign < 0:
        text += ", the opposite of the saying"
    elif abs(trial.effect) < MIN_POINTS:
        text += ", too little to matter"
    return text + (". Their win rate gives no clear sign of it." if trial.verdict == "Mixed" else ".")


def _evidence(trial: Trial) -> list[tuple[str, str]]:
    if trial.effect is None:
        return []
    if trial.key == "number":
        return [("Series", f"{trial.games:,}"), ("Correlation", f"{_signed(trial.effect, 2)} ± {1.96 * trial.error:.2f}")]
    return [
        ("Games", f"{trial.games:,}"), ("Won", f"{trial.win_rate:.1%}"), ("Expected", f"{trial.expected_rate:.1%}"),
        ("Effect, points", f"{_signed(trial.effect)} ± {1.96 * trial.error:.1f}"),
        ("Effect, win rate", f"{_signed(trial.win_effect * 100)} ± {1.96 * trial.win_error * 100:.1f}"),
    ]


def _examples(con, trial: Trial) -> str:
    items = []
    for game_id, team in trial.examples:
        g = con.execute("SELECT g.*,s.year,s.label FROM games g JOIN seasons s USING(season_id) WHERE game_id=?", (game_id,)).fetchone()
        if g is None:
            continue
        home = team == g["home_school"]
        own, other = ("home", "away") if home else ("away", "home")
        line = -g["home_handicap_num"] if home else g["home_handicap_num"]
        role = f"favored by {line:.1f}" if line > 0 else f"a {-line:.1f}-point underdog"
        won = g[f"{own}_score"] > g[f"{other}_score"]
        high, low = max(g["home_score"], g["away_score"]), min(g["home_score"], g["away_score"])
        href = recap_path(con, trial.sport, g["year"], g) or game_link(trial.sport, g["year"], g)
        items.append(
            f'<li>{escape(g["label"])}: <strong>{escape(team)}</strong>, {role}, {"beat" if won else "lost to"} '
            f'{escape(g[f"{other}_school"])} <a href="{escape(href)}">{high}–{low}</a></li>'
        )
    if not items:
        return ""
    title = "The saying’s best exhibits" if trial.verdict != "True" else "Best examples"
    return f"<p>{title}:</p><ul>{''.join(items)}</ul>"


def _rivalry_table(found: Court) -> str:
    if not found.rivalries:
        return ""
    body = [
        f'<tr><th scope="row">{escape(" vs. ".join(r["teams"]))}</th><td class="num">{r["meetings"]}</td>'
        f'<td class="num">{r["won"]}–{r["favorites"] - r["won"]}</td><td class="num">{r["expected"]:.1f}</td></tr>'
        for r in found.rivalries[:5]
    ]
    label = f"{_SPORTS[found.sport]} favorites in the most-played series"
    return f"<details><summary>{label}</summary>" + _table(
        label, [("Series", False), ("Meetings", True), ("Favorites’ record", True), ("Expected wins", True)], body) + "</details>"


def _charge(con, key: str, courts: list[Court]) -> str:
    trials = [(found, found.trial(key)) for found in courts]
    trials = [(found, trial) for found, trial in trials if trial]
    if not trials:
        return ""
    first, parts = trials[0][1], []
    for found, trial in trials:
        evidence = _evidence(trial)
        heading = f"<h3>{_SPORTS[found.sport]} {badge(trial.verdict)}</h3>" if len(courts) > 1 else f"<p>{badge(trial.verdict)}</p>"
        parts.append(
            heading + f"<p>{escape(finding(trial))}</p>"
            + (_table(f"{_SPORTS[found.sport]}: {trial.title}", [(name, True) for name, _ in evidence],
                      ["<tr>" + "".join(f'<td class="num">{value}</td>' for _, value in evidence) + "</tr>"]) if evidence else "")
            + _examples(con, trial) + (_rivalry_table(found) if key == "rivalry" else "")
        )
    more = '<p><a href="#kryptonite">See the most lopsided series</a></p>' if key == "number" else ""
    return (f'<section class="charge" id="{key}"><h2>{escape(first.title)}</h2><blockquote>{escape(first.claim)}</blockquote>'
            f'{"".join(parts)}{more}</section>')


def _docket(courts: list[Court]) -> str:
    body = []
    for key in _ORDER:
        trials = [found.trial(key) for found in courts]
        if not any(trials):
            continue
        title = next(t.title for t in trials if t)
        cells = "".join(f"<td>{badge(t.verdict) if t else '—'}</td>" for t in trials)
        body.append(f'<tr><th scope="row"><a href="#{key}">{escape(title)}</a></th>{cells}</tr>')
    return _table("Verdicts", [("Saying", False), *((_SPORTS[c.sport] if len(courts) > 1 else "Verdict", False) for c in courts)], body)


def _kryptonite(con, found: Court) -> str:
    programs = {
        r["canonical_name"]: r for r in con.execute(
            "SELECT p.canonical_name,p.slug,p.mark_path FROM programs p JOIN sports s USING(sport_id) WHERE s.slug=?", (found.sport,))
    }

    def team(name):
        p = programs.get(name)
        return _team_label(name, f'/{found.sport}/teams/{p["slug"]}' if p else None, p["mark_path"] if p else None)

    body = [
        f'<tr><th scope="row">{team(r["team"])}</th><td>{team(r["opponent"])}</td>'
        f'<td class="num">{r["wins"]:g}–{r["games"] - r["wins"]:g}</td><td class="num">{r["expected"]:.1f}</td>'
        f'<td class="num"><strong>+{r["excess"]:.1f}</strong></td><td class="num">{r["underdog"]} of {r["games"]}</td></tr>'
        for r in found.kryptonite
    ]
    if not body:
        return f"<p>No {_SPORTS[found.sport].lower()} series has {KRYPTONITE_MEETINGS} meetings with a line yet.</p>"
    return _table(f"{_SPORTS[found.sport]} Kryptonite", [
        ("Team", False), ("Has the number of", False), ("Record", True), ("Expected wins", True), ("Extra wins", True),
        ("Times underdog", True)], body)


def render_cliche(con, slug: str = "", query: dict[str, str] | None = None) -> str | None:
    """One sport's court, or both when slug is empty. query is accepted for the router and holds no options."""
    courts = [found for sport in ((slug,) if slug else _SPORTS) if sport in _SPORTS and (found := court(con, sport))]
    if not courts:
        return None
    path = f"/{slug}/cliche-court" if slug else "/cliche-court"
    trials = [t for found in courts for t in found.trials]
    counts = {name: sum(t.verdict == name for t in trials) for name in _TONES}
    games, first = sum(c.lined_games for c in courts), min((c.first_year for c in courts if c.first_year), default=None)
    span = f"{plural(games, 'game')} since {first}" if first else "the archive"
    tally = ", ".join(f"{n} {name}" for name, n in counts.items() if n) or "No verdicts yet"
    bar, card_head = share_card(
        con, "cliche-court", path, eyebrow="Cliché Court" + (f" · {_SPORTS[slug]}" if slug else ""),
        title="Sports sayings on trial", headline=tally, subtitle=f"Tested on {span} of pregame CORS lines",
        rows=[(t.title + (f" ({_SPORTS[t.sport].lower()})" if not slug else ""), t.verdict, _TONES[t.verdict])
              for t in sorted((t for t in trials if t.verdict), key=lambda t: ("True", "Mixed", "Myth").index(t.verdict))[:6]],
    )
    # The bar and the page's own sections share one id space.
    bar = bar.replace('id="cliche-court"', 'id="verdict-card"', 1)
    noun = {"cfb": "College football", "cbb": "Men’s college basketball"}.get(slug, "College sports")
    content = [
        "<h1>Cliché Court</h1>",
        f"<p>{noun} sayings go on trial against the pregame CORS line in {span}.</p>",
        _docket(courts), bar, *(_charge(con, key, courts) for key in _ORDER),
        '<section id="kryptonite"><h2>Kryptonite</h2><p>The series since '
        f"{KRYPTONITE_SINCE} where one team has won the most games above what CORS expected, with at least {KRYPTONITE_MEETINGS} "
        "meetings. This is history, not a forecast: “they have our number” tests as noise, so past surprises say nothing about the next game.</p>",
        *((f"<h3>{_SPORTS[c.sport]}</h3>" if len(courts) > 1 else "") + _kryptonite(con, c) for c in courts),
        "</section>",
        '<section id="how"><h2>Rules of the court</h2><p>Each saying names a team and predicts it will beat or miss its line. '
        "The court compares those teams with others at the same line (within three points) and the same site: home, away or neutral. Ratings "
        "already know who is better, so what is left is the saying.</p>"
        f"<p>Evidence counts when it is worth at least {MIN_POINTS:g} points or 1% of win rate and chance would produce it less than about 1% of the "
        "time. <strong>True</strong> needs both the margin and the win rate, <strong>Mixed</strong> has one, and <strong>Myth</strong> has "
        f"neither. Fewer than {MIN_GAMES} games is a hung jury. The ± figures are 95% ranges.</p>"
        "<p>Only facts known before kickoff decide which games count. A trap game uses this week’s line, the calendar, and the next "
        "opponent’s rank before this week’s game. Next week’s line is never used, because it already contains this week’s result. "
        "Title games, tournaments and neutral-site next games are left out, since this week’s result can decide who plays in them.</p></section>",
    ]
    others = [(f"/{s}/cliche-court", f"{name} court") for s, name in _SPORTS.items() if s != slug]
    crumbs = sport_crumbs(slug, (path, "Cliché Court")) if slug else [("/", "SportsRank"), (path, "Cliché Court")]
    return _layout(
        con, f"Cliché Court{f': {_SPORTS[slug].lower()} sayings' if slug else ''} | SportsRank", "".join(content),
        sport_slug=slug, active="cliche-court", canonical_path=path, extra_head=(_STYLE, *card_head),
        description="Trap games, rivalry records, beating a team three times, bye weeks, letdowns and revenge: "
                    f"which sayings hold up over {span}.",
        breadcrumbs=crumbs, related_nav=[*([("/cliche-court", "Both sports")] if slug else []), *others],
    )
