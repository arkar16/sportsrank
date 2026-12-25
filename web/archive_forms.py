"""Small, server-rendered GET form controls shared by archive tools."""

from functools import lru_cache
from html import escape
import re

from .render import _conference_slug


def era_bounds(value):
    decade = re.fullmatch(r"(\d{3}0)s", value)
    if decade:
        return int(decade[1]), int(decade[1]) + 9
    pair = re.fullmatch(r"(\d{4})[-–](\d{4})", value)
    return (int(pair[1]), int(pair[2])) if pair else None


def select(name, label, choices, value):
    options = []
    for key, caption in choices:
        selected = " selected" if str(key) == str(value) else ""
        options.append(f'<option value="{escape(str(key))}"{selected}>{escape(str(caption))}</option>')
    return f'<label>{escape(label)} <select name="{name}">{"".join(options)}</select></label>'


def field(name, label, value="", *, listing=""):
    attr = f' list="{listing}"' if listing else ""
    return f'<label>{escape(label)} <input name="{name}" value="{escape(value)}"{attr}></label>'


def form(path, controls, submit):
    return (
        f'<form class="archive-nav" method="get" action="{escape(path)}">'
        + " ".join(controls)
        + f' <button type="submit">{escape(submit)}</button></form>'
    )


@lru_cache(maxsize=8)
def programs(con, sport_id):
    return tuple(
        con.execute(
            "SELECT program_id,slug,canonical_name FROM programs WHERE sport_id=? "
            "ORDER BY canonical_name COLLATE NOCASE",
            (sport_id,),
        )
    )


def lookup_program(con, sport_id, value):
    key = value.strip().casefold()
    if not key:
        return None
    directory = programs(con, sport_id)
    for p in directory:
        if key in (p["slug"], p["canonical_name"].casefold()):
            return p
    by_id = {int(p["program_id"]): p for p in directory}
    if con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='program_aliases'"
    ).fetchone():
        row = con.execute(
            "SELECT program_id FROM program_aliases WHERE sport_id=? AND alias_slug=? LIMIT 1",
            (sport_id, key),
        ).fetchone()
        if row is not None and int(row[0]) in by_id:
            return by_id[int(row[0])]
    if key.isascii() and key.isdigit():
        num = int(key)
        if num <= (1 << 63) - 1:
            columns = {r[1] for r in con.execute("PRAGMA table_info(programs)")}
            if "provider_id" in columns:
                matches = con.execute(
                    "SELECT program_id FROM programs WHERE sport_id=? AND provider_id=?",
                    (sport_id, num),
                ).fetchall()
                if len(matches) == 1 and int(matches[0][0]) in by_id:
                    return by_id[int(matches[0][0])]
    aliases = [p for p in directory if _conference_slug(p["canonical_name"]) == key]
    return aliases[0] if len(aliases) == 1 else None


@lru_cache(maxsize=8)
def program_list(con, sport_id):
    options = "".join(
        f'<option value="{escape(p["slug"])}">{escape(p["canonical_name"])}</option>'
        for p in programs(con, sport_id)
    )
    return f'<datalist id="programs">{options}</datalist>'


@lru_cache(maxsize=8)
def conferences(con, sport_id):
    return {
        _conference_slug(r[0]): r[0]
        for r in con.execute(
            "SELECT DISTINCT conference FROM season_members JOIN seasons USING(season_id) "
            "WHERE sport_id=? AND conference NOT IN ('','—') ORDER BY conference",
            (sport_id,),
        )
    }


def game_link(sport, year, game):
    from .render import _excitement_url, _season_url

    anchor = game["excitement_anchor"]
    return _excitement_url(sport, year) + "#" + anchor if anchor else _season_url(sport, year)


def season_choices(con, sport_id, *, ranked_only=True):
    return [
        (r[0], r[1])
        for r in con.execute(
            "SELECT year,label FROM seasons WHERE sport_id=? AND (is_ranked=1 OR ?=0) ORDER BY year DESC",
            (sport_id, ranked_only),
        )
    ]
