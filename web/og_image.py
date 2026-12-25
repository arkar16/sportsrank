"""Dynamic 1200x630 OpenGraph PNG card generator styled like SportsRank's newspaper almanac."""

from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from io import BytesIO
import os
from pathlib import Path
import re
import sqlite3
import threading
from typing import Any

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:  # pragma: no cover - stdlib-only serving container
    Image = ImageDraw = ImageFont = None  # type: ignore[assignment]

OG_WIDTH = 1200
OG_HEIGHT = 630
OG_CACHE_MAXSIZE = 256

_REPO_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_ASSETS_DIR = _REPO_ROOT / "website"
_BUNDLED_SERIF_FONT = _DEFAULT_ASSETS_DIR / "cfb" / "assets" / "pt-serif-bold.ttf"
_SYSTEM_SANS_REGULAR = (
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    Path("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"),
    Path("/usr/share/fonts/truetype/ubuntu/UbuntuSans[wdth,wght].ttf"),
)
_SYSTEM_SANS_BOLD = (
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    Path("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
    Path("/usr/share/fonts/truetype/ubuntu/UbuntuSans[wdth,wght].ttf"),
)

# SportsRank newspaper-almanac palette (matching website/cfb/assets/record-book.css)
_PAPER = (250, 247, 239)       # #faf7ef
_STRIPE = (241, 238, 227)      # #f1eee3
_TINT = (232, 226, 210)        # #e8e2d2
_INK = (37, 42, 35)            # #252a23
_MUTED = (86, 91, 80)          # #565b50
_RULE = (207, 203, 187)        # #cfcbbb
_RULE_STRONG = (166, 160, 143) # #a6a08f
_PINE = (25, 83, 72)           # #195348
_RUST = (130, 59, 39)          # #823b27

_VALID_SPORTS = frozenset({"cfb", "cbb"})
_VALID_SLUG = re.compile(r"^[a-z0-9-]{1,80}$")
_RE_TEAM_SEASON_PATH = re.compile(r"^/(cfb|cbb)/teams/([a-z0-9-]{1,80})/([0-9]{4})$")
_RE_PROGRAM_PATH = re.compile(r"^/(cfb|cbb)/teams/([a-z0-9-]{1,80})$")
_RE_SPORT_FEATURE_PATH = re.compile(r"^/(cfb|cbb)/([a-z0-9-]{1,80})$")
_MIN_YEAR = 1869
_MAX_YEAR = 2100
_HYPHEN_BETWEEN_DIGITS = re.compile(r"(?<=\d)-(?=\d)")

_SPORT_LABELS = {
    "cfb": "College Football",
    "cbb": "Men’s College Basketball",
    "all": "Football & Basketball",
}


@dataclass(frozen=True)
class FeatureCardSpec:
    title: str
    subtitle: str
    sports: frozenset[str]
    tag: str = "SportsRank Feature"


# Curated allowlist of canonical feature slugs — no free-text injection allowed.
FEATURE_SPECS: dict[str, FeatureCardSpec] = {
    "poll-mixer": FeatureCardSpec(
        title="Poll Mixer",
        subtitle="Drag five dials on the browser CORS model and watch the Top 25 reshuffle live.",
        sports=frozenset({"cfb"}),
        tag="Interactive Lab",
    ),
    "why-above": FeatureCardSpec(
        title="Why Are They Above Us?",
        subtitle="Itemized accounting of every preseason point and game separating two football teams in CORS.",
        sports=frozenset({"cfb"}),
        tag="Rating Breakdown",
    ),
    "couch-wins": FeatureCardSpec(
        title="Couch Wins",
        subtitle="Teams and conferences whose CORS rating climbed or fell without playing a game.",
        sports=frozenset({"cfb", "cbb"}),
        tag="Idle-Week Movers",
    ),
    "fluke-or-real": FeatureCardSpec(
        title="Fluke or For Real?",
        subtitle="Separate breakout CORS strength from program baseline, expected wins, and close-game luck.",
        sports=frozenset({"cfb", "cbb"}),
        tag="Signal vs. Noise",
    ),
    "cliche-court": FeatureCardSpec(
        title="Cliché Court",
        subtitle="Put college sports conventional wisdom on trial against decades of pregame CORS lines.",
        sports=frozenset({"cfb", "cbb", "all"}),
        tag="Historical Audit",
    ),
    "title-audit": FeatureCardSpec(
        title="Title Audit",
        subtitle="Compare school-claimed football national titles against CORS best-team credits.",
        sports=frozenset({"cfb"}),
        tag="Championship Ledger",
    ),
    "dead-heat": FeatureCardSpec(
        title="Dead Heat",
        subtitle="How sure CORS really is that #1 is the best team, with calibrated rank bands and pairwise odds.",
        sports=frozenset({"cfb"}),
        tag="Certainty Ledger",
    ),
    "thank-you-cards": FeatureCardSpec(
        title="Send Them a Thank-You Card",
        subtitle="The biggest NCAA Tournament bracket-path favors handed out by Cinderella upsets.",
        sports=frozenset({"cbb"}),
        tag="Bracket Gifts",
    ),
    "old-money": FeatureCardSpec(
        title="Old Money",
        subtitle="How much of each football team’s CORS rating is left from the preseason vs. earned on the field.",
        sports=frozenset({"cfb"}),
        tag="Preseason vs. Earned",
    ),
    "moral-victories": FeatureCardSpec(
        title="Moral Victories",
        subtitle="Losses that raised a team’s CORS rating and hollow wins that lowered it.",
        sports=frozenset({"cfb", "cbb"}),
        tag="Rating Impact",
    ),
    "schedule-swap": FeatureCardSpec(
        title="Schedule Swap",
        subtitle="Trade schedules between any two teams — even across eras — to compare expected records.",
        sports=frozenset({"cfb", "cbb"}),
        tag="Counterfactual Lab",
    ),
    "resume": FeatureCardSpec(
        title="Power vs. Résumé",
        subtitle="Compare CORS power ratings with Strength of Record and Wins Above Bubble.",
        sports=frozenset({"cfb", "cbb"}),
        tag="Strength of Record",
    ),
    "chaos": FeatureCardSpec(
        title="Chaos Index",
        subtitle="The wildest weeks and seasons whose results strayed furthest from pregame CORS win chances.",
        sports=frozenset({"cfb", "cbb"}),
        tag="Upset Ledger",
    ),
    "how-it-aged": FeatureCardSpec(
        title="How It Aged",
        subtitle="Which wins looked better or worse by season’s end based on what the beaten team did next.",
        sports=frozenset({"cfb", "cbb"}),
        tag="Retrospective Ledger",
    ),
    "home-advantage": FeatureCardSpec(
        title="Home Advantage",
        subtitle="Toughest venues, best road teams, and what home-field or home-court edge is worth each season.",
        sports=frozenset({"cfb", "cbb"}),
        tag="Venue Ratings",
    ),
    "rewrite-history": FeatureCardSpec(
        title="Rewrite History",
        subtitle="Flip any college football score since 1897 and replay the season with CORS to see who finishes #1.",
        sports=frozenset({"cfb"}),
        tag="Replay Lab",
    ),
    "double": FeatureCardSpec(
        title="The Double",
        subtitle="Which schools excel at college football and men’s basketball in the same academic year.",
        sports=frozenset({"all", "cfb", "cbb"}),
        tag="Cross-Sport Ledger",
    ),
}

_CACHE_LOCK = threading.Lock()
_OG_CACHE: OrderedDict[tuple[Any, ...], bytes] = OrderedDict()
_FONT_LOCAL = threading.local()


def clear_og_cache() -> None:
    """Clear the in-process OpenGraph PNG LRU cache."""
    with _CACHE_LOCK:
        _OG_CACHE.clear()


def _cache_get(key: tuple[Any, ...]) -> bytes | None:
    with _CACHE_LOCK:
        value = _OG_CACHE.get(key)
        if value is not None:
            _OG_CACHE.move_to_end(key)
        return value


def _cache_put(key: tuple[Any, ...], value: bytes) -> bytes:
    with _CACHE_LOCK:
        _OG_CACHE[key] = value
        _OG_CACHE.move_to_end(key)
        while len(_OG_CACHE) > OG_CACHE_MAXSIZE:
            _OG_CACHE.popitem(last=False)
    return value


def _db_cache_token(con: sqlite3.Connection) -> tuple[str, str]:
    """Identify the SQLite connection/release so cache entries never leak across databases."""
    try:
        db_rows = con.execute("PRAGMA database_list").fetchall()
        db_file = str(db_rows[0][2]) if db_rows and db_rows[0][2] else f"mem:{id(con)}"
    except sqlite3.Error:
        db_file = f"mem:{id(con)}"
    try:
        row = con.execute("SELECT value FROM meta WHERE key = 'release_id'").fetchone()
        release = str(row[0]) if row else ""
    except sqlite3.Error:
        release = ""
    return db_file, release


def _load_font(kind: str, size: int, assets_dir: Path) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    font_cache: dict[tuple[str, int], ImageFont.FreeTypeFont | ImageFont.ImageFont] | None = getattr(
        _FONT_LOCAL, "cache", None
    )
    if font_cache is None:
        font_cache = {}
        _FONT_LOCAL.cache = font_cache
    cache_key = (f"{kind}:{assets_dir}", size)
    cached = font_cache.get(cache_key)
    if cached is not None:
        return cached

    candidates: list[Path] = []
    if kind == "serif":
        candidates.extend((
            assets_dir / "cfb" / "assets" / "pt-serif-bold.ttf",
            _BUNDLED_SERIF_FONT,
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf"),
        ))
    elif kind == "sans_bold":
        candidates.extend((*_SYSTEM_SANS_BOLD, assets_dir / "cfb" / "assets" / "pt-serif-bold.ttf", _BUNDLED_SERIF_FONT))
    else:
        candidates.extend((*_SYSTEM_SANS_REGULAR, assets_dir / "cfb" / "assets" / "pt-serif-bold.ttf", _BUNDLED_SERIF_FONT))

    font: ImageFont.FreeTypeFont | ImageFont.ImageFont | None = None
    for path in candidates:
        if path.is_file():
            try:
                font = ImageFont.truetype(str(path), size=size)
                break
            except OSError:
                continue
    if font is None:
        font = ImageFont.load_default()
    font_cache[cache_key] = font
    return font


def _year_label(sport_slug: str, year: int) -> str:
    return f"{year - 1}–{str(year)[-2:]}" if sport_slug == "cbb" else str(year)


def _checkpoint_label(code: str) -> str:
    if code == "FINAL":
        return "Final"
    if code in ("PRESEASON", "W0"):
        return "Preseason"
    if code.startswith("W") and code[1:].isdigit():
        return f"Week {int(code[1:])}"
    return code.title() if code else ""


def _fmt_record(text: str | None) -> str:
    if not text:
        return "—"
    return _HYPHEN_BETWEEN_DIGITS.sub("–", text.strip())


def _fmt_rating(rating_str: str | None, rating_num: float | None = None) -> str:
    if rating_num is not None:
        val = float(rating_num)
        if abs(val) < 0.005:
            return "0.00"
        return f"{val:+.2f}".replace("-", "−")
    if rating_str:
        return rating_str.replace("-", "−")
    return "—"


def _resolve_mark_image(mark_path: str | None, assets_dir: Path) -> Image.Image | None:
    if not mark_path or not isinstance(mark_path, str):
        return None
    rel = mark_path.lstrip("/")
    if ".." in Path(rel).parts:
        return None
    root = assets_dir.resolve()
    candidates = [root / rel]
    if not rel.startswith(("cfb/", "cbb/")):
        candidates.append(root / "cfb" / "assets" / rel)
    for cand in candidates:
        try:
            resolved = cand.resolve()
        except OSError:
            continue
        if resolved.suffix.lower() != ".png":
            continue
        if not resolved.is_relative_to(root) or not resolved.is_file():
            continue
        try:
            with Image.open(resolved) as img:
                return img.convert("RGBA")
        except OSError:
            return None
    return None


def _fit_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    kind: str,
    max_width: int,
    start_size: int,
    min_size: int,
    assets_dir: Path,
) -> tuple[ImageFont.FreeTypeFont | ImageFont.ImageFont, str]:
    for size in range(start_size, min_size - 1, -2):
        font = _load_font(kind, size, assets_dir)
        box = draw.textbbox((0, 0), text, font=font)
        if (box[2] - box[0]) <= max_width:
            return font, text
    font = _load_font(kind, min_size, assets_dir)
    clipped = text
    while len(clipped) > 3:
        candidate = clipped.rstrip(" ,;:·–—-") + "…"
        box = draw.textbbox((0, 0), candidate, font=font)
        if (box[2] - box[0]) <= max_width:
            return font, candidate
        clipped = clipped[:-1]
    return font, clipped


