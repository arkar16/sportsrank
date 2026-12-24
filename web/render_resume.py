"""Power vs. Résumé standings, record books and two-way schedule swaps."""

from html import escape
from urllib.parse import quote, urlencode

from .archive_forms import era_bounds, field, form, program_list, season_choices, select
from .legacy import PUBLIC_ORIGIN
from .render import _conference_slug, _layout, sport_crumbs
from .share_card import feature_card_head_html, share_card_controls
from .render_matchup import matchup_team
from .render_moral import _panel, _table, _team
from .resume_index import swap_schedule
from .season_snapshot import _bar, _percentage
from .team_sheets import format_wab

_TEAMS = """
    SELECT r.*,s.label,p.slug,p.canonical_name,p.mark_path,r.cors_rank-r.sor_rank AS delta
    FROM team_resume_seasons r JOIN seasons s USING(sport_id,year) JOIN programs p USING(program_id)
    WHERE r.sport_id=?
"""
_CUTLINE = {"cfb": "#12 CFP cutline", "cbb": "#45 bubble"}
_WAB = {"cfb": "Wins Above Cutline", "cbb": "WAB"}
_SECOND = {"cfb": "vs. avg. FBS", "cbb": "vs. #1 seed"}


def _has_index(con, table):
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None


def resume_link(con, sport, slug, program_id, year):
    """The team-season page also serves releases built before these indexes."""
    if not _has_index(con, "team_resume_seasons"):
        return None
    row = con.execute(
        "SELECT sor_rank FROM team_resume_seasons JOIN sports USING(sport_id) "
        "WHERE slug=? AND program_id=? AND year=?", (sport, program_id, year),
    ).fetchone()
    if row:
        return f"/{sport}/resume?season={year}#team-{quote(slug)}", f"Strength of Record #{row[0]}"
    return None


def _record(r):
    return f'{r["wins"]}–{r["losses"]}' + (f'–{r["ties"]}' if r["ties"] else "")


def _expected(wins, games):
    return f"{wins:.2f}–{games - wins:.2f}"


def _signed(value):
    return format_wab(value).replace("-", "−")


def _chance(p):
    # Preserve distinctions among very unlikely undefeated basketball seasons.
    if 0 < p < .001:
        return f"1 in {1 / p:,.0f}"
    return _percentage(p)


def _swap_url(slug, team, owner):
    return f"/{slug}/schedule-swap?" + escape(urlencode({
        "team": team["slug"], "year": team["year"], "schedule": owner["slug"], "schedule_year": owner["year"],
    }))


def _gap(r):
    value = r["delta"]
    style = " rise" if value > 0 else " fall" if value < 0 else ""
    text = f"{value:+d}".replace("-", "−") if value else "0"
    return f'<td class="num{style}"><strong>{text}</strong></td>'


def _standings(slug, rows):
    heads = [("SOR <br>Rank", True), ("Team", False), ("Match <br>or beat", True),
             (_WAB[slug].replace(" Cutline", " <br>Cutline"), True), ("CORS <br>Rank", True),
             ("Δ Rank", True), ("Actual <br>Record", True), ("Expected <br>Record", True),
             ("Wins vs. <br>Expected", True), ("Played <br>SOS", True), (_SECOND[slug], True), ("Conference", False)]
    body = []
    for r in rows:
        expected = _expected(r["expected_wins"], r["games"])
        credit = r["wins"] + r["ties"] / 2
        body.append(
            f'<tr id="team-{escape(r["slug"])}"><td class="num"><strong>{r["sor_rank"]}</strong></td>'
            f'<th scope="row">{_team(slug, r)}</th>'
            f'<td class="num" data-sort-value="{r["sor_prob"]:.20f}">{_chance(r["sor_prob"])}</td>'
            f'<td class="num">{_signed(r["cutline_wab"])}</td><td class="num">{r["cors_rank"]}</td>{_gap(r)}'
            f'<td class="num" data-sort-value="{credit / r["games"]}">{_record(r)}</td>'
            f'<td class="num" data-sort-value="{r["expected_wins"]}"><a href="{_swap_url(slug, r, r)}">{expected}</a></td>'
            f'<td class="num">{_signed(r["wins_vs_expected"])}</td><td class="num">{_signed(r["played_sos"])}</td>'
            f'<td class="num">{_signed(r["avg_waa"])}</td><td>{escape(r["conference"])}</td></tr>'
        )
    return _table("Power vs. Résumé standings", heads, body, sortable=True)


