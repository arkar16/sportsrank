"""Build the public game record book from checkpoints and individual game observations."""

import sqlite3
from math import log10


def build_impact_index(con: sqlite3.Connection) -> None:
    con.create_function("win_bonus", 1, lambda margin: 4 * log10(1 + margin), deterministic=True)
    con.executescript("""
        INSERT INTO season_members(season_id, program_id, rank, rating, record_text, conference)
        SELECT sn.season_id, r.program_id, r.rank, r.rating_num, r.record_text, r.conference
        FROM seasons sn JOIN checkpoints cp ON cp.season_id=sn.season_id AND cp.code=sn.latest_checkpoint
        JOIN rankings r USING(checkpoint_id);

        WITH first_years AS (
          SELECT program_id, MIN(year) AS year, sn.sport_id FROM season_members
          JOIN seasons sn USING(season_id) GROUP BY program_id
        ), origins AS (
          SELECT sport_id, MIN(year) AS year FROM first_years GROUP BY sport_id
        )
        UPDATE season_members AS m SET entrant=1 FROM first_years f
        JOIN origins o ON o.sport_id=f.sport_id JOIN seasons s ON s.sport_id=f.sport_id AND s.year=f.year
        WHERE f.year>o.year AND m.season_id=s.season_id AND m.program_id=f.program_id;

        WITH sides AS (
          SELECT g.*, sn.year, sn.sport_id, sn.is_final, sport.slug AS sport,
            sn.home_advantage AS hfa, h.rating AS hr, a.rating AS ar,
            h.conference AS hc, a.conference AS ac, MAX(IFNULL(h.entrant,0),IFNULL(a.entrant,0)) AS entrant,
            g.home_score-g.away_score AS margin
          FROM games g JOIN seasons sn USING(season_id) JOIN sports sport USING(sport_id)
          LEFT JOIN season_members h ON h.season_id=g.season_id AND h.program_id=g.home_program_id
          LEFT JOIN season_members a ON a.season_id=g.season_id AND a.program_id=g.away_program_id
          WHERE g.home_score IS NOT NULL AND g.away_score IS NOT NULL
        ), outcomes AS (
          SELECT *, CASE WHEN margin>0 THEN ar WHEN margin<0 THEN hr END AS loser,
                    CASE WHEN margin>0 THEN hr WHEN margin<0 THEN ar END AS winner,
                    CASE WHEN margin>0 THEN home_division ELSE away_division END AS win_div
          FROM sides
        )
        INSERT INTO game_impact
        SELECT game_id, sport_id, year, is_final, home_program_id, away_program_id, hc, ac, entrant,
          CASE WHEN winner IS NOT NULL AND loser IS NOT NULL THEN loser+win_bonus(ABS(margin)) END,
          loser-winner + CASE WHEN neutral_site THEN 0 WHEN margin<0 THEN hfa ELSE -hfa END,
          CASE WHEN sport='cfb' AND winner IS NULL AND LOWER(win_div)!='fbs' THEN loser END,
          CASE WHEN (margin>0 AND home_handicap_num>0) OR (margin<0 AND home_handicap_num<0)
               THEN ABS(home_handicap_num) END,
          hr+ar,
          CASE WHEN home_cors_delta IS NOT NULL OR away_cors_delta IS NOT NULL
               THEN MAX(ABS(IFNULL(home_cors_delta,0)),ABS(IFNULL(away_cors_delta,0))) END,
          MAX(0, CASE WHEN margin>0 THEN away_cors_delta WHEN margin<0 THEN home_cors_delta END),
          MAX(0, -CASE WHEN margin>0 THEN home_cors_delta WHEN margin<0 THEN away_cors_delta END)
        FROM outcomes;
        UPDATE game_impact SET moral=NULLIF(moral,0), hollow=NULLIF(hollow,0);

        WITH sides AS (
          SELECT season_id, home_program_id AS program_id, home_score-away_score AS margin, home_cors_delta AS delta FROM games
          UNION ALL
          SELECT season_id, away_program_id, away_score-home_score, away_cors_delta FROM games
        )
        INSERT INTO moral_seasons
        SELECT sn.sport_id, sn.year, m.program_id, sn.is_final, COUNT(*), SUM(margin>0), SUM(margin<0),
          SUM(delta>0), SUM(delta<0), SUM(margin<0 AND delta>0), SUM(margin>0 AND delta<0),
          SUM(delta), SUM(CASE WHEN margin<0 THEN delta ELSE 0 END)
        FROM sides JOIN season_members m USING(season_id, program_id) JOIN seasons sn USING(season_id)
        WHERE margin IS NOT NULL AND delta IS NOT NULL
        GROUP BY sn.season_id, m.program_id;

        WITH results AS (
            SELECT s.sport_id,
              CASE WHEN home_score>away_score THEN home_handicap_num ELSE -home_handicap_num END AS handicap,
              CASE WHEN home_score>away_score THEN home_cors_delta ELSE away_cors_delta END AS win_delta,
              CASE WHEN home_score>away_score THEN away_cors_delta ELSE home_cors_delta END AS loss_delta
            FROM games JOIN seasons s USING(season_id)
            WHERE s.is_final=1 AND home_score!=away_score AND home_handicap_num IS NOT NULL
              AND home_cors_delta IS NOT NULL AND away_cors_delta IS NOT NULL
        )
        INSERT INTO impact_samples SELECT sport_id, MAX(-8, MIN(8, CAST(ROUND(handicap/5.0) AS INTEGER))) AS band,
            COUNT(*), AVG(win_delta), AVG(loss_delta) FROM results GROUP BY sport_id,band;
    """)
    for metric in ("best", "worst", "non_fbs", "upset", "marquee", "swing", "moral", "hollow"):
        for prefix, fields in (("history", "sport_id,closed"), ("season", "sport_id,year")):
            con.execute(
                f"CREATE INDEX impact_{prefix}_{metric} ON game_impact"
                f"({fields},{metric} DESC,game_id) WHERE {metric} IS NOT NULL"
            )