def _wrap_lines(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: int,
    max_lines: int = 3,
) -> list[str]:
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        trial = f"{current} {word}".strip()
        box = draw.textbbox((0, 0), trial, font=font)
        if (box[2] - box[0]) <= max_width or not current:
            current = trial
        else:
            lines.append(current)
            current = word
            if len(lines) == max_lines - 1:
                break
    if current:
        lines.append(current)
    # Append any remaining words cleanly with ellipsis if truncated.
    used = sum(len(line.split()) for line in lines)
    if used < len(words) and lines:
        last = lines[-1]
        while len(last) > 3:
            cand = last.rstrip(" ,;:·–—-") + "…"
            box = draw.textbbox((0, 0), cand, font=font)
            if (box[2] - box[0]) <= max_width:
                lines[-1] = cand
                break
            last = last[:-1]
    return lines[:max_lines]


def _new_canvas(edition_right: str, assets_dir: Path) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    img = Image.new("RGB", (OG_WIDTH, OG_HEIGHT), _PAPER)
    draw = ImageDraw.Draw(img)

    # Top terracotta editorial bar matching .masthead border-top
    draw.rectangle((0, 0, OG_WIDTH, 10), fill=_RUST)

    # Subtle outer frame border on paper
    margin_x = 64
    nameplate_font = _load_font("serif", 42, assets_dir)
    edition_font = _load_font("sans_bold", 20, assets_dir)

    draw.text((margin_x, 34), "SportsRank", fill=_RUST, font=nameplate_font)

    right_text = edition_right.upper()
    rbox = draw.textbbox((0, 0), right_text, font=edition_font)
    draw.text((OG_WIDTH - margin_x - (rbox[2] - rbox[0]), 48), right_text, fill=_MUTED, font=edition_font)

    # Double newspaper rule below masthead
    draw.line((margin_x, 94, OG_WIDTH - margin_x, 94), fill=_INK, width=2)
    draw.line((margin_x, 100, OG_WIDTH - margin_x, 100), fill=_INK, width=1)
    return img, draw


