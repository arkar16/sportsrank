"""Estimated NET and team summaries from the public release database only."""

from html import escape

from .archive_forms import form, select
from .schema import has_cbb_net
from .render import _conference_href, _conference_slug, _layout, _team_label, sport_crumbs
from .team_sheets import format_wab, quadrant

PATH = "/cbb/net"


def has_cbb_net_wab(con, season_id):
    if not has_cbb_net(con, season_id):
        return False
    if not any(column[1] == "wab" for column in con.execute("PRAGMA table_info(cbb_net_rankings)")):
        return False
    return con.execute("SELECT 1 FROM cbb_net_rankings WHERE season_id=? AND wab IS NOT NULL LIMIT 1",
                       (season_id,)).fetchone() is not None


def log5_game_wab(bubble_pythag, opp_off, opp_def, site, won):
    """One game's Estimated NCAA WAB at a home, neutral or away site. This matches cbb/net.py."""
    if site == "home":
        attack, defend, pb = .987, 1.013, min(bubble_pythag * 1.013, 1 - 1e-12)
    elif site == "away":
        attack, defend, pb = 1.013, .987, max(bubble_pythag * .987, 1e-12)
    else:
        attack, defend, pb = 1., 1., min(max(bubble_pythag, 1e-12), 1 - 1e-12)
    scored, allowed = max(opp_off, 1e-6) * attack, max(opp_def, 1e-6) * defend
    scale = max(scored, allowed)
    scored, allowed = (scored / scale) ** 11.5, (allowed / scale) ** 11.5
    opponent = scored / (scored + allowed)
    win_credit = opponent * (1 - pb) / (opponent * (1 - pb) + pb * (1 - opponent))
    return win_credit if won else win_credit - 1


def _efficiencies(row):
    if not {"net_off_eff", "net_def_eff"} <= set(row.keys()) or None in (row["net_off_eff"], row["net_def_eff"]):
        return None
    return row["net_off_eff"], row["net_def_eff"]


def bubble_strength(snapshot, rows):
    """The 55th-strongest team's strength, or None if this release cannot price single games."""
    if "bubble_pythag" not in snapshot.keys() or not any(map(_efficiencies, rows)):
        return None
    return snapshot["bubble_pythag"]


def game_wab(bubble, opponent, site, won):
    inputs = _efficiencies(opponent)
    return None if bubble is None or inputs is None else log5_game_wab(bubble, *inputs, site, won)


def schedule_net(con, season_id, program_id, games):
    """NET quadrants and WAB credits by game ID for one team's completed Division I games."""
    rows = {r["program_id"]: r for r in con.execute("SELECT * FROM cbb_net_rankings WHERE season_id=?", (season_id,))}
    if program_id not in rows:
        return None, {}
    snapshot = con.execute("SELECT * FROM cbb_net_snapshots WHERE season_id=?", (season_id,)).fetchone()
    bubble = bubble_strength(snapshot, rows.values())
    quadrants, credits = {}, {}
    for g in games:
        at_home = g["home_program_id"] == program_id
        opponent = rows.get(g["away_program_id"] if at_home else g["home_program_id"])
        scores = g["home_score"], g["away_score"]
        if (opponent is None or opponent["program_id"] == program_id or g["status"] == "cancelled"
                or None in scores or scores[0] == scores[1] or "non-d1" in (g["home_division"], g["away_division"])):
            continue
        site = "neutral" if g["neutral_site"] else "home" if at_home else "away"
        quadrants[g["game_id"]] = quadrant(opponent["rank"], site)
        credit = game_wab(bubble, opponent, site, (scores[0] > scores[1]) == at_home)
        if credit is not None:
            credits[g["game_id"]] = credit
    return quadrants, credits


def net_href(con, year):
    latest = con.execute("SELECT max(s.year) FROM cbb_net_snapshots n JOIN seasons s USING(season_id)").fetchone()[0]
    return PATH if latest == year else f"{PATH}?year={year}"


