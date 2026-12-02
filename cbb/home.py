"""Basketball inputs for the shared football landing-page layout."""
from collections import defaultdict
from datetime import datetime
from hashlib import sha256
from pathlib import Path

from cfb.conference_pages import CONFERENCE_HONORS, conference_honors_route
from cfb.record_book import home_document, home_rankings
from cfb.reference_archive import season_team_routes
from spread_cards import CardURLs
from web import ranking_movement
from .record_book import EASTERN, season_name


def landing_page(archives, routes, presentation, checkpoint, edition_path, tournaments, *, model="CORS v0.4.0",
                 earlier_years=(), card_urls: CardURLs | None = None):
    season = archives[-1]
    ordered = list(season.rankings)
    requested = f"W{checkpoint['week']}" if "week" in checkpoint else None
    if "FINAL" in season.rankings:
        key = "FINAL"
    elif requested in season.rankings:
        key = requested
    else:
        key = ordered[-1]
    if key == "FINAL":
        scored_weeks = [game.week for game in season.games if game.home_score is not None and game.away_score is not None]
        last_week = max(scored_weeks) if scored_weeks else None
        next_week = None
        empty_result = "No game listed"
        empty_forecast = "Season complete"
        forecast_link = ""
    else:
        week = int(key[1:]) if key.startswith("W") and key[1:].isdigit() else int(checkpoint.get("week", 0))
        last_week = week - 1 if week else None
        next_week = week
        empty_result = "No game listed" if week else "No games yet"
        empty_forecast = "No game listed"
        forecast_link = f'<p><a href="/cbb/current.html#forecasts">Week {week} forecasts</a></p>'
    previous = ranking_movement.baseline_checkpoint("cbb", key, season.rankings)
    prior = season.rankings.get(previous, ())
    pregame_key = ranking_movement.cbb_pregame_checkpoint(key, season.rankings, last_week)
    pregame = season.rankings.get(pregame_key, ()) if pregame_key is not None else ()
    games = defaultdict(list)
    for game in season.games:
        if (next_week is not None and game.week == next_week) or (
            last_week is not None and game.week == last_week and game.home_score is not None and game.away_score is not None
        ):
            for school in (game.home, game.away):
                games[game.week, school].append(game)

    def card_url(game):
        if not card_urls or not game.start_utc:
            return None
        day = datetime.fromisoformat(game.start_utc).astimezone(EASTERN).date().isoformat()
        return card_urls.get((day, game.home, game.away, game.neutral_site))

    # Basketball ratings are issued at the start of a slate. Last week's opponents
    # use last week's ranks, and this week's spreads use the displayed checkpoint.
    rankings = home_rankings(
        season.rankings[key], season_team_routes(season, routes), games,
        previous=previous, previous_ranks={r.school: r.rank for r in prior},
        previous_ratings={r.school: r.rating for r in prior}, pregame_ranks={r.school: r.rank for r in pregame},
        week=last_week, next_week=next_week,
        empty_result=empty_result, empty_forecast=empty_forecast,
        conference_year=season.year, sport="basketball", card_url=card_url,
        forecast_link=forecast_link,
    )
    decades = defaultdict(list)
    for year in sorted({s.year for s in archives}.union(earlier_years), reverse=True):
        decades[year // 10 * 10].append(
            f'<a href="/cbb/seasons/{year}/index.html">{season_name(year)}</a>')
    archive = "".join(f'<div><h3>{d}s</h3><p>{" ".join(links)}</p></div>' for d, links in decades.items())
    links = (f'<p><a href="/cbb/teams/index.html">{len(routes)} program histories</a></p>'
             '<p><a href="/cbb/seasons/index.html">Season summaries</a></p>'
             '<p><a href="/cbb/conferences/index.html">Conference histories</a></p>'
             '<p><a href="/cbb/history/champions.html">CORS national champions</a></p>'
             '<p><a href="/cbb/history/last-place.html">Last-place finishers</a></p>'
             f'<p><a href="{conference_honors_route(sport="basketball")}">{CONFERENCE_HONORS}</a></p>'
             '<p><a href="/cbb/history/ncaa-champions.html">NCAA tournament champions</a></p>'
             f'<p id="forecasts"><a href="current.html#forecasts">Game forecasts</a></p>'
             f'<p><a href="editions/{edition_path.name}">Dated edition</a></p>')
    links += ('<p>All-time game excitement · <a href="/cbb/excitement/aev.html">AEV leaders</a>'
              ' · <a href="/cbb/excitement/bev.html">BEV leaders</a></p>')
    if tournaments:
        links += '<p><a href="/cbb/tournaments/index.html">March Madness picks and results</a></p>'
    cutoff_utc = checkpoint["cutoff_utc"] if (key == requested and "cutoff_utc" in checkpoint) else (season.updated_at or checkpoint["cutoff_utc"])
    date = datetime.fromisoformat(cutoff_utc).astimezone(EASTERN)
    label = season_name(season.year)
    stylesheet = Path(__file__).resolve().parents[1] / "cfb/assets/record-book.css"
    revision = sha256(stylesheet.read_bytes()).hexdigest()[:12]
    page = home_document("College Basketball | SportsRank", "Men’s college basketball",
                         f"{label} Division I &middot; {model} &middot; Rankings for {date:%B %d, %Y}", rankings,
                         f"/cbb/seasons/{season.year}/index.html", f"{label} standings", links, archive,
                         stylesheet=f"/cfb/assets/record-book.css?v={revision}", layout_class="basketball-home")
    return presentation.render(page.encode(), archive=False, sortable="data-sortable" in page)
