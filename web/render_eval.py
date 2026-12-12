"""Explore game-weighted forecast errors and calibration from the public release."""

from html import escape
from math import sqrt
import re

from .archive_charts import line_figure, season_figure
from .archive_forms import conferences, era_bounds, field, form, season_choices, select
from .render import _conference_slug, _fmt_num, _fmt_pct, _layout, sport_crumbs
from .render_conferences import _sortable_table
from .schema import REGULAR_WEEK_ENDS
from .spread_bands import ORIGINAL, release_bands

_VENUES = {"home": "Home favorite", "away": "Away favorite", "neutral": "Neutral site"}


def _stages(slug):
    early, mid = REGULAR_WEEK_ENDS[slug]
    return {
        "early": f"Early (weeks 0–{early})",
        "mid": f"Mid (weeks {early + 1}–{mid})",
        "late": f"Late (week {mid + 1} onward)",
        "postseason": "Postseason",
    }


def _rmse(mean_square):
    return sqrt(mean_square) if mean_square is not None else None


_MEASURES = {
    "games": "COALESCE(SUM(games),0)", "accuracy": "1.0*SUM(correct)/SUM(decisions)",
    "mae": "SUM(abs_err)/SUM(games)", "mse": "SUM(sq_err)/SUM(games)", "bias": "SUM(signed_err)/SUM(games)",
    "paired": "SUM(paired)", "market_mse": "SUM(market_sq_err)/SUM(paired)",
    "paired_mse": "SUM(paired_sq_err)/SUM(paired)",
    "decisions": "COALESCE(SUM(decisions),0)", "pick_ems": "COALESCE(SUM(pick_ems),0)",
    "wins": "SUM(wins)", "losses": "SUM(losses)", "pushes": "SUM(pushes)",
    "no_picks": "SUM(paired-wins-losses-pushes)",
    "correct": "SUM(correct)", "predicted": "SUM(expected_wins)/SUM(decisions)",
}
_ACCURACY = ("games", "accuracy", "mae", "mse", "bias")
_PAIRED = ("paired", "market_mse", "paired_mse")
_ROLLUPS = {
    "all": tuple(name for name in _MEASURES if name not in ("correct", "predicted")),
    "spread_bucket": _ACCURACY, "venue": _ACCURACY, "season_stage": _ACCURACY,
    "year": ("mse", *_PAIRED), "band": ("decisions", "correct", "predicted"),
}


def _statistics(con, where, args, *, by_game):
    # Conference membership and old spread ranges need individual games.
    # Read those observations only once across all six rollups.
    source = ("MATERIALIZED (SELECT * FROM eval_observations" if by_game
              else "NOT MATERIALIZED (SELECT * FROM eval_group_totals")

    def rollup(key, wanted):
        measures = ", ".join(f"{sql if name in wanted else 'NULL'} AS {name}" for name, sql in _MEASURES.items())
        if key == "all":
            return f"SELECT 'all' AS breakdown, NULL AS category, {measures} FROM selected"
        return (f"SELECT '{key}', {key}, {measures} FROM selected"
                + (" WHERE band>=0" if key == "band" else "") + f" GROUP BY {key}")

    rows = con.execute(f"WITH selected AS {source} WHERE {where}) "
                       + " UNION ALL ".join(rollup(key, wanted) for key, wanted in _ROLLUPS.items()), args).fetchall()
    groups = {key: {r["category"]: r for r in sorted((r for r in rows if r["breakdown"] == key),
                                                      key=lambda r: r["category"])}
              for key in _ROLLUPS if key != "all"}
    summary = next(r for r in rows if r["breakdown"] == "all")
    return (summary, groups["spread_bucket"], groups["venue"], groups["season_stage"], groups["year"],
            groups["band"])


