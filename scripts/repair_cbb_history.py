"""Replay two temporary basketball snapshots and write an offline audit only.

No production/archive output option by design. The copies contain experimental
roster inputs and replayed FINAL standings, not rebuilt publication artifacts.
"""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
import csv
import hashlib
import io
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import zlib

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

os.environ["OPENBLAS_NUM_THREADS"] = "1"
from scripts.archive_doctor import describe, diagnose, readonly
from scripts.hosted_cbb_repair import MANIFEST, apply_aliases
from web.archive_basketball import _rankings, replay_inputs, season_inputs

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = Path.home() / "dev/sportsrank/.sportsrank/native-backups/pre-old-money-20261224/cbb-archive.sqlite3"
REPORT = ROOT / "docs/evidence/2026-12-24-cbb-archive-repair-audit.md"


def restore_rosters(db):
    # The champion's school row lacks a provider ID. Bind it only if every
    # retained per-game baseline names the same otherwise unused source ID.
    champion = db.execute("""SELECT school_id FROM schools JOIN ncaa_champions ON canonical_name=winner
                             WHERE year=1950 AND provider_id IS NULL""").fetchone()
    if not champion:
        raise ValueError("Expected an unbound 1950 champion")
    school, = champion
    sides = dict(db.execute("""SELECT provider_game_id,home_school_id=? FROM games
        WHERE year=1950 AND ? IN (home_school_id,away_school_id) AND home_score IS NOT NULL""", (school, school)))
    blob, = db.execute("""SELECT data_zlib FROM provenance_blobs
                        WHERE path='/cbb/seasons/1950/excitement/baselines-v1.csv'""").fetchone()
    ids = [(r["game"], r["home_id" if sides[r["game"]] else "away_id"])
           for r in csv.DictReader(io.StringIO(zlib.decompress(blob).decode())) if r["game"] in sides]
    if (not sides or len(ids) != len(sides) or dict(ids) != dict.fromkeys(sides, "393") or
            db.execute("SELECT 1 FROM schools WHERE provider_id=393").fetchone()):
        raise ValueError("Ambiguous identity for the 1950 champion")
    db.execute("UPDATE schools SET provider_id=393 WHERE school_id=?", (school,))

    candidates = db.execute("""
        WITH appearances AS (
            SELECT year,home_school_id AS school_id,home_division AS division FROM games
            WHERE year<1997 AND home_score IS NOT NULL
            UNION ALL
            SELECT year,away_school_id,away_division FROM games WHERE year<1997 AND away_score IS NOT NULL
        )
        SELECT year,c.checkpoint_id,s.school_id,s.canonical_name FROM appearances a
        JOIN schools s USING(school_id) JOIN checkpoints c USING(year)
        LEFT JOIN rankings r ON r.checkpoint_id=c.checkpoint_id AND r.school_id=s.school_id
        WHERE c.code='W0' AND r.school_id IS NULL AND s.provider_id IS NOT NULL
          AND (division!='non-d1' OR (year=1950 AND s.school_id=?))
        GROUP BY year,s.school_id HAVING count(*)>=14 ORDER BY year,s.school_id
    """, (school,)).fetchall()
    # conf_id 0 is the unassigned sentinel. No invented affiliations or slugs.
    db.executemany("""INSERT INTO rankings(checkpoint_id,school_id,rank,rating,record_text,conf_id)
                      VALUES (?,?,0,0,'0–0',0)""", ((cp, sid) for _, cp, sid, _ in candidates))
    return {(year, name) for year, _, _, name in candidates}


def repair(db):
    aliases = apply_aliases(db, MANIFEST["aliases"])
    courts = dict(db.execute("""
        SELECT year,count(*) FROM games WHERE year BETWEEN 2003 AND 2007
        AND ncaa_round!='' AND neutral_site=0 AND home_score IS NOT NULL GROUP BY year"""))
    if courts != dict.fromkeys(range(2003, 2008), 63):
        raise ValueError(f"Unexpected NCAA site coverage {courts}")
    db.execute("""UPDATE games SET neutral_site=1 WHERE year BETWEEN 2003 AND 2007
                  AND ncaa_round!='' AND home_score IS NOT NULL""")
    restored = restore_rosters(db)
    return aliases, courts, restored


