#!/usr/bin/env python3
"""Build the SportsRank headline WOFF2 font subset from pt-serif-bold.ttf.

This is a developer-only build tool; fonttools and brotli are NOT runtime
dependencies. Run it in a scratch virtual environment whenever the subset
definition or source font changes:

    python3 -m venv /tmp/sr-font-venv
    /tmp/sr-font-venv/bin/pip install fonttools brotli
    /tmp/sr-font-venv/bin/python scripts/build_headline_font.py

The script reads website/cfb/assets/pt-serif-bold.ttf (kept intact for Pillow
OpenGraph card rendering and as the browser unicode-range fallback) and writes:
  - website/cfb/assets/sportsrank-serif-bold.woff2
  - cfb/assets/sportsrank-serif-bold.woff2 (mirror for static archive export)

Licensing (SIL Open Font License 1.1, website/cfb/assets/pt-serif-license.txt):
Because subsetting and converting formats creates a Modified Version under OFL
1.1, the generated font is renamed away from the Reserved Font Names ("PT Sans",
"PT Serif", "ParaType") to "SportsRank Serif" in its name table while retaining
the original copyright notice and full SIL OFL 1.1 license text.
"""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE_TTF = ROOT / "website" / "cfb" / "assets" / "pt-serif-bold.ttf"
LICENSE_TXT = ROOT / "website" / "cfb" / "assets" / "pt-serif-license.txt"
OUTPUT_WOFF2 = ROOT / "website" / "cfb" / "assets" / "sportsrank-serif-bold.woff2"
MIRROR_WOFF2 = ROOT / "cfb" / "assets" / "sportsrank-serif-bold.woff2"

FAMILY_NAME = "SportsRank Serif"
SUBFAMILY_NAME = "Bold"
FULL_NAME = "SportsRank Serif Bold"
POSTSCRIPT_NAME = "SportsRankSerif-Bold"
RESERVED_NAMES = ("PT Sans", "PT Serif", "ParaType")

# Character coverage derived from the serving database (schools, conferences,
# venues, titles, stored pages) and web templates/assets, plus future-proofing:
#   - Full Basic Latin (U+0020-007E)
#   - Full Latin-1 Supplement (U+00A0-00FF)
#   - Full Latin Extended-A (U+0100-017F)
#   - Full General Punctuation (U+2000-206F)
#   - Arrows (U+2190-21FF; included if present in the source font)
#   - Template/report symbols present in the source font: Δ, ₁, −, ≤, ≥, ﬁ, ﬂ
TARGET_CODEPOINTS: frozenset[int] = frozenset(
    set(range(0x0020, 0x007F))
    | set(range(0x00A0, 0x0100))
    | set(range(0x0100, 0x0180))
    | set(range(0x2000, 0x2070))
    | set(range(0x2190, 0x2200))
    | {0x0394, 0x2081, 0x2212, 0x2264, 0x2265, 0xFB01, 0xFB02}
)


def format_unicode_range(codepoints: set[int] | list[int]) -> str:
    """Format sorted codepoints as a compact CSS unicode-range descriptor."""
    pts = sorted(set(codepoints))
    if not pts:
        return ""
    ranges: list[str] = []
    start = prev = pts[0]
    for cp in pts[1:]:
        if cp == prev + 1:
            prev = cp
        else:
            ranges.append(f"U+{start:04X}" if start == prev else f"U+{start:04X}-{prev:04X}")
            start = prev = cp
    ranges.append(f"U+{start:04X}" if start == prev else f"U+{start:04X}-{prev:04X}")
    return ", ".join(ranges)


