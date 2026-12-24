"""Build the read model behind How It Aged: what each beaten team did after the game."""

from bisect import bisect_left
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
import sqlite3
from zoneinfo import ZoneInfo

from .ranking_movement import cbb_pregame_checkpoint

_EASTERN = ZoneInfo("America/New_York")
# Basketball fits count a result this long after its start. A date-only game starts at midnight Eastern.
_RESULT_BUFFER, _DATE_ONLY_BUFFER = timedelta(hours=6), timedelta(hours=30)


def _utc(text: str) -> datetime | None:
    try:
        moment = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _start(game) -> datetime | None:
    """When the game began, or the first moment of its day when only the date is known."""
    if start := _utc(game["start_utc"]):
        return start
    try:
        return datetime.combine(date.fromisoformat(game["game_date"][:10]), time.min, _EASTERN)
    except (TypeError, ValueError):
        return None


class _Season:
    """One season's checkpoints and the two questions asked of them."""

    def __init__(self, sport: str, checkpoints: list, latest: str):
        self.basketball = sport == "cbb"
        self.close = next((c for c in checkpoints if c["code"] == latest), None)
        # LIVE and FINAL can already hold the game. Only issued weeks and the preseason can precede it.
        issued = [c for c in checkpoints if c["code"] == "PRESEASON" or c["code"][:1] == "W" and c["code"][1:].isdigit()]
        if self.basketball:
            timed = sorted(((cutoff, c) for c in issued if (cutoff := _utc(c["cutoff_utc"]))), key=lambda item: item[0])
            self.bounds, self.issued = [cutoff for cutoff, _ in timed], [c for _, c in timed]
        else:
            self.issued = sorted(issued, key=lambda c: c["sort_order"])
            self.bounds = [c["sort_order"] for c in self.issued]

    def pregame(self, game, start: datetime | None):
        """The latest checkpoint strictly before the game, which can never include its result (ADR 0020)."""
        if self.basketball and start is None:
            return None
        earlier = self.issued[:bisect_left(self.bounds, start if self.basketball else game["week"])]
        if self.basketball and (game["date_only"] or not game["start_utc"]):
            # Without a tipoff time, the archived week also has to agree.
            code = cbb_pregame_checkpoint("FINAL", [*(c["code"] for c in earlier), "FINAL"], game["week"])
            return next((c for c in earlier if c["code"] == code), None)
        return earlier[-1] if earlier else None

    def close_counts(self, game, start: datetime | None, own_effect: float | None) -> bool:
        """Whether the latest ranking already includes the game. A live season can have newer finals."""
        if self.close is None:
            return False
        if self.close["code"] == "FINAL":
            return True
        if not self.basketball:
            return self.close["sort_order"] >= game["week"]
        cutoff = _utc(self.close["cutoff_utc"])
        if cutoff is None or start is None or start >= cutoff:
            return False
        # A verified final can enter a live fit before the buffer ends, and then its change is stored.
        buffer = _DATE_ONLY_BUFFER if game["date_only"] else _RESULT_BUFFER
        return own_effect is not None or start + buffer < cutoff


def _rows(con: sqlite3.Connection):
    checkpoints = defaultdict(list)
    for c in con.execute("SELECT season_id,checkpoint_id,code,sort_order,cutoff_utc FROM checkpoints"):
        checkpoints[c["season_id"]].append(c)
    members = {(r["season_id"], r["program_id"]): r["conference"]
               for r in con.execute("SELECT season_id,program_id,conference FROM season_members")}
    for season in con.execute(
        "SELECT season_id,sport_id,year,is_final,latest_checkpoint,slug FROM seasons JOIN sports USING(sport_id)"
    ).fetchall():
        sid = season["season_id"]
        calendar = _Season(season["slug"], checkpoints[sid], season["latest_checkpoint"])
        if calendar.close is None:
            continue
        ratings = {(r["checkpoint_id"], r["program_id"]): (r["rank"], r["rating_num"]) for r in con.execute(
            "SELECT checkpoint_id,program_id,rank,rating_num FROM rankings JOIN checkpoints USING(checkpoint_id) "
            "WHERE season_id=?", (sid,))}
        for g in con.execute(
            "SELECT game_id,week,start_utc,game_date,date_only,home_program_id,away_program_id,"
            "home_score-away_score AS margin,home_cors_delta,away_cors_delta FROM games "
            "WHERE season_id=? AND home_score!=away_score AND status!='cancelled'", (sid,)
        ):
            winner, loser = ("home", "away") if g["margin"] > 0 else ("away", "home")
            winner_id, loser_id, own_effect = g[f"{winner}_program_id"], g[f"{loser}_program_id"], g[f"{loser}_cors_delta"]
            start = _start(g) if calendar.basketball else None
            pre = calendar.pregame(g, start)
            if loser_id is None or pre is None or not calendar.close_counts(g, start, own_effect):
                continue
            before = ratings.get((pre["checkpoint_id"], loser_id))
            after = ratings.get((calendar.close["checkpoint_id"], loser_id))
            if before is None or after is None:
                continue
            # Ratings keep two decimals and game changes four, so four decimals is exact. Without the game's own
            # change, the loss cannot be told apart from what followed, and the game stays out of every table.
            aged = None if own_effect is None else round(after[1] - before[1] - own_effect, 4)
            yield (g["game_id"], season["sport_id"], season["year"], season["is_final"], winner_id, loser_id,
                   members.get((sid, winner_id)), members.get((sid, loser_id)),
                   pre["checkpoint_id"], *before, *after, own_effect, aged)


def build_aging_index(con: sqlite3.Connection) -> None:
    """Fill ``game_aging`` once in a fresh export, after ``season_members``."""
    previous_factory, con.row_factory = con.row_factory, sqlite3.Row
    try:
        rows = list(_rows(con))
    finally:
        con.row_factory = previous_factory
    con.executemany(f"INSERT INTO game_aging VALUES ({','.join('?' * 15)})", rows)
    for prefix, fields in (("history", "sport_id,closed"), ("season", "sport_id,year")):
        con.execute(f"CREATE INDEX aging_{prefix}_rose ON game_aging({fields},aged DESC,game_id) WHERE aged>0")
        con.execute(f"CREATE INDEX aging_{prefix}_fell ON game_aging({fields},aged,game_id) WHERE aged<0")
    # Team-season averages read only this index.
    con.execute("CREATE INDEX aging_team_seasons ON game_aging(sport_id,winner_id,year,closed,winner_conf,aged) "
                "WHERE aged IS NOT NULL")
