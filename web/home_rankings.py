"""Homepage rankings markup shared by the served and static record books."""

from .ranking_movement import delta_cors_th, rank_change_th, rank_th


def home_rankings_table(
    rows: list[str],
    forecast_link: str,
    *,
    baseline_label: str | None,
    last_week: int | None,
    next_week: int | None,
    live: bool = False,
) -> str:
    count = len(rows)
    last_title, next_title = ("This week’s results", "Upcoming games") if live else ("Last Week", "Next Week")
    last_label = f"<small>Week {last_week}</small>" if last_week is not None else ""
    next_label = f"Week {next_week} · CORS spread" if next_week is not None and not live else "CORS spread"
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
