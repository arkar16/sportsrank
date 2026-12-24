"""Offline receipt export and stdlib-only reads for Why Above and Couch Wins.

The serving image contains web/ only. One packed double per team/game keeps
arbitrary comparisons exact without materializing every pair or fitting on GET.
"""
from __future__ import annotations

from collections import defaultdict
import json
from math import fsum, isclose
from pathlib import Path
import struct
from typing import NamedTuple
from urllib.parse import urlencode
import zlib

ATTRIBUTION_SCHEMA_DDL = """
CREATE TABLE IF NOT EXISTS attribution_seasons (
    season_id INTEGER PRIMARY KEY REFERENCES seasons,
    games_zlib BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS rating_receipts (
    season_id INTEGER NOT NULL REFERENCES attribution_seasons,
    program_id INTEGER NOT NULL REFERENCES programs,
    rating REAL NOT NULL,
    own_preseason REAL NOT NULL, opp_preseason REAL NOT NULL,
    own_games REAL NOT NULL, non_played_games REAL NOT NULL,
    game_points BLOB NOT NULL,
    PRIMARY KEY (season_id, program_id)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS couch_moves (
    sport_id INTEGER NOT NULL REFERENCES sports,
    year INTEGER NOT NULL, week INTEGER NOT NULL, kind TEXT NOT NULL,
    program_id INTEGER REFERENCES programs, conference TEXT NOT NULL,
    members INTEGER NOT NULL, delta REAL NOT NULL, catalyst TEXT, impact REAL
);
CREATE INDEX IF NOT EXISTS couch_history ON couch_moves(sport_id,kind,program_id IS NULL,delta);
CREATE INDEX IF NOT EXISTS couch_season ON couch_moves(sport_id,year,kind,program_id IS NULL,delta);
CREATE INDEX IF NOT EXISTS couch_program ON couch_moves(program_id,year);
"""


class Game(NamedTuple):
    week: int
    home_team: str
    home_score: int
    away_team: str
    away_score: int


def scoreline(g) -> str:
    if g.home_score >= g.away_score:
        return f"{g.home_team} {g.home_score}–{g.away_score} {g.away_team}"
    return f"{g.away_team} {g.away_score}–{g.home_score} {g.home_team}"


def _encode_game_points(row) -> bytes:
    """Compact byte-shuffled zlib encoding for game contribution vectors (stdlib decode)."""
    n = len(row)
    if not n:
        return b""
    values = [float(x) for x in row]
    if max(abs(x) for x in values) <= 200.0:
        raw = struct.pack(f"<{n}i", *(round(x * 1e7) for x in values))
        planes = b"".join(raw[k::4] for k in range(4))
        return b"Z7" + zlib.compress(planes, 6)
    raw = struct.pack(f"<{n}d", *values)
    planes = b"".join(raw[k::8] for k in range(8))
    return b"Z8" + zlib.compress(planes, 6)


def _decode_game_points(blob: bytes, count: int) -> tuple[float, ...]:
    """Decode Z7/Z8 byte-shuffled zlib game contribution vectors or legacy raw float64."""
    if not count:
        return ()
    if blob.startswith(b"Z7"):
        planes = zlib.decompress(blob[2:])
        if len(planes) != 4 * count:
            raise ValueError("Invalid Z7 rating receipt game_points payload")
        raw = bytearray(4 * count)
        for k in range(4):
            raw[k::4] = planes[k * count:(k + 1) * count]
        return tuple(v * 1e-7 for v in struct.unpack(f"<{count}i", raw))
    if blob.startswith(b"Z8"):
        planes = zlib.decompress(blob[2:])
        if len(planes) != 8 * count:
            raise ValueError("Invalid Z8 rating receipt game_points payload")
        raw = bytearray(8 * count)
        for k in range(8):
            raw[k::8] = planes[k * count:(k + 1) * count]
        return struct.unpack(f"<{count}d", raw)
    if len(blob) == 8 * count:
        return struct.unpack(f"<{count}d", blob)
    raise ValueError("Invalid rating receipt game_points payload")