def _draw_footer(draw: ImageDraw.ImageDraw, url_label: str, right_label: str, assets_dir: Path) -> None:
    margin_x = 64
    y_rule = OG_HEIGHT - 64
    draw.line((margin_x, y_rule, OG_WIDTH - margin_x, y_rule), fill=_RULE_STRONG, width=1)
    foot_font = _load_font("sans", 20, assets_dir)
    foot_bold = _load_font("sans_bold", 18, assets_dir)
    draw.text((margin_x, y_rule + 18), url_label, fill=_MUTED, font=foot_font)
    rbox = draw.textbbox((0, 0), right_label, font=foot_bold)
    draw.text((OG_WIDTH - margin_x - (rbox[2] - rbox[0]), y_rule + 20), right_label, fill=_PINE, font=foot_bold)


def _draw_stat_strip(
    draw: ImageDraw.ImageDraw,
    stats: list[tuple[str, str, tuple[int, int, int]]],
    top_y: int,
    assets_dir: Path,
) -> None:
    margin_x = 64
    strip_w = OG_WIDTH - 2 * margin_x
    strip_h = 138
    draw.rectangle((margin_x, top_y, margin_x + strip_w, top_y + strip_h), fill=_STRIPE, outline=_RULE, width=2)

    cols = max(1, len(stats))
    col_w = strip_w / cols
    label_font = _load_font("sans_bold", 17, assets_dir)

    for idx, (label, value, accent) in enumerate(stats):
        x0 = int(margin_x + idx * col_w)
        if idx > 0:
            draw.line((x0, top_y + 18, x0, top_y + strip_h - 18), fill=_RULE, width=1)
        pad = 24
        draw.text((x0 + pad, top_y + 22), label.upper(), fill=_MUTED, font=label_font)
        val_font, val_text = _fit_text(draw, value, "serif", int(col_w - 2 * pad), 44, 24, assets_dir)
        draw.text((x0 + pad, top_y + 54), val_text, fill=accent, font=val_font)