def _scorecard(summary):
    s = summary
    metrics = [
        ("Games graded", f'{s["games"]:,}'),
        ("Straight-up accuracy", f'{_fmt_pct(s["accuracy"])} ({s["decisions"]:,} decisions)'),
        ("MAE", _fmt_num(s["mae"])),
        ("RMSE", _fmt_num(_rmse(s["mse"]))),
        ("Bias", "—" if s["bias"] is None else f'{s["bias"]:+.2f}'),
    ]
    if s["paired"]:
        metrics += [
            ("Paired games", f'{s["paired"]:,}'),
            ("CORS vs. market ATS (W–L–P)", f'{s["wins"]:,}–{s["losses"]:,}–{s["pushes"]:,} · {s["no_picks"]:,} no picks'),
            ("Paired CORS RMSE", _fmt_num(_rmse(s["paired_mse"]))),
            ("Paired market RMSE", _fmt_num(_rmse(s["market_mse"]))),
        ]
    cards = "".join(f"<div><dt>{name}</dt><dd>{value}</dd></div>" for name, value in metrics)
    ties = s["games"] - s["decisions"] - s["pick_ems"]
    return ('<section id="scorecard"><h2>Summary scorecard</h2>'
            f'<dl class="metrics conference-summary">{cards}</dl>'
            f'<p>Margin errors are in points. Positive bias means CORS overestimated the home margin. '
            f'Winner accuracy and calibration exclude {s["pick_ems"]:,} pick’ems and {ties:,} tied favorite games.</p></section>')


def _breakdown(heading, column, categories, values):
    rows = []
    for key, label in categories.items():
        r = values.get(key)
        cells = ([f'{r["games"]:,}', _fmt_pct(r["accuracy"]), _fmt_num(r["mae"]), _fmt_num(_rmse(r["mse"]))]
                 if r else ["0", "—", "—", "—"])
        rows.append(f'<tr><th scope="row">{escape(label)}</th>'
                    + "".join(f'<td class="num">{v}</td>' for v in cells) + "</tr>")
    return f"<h2>{heading}</h2>" + _sortable_table(heading, [column, "Games", "Straight-up", "MAE", "RMSE"], rows)


def _calibration(bins):
    rows, points = [], []
    for band in range(10):
        low = 50 + 5 * band
        r = bins.get(band)
        n = r["decisions"] if r else 0
        wins = r["correct"] if r else 0
        predicted = r["predicted"] if r else None
        observed = wins / n if n else None
        if n:
            points.append([(100 * predicted, 100 * observed)])
        rows.append(f'<tr><th scope="row">{low}–{low + 5}%</th><td>{n:,}</td><td>{wins:,}</td>'
                    f'<td>{_fmt_pct(predicted)}</td><td>{_fmt_pct(observed)}</td></tr>')
    title = "Favorite win probability calibration"
    figure = line_figure(title, "Mean predicted win probability", "Observed favorite win rate", {
        "Observed": points, "Perfect calibration": [[(50, 50), (100, 100)]],
    }, range(50, 101, 10), range(0, 101, 25), percent=True)
    table = _sortable_table(title, ["Probability band", "Decisions", "Favorite wins", "Mean predicted", "Observed wins"], rows)
    return (f'<section id="calibration"><h2>{title}</h2>{figure}'
            f'<details><summary>Calibration data by probability band</summary>{table}</details></section>')


