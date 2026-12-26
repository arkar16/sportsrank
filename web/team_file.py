"""The File: one number and one sentence from each CORS feature, for a team season or a whole program.

A panel provider returns a ``FilePanel``, a plain dict with the same keys, or None when it has nothing to say.
Features outside this module join with one line at import time::

    register_season_panel(couch_wins_panel)        # (con, sport_slug, program_id, year)
    register_history_panel(title_audit_history_panel)  # (con, sport_slug, program_id)

Panel text is plain text. This module escapes it. A provider that raises, or returns a panel without a headline,
verdict or safe link, is skipped, so an older release missing a table still serves the page.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, fields
from functools import lru_cache
from html import escape
import json
import logging
from math import exp, log, sqrt
import re
import sqlite3
from urllib.parse import urlencode

from .legacy import PUBLIC_ORIGIN

_LOG = logging.getLogger(__name__)
ACCENTS = frozenset({"", "rise", "fall", "true", "myth", "mixed"})
MODERN = 2000
MIN_MEETINGS = 8
# A series within one win of the CORS expectation is nobody's kryptonite.
SERIES_GAP = 1.0
MIN_STREAK = 3
# Points a game a program's home-road gap against the spread must differ from the sport's own gap to earn a nickname.
# Roughly one program in seven clears it in each direction.
PROFILE_GAP = 1.5
MIN_SEASON_GAMES = {"cfb": 8, "cbb": 20}
# The Estimated NET ranks where the bubble page says more than the full table.
BUBBLE_ZONE = range(31, 71)
CARD_ROWS = 4
# feature-card.js draws a row's value in 296 pixels. Longer text falls back to the headline.
CARD_TEXT_LIMIT = 28
_CARD_FIRST = frozenset({"rooting", "power-resume", "moral-record", "wrong-year", "the-double",
                         "all-time-peak", "miracle-run", "kryptonite", "best-double"})
_NOUNS = {"cfb": "football", "cbb": "basketball"}
_VENUES = {"cfb": "field", "cbb": "court"}
_LINKS = {
    "power-resume": "Résumé standings",
    "moral-record": "Moral Victories",
    "home-road": "Home-Field Atlas",
    "old-money": "Old Money standings",
    "aging": "How its wins aged",
    "wrong-year": "All-time record book",
    "the-double": "Double standings",
    "estimated-net": "Estimated NET",
    "bubble": "Bubble Watch",
    "all-time-peak": "All-time record book",
    "solid-wins": "Career moral record",
    "venue-profile": "Career venue splits",
    "miracle-run": "Season results",
    "wildest-season": "Chaos Index",
    "kryptonite": "Every meeting",
    "best-double": "Program File in the other sport",
}


@dataclass(frozen=True)
class FilePanel:
    """One headline stat, one sentence and a link to the full feature.

    ``accent`` colors the headline. ``card_text`` is a short value for the share image, which otherwise uses the headline.
    """

    key: str
    category: str
    label: str
    headline: str
    verdict: str
    href: str
    accent: str = ""
    card_text: str = ""
    link_label: str = ""


SeasonProvider = Callable[[sqlite3.Connection, str, int, int], "FilePanel | Mapping | None"]
HistoryProvider = Callable[[sqlite3.Connection, str, int], "FilePanel | Mapping | None"]
SEASON_PANEL_PROVIDERS: list[SeasonProvider] = []
HISTORY_PANEL_PROVIDERS: list[HistoryProvider] = []


def register_season_panel(fn: SeasonProvider) -> SeasonProvider:
    """Add a Season File panel after the existing ones. Registering a provider twice has no effect."""
    if fn not in SEASON_PANEL_PROVIDERS:
        SEASON_PANEL_PROVIDERS.append(fn)
    return fn


def register_history_panel(fn: HistoryProvider) -> HistoryProvider:
    """Add a Program History File panel after the existing ones. Registering a provider twice has no effect."""
    if fn not in HISTORY_PANEL_PROVIDERS:
        HISTORY_PANEL_PROVIDERS.append(fn)
    return fn


def _safe_url(url: str) -> bool:
    """A page on this site or a full web address. Browsers read a backslash as a slash, so none may appear."""
    return re.fullmatch(r"(?:https?://|/(?!/))[^\s\\\x00-\x1f\x7f]*", url, re.IGNORECASE) is not None


def as_panel(value: FilePanel | Mapping | None) -> FilePanel | None:
    """Normalize what a provider returned. Unknown dict keys are ignored, and an incomplete panel is an error."""
    if value is None:
        return None
    if not isinstance(value, (FilePanel, Mapping)):
        raise TypeError(f"expected a FilePanel, a dict or None, not {type(value).__name__}")
    values = {}
    for field in fields(FilePanel):
        raw = value.get(field.name) if isinstance(value, Mapping) else getattr(value, field.name)
        values[field.name] = "" if raw is None else " ".join(str(raw).split())
    if missing := [name for name in ("key", "label", "headline", "verdict") if not values[name]]:
        raise ValueError(f"panel is missing {', '.join(missing)}")
    if not _safe_url(values["href"]):
        raise ValueError(f"panel {values['key']} has no safe link")
    if values["accent"] not in ACCENTS:
        values["accent"] = ""
    return FilePanel(**values)


def _collect(providers, *args) -> list[FilePanel]:
    panels = []
    for provider in tuple(providers):
        try:
            panel = as_panel(provider(*args))
        except sqlite3.OperationalError as error:
            # An older release can lack a feature's table or column.
            _LOG.debug("File panel %s is unavailable: %s", getattr(provider, "__name__", provider), error)
        except Exception:
            _LOG.warning("File panel %s was skipped", getattr(provider, "__name__", provider), exc_info=True)
        else:
            if panel is not None:
                panels.append(panel)
    return panels


# Shared lookups and number formats.

def _all(con, sql: str, *args) -> list[sqlite3.Row]:
    cursor = con.cursor()
    cursor.row_factory = sqlite3.Row
    return cursor.execute(sql, args).fetchall()


def _one(con, sql: str, *args) -> sqlite3.Row | None:
    return next(iter(_all(con, sql, *args)), None)


def _program(con, sport: str, program_id: int):
    return _one(con, "SELECT p.slug,p.canonical_name AS school,p.mark_path,p.sport_id FROM programs p "
                     "JOIN sports sp USING(sport_id) WHERE sp.slug=? AND p.program_id=?", sport, program_id)


def _season(con, sport: str, program_id: int, year: int):
    return _one(con, "SELECT p.slug,p.canonical_name AS school,p.mark_path,s.sport_id,s.season_id,s.year,s.label,"
                     "s.is_final,s.latest_checkpoint,sp.current_season FROM programs p JOIN sports sp USING(sport_id) "
                     "JOIN seasons s USING(sport_id) WHERE sp.slug=? AND p.program_id=? AND s.year=?",
                sport, program_id, year)


def _wlt(wins, losses, ties=0) -> str:
    return f"{wins:,}–{losses:,}" + (f"–{ties:,}" if ties else "")


def _record(text: str) -> str:
    return re.sub(r"(?<=\d)\s*-\s*(?=\d)", "–", text or "")


def _signed(value: float) -> str:
    text = f"{value:+.2f}"
    return "0.00" if float(text) == 0 else text.replace("-", "−")


def _count(n: int, noun: str, plural: str = "") -> str:
    return f"{f'{n:,}' if n else 'no'} {noun if n == 1 else plural or noun + 's'}"


def _spelled(n: int) -> str:
    """Small counts as words, so a count never runs into a rank such as #1."""
    return ("no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")[n] if n < 10 else f"{n:,}"