def _highlights(slug, rows, direction):
    key, title, note = (
        ("grinders", "Battle-Tested Grinders", "The biggest jumps from CORS power rank to SOR rank.")
        if direction == 1 else ("paper", "Paper Powerhouses", "The biggest drops from CORS power rank to SOR rank.")
    )
    leaders = sorted((r for r in rows if direction * r["delta"] > 0), key=lambda r: -direction * r["delta"])[:5]
    body = [
        f'<tr><th scope="row">{_team(slug, r)}</th><td class="num">{_record(r)}</td>'
        f'<td class="num">{r["cors_rank"]}</td><td class="num">{r["sor_rank"]}</td>{_gap(r)}</tr>'
        for r in leaders
    ]
    heads = [("Team", False), ("Record", True), ("CORS", True), ("SOR", True), ("Δ Rank", True)]
    return _panel(key, title, _table(title, heads, body) if body else "<p>No qualifying teams.</p>", note)


def _season(con, sport, query):
    sid, slug = sport["sport_id"], sport["slug"]
    years = season_choices(con, sid)
    year = query.get("season", str(sport["current_season"]))
    if year not in {str(y) for y, _ in years}:
        year = str(years[0][0]) if years else ""
    rows = con.execute(_TEAMS + " AND r.year=? ORDER BY r.sor_rank,r.cutline_wab DESC,p.canonical_name",
                       (sid, year)).fetchall()
    confs = sorted({r["conference"] for r in rows} - {"", "—"})
    conference = _conference_slug(query.get("conference", ""))
    choices = [("", "All conferences"), *((_conference_slug(c), c) for c in confs)]
    if conference not in dict(choices):
        conference = ""
    filters = form(f"/{slug}/resume", [select("season", "Season", years, year),
                                      select("conference", "Conference", choices, conference)], "Show standings")
    if not rows:
        return filters + "<p>No rated games are available for this season.</p>"
    if conference:
        rows = [r for r in rows if _conference_slug(r["conference"]) == conference]
    checkpoint = con.execute(
        "SELECT cp.label FROM seasons s JOIN checkpoints cp USING(season_id) "
        "WHERE s.sport_id=? AND s.year=? AND cp.code=s.latest_checkpoint", (sid, year),
    ).fetchone()
    label = escape(rows[0]["label"])
    through = f" · {escape(checkpoint[0])}" if checkpoint else ""
    return (
        filters + f'<p class="edition">{label}{through} · National ranks · <a href="#standings">All standings</a></p>'
        '<div class="movers-grid">' + _highlights(slug, rows, 1) + _highlights(slug, rows, -1) + "</div>"
        + _panel("standings", f"{rows[0]['label']} standings", _standings(slug, rows),
                 "A positive Δ Rank means the résumé outranks the team’s CORS power rating. "
                 "Records count games against rated opponents only. Open an expected record for game-by-game odds.")
    )


def _record_book(con, sport, query):
    slug = sport["slug"]
    era = query.get("era", "").strip()
    content = [form(f"/{slug}/resume", ['<input type="hidden" name="view" value="all-time">',
                                        field("era", "Era (1990s or 2000–2025)", era)], "Show records")]
    where, args = " AND r.closed=1", [sport["sport_id"]]
    if era and era != "all":
        bounds = era_bounds(era)
        if not bounds or bounds[0] > bounds[1]:
            return content[0] + "<p>Enter a decade or a range of seasons in chronological order.</p>"
        where += " AND r.year BETWEEN ? AND ?"
        args.extend(bounds)
    content.append("<p>Top 25 finished seasons in each category. Longer schedules can produce larger win totals."
                   + (" Basketball seasons use their ending year." if slug == "cbb" else "") + "</p>")
    for key, title, order in (
        ("strongest", "Strongest records", "r.sor_prob"),
        ("cutline", "Most wins above the cutline" if slug == "cfb" else "Most wins above bubble", "r.cutline_wab DESC"),
        ("expected", "Most wins above expectation", "r.wins_vs_expected DESC"),
    ):
        rows = con.execute(_TEAMS + where + f" ORDER BY {order},r.year DESC,p.canonical_name LIMIT 25", args)
        body = [
            f'<tr><td><a href="/{slug}/resume?season={r["year"]}">{escape(r["label"])}</a></td>'
            f'<th scope="row">{_team(slug, r)}</th><td class="num">{_record(r)}</td>'
            f'<td class="num">{_chance(r["sor_prob"])}</td><td class="num">{_signed(r["cutline_wab"])}</td>'
            f'<td class="num">{_signed(r["wins_vs_expected"])}</td><td class="num">{_signed(r["played_sos"])}</td></tr>'
            for r in rows
        ]
        heads = [("Season", False), ("Team", False), ("Record", True), ("Match or beat", True),
                 (_WAB[slug], True), ("Wins vs. Expected", True), ("Played SOS", True)]
        content.append(_panel(key, title, _table(title, heads, body) if body else "<p>No qualifying seasons.</p>"))
    return "".join(content)