def _paste_mark(img: Image.Image, draw: ImageDraw.ImageDraw, mark: Image.Image | None, *, box_x: int, box_y: int, box_size: int) -> None:
    if mark is None:
        return
    # Subtle framed paper badge so light and dark marks stay crisp.
    draw.rectangle((box_x, box_y, box_x + box_size, box_y + box_size), fill=_STRIPE, outline=_RULE, width=2)
    pad = 18
    inner = box_size - 2 * pad
    w, h = mark.size
    if w <= 0 or h <= 0:
        return
    scale = min(inner / w, inner / h)
    nw, nh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
    resized = mark.resize((nw, nh), Image.Resampling.LANCZOS)
    px = box_x + (box_size - nw) // 2
    py = box_y + (box_size - nh) // 2
    img.paste(resized, (px, py), resized)


def _encode_png(img: Image.Image) -> bytes:
    quantized = img.convert("RGB").quantize(
        colors=128, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE
    )
    buf = BytesIO()
    # Every export redraws well over a thousand cards. optimize=True forces level 9, which took five times
    # as long as level 7 and made these flat images only 7% smaller. The pixels are the same.
    quantized.save(buf, format="PNG", compress_level=7)
    return buf.getvalue()


def _valid_year(year: Any) -> int | None:
    if isinstance(year, bool) or not isinstance(year, int):
        return None
    if _MIN_YEAR <= year <= _MAX_YEAR:
        return year
    return None


def og_image_url(path: str) -> str | None:
    """Return the validated /og/... PNG path for a canonical page path, or None for default icon."""
    if not isinstance(path, str) or not path or "?" in path or "#" in path or ".." in path:
        return None
    if path == "/double":
        return "/og/feature/all/double.png"
    if path == "/cliche-court":
        return "/og/feature/all/cliche-court.png"
    if m := _RE_TEAM_SEASON_PATH.fullmatch(path):
        sport, slug, year_str = m.groups()
        year = _valid_year(int(year_str))
        if year is not None:
            return f"/og/team/{sport}/{slug}/{year}.png"
        return None
    if m := _RE_PROGRAM_PATH.fullmatch(path):
        sport, slug = m.groups()
        return f"/og/program/{sport}/{slug}.png"
    if m := _RE_SPORT_FEATURE_PATH.fullmatch(path):
        sport, feature = m.groups()
        spec = FEATURE_SPECS.get(feature)
        if spec is not None and sport in spec.sports:
            return f"/og/feature/{sport}/{feature}.png"
    return None


def has_og_images_table(con: sqlite3.Connection) -> bool:
    """Return True when the database contains the pre-rendered og_images table."""
    return (
        con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='og_images'").fetchone()
        is not None
    )


def stored_og_image(con: sqlite3.Connection, path: str) -> bytes | None:
    """Return pre-rendered PNG bytes from og_images, or None if absent (pure stdlib)."""
    if not has_og_images_table(con):
        return None
    row = con.execute("SELECT png_data FROM og_images WHERE path = ? LIMIT 1", (path,)).fetchone()
    if row is None:
        return None
    return bytes(row[0])


def og_image_url_for_db(con: sqlite3.Connection, canonical_path: str) -> str | None:
    """Return canonical /og/... path only if pre-rendered in og_images (pure stdlib, env-independent)."""
    og_path = og_image_url(canonical_path)
    if og_path is None or not has_og_images_table(con):
        return None
    row = con.execute("SELECT 1 FROM og_images WHERE path = ? LIMIT 1", (og_path,)).fetchone()
    return og_path if row is not None else None


