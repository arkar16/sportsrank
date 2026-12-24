"""Send Them a Thank-You Card: the NCAA Tournament upsets that opened the bracket for someone else."""

from __future__ import annotations

from html import escape

from .archive_forms import form, game_link, select
from .forecast_cards import recap_path
from .render import _layout, _team_label, sport_crumbs
from .render_fluke import share_card
from .render_moral import _table
from .thank_you_index import ROUND_NAMES, Gift, gifts_by_season, leaderboard

PATH = "/cbb/thank-you-cards"
_ROUNDS = {0: "the First Four", 1: "the first round", 2: "the second round", 3: "the Sweet 16", 4: "the Elite Eight",
           5: "the Final Four", 6: "the title game"}
_STYLE = """<style>
.thank-you { width: min(100%, 36rem); margin: 1rem 0; padding: 1.1rem 1.3rem; border: 3px double var(--rust); }
.thank-you h2 { margin: 0 0 .5rem; border: 0; }
.thank-you p { margin: .4rem 0; }
.thank-you .gift { font: 700 1.6rem var(--headline); color: var(--link); }
.thank-you .signed { text-align: right; font-style: italic; }
</style>"""


def _pct(value: float) -> str:
    return "&gt;99.9%" if value > .9995 else "&lt;0.1%" if value < .0005 else f"{value:.1%}"


class _Names:
    def __init__(self, con, gifts):
        ids = sorted({pid for g in gifts for pid in (g.beneficiary, g.favorite, g.spoiler)})
        self.rows = {
            r["program_id"]: r for r in con.execute(
                f"SELECT program_id,slug,canonical_name,mark_path FROM programs WHERE program_id IN ({','.join('?' * len(ids))})", ids)
        }

    def name(self, pid: int) -> str:
        return self.rows[pid]["canonical_name"]

    def link(self, pid: int, year: int) -> str:
        r = self.rows[pid]
        return _team_label(r["canonical_name"], f'/cbb/teams/{r["slug"]}/{year}', r["mark_path"])


def _score(con, game_id: int, year: int) -> str:
    g = con.execute("SELECT * FROM games WHERE game_id=?", (game_id,)).fetchone()
    href = recap_path(con, "cbb", year, g) or game_link("cbb", year, g)
    return f'<a href="{escape(href)}">{max(g["home_score"], g["away_score"])}–{min(g["home_score"], g["away_score"])}</a>'


def _outcome(gift: Gift) -> str:
    return "Not played yet" if gift.beneficiary_won is None else "Won" if gift.beneficiary_won else "Lost"


def _card(con, gift: Gift, names: _Names) -> tuple[str, tuple[str, ...]]:
    team, spoiler, favorite = (escape(names.name(pid)) for pid in (gift.beneficiary, gift.spoiler, gift.favorite))
    ending = {True: "We took it from there.", False: "We lost anyway. Sorry.", None: "We’ll try to make it count."}[gift.beneficiary_won]
    bar, head = share_card(
        con, "thank-you-card", f"{PATH}?season={gift.year}", eyebrow=f"Thank-You Card · {gift.label} NCAA Tournament",
        title=f"Dear {names.name(gift.spoiler)},", headline=f"+{gift.gain * 100:.1f} points of win chance",
        subtitle=f"Thank you for beating {names.name(gift.favorite)}. Sincerely, {names.name(gift.beneficiary)}",
        rows=[(f"vs. {names.name(gift.favorite)}", f"{gift.before:.1%}", "fall"),
              (f"vs. {names.name(gift.spoiler)}", f"{gift.after:.1%}", "rise"), ("Result", _outcome(gift), "")],
    )
    return (
        f'<section class="thank-you" id="card"><p class="edition">{escape(gift.label)} NCAA Tournament</p><h2>Dear {spoiler},</h2>'
        f"<p>Thank you for beating {favorite} {_score(con, gift.upset_id, gift.year)}. You had a {_pct(gift.upset_chance)} chance. "
        f"In {_ROUNDS[gift.round]}, our odds went from {_pct(gift.before)} against {favorite} to {_pct(gift.after)} against you.</p>"
        f'<p class="gift">+{gift.gain * 100:.1f} points of win chance</p><p>{ending}</p><p class="signed">Sincerely, {team}</p></section>{bar}'
    ), head


