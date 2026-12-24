"""Compact, server-rendered trends and regular-season win totals."""

from html import escape
from math import fsum
import sqlite3
from urllib.parse import urlencode


def win_distribution(probabilities: list[float]) -> list[float]:
    """Index k is the chance of exactly k wins in the remaining independent games."""
    odds = [1.0]
    for p in probabilities:
        odds.append(0.0)
        for wins in range(len(odds) - 1, 0, -1):
            odds[wins] = odds[wins] * (1 - p) + odds[wins - 1] * p
        odds[0] *= 1 - p
    return odds


def _percentage(p: float) -> str:
    if 0 < p < .001:
        return "&lt;0.1%"
    if .999 < p < 1:
        return "&gt;99.9%"
    return f"{p:.1%}"


def _win_totals(sport: str, wins: int, probabilities: list[float]) -> str:
    odds = win_distribution(probabilities)
    peak = max(odds)
    milestone = 6 if sport == "cfb" else 20
    if wins < milestone <= wins + len(probabilities):
        chance = fsum(odds[milestone - wins:])
        highlight = f"{milestone}+ wins · {_percentage(chance)}"
    else:
        most_likely = wins + odds.index(peak)
        highlight = f"{most_likely} {'win' if most_likely == 1 else 'wins'} · {_percentage(peak)}"

    # Combine only the extreme tails, keeping every outcome in the displayed mass.
    lo, hi = 0, len(odds) - 1
    while fsum(odds[:lo + 1]) < .001:
        lo += 1
    while fsum(odds[hi:]) < .001:
        hi -= 1
    bars = []
    if lo:
        bars.append(_bar(f"≤ {wins + lo - 1}", fsum(odds[:lo]), peak))
    for i in range(lo, hi + 1):
        bars.append(_bar(str(wins + i), odds[i], peak))
    if hi < len(odds) - 1:
        bars.append(_bar(f"≥ {wins + hi + 1}", fsum(odds[hi + 1:]), peak))
    return (
        '<details class="win-totals"><summary>Win totals'
        f'<strong>{highlight}</strong></summary>'
        '<p>Regular-season wins · Each remaining game uses its current win chance independently.</p>'
        f'<ol>{"".join(bars)}</ol></details>'
    )


def _bar(label: str, chance: float, peak: float) -> str:
    return (
        f'<li><span>{label}</span><span aria-hidden="true"><i style="width:{chance / peak:.3%}"></i></span>'
        f'<span>{_percentage(chance)}</span></li>'
    )


def _trend(checkpoints: list[sqlite3.Row], key: str, label: str) -> str:
    prefix = "#" if key == "rank" else ""
    points = [cp for cp in checkpoints if cp[key] is not None]
    if not points:
        return ""
    latest = escape(str(points[-1][key]))
    chart = ""
    if len(points) >= 2:
        # Better rankings and higher ratings both move up. Leave a flat series centered.
        values = [float(cp[key]) * (-1 if key == "rank" else 1) for cp in points]
        low, high = min(values), max(values)
        coords = []
        for i, value in enumerate(values):
            x = 4 + 152 * i / (len(values) - 1)
            y = 22 if high == low else 39 - 34 * (value - low) / (high - low)
            coords.append(f"{x:.1f},{y:.1f}")
        description = ", ".join(f'{cp["label"]} {prefix}{cp[key]}' for cp in points)
        chart = (
            f'<svg viewBox="0 0 160 44" role="img" aria-label="{label} by update: {escape(description)}">'
            f'<polyline fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round" '
            f'points="{" ".join(coords)}"/>'
            f'<circle cx="156" cy="{y:.1f}" r="3.5" fill="currentColor"/></svg>'
            f'<small>{escape(points[0]["label"])} {prefix}{escape(str(points[0][key]))}</small>'
        )
    return f'<div class="trend-{key}">{label}<strong>{prefix}{latest}</strong>{chart}</div>'


def season_snapshot(sport: str, year: int, school: str, checkpoints: list[sqlite3.Row],
                    wins: int | None, probabilities: list[float], projected: str) -> str:
    current = checkpoints[-1]
    totals = _win_totals(sport, wins, probabilities) if wins is not None and probabilities else ""
    matchup = escape(urlencode({"a": school, "year_a": year}))
    swap = escape(urlencode({"team": school, "year": year}))
    impact = escape(urlencode({"team": school, "season": year}))
    return (
        '<section class="season-snapshot" aria-label="Season snapshot">'
        '<div class="season-stats">'
        f'{_trend(checkpoints, "rank", "Rank")}{_trend(checkpoints, "rating", "CORS")}'
        f'<div>Record<strong>{escape(current["record_text"] or "—")}</strong>{projected}</div>'
        f'</div>{totals}'
        f'<p><a href="/{sport}/matchup?{matchup}">Matchup</a> · '
        f'<a href="/{sport}/schedule-swap?{swap}">Schedule Swap</a> · '
        f'<a href="/{sport}/games?{impact}">Game impact</a> · '
        f'<a href="/{sport}/simulator">Conference simulator</a></p></section>'
    )
