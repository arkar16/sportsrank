"""Absolute pregame spread ranges shared by the archive index and game cards."""
from typing import NamedTuple


class SpreadBand(NamedTuple):
    lower: int
    upper: int | None

    @property
    def key(self):
        return f"{self.lower}+" if self.upper is None else f"{self.lower}-{self.upper}"

    @property
    def phrase(self):
        if self.upper is None:
            return f"by {self.lower} points or more"
        if not self.lower:
            return f"by under {self.upper} points"
        return f"by {self.lower} to under {self.upper} points"


def _bands(*edges):
    return tuple(SpreadBand(lo, hi) for lo, hi in zip((0, *edges), (*edges, None), strict=True))


ORIGINAL = _bands(3, 7, 14)
BANDS = {
    "cfb": _bands(3, 7, 14, 21, 28, 35),
    "cbb": _bands(2, 5, 10, 15, 20, 25),
}


def release_bands(con, sport):
    # A v9 release has only pooled counts and no abs_spread in its observation view.
    old = con.execute("SELECT 1 FROM meta WHERE key='schema_version' AND value='sportsrank-web-db/v9'")
    return ORIGINAL if old.fetchone() else BANDS[sport]


def band_for(bands, spread):
    """Accept the absolute margin at its original precision, including exact thresholds."""
    return next(b for b in bands if b.upper is None or spread < b.upper)