def _tone(value: float) -> str:
    return "rise" if value > 0 else "fall" if value < 0 else ""


def _listed(parts: list[str]) -> str:
    return ", ".join(parts[:-1]) + (" and " if len(parts) > 1 else "") + parts[-1]


_SPREAD_VERBS = {"active": ("matched", "beaten", "trailed"), "closed": ("matched", "beat", "trailed"),
                 "career": ("matches", "beats", "trails")}


def _against_spread(home: float | None, road: float | None, tense: str) -> str:
    """How far results landed from the CORS spread, such as "beat the CORS spread by 2.1 points a game at home"."""
    verbs = _SPREAD_VERBS[tense]  # Indexed by sign, so -1 is the last one.
    text, first = "", None
    for value, site in ((home, "at home"), (road, "on the road")):
        if value is None:
            continue
        size = f"{abs(value):.1f}"
        sign = 0 if float(size) == 0 else 1 if value > 0 else -1
        if first is None:
            text = f"{verbs[sign]} the CORS spread" + (f" by {size} points a game" if sign else "") + f" {site}"
        elif sign == first:
            text += f" and {size + ' ' if sign else ''}{site}"
        else:
            text += f" {'but' if sign * first < 0 else 'and'} {verbs[sign]} it{f' by {size}' if sign else ''} {site}"
        first = sign if first is None else first
    return "has " + text if text and tense == "active" else text


# The Season File.

@register_season_panel
def resume_panel(con, sport, program_id, year):
    from .render_resume import _CUTLINE, resume_link

    team = _season(con, sport, program_id, year)
    r = team and _one(con, "SELECT * FROM team_resume_seasons WHERE sport_id=? AND year=? AND program_id=?",
                      team["sport_id"], year, program_id)
    if not r or not r["games"]:
        return None
    wins = round(r["cutline_expected"], 1)
    return FilePanel(
        "power-resume", "résumé", "Power vs. Résumé", f'#{r["sor_rank"]} résumé, #{r["cors_rank"]} power',
        f'A team at the {_CUTLINE[sport]} would expect to go {wins:.1f}–{r["games"] - wins:.1f} against the same rated '
        f'opponents, and {team["school"]} {"went" if r["closed"] else "is"} {_wlt(r["wins"], r["losses"], r["ties"])}.',
        resume_link(con, sport, team["slug"], program_id, year)[0], _tone(r["cors_rank"] - r["sor_rank"]),
    )


