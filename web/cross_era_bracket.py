"""Cross-era brackets: presets, lineup edits, picks and exact odds for historical team-seasons.

The whole bracket lives in the query string, so one address always rebuilds one bracket:

``preset``, ``program``  the lineup that Reset restores
``teams``                every slot in seed order, as ``lsu-2019,georgia-2022,…``
``r1g1`` … ``r4g1``      the picked winner of a game, as ``lsu-2019``

The page's form also sends edits on top of that lineup: ``s3`` (school), ``y3`` (season) and
``n3`` (seed) for a slot, plus ``size``, ``seed=cors`` and ``clear=picks``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from itertools import chain
import re
import sqlite3
from typing import Iterable, Mapping
from urllib.parse import urlencode

from .archive_forms import lookup_program, programs
from .render import plural
from .render_brackets import Bracket, calculate
from .render_matchup import price_matchup
from .simulator_index import _bracket

SIZES = (4, 8, 16)
PRESETS = {  # key: bracket size
    "modern-champions": 8,
    "all-time-giants": 8,
    "program-best": 8,
    "dream-4": 4,
    "mega-16": 16,
}
DEFAULT_PRESET = "modern-champions"
# The first season of the BCS, and of the 64-team NCAA tournament.
MODERN = {"cfb": 1998, "cbb": 1985}
_SHOWCASE = {"cfb": "Georgia", "cbb": "Duke"}
_ROUNDS = ("Round of 16", "Quarterfinals", "Semifinals", "Final")
_GAMES = ("Round of 16 game", "Quarterfinal", "Semifinal", "Final")
_POOL = 64
_KEY = re.compile(r"(.+)-(\d{4})", re.ASCII)
_SELECT = (
    "SELECT m.program_id,p.slug,p.canonical_name,s.year,m.rank,m.rating,m.record_text,s.is_final "
    "FROM season_members m JOIN seasons s USING(season_id) JOIN programs p USING(program_id) "
    "WHERE s.sport_id=? AND s.is_ranked=1 "
)


@dataclass(frozen=True)
class TeamSeason:
    program_id: int
    slug: str
    school: str
    year: int
    rank: int
    rating: float
    record: str
    final: int

    @property
    def key(self) -> str:
        return f"{self.slug}-{self.year}"

    @property
    def name(self) -> str:
        return f"{self.year} {self.school}"


def _teams(con, sport_id, where="", params=()) -> list[TeamSeason]:
    return [TeamSeason(*row) for row in con.execute(_SELECT + where, (sport_id, *params))]


def _one_per_school(teams: Iterable[TeamSeason]) -> list[TeamSeason]:
    first = {}
    for team in teams:
        first.setdefault(team.program_id, team)
    return list(first.values())


def program_seasons(con, sport_id: int, program_id: int) -> list[TeamSeason]:
    """Every ranked season of one school, newest first."""
    return _teams(con, sport_id, "AND m.program_id=? ORDER BY s.year DESC", (program_id,))


def _best_first(teams: Iterable[TeamSeason]) -> list[TeamSeason]:
    return sorted(teams, key=lambda t: (-t.rating, -t.year, t.slug))


@lru_cache(maxsize=32)
def _candidates(con, slug, sport_id, preset, program_id, _revision) -> tuple[TeamSeason, ...]:
    """A preset's team-seasons, the first choice for a small bracket first. Completed seasons only."""
    if preset == "program-best":
        return tuple(_best_first(t for t in program_seasons(con, sport_id, program_id) if t.final)[:max(SIZES)])
    if preset == "mega-16":
        return tuple(_teams(con, sport_id, "AND s.is_final=1 ORDER BY m.rating DESC,s.year DESC,p.slug LIMIT ?", (_POOL,)))
    if preset == "all-time-giants":
        return tuple(_one_per_school(_teams(
            con, sport_id, "AND s.is_final=1 ORDER BY m.rating DESC,s.year DESC,p.slug"))[:_POOL])
    if preset == "dream-4":
        return tuple(_one_per_school(_teams(
            con, sport_id, "AND s.is_final=1 AND m.rank=1 ORDER BY s.year DESC,m.rating DESC,p.slug"))[:max(SIZES)])
    modern = _teams(con, sport_id, "AND s.is_final=1 AND s.year>=? ORDER BY m.rating DESC,s.year DESC,p.slug", (MODERN[slug],))
    if slug == "cbb":
        winners = {tuple(row) for row in con.execute(
            "SELECT year,winner FROM ncaa_champions WHERE sport_id=?", (sport_id,))}
        champions = [t for t in modern if (t.year, t.school) in winners]
        if champions:
            return tuple(champions[:max(SIZES)])
    return tuple([t for t in modern if t.rank == 1][:max(SIZES)])


