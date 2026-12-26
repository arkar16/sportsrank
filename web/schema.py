"""SQLite read-model schema and connection helpers for the SportsRank web app."""

from __future__ import annotations

from pathlib import Path
import sqlite3
from urllib.parse import quote

from .attribution_index import ATTRIBUTION_SCHEMA_DDL
from .title_audit_index import UNCERTAINTY_SCHEMA_DDL

SCHEMA_VERSION = "sportsrank-web-db/v19"

# Inclusive ends of the early and middle regular-season stages in eval_game_facts.
REGULAR_WEEK_ENDS = {"cfb": (4, 9), "cbb": (6, 13)}

SCHEMA_DDL = """
PRAGMA foreign_keys = ON;

CREATE TABLE meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE sports (
    sport_id INTEGER PRIMARY KEY,
    slug TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    classification TEXT NOT NULL,
    current_season INTEGER NOT NULL,
    updated_at TEXT NOT NULL DEFAULT '',
    model_version TEXT NOT NULL DEFAULT ''
);

CREATE TABLE programs (
    program_id INTEGER PRIMARY KEY,
    sport_id INTEGER NOT NULL REFERENCES sports(sport_id),
    slug TEXT NOT NULL,
    canonical_name TEXT NOT NULL,
    mark_path TEXT,
    provider_id INTEGER,
    UNIQUE(sport_id, slug),
    UNIQUE(sport_id, canonical_name)
);

CREATE TABLE program_aliases (
    sport_id INTEGER NOT NULL REFERENCES sports(sport_id),
    alias_slug TEXT NOT NULL,
    program_id INTEGER NOT NULL REFERENCES programs(program_id),
    PRIMARY KEY(sport_id, alias_slug)
) WITHOUT ROWID;

CREATE TABLE og_images (
    path TEXT PRIMARY KEY,
    png_data BLOB NOT NULL
) WITHOUT ROWID;

CREATE TABLE school_marks (
    sport_id INTEGER NOT NULL REFERENCES sports(sport_id),
    school_name TEXT NOT NULL,
    mark_path TEXT NOT NULL,
    PRIMARY KEY(sport_id, school_name)
);

CREATE TABLE seasons (
    season_id INTEGER PRIMARY KEY,
    sport_id INTEGER NOT NULL REFERENCES sports(sport_id),
    year INTEGER NOT NULL,
    label TEXT NOT NULL,
    is_ranked INTEGER NOT NULL DEFAULT 1,
    is_final INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT '',
    latest_checkpoint TEXT NOT NULL DEFAULT '',
    home_advantage REAL NOT NULL DEFAULT 3.0,
    conference_note TEXT NOT NULL DEFAULT '',
    has_excitement INTEGER NOT NULL DEFAULT 0,
    date_only INTEGER NOT NULL DEFAULT 0,
    model_version TEXT NOT NULL DEFAULT '',
    UNIQUE(sport_id, year)
);

CREATE TABLE cbb_net_snapshots (
    season_id INTEGER PRIMARY KEY REFERENCES seasons(season_id),
    as_of_date TEXT NOT NULL,
    baseline_date TEXT NOT NULL DEFAULT '',
    cutoff_utc TEXT NOT NULL DEFAULT '',
    model_version TEXT NOT NULL DEFAULT '',
    games_counted INTEGER NOT NULL DEFAULT 0,
    box_score_games INTEGER NOT NULL DEFAULT 0,
    hca_eff REAL,
    hca_val REAL,
    bubble_pythag REAL
);

CREATE TABLE cbb_net_rankings (
    season_id INTEGER NOT NULL REFERENCES seasons(season_id),
    program_id INTEGER NOT NULL REFERENCES programs(program_id),
    rank INTEGER NOT NULL,
    prev_rank INTEGER,
    combined_score REAL NOT NULL,
    efficiency REAL NOT NULL,
    efficiency_rank INTEGER NOT NULL,
    value REAL NOT NULL,
    value_rank INTEGER NOT NULL,
    wins INTEGER NOT NULL DEFAULT 0,
    losses INTEGER NOT NULL DEFAULT 0,
    q1_w INTEGER NOT NULL DEFAULT 0,
    q1_l INTEGER NOT NULL DEFAULT 0,
    q2_w INTEGER NOT NULL DEFAULT 0,
    q2_l INTEGER NOT NULL DEFAULT 0,
    q3_w INTEGER NOT NULL DEFAULT 0,
    q3_l INTEGER NOT NULL DEFAULT 0,
    q4_w INTEGER NOT NULL DEFAULT 0,
    q4_l INTEGER NOT NULL DEFAULT 0,
    wab REAL,
    wab_rank INTEGER,
    prev_wab REAL,
    prev_wab_rank INTEGER,
    net_off_eff REAL,
    net_def_eff REAL,
    PRIMARY KEY(season_id, program_id)
);

CREATE TABLE checkpoints (
    checkpoint_id INTEGER PRIMARY KEY,
    season_id INTEGER NOT NULL REFERENCES seasons(season_id),
    code TEXT NOT NULL,
    label TEXT NOT NULL,
    sort_order INTEGER NOT NULL,
    cutoff_utc TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT '',
    UNIQUE(season_id, code)
);

CREATE TABLE rankings (
    checkpoint_id INTEGER NOT NULL REFERENCES checkpoints(checkpoint_id),
    program_id INTEGER NOT NULL REFERENCES programs(program_id),
    rank INTEGER NOT NULL,
    rating TEXT NOT NULL,
    rating_num REAL NOT NULL,
    record_text TEXT NOT NULL,
    conference TEXT NOT NULL DEFAULT '',
    mov REAL,
    sos REAL,
    PRIMARY KEY(checkpoint_id, program_id)
);

-- The part of a football rating left from the preseason. Earned points are rating_num - inherited.
CREATE TABLE rating_sources (
    checkpoint_id INTEGER NOT NULL,
    program_id INTEGER NOT NULL,
    inherited REAL NOT NULL,
    own_prior_weight REAL NOT NULL,
    PRIMARY KEY(checkpoint_id, program_id)
) WITHOUT ROWID;

CREATE TABLE games (
    game_id INTEGER PRIMARY KEY AUTOINCREMENT,
    archive_game_id INTEGER,
    season_id INTEGER NOT NULL REFERENCES seasons(season_id),
    week INTEGER NOT NULL,
    home_school TEXT NOT NULL,
    away_school TEXT NOT NULL,
    home_program_id INTEGER REFERENCES programs(program_id),
    away_program_id INTEGER REFERENCES programs(program_id),
    home_score INTEGER,
    away_score INTEGER,
    home_handicap TEXT,
    home_handicap_num REAL,
    neutral_site INTEGER NOT NULL DEFAULT 0,
    start_utc TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT '',
    home_division TEXT NOT NULL DEFAULT '',
    away_division TEXT NOT NULL DEFAULT '',
    conference_game INTEGER,
    postseason INTEGER NOT NULL DEFAULT 0,
    tipoff_label TEXT NOT NULL DEFAULT '',
    date_only INTEGER NOT NULL DEFAULT 0,
    game_date TEXT NOT NULL DEFAULT '',
    home_cors_delta REAL,
    away_cors_delta REAL,
    impact_provisional INTEGER NOT NULL DEFAULT 0,
    bev REAL,
    bev_basis TEXT NOT NULL DEFAULT '',
    aev REAL,
    aev_tier TEXT NOT NULL DEFAULT '',
    aev_estimated INTEGER NOT NULL DEFAULT 0,
    aev_evidence TEXT NOT NULL DEFAULT '',
    excitement_anchor TEXT NOT NULL DEFAULT '',
    excitement_source_game TEXT NOT NULL DEFAULT '',
    bev_html TEXT NOT NULL DEFAULT '',
    aev_html TEXT NOT NULL DEFAULT '',
    pick_path TEXT NOT NULL DEFAULT '',
    ncaa_round TEXT NOT NULL DEFAULT '',
    -- Provider bowl or playoff title for a football postseason game.
    game_name TEXT NOT NULL DEFAULT ''
);

-- Display-only football lines for weeks after the first open week. Issued
-- forecasts stay in games.home_handicap; grading, cards and records never read these.
CREATE TABLE provisional_spreads (
    game_id INTEGER PRIMARY KEY REFERENCES games(game_id),
    home_handicap TEXT NOT NULL
);

CREATE TABLE season_members (
    season_id INTEGER NOT NULL REFERENCES seasons,
    program_id INTEGER NOT NULL REFERENCES programs,
    rank INTEGER NOT NULL, rating REAL NOT NULL, record_text TEXT NOT NULL,
    conference TEXT NOT NULL, entrant INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(season_id, program_id)
) WITHOUT ROWID;

CREATE TABLE conference_sim_baselines (
    season_id INTEGER NOT NULL,
    program_id INTEGER NOT NULL,
    projected_rank INTEGER NOT NULL,
    actual_conf_wins REAL NOT NULL, actual_conf_games INTEGER NOT NULL,
    actual_overall_wins REAL NOT NULL, actual_overall_games INTEGER NOT NULL,
    proj_conf_wins REAL NOT NULL, proj_conf_games INTEGER NOT NULL,
    proj_overall_wins REAL NOT NULL, proj_overall_games INTEGER NOT NULL,
    finish_first_prob REAL NOT NULL, reach_final_prob REAL NOT NULL, win_title_prob REAL NOT NULL,
    first_upper REAL NOT NULL, final_upper REAL NOT NULL, title_upper REAL NOT NULL,
    trials INTEGER NOT NULL,
    PRIMARY KEY(season_id, program_id),
    FOREIGN KEY(season_id, program_id) REFERENCES season_members(season_id, program_id)
) WITHOUT ROWID;

CREATE TABLE conference_sim_schedules (
    season_id INTEGER NOT NULL REFERENCES seasons,
    conference TEXT NOT NULL,
    fixtures_json TEXT NOT NULL,
    unresolved_json TEXT NOT NULL,
    PRIMARY KEY(season_id, conference)
) WITHOUT ROWID;

CREATE TABLE conference_sim_independent_baselines (
    season_id INTEGER NOT NULL,
    program_id INTEGER NOT NULL,
    projected_rank INTEGER NOT NULL,
    actual_conf_wins REAL NOT NULL, actual_conf_games INTEGER NOT NULL,
    actual_overall_wins REAL NOT NULL, actual_overall_games INTEGER NOT NULL,
    proj_conf_wins REAL NOT NULL, proj_conf_games INTEGER NOT NULL,
    proj_overall_wins REAL NOT NULL, proj_overall_games INTEGER NOT NULL,
    finish_first_prob REAL NOT NULL, reach_final_prob REAL NOT NULL, win_title_prob REAL NOT NULL,
    first_upper REAL NOT NULL, final_upper REAL NOT NULL, title_upper REAL NOT NULL,
    trials INTEGER NOT NULL,
    PRIMARY KEY(season_id, program_id),
    FOREIGN KEY(season_id, program_id) REFERENCES season_members(season_id, program_id)
) WITHOUT ROWID;

CREATE TABLE conference_sim_independent_schedules (
    season_id INTEGER NOT NULL REFERENCES seasons,
    conference TEXT NOT NULL,
    unresolved_json TEXT NOT NULL,
    PRIMARY KEY(season_id, conference)
) WITHOUT ROWID;

CREATE TABLE home_courts (
    season_id INTEGER NOT NULL REFERENCES seasons,
    program_id INTEGER NOT NULL REFERENCES programs,
    points REAL NOT NULL,
    PRIMARY KEY(season_id, program_id)
) WITHOUT ROWID;

CREATE TABLE impact_samples (
    sport_id INTEGER NOT NULL, handicap_band INTEGER NOT NULL, samples INTEGER NOT NULL,
    winner_delta REAL NOT NULL, loser_delta REAL NOT NULL,
    PRIMARY KEY(sport_id, handicap_band)
) WITHOUT ROWID;

CREATE TABLE game_impact (
    game_id INTEGER PRIMARY KEY REFERENCES games,
    sport_id INTEGER NOT NULL, year INTEGER NOT NULL, closed INTEGER NOT NULL,
    home_id INTEGER, away_id INTEGER, home_conf TEXT, away_conf TEXT, entrant INTEGER NOT NULL,
    best REAL, worst REAL, non_fbs REAL, upset REAL, marquee REAL, swing REAL,
    moral REAL, hollow REAL
);
CREATE INDEX impact_home ON game_impact(home_id,year);
CREATE INDEX impact_away ON game_impact(away_id,year);
CREATE INDEX impact_home_conf ON game_impact(sport_id,home_conf,year);
CREATE INDEX impact_away_conf ON game_impact(sport_id,away_conf,year);

-- One team season of games with a stored CORS change. up and down count the games that raised and lowered its rating.
CREATE TABLE moral_seasons (
    sport_id INTEGER NOT NULL, year INTEGER NOT NULL, program_id INTEGER NOT NULL REFERENCES programs,
    closed INTEGER NOT NULL, games INTEGER NOT NULL, wins INTEGER NOT NULL, losses INTEGER NOT NULL,
    up INTEGER NOT NULL, down INTEGER NOT NULL,
    moral_wins INTEGER NOT NULL, hollow_wins INTEGER NOT NULL,
    change REAL NOT NULL, loss_change REAL NOT NULL,
    PRIMARY KEY(sport_id, year, program_id)
) WITHOUT ROWID;
CREATE INDEX moral_program ON moral_seasons(program_id, year);

-- One decided game whose loser was ranked before it and at the season's latest ranking.
-- aged = close_rating - pre_rating - own_effect, and is NULL when the loser's own change is not stored.
CREATE TABLE game_aging (
    game_id INTEGER PRIMARY KEY REFERENCES games,
    sport_id INTEGER NOT NULL, year INTEGER NOT NULL, closed INTEGER NOT NULL,
    winner_id INTEGER REFERENCES programs, loser_id INTEGER NOT NULL REFERENCES programs,
    winner_conf TEXT, loser_conf TEXT,
    pre_checkpoint_id INTEGER NOT NULL REFERENCES checkpoints, pre_rank INTEGER NOT NULL, pre_rating REAL NOT NULL,
    close_rank INTEGER NOT NULL, close_rating REAL NOT NULL, own_effect REAL, aged REAL
);

CREATE TABLE season_venue_summary (
    sport_id INTEGER NOT NULL,
    year INTEGER NOT NULL,
    is_final INTEGER NOT NULL,
    model_hfa REAL NOT NULL,
    home_games INTEGER NOT NULL,
    home_wins INTEGER NOT NULL,
    home_ties INTEGER NOT NULL,
    home_margin_sum REAL NOT NULL,
    avg_home_margin REAL,
    residual_sum REAL NOT NULL,
    residual_n INTEGER NOT NULL,
    avg_residual REAL,
    neutral_games INTEGER NOT NULL,
    PRIMARY KEY(sport_id, year),
    FOREIGN KEY(sport_id, year) REFERENCES seasons(sport_id, year)
) WITHOUT ROWID;

CREATE TABLE program_venue_seasons (
    sport_id INTEGER NOT NULL,
    year INTEGER NOT NULL,
    program_id INTEGER NOT NULL REFERENCES programs(program_id),
    closed INTEGER NOT NULL,
    conference TEXT NOT NULL,
    court_points REAL,
    home_g INTEGER NOT NULL,
    home_w INTEGER NOT NULL,
    home_l INTEGER NOT NULL,
    home_t INTEGER NOT NULL,
    away_g INTEGER NOT NULL,
    away_w INTEGER NOT NULL,
    away_l INTEGER NOT NULL,
    away_t INTEGER NOT NULL,
    neut_g INTEGER NOT NULL,
    neut_w INTEGER NOT NULL,
    neut_l INTEGER NOT NULL,
    neut_t INTEGER NOT NULL,
    home_resid_sum REAL NOT NULL,
    home_resid_n INTEGER NOT NULL,
    away_resid_sum REAL NOT NULL,
    away_resid_n INTEGER NOT NULL,
    home_covers INTEGER NOT NULL,
    home_cover_n INTEGER NOT NULL,
    away_covers INTEGER NOT NULL,
    away_cover_n INTEGER NOT NULL,
    home_delta_sum REAL NOT NULL,
    away_delta_sum REAL NOT NULL,
    home_upsets INTEGER NOT NULL,
    PRIMARY KEY(sport_id, year, program_id),
    FOREIGN KEY(sport_id, year) REFERENCES seasons(sport_id, year)
) WITHOUT ROWID;
CREATE INDEX venue_program ON program_venue_seasons(program_id, year);
CREATE INDEX venue_season_conf ON program_venue_seasons(sport_id, year, conference);
CREATE INDEX member_program ON season_members(program_id,season_id);
CREATE INDEX idx_games_pair ON games(home_program_id,away_program_id,season_id);

-- Completed games against rated opponents at the season's latest checkpoint.
-- The second comparison (avg_*) uses average FBS or the average of the four #1 seeds.
CREATE TABLE team_resume_seasons (
    sport_id INTEGER NOT NULL, year INTEGER NOT NULL, program_id INTEGER NOT NULL REFERENCES programs,
    closed INTEGER NOT NULL, conference TEXT NOT NULL, cors_rank INTEGER NOT NULL,
    games INTEGER NOT NULL, wins INTEGER NOT NULL, losses INTEGER NOT NULL, ties INTEGER NOT NULL,
    skipped INTEGER NOT NULL, perfect INTEGER NOT NULL, played_sos REAL NOT NULL,
    sor_prob REAL NOT NULL, sor_rank INTEGER NOT NULL,
    expected_wins REAL NOT NULL, wins_vs_expected REAL NOT NULL,
    cutline_expected REAL NOT NULL, cutline_wab REAL NOT NULL,
    avg_expected REAL NOT NULL, avg_waa REAL NOT NULL,
    PRIMARY KEY(sport_id, year, program_id),
    FOREIGN KEY(sport_id, year) REFERENCES seasons(sport_id, year)
) WITHOUT ROWID;

CREATE TABLE schedule_grades (
    sport_id INTEGER NOT NULL, year INTEGER NOT NULL, program_id INTEGER NOT NULL,
    closed INTEGER NOT NULL, rated_games INTEGER NOT NULL,
    ref_wins REAL NOT NULL, ref_unbeaten REAL NOT NULL, own_wins REAL NOT NULL, own_unbeaten REAL NOT NULL,
    PRIMARY KEY(sport_id, year, program_id),
    FOREIGN KEY(sport_id, year, program_id) REFERENCES team_resume_seasons(sport_id, year, program_id)
) WITHOUT ROWID;

CREATE TABLE season_records_summary (
    sport_id INTEGER NOT NULL, year INTEGER NOT NULL, program_id INTEGER NOT NULL REFERENCES programs,
    is_final INTEGER NOT NULL, closing_rank INTEGER NOT NULL, closing_cors REAL NOT NULL,
    record_text TEXT NOT NULL, conference TEXT NOT NULL,
    played_games INTEGER NOT NULL, rated_opponents INTEGER NOT NULL, played_sos REAL,
    prev_year INTEGER, prev_cors REAL, cors_delta REAL,
    PRIMARY KEY(sport_id, program_id, year),
    FOREIGN KEY(sport_id, year) REFERENCES seasons(sport_id, year)
) WITHOUT ROWID;
CREATE INDEX records_season ON season_records_summary(sport_id, year, conference);

CREATE TABLE program_streaks (
    sport_id INTEGER NOT NULL REFERENCES sports, program_id INTEGER NOT NULL REFERENCES programs,
    kind TEXT NOT NULL CHECK(kind IN ('rank_1', 'top_10', 'top_25')),
    start_year INTEGER NOT NULL, end_year INTEGER NOT NULL, length INTEGER NOT NULL, peak_cors REAL NOT NULL,
    PRIMARY KEY(sport_id, kind, program_id, start_year)
) WITHOUT ROWID;

CREATE TABLE conference_season_records (
    sport_id INTEGER NOT NULL, year INTEGER NOT NULL, conference TEXT NOT NULL, is_final INTEGER NOT NULL,
    mean_cors REAL NOT NULL, top_cors REAL NOT NULL, team_count INTEGER NOT NULL, ooc_win_pct REAL,
    PRIMARY KEY(sport_id, conference, year),
    FOREIGN KEY(sport_id, year) REFERENCES seasons(sport_id, year)
) WITHOUT ROWID;

-- Cross-sport academic-year pairing: CFB fall season Y paired with CBB spring season Y+1.
-- academic_year stores the fall year Y (displayed as "Y–(Y+1)%100", e.g. 2006 -> "2006–07").
CREATE TABLE double_years (
    school_slug TEXT NOT NULL,
    name TEXT NOT NULL,
    academic_year INTEGER NOT NULL,
    cfb_year INTEGER NOT NULL,
    cbb_year INTEGER NOT NULL,
    cfb_program_id INTEGER NOT NULL REFERENCES programs(program_id),
    cbb_program_id INTEGER NOT NULL REFERENCES programs(program_id),
    cfb_slug TEXT NOT NULL,
    cbb_slug TEXT NOT NULL,
    cfb_rank INTEGER NOT NULL,
    cbb_rank INTEGER NOT NULL,
    cfb_rating REAL NOT NULL,
    cbb_rating REAL NOT NULL,
    cfb_z REAL NOT NULL,
    cbb_z REAL NOT NULL,
    score REAL NOT NULL,
    closed INTEGER NOT NULL,
    PRIMARY KEY(school_slug, academic_year)
) WITHOUT ROWID;
CREATE INDEX idx_double_year_score ON double_years(academic_year, score DESC, school_slug);
CREATE INDEX idx_double_closed_score ON double_years(closed, score DESC, academic_year DESC, school_slug);
CREATE INDEX idx_double_cfb_program ON double_years(cfb_program_id, academic_year DESC);
CREATE INDEX idx_double_cbb_program ON double_years(cbb_program_id, academic_year DESC);

CREATE TABLE eval_game_facts (
    game_id INTEGER PRIMARY KEY REFERENCES games, sport_id INTEGER NOT NULL, year INTEGER NOT NULL,
    week INTEGER NOT NULL, season_stage TEXT NOT NULL, neutral_site INTEGER NOT NULL, home_favored INTEGER,
    abs_spread REAL NOT NULL, spread_bucket TEXT NOT NULL, pred_win_prob REAL NOT NULL,
    fav_won INTEGER, covered_cors INTEGER, signed_err REAL NOT NULL, abs_err REAL NOT NULL, sq_err REAL NOT NULL,
    home_conf TEXT, away_conf TEXT, market_provider TEXT, market_home_handicap REAL,
    market_ats TEXT, market_sq_err REAL,
    FOREIGN KEY(sport_id, year) REFERENCES seasons(sport_id, year)
);
CREATE INDEX eval_season ON eval_game_facts(sport_id, year);

-- Both per-game and grouped queries use additive counts and error sums.
-- Each probability band, season, and market comparison keeps its own denominator.
CREATE VIEW eval_observations AS
SELECT sport_id, year, home_conf, away_conf, spread_bucket, abs_spread, season_stage,
       CASE WHEN neutral_site THEN 'neutral' WHEN home_favored THEN 'home'
            WHEN home_favored=0 THEN 'away' ELSE 'pick_em' END AS venue,
       CASE WHEN fav_won IS NULL THEN -1 ELSE MIN(9, CAST(pred_win_prob*20 AS INTEGER)-10) END AS band,
       1 AS games, home_favored IS NULL AS pick_ems, fav_won IS NOT NULL AS decisions,
       COALESCE(fav_won,0) AS correct, CASE WHEN fav_won IS NOT NULL THEN pred_win_prob ELSE 0 END AS expected_wins,
       signed_err, abs_err, sq_err, market_sq_err IS NOT NULL AS paired,
       CASE WHEN market_sq_err IS NOT NULL THEN sq_err ELSE 0 END AS paired_sq_err,
       COALESCE(market_sq_err,0) AS market_sq_err,
       market_ats IS 'Win' AS wins, market_ats IS 'Loss' AS losses, market_ats IS 'Push' AS pushes
FROM eval_game_facts;

CREATE TABLE eval_group_totals (
    sport_id INTEGER NOT NULL, year INTEGER NOT NULL, spread_bucket TEXT NOT NULL, season_stage TEXT NOT NULL,
    venue TEXT NOT NULL, band INTEGER NOT NULL, games INTEGER NOT NULL, pick_ems INTEGER NOT NULL,
    decisions INTEGER NOT NULL, correct INTEGER NOT NULL, expected_wins REAL NOT NULL,
    signed_err REAL NOT NULL, abs_err REAL NOT NULL, sq_err REAL NOT NULL, paired INTEGER NOT NULL,
    paired_sq_err REAL NOT NULL, market_sq_err REAL NOT NULL,
    wins INTEGER NOT NULL, losses INTEGER NOT NULL, pushes INTEGER NOT NULL,
    PRIMARY KEY(sport_id, year, spread_bucket, season_stage, venue, band),
    FOREIGN KEY(sport_id, year) REFERENCES seasons(sport_id, year)
) WITHOUT ROWID;

-- How far a week's results strayed from the pregame CORS win chances. surprise, expected and variance are sums
-- in bits over the graded games, so weeks add up to a season. score is NULL when variance is 0.
CREATE TABLE chaos_weeks (
    sport_id INTEGER NOT NULL, year INTEGER NOT NULL, week INTEGER NOT NULL,
    scope TEXT NOT NULL CHECK(scope IN ('all', 'ranked')),
    games INTEGER NOT NULL, upsets INTEGER NOT NULL,
    surprise REAL NOT NULL, expected REAL NOT NULL, variance REAL NOT NULL, score REAL,
    closed INTEGER NOT NULL,
    PRIMARY KEY(sport_id, year, week, scope),
    FOREIGN KEY(sport_id, year) REFERENCES seasons(sport_id, year)
) WITHOUT ROWID;
CREATE INDEX chaos_score ON chaos_weeks(sport_id, scope, closed, score DESC, year, week, games, upsets, surprise, expected, variance);

CREATE TABLE picks (
    canonical_path TEXT PRIMARY KEY,
    sport_id INTEGER NOT NULL REFERENCES sports(sport_id),
    edition TEXT NOT NULL,
    date_label TEXT NOT NULL,
    source_path TEXT NOT NULL,
    home_school TEXT NOT NULL,
    home_rank TEXT NOT NULL,
    home_record TEXT NOT NULL,
    home_mark TEXT NOT NULL,
    away_school TEXT NOT NULL,
    away_rank TEXT NOT NULL,
    away_record TEXT NOT NULL,
    away_mark TEXT NOT NULL,
    neutral_site INTEGER NOT NULL,
    home_margin TEXT NOT NULL,
    win_chance TEXT NOT NULL,
    play_label TEXT NOT NULL,
    bev TEXT NOT NULL DEFAULT '',
    aev TEXT NOT NULL DEFAULT '',
    share_icon_path TEXT NOT NULL DEFAULT '',
    share_icon_size INTEGER NOT NULL DEFAULT 120
);

CREATE TABLE card_preview_marks (
    path TEXT PRIMARY KEY, top_rows BLOB, icon BLOB
) WITHOUT ROWID;

CREATE TABLE card_preview_scores (
    sport TEXT NOT NULL, score TEXT NOT NULL, bottom_rows BLOB NOT NULL, icon BLOB NOT NULL,
    PRIMARY KEY (sport, score)
) WITHOUT ROWID;

CREATE TABLE performance_seasons (
    sport_id INTEGER NOT NULL REFERENCES sports(sport_id),
    year INTEGER NOT NULL,
    summary_json TEXT NOT NULL,
    report_json_zlib BLOB NOT NULL,
    PRIMARY KEY(sport_id, year)
);

CREATE TABLE performance_blobs (
    sport_id INTEGER NOT NULL REFERENCES sports(sport_id),
    name TEXT NOT NULL,
    content_type TEXT NOT NULL,
    data_zlib BLOB NOT NULL,
    PRIMARY KEY(sport_id, name)
);

CREATE TABLE tournaments (
    sport_id INTEGER NOT NULL REFERENCES sports(sport_id),
    year INTEGER NOT NULL,
    method_html TEXT NOT NULL,
    models_json TEXT NOT NULL,
    games_json_zlib BLOB NOT NULL,
    PRIMARY KEY(sport_id, year)
);

CREATE TABLE ncaa_champions (
    sport_id INTEGER NOT NULL REFERENCES sports(sport_id),
    year INTEGER NOT NULL,
    winner TEXT NOT NULL,
    record TEXT NOT NULL,
    runner_up TEXT NOT NULL,
    score TEXT NOT NULL,
    PRIMARY KEY(sport_id, year)
);

CREATE TABLE editions (
    sport_id INTEGER NOT NULL REFERENCES sports(sport_id),
    slug TEXT NOT NULL,
    season_year INTEGER NOT NULL,
    cutoff_utc TEXT NOT NULL,
    prepared_at TEXT NOT NULL,
    title TEXT NOT NULL,
    rankings_json_zlib BLOB NOT NULL,
    forecasts_json_zlib BLOB NOT NULL,
    PRIMARY KEY(sport_id, slug)
);

CREATE TABLE excitement_leaders (
    sport_id INTEGER NOT NULL REFERENCES sports(sport_id),
    metric TEXT NOT NULL,
    count INTEGER NOT NULL,
    games_json TEXT NOT NULL,
    PRIMARY KEY(sport_id, metric)
);

CREATE TABLE conference_meta (
    sport_id INTEGER NOT NULL REFERENCES sports(sport_id),
    year INTEGER NOT NULL,
    conf_slug TEXT NOT NULL,
    program_id INTEGER NOT NULL REFERENCES programs(program_id),
    conf_record TEXT NOT NULL DEFAULT '',
    best_win_html TEXT NOT NULL DEFAULT '',
    best_win_delta REAL,
    worst_loss_html TEXT NOT NULL DEFAULT '',
    worst_loss_delta REAL,
    proj_conf TEXT NOT NULL DEFAULT '',
    proj_overall TEXT NOT NULL DEFAULT '',
    PRIMARY KEY(sport_id, year, conf_slug, program_id)
);

CREATE TABLE conference_ooc_meta (
    sport_id INTEGER NOT NULL REFERENCES sports(sport_id),
    year INTEGER NOT NULL,
    conf_slug TEXT NOT NULL,
    opponent_conf TEXT NOT NULL,
    record_text TEXT NOT NULL,
    win_pct TEXT NOT NULL,
    avg_margin TEXT NOT NULL,
    matchup_slug TEXT NOT NULL,
    PRIMARY KEY(sport_id, year, conf_slug, opponent_conf)
);

-- Optional legacy fallback table for synthetic test fixtures; empty in production archives.
CREATE TABLE pages (
    canonical_path TEXT PRIMARY KEY,
    sport_slug TEXT NOT NULL DEFAULT '',
    active_nav TEXT NOT NULL DEFAULT '',
    is_final INTEGER NOT NULL DEFAULT 0,
    html_zlib BLOB NOT NULL
);

-- Historical source sheets keyed by their original public URL.
CREATE TABLE blobs (
    path TEXT PRIMARY KEY,
    content_type TEXT NOT NULL,
    is_final INTEGER NOT NULL DEFAULT 0,
    data_zlib BLOB NOT NULL
);

CREATE INDEX idx_programs_sport_name ON programs(sport_id, canonical_name COLLATE NOCASE);
CREATE INDEX idx_seasons_sport_year ON seasons(sport_id, year DESC);
CREATE INDEX idx_checkpoints_season_order ON checkpoints(season_id, sort_order);
CREATE INDEX idx_rankings_cp_rank ON rankings(checkpoint_id, rank);
CREATE INDEX idx_rankings_prog_cp ON rankings(program_id, checkpoint_id);
CREATE INDEX idx_games_season_week ON games(season_id, week, game_id);
CREATE UNIQUE INDEX idx_games_archive_id ON games(season_id, archive_game_id) WHERE archive_game_id IS NOT NULL;
CREATE INDEX idx_games_season_home ON games(season_id, home_program_id, week);
CREATE INDEX idx_games_season_away ON games(season_id, away_program_id, week);
CREATE INDEX idx_games_pick_path ON games(pick_path) WHERE pick_path != '';
CREATE INDEX idx_editions_sport_slug ON editions(sport_id, slug DESC);
""" + "\n" + ATTRIBUTION_SCHEMA_DDL + "\n" + UNCERTAINTY_SCHEMA_DDL + "\n" + """
CREATE TABLE IF NOT EXISTS wire_stories (
    story_id TEXT PRIMARY KEY,
    sport TEXT NOT NULL,
    category TEXT NOT NULL,
    story_date TEXT NOT NULL,
    score REAL NOT NULL,
    kicker TEXT NOT NULL,
    headline TEXT NOT NULL,
    dek TEXT NOT NULL,
    evidence_label TEXT NOT NULL,
    evidence_href TEXT NOT NULL,
    subject_key TEXT NOT NULL,
    facts_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wire_score ON wire_stories(score DESC, story_date DESC, story_id);
CREATE INDEX IF NOT EXISTS idx_wire_sport_score ON wire_stories(sport, score DESC, story_date DESC, story_id);
"""


