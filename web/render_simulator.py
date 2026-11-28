"""Conditional active-season conference standings and modeled title odds."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from functools import lru_cache
from hashlib import blake2b
from html import escape
from math import ceil, floor
from random import Random

from .archive_forms import form, select
from .render import _conference_slug, _layout, _win_probability
from .render_conferences import _INDEPENDENTS, _is_conference_game

TRIALS = 128


@dataclass(frozen=True)
class Fixture:
    key: str
    game_id: int
    home: int
    away: int
    league: bool
    margin: float
    probability: float
    label: str
    when: str


@dataclass
class Race:
    members: list
    overall_wins: list
    overall_games: list
    league_wins: list
    league_games: list
    head_wins: list
    head_games: list
    pending: list
    samples: dict


def _fixture_period(slug, g):
    return str(g["week"]) if slug == "cfb" else g["game_date"][:10]


def _fixture_key(slug, year, g):
    # The same team schedules can be re-exported after a newer sport grows.
    # Archive row offsets therefore cannot serve as public scenario identifiers.
    identity = "|".join((slug, str(year), _fixture_period(slug, g), g["home_school"], g["away_school"]))
    return blake2b(identity.encode(), digest_size=8).hexdigest()


def _title_week(year):
    end = date(year, 11, 30)
    thanksgiving = end - timedelta(days=(end.weekday() - 3) % 7)
    return thanksgiving + timedelta(days=4)


@lru_cache(maxsize=80)
def _load_race(con, slug, sid, year, conference):
    season = con.execute("SELECT * FROM seasons WHERE sport_id=? AND year=?", (sid, year)).fetchone()
    field = con.execute(
        "SELECT m.*,p.canonical_name,p.slug,COALESCE(h.points,?) AS hfa FROM season_members m "
        "JOIN programs p USING(program_id) LEFT JOIN home_courts h USING(season_id,program_id) "
        "WHERE m.season_id=? ORDER BY p.canonical_name",
        (season["home_advantage"], season["season_id"]),
    ).fetchall()
    members = [r for r in field if r["conference"] == conference]
    positions = {r["program_id"]: i for i, r in enumerate(members)}
    schools = {r["program_id"]: r for r in field}
    size = len(members)
    zero = [0] * size

    def square():
        return [[0] * size for _ in members]

    race = Race(
        members,
        zero.copy(),
        zero.copy(),
        zero.copy(),
        zero.copy(),
        square(),
        square(),
        [],
        {
            r["handicap_band"]: (r["winner_delta"], r["loser_delta"], r["samples"])
            for r in con.execute("SELECT * FROM impact_samples WHERE sport_id=?", (sid,))
        },
    )
    if not size:
        return race
    placeholders = ",".join("?" for _ in members)
    games = con.execute(
        "SELECT game_id,week,game_date,home_school,away_school,home_program_id,away_program_id,home_division,away_division,"
        "home_score,away_score,home_handicap_num,conference_game,postseason,neutral_site FROM games WHERE season_id=? "
        f"AND (home_program_id IN ({placeholders}) OR away_program_id IN ({placeholders})) ORDER BY week,game_date,game_id",
        (season["season_id"], *positions, *positions),
    ).fetchall()

    def unordered_pair(game):
        return _fixture_period(slug, game), frozenset((game["home_school"], game["away_school"]))

    played = {unordered_pair(g) for g in games if g["home_score"] is not None and g["away_score"] is not None}
    checkpoint = (
        int(season["latest_checkpoint"].removeprefix("W"))
        if season["latest_checkpoint"].startswith("W")
        else 0
    )
    title_day = _title_week(year)
    for g in games:
        home = positions.get(g["home_program_id"], -1)
        away = positions.get(g["away_program_id"], -1)
        league = home >= 0 and away >= 0 and _is_conference_game(g, conference, conference)
        scored = g["home_score"] is not None and g["away_score"] is not None
        # Conference title week can contain provider fixtures without a phase.
        # The postseason projection selects its field solely from simulated standings.
        if slug == "cfb" and league and g["conference_game"] is None and g["game_date"]:
            when = date.fromisoformat(g["game_date"][:10])
            if title_day <= when < title_day + timedelta(days=7):
                if not scored:
                    continue
                league = False
            if when >= title_day + timedelta(days=7):
                league = False
        if scored:
            w = 1 if g["home_score"] > g["away_score"] else 0 if g["home_score"] < g["away_score"] else 0.5
            for team, other, won in ((home, away, w), (away, home, 1 - w)):
                if team < 0:
                    continue
                race.overall_wins[team] += won
                race.overall_games[team] += 1
                if league:
                    race.league_wins[team] += won
                    race.league_games[team] += 1
                    race.head_wins[team][other] += won
                    race.head_games[team][other] += 1
            continue
        key = _fixture_key(slug, year, g)
        if (
            unordered_pair(g) in played
            or g["postseason"]
            or g["week"] < checkpoint
            or (slug == "cfb" and g["week"] == checkpoint)
        ):
            continue
        if g["home_score"] is not None or g["away_score"] is not None:
            continue
        margin = g["home_handicap_num"]
        if margin is None:
            h, a = schools.get(g["home_program_id"]), schools.get(g["away_program_id"])

            def rating(member, division):
                return member["rating"] if member else -26.0 if slug == "cbb" or division == "fcs" else -22.0

            advantage = 0 if g["neutral_site"] else h["hfa"] if h else season["home_advantage"]
            margin = rating(h, g["home_division"]) - rating(a, g["away_division"]) + advantage
        else:
            margin = -margin
        label = f"{g['away_school']} {'vs.' if g['neutral_site'] else 'at'} {g['home_school']}"
        race.pending.append(
            Fixture(
                key,
                g["game_id"],
                home,
                away,
                league,
                margin,
                _win_probability(margin, sport_slug=slug),
                label,
                g["game_date"] or f"Week {g['week']}",
            )
        )
    return race


def _ordering(wins, games, overall, overall_games, head, head_games, ratings):
    def pct(w, n):
        return w / n if n else 0

    tied = defaultdict(list)
    for i, w in enumerate(wins):
        tied[pct(w, games[i])].append(i)
    order = []
    for p, group in sorted(tied.items(), reverse=True):

        def tiebreak(i, peers=group):
            return (
                pct(sum(head[i][j] for j in peers), sum(head_games[i][j] for j in peers)),
                pct(overall[i], overall_games[i]),
                ratings[i],
                -i,
            )

        order.extend(sorted(group, key=tiebreak, reverse=True))
    return order


def _bracket(seeds):
    """Order the next power-of-two bracket, giving byes to the highest seeds."""
    positions = [0]
    while len(positions) < len(seeds):
        last = 2 * len(positions) - 1
        positions = [v for pos in positions for v in (pos, last - pos)]
    return [seeds[pos] if pos < len(seeds) else None for pos in positions]


def project(race, slug, picks, year, conf):
    size = len(race.members)
    ratings = [t["rating"] for t in race.members]
    league_n = race.league_games.copy()
    overall_n = race.overall_games.copy()
    head_n = [r.copy() for r in race.head_games]
    expected_l = race.league_wins.copy()
    expected_o = race.overall_wins.copy()
    expected_head = [r.copy() for r in race.head_wins]
    games = []
    for g in race.pending:
        p = {"home": 1.0, "away": 0.0}.get(picks.get(g.key), g.probability)
        games.append((g.home, g.away, g.league, p))
        for team, other, prob in ((g.home, g.away, p), (g.away, g.home, 1 - p)):
            if team >= 0:
                overall_n[team] += 1
                expected_o[team] += prob
            if g.league:
                league_n[team] += 1
                head_n[team][other] += 1
                expected_head[team][other] += prob
                expected_l[team] += prob
    order = _ordering(expected_l, league_n, expected_o, overall_n, expected_head, head_n, ratings)
    neutral = [[_win_probability(a - b, sport_slug=slug) for b in ratings] for a in ratings]
    rng = Random(f"{slug}/{year}/{conf}")
    titles = [0] * size
    first = [0] * size
    finalists = [0] * size
    for _ in range(TRIALS):
        league = race.league_wins.copy()
        overall = race.overall_wins.copy()
        head = [r.copy() for r in race.head_wins]
        for h, a, is_league, p in games:
            winner, loser = (h, a) if rng.random() < p else (a, h)
            if winner >= 0:
                overall[winner] += 1
            if is_league:
                league[winner] += 1
                head[winner][loser] += 1
        seeds = _ordering(league, league_n, overall, overall_n, head, head_n, ratings)
        first[seeds[0]] += 1
        bracket = seeds[:2] if slug == "cfb" else _bracket(seeds)
        while len(bracket) > 1:
            if len(bracket) == 2:
                for i in bracket:
                    if i is not None:
                        finalists[i] += 1
            winners = []
            for a, b in zip(bracket[::2], bracket[1::2]):
                if a is None or b is None:
                    winners.append(b if a is None else a)
                else:
                    winners.append(a if rng.random() < neutral[a][b] else b)
            bracket = winners
        titles[bracket[0]] += 1
    return order, expected_l, league_n, expected_o, overall_n, first, finalists, titles


def _preview(race, g, side):
    # The winner's handicap is negative when the selected side was favored.
    handicap = -g.margin if side == "home" else g.margin
    nearest = floor(handicap / 5 + 0.5) if handicap >= 0 else ceil(handicap / 5 - 0.5)
    if not race.samples:
        return "No historical sample"
    band = min(race.samples, key=lambda b: abs(b - nearest))
    gain, loss, n = race.samples[band]
    return f"Winner {gain:+.2f}, loser {loss:+.2f} ({n:,} games)"


def _record(wins, games):
    return f"{wins:g}–{games - wins:g}"


def render_simulator(con, slug, query):
    sport = con.execute("SELECT * FROM sports WHERE slug=?", (slug,)).fetchone()
    if not sport:
        return None
    sid, year = sport["sport_id"], sport["current_season"]
    confs = {
        _conference_slug(r[0]): r[0]
        for r in con.execute(
            "SELECT DISTINCT conference FROM season_members JOIN seasons USING(season_id) WHERE sport_id=? AND year=? "
            "AND conference NOT IN ('','—') ORDER BY conference",
            (sid, year),
        )
        if r[0] not in _INDEPENDENTS
    }
    conf = query.get("conf", "")
    path = f"/{slug}/simulator"
    body = [
        f"<h1>{year} conference race simulator</h1><p>{escape(sport['name'])} · Choose a conference to project its standings and postseason.</p>",
        form(
            path,
            [select("conf", "Conference", [("", "Choose conference"), *confs.items()], conf)],
            "Open race",
        ),
    ]
    if conf not in confs:
        return _layout(
            con, "Conference race simulator | SportsRank", "".join(body), sport_slug=slug, active="simulator"
        )
    race = _load_race(con, slug, sid, year, confs[conf])
    picks = {}
    for g in race.pending:
        side = query.get("pick_" + g.key, query.get(f"pick_{g.game_id}"))
        if side in ("home", "away"):
            picks[g.key] = side
    order, league, league_n, overall, overall_n, first, finalists, titles = project(
        race, slug, picks, year, conf
    )
    body += [
        (
            f"<h2>{escape(confs[conf])} projected standings</h2><p>{len(picks)} selected outcomes. "
            f'<a href="{path}?conf={conf}">Reset picks</a> · <a href="/{slug}/conferences/{conf}/{year}">Conference record book</a></p>'
        ),
        (
            '<div class="table-scroll"><table id="race"><thead><tr><th>Team</th><th>Actual conference W–L</th>'
            "<th>Projected conference W–L</th><th>Actual overall W–L</th><th>Projected overall W–L</th>"
            "<th>Finish first</th><th>Reach final</th><th>Win title</th></tr></thead><tbody>"
        ),
    ]
    for i in order:
        team = race.members[i]

        body.append(
            f'<tr><th><a href="/{slug}/teams/{escape(team["slug"])}/{year}">{escape(team["canonical_name"])}</a></th>'
            f"<td>{_record(race.league_wins[i], race.league_games[i])}</td><td>{league[i]:.1f}–{league_n[i] - league[i]:.1f}</td>"
            f"<td>{_record(race.overall_wins[i], race.overall_games[i])}</td><td>{overall[i]:.1f}–{overall_n[i] - overall[i]:.1f}</td>"
            f"<td>{first[i] / TRIALS:.1%}</td><td>{finalists[i] / TRIALS:.1%}</td><td>{titles[i] / TRIALS:.1%}</td></tr>"
        )
    bracket_note = (
        "The top two play a neutral-site final."
        if slug == "cfb"
        else "All league members enter a seeded neutral-site single-elimination bracket with byes."
    )
    body += [
        "</tbody></table></div>",
        f"<p>Projected records sum expected wins across the retained regular-season schedule. "
        f"The {TRIALS} repeatable simulations order teams by conference win percentage, head-to-head percentage "
        "within a tie, overall win percentage, then CORS. " + bracket_note + " These are modeled title odds. "
        "At 50%, simulation sampling error is about ±9 percentage points (95%). Conference-specific qualification and tournament formats may differ.</p>",
        (
            f'<h2>Remaining games</h2><form method="get" action="{path}"><input type="hidden" name="conf" value="{conf}">'
            '<div class="table-scroll"><table><thead><tr><th>Date or week</th><th>Game</th><th>Home win chance</th>'
            "<th>Your outcome</th><th>Estimated ΔCORS</th></tr></thead><tbody>"
        ),
    ]
    for g in race.pending:
        side = picks.get(g.key, "")
        outcomes = [("away", "Away"), ("home", "Home")]
        if side:
            outcomes.append(("", "Use CORS"))
        pick = " ".join(
            f'<label><input type="radio" name="pick_{g.key}" value="{value}"'
            + (" checked" if value == side else "")
            + f"> {label}</label>"
            for value, label in outcomes
        )
        body.append(
            f"<tr><td>{escape(g.when)}</td><th>{escape(g.label)}</th><td>{g.probability:.1%}</td>"
            f'<td><div role="group" aria-label="Winner for {escape(g.label)}">{pick}</div></td>'
            f"<td>{_preview(race, g, side) if side else '—'}</td></tr>"
        )
    body += [
        '</tbody></table></div><button type="submit">Recalculate standings</button></form>',
        (
            "<p>Finished games are fixed. Unselected games use archived pregame probabilities or the latest "
            "ratings and venue when a spread is unavailable. Estimated rating changes average observed winner and loser "
            "Kalman changes in completed seasons with a similar pregame handicap (five-point bands). "
            "The preview leaves the ratings used for other games fixed.</p>"
        ),
    ]
    return _layout(
        con, "Conference race simulator | SportsRank", "".join(body), sport_slug=slug, active="simulator"
    )