def standings(db):
    return {(year, school): (rank, record) for year, school, rank, record in db.execute("""
        SELECT year,canonical_name,rank,record_text FROM rankings JOIN checkpoints USING(checkpoint_id)
        JOIN schools USING(school_id) WHERE code='FINAL'""")}


def replay(db):
    """Use the frozen weekly model from genesis. Only materialize completed seasons' finals."""
    closed = dict(db.execute("SELECT year,checkpoint_id FROM checkpoints WHERE code='FINAL'"))
    schools = dict(db.execute("SELECT provider_id,school_id FROM schools WHERE provider_id IS NOT NULL"))
    confs = dict(db.execute("SELECT name,conf_id FROM conferences"))
    for model in replay_inputs(item for item in season_inputs(db) if item.season.year in closed):
        _rankings(db, closed[model["season"]], model["final_rankings"], schools, confs)
    return standings(db)


def snapshot(source, target):
    target.touch(exist_ok=False)
    with closing(readonly(source)) as original, closing(sqlite3.connect(target)) as copy:
        if dict(original.execute("SELECT * FROM meta"))["sport_slug"] != "cbb":
            raise ValueError("Expected a basketball archive")
        original.backup(copy)


def run(source, output):
    if output.exists() and source.samefile(output):
        raise ValueError("Report cannot overwrite the source")
    with source.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    with TemporaryDirectory(prefix="sportsrank-cbb-audit-") as root:
        baseline, candidate = (Path(root) / name for name in ("baseline.sqlite3", "candidate.sqlite3"))
        for target in (baseline, candidate):
            snapshot(source, target)
        with closing(sqlite3.connect(baseline)) as db, db:
            db.row_factory = sqlite3.Row
            before = diagnose(db)
            stored = standings(db)
            print("Replaying baseline", flush=True)
            original = replay(db)
            if original != stored:
                raise ValueError("Baseline replay does not match archived final ranks and records")
        with closing(sqlite3.connect(candidate)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            aliases, courts, restored = repair(db)
            print("Replaying repairs", flush=True)
            repaired = replay(db)
            if db.execute("PRAGMA foreign_key_check").fetchone() or db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("Invalid repaired SQLite snapshot")
        with closing(readonly(candidate)) as db:
            after = diagnose(db)
            print(f"Archive doctor: {len(before['errors'])} errors before, {len(after['errors'])} after")
            if not after["ok"]:
                raise ValueError("Unresolved history errors — " + ", ".join(map(describe, after["errors"])))
            if repaired.keys() - original.keys() != restored or original.keys() - repaired.keys():
                raise ValueError("Replay roster drift")
            report = audit(db, digest, before, original, repaired, aliases, courts, restored)
    with source.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError("Source changed during replay")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(report)
    print(output)


# Total games (all opponents) from the two title histories linked in the audit.
# These are coverage checks only. No external data enters the CORS replay.
CHAMPION_GAMES = dict(enumerate((
    34, 29, 34, 31, 26, 30, 29, 29, 32, 29,  # 1949–1958
    29, 28, 30, 31, 31, 30, 30, 29, 30, 30,  # 1959–1968
    30, 30, 30, 30, 30, 31, 31, 32, 32, 32,  # 1969–1978
    32, 36, 35, 34, 36, 37, 35, 39, 34, 38,  # 1979–1988
    37, 40, 39, 36, 38, 34, 33, 36, 34, 39,  # 1989–1998
    36, 39, 39, 36, 35, 39, 37, 39, 40, 40,  # 1999–2008
    38, 40, 41, 40, 40, 40, 39, 40, 40, 40,  # 2009–2018
    38, None, 30, 40, 39, 40, 40, 40,  # 2019–2026
), 1949))


def audit(db, digest, before, original, repaired, aliases, courts, restored):
    champions = dict(db.execute("SELECT year,winner FROM ncaa_champions"))
    years = sorted({year for year, _ in repaired})
    old = {year: team for (year, team), (rank, _) in original.items() if rank == 1}
    new = {year: team for (year, team), (rank, _) in repaired.items() if rank == 1}
    changed = [year for year in years if old[year] != new[year]]
    top = {k for k, v in repaired.items() if v[0] <= 25}
    was_top = {k for k, v in original.items() if v[0] <= 25}
    moves = defaultdict(list)
    for key in top | was_top:
        prior = original.get(key, (None,))[0]
        rank = repaired[key][0]
        if prior != rank:
            moves[key[0]].append((rank, f"{key[1]} {prior or 'absent'}→{rank}"))
    additions = Counter(y for y, _ in restored)
    corrected = [k for k in sorted(original) if k[0] >= 1997 and original[k][1] != repaired[k][1]]
    finals = [r for r in aliases if r["other"] is not None]
    mismatches = [r for r in aliases if r["score"] != r["other"]]
    same_order = sum(1 for e in before["errors"] if e["code"] == "duplicate_matchup"
                     and all(g["home_score"] is not None for g in e["games"])
                     and len({g["home"] for g in e["games"]}) == 1)
    shortages = []
    for y, team in sorted(champions.items()):
        expected = CHAMPION_GAMES[y]
        actual, = db.execute("""SELECT count(*) FROM games JOIN schools ON school_id IN (home_school_id,away_school_id)
                               WHERE year=? AND home_score IS NOT NULL AND canonical_name=?""", (y, team)).fetchone()
        if actual < expected:
            shortages.append((y, team, actual, expected, expected - actual))
    lines = [
        "# Basketball archive repair audit · 24 December 2026", "",
        "**Offline experiment only. No live or backed-up archive was modified.** "
        "The script opened the source read-only and immutable, checked its SHA-256 before and after, "
        "and discarded both temporary copies. No paid acquisition or publication occurred.", "",
        f"Source SHA-256 `{digest}`. Run "
        "`OPENBLAS_NUM_THREADS=1 python scripts/repair_cbb_history.py --archive /path/to/cbb-archive.sqlite3` "
        "with the repository dependencies. The script uses the checked-in "
        "[repair manifest](../../scripts/cbb_repair_manifest.json) and frozen CORS weekly replay. "
        f"Baseline final ranks and records matched all {len(original):,} archived team-seasons "
        f"across {len(years)} closed seasons ({years[0]}–{years[-1]}). "
        "Only final standings were materialized. Weekly editions, URLs, lines, game impacts, and the active "
        "season are outside this experiment.", "",
        "## Results", "",
        f"- Archive doctor went from {len(before['errors'])} errors to zero on the repaired source copy. "
        f"The original had {before['counts']['missing_champion']} unranked champions, "
        f"{len(courts)} seasons without a neutral NCAA game and {len(aliases)} duplicate matchups.",
        f"- Champion schedules fall short by {sum(row[-1] for row in shortages)} games across "
        f"{len(shortages)} seasons. The doctor checks structural consistency and cannot establish completeness.",
        f"- Restored {len(restored):,} team-seasons, including {len(restored & top)} top-25 finishes. "
        f"{len(changed)} seasons changed No. 1. Across all final top 25s, {len(top - was_top)} teams entered, "
        f"{len(was_top - top)} left and {sum(original[k][0] != repaired[k][0] for k in top & was_top)} "
        "changed position while remaining in the top 25.",
        f"- Set {sum(courts.values())} completed, NCAA-round-tagged games to neutral "
        f"({', '.join(f'{year} × {count}' for year, count in courts.items())}). "
        "Other competitions and untagged games were left as recorded.",
        f"- The {same_order} same-orientation final pairs in 2012–13 account for {2 * same_order} rows. "
        f"Unordered matching also found two reversed pairs in 2003 and 2005, for {len(finals)} final pairs "
        f"in total, plus {len(aliases) - len(finals)} final/empty pairs. "
        "The extra 2003 pair has identical team scores. "
        "[America East confirms Hartford 59–47 over Stony Brook](https://americaeast.com/news/2006/11/28/696978.aspx).",
        "", "### Changed No. 1 teams", "", "| Season | Baseline | Repaired |", "|---|---|---|",
        *(f"| {year} | {old[year]} | {new[year]} |" for year in changed),
        "", "### Restored national champions", "", "| Season | Team | Repaired rank | D-I record |",
        "|---|---|---:|---|",
        *(f"| {y} | {team} | {repaired[y, team][0]} | {repaired[y, team][1]} |"
          for y, team in sorted(champions.items()) if (y, team) in restored),
        "", "## Roster inference and limits", "",
        "For each ending year before 1997, count completed appearances for each school on either side, "
        "excluding sides marked non-D-I. Admit a missing W0 team only with at least 14 appearances and "
        "an existing provider identity. Fourteen is a schedule-density heuristic. It can miss short "
        "schedules and admit teams transitioning divisions. It recovers members of missing conference "
        "rosters without inferring league names from incomplete conference flags. Added rows use the "
        "unassigned conference sentinel. This requires membership review before any historical release.", "",
        "The one exception is the 1950 champion City College of New York. All 23 games in its retained "
        "baseline ledger agree on previously unbound provider ID 393. Its championship entry establishes "
        "eligibility despite the non-D-I flags. The temporary copy binds that ID for replay and admits "
        "only that season. No public slug was assigned. The replay uses ledger opponent IDs and only "
        "counts games between two roster members in D-I records.", "",
        "## Duplicate decisions", "",
        f"All {len(mismatches)} discrepant pairs are below. Scores are in the named team order, even when "
        "the provider reversed the sides. Only two pairs have competing scores. The other twelve have one "
        "unscored preview at exactly the same tip with no issued pick. The retained final is the sole score "
        "in those cases. No score conflict remains unresolved. The manifest pins both provider IDs, teams, "
        "UTC tip and both score states. For equal scores it keeps the smaller provider ID. Unexpected "
        "score changes abort the run. [UAB’s recap](https://uabsports.com/news/2004/12/22/USC_Needs_Late_Three_To_Hold_Off_UAB_Comeback) "
        "places USC’s 81–78 result against UAB the next day, also retained as game 118601.", "",
        "| UTC tip | Team order | Kept ID and score | Dropped ID and score | Evidence |", "|---|---|---|---|---|",
    ]
    def score(v):
        return "–".join(map(str, v)) if v else "unscored"

    for r in mismatches:
        evidence = f"[School record]({r['evidence']})" if "evidence" in r else "Only final"
        lines.append(f"| {r['tip']} | {' / '.join(r['teams'])} | {r['keep']} {score(r['score'])} "
                     f"| {r['drop']} {score(r['other'])} | {evidence} |")
    lines.extend([
        "", "## Remaining coverage gaps", "",
        "Each row compares the champion’s stored completed games across **all** divisions to its full "
        "season total from [ESPN via ABC11](https://abc11.com/post/ncaa-mens-basketball-championship-time-winners-list/14545487/) "
        "and [D1SportsNet](https://d1sportsnet.com/mens-basketball/records/champsm.php). "
        "These are lower bounds on missing games. Matching totals cannot prove a schedule complete. "
        "Other teams and years may have gaps. No missing score was synthesized. Any metered provider "
        "pull to investigate these seasons requires separate owner authorization and may still lack the games.", "",
        "| Year | Champion | Stored | Expected | Short |", "|---|---|---:|---:|---:|",
    ])
    for y, team, actual, expected, short in shortages:
        lines.append(f"| {y} | {team} | {actual} | {expected} | {short} |")
    lines.extend([
        "", "## D-I record changes from duplicate removal", "",
        "All changes after the roster inference window are listed here. Earlier records also change as "
        "previously excluded opponents qualify for the D-I replay.", "",
        "| Season | Team | Baseline | Repaired |", "|---|---|---|---|",
        *(f"| {y} | {team} | {original[y, team][1]} | {repaired[y, team][1]} |" for y, team in corrected),
        "", "## Final top-25 movement", "",
        "Every team changing rank into, within or out of the top 25 is listed in repaired rank order. "
        "Added counts cover the entire roster. Seasons with neither change are omitted.", "",
        "| Season | Added | Team and rank, baseline → repaired |", "|---|---:|---|",
        *(f"| {y} | {additions[y]} | {', '.join(v for _, v in sorted(moves[y])) or '—'} |"
          for y in years if moves[y] or additions[y]), "",
    ])
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=ARCHIVE)
    args = parser.parse_args(argv)
    run(args.archive, REPORT)


if __name__ == "__main__":
    main()