def render_eval(con, slug, query):
    sport = con.execute("SELECT sport_id,name FROM sports WHERE slug=?", (slug,)).fetchone()
    if not sport:
        return None
    sid = sport["sport_id"]
    confs, stages = conferences(con, sid), _stages(slug)
    era, season = query.get("era", "").strip(), query.get("season", "all")
    conf = _conference_slug(query.get("conference", "all"))
    venue, stage, bucket = (query.get(k, "all") for k in ("venue", "week_range", "bucket"))
    bands = release_bands(con, slug)
    labels = {b.key: b.key.replace("-", "–") for b in bands}
    if bucket.endswith(" "):  # A literal + in a hand-written URL is decoded as a space.
        bucket = bucket[:-1] + "+"
    where, args = ["sport_id=?"], [sid]
    if era and era != "all":
        where.append("year BETWEEN ? AND ?")
        args.extend(era_bounds(era) or (1, 0))
    if season != "all":
        where.append("year=?")
        args.append(int(season) if re.fullmatch(r"[0-9]{4}", season) else None)
    if conf != "all":
        where.append("(home_conf=? OR away_conf=?)")
        args.extend([confs.get(conf)] * 2)
    for key, expression, choices in ((venue, "venue", _VENUES), (stage, "season_stage", stages)):
        if key != "all":
            where.append(f"({expression})=?")
            args.append(key if key in choices else None)
    # Old bookmarks can cut across new bands (e.g. basketball 3–7).
    # Filter the original margins instead of rounding to a nearby band.
    saved = next((b for b in ORIGINAL if b.key == bucket and bucket not in labels), None)
    choices = labels.copy()
    if saved:
        choices[bucket] = f"{bucket.replace('-', '–')} (original range)"
        where.append("abs_spread>=?")
        args.append(saved.lower)
        if saved.upper is not None:
            where.append("abs_spread<?")
            args.append(saved.upper)
    elif bucket != "all":
        where.append("spread_bucket=?")
        args.append(bucket if bucket in labels else None)
    controls = [
        field("era", "Era (e.g. 2014–2025)", era),
        select("season", "Season", [("all", "All seasons"), *season_choices(con, sid, ranked_only=False)], season),
        select("conference", "Conference", [("all", "All conferences"), *confs.items()], conf),
        select("venue", "Venue", [("all", "All venues"), *_VENUES.items()], venue),
        select("bucket", "Absolute spread", [("all", "All spreads"), *choices.items()], bucket),
        select("week_range", "Season stage", [("all", "All weeks"), *stages.items()], stage),
    ]
    summary, buckets, venues, weeks, seasons, bins = _statistics(
        con, " AND ".join(where), args, by_game=conf != "all" or saved is not None
    )
    body = [
        f"<h1>Model-evaluation explorer</h1><p>{escape(sport['name'])} · Completed games with an archived pregame spread.</p>",
        form(f"/{slug}/performance/explore", controls, "Evaluate games"),
        _scorecard(summary),
    ]
    if summary["games"]:
        if saved:
            body.append("<p>This link uses an earlier spread range. The breakdown below includes "
                        "only games in the selected range.</p>")
        if slug == "cfb" and not summary["paired"]:
            body.append("<p>No archived market lines match these games.</p>")
        body.extend([
            _breakdown("Breakdown by spread bucket", "Absolute spread", labels, buckets),
            f"<p>Each range includes its lower bound. A spread of {bands[-1].lower} points "
            f"falls in {bands[-1].key}.</p>",
            _breakdown("Breakdown by venue", "Favorite’s venue", {**_VENUES, "pick_em": "Non-neutral pick’em"}, venues),
            _breakdown("Breakdown by season stage", "Stage", stages, weeks),
            _calibration(bins),
        ])
        histories = {"CORS": {y: _rmse(r["mse"]) for y, r in seasons.items()}}
        if summary["paired"]:
            for name, metric in (("CORS (paired)", "paired_mse"), ("Market (paired)", "market_mse")):
                histories[name] = {y: _rmse(r[metric]) for y, r in seasons.items() if r["paired"]}
        body.append('<section id="rmse"><h2>Season-by-season RMSE</h2>'
                    + season_figure("Season-by-season RMSE", "RMSE (points)", histories) + "</section>")
    else:
        body.append("<p>No graded games match these filters.</p>")
    # Era, season, conference, venue, week range and spread bucket are filters on one explorer.
    return _layout(con, f"Model-evaluation explorer | {sport['name']} | SportsRank", "".join(body), sport_slug=slug,
                   related_nav=[(f"/{slug}/performance", "Season performance reports")],
                   canonical_path=f"/{slug}/performance/explore",
                   description=(f"Explore CORS {sport['name'].lower()} forecast accuracy by era, season, conference, "
                                "venue, week and spread size: winner accuracy, RMSE and market comparisons."),
                   breadcrumbs=sport_crumbs(slug, (f"/{slug}/performance", "Model performance"),
                                            (f"/{slug}/performance/explore", "Explorer")))