@register_season_panel
def moral_panel(con, sport, program_id, year):
    from .render_moral import moral_link, moral_record

    team = _season(con, sport, program_id, year)
    r = team and _one(con, "SELECT ms.*,m.record_text FROM moral_seasons ms LEFT JOIN season_members m "
                           "ON m.season_id=? AND m.program_id=ms.program_id WHERE ms.sport_id=? AND ms.year=? "
                           "AND ms.program_id=?", team["season_id"], team["sport_id"], year, program_id)
    if not r or not r["games"]:
        return None
    wins, losses, hollow, moral = r["wins"], r["losses"], r["hollow_wins"], r["moral_wins"]
    counts = ([(wins - hollow, "solid win", ""), (hollow, "hollow win", "")] if wins else []) + (
        [(moral, "moral victory", "moral victories")] if losses else [])
    details = [_count(*count) for count in counts]
    record = _record(r["record_text"]) or _wlt(wins, losses, r["games"] - wins - losses)
    return FilePanel(
        "moral-record", "results", "Moral Record", moral_record(r),
        f'{team["school"]} {"went" if r["closed"] else "is"} {record} on the {_VENUES[sport]}'
        f'{", with " + _listed(details) if details else ""}.',
        moral_link(con, sport, team["slug"], program_id, year)[0], _tone(r["up"] - wins),
    )


@register_season_panel
def home_road_panel(con, sport, program_id, year):
    team = _season(con, sport, program_id, year)
    v = team and _one(con, "SELECT * FROM program_venue_seasons WHERE sport_id=? AND year=? AND program_id=?",
                      team["sport_id"], year, program_id)
    if not v or not v["home_g"] + v["away_g"]:
        return None
    splits = [f'{_wlt(v[f"{site}_w"], v[f"{site}_l"], v[f"{site}_t"])} {site}' for site in ("home", "away") if v[f"{site}_g"]]
    past = bool(v["closed"])
    clauses = []
    if v["court_points"] is not None:
        place, total = _one(con, "SELECT 1+SUM(court_points>?),COUNT(*) FROM program_venue_seasons "
                                 "WHERE sport_id=? AND year=? AND court_points IS NOT NULL",
                            v["court_points"], team["sport_id"], year)
        clauses.append(f'Its home court {"was" if past else "is"} rated {_signed(v["court_points"])} points, #{place} of {total}')
    averages = [v[f"{site}_resid_sum"] / v[f"{site}_resid_n"] if v[f"{site}_resid_n"] else None for site in ("home", "away")]
    if spread := _against_spread(*averages, "closed" if past else "active"):
        clauses.append(("it " if clauses else team["school"] + " ") + spread)
    if not clauses:
        return None
    return FilePanel(
        "home-road", "venue", "Home & Road Split", ", ".join(splits), ", and ".join(clauses) + ".",
        f"/{sport}/home-advantage?" + urlencode({"season": year, "team": team["slug"]}),
    )


@register_season_panel
def old_money_panel(con, sport, program_id, year):
    from .render_old_money import PATHS, _points, _split

    team = _season(con, sport, program_id, year) if sport in PATHS else None
    r = team and _one(con, "SELECT r.rating_num,o.inherited FROM checkpoints c JOIN rankings r USING(checkpoint_id) "
                           "JOIN rating_sources o USING(checkpoint_id,program_id) "
                           "WHERE c.season_id=? AND c.code=? AND r.program_id=?",
                      team["season_id"], team["latest_checkpoint"], program_id)
    if not r:
        return None
    inherited, earned = _split(r)
    results = "that season’s results" if team["is_final"] else "this season’s results"
    kept, moved = _points(abs(inherited), sign=False), _points(abs(earned), sign=False)
    if earned == 0:
        verdict = f'Its {_points(r["rating_num"])} CORS rating is still entirely inherited from the preseason.'
    elif inherited >= 0 and earned > 0:
        total = _points(r["rating_num"], sign=False)
        verdict = f"Preseason ratings still supply {kept} of its {total} CORS points, and {results} earned the rest."
    elif inherited >= 0:
        verdict = f"Preseason ratings still give it {kept} CORS points, but {results} took {moved} away."
    elif earned > 0:
        verdict = f"Preseason ratings still cost it {kept} CORS points, but {results} earned it {moved}."
    else:
        verdict = f"Preseason ratings still cost it {kept} CORS points, and {results} cost it another {moved}."
    return FilePanel("old-money", "ratings", "Old Money", f"{_points(earned)} earned", verdict,
                     f"{PATHS[sport]}?season={year}#teams", _tone(earned))


@register_season_panel
def aging_panel(con, sport, program_id, year):
    from .render_aging import aging_link

    team = _season(con, sport, program_id, year)
    wins = team and _all(con, "SELECT ga.aged,ga.pre_rank,ga.close_rank,ga.closed,ga.loser_id,p.canonical_name AS loser "
                              "FROM game_aging ga JOIN programs p ON p.program_id=ga.loser_id WHERE ga.sport_id=? "
                              "AND ga.year=? AND ga.winner_id=? AND ga.aged IS NOT NULL ORDER BY ga.aged,ga.game_id",
                         team["sport_id"], year, program_id)
    if not wins:
        return None
    worst, best = wins[0], wins[-1]
    star, other = (best, worst) if abs(best["aged"]) >= abs(worst["aged"]) else (worst, best)

    def since(win, unit=""):
        size = f'{abs(win["aged"]):.2f}'
        move = "unchanged" if size == "0.00" else f'{"up" if win["aged"] > 0 else "down"} {size}{unit}'
        return f'{win["loser"]} ({move}{" since" if unit else ""})'

    has = "" if star["closed"] else "has "
    lead = since(star, " CORS points")
    if star["loser_id"] == other["loser_id"]:
        only = "Its one counted win" if len(wins) == 1 else "The win that moved most"
        verdict = f'{only}, over {lead}, {has}aged {"well" if star["aged"] > 0 else "badly" if star["aged"] < 0 else "without a change"}.'
    else:
        verdict = (f'Beating {lead} {has}aged {"best" if star is best else "worst"}, '
                   f'and beating {since(other)} {has}aged {"worst" if star is best else "best"}.')
    then, now = star["pre_rank"], star["close_rank"]
    return FilePanel(
        "aging", "results", "Best & Worst-Aged Win",
        f'{star["loser"]}: ' + (f"#{then} to #{now}" if then != now else f"still #{now}"), verdict,
        aging_link(con, sport, team["slug"], program_id, year)[0], _tone(star["aged"]),
    )


