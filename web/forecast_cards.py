"""Share cards for scheduled forecasts and completed games from the sport archives."""
from datetime import date, datetime, time, timedelta
from decimal import Decimal
import re
from zoneinfo import ZoneInfo

from .card_image import ICON_SIZE
from .render import _format_win_chance, _provisional_lines, _tier_note, archive_card_path
from .render_conferences import _Record, _UNAFFILIATED, _is_conference_game


def forecast_game(con, sport, year, archive_id, *, early=False):
    if early and sport != "cfb":
        return None
    # Guide-only football seasons have a separate ID namespace. Use the source
    # game's stable ID, never the row number allocated by a particular export.
    identifier = ("NOT sn.is_ranked AND g.archive_game_id IS NULL AND g.excitement_source_game=?"
                  if early else "g.archive_game_id=?")
    rows = con.execute(f"""
        SELECT g.*,s.slug AS sport_slug,sn.year,h.mark_path AS home_mark,a.mark_path AS away_mark
        FROM sports s JOIN seasons sn USING(sport_id) JOIN games g USING(season_id)
        LEFT JOIN school_marks h ON h.sport_id=s.sport_id AND h.school_name=g.home_school
        LEFT JOIN school_marks a ON a.sport_id=s.sport_id AND a.school_name=g.away_school
        WHERE s.slug=? AND sn.year=? AND {identifier} LIMIT 2
    """, (sport, year, str(archive_id) if early else archive_id)).fetchall()
    if len(rows) != 1:
        return None
    game = rows[0]
    if game["status"] == "final" and game["home_score"] is not None and game["away_score"] is not None:
        return game
    if game["home_handicap"] is not None:
        return game
    if sport == "cfb" and game["home_score"] is None and game["away_score"] is None:
        line = _provisional_lines(con, game["season_id"]).get(game["game_id"])
        if line is not None:
            # Keep the preview separate from the archived handicap even on the card.
            return {**game, "provisional_handicap": line}
    return None


def _pregame_standings(con, game):
    season, week = game["season_id"], game["week"]
    if game["sport_slug"] == "cfb":
        checkpoint = con.execute("""
            SELECT checkpoint_id,sort_order,cutoff_utc FROM checkpoints WHERE season_id=? AND sort_order<?
            AND (code='PRESEASON' OR code GLOB 'W[0-9]*') ORDER BY sort_order DESC LIMIT 1
        """, (season, week)).fetchone()
    else:
        # An issued basketball week prices its own slate. A later live ranking
        # can supply a future week's preview only until that week is issued.
        checkpoint = con.execute("""
            SELECT checkpoint_id,sort_order,cutoff_utc FROM checkpoints WHERE season_id=?
            AND (code GLOB 'W[0-9]*' AND sort_order<=? OR code='LIVE' AND NOT EXISTS (
                SELECT 1 FROM checkpoints WHERE season_id=? AND code=?))
            AND julianday(cutoff_utc)<julianday(?)
            ORDER BY julianday(cutoff_utc) DESC LIMIT 1
        """, (season, week, season, f"W{week}", game["start_utc"])).fetchone()
    if checkpoint is None:
        return {}, {}
    teams = (game["home_program_id"], game["away_program_id"])
    standings = {r["program_id"]: r for r in con.execute("""
        SELECT program_id,rank,record_text,conference FROM rankings
        WHERE checkpoint_id=? AND program_id IN (?,?)
    """, (checkpoint["checkpoint_id"], *teams))}
    overall = {team: _Record() for team in standings}
    league = {team: _Record() for team in standings}
    basketball = game["sport_slug"] == "cbb"
    cutoff = datetime.fromisoformat(checkpoint["cutoff_utc"]) if basketball else None
    for prior in con.execute("""
        SELECT g.*,h.conference AS hc,a.conference AS ac FROM games g
        LEFT JOIN rankings h ON h.program_id=g.home_program_id AND h.checkpoint_id=:cp
        LEFT JOIN rankings a ON a.program_id=g.away_program_id AND a.checkpoint_id=:cp
        WHERE g.season_id=:season AND g.game_id!=:game AND g.status='final' AND g.week<=:week
        AND (g.home_program_id IN (:home,:away) OR g.away_program_id IN (:home,:away))
    """, dict(cp=checkpoint["checkpoint_id"], season=season, game=game["game_id"],
              week=week if basketball else checkpoint["sort_order"], home=teams[0], away=teams[1])):
        if cutoff is not None:
            if not prior["start_utc"]:
                continue
            start = datetime.fromisoformat(prior["start_utc"])
            if prior["date_only"]:
                next_day = date.fromisoformat(prior["game_date"]) + timedelta(days=1)
                start = datetime.combine(next_day, time.min, ZoneInfo("America/New_York"))
            if start + timedelta(hours=6) >= cutoff:
                continue
        margin = prior["home_score"] - prior["away_score"]
        conference_game = _is_conference_game(prior, prior["hc"] or "", prior["ac"] or "")
        for team, points in ((prior["home_program_id"], margin), (prior["away_program_id"], -margin)):
            if team in standings:
                overall[team].add_game(points)
                if conference_game:
                    league[team].add_game(points)
    # A live fit may already include a verified final inside the normal buffer.
    # Only attach a league split when the results reconcile to its actual record.
    return standings, {team: league[team] for team, row in standings.items()
                       if row["conference"] not in _UNAFFILIATED
                       and str(overall[team]) == row["record_text"].replace("-", "–")}