def _method(slug):
    benchmarks = (
        "The #12 CFP cutline uses the mean CORS rating of teams ranked 10–14. "
        "The second comparison uses an average FBS team rated 0.00. "
        "A tie counts as half a win. For a half-win total, SOR averages the chances of reaching "
        "the two neighboring whole-win totals. The model assigns each game a win or loss."
        if slug == "cfb" else
        "The #45 bubble uses the mean CORS rating of teams ranked 43–47, as on CORS team sheets. "
        "WAB means wins above bubble. The #1 seed comparison uses the mean rating of the top four teams."
    )
    return (
        '<section id="method"><h2>How to read the numbers</h2>'
        f'<p>{benchmarks}</p><p>The cutline team plays the same opponents at the same sites. '
        'Strength of Record (SOR) ranks the chance it would match or beat the actual record, lowest chance first. '
        'The calculation combines independent game probabilities to count every possible win total.</p>'
        '<p>For wins above the cutline, subtract the reference team’s expected wins from actual wins. '
        'Wins vs. Expected uses the team’s own CORS rating. Played SOS is the mean opponent rating, '
        'counting repeat opponents each time. All three use completed games against rated opponents, including postseason.</p>'
        '</section>'
    )


def render_resume(con, slug, query):
    sport = con.execute("SELECT * FROM sports WHERE slug=?", (slug,)).fetchone()
    if not sport:
        return None
    path = f"/{slug}/resume"
    history = query.get("view") == "all-time"
    title = "All-Time Résumé Record Book" if history else "Power vs. Résumé"
    body = [
        f'<h1>{title}</h1><p>{escape(sport["name"])} · How often would a team at the {_CUTLINE[slug]} '
        'match or beat this record? A lower chance earns a better <strong>Strength of Record (SOR)</strong> rank.</p>'
        '<p>Retrospective ratings use FINAL for completed seasons and the latest checkpoint for active seasons. '
        '<a href="#method">How it works</a></p>'
    ]
    if not _has_index(con, "team_resume_seasons"):
        body.append("<p>Résumé standings are unavailable in this release.</p>")
    else:
        body.append(_record_book(con, sport, query) if history else _season(con, sport, query))
    body.append(_method(slug))
    other = (path, "Power vs. Résumé") if history else (path + "?view=all-time", "All-Time Résumé Record Book")
    share_bar = share_card_controls(
        f"{slug}-resume-card",
        filename=f"sportsrank-{slug}-resume.png",
        canonical_url=PUBLIC_ORIGIN + path,
        eyebrow=f"{sport['name']} · Power vs. Résumé",
        title=title,
        headline=f"CORS power vs. {_CUTLINE[slug]}",
        subtitle="Compare team strength against what teams actually accomplished on the schedule.",
        rows=(),
    )
    return _layout(
        con, f"{title} | {sport['name']} | SportsRank", share_bar + "".join(body), sport_slug=slug, active="resume",
        extra_head=(feature_card_head_html(con),),
        canonical_path=path, sortable=not history, breadcrumbs=sport_crumbs(slug, (path, "Strength of Record")),
        related_nav=[other, (f"/{slug}/schedule-swap", "Schedule Swap"),
                     ("/cfb/playoff", "Playoff simulator") if slug == "cfb" else ("/cbb/bubble", "Bubble Watch")],
        description=f"Compare {sport['name'].lower()} Strength of Record and CORS rankings, wins above the "
                    f"{_CUTLINE[slug]}, expected records and played schedule strength.",
    )