def format_rank_delta(rank, prev_rank):
    if prev_rank is None or rank is None:
        return "—"
    delta = prev_rank - rank
    if not delta:
        return '<span class="bump-same">0</span>'
    style, arrow = ("up", "↑") if delta > 0 else ("down", "↓")
    return f'<span class="bump-{style}">{arrow} {delta:+d}</span>'


def _numbers(*values):
    return "".join(f'<td class="num">{v}</td>' for v in values)


def wab_values(row):
    """Estimated NCAA WAB and its movement in rank."""
    if row["wab"] is None:
        return "—", "—"
    return format_wab(row["wab"]), format_rank_delta(row["wab_rank"], row["prev_wab_rank"])


def _components(row, show_wab):
    quadrants = [f'{row[f"q{q}_w"]}–{row[f"q{q}_l"]}' for q in range(1, 5)]
    wab = wab_values(row) if show_wab else ()
    return _numbers(*wab, row["efficiency_rank"], row["value_rank"], *quadrants)


def _head(show_wab, *labels):
    if show_wab:
        labels = (*labels, "Est. WAB", "Δ WAB")
    cells = "".join(f'<th scope="col">{label}</th>' if label in ("Team", "Conference")
                    else f'<th scope="col" class="num">{label}</th>'
                    for label in ("Est. NET", "Δ NET", *labels, "Eff.", "Val.", "Q1", "Q2", "Q3", "Q4"))
    return f"<thead><tr>{cells}</tr></thead>"


def team_net_html(con, season_id, program_id, year):
    row = con.execute("""SELECT r.*,n.as_of_date,n.baseline_date,p.current_season FROM cbb_net_rankings r
        JOIN cbb_net_snapshots n USING(season_id) JOIN seasons USING(season_id) JOIN sports p USING(sport_id)
        WHERE season_id=? AND program_id=?""",
        (season_id, program_id)).fetchone()
    if row is None:
        return ""
    href = net_href(con, year)
    baseline = f' · Change since {escape(row["baseline_date"])}' if row["baseline_date"] else ""
    show_wab = "wab" in row.keys() and row["wab"] is not None
    note = ""
    if show_wab:
        label = "Estimated NCAA WAB"
        if year == row["current_season"]:
            label = f'<a href="/cbb/bubble?view=net">{label}</a>'
        note = f' No. {row["wab_rank"]} in {label}.' if row["wab_rank"] is not None else f" Compare {label}."
    delta = format_rank_delta(row["rank"], row["prev_rank"])
    return (
        '<section class="team-sheet" aria-labelledby="net-heading">'
        f'<h2 id="net-heading"><a href="{href}">Estimated NET</a></h2>'
        '<div class="table-scroll" role="region" aria-labelledby="net-heading" tabindex="0">'
        f'<table class="team-sheet-table">{_head(show_wab)}<tbody><tr>'
        f'{_numbers(row["rank"], delta)}{_components(row, show_wab)}</tr></tbody></table></div>'
        f'<p class="team-sheet-note">Estimated NET ranks and quadrants through {escape(row["as_of_date"])}'
        f'{baseline}. Independent of CORS.{note}</p></section>'
    )


