"""Public About (/about) and CORS Methodology (/methodology) pages."""

from __future__ import annotations

from html import escape
import sqlite3

from .render import _layout, plural
from .schema import has_cbb_net, has_rating_sources

ABOUT_PATH = "/about"
METHODOLOGY_PATH = "/methodology"


def _archive_summary(con: sqlite3.Connection) -> dict[str, dict[str, int]]:
    """Read archive spans and counts per sport, degrading cleanly on minimal databases."""
    stats: dict[str, dict[str, int]] = {}
    rows = con.execute(
        """
        SELECT s.slug, s.sport_id, s.current_season,
               COUNT(sn.season_id) AS seasons,
               MIN(sn.year) AS first_year,
               MAX(sn.year) AS last_year
        FROM sports s
        LEFT JOIN seasons sn ON sn.sport_id = s.sport_id AND sn.is_ranked = 1
        WHERE s.slug IN ('cfb', 'cbb')
        GROUP BY s.sport_id
        """
    ).fetchall()
    for row in rows:
        programs = con.execute(
            "SELECT COUNT(*) FROM programs p WHERE p.sport_id = ? "
            "AND EXISTS (SELECT 1 FROM rankings r WHERE r.program_id = p.program_id)",
            (row["sport_id"],),
        ).fetchone()[0]
        stats[row["slug"]] = {
            "sport_id": int(row["sport_id"]),
            "seasons": int(row["seasons"] or 0),
            "first_year": int(row["first_year"] or 0),
            "last_year": int(row["last_year"] or 0),
            "current_season": int(row["current_season"] or 0),
            "programs": int(programs or 0),
        }
    return stats


def _span_text(info: dict[str, int]) -> str:
    if not info["seasons"]:
        return "archived seasons"
    if info["first_year"] == info["last_year"]:
        return f"{info['first_year']} ({plural(info['seasons'], 'season')})"
    return f"{info['first_year']}–{info['last_year']} ({plural(info['seasons'], 'season')})"