def _distribution(odds):
    peak = max(odds)
    bars = "".join(_bar(str(wins), p, peak) for wins, p in enumerate(odds))
    return (
        '<details class="win-totals"><summary>Win-count distribution</summary>'
        f'<p>Most likely total · {odds.index(peak)} wins ({_percentage(peak)})</p>'
        f'<ol start="0">{bars}</ol></details>'
    )


def _swap_panel(con, sport, team, owner, key):
    slug = sport["slug"]
    result = swap_schedule(con, sport, team, owner)
    title = f'{team["label"]} {team["canonical_name"]} on {owner["label"]} {owner["canonical_name"]}’s schedule'
    if team["season_id"] == owner["season_id"] and team["program_id"] == owner["program_id"]:
        title = f'{team["label"]} {team["canonical_name"]} on its own schedule'
    skipped = f'{result.skipped} unrated opponent{"s" if result.skipped != 1 else ""} skipped.'
    if not result.games:
        return _panel(key, title, f"<p>No rated games to compare. {skipped}</p>")
    odds = result.distribution
    summary = (
        f'<p>Expected record <strong>{_expected(result.expected_wins, len(result.games))}</strong> · '
        f'Unbeaten <strong>{_chance(odds[-1])}</strong></p>'
        f'<p>Team CORS {_signed(team["rating"])} · {escape(team["latest_checkpoint"])} · '
        f'{len(result.games)} rated games · {skipped}</p>'
    )
    rows = []
    for g in result.games:
        when = escape(g.date) if slug == "cbb" and g.date else f"W{g.week}"
        rows.append(
            f'<tr><td>{when}</td><th scope="row">{_team(slug, g.opponent)}'
            + (" <small>(substitute)</small>" if g.substituted else "")
            + f'</th><td>{g.site.title()}</td><td class="num">{_signed(g.opponent["rating"])}</td>'
            f'<td class="num">{_signed(g.venue)}</td><td class="num"><strong>{_percentage(g.probability)}</strong></td></tr>'
        )
    heads = [("Week" if slug == "cfb" else "Date", False), ("Opponent", False), ("Site", False),
             ("Opp. CORS", True), ("Venue", True), ("Win chance", True)]
    return _panel(key, title, summary + _distribution(odds) + _table(title, heads, rows))


def _road_leaders(con, sport, team, perfect):
    slug = sport["slug"]
    key, title, order = (
        ("perfect", "Most impressive perfect seasons", "g.ref_unbeaten")
        if perfect else ("roads", "Toughest roads", "g.rated_games-g.ref_wins DESC")
    )
    rows = con.execute(f"""
        SELECT g.*,r.wins,r.losses,r.ties,p.slug,p.canonical_name,p.mark_path,s.label
        FROM schedule_grades g JOIN team_resume_seasons r USING(sport_id,year,program_id)
        JOIN programs p USING(program_id) JOIN seasons s ON s.sport_id=g.sport_id AND s.year=g.year
        WHERE g.sport_id=? AND g.closed=1 AND r.perfect>=?
        ORDER BY {order},g.year DESC,p.canonical_name LIMIT 15
    """, (sport["sport_id"], perfect))
    body = []
    for r in rows:
        href = _swap_url(slug, team or r, r)
        body.append(
            f'<tr><td><a href="{href}">{escape(r["label"])}</a></td><th scope="row">{_team(slug, r)}</th>'
            f'<td class="num">{_record(r)}</td><td class="num">{_expected(r["ref_wins"], r["rated_games"])}</td>'
            f'<td class="num">{_chance(r["ref_unbeaten"])}</td></tr>'
        )
    heads = [("Schedule", False), ("Team", False), ("Record", True), ("Ref. record", True), ("Ref. unbeaten", True)]
    note = ("Lowest chance the reference team wins every rated game. Any archived loss or tie rules a season out."
            if perfect else "Most expected losses for the reference team. Longer schedules can add more losses.")
    return _panel(key, title, _table(title, heads, body) if body else "<p>No qualifying seasons.</p>", note)


