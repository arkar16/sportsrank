"""Checkpoint comparisons and movement cells shared by both ranking publishers."""

from collections.abc import Iterable
from decimal import Decimal, ROUND_HALF_EVEN
from html import escape


_CENT = Decimal("0.01")
_ZERO = Decimal("0.00")


def _is_preseason(sport: str, code: str) -> bool:
    return code == "PRESEASON" or (sport == "cbb" and code == "W0")


def _is_week(code: str) -> bool:
    return code.startswith("W") and code[1:].isdigit()


def baseline_checkpoint(sport: str, code: str, checkpoints: Iterable[str]) -> str | None:
    """Select the comparison checkpoint from codes in season order."""
    if _is_preseason(sport, code):
        return None

    earlier = []
    for checkpoint in checkpoints:
        if checkpoint == code:
            break
        if checkpoint == "PRESEASON" or _is_week(checkpoint):
            earlier.append(checkpoint)
    else:
        return None

    if code == "W0":
        return "PRESEASON" if "PRESEASON" in earlier else None
    if code == "FINAL":
        preseason = "W0" if sport == "cbb" else "PRESEASON"
        return preseason if preseason in earlier else next(iter(earlier), None)
    if sport == "cbb" and code == "LIVE":
        return next((checkpoint for checkpoint in reversed(earlier) if _is_week(checkpoint)), None)
    return earlier[-1] if earlier else None


def cbb_pregame_checkpoint(code: str, checkpoints: Iterable[str], result_week: int | None) -> str | None:
    """Select the latest weekly checkpoint at or before `result_week` preceding `code`."""
    if result_week is None:
        return None
    earlier = []
    for checkpoint in checkpoints:
        if checkpoint == code:
            break
        if _is_week(checkpoint) and int(checkpoint[1:]) <= result_week:
            earlier.append(checkpoint)
    else:
        return None
    return earlier[-1] if earlier else None


def checkpoint_label(sport: str, code: str) -> str:
    if _is_preseason(sport, code):
        return "Preseason"
    if _is_week(code):
        return f"Week {int(code[1:])}"
    return code.title()


def comparison_note(sport: str, code: str, baseline: str | None) -> str:
    if baseline is None:
        return "" if _is_preseason(sport, code) else "Earlier rankings are unavailable."
    label = checkpoint_label(sport, baseline)
    if code == "FINAL" and not _is_preseason(sport, baseline):
        return f"Change since {label}, the first archived ranking."
    return f"Change since {label}."


def _round_rating(rating: Decimal) -> Decimal:
    rounded = rating.quantize(_CENT, rounding=ROUND_HALF_EVEN)
    return _ZERO if rounded == 0 else rounded


def format_rating(rating: Decimal | str) -> str:
    return f"{_round_rating(Decimal(str(rating))):.2f}"


def rank_change(current_rank: int, prior_rank: int | None) -> tuple[str, str, str]:
    if prior_rank is None:
        return "—", "", ""
    change = int(prior_rank) - int(current_rank)
    if change == 0:
        return "0", "0", ""
    return f"{change:+d}", str(change), " rise" if change > 0 else " fall"


def delta_cors(current_rating: Decimal | str, prior_rating: Decimal | str | None) -> tuple[str, str, str]:
    if prior_rating is None:
        return "—", "", ""
    change = _round_rating(Decimal(str(current_rating)) - Decimal(str(prior_rating)))
    if change == 0:
        return "0.00", "0.00", ""
    return f"{change:+.2f}", f"{change:.2f}", " rise" if change > 0 else " fall"


def rank_th(has_rows: bool) -> str:
    sort = ' aria-sort="ascending"' if has_rows else ""
    return f'<th scope="col" class="num"{sort}>Rank</th>'


def rank_change_th(baseline_label: str | None = None, *, home: bool = False) -> str:
    classes = "num rank-change" if home else "num"
    prior = f"<small>vs {escape(baseline_label)}</small>" if home and baseline_label else ""
    return f'<th scope="col" class="{classes}" data-sort-field="rank change">Rank change{prior}</th>'


def delta_cors_th(baseline_label: str | None = None, *, home: bool = False) -> str:
    classes = "num rank-change delta-cors" if home else "num delta-cors"
    label = "Δ CORS, change in CORS rating"
    prior = ""
    if home and baseline_label:
        label += f" vs {baseline_label}"
        prior = f"<small>vs {escape(baseline_label)}</small>"
    return (
        f'<th scope="col" class="{classes}" data-sort-field="delta cors" aria-label="{escape(label)}">'
        f'<abbr title="Change in CORS rating">Δ CORS</abbr>{prior}</th>'
    )


def movement_td(text: str, sort_value: str, extra_class: str) -> str:
    return f'<td class="num{extra_class}" data-sort-value="{escape(sort_value)}">{escape(text)}</td>'