def _draw_team_season_png(
    sport_slug: str,
    team_slug: str,
    valid_year: int,
    *,
    canonical_name: str,
    mark_path: str | None,
    season_label: str | None,
    is_final: int,
    cp_code: str,
    rank: int,
    rating: str | None,
    rating_num: float | None,
    record_text: str | None,
    conference: str | None,
    sos: float | None,
    assets: Path,
) -> bytes:
    label = season_label or _year_label(sport_slug, valid_year)
    sport_label = _SPORT_LABELS[sport_slug]
    cp_label = _checkpoint_label(cp_code)
    conf = conference if conference and conference != "—" else ""
    eyebrow = f"{label} · {conf}" if conf else f"{label} Season"

    img, draw = _new_canvas(f"{sport_label} · {label}", assets)
    mark = _resolve_mark_image(mark_path, assets)

    margin_x = 64
    mark_size = 184
    text_max_w = OG_WIDTH - 2 * margin_x - (mark_size + 36 if mark else 0)

    eyebrow_font = _load_font("sans_bold", 22, assets)
    draw.text((margin_x, 134), eyebrow.upper(), fill=_PINE, font=eyebrow_font)

    title_font, title_text = _fit_text(draw, canonical_name, "serif", text_max_w, 72, 36, assets)
    draw.text((margin_x, 174), title_text, fill=_INK, font=title_font)

    sub_parts = [f"{cp_label} CORS Edition" if cp_label else "CORS Edition"]
    if sos is not None:
        sub_parts.append(f"Played SOS {_fmt_rating(None, sos)}")
    sub_font = _load_font("sans", 24, assets)
    draw.text((margin_x, 270), " · ".join(sub_parts), fill=_MUTED, font=sub_font)

    if mark is not None:
        _paste_mark(img, draw, mark, box_x=OG_WIDTH - margin_x - mark_size, box_y=130, box_size=mark_size)

    rank_val = int(rank)
    rank_accent = _RUST if rank_val <= 25 else _PINE
    stats = [
        ("CORS Rank", f"#{rank_val}", rank_accent),
        ("CORS Rating", _fmt_rating(rating, rating_num), _INK),
        ("Record", _fmt_record(record_text), _INK),
        ("Edition", cp_label or ("Final" if is_final else "Current"), _PINE),
    ]
    _draw_stat_strip(draw, stats, top_y=368, assets_dir=assets)
    _draw_footer(draw, f"sportsrank.top/{sport_slug}/teams/{team_slug}/{valid_year}", "CORS Power Ratings", assets)

    return _encode_png(img)


def render_og_team_season(
    con: sqlite3.Connection,
    sport_slug: str,
    team_slug: str,
    year: int,
    *,
    assets_dir: Path | None = None,
) -> bytes | None:
    """Render a 1200x630 OpenGraph PNG card for a ranked team-season, or None if invalid/missing."""
    if Image is None or sport_slug not in _VALID_SPORTS:
        return None
    if not isinstance(team_slug, str) or not _VALID_SLUG.fullmatch(team_slug):
        return None
    valid_year = _valid_year(year)
    if valid_year is None:
        return None

    assets = (assets_dir or _DEFAULT_ASSETS_DIR).resolve()
    cache_key = (_db_cache_token(con), str(assets), "team_season", sport_slug, team_slug, valid_year)
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    row = con.execute(
        """
        SELECT p.canonical_name, p.mark_path, sn.year, sn.label AS season_label, sn.is_final,
               cp.code AS cp_code, r.rank, r.rating, r.rating_num, r.record_text, r.conference, r.sos
        FROM rankings r
        JOIN programs p ON p.program_id = r.program_id
        JOIN checkpoints cp ON cp.checkpoint_id = r.checkpoint_id
        JOIN seasons sn ON sn.season_id = cp.season_id
        JOIN sports s ON s.sport_id = sn.sport_id
        WHERE s.slug = ? AND p.slug = ? AND sn.year = ? AND sn.is_ranked = 1
          AND cp.code = sn.latest_checkpoint
        LIMIT 1
        """,
        (sport_slug, team_slug, valid_year),
    ).fetchone()
    if row is None:
        return None

    return _cache_put(
        cache_key,
        _draw_team_season_png(
            sport_slug,
            team_slug,
            valid_year,
            canonical_name=row["canonical_name"],
            mark_path=row["mark_path"],
            season_label=row["season_label"],
            is_final=row["is_final"],
            cp_code=row["cp_code"],
            rank=row["rank"],
            rating=row["rating"],
            rating_num=row["rating_num"],
            record_text=row["record_text"],
            conference=row["conference"],
            sos=row["sos"],
            assets=assets,
        ),
    )


def _draw_program_png(
    sport_slug: str,
    team_slug: str,
    *,
    canonical_name: str,
    mark_path: str | None,
    seasons: list[tuple[int, int, str | None, float, str | None]],
    assets: Path,
) -> bytes:
    """Render a program history card from (year, rank, rating, rating_num, conference) tuples."""
    first_yr = seasons[0][0]
    latest_yr, latest_rank, _latest_rating, _latest_rating_num, latest_conf = seasons[-1]
    peak_yr, _peak_rank, peak_rating, peak_rating_num, _peak_conf = max(
        seasons, key=lambda r: (r[3], r[0])
    )
    best_yr, best_rank, _best_rating, _best_rating_num, _best_conf = min(
        seasons, key=lambda r: (r[1], -r[3])
    )
    num_ones = sum(1 for r in seasons if r[1] == 1)

    sport_label = _SPORT_LABELS[sport_slug]
    span = f"{first_yr}–{latest_yr}" if first_yr != latest_yr else str(latest_yr)
    conf = latest_conf if latest_conf and latest_conf != "—" else ""
    eyebrow = f"{sport_label} · {conf}" if conf else f"{sport_label} · Program Archive"

    img, draw = _new_canvas(f"{sport_label} · Program History", assets)
    mark = _resolve_mark_image(mark_path, assets)

    margin_x = 64
    mark_size = 184
    text_max_w = OG_WIDTH - 2 * margin_x - (mark_size + 36 if mark else 0)

    eyebrow_font = _load_font("sans_bold", 22, assets)
    draw.text((margin_x, 134), eyebrow.upper(), fill=_PINE, font=eyebrow_font)

    title_font, title_text = _fit_text(draw, canonical_name, "serif", text_max_w, 72, 36, assets)
    draw.text((margin_x, 174), title_text, fill=_INK, font=title_font)

    sub_bits = [f"{len(seasons):,} ranked season{'s' if len(seasons) != 1 else ''}", span]
    if num_ones:
        sub_bits.append(f"{num_ones}× CORS #1")
    sub_font = _load_font("sans", 24, assets)
    draw.text((margin_x, 270), " · ".join(sub_bits), fill=_MUTED, font=sub_font)

    if mark is not None:
        _paste_mark(img, draw, mark, box_x=OG_WIDTH - margin_x - mark_size, box_y=130, box_size=mark_size)

    stats = [
        (f"Latest ({_year_label(sport_slug, latest_yr)})", f"#{latest_rank}", _RUST if latest_rank <= 25 else _PINE),
        (f"Peak CORS ({peak_yr})", _fmt_rating(peak_rating, peak_rating_num), _INK),
        (f"Best Finish ({best_yr})", f"#{best_rank}", _PINE),
        ("Ranked Seasons", f"{len(seasons):,}", _INK),
    ]
    _draw_stat_strip(draw, stats, top_y=368, assets_dir=assets)
    _draw_footer(draw, f"sportsrank.top/{sport_slug}/teams/{team_slug}", "Program Record Book", assets)

    return _encode_png(img)