def gap_breakdown(a, b, games, points_a, points_b, *, tol: float = 1e-9):
    """Signed points are always A minus B, including the arguments for B."""
    if a["team"] == b["team"]:
        raise ValueError("Choose two different teams")
    neither, one, both = [], [], []
    arguments = []
    for game, x, y in zip(games, points_a, points_b, strict=True):
        pair = (game.home_team, game.away_team)
        count = int(a["team"] in pair) + int(b["team"] in pair)
        value = float(x - y)
        (neither, one, both)[count].append(value)
        arguments.append((game, value))
    parts = dict(preseason=fsum((a["own_preseason"], a["opp_preseason"], -b["own_preseason"], -b["opp_preseason"])),
                 one_team_games=fsum(one), head_to_head=fsum(both), neither_played=fsum(neither))
    gap = a["rating"] - b["rating"]
    if not isclose(fsum(parts.values()), gap, rel_tol=0, abs_tol=tol):
        raise ArithmeticError("Game and preseason contributions do not reconcile to the rating gap")
    arguments.sort(key=lambda item: -abs(item[1]))
    return dict(**parts, gap=gap, for_a=[item for item in arguments if item[1] > 0][:5],
                for_b=[item for item in arguments if item[1] < 0][:5])


def has_attribution_tables(con) -> bool:
    return con.execute(
        "SELECT COUNT(*) FROM sqlite_master WHERE type='table' "
        "AND name IN ('attribution_seasons','rating_receipts','couch_moves')"
    ).fetchone()[0] == 3


def _export_football(con, inputs, sport_id):
    from cfb.attribution import attribute_seasons
    from cfb.cors_v1 import rounded

    seasons = {y: (sid, code) for y, sid, code in con.execute(
        "SELECT year,season_id,latest_checkpoint FROM seasons WHERE sport_id=? AND is_ranked", (sport_id,)
    )}
    # A partial football week can already have scores and impacts while the
    # ranking still belongs to the previous, closed week.
    cutoffs = {y: -1 if code == "PRESEASON" else int(code[1:])
               for y, (_, code) in seasons.items() if code == "PRESEASON" or (code.startswith("W") and code[1:].isdigit())}
    skipped = 0
    for result in attribute_seasons(inputs, years=set(seasons), through_weeks=cutoffs):
        sid, code = seasons[result.year]
        rows = list(con.execute(
            "SELECT p.canonical_name,r.program_id,r.rating_num FROM rankings r JOIN checkpoints c USING(checkpoint_id) "
            "JOIN programs p USING(program_id) WHERE c.season_id=? AND c.code=?", (sid, code)))
        if {t: rating for t, _, rating in rows} != {t: rounded(r) for t, r in zip(result.teams, result.ratings)}:
            # Never attach a breakdown to a different vintage of the model.
            skipped += 1
            continue
        ids = {t: pid for t, pid, _ in rows}
        games = [Game(g.week, g.home_team, g.home_score, g.away_team, g.away_score) for g in result.games]
        con.execute("INSERT INTO attribution_seasons VALUES (?,?)",
                    (sid, zlib.compress(json.dumps(games, ensure_ascii=False).encode())))
        for i, team in enumerate(result.teams):
            r = result.receipt(team)
            con.execute("INSERT INTO rating_receipts VALUES (?,?,?,?,?,?,?,?)", (
                sid, ids[team], r["rating"], r["own_preseason"], r["opp_preseason"], r["own_games"],
                r["non_played_games"], _encode_game_points(result.game_points[i]),
            ))
        con.executemany("INSERT INTO couch_moves VALUES (?,?,?,?,?,?,?,?,?,?)", (
            (sport_id, result.year, m.week, m.kind, ids[m.team] if m.team else None, m.conference,
             m.members, m.delta, scoreline(m.catalyst), m.impact)
            for m in result.couch_wins if m.delta
        ))
    return skipped