@lru_cache(maxsize=8)
def _season_leaders(con, sport_id: int) -> tuple[tuple[int, int, float, float, float], ...]:
    """Year, final flag, best rating, mean and spread of each ranked season. A served release never changes."""
    return tuple(
        (r["year"], r["is_final"], r["best"], r["mean"], sqrt(max(0.0, r["square"] - r["mean"] ** 2)))
        for r in _all(con, "SELECT year,MAX(is_final) AS is_final,MAX(closing_cors) AS best,AVG(closing_cors) AS mean,"
                           "AVG(closing_cors*closing_cors) AS square FROM season_records_summary "
                           "WHERE sport_id=? GROUP BY year ORDER BY year", sport_id)
    )


@register_season_panel
def wrong_year_panel(con, sport, program_id, year):
    """Finished seasons this rating would have led, as it stands and after equalizing each season's spread."""
    team = _season(con, sport, program_id, year)
    r = team and _one(con, "SELECT closing_cors FROM season_records_summary WHERE sport_id=? AND program_id=? AND year=?",
                      team["sport_id"], program_id, year)
    if not r:
        return None
    rating = r["closing_cors"]
    leaders = _season_leaders(con, team["sport_id"])
    mean, spread = next((mean, spread) for y, *_, mean, spread in leaders if y == year)
    others = [season for season in leaders if season[1] and season[0] != year]
    raw = sum(rating > best for _, _, best, _, _ in others)
    adjusted = sum((rating - mean) / spread > (best - m) / s for _, _, best, m, s in others if s) if spread else 0
    if not raw and not adjusted:
        return None
    if raw:
        verdict = (f"Its {rating:.2f} rating would have led {raw} of the {len(others)} other finished seasons, "
                   f'or {adjusted or "none"} after adjusting for how spread out each year’s ratings were.')
    else:
        verdict = (f"Its {rating:.2f} rating would not have led any other finished season as it stands, "
                   f"but it would lead {adjusted} after adjusting for how spread out each year’s ratings were.")
    return FilePanel("wrong-year", "history", "Born in the Wrong Year",
                     f'#1 in {_count(raw or adjusted, "other year")}', verdict, f"/{sport}/records?table=peak", "rise")


@register_season_panel
def double_panel(con, sport, program_id, year):
    from .double_index import academic_year_label

    if sport not in _NOUNS:  # The sport names the columns below.
        return None
    r = _one(con, f"SELECT d.*,(SELECT COUNT(*) FROM double_years o WHERE o.academic_year=d.academic_year) AS schools,"
                  "(SELECT COUNT(*) FROM double_years o WHERE o.academic_year=d.academic_year AND o.score>d.score) AS ahead "
                  f"FROM double_years d WHERE d.{sport}_program_id=? AND d.{sport}_year=?", program_id, year)
    if not r:
        return None
    place = f'#{r["ahead"] + 1}'
    return FilePanel(
        "the-double", "cross-sport", "The Double", f'#{r["cfb_rank"]} football, #{r["cbb_rank"]} basketball',
        f'That {"was" if r["closed"] else "is"} the {place} combined year among {r["schools"]} schools ranked in both sports '
        f'in {academic_year_label(r["academic_year"])}{"" if r["closed"] else " so far"}.',
        f'/double?year={r["academic_year"]}', card_text=f'{place} of {r["schools"]} schools',
    )


@register_season_panel
def net_panel(con, sport, program_id, year):
    from .render_net import net_href

    team = _season(con, sport, program_id, year) if sport == "cbb" else None
    r = team and _one(con, "SELECT * FROM cbb_net_rankings WHERE season_id=? AND program_id=?", team["season_id"], program_id)
    if not r:
        return None
    current = year == team["current_season"] and not team["is_final"]
    wab = r["wab"] if "wab" in r.keys() else None
    quad = (f'{team["school"]} {"is" if current else "went"} {_wlt(r["q1_w"], r["q1_l"])} in Quad 1 games' if r["q1_w"] + r["q1_l"]
            else f'{team["school"]} {"has not played" if current else "did not play"} a Quad 1 game')
    credit = (f', and its Estimated NCAA WAB of {_signed(wab)} {"ranks" if current else "ranked"} #{r["wab_rank"]}'
              if wab is not None and r["wab_rank"] is not None else " by SportsRank’s unofficial estimate")
    bubble = current and wab is not None and r["rank"] in BUBBLE_ZONE
    return FilePanel("bubble" if bubble else "estimated-net", "résumé", "Bubble Watch" if bubble else "Estimated NET",
                     f'#{r["rank"]} Est. NET', quad + credit + ".",
                     "/cbb/bubble?view=net" if bubble else net_href(con, year))