def render_net(con, query):
    if not has_cbb_net(con):
        return None
    seasons = con.execute("""SELECT n.*,s.year,s.label,s.latest_checkpoint,p.current_season FROM cbb_net_snapshots n
        JOIN seasons s USING(season_id) JOIN sports p USING(sport_id) ORDER BY s.year DESC""").fetchall()
    requested = query.get("year") or str(seasons[0]["year"])
    snap = next((s for s in seasons if str(s["year"]) == requested), None)
    if snap is None:
        return None
    year = snap["year"]
    show_wab = has_cbb_net_wab(con, snap["season_id"])
    rows = con.execute("""SELECT n.*,p.slug,p.canonical_name,p.mark_path,r.rank AS cors,r.conference
        FROM cbb_net_rankings n JOIN programs p USING(program_id)
        LEFT JOIN checkpoints c ON c.season_id=n.season_id AND c.code=?
        LEFT JOIN rankings r ON r.checkpoint_id=c.checkpoint_id AND r.program_id=n.program_id
        WHERE n.season_id=? ORDER BY n.rank,p.canonical_name""", (snap["latest_checkpoint"], snap["season_id"])).fetchall()
    conferences = {_conference_slug(r["conference"]): r["conference"] for r in rows if r["conference"]}
    conf = _conference_slug(query.get("conf", ""))
    controls = []
    if len(seasons) > 1:
        controls.append(select("year", "Season", [(s["year"], s["label"]) for s in seasons], year))
    controls.append(select("conf", "Conference", [("", "All conferences"), *sorted(conferences.items())], conf))
    body = []
    for r in rows:
        name = r["conference"] or "—"
        if conf and _conference_slug(name) != conf:
            continue
        href = _conference_href(con, "cbb", name, year)
        conference = f'<a href="{href}">{escape(name)}</a>' if href else escape(name)
        team = _team_label(r["canonical_name"], f'/cbb/teams/{escape(r["slug"])}/{year}', r["mark_path"])
        record = f'{r["wins"]}–{r["losses"]}'
        delta = format_rank_delta(r["rank"], r["prev_rank"])
        body.append(f'<tr>{_numbers(r["rank"], delta)}<th scope="row">{team}</th><td>{conference}</td>'
                    f'{_numbers(record, r["cors"] or "—")}{_components(r, show_wab)}</tr>')
    if not body:
        body.append(f'<tr><td colspan="{12 + 2 * show_wab}">No teams match this conference.</td></tr>')
    baseline = f' · Change since {escape(snap["baseline_date"])}' if snap["baseline_date"] else " · First estimate"
    games, boxes = snap["games_counted"], snap["box_score_games"]
    coverage = (f'<p>Efficiency uses {boxes:,} of {games:,} games with complete box scores. '
                'Team value uses every counted game.</p>' if boxes < games else "")
    home = ""
    if snap["hca_eff"] is not None and snap["hca_val"] is not None:
        home = (f'<p>Estimated home-court advantage is {snap["hca_eff"]:+.2f} points per 100 possessions '
                f'for efficiency and {snap["hca_val"]:+.2f} log odds for team value.</p>')
    wab_note = ""
    if show_wab:
        label = "Estimated NCAA WAB"
        if year == snap["current_season"]:
            label = f'<a href="/cbb/bubble?view=net">{label}</a>'
        wab_note = (f'<p>{label} measures wins above what the 55th-strongest team would expect '
                    'against the same schedule, with opponent strengths assigned by Estimated NET rank. '
                    'Δ WAB shows places gained or lost in Estimated NCAA WAB since the previous estimate.</p>')
    title = f'{escape(snap["label"])} Estimated NET'
    content = (
        f'<h1>{title}</h1><p class="edition">Results through {escape(snap["as_of_date"])}'
        f'{baseline} · {games:,} D-I games</p>'
        '<p>SportsRank’s estimate is independent of CORS and is not the official NCAA NET.</p>'
        f'{coverage}{form(PATH, controls, "Show rankings")}'
        '<div class="table-scroll" role="region" aria-label="Estimated NET rankings" tabindex="0">'
        f'<table class="bubble-table">{_head(show_wab, "Team", "Conference", "D-I", "CORS")}'
        f'<tbody>{"".join(body)}</tbody></table></div>'
        '<h2>How to read the rankings</h2>'
        '<p>Δ NET shows places gained or lost since the previous estimate. CORS shows the latest CORS rank. '
        'Q1–Q4 group results by game site and the opponent’s Estimated NET rank.</p>'
        '<p>We use <a href="https://github.com/bchare/ncaabball">@bchare’s reverse-engineered method</a>. '
        'It combines 30% adjusted scoring efficiency with 70% team value based on wins, losses, '
        'opponents and location. Eff. and Val. show the ranks for those two components.</p>'
        f'{wab_note}{home}'
    )
    return _layout(con, f"{title} | SportsRank", content, sport_slug="cbb", active="net", canonical_path=PATH,
                   description="Men’s Division I basketball Estimated NET, rank changes and quadrant records.",
                   breadcrumbs=sport_crumbs("cbb", (PATH, "Estimated NET")), noindex=bool(query))
