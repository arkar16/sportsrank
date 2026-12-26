"""Compare both winners of upcoming games once per release, off the request path."""

from dataclasses import asdict, dataclass
import json
import sqlite3

from .render import _win_probability
from .render_watch import _EASTERN, _eastern_day, _parse_utc
from .slate_engine import MARGINS, PAGE_SIZE, Pick, load_slate, project_ratings


@dataclass(frozen=True)
class Comparison:
    query: dict[str, str]
    metric: str
    better: float
    worse: float


def _key(sport, year, pid):
    return f"rooting_slate:{sport}:{year}:{pid}"


def upcoming_ids(con, built_at):
    """A sport's last ranking can predate kickoff even if this release does not."""
    stamp = _parse_utc(built_at)
    today = stamp.astimezone(_EASTERN).date().isoformat()
    ids = set()
    for g in con.execute(
        "SELECT g.game_id,g.start_utc,g.date_only,g.game_date FROM games g JOIN seasons s USING(season_id) "
        "JOIN sports p USING(sport_id) WHERE s.year=p.current_season AND g.status='scheduled' "
        "AND g.home_score IS NULL AND g.away_score IS NULL"
    ):
        start = None if g["date_only"] else _parse_utc(g["start_utc"])
        if (start and start > stamp) or (not start and _eastern_day(g) >= today):
            ids.add(g["game_id"])
    return ids


def _ballots(con, season, upcoming):
    """Cover the next football slate or seven basketball dates, including every page."""
    sport = season.slug
    basketball = sport == "cbb"
    common = set(season.teams)
    remaining = 7 if basketball else 1
    for window, games in season.windows.items():
        # Go further if the only games so far involve the same school.
        if remaining <= 0 and not common:
            break
        if not any(g.game_id in upcoming for g in games):
            continue
        remaining -= 1
        pages = (len(games) + PAGE_SIZE - 1) // PAGE_SIZE if basketball else 1
        for page in range(1, pages + 1):
            query = {"date" if basketball else "week": window}
            if page > 1:
                query["page"] = str(page)
            for game in load_slate(con, sport, query).games:
                if game.game_id not in upcoming:
                    continue
                common.intersection_update((game.home.slug, game.away.slug))
                for mode, margin in MARGINS[sport].items():
                    home = project_ratings(con, season, [Pick(game, "home", margin)])
                    away = project_ratings(con, season, [Pick(game, "away", margin)])
                    yield game, dict(query, margin=mode), home, away


def _compare(team, game, home, away):
    """Prefer places gained, then a visible rating change, then the nearest competitor."""
    a, b = home[team.slug], away[team.slug]
    if a.rank != b.rank:
        return (3, abs(a.rank - b.rank)), "rank", a.rank < b.rank, a.rank, b.rank
    if abs(a.rating - b.rating) >= .05:
        return (2, abs(a.rating - b.rating)), "rating", a.rating > b.rating, a.rating, b.rating
    # A team isolated in the rankings may not move even one place. Compare
    # its lead over (or deficit to) the closer of the two teams playing.
    rival = min((game.home, game.away), key=lambda t: abs(t.rank - team.rank))
    x = round(a.rating, 2) - round(home[rival.slug].rating, 2)
    y = round(b.rating, 2) - round(away[rival.slug].rating, 2)
    if round(x - y, 2) == 0 or (x > y) != (rival == game.away):
        return None
    return (1, -abs(rival.rank - team.rank)), "gap", x > y, x, y


def _comparisons(con, season, upcoming):
    best = {}
    for game, query, home, away in _ballots(con, season, upcoming):
        upset = _win_probability(-abs(game.line), sport_slug=season.slug)
        for slug, team in season.teams.items():
            if slug in (game.home.slug, game.away.slug):
                continue
            result = _compare(team, game, home, away)
            if not result:
                continue
            score, metric, home_win, a, b = result
            # Prefer competitive games and close margins. Schedule order breaks ties.
            priority = (upset >= .01, score, query["margin"] == "close", upset)
            if slug in best and best[slug][0] >= priority:
                continue
            params = {**query, "team": slug, "pick_" + game.key: "home" if home_win else "away"}
            best[slug] = priority, Comparison(params, metric, a if home_win else b, b if home_win else a)
    return {slug: asdict(choice) for slug, (_, choice) in best.items()}


def build_rooting_index(con: sqlite3.Connection, built_at: str) -> None:
    factory, con.row_factory = con.row_factory, sqlite3.Row
    try:
        upcoming = upcoming_ids(con, built_at)
        for sport in ("cfb", "cbb"):
            slate = load_slate(con, sport, {})
            if not slate or slate.season.clock.phase == "final":
                continue
            season = slate.season
            choices = _comparisons(con, season, upcoming)
            con.executemany("INSERT INTO meta(key,value) VALUES (?,?)", (
                (_key(sport, season.year, t.pid), json.dumps(choices.get(t.slug), separators=(",", ":")))
                for t in season.teams.values()
            ))
    finally:
        con.row_factory = factory


def rooting_slate(con, sport, year, program_id):
    """Distinguish a team with no other games from an older, unindexed release."""
    row = con.execute("SELECT value FROM meta WHERE key=?", (_key(sport, year, program_id),)).fetchone()
    if not row:
        return None
    data = json.loads(row[0])
    if not data:
        return None, None
    choice = Comparison(**data)
    slate = load_slate(con, sport, choice.query)
    if not slate or not slate.team or slate.season.teams[slate.team].pid != program_id or len(slate.picks) != 1:
        return None
    return slate, choice