# The Program History File.

@register_history_panel
def peak_panel(con, sport, program_id):
    program = _program(con, sport, program_id)
    seasons = program and _all(con, "SELECT r.year,r.closing_rank,r.closing_cors,s.label FROM season_records_summary r "
                                    "JOIN seasons s USING(sport_id,year) WHERE r.sport_id=? AND r.program_id=? "
                                    "AND r.is_final=1 ORDER BY r.year", program["sport_id"], program_id)
    if not seasons:
        return None
    peak = max(seasons, key=lambda r: (r["closing_cors"], r["year"]))
    finishes = [sum(r["closing_rank"] <= place for r in seasons) for place in (1, 10, 25)]
    parts = [f'{_spelled(n)} {name}{"" if n == 1 else plural}' for n, name, plural in zip(
        finishes, ("#1 finish", "top-10 season", "top-25 season"), ("es", "s", "s")) if n]
    best = min(r["closing_rank"] for r in seasons)
    lead = f'{program["school"]} has {_listed(parts)}' if parts else f'{program["school"]} has never finished above #{best}'
    modern = [r["closing_rank"] for r in seasons if r["year"] >= MODERN]
    since = f", and its average finish since {MODERN} is #{sum(modern) / len(modern):.0f}" if modern else ""
    return FilePanel("all-time-peak", "history", "All-Time Peak", f'{peak["closing_cors"]:.2f} in {peak["label"]}',
                     f"{lead}{since}.", f"/{sport}/records?table=peak")


@lru_cache(maxsize=8)
def _solid_rate(con, sport_id: int) -> float | None:
    r = _one(con, "SELECT SUM(wins) AS wins,SUM(hollow_wins) AS hollow FROM moral_seasons WHERE sport_id=?", sport_id)
    return 1 - r["hollow"] / r["wins"] if r["wins"] else None


@register_history_panel
def solid_wins_panel(con, sport, program_id):
    program = _program(con, sport, program_id)
    r = program and _one(con, "SELECT SUM(wins) AS wins,SUM(losses) AS losses,SUM(hollow_wins) AS hollow,"
                              "SUM(moral_wins) AS moral FROM moral_seasons WHERE sport_id=? AND program_id=?",
                         program["sport_id"], program_id)
    if not r or not r["wins"]:
        return None
    rate, norm = 1 - r["hollow"] / r["wins"], _solid_rate(con, program["sport_id"])
    return FilePanel(
        "solid-wins", "results", "Solid-Win Identity", f"{rate:.0%} solid wins",
        f'{program["school"]} has {_count(r["hollow"], "hollow win")} and {_count(r["moral"], "moral victory", "moral victories")}, '
        f"and the national solid-win rate is {norm:.0%}.",
        f"/{sport}/moral-victories?" + urlencode({"team": program["slug"]}), _tone(round(rate, 2) - round(norm, 2)),
    )


@lru_cache(maxsize=8)
def _venue_gap(con, sport_id: int) -> float:
    """The sport's own home-minus-road result against the spread. It is not zero, so a nickname has to beat it."""
    r = _one(con, "SELECT SUM(home_resid_sum)/SUM(home_resid_n) AS home,SUM(away_resid_sum)/SUM(away_resid_n) AS road "
                  "FROM program_venue_seasons WHERE sport_id=?", sport_id)
    return 0.0 if None in (r["home"], r["road"]) else r["home"] - r["road"]


@register_history_panel
def venue_profile_panel(con, sport, program_id):
    program = _program(con, sport, program_id)
    columns = [f"{site}_{part}" for site in ("home", "away", "neut") for part in ("g", "w", "l", "t")]
    columns += [f"{site}_resid_{part}" for site in ("home", "away") for part in ("sum", "n")]
    v = program and _one(con, f"SELECT {','.join(f'SUM({c}) AS {c}' for c in columns)} FROM program_venue_seasons "
                              "WHERE sport_id=? AND program_id=?", program["sport_id"], program_id)
    if not v or not v["home_g"]:
        return None
    home, road = (v[f"{site}_resid_sum"] / v[f"{site}_resid_n"] if v[f"{site}_resid_n"] else None for site in ("home", "away"))
    gap = home - road - _venue_gap(con, program["sport_id"]) if home is not None and road is not None else 0.0
    label = "Home Fortress" if gap >= PROFILE_GAP else "Road Warrior" if gap <= -PROFILE_GAP else "Home & Road Profile"
    names = {"home": "at home", "away": "on the road", "neut": "at neutral sites"}
    records = {site: f'{_wlt(v[f"{site}_w"], v[f"{site}_l"], v[f"{site}_t"])} {name}' for site, name in names.items() if v[f"{site}_g"]}
    first = "away" if label == "Road Warrior" and "away" in records else "home"
    headline = records.pop(first)
    spread = _against_spread(home, road, "career")
    rest = f'is {_listed(list(records.values()))}' if records else ""
    if not spread and not rest:
        return None
    return FilePanel("venue-profile", "venue", label, headline,
                     f'{program["school"]} {", and it ".join(filter(None, (rest, spread)))}.',
                     f"/{sport}/home-advantage?" + urlencode({"team": program["slug"]}))