def render_og_program(
    con: sqlite3.Connection,
    sport_slug: str,
    team_slug: str,
    *,
    assets_dir: Path | None = None,
) -> bytes | None:
    """Render a 1200x630 OpenGraph PNG card for a program's historical archive, or None if invalid/missing."""
    if Image is None or sport_slug not in _VALID_SPORTS:
        return None
    if not isinstance(team_slug, str) or not _VALID_SLUG.fullmatch(team_slug):
        return None

    assets = (assets_dir or _DEFAULT_ASSETS_DIR).resolve()
    cache_key = (_db_cache_token(con), str(assets), "program", sport_slug, team_slug)
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    prog = con.execute(
        """
        SELECT p.program_id, p.canonical_name, p.mark_path
        FROM programs p
        JOIN sports s ON s.sport_id = p.sport_id
        WHERE s.slug = ? AND p.slug = ?
        LIMIT 1
        """,
        (sport_slug, team_slug),
    ).fetchone()
    if prog is None:
        return None

    rows = con.execute(
        """
        SELECT sn.year, r.rank, r.rating, r.rating_num, r.conference
        FROM rankings r
        JOIN checkpoints cp ON cp.checkpoint_id = r.checkpoint_id
        JOIN seasons sn ON sn.season_id = cp.season_id
        WHERE r.program_id = ? AND sn.is_ranked = 1 AND cp.code = sn.latest_checkpoint
        ORDER BY sn.year ASC
        """,
        (prog["program_id"],),
    ).fetchall()
    if not rows:
        return None

    seasons = [
        (int(r["year"]), int(r["rank"]), r["rating"], float(r["rating_num"]), r["conference"])
        for r in rows
    ]
    return _cache_put(
        cache_key,
        _draw_program_png(
            sport_slug,
            team_slug,
            canonical_name=prog["canonical_name"],
            mark_path=prog["mark_path"],
            seasons=seasons,
            assets=assets,
        ),
    )


def _feature_context_stats(con: sqlite3.Connection, sport_slug: str) -> list[tuple[str, str, tuple[int, int, int]]]:
    """Pull lightweight, factual archive stats for a feature card, degrading cleanly on minimal DBs."""
    try:
        if sport_slug == "all":
            rows = con.execute(
                """
                SELECT s.slug, COUNT(*) AS n, MIN(sn.year) AS mn, MAX(sn.year) AS mx
                FROM seasons sn JOIN sports s ON s.sport_id = sn.sport_id
                WHERE sn.is_ranked = 1 AND s.slug IN ('cfb', 'cbb')
                GROUP BY s.slug
                """
            ).fetchall()
            by_slug = {r[0]: r for r in rows}
            stats: list[tuple[str, str, tuple[int, int, int]]] = []
            if "cfb" in by_slug:
                _, _, mn, mx = by_slug["cfb"]
                stats.append(("Football Archive", f"{mn}–{mx}", _RUST))
            if "cbb" in by_slug:
                _, _, mn, mx = by_slug["cbb"]
                stats.append(("Basketball Archive", f"{mn}–{mx}", _PINE))
            stats.append(("Metric", "Combined Z-Score", _INK))
            return stats

        row = con.execute(
            """
            SELECT COUNT(*) AS seasons, MIN(sn.year) AS first_yr, MAX(sn.year) AS last_yr,
                   s.current_season
            FROM seasons sn JOIN sports s ON s.sport_id = sn.sport_id
            WHERE s.slug = ? AND sn.is_ranked = 1
            """,
            (sport_slug,),
        ).fetchone()
        top = con.execute(
            """
            SELECT p.canonical_name, r.rating, r.rating_num
            FROM rankings r
            JOIN programs p ON p.program_id = r.program_id
            JOIN checkpoints cp ON cp.checkpoint_id = r.checkpoint_id
            JOIN seasons sn ON sn.season_id = cp.season_id
            JOIN sports s ON s.sport_id = sn.sport_id
            WHERE s.slug = ? AND sn.year = s.current_season AND cp.code = sn.latest_checkpoint
            ORDER BY r.rank ASC LIMIT 1
            """,
            (sport_slug,),
        ).fetchone()
        stats = []
        if row and row[0]:
            seasons_n, first_yr, last_yr, _ = row
            span = f"{first_yr}–{last_yr}" if first_yr != last_yr else str(last_yr)
            stats.append(("Archive Span", span, _PINE))
            stats.append(("Ranked Seasons", f"{int(seasons_n):,}", _INK))
        if top is not None:
            stats.append(("Current CORS #1", str(top[0]), _RUST))
        if stats:
            return stats
    except sqlite3.Error:
        pass
    return [
        ("Rating Engine", "CORS v1.1", _PINE),
        ("Archive", _SPORT_LABELS.get(sport_slug, "SportsRank"), _INK),
    ]