def cbb_couch_moves(con, year: int | None = None):
    """Compare consecutive closed basketball weeks. W0 is the preseason.

    Basketball fixtures in week n feed checkpoint W(n+1). Also require the
    record to be unchanged to exclude buffered results and late corrections.
    LIVE and FINAL are not additional weeks.
    """
    seasons = con.execute(
        "SELECT s.season_id,s.year FROM seasons s JOIN sports sp USING(sport_id) "
        "WHERE sp.slug='cbb' AND s.is_ranked AND (? IS NULL OR year=?)", (year, year))
    for sid, season in seasons:
        played = defaultdict(set)
        for week, home, away in con.execute(
            "SELECT week,home_program_id,away_program_id FROM games WHERE season_id=? "
            "AND home_score IS NOT NULL AND away_score IS NOT NULL AND status!='cancelled'", (sid,)
        ):
            played[week].update((home, away))
        groups = defaultdict(list)
        for week, pid, conf, delta in con.execute("""
            SELECT c.sort_order,r.program_id,r.conference,ROUND(r.rating_num-old.rating_num, 2)
            FROM checkpoints c JOIN checkpoints prev ON prev.season_id=c.season_id
                AND prev.code='W'||(c.sort_order-1)
            JOIN rankings r ON r.checkpoint_id=c.checkpoint_id
            JOIN rankings old ON old.checkpoint_id=prev.checkpoint_id AND old.program_id=r.program_id
            WHERE c.season_id=? AND c.code='W'||c.sort_order AND c.sort_order>0
                AND old.record_text=r.record_text
        """, (sid,)):
            if pid in played[week - 1]:
                continue
            if delta:
                yield season, week, pid, conf, 1, delta
            if conf and conf != "—" and not conf.lower().startswith("indep"):
                groups[week, conf].append(delta)
        for (week, conf), moves in groups.items():
            if len(moves) >= 2 and abs(fsum(moves)) > 1e-9:
                yield season, week, None, conf, len(moves), fsum(moves) / len(moves)


def export_attribution_tables(con, cfb_archive: Path | None = None, *, inputs=None) -> dict[str, int]:
    """Build after both sports' rankings and games. The caller owns the transaction.

    Supply the archive path or the complete chronological football inputs.
    Without either, only basketball is built. No archive is modified.
    """
    if not has_attribution_tables(con):
        for statement in ATTRIBUTION_SCHEMA_DDL.split(";"):
            if statement.strip():
                con.execute(statement)
    sports = dict(con.execute("SELECT slug,sport_id FROM sports"))
    if cfb_archive is not None:
        from .archive import load_cfb_season_inputs
        inputs = load_cfb_season_inputs(cfb_archive)
    skipped = 0
    if inputs is not None and "cfb" in sports:
        con.execute("DELETE FROM rating_receipts")
        con.execute("DELETE FROM attribution_seasons")
        con.execute("DELETE FROM couch_moves WHERE sport_id=?", (sports["cfb"],))
        skipped = _export_football(con, inputs, sports["cfb"])
    if "cbb" in sports:
        con.execute("DELETE FROM couch_moves WHERE sport_id=?", (sports["cbb"],))
        con.executemany("INSERT INTO couch_moves VALUES (?,?,?,'idle',?,?,?,?,NULL,NULL)", (
            (sports["cbb"], *move) for move in cbb_couch_moves(con)
        ))
    return {"rating_receipts": con.execute("SELECT COUNT(*) FROM rating_receipts").fetchone()[0],
            "couch_moves": con.execute("SELECT COUNT(*) FROM couch_moves").fetchone()[0],
            "attribution_skipped_seasons": skipped}


