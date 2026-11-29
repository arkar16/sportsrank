"""Homepage rankings markup shared by the served and static record books."""


def home_rankings_table(rows: list[str], headings: str, forecast_link: str) -> str:
    count = len(rows)
    return (
        f'<h2 id="cors-rankings">CORS rankings ({count} {"team" if count == 1 else "teams"})</h2>'
        f'{forecast_link}<p class="home-scroll-hint">Scroll across for scores and spreads.</p>'
        '<div class="table-scroll" role="region" aria-labelledby="cors-rankings" tabindex="0">'
        '<table class="home-rankings"><colgroup><col class="rank"><col class="team">'
        '<col><col class="change"><col class="record"><col class="rating"><col span="2"></colgroup>'
        f'<thead><tr>{headings}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>'
    )
