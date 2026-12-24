"""Universal newspaper-almanac share-card controls for SportsRank feature pages.

Emits an XSS-safe ``.share-card-bar[data-card-spec]`` container with Copy link,
Save image, and Share image controls. ``/cfb/assets/feature-card.js`` auto-binds
every bar on the page to ``SportsRankCard.setup(...)`` to render a 960×540
crop-safe PNG receipt without duplicating card code across features.
"""

from __future__ import annotations

from html import escape
import json
import re
import sqlite3
from typing import Mapping, Sequence

FEATURE_CARD_ASSETS = (
    "/cfb/assets/spread-card.css",
    "/cfb/assets/spread-card.js",
    "/cfb/assets/feature-card.js",
)

_SAFE_URL_RE = re.compile(r"^(?:https?://|/(?!/))", re.IGNORECASE)
_SAFE_MARK_RE = re.compile(r"^(?:https?://|/(?!/))", re.IGNORECASE)
_UNSAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_ALLOWED_TONES = frozenset({"", "rise", "fall", "true", "myth", "mixed"})


def _sanitize_url(url: str) -> str:
    cleaned = "".join(ch for ch in str(url or "").strip() if ord(ch) >= 32 and ord(ch) != 127)
    if _SAFE_URL_RE.match(cleaned):
        return cleaned
    return "https://sportsrank.top/"


def _sanitize_mark_path(path: str) -> str:
    cleaned = "".join(ch for ch in str(path or "").strip() if ord(ch) >= 32 and ord(ch) != 127)
    if cleaned and _SAFE_MARK_RE.match(cleaned):
        return cleaned
    return ""


def _sanitize_filename(filename: str) -> str:
    base = str(filename or "").strip().rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    cleaned = _UNSAFE_FILENAME_RE.sub("-", base).strip(".-")
    if not cleaned:
        cleaned = "sportsrank-card"
    if not cleaned.lower().endswith(".png"):
        cleaned = f"{cleaned}.png"
    return cleaned


def _normalize_rows(rows: Sequence[tuple | Mapping[str, object]]) -> list[dict[str, str]]:
    normalized: list[dict[str, str]] = []
    for row in rows:
        if isinstance(row, Mapping):
            label = str(row.get("label", "")).strip()
            value = str(row.get("value", "")).strip()
            tone = str(row.get("tone", "")).strip().lower()
        else:
            parts = tuple(row)
            if len(parts) < 2:
                continue
            label = str(parts[0]).strip()
            value = str(parts[1]).strip()
            tone = str(parts[2]).strip().lower() if len(parts) >= 3 and parts[2] is not None else ""
        if not (label or value):
            continue
        entry = {"label": label, "value": value}
        if tone in _ALLOWED_TONES and tone:
            entry["tone"] = tone
        normalized.append(entry)
    return normalized


def _encode_spec_attr(spec: dict[str, object]) -> str:
    """Serialize JSON and escape every HTML-significant character for safe attribute embedding."""
    raw = json.dumps(spec, ensure_ascii=False, separators=(",", ":"))
    raw = raw.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    return escape(raw, quote=True)


def share_card_controls(
    card_id: str,
    *,
    filename: str,
    canonical_url: str,
    eyebrow: str,
    title: str,
    headline: str,
    subtitle: str = "",
    rows: Sequence[tuple | Mapping[str, object]] = (),
    footer: str = "sportsrank.top",
    mark_path: str = "",
) -> str:
    """Render a crisp, XSS-safe universal share-card bar with Copy, Save, and Share actions.

    The JSON ``data-card-spec`` attribute is safely HTML-escaped so arbitrary team
    names, titles, or query values round-trip faithfully through ``JSON.parse``
    without risking attribute breakout or script injection.
    """
    safe_id = str(card_id or "share-card-bar").strip() or "share-card-bar"
    safe_filename = _sanitize_filename(filename)
    safe_url = _sanitize_url(canonical_url)
    safe_mark = _sanitize_mark_path(mark_path)
    safe_footer = str(footer or "sportsrank.top").strip() or "sportsrank.top"

    spec: dict[str, object] = {
        "id": safe_id,
        "filename": safe_filename,
        "url": safe_url,
        "eyebrow": str(eyebrow or "").strip(),
        "title": str(title or "").strip(),
        "headline": str(headline or "").strip(),
        "subtitle": str(subtitle or "").strip(),
        "rows": _normalize_rows(rows),
        "footer": safe_footer,
        "markPath": safe_mark,
    }
    spec_attr = _encode_spec_attr(spec)
    url_attr = escape(safe_url, quote=True)
    id_attr = escape(safe_id, quote=True)

    return (
        f'<div class="share-card-bar" id="{id_attr}" data-card-spec="{spec_attr}">'
        '<div class="share-card-actions">'
        f'<a class="share-card-permalink" data-share-link href="{url_attr}" hidden>Link</a>'
        f'<button type="button" class="share-card-btn" data-share-copy data-copy-url="{url_attr}">Copy link</button>'
        '<button type="button" class="share-card-btn" data-share-save hidden>Save image</button>'
        '<button type="button" class="share-card-btn" data-share-native hidden>Share image</button>'
        '<span class="share-card-status" data-share-status role="status" aria-live="polite"></span>'
        "</div>"
        "</div>"
    )


def _asset_href(con: sqlite3.Connection | None, path: str) -> str:
    if con is None:
        return path
    base = path.partition("?")[0]
    row = con.execute("SELECT value FROM meta WHERE key = ?", ("asset_hash:" + base,)).fetchone()
    return f"{base}?v={row[0]}" if row else path


def feature_card_head_html(con: sqlite3.Connection | None = None) -> str:
    """Return the versioned stylesheet and deferred script tags required by ``share_card_controls``."""
    css, library, script = (escape(_asset_href(con, path), quote=True) for path in FEATURE_CARD_ASSETS)
    return (
        f'<link rel="stylesheet" href="{css}">'
        f'<script src="{library}" defer></script>'
        f'<script src="{script}" defer></script>'
    )