_RESULTS = """
    SELECT s.year,s.label,s.is_final,g.game_id,g.week,g.game_date,g.start_utc,g.postseason,
           CASE WHEN g.home_program_id=? THEN g.home_score-g.away_score ELSE g.away_score-g.home_score END AS margin,
           CASE WHEN g.home_program_id=? THEN g.away_program_id ELSE g.home_program_id END AS opponent_id,
           CASE WHEN f.pred_win_prob IS NULL THEN NULL WHEN f.home_favored IS NULL THEN 0.5
                WHEN f.home_favored=(g.home_program_id=?) THEN f.pred_win_prob ELSE 1-f.pred_win_prob END AS chance
    FROM seasons s JOIN games g ON g.season_id=s.season_id AND g.{side}_program_id=? LEFT JOIN eval_game_facts f USING(game_id)
    WHERE s.sport_id=? AND g.home_score IS NOT NULL AND g.away_score IS NOT NULL AND g.status!='cancelled'
"""


def _results(con, sport_id: int, program_id: int) -> list[sqlite3.Row]:
    """Every completed game in order with the program's own pregame CORS win chance, or None without a stored line."""
    # One query per side keeps each lookup on its season and team index.
    games = {g["game_id"]: g for side in ("home", "away")
             for g in _all(con, _RESULTS.format(side=side), *[program_id] * 4, sport_id)}
    return sorted(games.values(), key=lambda g: (g["year"], g["week"], (g["game_date"] or g["start_utc"])[:10],
                                                 g["start_utc"], g["game_id"]))


def _streaks(games):
    """Winning streaks within one season. A game without a stored line extends a streak but not its odds."""
    run = []
    for game in games:
        if run and (game["year"] != run[-1]["year"] or game["margin"] <= 0):
            yield run
            run = []
        if game["margin"] > 0:
            run.append(game)
    if run:
        yield run


def _wildest(games, minimum: int):
    """The finished season whose results strayed the furthest from the pregame odds, scored like the Chaos Index."""
    from .chaos_index import chaos_score, game_surprise

    seasons = {}
    for g in games:
        if g["is_final"] and g["chance"] not in (None, 0.5) and g["margin"]:
            favored = g["chance"] > 0.5
            seasons.setdefault((g["year"], g["label"]), []).append(
                game_surprise(max(g["chance"], 1 - g["chance"]), favored == (g["margin"] > 0)))
    scored = [(chaos_score(*map(sum, zip(*rows))), *season) for season, rows in seasons.items() if len(rows) >= minimum]
    return max((s for s in scored if s[0] is not None), default=None)


def _odds(chance: float) -> str:
    """One in N to three figures."""
    n = 1 / chance
    return f"1 in {float(f'{n:.3g}'):,.0f}" if n >= 10 else f"1 in {n:.1f}"


@register_history_panel
def miracle_run_panel(con, sport, program_id):
    program = _program(con, sport, program_id)
    games = _results(con, program["sport_id"], program_id) if program else []
    if not games:
        return None
    wild = _wildest(games, MIN_SEASON_GAMES[sport])
    best = None
    for run in _streaks(games):
        lines = [g["chance"] for g in run if g["chance"] is not None]
        if len(lines) >= MIN_STREAK:
            effort = -sum(log(max(chance, 1e-12)) for chance in lines)
            if best is None or effort > best[0]:
                best = effort, run, len(lines)
    if best is None:
        if wild is None or wild[0] <= 0:
            return None
        return FilePanel("wildest-season", "results", "Wildest Season", wild[2],
                         f'No finished {program["school"]} season strayed further from the pregame CORS odds.',
                         f"/{sport}/chaos?season={wild[1]}")
    effort, run, lines = best
    last = run[-1]
    title = sport == "cbb" and last is [g for g in games if g["year"] == last["year"]][-1] and _one(
        con, "SELECT 1 FROM ncaa_champions WHERE sport_id=? AND year=? AND winner=?",
        program["sport_id"], last["year"], program["school"])
    ending = ", the last for the NCAA title" if title else ", NCAA tournament included" if (
        sport == "cbb" and last["postseason"]) else ""
    counted = "" if lines == len(run) else f" ({lines} with a CORS line)"
    also = "" if wild is None or wild[0] <= 0 else (
        "; it was also its wildest season against expectations" if wild[1] == last["year"]
        else f"; its wildest season against expectations was {wild[2]}")
    return FilePanel(
        "miracle-run", "results", "Miracle Run", _odds(exp(-effort)),
        f'Those were the pregame CORS odds of its {len(run)} straight wins in {last["label"]}{counted}{ending}{also}.',
        f'/{sport}/teams/{program["slug"]}/{last["year"]}', "rise",
    )