def card_fields(con, game, path):
    sport, year, week = game["sport_slug"], game["year"], game["week"]
    standings, league_records = _pregame_standings(con, game)
    provisional = "provisional_handicap" in game.keys()
    raw = game["provisional_handicap"] if provisional else game["home_handicap"]
    handicap = Decimal(raw) if raw is not None else None
    bev = f'{game["bev"]:.1f}' if game["bev"] is not None else ""
    aev = f'{game["aev"]:.1f}' if game["aev"] is not None else ""
    label = f"{year} · Week {week}"
    if sport == "cbb" and game["game_date"]:
        day = date.fromisoformat(game["game_date"][:10])
        label = f"{day:%b} {day.day}, {day.year}"
        clock = game["tipoff_label"].partition(" · ")[2]
        if clock and not game["date_only"]:
            label += f" · {clock}"

    fields = {
        **dict(game), "date_label": label,
        "source_path": f"/cfb/{year}/w{week}/spreads" if sport == "cfb" else "/cbb/current#forecasts",
        "home_margin": -handicap if handicap is not None else None,
        "win_chance": _format_win_chance(handicap, sport_slug=sport),
        "bev": " · ".join(filter(None, (bev, game["bev_basis"]))) if bev else "",
        "aev": " · ".join(filter(None, (aev, game["aev_evidence"]))) if aev else "",
        "share_icon_path": path + "/preview.png" if bev or game["home_mark"] else "",
        "share_icon_size": ICON_SIZE,
    }
    if sport == "cfb" and game["archive_game_id"] is None and game["excitement_anchor"]:
        fields["source_path"] = f'/cfb/{year}/excitement#{game["excitement_anchor"]}'
    for side in ("home", "away"):
        team = game[f"{side}_program_id"]
        row = standings.get(team)
        fields[f"{side}_rank"] = f'#{row["rank"]}' if row else ""
        record = row["record_text"] if row else "—"
        if team in league_records:
            record += f" ({league_records[team]})"
        fields[f"{side}_record"] = record.replace("–", "-")
    home = standings.get(game["home_program_id"])
    away = standings.get(game["away_program_id"])
    play = ""
    if game["postseason"]:
        play = "Postseason"
    elif home and away and all(r["conference"] not in ("", "—") for r in (home, away)):
        if _is_conference_game(game, home["conference"], away["conference"]):
            play = f'Conference ({home["conference"]})'
        else:
            play = f'OOC ({away["conference"]} vs {home["conference"]})'
    elif game["conference_game"] == 0:
        play = "OOC"
    fields["play_label"] = " · ".join(filter(None, (play, "Cancelled" if game["status"] == "cancelled" else "")))
    if provisional:
        fields["date_label"] += " · Provisional"
        tier = _tier_note([game], {game["game_id"]})
        fields["projection_note"] = ("Updates with each football ranking." + tier if tier else
                                     f"Updates with the football rankings until Week {week} opens.")
    return fields


_ARCHIVED_GAMES = """
    SELECT g.*, sn.year AS season_year
    FROM games g JOIN seasons sn USING(season_id) JOIN sports s USING(sport_id)
    WHERE sn.sport_id = ? AND s.slug = ? AND g.pick_path != '' AND g.pick_path = ?
    LIMIT 2
"""


def _matches_edition(pick, game) -> bool:
    """A wrong week or game day can point at another meeting of the same teams."""
    sport, edition = pick["sport_slug"], pick["edition"]
    if pick["canonical_path"].rpartition("/")[0] != f"/{sport}/picks/{edition}":
        return False
    if sport == "cfb":
        return edition == f'{game["season_year"]}/week-{game["week"]}'
    if sport != "cbb" or game["game_date"][:10] != edition:
        return False
    try:
        day = date.fromisoformat(edition)
    except ValueError:
        return False
    return day.year + int(day.month >= 7) == game["season_year"]


def stored_pick(con, path):
    return con.execute(
        "SELECT pk.*, s.slug AS sport_slug FROM picks pk "
        "JOIN sports s ON s.sport_id = pk.sport_id WHERE pk.canonical_path = ?", (path,)
    ).fetchone()


def recap_path(con, sport, year, game):
    """Prefer the original card only if it still resolves to this exact final."""
    if game["pick_path"]:
        result = archived_card_result(con, stored_pick(con, game["pick_path"]))
        if result and result["game_id"] == game["game_id"]:
            return game["pick_path"]
    if path := archive_card_path(game, sport, year):
        return path
    source = game["excitement_source_game"]
    if sport == "cfb" and re.fullmatch(r"[1-9][0-9]{0,17}", source):
        early = forecast_game(con, sport, year, int(source), early=True)
        if early and early["game_id"] == game["game_id"]:
            return f"/cfb/picks/{year}/game-early-{source}"
    return ""


def archived_card_result(con, pick):
    """Attach a result only to a unique, independently consistent stored pick.

    Count every matching path before filtering by status or teams. Even a second
    unfinished fixture makes the link ambiguous. A replay's spread is irrelevant.
    """
    if not pick or not pick["canonical_path"] or not pick["home_school"] or not pick["away_school"]:
        return None
    if any(part.strip().lower() == "cancelled" for part in pick["play_label"].split("·")):
        return None
    rows = con.execute(_ARCHIVED_GAMES, (pick["sport_id"], pick["sport_slug"], pick["canonical_path"])).fetchall()
    if len(rows) != 1:
        return None
    game = rows[0]
    if game["status"] != "final" or game["home_score"] is None or game["away_score"] is None:
        return None
    if any(game[key] != pick[key] for key in ("home_school", "away_school", "neutral_site")):
        return None
    return game if _matches_edition(pick, game) else None
