"""Public release notes, newest first. Each bullet is a trusted HTML fragment."""

from datetime import date
from html import escape

from .render import _layout


UPDATES = (
    (date(2026, 12, 24), "Old Money", (
        'See how much of each football team’s CORS rating is left from the preseason and how much it has earned, on '
        '<a href="/cfb/old-money">Old Money</a>.',
        "Football team pages chart preseason points fading week by week as results come in.",
    )),
    (date(2026, 12, 24), "Six Degrees of Victory", (
        'Trace the shortest chain of wins between two <a href="/cfb/victory-chain">football</a> or '
        '<a href="/cbb/victory-chain">basketball</a> teams in either direction.',
        "See how many wins it takes to reach the season’s CORS #1, with a score for every step.",
    )),
    (date(2026, 12, 24), "The Double", (
        'Compare college football and men’s basketball together by academic year on <a href="/double">The Double</a>, '
        "pairing each fall football season with the following basketball season by within-season CORS z-score.",
        "Browse the current academic year, all-time best and worst doubles, football-vs.-basketball school lean, "
        "and single-school career histories.",
        "Football and basketball team pages now cross-link directly to their sister program and Double history.",
    )),
    (date(2026, 12, 24), "Home-Field & Home-Court Advantage Atlas", (
        'Explore fortresses, road warriors and league home advantage over time in '
        '<a href="/cfb/home-advantage">football</a> and <a href="/cbb/home-advantage">basketball</a>.',
        "Compare CORS per-arena home-court ratings against each basketball season’s Division I average, "
        "or filter empirical home and road splits by season, era, conference and team.",
        "Program history pages now summarize career home, away and neutral records alongside spread-adjusted residuals, "
        "and basketball team-season pages show each arena’s home-court rating and rank.",
    )),
    (date(2026, 12, 24), "How It Aged", (
        "See which wins looked better or worse by season’s end, judged by what the beaten team did next, in "
        '<a href="/cfb/how-it-aged">football</a> and <a href="/cbb/how-it-aged">basketball</a>.',
        "Compare teams and seasons by how well their wins aged. Game recaps show where the losing team ended up.",
    )),
    (date(2026, 12, 24), "Chaos Index", (
        "Find the wildest weeks and seasons on the Chaos Index, in "
        '<a href="/cfb/chaos">football</a> and <a href="/cbb/chaos">basketball</a>.',
        "Each score compares a week’s results with the CORS win chances from before the games. "
        "Open any week to see its upsets.",
        "Switch to ranked favorites to count only the games a CORS top-25 team was expected to win.",
    )),
    (date(2026, 12, 24), "Strength of Record and Schedule Swap", (
        'Compare CORS power rankings with what teams accomplished on the field in '
        '<a href="/cfb/resume">football</a> and <a href="/cbb/resume">basketball</a>.',
        'Swap two <a href="/cfb/schedule-swap">football</a> or <a href="/cbb/schedule-swap">basketball</a> '
        'schedules to see expected records and the chance of going unbeaten, even across eras.',
    )),
    (date(2026, 12, 24), "Moral Victories", (
        "See the losses that raised a team’s CORS rating and the wins that lowered it, in "
        '<a href="/cfb/moral-victories">football</a> and <a href="/cbb/moral-victories">basketball</a>.',
        "Compare every team’s record with its moral record, back to 1897 in football and 1949 in basketball.",
        "Find the teams with the most solid wins: a lot of victories, and few that lowered their rating.",
    )),
    (date(2026, 12, 24), "Rewrite History", (
        'Flip any football result and CORS replays the season on <a href="/cfb/rewrite-history">Rewrite History</a>.',
        "See every game since 1897 that decided who finished #1 in CORS.",
        "Bowls, conference title games and Army–Navy games from 2001 to 2007 now count as neutral-site games. "
        "Ratings from those seasons moved by less than a point, and no season’s #1 changed.",
    )),
    (date(2026, 12, 21), "NET movers, conference summaries and game-by-game WAB", (
        'Follow daily changes in Estimated NCAA WAB rank (Δ WAB) on the <a href="/cbb/net">Estimated NET</a> rankings, '
        'Bubble Watch and basketball team pages.',
        'See how upcoming games could move the Estimated NCAA WAB cut line on '
        '<a href="/cbb/bubble?view=net">Bubble Watch</a>.',
        "Basketball team schedules show the NET quadrant and Estimated NCAA WAB from each completed Division I game.",
        'Find the biggest daily <a href="/cbb/movers?metric=net">Estimated NET risers and fallers</a>, '
        'and compare <a href="/cbb/conferences">conferences</a> by Estimated NET.',
    )),
    (date(2026, 12, 20), "Estimated NET and NCAA WAB", (
        'Track daily movement (Δ NET), efficiency and team value ranks, Estimated NCAA WAB and quadrant records '
        'on the new <a href="/cbb/net">Estimated NET</a> rankings page.',
        '<a href="/cbb/bubble">Bubble Watch</a> shows Est. NET and Δ NET alongside CORS. '
        'Switch to <a href="/cbb/bubble?view=net">Estimated NET and NCAA WAB</a> for a separate cut line and NET quadrants.',
        'Basketball team pages show Estimated NET rank, daily movement, Estimated NCAA WAB and NET quadrants '
        'alongside the CORS résumé.',
    )),
    (date(2026, 12, 15), "Bowl games", (
        'See every <a href="/cfb/bowls">bowl and playoff game</a> with its CORS spread, win chance and BEV.',
        "Open the bowl list at the top of the football season schedule and spreads pages.",
    )),
    (date(2026, 12, 12), "Game recaps and team snapshots", (
        'Save a <a href="/cbb/teams">basketball team’s</a> ranking, record and tournament outlook as one image.',
        "Compare the final score with the pregame spread and see how each team’s CORS rating changed.",
        "On phones, recaps show pregame appeal (BEV) and game drama (AEV) on separate lines.",
        'Open recaps from the <a href="/cfb/games">football</a> and <a href="/cbb/games">basketball</a> impact tables.',
        'Find bowl and playoff spreads on the <a href="/cfb/2026/schedule#upcoming">football schedule</a> or either team’s page.',
    )),
    (date(2026, 12, 12), "Historical win rates", (
        'Compare favorites at similar spreads. <a href="/cfb/performance/explore">Football</a> and '
        '<a href="/cbb/performance/explore">basketball</a> now use separate point ranges.',
    )),
    (date(2026, 12, 12), "Team outlooks and Bubble Watch", (
        "Team pages now show projected records, win probabilities and recent ranking changes.",
        '<a href="/cbb/bubble">Bubble Watch</a> shows who could lose a bid and which results would help your team.',
    )),
    (date(2026, 12, 1), "Shareable spreads", (
        "Open a game card from a linked spread on a team schedule. Copy the link or save the image.",
    )),
)


def render_changelog(con):
    entries = []
    for day, title, changes in UPDATES:
        items = "".join(f"<li>{change}</li>" for change in changes)
        entries.append(
            f'<article><time datetime="{day.isoformat()}">{day:%B} {day.day}, {day.year}</time>'
            f'<div><h2>{escape(title)}</h2><ul>{items}</ul></div></article>'
        )
    return _layout(
        con, "Changelog | SportsRank", "<h1>Changelog</h1>" + "".join(entries),
        active="changelog", sport_slug="", body_class="record-book changelog",
        canonical_path="/changelog",
        description="New features and changes to SportsRank’s college football and basketball rankings, forecasts and game cards.",
    )