@dataclass
class CrossEraBracket:
    """One visitor's bracket: the lineup in seed order, the picks that fit and exact odds."""

    slug: str
    preset: str
    program: sqlite3.Row | None
    teams: list[TeamSeason]
    default: list[TeamSeason]  # the preset's own lineup at this size
    picks: dict[str, str] = field(default_factory=dict)  # game key -> team key
    notes: list[str] = field(default_factory=list)

    def __post_init__(self):
        size = len(self.teams)
        depth = SIZES.index(size) + 2
        self.rounds, games = _ROUNDS[-depth:], _GAMES[-depth:]
        # Team-seasons stand in for programs, so the tournament pages' exact odds apply unchanged.
        rows = [{"slug": t.key, "canonical_name": t.name, "rating_num": t.rating} for t in self.teams]
        self.field = Bracket(self.slug, rows, "", self.rounds)
        slots = _bracket(list(range(size)))
        for stage, _ in enumerate(self.rounds):
            slots = [self.field.match(stage, a, b) for a, b in zip(slots[::2], slots[1::2])]
        self.labels = {m.key: games[m.stage] + ("" if m.stage == depth - 1 else " " + m.key.partition("g")[2])
                       for m in self.field.matches}
        self.index = {t.key: i for i, t in enumerate(self.teams)}
        self.set_picks(self.picks)

    def set_picks(self, picks: Mapping[str, str]) -> int:
        """Keep each pick whose team is still playing in that game. Return how many were dropped."""
        self.picks, offered = {}, 0
        for node, match in enumerate(self.field.matches, len(self.teams)):
            choice = picks.get(match.key)
            offered += bool(choice)
            if choice in {self.teams[i].key for i in self.sides(node) if i is not None}:
                self.picks[match.key] = choice
        self.odds = calculate(self.field, {"pick_" + game: key for game, key in self.picks.items()}).odds
        return offered - len(self.picks)

    def winner(self, node: int) -> int | None:
        """The team that leaves a node: an entrant, or the picked winner of a game."""
        if node < len(self.teams):
            return node
        return self.index.get(self.picks.get(self.field.matches[node - len(self.teams)].key))

    def sides(self, node: int) -> tuple[int | None, int | None]:
        match = self.field.matches[node - len(self.teams)]
        return self.winner(match.left), self.winner(match.right)

    @property
    def champion(self) -> TeamSeason | None:
        i = self.winner(len(self.field.entrants) - 1)
        return None if i is None else self.teams[i]

    def price(self, a: int, b: int) -> tuple[float, float]:
        """Neutral-site margin and win probability of a over b, exactly as the matchup calculator prices them."""
        a, b = self.teams[a], self.teams[b]
        return price_matchup(self.slug, a.rating, b.rating, a.rank, b.rank, 0.0)[:2]

    def picks_chance(self) -> float:
        """The exact probability that every pick so far comes true."""
        chance, count = 1.0, len(self.teams)
        for node, match in enumerate(self.field.matches, count):
            winner = self.winner(node)
            if winner is None:
                continue
            opponents = match.right if winner in self.field.entrants[match.left] else match.left
            # Odds given the picks already carry the chance of each possible opponent.
            chance *= sum((self.odds[b][match.stage - 1] if match.stage else 1.0) * self.field.probability[winner][b]
                          for b in self.field.entrants[opponents])
        return chance

    @property
    def custom(self) -> bool:
        return self.teams != self.default

    def query(self) -> str:
        """The shareable query string. Any lineup a visitor touched is pinned team by team."""
        params = _preset_params(self.preset, self.program, len(self.teams))
        if self.custom or self.picks:
            params.pop("size", None)
            params["teams"] = ",".join(t.key for t in self.teams)
            params |= self.picks
        return urlencode(params, safe=",")

    def reset_query(self) -> str:
        return urlencode(_preset_params(self.preset, self.program, len(self.teams)))


