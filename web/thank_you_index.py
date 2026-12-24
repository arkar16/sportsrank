"""Thank-You Cards: how much an NCAA Tournament upset helped the team waiting in the next round."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
import re
import sqlite3

from .cliche_index import cached
from .render import _win_probability

ROUND_NAMES = {0: "First Four", 1: "First round", 2: "Second round", 3: "Sweet 16", 4: "Elite Eight",
               5: "Final Four", 6: "National championship"}
_LABELS = {
    "OPENING ROUND": 0, "FIRST FOUR": 0,
    "FIRST ROUND": 1, "1ST ROUND": 1, "1ST RD": 1,
    "SECOND ROUND": 2, "2ND ROUND": 2, "3RD ROUND": 3,
    "REGIONAL SEMIFINAL": 3, "SWEET 16": 3, "REGIONAL FINAL": 4, "ELITE 8": 4,
    "NATIONAL SEMIFINAL": 5, "FINAL FOUR": 5,
    "NATIONAL FINAL": 6, "CHAMPIONSHIP": 6, "NATIONAL CHAMPIONSHIP": 6, "NCAA CHAMPIONSHIP": 6,
}


@dataclass(frozen=True)
class Gift:
    """Underdog spoiler knocked out favorite, so beneficiary faced the spoiler instead."""

    year: int
    label: str
    round: int
    beneficiary: int
    favorite: int
    spoiler: int
    before: float  # The beneficiary's chance against the favorite on a neutral court.
    after: float  # Its chance against the spoiler.
    upset_chance: float  # The spoiler's own chance in the upset.
    upset_id: int
    next_id: int
    beneficiary_won: bool | None

    @property
    def gain(self) -> float:
        return self.after - self.before


def _winner(game) -> int | None:
    if game["home_score"] is None or game["away_score"] is None or game["home_score"] == game["away_score"]:
        return None
    return game["home_program_id"] if game["home_score"] > game["away_score"] else game["away_program_id"]


def round_tiers(games) -> dict[int, int]:
    """Map game_id to its round for every game whose place in the bracket can be verified.

    Named rounds are taken at their word. Seasons labelled only by region ("EAST REGION") have no round names, so
    they count only when the archive holds the whole bracket: every team plays until it loses once, both sides of
    each game have won equally often, and one team never loses.
    """
    named = {}
    for g in games:
        label = re.sub(r"\s+AT\s.*", "", " ".join(g["ncaa_round"].upper().split()))
        named[g["game_id"]] = label
    # From 2011 to 2015 the First Four was called the first round, which pushed the next two up by one.
    shifted = "3RD ROUND" in named.values()
    tiers = {}
    for game_id, label in named.items():
        tier = _LABELS.get(label)
        if tier is None:
            continue
        if shifted and re.match(r"(1ST|2ND|3RD) ", label):
            tier -= 1
        tiers[game_id] = tier
    if len(tiers) == len(games):
        return tiers

    wins, beaten = Counter(), set()
    teams = {pid for g in games for pid in (g["home_program_id"], g["away_program_id"])}
    structural = {}
    for g in games:
        home, away, winner = g["home_program_id"], g["away_program_id"], _winner(g)
        if winner is None or home in beaten or away in beaten or wins[home] != wins[away]:
            return {}
        structural[g["game_id"]] = wins[home] + 1
        wins[winner] += 1
        beaten.add(away if winner == home else home)
    return structural if len(teams) == 64 and len(games) == 63 and len(beaten) == 63 else {}


def _instant(value: str):
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def frozen_checkpoint(con: sqlite3.Connection, season_id: int, first_tip: str) -> int | None:
    """The last weekly checkpoint issued before the tournament's first game."""
    tip = _instant(first_tip)
    if tip is None:
        return None
    for checkpoint_id, cutoff in con.execute(
        "SELECT checkpoint_id,cutoff_utc FROM checkpoints WHERE season_id=? AND code GLOB 'W[0-9]*' "
        "ORDER BY sort_order DESC", (season_id,),
    ):
        when = _instant(cutoff)
        if when and (when.tzinfo is None) == (tip.tzinfo is None) and when <= tip:
            return checkpoint_id
    return None


