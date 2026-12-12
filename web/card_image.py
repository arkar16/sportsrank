"""Serve compact card previews using the artwork and BEV labels prepared at export."""
import struct
import zlib

# Retain the compact Messages link treatment.
ICON_SIZE = 120
MARK_HEIGHT = 80


def _chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def preview_png(con, sport, mark_path, bev):
    mark = con.execute("SELECT top_rows, icon FROM card_preview_marks WHERE path=?", (mark_path,)).fetchone()
    score = con.execute("SELECT bottom_rows, icon FROM card_preview_scores WHERE sport=? AND score=?",
                        (sport, bev)).fetchone()
    if mark is None:
        return score["icon"] if score else None
    if score is None:
        return mark["icon"]
    if mark["top_rows"] is None:
        return score["icon"]
    # A PNG image contains one zlib stream of filtered scanlines, in top-to-bottom order.
    rows = zlib.decompress(mark["top_rows"]) + zlib.decompress(score["bottom_rows"])
    header = struct.pack(">2I5B", ICON_SIZE, ICON_SIZE, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", header) + _chunk(b"IDAT", zlib.compress(rows))
            + _chunk(b"IEND", b""))
