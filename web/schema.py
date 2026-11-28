"""SQLite read-model schema and connection helpers for the SportsRank web app."""

from __future__ import annotations

from pathlib import Path
import sqlite3
from urllib.parse import quote

SCHEMA_VERSION = "sportsrank-web-db/v5"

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

CREATE TABLE games (
    game_id INTEGER PRIMARY KEY AUTOINCREMENT,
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
    ncaa_round TEXT NOT NULL DEFAULT ''
);

CREATE TABLE season_members (
    season_id INTEGER NOT NULL REFERENCES seasons,
    program_id INTEGER NOT NULL REFERENCES programs,
    rank INTEGER NOT NULL, rating REAL NOT NULL, record_text TEXT NOT NULL,
    conference TEXT NOT NULL, entrant INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(season_id, program_id)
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
    best REAL, worst REAL, non_fbs REAL, upset REAL, marquee REAL, swing REAL
);
CREATE INDEX impact_home ON game_impact(home_id,year);
CREATE INDEX impact_away ON game_impact(away_id,year);
CREATE INDEX impact_home_conf ON game_impact(sport_id,home_conf,year);
CREATE INDEX impact_away_conf ON game_impact(sport_id,away_conf,year);
CREATE INDEX member_program ON season_members(program_id,season_id);
CREATE INDEX idx_games_pair ON games(home_program_id,away_program_id,season_id);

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

-- Public machine-readable JSON/CSV/text downloads keyed by exact URL path.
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
CREATE INDEX idx_games_season_home ON games(season_id, home_program_id, week);
CREATE INDEX idx_games_season_away ON games(season_id, away_program_id, week);
CREATE INDEX idx_editions_sport_slug ON editions(sport_id, slug DESC);
"""


def init_database(connection: sqlite3.Connection) -> None:
    """Create all tables and indexes in a fresh SQLite database."""
    connection.executescript(SCHEMA_DDL)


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