def build_subset(
    source_ttf: Path = SOURCE_TTF,
    license_txt: Path = LICENSE_TXT,
    output_woff2: Path = OUTPUT_WOFF2,
    mirror_woff2: Path | None = MIRROR_WOFF2,
) -> dict[str, object]:
    from fontTools.subset import Options, Subsetter
    from fontTools.ttLib import TTFont

    orig = TTFont(source_ttf)
    orig_cmap = set(orig.getBestCmap())
    subset_cps = sorted(TARGET_CODEPOINTS & orig_cmap)
    fallback_cps = sorted(orig_cmap - set(subset_cps))

    # Preserve TrueType hinting (pixel-identical rendering), all OpenType GPOS
    # kerning & GSUB ligatures/features, and vertical metrics; drop legacy kern
    # (redundant with GPOS in modern browsers) and unused bitmap/signature tables.
    options = Options(
        layout_features=["*"],
        hinting=True,
        legacy_kern=False,
        glyph_names=False,
        drop_tables=["DSIG", "kern", "hdmx", "LTSH"],
        name_IDs=[0, 1, 2, 3, 4, 5, 6, 13, 14],
    )
    font = TTFont(source_ttf, recalcTimestamp=False)
    subsetter = Subsetter(options=options)
    subsetter.populate(unicodes=subset_cps)
    subsetter.subset(font)

    # Rename font family away from OFL Reserved Font Names while keeping
    # ParaType's copyright notice and the full SIL OFL 1.1 license text.
    license_text = license_txt.read_text(encoding="utf-8").strip()
    name_table = font["name"]
    name_table.names = []
    records = {
        0: "Copyright (c) 2010, ParaType Ltd. (http://www.paratype.com/public).",
        1: FAMILY_NAME,
        2: SUBFAMILY_NAME,
        3: f"{POSTSCRIPT_NAME}-1.000W-OFL-subset",
        4: FULL_NAME,
        5: "Version 1.000W OFL subset",
        6: POSTSCRIPT_NAME,
        13: license_text,
        14: "http://scripts.sil.org/OFL",
    }
    for name_id, value in records.items():
        if name_id in (1, 2, 3, 4, 6):
            for reserved in RESERVED_NAMES:
                assert reserved.lower() not in value.lower(), f"Reserved name {reserved!r} in nameID {name_id}"
        name_table.setName(value, name_id, 3, 1, 0x0409)

    # Verify vertical metrics stayed identical to source.
    assert font["head"].unitsPerEm == orig["head"].unitsPerEm
    assert (font["hhea"].ascent, font["hhea"].descent, font["hhea"].lineGap) == (
        orig["hhea"].ascent, orig["hhea"].descent, orig["hhea"].lineGap,
    )
    assert (
        font["OS/2"].sTypoAscender, font["OS/2"].sTypoDescender, font["OS/2"].sTypoLineGap,
        font["OS/2"].usWinAscent, font["OS/2"].usWinDescent,
    ) == (
        orig["OS/2"].sTypoAscender, orig["OS/2"].sTypoDescender, orig["OS/2"].sTypoLineGap,
        orig["OS/2"].usWinAscent, orig["OS/2"].usWinDescent,
    )

    font.flavor = "woff2"
    output_woff2.parent.mkdir(parents=True, exist_ok=True)
    font.save(output_woff2)
    data = output_woff2.read_bytes()
    if mirror_woff2 is not None:
        mirror_woff2.parent.mkdir(parents=True, exist_ok=True)
        mirror_woff2.write_bytes(data)

    version = hashlib.sha256(data).hexdigest()[:8]
    return {
        "bytes": len(data),
        "version": version,
        "glyphs": font["maxp"].numGlyphs,
        "subset_codepoints": len(subset_cps),
        "fallback_codepoints": len(fallback_cps),
        "subset_unicode_range": format_unicode_range(subset_cps),
        "fallback_unicode_range": format_unicode_range(fallback_cps),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=SOURCE_TTF)
    parser.add_argument("--license", type=Path, default=LICENSE_TXT)
    parser.add_argument("--output", type=Path, default=OUTPUT_WOFF2)
    parser.add_argument("--mirror", type=Path, default=MIRROR_WOFF2)
    args = parser.parse_args()

    info = build_subset(args.source, args.license, args.output, args.mirror)
    print(f"Wrote {args.output} ({info['bytes']:,} bytes, v={info['version']})")
    print(f"Glyphs: {info['glyphs']} | Subset codepoints: {info['subset_codepoints']} | Fallback codepoints: {info['fallback_codepoints']}")
    print("\nCSS @font-face declarations:\n")
    print(
        f'@font-face {{\n'
        f'  font-family: "{FAMILY_NAME}";\n'
        f'  src: url("{args.output.name}?v={info["version"]}") format("woff2");\n'
        f'  font-weight: 700;\n'
        f'  font-display: swap;\n'
        f'  unicode-range: {info["subset_unicode_range"]};\n'
        f'}}\n'
        f'@font-face {{\n'
        f'  font-family: "{FAMILY_NAME}";\n'
        f'  src: url("{args.source.name}") format("truetype");\n'
        f'  font-weight: 700;\n'
        f'  font-display: swap;\n'
        f'  unicode-range: {info["fallback_unicode_range"]};\n'
        f'}}'
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
