"""Men's NCAA tournament format by tournament year."""

from dataclasses import dataclass


@dataclass(frozen=True)
class BasketballFormat:
    field_size: int
    opening_round: str

    @property
    def play_in_games(self) -> int:
        return self.field_size - 64

    @property
    def rounds(self) -> tuple[str, ...]:
        return (self.opening_round, "Round of 64", "R32", "Sweet 16", "Elite 8", "Final Four", "Title Game")


def basketball_format(year: int) -> BasketballFormat:
    return BasketballFormat(76, "Opening Round") if year >= 2027 else BasketballFormat(68, "First Four")


def basketball_bracket_link(year: int) -> str:
    size = basketball_format(year).field_size
    return f'<a href="/cbb/bracket">{year} March Madness bracket simulator ({size}-team field)</a>'
