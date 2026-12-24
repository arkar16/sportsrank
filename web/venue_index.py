"""Build pre-aggregated venue and home-advantage summaries for the serving database."""

from __future__ import annotations

import sqlite3


def build_venue_index(con: sqlite3.Connection) -> None:
    """Populate season_venue_summary and program_venue_seasons after build_impact_index."""
    con.executescript("""
        DELETE FROM season_venue_summary;
        DELETE FROM program_venue_seasons;

        WITH rated_games AS (
            SELECT g.season_id, g.neutral_site,
                   g.home_score - g.away_score AS margin,
                   CASE WHEN g.home_handicap_num IS NOT NULL
                        THEN (g.home_score - g.away_score) + g.home_handicap_num END AS resid
            FROM games g
            JOIN season_members hm ON hm.season_id = g.season_id AND hm.program_id = g.home_program_id
            JOIN season_members am ON am.season_id = g.season_id AND am.program_id = g.away_program_id
            WHERE g.home_score IS NOT NULL AND g.away_score IS NOT NULL AND g.status != 'cancelled'
        ),
        agg AS (
            SELECT season_id,
                   SUM(CASE WHEN neutral_site = 0 THEN 1 ELSE 0 END) AS home_games,
                   SUM(CASE WHEN neutral_site = 0 AND margin > 0 THEN 1 ELSE 0 END) AS home_wins,
                   SUM(CASE WHEN neutral_site = 0 AND margin = 0 THEN 1 ELSE 0 END) AS home_ties,
                   COALESCE(SUM(CASE WHEN neutral_site = 0 THEN margin ELSE 0.0 END), 0.0) AS home_margin_sum,
                   COALESCE(SUM(CASE WHEN neutral_site = 0 AND resid IS NOT NULL THEN resid ELSE 0.0 END), 0.0) AS residual_sum,
                   SUM(CASE WHEN neutral_site = 0 AND resid IS NOT NULL THEN 1 ELSE 0 END) AS residual_n,
                   SUM(CASE WHEN neutral_site = 1 THEN 1 ELSE 0 END) AS neutral_games
            FROM rated_games
            GROUP BY season_id
        )
        INSERT INTO season_venue_summary (
            sport_id, year, is_final, model_hfa, home_games, home_wins, home_ties,
            home_margin_sum, avg_home_margin, residual_sum, residual_n, avg_residual, neutral_games
        )
        SELECT sn.sport_id, sn.year, sn.is_final, sn.home_advantage,
               COALESCE(a.home_games, 0), COALESCE(a.home_wins, 0), COALESCE(a.home_ties, 0),
               COALESCE(a.home_margin_sum, 0.0),
               CASE WHEN COALESCE(a.home_games, 0) > 0 THEN 1.0 * a.home_margin_sum / a.home_games END,
               COALESCE(a.residual_sum, 0.0), COALESCE(a.residual_n, 0),
               CASE WHEN COALESCE(a.residual_n, 0) > 0 THEN 1.0 * a.residual_sum / a.residual_n END,
               COALESCE(a.neutral_games, 0)
        FROM seasons sn
        LEFT JOIN agg a ON a.season_id = sn.season_id
        WHERE sn.is_ranked = 1;

        WITH decided AS (
            SELECT g.game_id, g.season_id, g.home_program_id, g.away_program_id, g.neutral_site,
                   g.home_score - g.away_score AS h_margin,
                   g.home_handicap_num,
                   g.home_cors_delta,
                   g.away_cors_delta,
                   gi.upset
            FROM games g
            LEFT JOIN game_impact gi ON gi.game_id = g.game_id
            WHERE g.home_score IS NOT NULL AND g.away_score IS NOT NULL AND g.status != 'cancelled'
        ),
        sides AS (
            SELECT season_id,
                   home_program_id AS program_id,
                   CASE WHEN neutral_site = 1 THEN 'N' ELSE 'H' END AS site,
                   h_margin AS margin,
                   CASE WHEN neutral_site = 0 AND home_handicap_num IS NOT NULL
                        THEN h_margin + home_handicap_num END AS resid,
                   CASE WHEN neutral_site = 0 THEN home_cors_delta END AS delta,
                   CASE WHEN neutral_site = 0 AND h_margin > 0 AND upset IS NOT NULL THEN 1 ELSE 0 END AS home_upset
            FROM decided
            WHERE home_program_id IS NOT NULL
            UNION ALL
            SELECT season_id,
                   away_program_id AS program_id,
                   CASE WHEN neutral_site = 1 THEN 'N' ELSE 'A' END AS site,
                   -h_margin AS margin,
                   CASE WHEN neutral_site = 0 AND home_handicap_num IS NOT NULL
                        THEN -h_margin - home_handicap_num END AS resid,
                   CASE WHEN neutral_site = 0 THEN away_cors_delta END AS delta,
                   0 AS home_upset
            FROM decided
            WHERE away_program_id IS NOT NULL
        ),
        by_team AS (
            SELECT season_id, program_id,
                   SUM(site = 'H') AS home_g,
                   SUM(site = 'H' AND margin > 0) AS home_w,
                   SUM(site = 'H' AND margin < 0) AS home_l,
                   SUM(site = 'H' AND margin = 0) AS home_t,
                   SUM(site = 'A') AS away_g,
                   SUM(site = 'A' AND margin > 0) AS away_w,
                   SUM(site = 'A' AND margin < 0) AS away_l,
                   SUM(site = 'A' AND margin = 0) AS away_t,
                   SUM(site = 'N') AS neut_g,
                   SUM(site = 'N' AND margin > 0) AS neut_w,
                   SUM(site = 'N' AND margin < 0) AS neut_l,
                   SUM(site = 'N' AND margin = 0) AS neut_t,
                   COALESCE(SUM(CASE WHEN site = 'H' AND resid IS NOT NULL THEN resid ELSE 0.0 END), 0.0) AS home_resid_sum,
                   SUM(site = 'H' AND resid IS NOT NULL) AS home_resid_n,
                   COALESCE(SUM(CASE WHEN site = 'A' AND resid IS NOT NULL THEN resid ELSE 0.0 END), 0.0) AS away_resid_sum,
                   SUM(site = 'A' AND resid IS NOT NULL) AS away_resid_n,
                   SUM(site = 'H' AND resid IS NOT NULL AND resid > 0) AS home_covers,
                   SUM(site = 'H' AND resid IS NOT NULL AND resid != 0) AS home_cover_n,
                   SUM(site = 'A' AND resid IS NOT NULL AND resid > 0) AS away_covers,
                   SUM(site = 'A' AND resid IS NOT NULL AND resid != 0) AS away_cover_n,
                   COALESCE(SUM(CASE WHEN site = 'H' AND delta IS NOT NULL THEN delta ELSE 0.0 END), 0.0) AS home_delta_sum,
                   COALESCE(SUM(CASE WHEN site = 'A' AND delta IS NOT NULL THEN delta ELSE 0.0 END), 0.0) AS away_delta_sum,
                   SUM(home_upset) AS home_upsets
            FROM sides
            GROUP BY season_id, program_id
        )
        INSERT INTO program_venue_seasons (
            sport_id, year, program_id, closed, conference, court_points,
            home_g, home_w, home_l, home_t,
            away_g, away_w, away_l, away_t,
            neut_g, neut_w, neut_l, neut_t,
            home_resid_sum, home_resid_n, away_resid_sum, away_resid_n,
            home_covers, home_cover_n, away_covers, away_cover_n,
            home_delta_sum, away_delta_sum, home_upsets
        )
        SELECT sn.sport_id, sn.year, m.program_id, sn.is_final, m.conference, hc.points,
               COALESCE(t.home_g, 0), COALESCE(t.home_w, 0), COALESCE(t.home_l, 0), COALESCE(t.home_t, 0),
               COALESCE(t.away_g, 0), COALESCE(t.away_w, 0), COALESCE(t.away_l, 0), COALESCE(t.away_t, 0),
               COALESCE(t.neut_g, 0), COALESCE(t.neut_w, 0), COALESCE(t.neut_l, 0), COALESCE(t.neut_t, 0),
               COALESCE(t.home_resid_sum, 0.0), COALESCE(t.home_resid_n, 0),
               COALESCE(t.away_resid_sum, 0.0), COALESCE(t.away_resid_n, 0),
               COALESCE(t.home_covers, 0), COALESCE(t.home_cover_n, 0),
               COALESCE(t.away_covers, 0), COALESCE(t.away_cover_n, 0),
               COALESCE(t.home_delta_sum, 0.0), COALESCE(t.away_delta_sum, 0.0),
               COALESCE(t.home_upsets, 0)
        FROM season_members m
        JOIN seasons sn USING(season_id)
        LEFT JOIN home_courts hc ON hc.season_id = m.season_id AND hc.program_id = m.program_id
        LEFT JOIN by_team t ON t.season_id = m.season_id AND t.program_id = m.program_id;
    """)