def _draw_editorial_motif(draw: ImageDraw.ImageDraw, x0: int, y0: int, w: int, h: int) -> None:
    """Draw a subtle almanac bar-chart ledger motif on the right side of feature cards."""
    draw.rectangle((x0, y0, x0 + w, y0 + h), fill=_STRIPE, outline=_RULE, width=2)
    inner_x = x0 + 22
    inner_w = w - 44
    bar_heights = (0.38, 0.56, 0.44, 0.72, 0.62, 0.88, 0.76)
    colors = (_RULE_STRONG, _RULE_STRONG, _PINE, _PINE, _RULE_STRONG, _RUST, _PINE)
    bar_gap = 10
    bar_w = (inner_w - bar_gap * (len(bar_heights) - 1)) / len(bar_heights)
    base_y = y0 + h - 22
    max_bar_h = h - 46
    for i, (frac, col) in enumerate(zip(bar_heights, colors)):
        bx0 = int(inner_x + i * (bar_w + bar_gap))
        bx1 = int(bx0 + bar_w)
        by0 = int(base_y - max_bar_h * frac)
        draw.rectangle((bx0, by0, bx1, base_y), fill=col)
    draw.line((inner_x, base_y, inner_x + inner_w, base_y), fill=_INK, width=2)


def _draw_feature_png(
    sport_slug: str,
    feature_slug: str,
    spec: FeatureCardSpec,
    stats: list[tuple[str, str, tuple[int, int, int]]],
    assets: Path,
) -> bytes:
    sport_label = _SPORT_LABELS[sport_slug]
    img, draw = _new_canvas(f"{sport_label} · {spec.tag}", assets)

    margin_x = 64
    motif_w, motif_h = 220, 176
    text_max_w = OG_WIDTH - 2 * margin_x - motif_w - 40

    eyebrow_font = _load_font("sans_bold", 22, assets)
    draw.text((margin_x, 134), f"{sport_label} · {spec.tag}".upper(), fill=_PINE, font=eyebrow_font)

    title_font, title_text = _fit_text(draw, spec.title, "serif", text_max_w, 66, 34, assets)
    draw.text((margin_x, 172), title_text, fill=_INK, font=title_font)

    deck_font = _load_font("sans", 25, assets)
    lines = _wrap_lines(draw, spec.subtitle, deck_font, text_max_w, max_lines=3)
    for idx, line in enumerate(lines):
        draw.text((margin_x, 258 + idx * 34), line, fill=_MUTED, font=deck_font)

    _draw_editorial_motif(draw, OG_WIDTH - margin_x - motif_w, 134, motif_w, motif_h)

    _draw_stat_strip(draw, stats, top_y=386, assets_dir=assets)

    canonical = "/double" if feature_slug == "double" else (
        "/cliche-court" if feature_slug == "cliche-court" and sport_slug == "all"
        else f"/{sport_slug}/{feature_slug}"
    )
    _draw_footer(draw, f"sportsrank.top{canonical}", "CORS Record Book", assets)

    return _encode_png(img)


def render_og_feature(
    con: sqlite3.Connection,
    sport_slug: str,
    feature_slug: str,
    *,
    assets_dir: Path | None = None,
) -> bytes | None:
    """Render a 1200x630 OpenGraph PNG card for an allowlisted feature slug, or None if invalid."""
    if Image is None or not isinstance(feature_slug, str) or not _VALID_SLUG.fullmatch(feature_slug):
        return None
    spec = FEATURE_SPECS.get(feature_slug)
    if spec is None or sport_slug not in spec.sports:
        return None

    assets = (assets_dir or _DEFAULT_ASSETS_DIR).resolve()
    cache_key = (_db_cache_token(con), str(assets), "feature", sport_slug, feature_slug)
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    stats = _feature_context_stats(con, sport_slug)
    return _cache_put(cache_key, _draw_feature_png(sport_slug, feature_slug, spec, stats, assets))