@register_history_panel
def kryptonite_panel(con, sport, program_id):
    """The series furthest from the pregame CORS expectation. The past says nothing here about the next game."""
    program = _program(con, sport, program_id)
    series = {}
    for g in _results(con, program["sport_id"], program_id) if program else ():
        if g["year"] >= MODERN and g["chance"] is not None and g["opponent_id"] not in (None, program_id):
            row = series.setdefault(g["opponent_id"], [0, 0, 0, 0.0])
            row[0 if g["margin"] > 0 else 1 if g["margin"] < 0 else 2] += 1
            row[3] += g["chance"]
    gaps = sorted((w + t / 2 - expected, opponent) for opponent, (w, l, t, expected) in series.items() if w + l + t >= MIN_MEETINGS)
    nemesis = gaps[0][1] if gaps and gaps[0][0] <= -SERIES_GAP else None
    victim = gaps[-1][1] if gaps and gaps[-1][0] >= SERIES_GAP else None
    if nemesis is None and victim is None:
        return None
    names = {r["program_id"]: r for r in _all(con, "SELECT program_id,slug,canonical_name FROM programs WHERE program_id IN (?,?)",
                                              nemesis, victim)}

    def told(opponent):
        wins, losses, ties, expected = series[opponent]
        return names[opponent]["canonical_name"], _wlt(wins, losses, ties), f"{expected:.1f}"

    star = victim if nemesis is None else nemesis
    name, record, expected = told(star)
    lead = f"Trivia, not a forecast: CORS lines since {MODERN} expected {expected} wins over {name}"
    if nemesis is None:
        verdict = f"{lead}, and no opponent has fallen further short of its odds."
    elif victim is None:
        verdict = f"{lead}, and no opponent has beaten the odds by more."
    else:
        other, other_record, other_expected = told(victim)
        verdict = f"{lead}, while its favorite victim is {other} ({other_record}, {other_expected} expected)."
    return FilePanel(
        "kryptonite", "history", "Favorite Victim" if nemesis is None else "Historical Kryptonite", f"{record} vs. {name}", verdict,
        f"/{sport}/compare?" + urlencode({"a": program["slug"], "b": names[star]["slug"]}), "rise" if nemesis is None else "fall",
    )


@register_history_panel
def best_double_panel(con, sport, program_id):
    from .double_index import academic_year_label, sister_program_link

    if sport not in _NOUNS:  # The sport names the column below.
        return None
    r = _one(con, f"SELECT * FROM double_years WHERE {sport}_program_id=? AND closed=1 "
                  "ORDER BY score DESC,academic_year DESC LIMIT 1", program_id)
    sister = r and sister_program_link(con, sport, program_id)
    if not sister:
        return None
    ahead, total = _one(con, "SELECT SUM(score>?),COUNT(*) FROM double_years WHERE closed=1", r["score"])
    label = academic_year_label(r["academic_year"])
    return FilePanel(
        "best-double", "cross-sport", "Best Double", label,
        f'#{r["cfb_rank"]} football and #{r["cbb_rank"]} basketball made it {r["name"]}’s best combined year, '
        f"#{ahead + 1:,} of {total:,} in the archive.",
        sister[0],
    )


# Rendering.

def _link_text(panel: FilePanel) -> str:
    return panel.link_label or _LINKS.get(panel.key) or f"Full {panel.label}"


def _panel_html(panel: FilePanel) -> str:
    tone = f" {panel.accent}" if panel.accent else ""
    return (
        f'<article class="file-panel" data-panel="{escape(panel.key)}">'
        f'<h3 class="file-panel-label">{escape(panel.label)}</h3>'
        f'<p class="file-panel-headline{tone}">{escape(panel.headline)}</p>'
        f'<p class="file-panel-verdict">{escape(panel.verdict)}</p>'
        f'<a class="file-panel-link" href="{escape(panel.href)}">{escape(_link_text(panel))}</a></article>'
    )


def _card_rows(panels: list[FilePanel]) -> list[dict[str, str]]:
    """The signature panels first, in page order, then whatever else fits on the image."""
    chosen = sorted(panels, key=lambda panel: panel.key not in _CARD_FIRST)[:CARD_ROWS]
    rows = []
    for panel in chosen:
        short = panel.card_text if 0 < len(panel.card_text) <= CARD_TEXT_LIMIT else panel.headline
        rows.append({"label": panel.label, "value": short, **({"tone": panel.accent} if panel.accent else {})})
    return rows


def _share_bar(card_id: str, *, filename: str, canonical_url: str, mark_path: str, **text) -> str:
    """The controls feature-card.js binds. Buttons that need the browser's canvas stay hidden until it does."""
    mark = mark_path if _safe_url(mark_path or "") else ""
    # feature-card.js reads url and markPath. The other two carry the names share_card_controls takes.
    spec = {"id": card_id, "filename": filename, "url": canonical_url, "canonical_url": canonical_url, **text,
            "footer": "sportsrank.top", "markPath": mark, "mark_path": mark}
    url = escape(canonical_url)
    return (
        f'<div class="share-card-bar" id="{card_id}" '
        f'data-card-spec="{escape(json.dumps(spec, ensure_ascii=False, separators=(",", ":")))}">'
        '<div class="share-card-actions">'
        f'<a class="share-card-permalink" data-share-link href="{url}" hidden>Link to this File</a>'
        f'<button type="button" class="share-card-btn" data-share-copy data-copy-url="{url}">Copy link</button>'
        '<button type="button" class="share-card-btn" data-share-save hidden>Save File image</button>'
        '<button type="button" class="share-card-btn" data-share-native hidden>Share File</button>'
        '<span class="share-card-status" data-share-status role="status" aria-live="polite"></span></div></div>'
    )


