"""Public release notes, newest first. Each bullet is a trusted HTML fragment."""

from datetime import date
from html import escape

from .render import _layout


UPDATES = (
    (date(2026, 12, 26), "Rooting picks for every team", (
        'Every current football and men’s basketball team now has a rooting guide in its Season File and '
        'on <a href="/my-teams">My Teams</a>, even after playoff elimination.',
        'When there’s no bubble or title pick, see how another game could change your team’s CORS rank, '
        'rating or gap to a nearby team. Open Play the Slate for <a href="/cfb/slate">football</a> or '
        '<a href="/cbb/slate">basketball</a> to switch the winner and compare both outcomes.',
    )),
    (date(2026, 12, 26), "Season Wrapped conference title records", (
        'Corrected the “Against [conference] teams” record on <a href="/wrapped">Season Wrapped</a> pages '
        "so college football conference championship games are counted for both participants across seasons "
        "(for example, 2024 Georgia and 2024 Texas now both show 7–2 against SEC teams), while keeping bowl, "
        "College Football Playoff and NCAA tournament rematches excluded.",
    )),
    (date(2026, 12, 26), "Season Wrapped", (
        'Build a shareable <a href="/wrapped">Season Wrapped</a> retrospective for any college football or '
        "men’s basketball school and season — highlighting the season’s rank arc, defining win, toughest loss, "
        "most dramatic game, Season File receipts and Wire stories.",
        "Visitors with saved schools on My Teams get one-tap links on /wrapped, while anyone without saved "
        "teams can pick any school directly; every shared team-season link opens identically on any device "
        "with a saveable summary card.",
    )),
    (date(2026, 12, 26), "Shortest Path to #1", (
        'Added a dedicated <a href="/cfb/rewrite-history#shortest-path">Shortest Path to #1</a> finder to '
        "Rewrite History to find the fewest plausible flips (14-point margin or fewer, or any FBS game) "
        "needed to put any selected team first in CORS.",
        "Each result lists the flipped games that put your team on top, tells you whether it is the shortest "
        "path or whether a shorter one may exist, lets you cancel a search at any time and loads straight "
        "into the interactive lab.",
    )),
    (date(2026, 12, 26), "Cross-Era Bracket Builder", (
        'Pit historical teams from different seasons against one another in a 4-, 8- or 16-team bracket '
        'for <a href="/cfb/cross-era-bracket">college football</a> or '
        '<a href="/cbb/cross-era-bracket">men’s basketball</a>, starting from presets like Modern No. 1s, '
        "NCAA champions, All-time giants or the best seasons of any single school.",
        "Pick winners round by round through the championship with exact neutral-site CORS odds, edit "
        "any team-season or seed, clear or reset picks cleanly and share the exact bracket link or receipt image.",
    )),
    (date(2026, 12, 26), "Play the Slate", (
        'Pick winners on the upcoming schedule in <a href="/cfb/slate">college football</a> or '
        '<a href="/cbb/slate">men’s basketball</a> and watch hypothetical CORS rankings, standings, '
        "playoff advancement and Bubble Watch spots update side by side.",
        "Confirmed finals stay locked and official published ratings never change; choose expected, close "
        "or decisive winning margins and reset picks anytime.",
    )),
    (date(2026, 12, 26), "Hype vs. Reality", (
        'Compare pregame appeal (BEV) with actual game drama (AEV) on '
        '<a href="/excitement/hype-vs-reality">Hype vs. Reality</a> '
        '(<a href="/cfb/excitement/hype-vs-reality">football</a> · '
        '<a href="/cbb/excitement/hype-vs-reality">basketball</a>) to find the biggest disappointments '
        "and unexpected classics in the current season or across the full archive.",
        "Every table separates verified play-by-play games from estimated drama and pregame baselines "
        "and links directly to each game’s recap card and excitement log.",
    )),
    (date(2026, 12, 26), "My Teams", (
        'Follow up to 12 football and men’s basketball schools right from any team page or '
        '<a href="/my-teams">My Teams</a> without creating an account.',
        'Returning visitors see their followed schools on the homepage with current CORS rank, record, '
        'next game and who to root for, saved only on this device.',
    )),
    (date(2026, 12, 26), "Who Should I Root For?", (
        'Season Files highlight upcoming games that can change a team’s tournament or conference '
        'outlook, whom to root for and what changes '
        'if that team wins — linking directly to <a href="/cbb/bubble">Bubble Watch</a>, '
        'the <a href="/cfb/playoff">playoff bracket</a> or the conference race simulator.',
        'The <a href="/cfb/playoff">College Football Playoff simulator</a> now uses the verified 2026–27 '
        'semifinal bowl pairings (Fiesta/Cotton to the Sugar Bowl; Peach/Rose to the Orange Bowl).',
    )),
    (date(2026, 12, 26), "The Wire", (
        'Added <a href="/wire">The Wire</a> to surface notable daily stories across college football '
        'and men’s basketball — playoff and marquee matchups, Bubble Watch swings, major upsets, '
        'biggest movers and idle-week ripples — each linked directly to its supporting page.',
        "Featured the top daily stories from The Wire on the homepage and in the site Atom feed.",
    )),
    (date(2026, 12, 25), "Bracket picks stay in place", (
        'Pick winners in the <a href="/cfb/playoff">College Football Playoff</a> or '
        '<a href="/cbb/bracket">March Madness bracket</a> without jumping back to the odds table after each pick. '
        'Use View odds when you’re ready. Switching between odds models keeps your picks.',
        "Earlier rounds now mark wins required by a later pick. Clear that later pick to reopen the path.",
    )),
    (date(2026, 12, 25), "Older saved basketball tool links", (
        "Older saved men’s basketball links for head-to-head comparisons, hypothetical matchups, "
        "bracket picks, Bubble Watch and team filters now resolve cleanly to the matching schools.",
    )),
    (date(2026, 12, 24), "Historical basketball archive repair", (
        "Restored 1,342 missing pre-1997 men’s basketball team-seasons (including five NCAA champions: "
        "1950 City College of New York, 1952 Kansas, 1980 and 1986 Louisville, and 1988 Kansas) with "
        "verified historical conference affiliations.",
        "Marked 315 NCAA Tournament games from 2003 to 2007 as neutral-site games and removed 56 duplicate "
        "game records (updating 2013 Louisville to 35–5 and Duke to 30–6).",
        "Four finished seasons changed CORS #1: 1957 Kansas, 1960 Cincinnati, 1980 Louisville and 1983 Houston.",
    )),
    (date(2026, 12, 24), "Readable basketball team URLs and link-preview cards", (
        "Men’s basketball team pages now use readable school slugs (for example, /cbb/teams/illinois/2027) "
        "matching college football, with permanent single-hop redirects from the old numeric URLs.",
        "Pre-rendered 1200×630 newspaper-almanac link-preview cards now serve on team season pages, "
        "program histories and feature pages for rich social and search previews.",
    )),
    (date(2026, 12, 24), "The File on every team page", (
        "Every team season page now opens with a Season File giving one headline stat and verdict from each CORS feature, "
        "plus a one-tap shareable image card.",
        "Every team history page now opens with a Program History File covering peak ratings, career moral records, "
        "home and road profiles, chaos seasons, historical rivalries and cross-sport doubles.",
    )),
    (date(2026, 12, 24), "Playoff, conference simulator and bowl schedule updates", (
        'The <a href="/cfb/playoff">College Football Playoff simulator</a> and <a href="/cbb/bracket">March Madness bracket</a> '
        "now lock in confirmed fields and finished games so eliminated teams show 0.0% advancement odds.",
        'Multi-game projections in the playoff, bracket and <a href="/cfb/simulator">conference simulators</a> now default to '
        "One Season, One Team (each team carries a consistent strength across rounds while individual games keep their CORS odds), "
        "with a one-click toggle to compare independent odds.",
        'Decided titles in the <a href="/cfb/simulator">conference simulator</a> reflect final scores instead of continuing to simulate finished championships.',
        "The football rankings table now displays scheduled bowl and playoff opponents instead of Bye.",
    )),
    (date(2026, 12, 24), "Build Your Own CORS (Poll Mixer)", (
        'Adjust preseason memory, blowout caps, recency, home-field boost and FCS games right in your browser on '
        '<a href="/cfb/poll-mixer">Poll Mixer</a>, with one-tap presets and shareable links and images.',
    )),
    (date(2026, 12, 24), "Why Are They Above Us?, Rating’s Receipt and Couch Wins", (
        'Break down the exact preseason points and games separating any two football teams on '
        '<a href="/cfb/why-above">Why Are They Above Us?</a>, with a four-part Rating’s Receipt for each team.',
        'Track idle-week rating moves and conference-wide ripple effects on Couch Wins in '
        '<a href="/cfb/couch-wins">football</a> and <a href="/cbb/couch-wins">basketball</a>.',
    )),
    (date(2026, 12, 24), "Fluke or For Real, Cliché Court and Thank-You Cards", (
        'Compare season ratings with each program’s baseline and expected wins on Fluke or For Real in '
        '<a href="/cfb/fluke-or-real">football</a> and <a href="/cbb/fluke-or-real">basketball</a>.',
        'Put trap games, rivalries, bye weeks, letdowns, revenge games and “beat a team three times” on trial on '
        '<a href="/cliche-court">Cliché Court</a> (<a href="/cfb/cliche-court">football</a> · '
        '<a href="/cbb/cliche-court">basketball</a>).',
        'See which Cinderella upsets gave another school the biggest NCAA Tournament gift on '
        '<a href="/cbb/thank-you-cards">Send Them a Thank-You Card</a>.',
    )),
    (date(2026, 12, 24), "Title Audit and Dead Heat", (
        'Compare school-claimed college football national titles against CORS “best team” credits on '
        '<a href="/cfb/title-audit">Title Audit</a>.',
        'See how sure CORS is that #1 is really the best team, with calibrated rank ranges and pairwise odds on '
        '<a href="/cfb/dead-heat">Dead Heat</a>.',
    )),
    (date(2026, 12, 24), "Mobile navigation, share cards, feeds and methodology pages", (
        "Phones now get a compact single-row header with a collapsible menu, tighter homepage framing, sticky table columns "
        "and a spotlight ticker that keeps lopsided non-D1 blowouts behind marquee games.",
        "Added shareable receipt-card controls across the debate pages, "
        '<a href="/about">About</a>, <a href="/methodology">Methodology</a> and an Atom feed at <a href="/feed.xml">/feed.xml</a>. '
        "AI search crawlers (OAI-SearchBot, PerplexityBot and Claude-SearchBot) are now allowed in robots.txt for discovery, "
        "while training and bulk-scraping crawlers remain blocked.",
    )),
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
        'See which schools are best at football and men’s basketball in the same academic year on '
        '<a href="/double">The Double</a>.',
        "Each fall football season is paired with the basketball season that follows, and each is measured "
        "against the rest of its sport that year.",
        "Find the best and worst doubles of all time, and which schools lean toward football or basketball.",
        "Football and basketball team pages now link to each other.",
    )),
    (date(2026, 12, 24), "Home advantage", (
        'Find the toughest places to play and the best road teams in '
        '<a href="/cfb/home-advantage">football</a> and <a href="/cbb/home-advantage">basketball</a>.',
        "See what home advantage has been worth in each season, and compare every basketball arena’s "
        "CORS home-court rating with the Division I average.",
        "Team history pages show home, away and neutral records. "
        "Basketball team pages show the home court’s rating and rank.",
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
        'Compare CORS power rankings with what teams accomplished on the field on Power vs. Résumé in '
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