def _read_receipt(con, sid, pid, games):
    row = con.execute(
        "SELECT p.canonical_name AS team,p.slug,r.* FROM rating_receipts r JOIN programs p USING(program_id) "
        "WHERE r.season_id=? AND r.program_id=?", (sid, pid)).fetchone()
    if row is None:
        return None
    r = dict(row)
    blob = r.pop("game_points")
    quantized = blob.startswith(b"Z7")
    points = _decode_game_points(blob, len(games))
    r["top_indirect"] = sorted(
        ((g, v) for g, v in zip(games, points) if r["team"] not in (g.home_team, g.away_team) and v),
        key=lambda item: -abs(item[1]))[:5]
    return r, points, quantized


def why_above(con, year: int, program_a: int, program_b: int) -> dict | None:
    if not has_attribution_tables(con) or program_a == program_b:
        return None
    row = con.execute(
        "SELECT s.season_id,a.games_zlib FROM attribution_seasons a JOIN seasons s USING(season_id) "
        "JOIN sports sp USING(sport_id) WHERE sp.slug='cfb' AND year=?", (year,)).fetchone()
    if not row:
        return None
    games = [Game(*g) for g in json.loads(zlib.decompress(row[1]))]
    a = _read_receipt(con, row[0], program_a, games)
    b = _read_receipt(con, row[0], program_b, games)
    if not a or not b:
        return None
    tol = 1e-4 if (a[2] or b[2]) else 1e-9
    return dict(a=a[0], b=b[0], **gap_breakdown(a[0], b[0], games, a[1], b[1], tol=tol))


def couch_boards(con, sport_slug, year=None, program_id=None, *, limit=10):
    """Return gains then losses for each (kind, conference) board, up to limit per sign."""
    result = {}
    sport = con.execute("SELECT sport_id FROM sports WHERE slug=?", (sport_slug,)).fetchone()
    if not sport:
        return result
    sport_id = sport[0]
    if not has_attribution_tables(con) or not con.execute(
        "SELECT 1 FROM couch_moves WHERE sport_id=? LIMIT 1", (sport_id,)
    ).fetchone():
        # Older releases have the raw basketball facts. Bound this live fallback
        # to one season so a GET never needs to scan the entire archive.
        if sport_slug == "cbb" and year is not None:
            return _live_basketball(con, year, program_id, limit)
        return result
    for kind in (("idle", "game") if sport_slug == "cfb" else ("idle",)):
        for group in (False, True):
            rows = result[kind, group] = []
            where = ["m.sport_id=?", "m.kind=?", "(m.program_id IS NULL)=?"]
            args = [sport_id, kind, int(group)]
            if year is not None:
                where.append("m.year=?")
                args.append(year)
            if program_id is not None:
                if group:
                    where.append("""EXISTS (SELECT 1 FROM checkpoints c JOIN rankings r USING(checkpoint_id)
                        WHERE c.season_id=s.season_id AND c.code=s.latest_checkpoint AND r.program_id=?
                        AND r.conference=m.conference)""")
                else:
                    where.append("m.program_id=?")
                args.append(program_id)
            for sign, order in ((">", "DESC"), ("<", "ASC")):
                # Drive the LIMIT from the ordered move index. After ANALYZE an
                # ordinary join can start with seasons and sort all of history.
                rows.extend(dict(r) for r in con.execute(
                    "SELECT m.*,s.label,p.canonical_name AS team,p.slug FROM couch_moves m "
                    "CROSS JOIN seasons s USING(sport_id,year) LEFT JOIN programs p USING(program_id) "
                    f"WHERE {' AND '.join(where)} AND m.delta {sign} 0.0 "
                    f"ORDER BY m.delta {order},m.year DESC,m.week,m.conference,m.program_id LIMIT ?", (*args, limit)))
    return result