def _file_html(kind: str, subject: str, panels: list[FilePanel], share: str, *, extra_link: str = "") -> str:
    heading = f"{kind}-file-heading"
    return (
        f'<section class="team-file" id="{kind}-file" aria-labelledby="{heading}">'
        f'<div class="team-file-header"><h2 id="{heading}">The File</h2><p>{escape(subject)}</p>{extra_link}</div>'
        f'<div class="team-file-grid">{"".join(map(_panel_html, panels))}</div>{share}</section>'
    )


def _full_url(url: str, path: str) -> str:
    url = url if _safe_url(url or "") else path
    return PUBLIC_ORIGIN + url if url.startswith("/") else url


def _filename(*parts) -> str:
    return "-".join(re.sub(r"[^a-z0-9]+", "-", str(part).casefold()).strip("-") for part in parts if part) + ".png"


def _fact(lookup, *args):
    """A caption fact, or None when a small fixture or an older release lacks its table."""
    try:
        return lookup(*args)
    except sqlite3.OperationalError:
        return None


def render_season_file(
    con: sqlite3.Connection, sport_slug: str, program_id: int, year: int, *,
    canonical_url: str = "", school_name: str = "", season_label: str = "", mark_path: str = "",
) -> str:
    """The Season File for one team season, or an empty string when no panel has data."""
    panels = _collect(SEASON_PANEL_PROVIDERS, con, sport_slug, program_id, year)
    if not panels:
        return ""
    team = _fact(_season, con, sport_slug, program_id, year)
    school = school_name or (team["school"] if team else "")
    label = season_label or (team["label"] if team else str(year))
    noun = _NOUNS.get(sport_slug, "")
    standing = team and _fact(_one, con, "SELECT rank,record_text FROM season_members WHERE season_id=? AND program_id=?",
                              team["season_id"], program_id)
    share = _share_bar(
        "season-file-card", filename=_filename("sportsrank", sport_slug, school, year, "file"),
        canonical_url=_full_url(canonical_url, f'/{sport_slug}/teams/{team["slug"]}/{year}' if team else "/"),
        mark_path=mark_path or (team["mark_path"] if team else "") or "",
        eyebrow="The File", title=f"{label} {noun}".strip(), headline=school or "SportsRank",
        subtitle=" · ".join(filter(None, (f'#{standing["rank"]} in CORS', _record(standing["record_text"])))) if standing else "",
        rows=_card_rows(panels),
    )
    wrapped_link = (
        f'<a href="/{sport_slug}/wrapped/{escape(team["slug"])}/{year}">Season Wrapped</a>'
        if team else ""
    )
    return _file_html("season", f"{label} {school} {noun}".strip(), panels, share, extra_link=wrapped_link)


def render_history_file(
    con: sqlite3.Connection, sport_slug: str, program_id: int, *,
    canonical_url: str = "", school_name: str = "", mark_path: str = "",
) -> str:
    """The Program History File, or an empty string when no panel has data."""
    panels = _collect(HISTORY_PANEL_PROVIDERS, con, sport_slug, program_id)
    if not panels:
        return ""
    program = _fact(_program, con, sport_slug, program_id)
    school = school_name or (program["school"] if program else "")
    noun = _NOUNS.get(sport_slug, "")
    span = program and _fact(_one, con, "SELECT COUNT(*) AS seasons,MIN(s.label) AS first FROM season_records_summary "
                                        "JOIN seasons s USING(sport_id,year) WHERE sport_id=? AND program_id=?",
                             program["sport_id"], program_id)
    share = _share_bar(
        "history-file-card", filename=_filename("sportsrank", sport_slug, school, "program-file"),
        canonical_url=_full_url(canonical_url, f'/{sport_slug}/teams/{program["slug"]}' if program else "/"),
        mark_path=mark_path or (program["mark_path"] if program else "") or "",
        eyebrow="The File", title="Program history", headline=f"{school} {noun}".strip() or "SportsRank",
        subtitle=f'{_count(span["seasons"], "ranked season")} since {span["first"]}' if span and span["seasons"] else "",
        rows=_card_rows(panels),
    )
    return _file_html("history", f"{school} {noun} program history".strip(), panels, share)


def _register_external_panels() -> None:
    """Wire sibling feature panels once all modules are present."""
    from .attribution_index import couch_wins_panel, rating_receipt_panel
    from .fluke_index import fluke_file_panel
    from .rooting_index import rooting_file_panel
    from .title_audit_index import dead_heat_season_panel, title_audit_history_panel

    if rooting_file_panel not in SEASON_PANEL_PROVIDERS:
        SEASON_PANEL_PROVIDERS.insert(0, rooting_file_panel)
    for provider in (fluke_file_panel, rating_receipt_panel, couch_wins_panel, dead_heat_season_panel):
        register_season_panel(provider)
    register_history_panel(title_audit_history_panel)


_register_external_panels()
