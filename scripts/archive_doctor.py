"""Read-only history gate for a SportsRank source archive or serving database."""

import argparse
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys


def readonly(path):
    """Open a snapshot without creating a database, journal, or shared memory file."""
    uri = str(path).partition("?")[0] if str(path).startswith("file:") else Path(path).resolve().as_uri()
    return sqlite3.connect(uri + "?mode=ro&immutable=1", uri=True)


def _champions(con, serving):
    if serving:
        query = """
            SELECT p.slug,n.year,n.winner,
              EXISTS(SELECT 1 FROM rankings r JOIN checkpoints c USING(checkpoint_id)
                     JOIN seasons s USING(season_id) JOIN programs t USING(program_id)
                     WHERE s.sport_id=n.sport_id AND s.year=n.year AND c.code=s.latest_checkpoint
                       AND t.canonical_name=n.winner),
              EXISTS(SELECT 1 FROM season_records_summary r JOIN programs t USING(program_id)
                     WHERE r.sport_id=n.sport_id AND r.year=n.year AND t.canonical_name=n.winner)
            FROM ncaa_champions n JOIN sports p USING(sport_id) ORDER BY 1,2"""
    else:
        query = """
            SELECT (SELECT value FROM meta WHERE key='sport_slug'),n.year,n.winner,
              EXISTS(SELECT 1 FROM rankings r JOIN checkpoints c USING(checkpoint_id)
                     JOIN seasons s USING(year) JOIN schools t USING(school_id)
                     WHERE s.year=n.year AND c.code=s.latest_checkpoint AND t.canonical_name=n.winner), 1
            FROM ncaa_champions n ORDER BY n.year"""
    for sport, year, winner, ranked, summarized in con.execute(query):
        missing = [table for table, present in (("rankings", ranked), ("season_records_summary", summarized))
                   if not present]
        if missing:
            yield dict(code="missing_champion", sport=sport, year=year, team=winner, missing=missing)


def _matchups(con, serving):
    # Use school names in serving DBs because unranked programs can have NULL IDs.
    source = ("games g JOIN seasons s USING(season_id) JOIN sports p USING(sport_id)" if serving else
              "games g JOIN schools h ON h.school_id=g.home_school_id JOIN schools a ON a.school_id=g.away_school_id")
    sport, year, home, away = (("p.slug", "s.year", "g.home_school", "g.away_school") if serving else
                               ("(SELECT value FROM meta WHERE key='sport_slug')", "g.year",
                                "h.canonical_name", "a.canonical_name"))
    # Only tagged tournament games are evidence. A missing round ledger (or 2020)
    # cannot establish whether any NCAA games were played.
    for season, count in con.execute(f"""
        SELECT {year},count(*) FROM {source} WHERE {sport}='cbb' AND trim(g.ncaa_round)!=''
          AND g.home_score IS NOT NULL GROUP BY 1 HAVING max(g.neutral_site)=0 ORDER BY 1"""):
        yield dict(code="no_neutral_ncaa", sport="cbb", year=season, games=count)

    for slug, season, tip, first, second, rows in con.execute(f"""
        SELECT {sport},{year},g.start_utc,min({home},{away}),max({home},{away}),
               json_group_array(json_array(g.game_id,{home},{away},g.home_score,g.away_score))
        FROM {source} WHERE trim(g.start_utc)!=''
        GROUP BY 1,2,3,4,5 HAVING count(*)>1 ORDER BY 1,2,3,4,5"""):
        games = []
        scores = set()
        for gid, h, a, hs, aws in sorted(json.loads(rows)):
            games.append(dict(id=gid, home=h, away=a, home_score=hs, away_score=aws))
            if hs is not None and aws is not None:
                scores.add((hs, aws) if h == first else (aws, hs))
        # Never compare a final to the forecast or to the teams' ranks.
        yield dict(code="duplicate_matchup", sport=slug, year=season, start_utc=tip,
                   teams=[first, second], games=games, score_conflict=len(scores) > 1)


def diagnose(con):
    serving = bool(con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sports'").fetchone())
    errors = [*_champions(con, serving), *_matchups(con, serving)]
    counts = Counter(e["code"] for e in errors)
    conflicts = sum(bool(e.get("score_conflict")) for e in errors)
    return dict(database="serving" if serving else "archive", ok=not errors, counts=dict(counts),
                conflicting_scores=conflicts, errors=errors)


def describe(error):
    prefix = f"{error['sport']} {error['year']}"
    if error["code"] == "missing_champion":
        return f"{prefix} champion {error['team']} missing from {', '.join(error['missing'])}"
    if error["code"] == "no_neutral_ncaa":
        return f"{prefix} has no neutral sites in {error['games']} NCAA tournament finals"
    def game_label(g):
        score = "unscored" if g["home_score"] is None else f"{g['home_score']}–{g['away_score']}"
        return f"#{g['id']} {g['home']} {score} {g['away']}"

    games = ", ".join(map(game_label, error["games"]))
    conflict = " (conflicting scores)" if error["score_conflict"] else ""
    return f"{prefix} duplicate at {error['start_utc']}{conflict} — {games}"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", help="SQLite snapshot path or file URI")
    parser.add_argument("--format", choices=("json", "markdown"), default="markdown")
    args = parser.parse_args(argv)
    try:
        with closing(readonly(args.database)) as con:
            report = diagnose(con)
    except sqlite3.Error as exc:
        print(f"Archive doctor could not inspect database: {exc}", file=sys.stderr)
        return 2
    if args.format == "json":
        print(json.dumps(report, sort_keys=True, indent=2))
    else:
        print(f"# Archive doctor — {len(report['errors'])} errors, "
              f"{report['conflicting_scores']} pairs with conflicting scores\n")
        for error in report["errors"]:
            print("- " + describe(error))
    return int(not report["ok"])


if __name__ == "__main__":
    sys.exit(main())