def _live_basketball(con, year, program_id, limit):
    programs = {pid: (name, slug) for pid, name, slug in con.execute(
        "SELECT program_id,canonical_name,p.slug FROM programs p JOIN sports sp USING(sport_id) WHERE sp.slug='cbb'")}
    label = con.execute("SELECT label FROM seasons JOIN sports USING(sport_id) WHERE slug='cbb' AND year=?", (year,)).fetchone()
    if not label:
        return {}
    conf = None
    if program_id is not None:
        row = con.execute("SELECT r.conference FROM seasons s JOIN checkpoints c USING(season_id) "
                          "JOIN rankings r USING(checkpoint_id) WHERE s.year=? AND c.code=s.latest_checkpoint "
                          "AND r.program_id=?", (year, program_id)).fetchone()
        if not row:
            return {}
        conf = row[0]
    groups = defaultdict(list)
    for _, week, pid, league, count, delta in cbb_couch_moves(con, year):
        if program_id is not None and not (pid == program_id or (pid is None and conf == league)):
            continue
        name, slug = programs.get(pid, (None, None))
        groups[pid is None].append(dict(year=year, week=week, program_id=pid, team=name, slug=slug, conference=league,
                                       members=count, delta=delta, label=label[0], catalyst=None, impact=None, kind="idle"))
    return {("idle", group): [r for sign in (1, -1) for r in
                              sorted((r for r in rows if sign * r["delta"] > 0), key=lambda r: -abs(r["delta"]))[:limit]]
            for group, rows in groups.items()}


def _panel(key, label, value, verdict, href):
    headline = f"{value:+.2f}".replace("-", "−")
    return dict(key=key, category="ratings", label=label, headline=headline, verdict=verdict, href=href,
                accent="rise" if value >= 0 else "fall", card_text=f"{label} · {headline} {verdict}")


def rating_receipt_panel(con, sport_slug, program_id, year):
    if sport_slug != "cfb" or not has_attribution_tables(con):
        return None
    row = con.execute(
        "SELECT p.slug,r.non_played_games,p.canonical_name FROM rating_receipts r JOIN seasons s USING(season_id) "
        "JOIN programs p USING(program_id) WHERE r.program_id=? AND s.year=?", (program_id, year)).fetchone()
    if not row:
        return None
    effect = "lifted" if row[1] > 0 else "lowered"
    verdict = (f"Results elsewhere {effect} {row[2]}’s rating." if row[1]
               else f"Results elsewhere left {row[2]}’s rating unchanged.")
    return _panel("rating-receipt", "Rating’s Receipt", row[1],
                  verdict,
                  "/cfb/why-above?" + urlencode({"season": year, "a": row[0]}) + "#receipts")


def couch_wins_panel(con, sport_slug, program_id, year):
    if has_attribution_tables(con):
        # A Season File only needs this team's highlight, never the full leaderboards.
        row = con.execute(
            "SELECT p.slug,p.canonical_name AS team,m.week,m.kind,m.catalyst,m.delta FROM couch_moves m "
            "JOIN programs p USING(program_id) JOIN sports sp ON sp.sport_id=m.sport_id "
            "WHERE m.program_id=? AND m.year=? AND sp.slug=? "
            "ORDER BY m.kind='game' DESC,ABS(m.delta) DESC,m.week LIMIT 1",
            (program_id, year, sport_slug)).fetchone()
    elif sport_slug == "cbb":
        rows = _live_basketball(con, year, program_id, 1).get(("idle", False), [])
        row = max(rows, key=lambda r: abs(r["delta"]), default=None)
    else:
        return None
    if not row:
        return None
    effect = "boost" if row["delta"] > 0 else "setback"
    sentence = (f'{row["team"]}’s biggest outside {effect} came from {row["catalyst"]} in Week {row["week"]}.'
                if row["kind"] == "game" else f'{row["team"]} had its biggest idle {effect} in Week {row["week"]}.')
    return _panel("couch-wins", "Couch Wins", row["delta"], sentence,
                  f"/{sport_slug}/couch-wins?" + urlencode({"season": year, "team": row["slug"]}))
