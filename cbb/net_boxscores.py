"""Unmetered team box scores keyed by ESPN event and team IDs."""

from collections import defaultdict
import csv
from dataclasses import dataclass
import gzip
import json
from pathlib import Path
from urllib.request import urlopen

from .net import possessions

SUMMARY = "https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/summary?event="


@dataclass(frozen=True)
class TeamBox:
    team_id: str
    points: int
    fga: int
    orb: int
    tov: int
    fta: int
    side: str = ""

    def __post_init__(self):
        if not isinstance(self.team_id, str) or not self.team_id.isdecimal() or type(self.points) is not int or self.points < 0:
            raise ValueError("Invalid team ID or points")
        possessions(self.fga, self.orb, self.tov, self.fta)


def _attempts(text):
    made, attempts = map(int, text.split("-"))
    if not 0 <= made <= attempts:
        raise ValueError("Invalid shooting line")
    return attempts


def parse_espn_summary(payload, source_game_id: str) -> list[TeamBox]:
    if not isinstance(payload, dict):
        payload = json.loads(payload)
    header = payload["header"]
    competition = header["competitions"][0]
    event = str(header.get("id", competition.get("id")))
    if event != source_game_id or str(competition.get("id", event)) != event:
        raise ValueError("ESPN event ID mismatch")
    sides = {str(r["team"]["id"]): r for r in competition["competitors"]}
    boxes = []
    for row in payload["boxscore"]["teams"]:
        team = str(row["team"]["id"])
        if team not in sides:
            raise ValueError("ESPN competitor ID mismatch")
        if not row.get("statistics"):
            raise ValueError("Missing ESPN box score stats")
        stats = {s["name"]: s["displayValue"] for s in row["statistics"]}
        turnovers = stats.get("totalTurnovers", stats.get("turnovers"))
        if turnovers is None:
            raise ValueError("Missing ESPN turnovers")
        boxes.append(TeamBox(team, int(sides[team]["score"]),
                             _attempts(stats["fieldGoalsMade-fieldGoalsAttempted"]),
                             int(stats["offensiveRebounds"]), int(turnovers),
                             _attempts(stats["freeThrowsMade-freeThrowsAttempted"]),
                             sides[team].get("homeAway", "")))
    if len(boxes) != 2 or len(sides) != 2 or {b.team_id for b in boxes} != sides.keys():
        raise ValueError("Expected two distinct ESPN teams")
    return boxes


def fetch_espn_summary(source_game_id: str, transport=None) -> list[TeamBox]:
    if not source_game_id.isdecimal():
        raise ValueError("Expected numeric ESPN event ID")
    url = SUMMARY + source_game_id
    if transport is None:
        with urlopen(url, timeout=5) as response:
            payload = response.read()
        if payload.startswith(b"\x1f\x8b"):
            payload = gzip.decompress(payload)
    else:
        payload = transport(url)
    return parse_espn_summary(payload, source_game_id)


def read_sportsdataverse(path: Path, events: set[str]) -> tuple[dict[str, list[TeamBox]], list[str]]:
    boxes = defaultdict(list)
    errors = []
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            event = row["game_id"]
            if event not in events:
                continue
            try:
                boxes[event].append(TeamBox(row["team_id"], int(row["team_score"]),
                                            int(row["field_goals_attempted"]), int(row["offensive_rebounds"]),
                                            int(row["total_turnovers"]), int(row["free_throws_attempted"]),
                                            row.get("team_home_away", "")))
            except (ValueError, TypeError, KeyError) as exc:
                errors.append(f"{event}: {exc}")
    return dict(boxes), errors
