"""College football bowl season: /cfb/bowls, /cfb/{year}/bowls and the schedule's bowl dropdown."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from html import escape
import re
import sqlite3

from .render import (
    _MISSING,
    _format_win_chance,
    _game_bev_aev_cells,
    _game_score,
    _layout,
    _provisional_lines,
    _schedule_line,
    _season_team_directory,
    _team_label,
    game_card_path,
    game_name,
    plural,
    sport_crumbs,
)
from .render_watch import _eastern_day, _when

# Ranks beyond this add noise to a matchup line.
_RANK_SHOWN = 25
# A named conference title game says "Championship" without naming a bowl or the playoff.
_CHAMPIONSHIP = re.compile(r"championship", re.I)
_BOWL_OR_PLAYOFF = re.compile(r"\bbowl\b|playoff|\bcfp\b|national championship", re.I)
# Army–Navy follows conference title weekend and older archives flag it as postseason.
_ARMY_NAVY = frozenset({"Army", "Navy"})


@dataclass
class BowlSeason:
    season: sqlite3.Row
    games: list[sqlite3.Row]
    provisional: dict[int, str] = field(default_factory=dict)
    # Each game's teams ranked by the CORS checkpoint before its week.
    ranks: dict[int, dict[str, int]] = field(default_factory=dict)
    links: dict[str, str] = field(default_factory=dict)
    marks: dict[str, str] = field(default_factory=dict)

    @property
    def year(self) -> int:
        return int(self.season["year"])

    @property
    def finals(self) -> int:
        return sum(1 for g in self.games if g["home_score"] is not None and g["away_score"] is not None)


def _checkpoint_tables(con: sqlite3.Connection, season_id: int) -> list[tuple[int, int]]:
    """(sort_order, checkpoint_id) for numbered checkpoints, oldest first; FINAL follows every game."""
    return [
        (int(r["sort_order"]), int(r["checkpoint_id"]))
        for r in con.execute(
            "SELECT sort_order, checkpoint_id FROM checkpoints WHERE season_id = ? AND code != 'FINAL' "
            "ORDER BY sort_order",
            (season_id,),
        )
    ]


def _entering(checkpoints: list[tuple[int, int]], week: int) -> int | None:
    """The last checkpoint published before a game's week."""
    found = None
    for order, checkpoint_id in checkpoints:
        if order < week:
            found = checkpoint_id
    return found


def _standings(con: sqlite3.Connection, checkpoint_id: int | None) -> dict[str, tuple[int, str]]:
    if checkpoint_id is None:
        return {}
    return {
        name: (int(rank), conference or "")
        for name, rank, conference in con.execute(
            "SELECT p.canonical_name, r.rank, r.conference FROM rankings r JOIN programs p USING(program_id) "
            "WHERE r.checkpoint_id = ?",
            (checkpoint_id,),
        )
    }


def _is_bowl(game: sqlite3.Row, first_week: int, conferences: dict[str, str]) -> bool:
    name = game_name(game)
    if name:
        return bool(_BOWL_OR_PLAYOFF.search(name)) or not _CHAMPIONSHIP.search(name)
    if {game["home_school"], game["away_school"]} == _ARMY_NAVY:
        return False
    # Unnamed archive rows: some seasons flag conference title weekend as postseason. Those
    # games open the postseason and pair two members of one conference; a bowl almost never does.
    home, away = conferences.get(game["home_school"]), conferences.get(game["away_school"])
    return not (game["week"] == first_week and home and home == away)


def _sort_key(game: sqlite3.Row) -> tuple:
    return (game["week"], _eastern_day(game) or "9999", game["start_utc"], game["game_id"])


class _Standings:
    """Rank and conference by school at the checkpoint before each week, loaded once per checkpoint."""

    def __init__(self, con: sqlite3.Connection, season_id: int):
        self.con = con
        self.checkpoints = _checkpoint_tables(con, season_id)
        self.loaded: dict[int | None, dict[str, tuple[int, str]]] = {}

    def at(self, week: int) -> dict[str, tuple[int, str]]:
        checkpoint_id = _entering(self.checkpoints, week)
        if checkpoint_id not in self.loaded:
            self.loaded[checkpoint_id] = _standings(self.con, checkpoint_id)
        return self.loaded[checkpoint_id]