def render_about(con: sqlite3.Connection) -> str:
    """Render /about: plain-English overview of SportsRank, archives, and honest modeling notes."""
    stats = _archive_summary(con)
    cfb = stats.get("cfb")
    cbb = stats.get("cbb")

    metric_cards: list[tuple[str, str]] = []
    if cfb and cfb["seasons"]:
        metric_cards.append(("College football", _span_text(cfb)))
    if cbb and cbb["seasons"]:
        metric_cards.append(("Men’s basketball", _span_text(cbb)))
    total_programs = sum(info["programs"] for info in stats.values())
    if total_programs:
        metric_cards.append(("Programs indexed", f"{total_programs:,}"))
    metric_cards.append(("Model basis", "Score, date & venue only"))

    summary_dl = (
        '<dl class="metrics conference-summary">'
        + "".join(f"<div><dt>{escape(k)}</dt><dd>{escape(v)}</dd></div>" for k, v in metric_cards)
        + "</dl>"
    )

    cfb_line = (
        f'The <a href="/cfb">college football archive</a> tracks FBS ratings across {_span_text(cfb)}, '
        f"covering {plural(cfb['programs'], 'program')}."
        if cfb and cfb["seasons"]
        else 'The <a href="/cfb">college football archive</a> tracks FBS ratings, weekly checkpoints, schedules, and bowl forecasts.'
    )
    cbb_line = (
        f'The <a href="/cbb">men’s college basketball archive</a> tracks Division I ratings across {_span_text(cbb)}, '
        f"covering {plural(cbb['programs'], 'program')}."
        if cbb and cbb["seasons"]
        else 'The <a href="/cbb">men’s college basketball archive</a> tracks Division I ratings, weekly editions, and tournament brackets.'
    )
    cbb_net_note = (
        ' Basketball also publishes a separate <a href="/cbb/net">Estimated NET</a> companion table that incorporates '
        "efficiency and quadrant summaries where box-score data is available; CORS itself remains strictly score-only."
        if cbb and has_cbb_net(con)
        else ""
    )

    body = f"""<p class="edition">SportsRank · Reference</p>
<h1>About SportsRank</h1>
<p>SportsRank is an independent college sports record book and forecast archive for college football and men’s college basketball. Every rating, projected spread, win probability, and historical ledger on the site is powered by <strong>CORS</strong> (College Outcome Rating System).</p>
{summary_dl}

<section>
<h2>Who SportsRank is for</h2>
<p>SportsRank is built for fans, historians, writers, and analysts who want transparent, reproducible power ratings alongside a deep season-by-season archive. Whether you are checking this week’s neutral-site spreads, comparing conference strength across decades, testing a bracket, or asking which single game decided a season’s #1, the site puts the numbers and the receipts side by side.</p>
</section>

<section>
<h2>How the archives are organized</h2>
<ul>
<li><strong>Football &amp; basketball editions.</strong> {cfb_line} {cbb_line}</li>
<li><strong>Weekly checkpoints &amp; final tables.</strong> Each season records preseason priors, weekly updates, and closing ratings so you can see what CORS expected before games were played—not just with hindsight.</li>
<li><strong>Programs &amp; conferences.</strong> Every school has a multi-decade program history and individual season pages with game logs, spreads, and rating changes. Conference pages compare league strength, out-of-conference records, and title probabilities.</li>
<li><strong>Historical &amp; counterfactual tools.</strong> Beyond standard rankings, SportsRank includes <a href="/cfb/rewrite-history">Rewrite History</a>, the <a href="/cfb/chaos">Chaos Index</a>, <a href="/cfb/moral-victories">Moral Victories</a>, <a href="/cfb/resume">Power vs. Résumé</a>, <a href="/cfb/schedule-swap">Schedule Swap</a>, <a href="/cfb/how-it-aged">How It Aged</a>, <a href="/cfb/home-advantage">Home Advantage</a>, and cross-sport rankings on <a href="/double">The Double</a>.</li>
<li><strong>Public performance grading.</strong> Every forecast is graded against actual outcomes on the <a href="/cfb/performance">football</a> and <a href="/cbb/performance">basketball</a> performance pages so readers can verify accuracy and calibration directly.</li>
</ul>
</section>

<section>
<h2>Score-only modeling &amp; honest notes</h2>
<ul>
<li><strong>What CORS uses—and what it ignores.</strong> CORS reads game scores, dates, venues (home, away, or neutral), and division tiers. It does not use human polls, recruiting rankings, transfer-portal grades, injury reports, or betting markets as rating inputs.{cbb_net_note}</li>
<li><strong>What “CORS #1” means.</strong> Finishing #1 in CORS means holding the highest computer rating in that season’s closing table. It is not an official NCAA, CFP, or AP national championship.</li>
<li><strong>Corrections &amp; updates.</strong> Historical college sports schedules contain occasional venue or neutral-site errors, especially in earlier eras. When source records are corrected or site features change, updates are logged publicly on the <a href="/changelog">Changelog</a>.</li>
</ul>
</section>

<section>
<h2>Read more &amp; subscribe</h2>
<p>Read the full <a href="/methodology">CORS methodology guide</a> to see how ratings, carryover, margins, and win probabilities work, browse recent updates on the <a href="/changelog">Changelog</a>, or follow updates via the <a href="/feed.xml">combined Atom feed</a> (<a href="/feeds/cfb/weekly.xml">football weekly</a> · <a href="/feeds/cbb/weekly.xml">basketball weekly</a>).</p>
</section>"""

    related = [
        ("/methodology", "Methodology"),
        ("/changelog", "Changelog"),
        ("/cfb", "College football"),
        ("/cbb", "College basketball"),
        ("/feed.xml", "Atom feed"),
    ]
    return _layout(
        con,
        "About SportsRank | SportsRank",
        body,
        active="about",
        sport_slug="",
        body_class="record-book",
        canonical_path=ABOUT_PATH,
        description="What SportsRank is, how its college football and men’s basketball CORS archives are organized, and honest notes on score-only modeling.",
        related_nav=related,
        breadcrumbs=[("/", "SportsRank"), (ABOUT_PATH, "About")],
    )