def _gift_table(con, label: str, gifts: list[Gift], names: _Names, *, season: bool) -> str:
    body = [
        "<tr>" + (f'<td data-sort-value="{g.year}"><a href="{PATH}?season={g.year}">{escape(g.label)}</a></td>' if season else "")
        + f'<th scope="row">{names.link(g.beneficiary, g.year)}</th>'
        f'<td>{names.link(g.spoiler, g.year)} beat {names.link(g.favorite, g.year)} {_score(con, g.upset_id, g.year)}</td>'
        f'<td class="num" data-sort-value="{g.before:.4f}">{_pct(g.before)}</td><td class="num" data-sort-value="{g.after:.4f}">{_pct(g.after)}</td>'
        f'<td class="num rise" data-sort-value="{g.gain:.4f}"><strong>{"+" if g.gain >= 0 else "−"}{abs(g.gain) * 100:.1f}</strong></td>'
        f'<td>{ROUND_NAMES[g.round]}: {_outcome(g).lower()}</td></tr>'
        for g in gifts
    ]
    heads = [*([("Season", False)] if season else []), ("Team", False), ("The favor", False), ("Chance before", True),
             ("Chance after", True), ("Gift", True), ("Next game", False)]
    return _table(label, heads, body, sortable=True)


def render_thank_you(con, query: dict[str, str]) -> str | None:
    if con.execute("SELECT 1 FROM sports WHERE slug='cbb'").fetchone() is None:
        return None
    seasons = gifts_by_season(con)
    labels = {str(year): label for year, label in con.execute(
        "SELECT s.year,s.label FROM seasons s JOIN sports sp USING(sport_id) WHERE sp.slug='cbb'") if year in seasons}
    season = query.get("season", "")
    unknown = bool(season) and season not in labels
    if unknown:
        season = ""
    gifts = seasons[int(season)] if season else leaderboard(con)
    choices = [("", "All time"), *((year, labels[str(year)]) for year in seasons)]
    content = [
        "<h1>Send Them a Thank-You Card</h1>",
        "<p>When an underdog knocks out a favorite, the next opponent gets the easier game. These are the biggest favors in the NCAA Tournament.</p>",
        form(PATH, [select("season", "Season", choices, season)], "Show"),
    ]
    head: tuple[str, ...] = (_STYLE,)
    if unknown:
        content.append("<p>That season has no tournament bracket the archive can verify.</p>")
    if gifts:
        names = _Names(con, gifts)
        card, card_head = _card(con, gifts[0], names)
        head += card_head
        title = f"{labels[season]} thank-you list" if season else "The biggest favors of all time"
        content += [card, f'<section id="gifts"><h2>{escape(title)}</h2>',
                    _gift_table(con, title, gifts, names, season=not season), "</section>"]
    else:
        content.append("<p>No underdog has opened a path yet.</p>")
    covered = f" That leaves {len(seasons)} tournaments, from {labels[str(min(seasons))]} to {labels[str(max(seasons))]}." if seasons else ""
    content.append(
        '<section id="how"><h2>How it works</h2><p>Every chance uses the last weekly CORS ratings before the tournament began, on a neutral '
        "court. The gift is the team’s chance against the opponent it got, minus its chance against the favorite it avoided.</p>"
        "<p>A favor counts only when the archive proves the bracket path: the underdog had a lower rating, beat the favorite, and its "
        "next tournament game was one round later against the team that signed the card. Third-place games are left out, and so are seasons "
        f"without recorded rounds.{covered} Older tournaments are missing some games, so their lists can be short.</p></section>"
    )
    return _layout(
        con, "Send Them a Thank-You Card: NCAA Tournament favors | SportsRank", "".join(content), sport_slug="cbb",
        active="thank-you-cards", sortable=bool(gifts), canonical_path=PATH, extra_head=head,
        description="The NCAA Tournament upsets that helped the next team most, from UMBC clearing Virginia out of "
                    "Kansas State’s way to Fairleigh Dickinson’s favor for Florida Atlantic.",
        breadcrumbs=sport_crumbs("cbb", (PATH, "Thank-You Cards")),
        related_nav=[("/cbb/tournaments", "Tournament archive"), ("/cbb/cliche-court", "Cliché Court"), ("/cbb/chaos", "Chaos Index")],
    )