def _preset_params(preset, program, size) -> dict[str, object]:
    params = {}
    if preset != DEFAULT_PRESET:
        params["preset"] = preset
    if preset == "program-best":
        params["program"] = program["slug"]
    if size != PRESETS[preset]:
        params["size"] = size
    return params


def _quote(value: str) -> str:
    return f"“{value.strip()[:40]}”"


def _number(value: str | None) -> int | None:
    value = (value or "").strip()
    return int(value) if value.isascii() and value.isdigit() and len(value) <= 4 else None


def load_team(con, sport_id: int, program_id: int, year: int | None) -> TeamSeason | None:
    if year is None:
        return None
    return next(iter(_teams(con, sport_id, "AND m.program_id=? AND s.year=?", (program_id, year))), None)


class _Builder:
    """Turn a query into a full, valid lineup, and say in plain words whatever had to change."""

    def __init__(self, con, sport, query):
        self.con, self.slug, self.sport_id, self.query = con, sport["slug"], sport["sport_id"], query
        self.notes = []

    def preset(self):
        name = self.query.get("preset") or DEFAULT_PRESET
        if name not in PRESETS:
            self.notes.append(f"There is no {_quote(name)} bracket, so this is the starting one.")
            name = DEFAULT_PRESET
        self.name, self.program = name, None
        if name == "program-best":
            asked = self.query.get("program", "")
            self.program = lookup_program(self.con, self.sport_id, asked)
            fallback = lookup_program(self.con, self.sport_id, _SHOWCASE[self.slug])
            if self.program is None:
                giants = self.candidates("all-time-giants")
                self.program = fallback or next(
                    (p for p in programs(self.con, self.sport_id) if giants and p["program_id"] == giants[0].program_id), None)
                if asked and self.program:
                    self.notes.append(f"{_quote(asked)} isn’t a school in this archive. Showing {self.program['canonical_name']}.")
            if self.program is None:
                self.name = DEFAULT_PRESET

    def candidates(self, name):
        return _candidates(self.con, self.slug, self.sport_id, name,
                           self.program["program_id"] if name == "program-best" else None, self.con.total_changes)

    def pool(self):
        return chain(*(self.candidates(name) for name in (self.name, "all-time-giants", "mega-16")))

    def fill(self, slots) -> list[TeamSeason]:
        """Give every open slot the next team-season from the preset, then from the all-time list."""
        used = {t.key for t in slots if t}
        spare = (t for t in self.pool() if t.key not in used and not used.add(t.key))
        return [t for t in (slot or next(spare, None) for slot in slots) if t]

    def lineup(self, size) -> list[TeamSeason]:
        own = list(self.candidates(self.name)[:size])
        return _best_first(own) + self.fill([*own, *[None] * (size - len(own))])[len(own):]

    def pinned(self) -> list[TeamSeason] | None:
        """The lineup named in ``teams``, with a replacement in each slot it leaves open."""
        entries = self.query.get("teams", "").split(",")[:max(SIZES)]
        if not any(entry.strip() for entry in entries):
            return None
        slots, seen = [], set()
        for number, entry in enumerate(entries, 1):
            parts, team = _KEY.fullmatch(entry.strip()), None
            if parts and (program := lookup_program(self.con, self.sport_id, parts[1])):
                team = load_team(self.con, self.sport_id, program["program_id"], int(parts[2]))
            if team is None:
                self.notes.append(f"{_quote(entry)} isn’t a ranked team-season, so slot {number} has a replacement.")
            elif team.key in seen:
                self.notes.append(f"{team.name} was listed twice, so slot {number} has a replacement.")
                team = None
            else:
                seen.add(team.key)
            slots.append(team)
        size = next(n for n in SIZES if n >= len(slots))
        if len(slots) < size:
            self.notes.append(f"The list had {plural(len(slots), 'team')}, so {size - len(slots)} more joined to fill the bracket.")
        return self.fill([*slots, *[None] * (size - len(slots))])

    def edit(self, base: list[TeamSeason]) -> list[TeamSeason]:
        """Apply the school and season chosen for each slot. A team already in the field trades places."""
        teams = list(base)
        for i, old in enumerate(base):
            typed, season = self.query.get(f"s{i + 1}", "").strip(), self.query.get(f"y{i + 1}")
            program = lookup_program(self.con, self.sport_id, typed) if typed else None
            if typed and program is None:
                self.notes.append(f"{_quote(typed)} isn’t a school in this archive. Slot {i + 1} still has {teams[i].name}.")
                continue
            program_id = program["program_id"] if program else old.program_id
            school = program["canonical_name"] if program else old.school
            year = old.year if season is None else _number(season)
            new_school = program_id != old.program_id
            if not new_school and year == old.year:
                continue
            team = load_team(self.con, self.sport_id, program_id, year)
            at = teams.index(team) if team in teams else None
            if at == i:
                continue
            if team is None or (at is not None and new_school and year == old.year):
                # The visitor has only chosen the school so far. Offer its best season that is free.
                free = _best_first(t for t in program_seasons(self.con, self.sport_id, program_id) if t not in teams)
                if not free:
                    self.notes.append(f"{school} has no other ranked season. Slot {i + 1} still has {teams[i].name}.")
                    continue
                teams[i] = free[0]
                reason = (f"{school} wasn’t ranked in {season if year is None else year}" if team is None
                          else f"{team.name} is already in the bracket")
                self.notes.append(f"{reason[:80]}, so slot {i + 1} has {free[0].name}, its best season available.")
            elif at is not None:
                teams[i], teams[at] = teams[at], teams[i]
                self.notes.append(f"{team.name} was already in the bracket, so slots {min(i, at) + 1} and {max(i, at) + 1} traded places.")
            else:
                teams[i] = team
        return teams

    def reseed(self, teams: list[TeamSeason]) -> list[TeamSeason]:
        teams, moved = list(teams), set()
        for i in range(len(teams)):
            to = (_number(self.query.get(f"n{i + 1}")) or i + 1) - 1
            if to != i and 0 <= to < len(teams) and not moved & {i, to}:
                teams[i], teams[to] = teams[to], teams[i]
                moved |= {i, to}
        return _best_first(teams) if self.query.get("seed") == "cors" else teams

    def resize(self, teams: list[TeamSeason], size: int) -> list[TeamSeason]:
        if teams == self.lineup(len(teams)):
            return self.lineup(size)
        return self.fill([*teams[:size], *[None] * (size - len(teams))])

    def build(self) -> CrossEraBracket | None:
        self.preset()
        asked = self.query.get("size")
        size = _number(asked)
        if asked and size not in SIZES:
            self.notes.append("Brackets hold 4, 8 or 16 teams.")
            size = None
        teams = self.pinned()
        resized = teams is not None and size is not None and size != len(teams)
        if teams is None:
            teams = self.lineup(size or PRESETS[self.name])
        teams = self.reseed(self.edit(teams))
        if resized:
            teams = self.resize(teams, size)
        if len(teams) not in SIZES:  # an archive with too few ranked team-seasons
            smaller = max((n for n in SIZES if n <= len(teams)), default=None)
            if smaller is None:
                return None
            teams = teams[:smaller]
        bracket = CrossEraBracket(self.slug, self.name, self.program, teams, self.lineup(len(teams)))
        # A new size pairs different teams, so picks made on the old bracket start over.
        if not resized and self.query.get("clear") != "picks" and (dropped := bracket.set_picks(self.query)):
            self.notes.append(f"Cleared {plural(dropped, 'pick')} that no longer fit{'s' if dropped == 1 else ''}.")
        bracket.notes = self.notes
        return bracket


def build_bracket(con: sqlite3.Connection, sport, query: Mapping[str, str]) -> CrossEraBracket | None:
    """The bracket a query describes, or None when the archive cannot fill four slots."""
    return _Builder(con, sport, query).build()
