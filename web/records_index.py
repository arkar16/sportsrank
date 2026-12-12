"""Compile retrospective season records and grades of archived pregame spreads."""

from collections import defaultdict
from functools import lru_cache
import json
import sqlite3
import zlib

from .render import _win_probability
from .schema import REGULAR_WEEK_ENDS
from .spread_bands import BANDS, band_for


def _build_season_records(con):
    con.executescript("""
        CREATE TEMP TABLE played (
            season_id INTEGER, program_id INTEGER, games INTEGER, rated INTEGER, sos REAL,
            ooc_points REAL, ooc_games INTEGER, PRIMARY KEY(season_id, program_id)
        ) WITHOUT ROWID;

        WITH sides AS (
            SELECT season_id, home_program_id AS program_id, away_program_id AS opponent_id,
                   home_score - away_score AS margin
            FROM games WHERE home_score IS NOT NULL AND away_score IS NOT NULL
            UNION ALL
            SELECT season_id, away_program_id, home_program_id, away_score - home_score
            FROM games WHERE home_score IS NOT NULL AND away_score IS NOT NULL
        ), opponents AS (
            SELECT g.*, opp.rating,
                   (m.conference IS NOT opp.conference OR m.conference IN ('Independents','FBS Independents','Indep.')) AS ooc
            FROM sides g JOIN season_members m USING(season_id, program_id)
            LEFT JOIN season_members opp ON opp.season_id=g.season_id AND opp.program_id=g.opponent_id
        )
        INSERT INTO played
        SELECT season_id, program_id, COUNT(*), COUNT(rating), AVG(rating),
               SUM(CASE WHEN margin=0 THEN 0.5 ELSE margin>0 END) FILTER (WHERE ooc),
               COUNT(*) FILTER (WHERE ooc)
        FROM opponents GROUP BY season_id, program_id;

        INSERT INTO season_records_summary
        SELECT s.sport_id, s.year, m.program_id, s.is_final, m.rank, m.rating, m.record_text, m.conference,
               COALESCE(g.games,0), COALESCE(g.rated,0), g.sos,
               CASE WHEN prior.rating IS NOT NULL THEN p.year END, prior.rating, m.rating - prior.rating
        FROM season_members m JOIN seasons s USING(season_id)
        LEFT JOIN played g USING(season_id, program_id)
        LEFT JOIN seasons p ON p.sport_id=s.sport_id AND p.year=s.year-1 AND p.is_final=1
        LEFT JOIN season_members prior ON prior.season_id=p.season_id AND prior.program_id=m.program_id;

        INSERT INTO conference_season_records
        SELECT s.sport_id, s.year, m.conference, s.is_final, AVG(m.rating), MAX(m.rating), COUNT(*),
               1.0 * SUM(g.ooc_points) / SUM(g.ooc_games)
        FROM season_members m JOIN seasons s USING(season_id)
        LEFT JOIN played g USING(season_id, program_id)
        WHERE m.conference NOT IN ('','—')
        GROUP BY s.season_id, m.conference;
        DROP TABLE played;

        WITH thresholds(kind, cutoff) AS (VALUES ('rank_1',1), ('top_10',10), ('top_25',25)),
        runs AS (
            SELECT sport_id, program_id, kind, year, closing_cors,
                   year - ROW_NUMBER() OVER (PARTITION BY sport_id, program_id, kind ORDER BY year) AS run
            FROM season_records_summary JOIN thresholds ON closing_rank <= cutoff
            WHERE is_final=1
        )
        INSERT INTO program_streaks
        SELECT sport_id, program_id, kind, MIN(year), MAX(year), COUNT(*), MAX(closing_cors)
        FROM runs GROUP BY sport_id, program_id, kind, run;
    """)