def _bowl_games(con: sqlite3.Connection, season_id: int, standings: _Standings) -> list[sqlite3.Row]:
    rows = con.execute("SELECT * FROM games WHERE season_id = ? AND postseason = 1", (season_id,)).fetchall()
    if not rows:
        return []
    first_week = min(g["week"] for g in rows)
    opening = {name: conf for name, (_, conf) in standings.at(first_week).items()}
    return sorted((g for g in rows if _is_bowl(g, first_week, opening)), key=_sort_key)


def _football_season(con: sqlite3.Connection, year: int) -> sqlite3.Row | None:
    return con.execute(
        "SELECT sn.* FROM seasons sn JOIN sports s USING(sport_id) WHERE s.slug = 'cfb' AND sn.year = ?", (year,),
    ).fetchone()


def _has_bowl_rows(con: sqlite3.Connection, season_id: int, rows: list[sqlite3.Row]) -> bool:
    if not rows:
        return False
    first_week = min(g["week"] for g in rows)
    opening_unnamed = []
    for g in rows:
        if game_name(g) or g["week"] != first_week:
            if _is_bowl(g, first_week, {}):
                return True
        else:
            opening_unnamed.append(g)
    if not opening_unnamed:
        return False
    opening = {name: conf for name, (_, conf) in _Standings(con, season_id).at(first_week).items()}
    return any(_is_bowl(g, first_week, opening) for g in opening_unnamed)


def _season_has_bowls(con: sqlite3.Connection, season_id: int) -> bool:
    rows = con.execute("SELECT * FROM games WHERE season_id = ? AND postseason = 1", (season_id,)).fetchall()
    return _has_bowl_rows(con, season_id, rows)


def _has_bowls(con: sqlite3.Connection, year: int) -> bool:
    season = _football_season(con, year)
    return season is not None and _season_has_bowls(con, int(season["season_id"]))


def bowl_season(con: sqlite3.Connection, year: int) -> BowlSeason | None:
    """A football season's bowl and playoff games, or None when it has none."""
    season = _football_season(con, year)
    if season is None:
        return None
    season_id = int(season["season_id"])
    standings = _Standings(con, season_id)
    games = _bowl_games(con, season_id, standings)
    if not games:
        return None
    at = standings.at
    result = BowlSeason(season, games)
    result.ranks = {
        g["game_id"]: {name: rank for name, (rank, _) in at(g["week"]).items() if rank <= _RANK_SHOWN}
        for g in games
    }
    if any(g["home_handicap"] is None for g in games):
        result.provisional = _provisional_lines(con, season_id)
    result.links, result.marks = _season_team_directory(con, season_id)
    return result


def bowl_years(con: sqlite3.Connection) -> list[int]:
    """Football seasons with at least one bowl or playoff game, newest first."""
    by_season: dict[int, tuple[int, list[sqlite3.Row]]] = {}
    for row in con.execute(
        "SELECT sn.year, g.* FROM seasons sn JOIN sports s USING(sport_id) JOIN games g USING(season_id) "
        "WHERE s.slug = 'cfb' AND g.postseason = 1 ORDER BY sn.year DESC"
    ):
        season_id = int(row["season_id"])
        entry = by_season.get(season_id)
        if entry is None:
            by_season[season_id] = (int(row["year"]), [row])
        else:
            entry[1].append(row)
    return [year for season_id, (year, rows) in by_season.items() if _has_bowl_rows(con, season_id, rows)]


def _default_year(con: sqlite3.Connection) -> int | None:
    """The current season once it has bowls, otherwise the latest season that did."""
    seasons = con.execute(
        "SELECT sn.season_id, sn.year FROM seasons sn JOIN sports s USING(sport_id) "
        "WHERE s.slug = 'cfb' ORDER BY sn.year = s.current_season DESC, sn.year DESC"
    ).fetchall()
    return next((int(y) for sid, y in seasons if _season_has_bowls(con, int(sid))), None)