def export_og_images(con: sqlite3.Connection, assets_dir: Path | None = None) -> dict[str, int]:
    """Pre-render quantized 1200x630 OG PNG cards into og_images during DB export."""
    if Image is None or not has_og_images_table(con):
        return {"og_images": 0}

    from .schema import has_rating_sources

    assets = (assets_dir or _DEFAULT_ASSETS_DIR).resolve()
    con.execute("DELETE FROM og_images")

    sports_present = {str(r[0]) for r in con.execute("SELECT slug FROM sports").fetchall()}
    has_old_money = has_rating_sources(con)
    feature_stats = {s: _feature_context_stats(con, s) for s in (*sorted(sports_present), "all")}

    tasks: list[tuple[str, Any, tuple[Any, ...], dict[str, Any]]] = []
    seen_paths: set[str] = set()

    def _enqueue(path: str, fn: Any, *args: Any, **kwargs: Any) -> None:
        if path in seen_paths:
            return
        seen_paths.add(path)
        tasks.append((path, fn, args, kwargs))

    # 1. Applicable feature cards
    for feat_slug, spec in FEATURE_SPECS.items():
        if feat_slug == "old-money" and not has_old_money:
            continue
        for sport in sorted(spec.sports):
            if sport == "all":
                if not {"cfb", "cbb"}.issubset(sports_present):
                    continue
            elif sport not in sports_present:
                continue
            if feat_slug == "double" and sport != "all":
                continue
            _enqueue(
                f"/og/feature/{sport}/{feat_slug}.png",
                _draw_feature_png,
                sport,
                feat_slug,
                spec,
                feature_stats[sport],
                assets,
            )

    # 2. All ranked program history cards
    prog_rows = con.execute(
        """
        SELECT s.slug AS sport_slug, p.program_id, p.slug AS team_slug,
               p.canonical_name, p.mark_path,
               sn.year, r.rank, r.rating, r.rating_num, r.conference
        FROM rankings r
        JOIN programs p ON p.program_id = r.program_id
        JOIN checkpoints cp ON cp.checkpoint_id = r.checkpoint_id
        JOIN seasons sn ON sn.season_id = cp.season_id
        JOIN sports s ON s.sport_id = sn.sport_id
        WHERE sn.is_ranked = 1 AND cp.code = sn.latest_checkpoint
        ORDER BY s.slug ASC, p.slug ASC, sn.year ASC
        """
    ).fetchall()
    cur_key: tuple[str, str] | None = None
    cur_meta: tuple[str, str | None] | None = None
    cur_seasons: list[tuple[int, int, str | None, float, str | None]] = []

    def _flush_program() -> None:
        if cur_key is None or cur_meta is None or not cur_seasons:
            return
        sp_slug, tm_slug = cur_key
        name, mpath = cur_meta
        _enqueue(
            f"/og/program/{sp_slug}/{tm_slug}.png",
            _draw_program_png,
            sp_slug,
            tm_slug,
            canonical_name=name,
            mark_path=mpath,
            seasons=list(cur_seasons),
            assets=assets,
        )

    for (
        sp_slug, _prog_id, tm_slug, canon_name, mpath,
        yr, rank, rating, rating_num, conf,
    ) in prog_rows:
        key = (str(sp_slug), str(tm_slug))
        if key != cur_key:
            _flush_program()
            cur_key = key
            cur_meta = (str(canon_name), mpath)
            cur_seasons = []
        cur_seasons.append((int(yr), int(rank), rating, float(rating_num), conf))
    _flush_program()

    # 3. Current-season ranked team-season cards
    # 4. Finished-season FINAL #1 team-season cards
    team_rows = con.execute(
        """
        SELECT s.slug AS sport_slug, p.slug AS team_slug, p.canonical_name, p.mark_path,
               sn.year, sn.label AS season_label, sn.is_final,
               cp.code AS cp_code, r.rank, r.rating, r.rating_num, r.record_text,
               r.conference, r.sos
        FROM rankings r
        JOIN programs p ON p.program_id = r.program_id
        JOIN checkpoints cp ON cp.checkpoint_id = r.checkpoint_id
        JOIN seasons sn ON sn.season_id = cp.season_id
        JOIN sports s ON s.sport_id = sn.sport_id
        WHERE sn.is_ranked = 1
          AND (
              (sn.year = s.current_season AND cp.code = sn.latest_checkpoint)
              OR (sn.is_final = 1 AND cp.code = 'FINAL' AND r.rank = 1)
          )
        ORDER BY s.slug ASC, sn.year ASC, r.rank ASC
        """
    ).fetchall()
    for (
        sp_slug, tm_slug, canon_name, mpath,
        yr, season_label, is_final,
        cp_code, rank, rating, rating_num, record_text,
        conf, sos,
    ) in team_rows:
        sp_slug = str(sp_slug)
        tm_slug = str(tm_slug)
        yr = int(yr)
        _enqueue(
            f"/og/team/{sp_slug}/{tm_slug}/{yr}.png",
            _draw_team_season_png,
            sp_slug,
            tm_slug,
            yr,
            canonical_name=str(canon_name),
            mark_path=mpath,
            season_label=season_label,
            is_final=int(is_final),
            cp_code=str(cp_code),
            rank=int(rank),
            rating=rating,
            rating_num=float(rating_num) if rating_num is not None else None,
            record_text=record_text,
            conference=conf,
            sos=float(sos) if sos is not None else None,
            assets=assets,
        )

    def _run_task(task: tuple[str, Any, tuple[Any, ...], dict[str, Any]]) -> tuple[str, bytes]:
        path, fn, args, kwargs = task
        return path, fn(*args, **kwargs)

    max_workers = min(4, os.cpu_count() or 1)
    if len(tasks) > 1 and max_workers > 1:
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            rendered = list(pool.map(_run_task, tasks))
    else:
        rendered = [_run_task(t) for t in tasks]

    con.executemany(
        "INSERT OR REPLACE INTO og_images(path, png_data) VALUES (?, ?)",
        rendered,
    )
    return {"og_images": len(rendered)}