def _build_game_grades(con):
    @lru_cache(maxsize=16384)
    def probability(spread, slug):
        return _win_probability(spread, sport_slug=slug)

    @lru_cache(maxsize=16384)
    def bucket(spread, slug):
        return band_for(BANDS[slug], spread).key

    con.create_function("favorite_probability", 2, probability, deterministic=True)
    con.create_function("spread_band", 2, bucket, deterministic=True)
    try:
        for sport_id, slug in con.execute("SELECT sport_id,slug FROM sports"):
            early, mid = REGULAR_WEEK_ENDS[slug]
            con.execute("""
                WITH predictions AS (
                    SELECT i.game_id, i.sport_id, i.year, g.week, g.neutral_site, g.postseason,
                           -g.home_handicap_num AS predicted, ABS(g.home_handicap_num) AS spread,
                           g.home_score - g.away_score AS actual, i.home_conf, i.away_conf
                    -- Stream completed games in release order. A conference
                    -- index would scatter both the score reads and grade writes.
                    FROM game_impact i NOT INDEXED JOIN games g USING(game_id)
                    WHERE i.sport_id=? AND g.home_handicap_num IS NOT NULL
                )
                INSERT INTO eval_game_facts (
                    game_id, sport_id, year, week, season_stage, neutral_site, home_favored,
                    abs_spread, spread_bucket, pred_win_prob, fav_won, covered_cors,
                    signed_err, abs_err, sq_err, home_conf, away_conf
                )
                SELECT game_id, sport_id, year, week,
                       CASE WHEN postseason THEN 'postseason' WHEN week<=? THEN 'early'
                            WHEN week<=? THEN 'mid' ELSE 'late' END,
                       neutral_site, CASE WHEN predicted!=0 THEN predicted>0 END,
                       spread, spread_band(spread,?),
                       favorite_probability(spread,?),
                       CASE WHEN predicted!=0 AND actual!=0 THEN predicted*actual>0 END,
                       CASE WHEN predicted!=0 AND predicted!=actual THEN (actual-predicted)*predicted>0 END,
                       predicted-actual, ABS(predicted-actual), (predicted-actual)*(predicted-actual),
                       home_conf, away_conf
                FROM predictions ORDER BY game_id
            """, (sport_id, early, mid, slug, slug))
    finally:
        con.create_function("spread_band", 2, None)
        con.create_function("favorite_probability", 2, None)


def _paired_quotes(candidates, observations):
    if len(candidates) == len(observations) == 1:
        yield candidates[0], observations[0]
        return
    # When the same matchup and final score repeat in a week, require a
    # one-to-one occurrence match on the archived identifier or game date.
    by_quote = defaultdict(list)
    for candidate in candidates:
        _, source_id, date, _ = candidate
        matches = [i for i, o in enumerate(observations) if source_id and str(o.get("game_id")) == source_id]
        if not matches and date:
            matches = [i for i, o in enumerate(observations) if (o.get("game_date") or "")[:10] == date]
        if len(matches) == 1:
            by_quote[matches[0]].append(candidate)
    for i, games in by_quote.items():
        if len(games) == 1:
            yield games[0], observations[i]


def _attach_market_lines(con):
    reports = con.execute("""
        SELECT s.season_id, ps.report_json_zlib
        FROM performance_seasons ps JOIN sports USING(sport_id) JOIN seasons s USING(sport_id, year)
        WHERE slug='cfb' AND length(ps.report_json_zlib)>0
    """)
    for season_id, blob in reports:
        quotes = defaultdict(list)
        for row in json.loads(zlib.decompress(blob)).get("games", ()):
            if row.get("market_home_handicap") is not None and row.get("market_status", "Compared") == "Compared":
                key = tuple(row[k] for k in ("week", "home", "away", "neutral_site", "home_score", "away_score"))
                quotes[key].append(row)
        if not quotes:
            continue

        games = defaultdict(list)
        for row in con.execute("""
            SELECT g.week, home_school, away_school, g.neutral_site, home_score, away_score,
                   g.game_id, excitement_source_game, game_date, home_handicap_num
            FROM games g JOIN eval_game_facts f ON f.game_id=g.game_id
            WHERE season_id=?
        """, (season_id,)):
            games[tuple(row[:6])].append(row[6:])

        updates = []
        for key, observations in quotes.items():
            home_score, away_score = key[-2:]
            for (game_id, _, _, handicap), quote in _paired_quotes(games.get(key, ()), observations):
                line = float(quote["market_home_handicap"])
                residual = home_score - away_score + line
                edge = line - handicap
                if edge == 0:
                    ats = "No pick"
                elif residual == 0:
                    ats = "Push"
                else:
                    ats = "Win" if edge * residual > 0 else "Loss"
                updates.append((quote.get("provider"), line, ats, residual**2, game_id))
        con.executemany("""
            UPDATE eval_game_facts SET market_provider=?, market_home_handicap=?, market_ats=?, market_sq_err=?
            WHERE game_id=?
        """, updates)


def build_records_index(con: sqlite3.Connection) -> None:
    """Build once in a fresh export, after season_members and game_impact."""
    _build_season_records(con)
    _build_game_grades(con)
    _attach_market_lines(con)
    con.execute("""
        INSERT INTO eval_group_totals
        SELECT sport_id,year,spread_bucket,season_stage,venue,band,
               COUNT(*),SUM(pick_ems),SUM(decisions),SUM(correct),SUM(expected_wins),
               SUM(signed_err),SUM(abs_err),SUM(sq_err),SUM(paired),SUM(paired_sq_err),SUM(market_sq_err),
               SUM(wins),SUM(losses),SUM(pushes)
        FROM eval_observations GROUP BY sport_id,year,spread_bucket,season_stage,venue,band
    """)