def init_database(connection: sqlite3.Connection) -> None:
    """Create all tables and indexes in a fresh SQLite database."""
    connection.executescript(SCHEMA_DDL)


def has_cbb_net(con: sqlite3.Connection, season_id: int | None = None) -> bool:
    """Older releases may still be attached while the v13 database rolls out."""
    if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='cbb_net_snapshots'").fetchone():
        return False
    if season_id is None:
        return con.execute("SELECT 1 FROM cbb_net_snapshots LIMIT 1").fetchone() is not None
    return con.execute("SELECT 1 FROM cbb_net_snapshots WHERE season_id=?", (season_id,)).fetchone() is not None


def has_rating_sources(con: sqlite3.Connection, sport_id: int | None = None) -> bool:
    """False for releases before v17 and for archives without a stored rating breakdown."""
    if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='rating_sources'").fetchone():
        return False
    if con.execute("SELECT 1 FROM rating_sources LIMIT 1").fetchone() is None:
        return False
    if sport_id is None:
        return True
    return con.execute(
        "SELECT 1 FROM checkpoints c JOIN seasons s USING(season_id) WHERE s.sport_id=? "
        "AND EXISTS(SELECT 1 FROM rating_sources r WHERE r.checkpoint_id=c.checkpoint_id) LIMIT 1",
        (sport_id,),
    ).fetchone() is not None


def connect_readonly(db_path: Path, *, immutable: bool = False) -> sqlite3.Connection:
    """Open a read-only SQLite connection suitable for web request serving."""
    resolved = db_path.resolve()
    uri = f"file:{quote(str(resolved))}?mode=ro"
    if immutable:
        uri += "&immutable=1"
    connection = sqlite3.connect(uri, uri=True, check_same_thread=False)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only = ON")
    connection.execute("PRAGMA cache_size = -16000")
    return connection