def season_gifts(con: sqlite3.Connection, season_id: int, year: int, label: str) -> list[Gift] | None:
    """Every gift in one tournament, or None when its bracket cannot be verified."""
    games = [
        g for g in con.execute(
            "SELECT game_id,start_utc,home_program_id,away_program_id,home_score,away_score,ncaa_round FROM games "
            "WHERE season_id=? AND ncaa_round!='' AND status!='cancelled' AND home_program_id IS NOT NULL "
            "AND away_program_id IS NOT NULL ORDER BY start_utc,game_id", (season_id,))
        if "THIRD PLACE" not in g["ncaa_round"].upper() and "CONSOLATION" not in g["ncaa_round"].upper()
    ]
    tiers = round_tiers(games) if games else {}
    checkpoint = frozen_checkpoint(con, season_id, games[0]["start_utc"]) if tiers else None
    if checkpoint is None:
        return None
    ratings = dict(con.execute("SELECT program_id,rating_num FROM rankings WHERE checkpoint_id=?", (checkpoint,)))
    order = sorted(set(tiers.values()))
    following = dict(zip(order, order[1:]))
    schedule = defaultdict(list)
    for g in games:
        for pid in (g["home_program_id"], g["away_program_id"]):
            schedule[pid].append(g)

    def chance(team, opponent):
        return _win_probability(ratings[team] - ratings[opponent], sport_slug="cbb")

    gifts = []
    for spoiler, path in schedule.items():
        for upset, after in zip(path, path[1:]):
            if _winner(upset) != spoiler:
                continue
            tier = tiers.get(upset["game_id"])
            # A missing game or a label out of order breaks the path, so the two rounds have to be neighbors.
            if tier is None or tiers.get(after["game_id"]) != following.get(tier):
                continue
            favorite = upset["home_program_id"] if upset["away_program_id"] == spoiler else upset["away_program_id"]
            team = after["home_program_id"] if after["away_program_id"] == spoiler else after["away_program_id"]
            # The favorite must have gone home, and the beneficiary must not have lost already.
            if schedule[favorite][-1] is not upset or team == favorite:
                continue
            if any(_winner(g) not in (None, team) for g in schedule[team] if g["start_utc"] < after["start_utc"]):
                continue
            if any(pid not in ratings for pid in (favorite, spoiler, team)) or ratings[spoiler] >= ratings[favorite]:
                continue
            winner = _winner(after)
            gifts.append(Gift(
                year, label, tiers[after["game_id"]], team, favorite, spoiler, chance(team, favorite),
                chance(team, spoiler), chance(spoiler, favorite), upset["game_id"], after["game_id"],
                None if winner is None else winner == team,
            ))
    return sorted(gifts, key=lambda g: (-g.gain, g.upset_id))


def _all_gifts(con: sqlite3.Connection) -> dict[int, list[Gift]]:
    return {
        year: gifts for season_id, year, label in con.execute(
            "SELECT s.season_id,s.year,s.label FROM seasons s JOIN sports sp USING(sport_id) WHERE sp.slug='cbb' "
            "AND EXISTS(SELECT 1 FROM games g WHERE g.season_id=s.season_id AND g.ncaa_round!='') ORDER BY s.year DESC"
        ).fetchall()
        if (gifts := season_gifts(con, season_id, year, label)) is not None
    }


def gifts_by_season(con: sqlite3.Connection) -> dict[int, list[Gift]]:
    """Verified tournaments, newest first, each with its gifts from biggest to smallest."""
    return cached(con, "thank-you", _all_gifts)


def leaderboard(con: sqlite3.Connection, limit: int = 25) -> list[Gift]:
    gifts = [gift for season in gifts_by_season(con).values() for gift in season]
    return sorted(gifts, key=lambda g: (-g.gain, -g.year, g.upset_id))[:limit]
