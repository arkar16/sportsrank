"""Homepage rankings markup shared by the served and static record books."""

import sqlite3

from .ranking_movement import delta_cors_th, rank_change_th, rank_th


def postseason_next_games(con: sqlite3.Connection, season_id: int, next_week: int | None) -> dict[str, sqlite3.Row]:
    """Index the earliest unplayed bowl or playoff fixture per team, across weeks.

    The ordinary next-week slate takes priority. Never use a later regular-season
    game to fill a real bye, or a provisional line to replace an issued one.
    """
    if next_week is None:
        return {}
    games = {}
    cursor = con.cursor()
    cursor.row_factory = sqlite3.Row
    for game in cursor.execute(
        "SELECT g.*,p.home_handicap AS provisional FROM games g "
        "LEFT JOIN provisional_spreads p ON p.game_id=g.game_id AND g.home_handicap IS NULL "
        "WHERE g.season_id=? AND g.week>=? AND g.postseason=1 AND g.status NOT IN ('cancelled','canceled','postponed','final') "
        "AND g.home_score IS NULL AND g.away_score IS NULL "
        "ORDER BY g.week,COALESCE(NULLIF(g.start_utc,''),g.game_date),g.game_id", (season_id, next_week),
    ):
        for team in (game["home_school"], game["away_school"]):
            games.setdefault(team, game)
    return games


def next_game_cell_html(game, school, year, ranks, team_links, marks):
    """Reuse the homepage's opponent links, site, handicap sign and game card."""
    from .render import _home_game_html, game_card_path

    provisional = game["provisional"]
    path = game_card_path(game, "cfb", year, provisional=provisional is not None)
    return _home_game_html(school, game, ranks, team_links, marks, forecast_path=path, provisional=provisional)


def home_rankings_table(
    rows: list[str],
    forecast_link: str,
    *,
    baseline_label: str | None,
    last_week: int | None,
    next_week: int | None,
    live: bool = False,
    postseason: bool = False,
) -> str:
    count = len(rows)
    last_title, next_title = ("This week’s results", "Upcoming games") if live else ("Last Week", "Next Week")
    last_label = f"<small>Week {last_week}</small>" if last_week is not None else ""
    next_label = f"Week {next_week} · CORS spread" if next_week is not None and not live else "CORS spread"
    if postseason:
        next_title, next_label = "Next Game", "CORS spread"
    headings = (
        f'{rank_th(bool(rows))}<th scope="col">Team</th><th scope="col">Conference</th>'
        f'{rank_change_th(baseline_label, home=True)}{delta_cors_th(baseline_label, home=True)}'
        '<th scope="col" class="num">Record</th><th scope="col" class="num">CORS rating</th>'
        f'<th scope="col" class="home-result" data-unsortable>{last_title}{last_label}</th>'
        f'<th scope="col" class="home-result" data-unsortable>{next_title}<small>{next_label}</small></th>'
    )
    return (
        f'<h2 id="cors-rankings">CORS rankings ({count} {"team" if count == 1 else "teams"})</h2>'
        f'{forecast_link}<p class="home-scroll-hint">Scroll across for scores and spreads.</p>'
        '<div class="table-scroll" role="region" aria-labelledby="cors-rankings" tabindex="0">'
        '<table class="home-rankings" data-sortable="rankings"><colgroup><col class="rank"><col class="team">'
        '<col><col class="change" span="2"><col class="record"><col class="rating"><col span="2"></colgroup>'
        f'<thead><tr>{headings}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>'
    )
