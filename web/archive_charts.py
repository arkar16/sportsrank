"""Accessible inline charts for archive comparisons, with gaps between missing seasons."""

from html import escape
from itertools import groupby
from math import ceil, floor

from .render_conferences import _sortable_table

# Series colours are the --series-N custom properties in record-book.css.
_STYLES = (
    ("series-1", "none", "solid"),
    ("series-2", "8 4", "dashed"),
    ("series-3", "2 3", "dotted"),
    ("series-4", "9 3 2 3", "dash-dot"),
    ("series-5", "14 4", "long dash"),
)


def line_figure(title, x_label, y_label, series, x_ticks, y_ticks, *, percent=False):
    """Plot named series of contiguous segments. A one-point segment is a dot."""
    def position(value, ticks, first, last):
        span = ticks[-1] - ticks[0]
        return first + (last - first) * (value - ticks[0]) / span if span else (first + last) / 2

    def tick(value):
        return f"{value:g}%" if percent else f"{value:g}"

    svg = [
        '<figure class="rank-trend"><svg width="680" viewBox="0 0 680 228" '
        f'style="max-width:100%;height:auto" role="img" aria-label="{escape(title)}">'
        f'<title>{escape(title)}</title><desc>{escape(y_label)} by {escape(x_label)}. '
        'Values follow in the data table.</desc>'
    ]
    for value in y_ticks:
        y = position(value, y_ticks, 180, 30)
        svg.append(f'<path class="chart-grid" d="M52 {y:.1f} H648" stroke="#cfcbbb"/>'
                   f'<text x="46" y="{y + 4:.1f}" text-anchor="end">{tick(value)}</text>')
    svg.append('<path d="M52 30 V180 H648" stroke="currentColor" fill="none"/>')
    for value in x_ticks:
        x = position(value, x_ticks, 52, 648)
        svg.append(f'<text x="{x:.1f}" y="199" text-anchor="middle">{tick(value)}</text>')
    svg.append(f'<text x="52" y="18">{escape(y_label)}</text>'
               f'<text x="350" y="220" text-anchor="middle">{escape(x_label)}</text>')

    legend = []
    for (name, segments), (series_class, dash, style) in zip(series.items(), _STYLES):
        svg.append(f'<g class="{series_class}"><title>{escape(name)}</title>')
        for segment in segments:
            points = [(position(x, x_ticks, 52, 648), position(y, y_ticks, 180, 30)) for x, y in segment]
            if len(points) == 1:
                x, y = points[0]
                svg.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.5" fill="currentColor"/>')
            elif points:
                coords = " ".join(f"{x:.1f},{y:.1f}" for x, y in points)
                svg.append(f'<polyline points="{coords}" stroke="currentColor" stroke-dasharray="{dash}" '
                           'stroke-width="2.5" fill="none"/>')
        svg.append("</g>")
        mark = style if any(len(s) > 1 for s in segments) else "points"
        if not segments:
            mark = "no observations"
        legend.append(f'<span class="{series_class}">{escape(name)} ({mark})</span>')
    svg.append(f'</svg><figcaption>{" · ".join(legend)}</figcaption></figure>')
    return "".join(svg)


def season_figure(title, measure, histories):
    """Render annual series and a table from the same unrounded observations."""
    years = sorted({year for history in histories.values() for year in history})
    if not years:
        return "<p>No seasons have observations for this selection.</p>"
    values = [v for history in histories.values() for v in history.values()]
    low, high = floor(min(values)), ceil(max(values))
    if low == high:
        low, high = low - 1, high + 1
    series = {}
    for name, history in histories.items():
        runs = groupby(enumerate(sorted(history)), key=lambda item: item[1] - item[0])
        series[name] = [[(year, history[year]) for _, year in group] for _, group in runs]
    x_ticks = sorted({years[0], (years[0] + years[-1]) // 2, years[-1]})
    figure = line_figure(title, "Season", measure, series, x_ticks, [low, (low + high) / 2, high])
    rows = []
    for year in years:
        cells = [f'{h[year]:.2f}' if year in h else "—" for h in histories.values()]
        rows.append(f'<tr><th scope="row">{year}</th>' + "".join(f'<td class="num">{v}</td>' for v in cells) + "</tr>")
    table = _sortable_table(title, ["Season", *histories], rows)
    return figure + f"<details><summary>{escape(measure)} by season</summary>{table}</details>"
