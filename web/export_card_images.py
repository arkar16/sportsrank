"""Prepare each logo and each scored label once for all archive forecast previews."""
from io import BytesIO
import zlib

from PIL import Image

from excitement_grades import letter_grade
from spread_preview import draw_preview
from .card_image import ICON_SIZE, MARK_HEIGHT


def _scanlines(image, top, bottom):
    pixels = image.crop((0, top, ICON_SIZE, bottom)).tobytes()
    stride = ICON_SIZE * 4  # RGBA, eight bits per channel
    return zlib.compress(b"".join(b"\0" + pixels[i:i + stride] for i in range(0, len(pixels), stride)))


def _png(image):
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def build_card_previews(db, assets):
    # Cache the distinct artwork and scores independently of card eligibility.
    # A final, early game or provisional forecast may have no issued handicap.
    for path, scored, unscored in db.execute("""
        SELECT m.mark_path, max(g.bev IS NOT NULL), max(g.bev IS NULL) FROM games g
        JOIN seasons sn USING(season_id) JOIN school_marks m
          ON m.sport_id=sn.sport_id AND m.school_name=g.home_school
        GROUP BY m.mark_path
    """):
        source = (assets / path.lstrip("/")).resolve()
        if not source.is_relative_to(assets) or not source.is_file():
            continue
        with Image.open(source) as original:
            mark = original.convert("RGBA")
        plain = _png(draw_preview(mark.copy(), None, None)) if unscored else None
        header = _scanlines(draw_preview(mark, "0.0", "F"), 0, MARK_HEIGHT) if scored else None
        db.execute("INSERT INTO card_preview_marks VALUES (?,?,?)", (path, header, plain))

    transparent = Image.new("RGBA", (1, 1))
    for sport, score in db.execute("""
        SELECT DISTINCT s.slug,printf('%.1f',g.bev) FROM games g JOIN seasons USING(season_id)
        JOIN sports s USING(sport_id) WHERE g.bev IS NOT NULL
    """):
        grade = letter_grade(sport, "BEV", score)
        footer = draw_preview(transparent, score, grade)
        plain = _png(draw_preview(None, score, grade))
        db.execute("INSERT INTO card_preview_scores VALUES (?,?,?,?)",
                   (sport, score, _scanlines(footer, MARK_HEIGHT, ICON_SIZE), plain))