def _matchup(bowls: BowlSeason, game: sqlite3.Row) -> str:
    ranks = bowls.ranks.get(game["game_id"], {})

    def team(name: str) -> str:
        prefix = f'<span class="bowl-rank">#{ranks[name]}</span> ' if name in ranks else ""
        return f'<span class="bowl-team">{prefix}{_team_label(name, bowls.links.get(name), bowls.marks.get(name))}</span>'

    site = "vs" if game["neutral_site"] else "at"
    return f'{team(game["away_school"])} <span class="bowl-at">{site}</span> {team(game["home_school"])}'


def _line_cells(bowls: BowlSeason, game: sqlite3.Row) -> tuple[str, str]:
    """The CORS pick with its margin, linked to the game card, and the pick's win chance."""
    line = _schedule_line(game, bowls.provisional)
    if line is None or game["status"] == "cancelled":
        return _MISSING, _MISSING
    handicap = Decimal(line)
    if handicap == 0:
        pick, chance = "Pick’em", _format_win_chance(Decimal(0), sport_slug="cfb")
    elif handicap < 0:
        pick = f'{escape(game["home_school"])} −{abs(handicap):.2f}'
        chance = _format_win_chance(handicap, sport_slug="cfb")
    else:
        pick = f'{escape(game["away_school"])} −{abs(handicap):.2f}'
        chance = _format_win_chance(handicap.copy_negate(), sport_slug="cfb")
    path = game_card_path(game, "cfb", bowls.year, provisional=game["game_id"] in bowls.provisional)
    if path:
        pick = f'<a class="share-spread" href="{escape(path, quote=True)}">{pick}</a>'
    return pick, chance


def _title_cell(game: sqlite3.Row) -> str:
    return escape(game_name(game)) or _MISSING


def _date_cell(game: sqlite3.Row) -> str:
    # Older archives store a kickoff of local midnight for a date without a time.
    return _when(game).removesuffix(" · 12:00 AM ET")


def bowl_table_html(bowls: BowlSeason, *, label: str) -> str:
    named = any(game_name(g) for g in bowls.games)
    show_results = bowls.finals > 0
    show_drama = show_results and any(g["aev"] is not None or g["aev_html"] for g in bowls.games)
    rows = []
    for g in bowls.games:
        pick, chance = _line_cells(bowls, g)
        bev, aev = _game_bev_aev_cells(g, "cfb")
        cells = [f'<td class="bowl-when">{escape(_date_cell(g))}</td>']
        if named:
            missing = "" if game_name(g) else " data-missing"
            cells.append(f'<td class="bowl-name"{missing}>{_title_cell(g)}</td>')
        cells.append(f'<th scope="row" class="bowl-matchup">{_matchup(bowls, g)}</th>')
        cells.append(f'<td data-label="CORS pick">{pick}</td>')
        cells.append(f'<td class="num" data-label="Win chance">{chance}</td>')
        cells.append(f'<td class="num" data-label="BEV">{bev}</td>')
        if show_results:
            cells.append(f'<td class="num" data-label="Score (away–home)">{_game_score(g)}</td>')
        if show_drama:
            cells.append(f'<td class="num" data-label="AEV">{aev}</td>')
        rows.append(f"<tr>{''.join(cells)}</tr>")
    headers = ['<th scope="col">Date</th>']
    if named:
        headers.append('<th scope="col">Bowl</th>')
    headers += [
        '<th scope="col">Matchup</th>',
        '<th scope="col">CORS pick</th>',
        '<th scope="col" class="num">Win chance</th>',
        '<th scope="col" class="num"><abbr title="Before Excitement Value">BEV</abbr></th>',
    ]
    if show_results:
        headers.append('<th scope="col" class="num">Score <span class="bowl-at">(A–H)</span></th>')
    if show_drama:
        headers.append('<th scope="col" class="num"><abbr title="After Excitement Value">AEV</abbr></th>')
    return (
        f'<div class="table-scroll" role="region" aria-label="{escape(label, quote=True)}" tabindex="0">'
        f'<table class="bowl-table"><thead><tr>{"".join(headers)}</tr></thead>'
        f'<tbody>{"".join(rows)}</tbody></table></div>'
    )