def render_schedule_swap(con, slug, query):
    sport = con.execute("SELECT * FROM sports WHERE slug=?", (slug,)).fetchone()
    if not sport:
        return None
    path = f"/{slug}/schedule-swap"
    sid = sport["sport_id"]
    years = season_choices(con, sid)
    available = {str(year) for year, _ in years}
    year = query.get("year", str(sport["current_season"]))
    schedule_year = query.get("schedule_year") or year
    a, b = query.get("team", "").strip(), query.get("schedule", "").strip()
    team = matchup_team(con, sid, a, year) if a and year in available else None
    owner = matchup_team(con, sid, b, schedule_year) if b and schedule_year in available else None
    body = [
        f'<h1>Schedule Swap</h1><p>{escape(sport["name"])} · Trade two teams’ played schedules or enter the same team '
        'twice to see its own expected record. Each game uses retrospective closing CORS ratings (FINAL) '
        'or the latest checkpoint for an active season.</p>',
        form(path, [field("team", "Team", a, listing="programs"), select("year", "Team season", years, year),
                    field("schedule", "Schedule of", b, listing="programs"),
                    select("schedule_year", "Schedule season", [("", "Same as team"), *years],
                           query.get("schedule_year", ""))], "Swap schedules"),
        program_list(con, sid),
    ]
    if team and owner:
        if team["year"] != owner["year"]:
            body.append(f'<p><strong>Cross-era hypothetical</strong> · Opponent ratings come from each schedule’s season. '
                        f'Home advantage uses the host’s {sport["current_season"]} venue points, as in the matchup calculator.</p>')
        else:
            body.append("<p>Same-season hypothetical · Home advantage uses the host’s points that season.</p>")
        body.append(
            "<p>Home, away and neutral slots stay in place. If a team would play itself, "
            "the schedule owner takes that slot. Venue points are signed for the team playing the schedule. "
            "Each rated game counts independently as a win or loss.</p>"
        )
        forward = _swap_panel(con, sport, team, owner, "swap")
        if (team["program_id"], team["year"]) == (owner["program_id"], owner["year"]):
            body.append(forward)
        else:
            body.append('<div class="movers-grid">' + forward + _swap_panel(con, sport, owner, team, "reverse") + "</div>")
    elif a or b:
        body.append("<p>Choose two programs with a ranking in their selected seasons.</p>")
    body.append(
        f'<h2>Schedule record book</h2><p>The reference team plays at the season’s {_CUTLINE[slug]}. '
        'Records and chances cover completed games against rated opponents in finished seasons. '
        'Select a schedule to try it' + (f' with {escape(team["canonical_name"])}' if team else "") + ".</p>"
    )
    if _has_index(con, "schedule_grades") and _has_index(con, "team_resume_seasons"):
        body.append('<div class="movers-grid">' + _road_leaders(con, sport, team, False)
                    + _road_leaders(con, sport, team, True) + "</div>")
    else:
        body.append("<p>Schedule grades are unavailable in this release.</p>")
    share_bar = share_card_controls(
        f"{slug}-schedule-swap-card",
        filename=f"sportsrank-{slug}-schedule-swap.png",
        canonical_url=PUBLIC_ORIGIN + path,
        eyebrow=f"{sport['name']} · Schedule Swap",
        title="Trade two schedules",
        headline=(f"{team['canonical_name']} on {owner['canonical_name']}’s slate"
                  if team and owner else "Expected records & unbeaten odds"),
        subtitle="Swap schedules within a season or across eras using CORS ratings.",
        rows=(),
    )
    return _layout(
        con, f"Schedule Swap | {sport['name']} | SportsRank", share_bar + "".join(body), sport_slug=slug,
        active="schedule-swap", canonical_path=path, breadcrumbs=sport_crumbs(slug, (path, "Schedule Swap")),
        extra_head=(feature_card_head_html(con),),
        related_nav=[(f"/{slug}/resume", "Power vs. Résumé"), (f"/{slug}/matchup", "Matchup calculator")],
        description=f"Swap two {sport['name'].lower()} schedules. See game-by-game CORS win chances, expected records, "
                    "win totals and the chance of going unbeaten.",
    )