def render_methodology(con: sqlite3.Connection) -> str:
    """Render /methodology: clear plain-English guide to CORS ratings, carryover, margins, and limits."""
    stats = _archive_summary(con)
    cfb = stats.get("cfb")
    has_old_money = bool(cfb and has_rating_sources(con, cfb["sport_id"]))
    old_money_link = (
        ' You can inspect how much of each football team’s current rating comes from preseason carryover vs. '
        'on-field results on <a href="/cfb/old-money">Old Money</a>.'
        if has_old_money
        else ""
    )

    metrics = [
        ("Rating scale", "Neutral-site points vs. average"),
        ("Football margin SD", "15.0 pts · Student-t (ν = 14)"),
        ("Basketball margin SD", "11.0 pts · Student-t (ν = 14)"),
        ("Within-week order", "100% order-invariant"),
    ]
    summary_dl = (
        '<dl class="metrics conference-summary">'
        + "".join(f"<div><dt>{escape(k)}</dt><dd>{escape(v)}</dd></div>" for k, v in metrics)
        + "</dl>"
    )

    body = f"""<p class="edition">CORS · Methodology</p>
<h1>How CORS works</h1>
<p><strong>CORS</strong> (College Outcome Rating System) is a score-only Bayesian state-space rating model for FBS college football and Division I men’s basketball. It estimates how strong each team is right now—and how much we should expect it to win or lose by on a neutral site—using only game scores, dates, venues, and division classifications.</p>
{summary_dl}

<section>
<h2>1. What a CORS rating means</h2>
<p>Ratings are centered around <strong>0.00</strong>, representing an average FBS football team or Division I basketball team in that season. A team rated <strong>+14.00</strong> is projected to beat an average team by 14 points on a neutral field or court, and to beat a <strong>+6.00</strong> team by 8 points on a neutral site. Negative ratings indicate teams below the division average.</p>
</section>

<section>
<h2>2. Preseason carryover &amp; weekly updates</h2>
<p>College teams do not start from scratch every fall, nor do they stay identical from year to year. CORS models each program with a two-timescale Kalman filter that tracks both a fast-moving recent component and a slower multi-year program baseline.</p>
<ul>
<li><strong>Offseason carryover.</strong> Between seasons, ratings regress modestly toward zero and uncertainty increases substantially. That keeps Week 1 forecasts anchored to real prior strength while allowing early results to move teams quickly once games are played.{old_money_link}</li>
<li><strong>In-season evolution.</strong> A small weekly innovation term allows teams to genuinely improve or fade over the course of a season rather than forcing a rigid season-long average.</li>
<li><strong>Order invariance within a week.</strong> Every game in a weekly batch is weighted from the pre-week state, so the order in which Saturday or weekly games are processed never changes the resulting ratings.</li>
<li><strong>Non-division opponents.</strong> Games against FCS, lower-division, or non-Division I opponents are connected through latent tier nodes rather than being dropped or treated as average division foes.</li>
</ul>
</section>

<section>
<h2>3. Home-field &amp; home-court advantage</h2>
<p>To project an actual game spread, CORS adds a venue adjustment to the neutral-site rating difference. Neutral-site games receive a zero adjustment.</p>
<ul>
<li><strong>College football.</strong> Uses an adaptive league-wide home-field advantage (anchored near 3 points and updated smoothly across seasons as home-field edge shifts over eras).</li>
<li><strong>Men’s basketball.</strong> Tracks a league-wide baseline plus individual arena home-court adjustments shrunk toward the Division I average so small-sample arenas do not produce extreme estimates.</li>
</ul>
<p>Explore historical venue shifts and arena ratings on <a href="/cfb/home-advantage">football</a> and <a href="/cbb/home-advantage">basketball</a> Home Advantage.</p>
</section>

<section>
<h2>4. Margin of victory &amp; Student-t outlier handling</h2>
<p>Scoring margin carries far more predictive information than wins and losses alone, but raw margins can be noisy when a blowout snowballs or a late turnover swings a score. Instead of an arbitrary hard cap, CORS uses heavy-tailed <strong>Student-t weighting (ν = 14 degrees of freedom)</strong> so extreme margin residuals are smoothly downweighted without discarding genuine dominance.</p>
<p>In college football, CORS also limits the margin credit awarded to FBS favorites in lopsided games against FCS opponents, preventing inflated ratings from running up the score in tier mismatches.</p>
</section>

<section>
<h2>5. Basketball’s mixed win + margin model</h2>
<p>In men’s basketball (CORS v1.1), observation precision blends scoring margin with binary win/loss evidence weighted smoothly by the pregame spread. Competitive matchups rely primarily on margin, while heavy expected mismatches shift weight toward the win/loss outcome so garbage-time runs in 25-point blowouts do not distort team strength.</p>
</section>

<section>
<h2>6. Spreads &amp; win probabilities</h2>
<p>For any matchup, the projected margin is <code>home_rating − away_rating + venue_adjustment</code> (shown as a negative handicap for the favored side). Projected margins convert to win probabilities using a variance-matched <strong>Student-t(14)</strong> cumulative distribution—calibrated with a 15.0-point margin standard deviation in college football and an 11.0-point standard deviation in men’s basketball.</p>
<p>Compare predicted win probabilities with observed historical outcomes on the <a href="/cfb/performance/explore">football</a> and <a href="/cbb/performance/explore">basketball</a> calibration explorers.</p>
</section>

<section>
<h2>7. Honest limitations</h2>
<ul>
<li><strong>No injury, roster, or coaching inputs.</strong> Because CORS is strictly score-only, it cannot know before kickoff that a starting quarterback is out, a star forward transferred, or a bowl team has major opt-outs. Those effects only enter once games are played.</li>
<li><strong>Early-season noise.</strong> Before conferences connect across schedules in September or November, ratings lean more heavily on preseason carryover and small samples of non-conference results.</li>
<li><strong>Historical record gaps.</strong> Nineteenth- and early-twentieth-century schedules occasionally lack exact neutral-site labels or complete opponent classifications.</li>
<li><strong>Power ratings vs. résumé.</strong> CORS measures estimated team strength, which can differ from win-loss résumé. To compare the two side by side, see <a href="/cfb/resume">football</a> and <a href="/cbb/resume">basketball</a> Power vs. Résumé.</li>
</ul>
</section>

<section>
<h2>Verification &amp; further reading</h2>
<ul>
<li><a href="/cfb/performance">College football model performance</a> &amp; <a href="/cfb/performance/explore">forecast error explorer</a></li>
<li><a href="/cbb/performance">Men’s basketball model performance</a> &amp; <a href="/cbb/performance/explore">forecast error explorer</a></li>
<li><a href="/cfb/rewrite-history/method">How Rewrite History replays seasons</a></li>
<li><a href="/about">About SportsRank</a> &amp; <a href="/changelog">Changelog</a></li>
</ul>
</section>"""

    related = [
        ("/about", "About"),
        ("/cfb/performance", "Football performance"),
        ("/cbb/performance", "Basketball performance"),
        ("/cfb/rewrite-history/method", "Rewrite History method"),
        ("/changelog", "Changelog"),
    ]
    return _layout(
        con,
        "CORS Methodology | SportsRank",
        body,
        active="methodology",
        sport_slug="",
        body_class="record-book",
        canonical_path=METHODOLOGY_PATH,
        description="Plain-English guide to SportsRank’s CORS rating model: preseason carryover, home advantage, Student-t margins, basketball weighting, and limitations.",
        related_nav=related,
        breadcrumbs=[("/", "SportsRank"), (METHODOLOGY_PATH, "Methodology")],
    )