def _count_text(bowls: BowlSeason) -> str:
    total = len(bowls.games)
    text = plural(total, "bowl and playoff game")
    if bowls.finals == total:
        return f"{text}, all final"
    if bowls.finals:
        return f"{text} · {bowls.finals} final, {total - bowls.finals} to play"
    return text


def bowls_dropdown_html(con: sqlite3.Connection, year: int) -> str:
    """A collapsed bowl summary for the season schedule and spreads pages."""
    bowls = bowl_season(con, year)
    if bowls is None:
        return ""
    table = bowl_table_html(bowls, label=bowls.season["label"] + " bowl games")
    return (
        '<details class="bowl-dropdown" id="bowls">'
        f'<summary>Bowl games <span class="bowl-count">{escape(_count_text(bowls))}</span></summary>'
        f"{table}"
        f'<p class="bowl-more"><a href="/cfb/{bowls.year}/bowls">Bowl season page</a></p>'
        "</details>"
    )


def _season_links(con: sqlite3.Connection, year: int) -> str:
    seasons = con.execute(
        "SELECT sn.season_id, sn.year FROM seasons sn JOIN sports s USING(sport_id) "
        "WHERE s.slug = 'cfb' ORDER BY sn.year DESC"
    ).fetchall()
    older = next((int(y) for sid, y in seasons if y < year and _season_has_bowls(con, int(sid))), None)
    newer = next((int(y) for sid, y in reversed(seasons) if y > year and _season_has_bowls(con, int(sid))), None)
    links = []
    if older is not None:
        links.append(f'<a href="/cfb/{older}/bowls">‹ {older} bowls</a>')
    if newer is not None:
        links.append(f'<a href="/cfb/{newer}/bowls">{newer} bowls ›</a>')
    return f'<p class="bowl-seasons">{" · ".join(links)}</p>' if links else ""


def render_bowls(con: sqlite3.Connection, year: int | None = None) -> tuple[str | None, bool]:
    """Render one season's bowl and playoff games; without a year, the newest bowl season."""
    if year is None:
        year = _default_year(con)
        if year is None:
            return None, False
    bowls = bowl_season(con, year)
    if bowls is None:
        return None, False
    label = bowls.season["label"]
    path = f"/cfb/{year}/bowls"
    hints = []
    if any(game_card_path(g, "cfb", year, provisional=g["game_id"] in bowls.provisional) for g in bowls.games):
        hints.append("Select a CORS pick to open the game card.")
    hints.append("Ranks are CORS ranks entering each game’s week. BEV rates pregame appeal on a 0–100 scale.")
    if not any(game_name(g) for g in bowls.games):
        hints.append("Bowl names are not recorded for this season.")
    body = (
        f"<h1>{escape(label)} college football bowl games</h1>"
        f'<p class="bowl-summary">{escape(_count_text(bowls))}.</p>'
        f'<p class="spread-hint">{escape(" ".join(hints))}</p>'
        f"{bowl_table_html(bowls, label=label + ' bowl games')}"
        f"{_season_links(con, year)}"
    )
    related = [
        (f"/cfb/{year}", f"{label} season"),
        (f"/cfb/{year}/schedule", "Full schedule"),
        (f"/cfb/{year}/spreads", "CORS spreads"),
        ("/cfb/playoff", "Playoff simulator"),
    ]
    crumbs = sport_crumbs("cfb", (f"/cfb/{year}", f"{label} season"), (path, "Bowl games"))
    names = [game_name(g) for g in bowls.games if game_name(g)]
    sample = f" including the {names[0]}" if names else ""
    description = (f"{label} college football bowl season: {_count_text(bowls)}{sample}, "
                   "with CORS spreads, win chances and BEV.")
    html = _layout(
        con, f"{label} bowl games: CORS spreads and win chances | SportsRank", body,
        active="bowls", body_class="record-book bowls-page", related_nav=related, sport_slug="cfb",
        canonical_path=path, description=description, breadcrumbs=crumbs,
    )
    return html, bool(bowls.season["is_final"])
