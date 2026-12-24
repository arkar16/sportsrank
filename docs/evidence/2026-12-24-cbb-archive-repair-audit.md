# Basketball archive repair audit · 24 December 2026

**Offline experiment only. No live or backed-up archive was modified.** The script opened the source read-only and immutable, checked its SHA-256 before and after, and discarded both temporary copies. No paid acquisition or publication occurred.

Source SHA-256 `c9804222ae81777b20db8d6e77dd1f70f1004ee03c3bdd229230b010853cf3aa`. Run `OPENBLAS_NUM_THREADS=1 python scripts/repair_cbb_history.py --archive /path/to/cbb-archive.sqlite3` with the repository dependencies. The script uses the checked-in [repair manifest](../../scripts/cbb_repair_manifest.json) and frozen CORS weekly replay. Baseline final ranks and records matched all 19,973 archived team-seasons across 78 closed seasons (1949–2026). Only final standings were materialized. Weekly editions, URLs, lines, game impacts, and the active season are outside this experiment.

## Results

- Archive doctor went from 66 errors to zero on the repaired source copy. The original had 5 unranked champions, 5 seasons without a neutral NCAA game and 56 duplicate matchups.
- Champion schedules fall short by 262 games across 47 seasons. The doctor checks structural consistency and cannot establish completeness.
- Restored 1,342 team-seasons, including 163 top-25 finishes. 4 seasons changed No. 1. Across all final top 25s, 182 teams entered, 182 left and 879 changed position while remaining in the top 25.
- Set 315 completed, NCAA-round-tagged games to neutral (2003 × 63, 2004 × 63, 2005 × 63, 2006 × 63, 2007 × 63). Other competitions and untagged games were left as recorded.
- The 42 same-orientation final pairs in 2012–13 account for 84 rows. Unordered matching also found two reversed pairs in 2003 and 2005, for 44 final pairs in total, plus 12 final/empty pairs. The extra 2003 pair has identical team scores. [America East confirms Hartford 59–47 over Stony Brook](https://americaeast.com/news/2006/11/28/696978.aspx).

### Changed No. 1 teams

| Season | Baseline | Repaired |
|---|---|---|
| 1957 | Louisville | Kansas |
| 1960 | Ohio State | Cincinnati |
| 1980 | Kentucky | Louisville |
| 1983 | Virginia | Houston |

### Restored national champions

| Season | Team | Repaired rank | D-I record |
|---|---|---:|---|
| 1950 | City College of New York | 10 | 17–5 |
| 1952 | Kansas | 3 | 23–2 |
| 1980 | Louisville | 1 | 27–2 |
| 1986 | Louisville | 5 | 30–6 |
| 1988 | Kansas | 12 | 22–8 |

## Roster inference and limits

For each ending year before 1997, count completed appearances for each school on either side, excluding sides marked non-D-I. Admit a missing W0 team only with at least 14 appearances and an existing provider identity. Fourteen is a schedule-density heuristic. It can miss short schedules and admit teams transitioning divisions. It recovers members of missing conference rosters without inferring league names from incomplete conference flags. Added rows use the unassigned conference sentinel. This requires membership review before any historical release.

The one exception is the 1950 champion City College of New York. All 23 games in its retained baseline ledger agree on previously unbound provider ID 393. Its championship entry establishes eligibility despite the non-D-I flags. The temporary copy binds that ID for replay and admits only that season. No public slug was assigned. The replay uses ledger opponent IDs and only counts games between two roster members in D-I records.

## Duplicate decisions

All 14 discrepant pairs are below. Scores are in the named team order, even when the provider reversed the sides. Only two pairs have competing scores. The other twelve have one unscored preview at exactly the same tip with no issued pick. The retained final is the sole score in those cases. No score conflict remains unresolved. The manifest pins both provider IDs, teams, UTC tip and both score states. For equal scores it keeps the smaller provider ID. Unexpected score changes abort the run. [UAB’s recap](https://uabsports.com/news/2004/12/22/USC_Needs_Late_Three_To_Hold_Off_UAB_Comeback) places USC’s 81–78 result against UAB the next day, also retained as game 118601.

| UTC tip | Team order | Kept ID and score | Dropped ID and score | Evidence |
|---|---|---|---|---|
| 2003-03-22T00:30 | Temple / Boston College | 132050 75–62 | 132051 unscored | Only final |
| 2003-03-22T01:00 | Iowa State / Iowa | 132054 53–54 | 132053 unscored | Only final |
| 2003-03-24T00:00 | Siena / Western Michigan | 132081 68–62 | 132080 unscored | Only final |
| 2003-03-25T00:30 | St. John's / Virginia | 132090 73–63 | 132092 unscored | Only final |
| 2003-03-25T01:00 | Iowa / Georgia Tech | 132093 78–79 | 132097 unscored | Only final |
| 2003-03-25T01:00 | Minnesota / Hawai'i | 132095 84–70 | 132096 unscored | Only final |
| 2003-03-27T00:00 | North Carolina / Georgetown | 132100 74–79 | 132101 unscored | Only final |
| 2004-12-22T05:30 | Indiana State / USC | 118538 64–68 | 118539 78–81 | [School record](https://usctrojans.com/game-center/1905) |
| 2012-11-09T22:00 | UTSA / Morgan State | 71901 59–71 | 71900 unscored | Only final |
| 2012-11-11T21:15 | Morgan State / Holy Cross | 72095 73–74 | 72094 unscored | Only final |
| 2012-11-21T21:30 | Samford / Toledo | 72672 69–82 | 72671 unscored | Only final |
| 2012-11-22T07:00 | Alaska Anchorage / Belmont | 72724 60–74 | 72723 unscored | Only final |
| 2012-11-23T22:00 | Utah Valley / South Carolina Upstate | 72766 50–75 | 72765 unscored | Only final |
| 2012-12-23T21:00 | New Orleans / Boise State | 74036 51–67 | 74035 49–67 | [School record](https://privateersports.com/sports/mens-basketball/stats/2012-13/boise-state/boxscore/7385) |

## Remaining coverage gaps

Each row compares the champion’s stored completed games across **all** divisions to its full season total from [ESPN via ABC11](https://abc11.com/post/ncaa-mens-basketball-championship-time-winners-list/14545487/) and [D1SportsNet](https://d1sportsnet.com/mens-basketball/records/champsm.php). These are lower bounds on missing games. Matching totals cannot prove a schedule complete. Other teams and years may have gaps. No missing score was synthesized. Any metered provider pull to investigate these seasons requires separate owner authorization and may still lack the games.

| Year | Champion | Stored | Expected | Short |
|---|---|---:|---:|---:|
| 1949 | Kentucky | 4 | 34 | 30 |
| 1950 | City College of New York | 23 | 29 | 6 |
| 1951 | Kentucky | 27 | 34 | 7 |
| 1952 | Kansas | 25 | 31 | 6 |
| 1954 | La Salle | 16 | 30 | 14 |
| 1955 | San Francisco | 25 | 29 | 4 |
| 1956 | San Francisco | 23 | 29 | 6 |
| 1957 | North Carolina | 21 | 32 | 11 |
| 1959 | California | 28 | 29 | 1 |
| 1961 | Cincinnati | 28 | 30 | 2 |
| 1962 | Cincinnati | 26 | 31 | 5 |
| 1963 | Loyola Chicago | 23 | 31 | 8 |
| 1964 | UCLA | 26 | 30 | 4 |
| 1965 | UCLA | 28 | 30 | 2 |
| 1966 | UTEP | 21 | 29 | 8 |
| 1967 | UCLA | 29 | 30 | 1 |
| 1968 | UCLA | 29 | 30 | 1 |
| 1969 | UCLA | 29 | 30 | 1 |
| 1971 | UCLA | 29 | 30 | 1 |
| 1973 | UCLA | 28 | 30 | 2 |
| 1974 | NC State | 22 | 31 | 9 |
| 1975 | UCLA | 30 | 31 | 1 |
| 1976 | Indiana | 31 | 32 | 1 |
| 1977 | Marquette | 31 | 32 | 1 |
| 1978 | Kentucky | 31 | 32 | 1 |
| 1979 | Michigan State | 28 | 32 | 4 |
| 1980 | Louisville | 29 | 36 | 7 |
| 1981 | Indiana | 32 | 35 | 3 |
| 1982 | North Carolina | 23 | 34 | 11 |
| 1983 | NC State | 30 | 36 | 6 |
| 1984 | Georgetown | 27 | 37 | 10 |
| 1985 | Villanova | 28 | 35 | 7 |
| 1986 | Louisville | 36 | 39 | 3 |
| 1987 | Indiana | 32 | 34 | 2 |
| 1988 | Kansas | 30 | 38 | 8 |
| 1989 | Michigan | 29 | 37 | 8 |
| 1990 | UNLV | 36 | 40 | 4 |
| 1991 | Duke | 35 | 39 | 4 |
| 1992 | Duke | 32 | 36 | 4 |
| 1993 | North Carolina | 30 | 38 | 8 |
| 1994 | Arkansas | 30 | 34 | 4 |
| 1995 | UCLA | 32 | 33 | 1 |
| 1996 | Kentucky | 27 | 36 | 9 |
| 1997 | Arizona | 29 | 34 | 5 |
| 1998 | Kentucky | 29 | 39 | 10 |
| 1999 | UConn | 32 | 36 | 4 |
| 2000 | Michigan State | 32 | 39 | 7 |

## D-I record changes from duplicate removal

All changes after the roster inference window are listed here. Earlier records also change as previously excluded opponents qualify for the D-I replay.

| Season | Team | Baseline | Repaired |
|---|---|---|---|
| 2003 | Hartford | 15–13 | 14–13 |
| 2003 | Stony Brook | 11–16 | 11–15 |
| 2005 | Indiana State | 11–21 | 11–20 |
| 2005 | USC | 13–16 | 12–16 |
| 2012 | Auburn | 16–16 | 15–16 |
| 2012 | Cal Poly | 14–16 | 14–15 |
| 2012 | Central Connecticut | 13–17 | 13–16 |
| 2012 | Dartmouth | 4–26 | 4–25 |
| 2012 | Hawai'i | 15–17 | 15–16 |
| 2012 | Louisiana Tech | 16–17 | 16–16 |
| 2012 | NC State | 24–14 | 24–13 |
| 2012 | New Mexico State | 25–10 | 24–10 |
| 2012 | Oklahoma | 16–16 | 15–16 |
| 2012 | San Francisco | 19–12 | 18–12 |
| 2012 | Santa Clara | 6–23 | 6–22 |
| 2012 | Southern Miss | 24–9 | 23–9 |
| 2012 | UC Irvine | 10–20 | 10–19 |
| 2012 | UC Santa Barbara | 19–10 | 18–10 |
| 2012 | Vanderbilt | 26–11 | 25–11 |
| 2012 | Yale | 18–9 | 17–9 |
| 2013 | Arizona State | 23–13 | 22–13 |
| 2013 | Arkansas | 19–13 | 19–12 |
| 2013 | Arkansas-Pine Bluff | 17–15 | 16–14 |
| 2013 | Boise State | 20–12 | 19–11 |
| 2013 | Butler | 27–9 | 26–9 |
| 2013 | Cal State Bakersfield | 10–17 | 10–16 |
| 2013 | Cal State Northridge | 13–17 | 12–17 |
| 2013 | California | 22–12 | 21–12 |
| 2013 | Charlotte | 23–12 | 21–12 |
| 2013 | Colorado State | 25–9 | 24–9 |
| 2013 | Creighton | 29–8 | 28–8 |
| 2013 | Duke | 31–6 | 30–6 |
| 2013 | Eastern Illinois | 11–20 | 10–20 |
| 2013 | Eastern Washington | 10–21 | 10–20 |
| 2013 | George Mason | 21–15 | 20–15 |
| 2013 | Georgia Southern | 13–19 | 12–19 |
| 2013 | Georgia Tech | 16–16 | 16–15 |
| 2013 | Hawai'i | 17–15 | 16–15 |
| 2013 | Hofstra | 6–26 | 6–25 |
| 2013 | Houston Christian | 13–17 | 11–17 |
| 2013 | Indiana | 29–8 | 29–7 |
| 2013 | Iowa | 26–13 | 25–13 |
| 2013 | Louisiana Tech | 27–7 | 26–7 |
| 2013 | Louisville | 36–5 | 35–5 |
| 2013 | Loyola Chicago | 15–15 | 14–15 |
| 2013 | Manhattan | 14–19 | 14–18 |
| 2013 | Maryland Eastern Shore | 2–29 | 2–26 |
| 2013 | Michigan | 32–8 | 30–8 |
| 2013 | Minnesota | 21–14 | 21–13 |
| 2013 | Mississippi Valley State | 5–24 | 5–23 |
| 2013 | New Orleans | 4–20 | 4–18 |
| 2013 | North Carolina Central | 19–10 | 19–9 |
| 2013 | North Florida | 13–19 | 12–19 |
| 2013 | Northeastern | 21–14 | 20–13 |
| 2013 | Northern Iowa | 18–14 | 18–13 |
| 2013 | Notre Dame | 25–11 | 25–10 |
| 2013 | Pittsburgh | 24–10 | 24–9 |
| 2013 | Portland | 9–22 | 9–21 |
| 2013 | Richmond | 19–16 | 19–15 |
| 2013 | SMU | 13–17 | 13–16 |
| 2013 | Saint Joseph's | 18–14 | 17–14 |
| 2013 | San Diego State | 22–11 | 21–11 |
| 2013 | South Alabama | 16–13 | 16–12 |
| 2013 | South Carolina | 14–18 | 13–18 |
| 2013 | South Dakota | 9–20 | 8–20 |
| 2013 | Syracuse | 30–11 | 30–10 |
| 2013 | Temple | 25–10 | 24–10 |
| 2013 | Tennessee State | 18–13 | 17–13 |
| 2013 | Texas State | 11–23 | 11–22 |
| 2013 | Troy | 12–22 | 12–21 |
| 2013 | Tulane | 19–14 | 18–14 |
| 2013 | Tulsa | 15–17 | 15–16 |
| 2013 | UC Riverside | 4–25 | 4–24 |
| 2013 | UT Rio Grande Valley | 12–17 | 12–16 |
| 2013 | Utah Valley | 11–18 | 10–18 |
| 2013 | Wagner | 20–12 | 19–12 |
| 2013 | West Virginia | 13–20 | 13–19 |
| 2013 | Western Kentucky | 19–17 | 19–16 |
| 2013 | Wisconsin | 22–13 | 22–12 |

## Final top-25 movement

Every team changing rank into, within or out of the top 25 is listed in repaired rank order. Added counts cover the entire roster. Seasons with neither change are omitted.

| Season | Added | Team and rank, baseline → repaired |
|---|---:|---|
| 1950 | 15 | Western Kentucky 7→6, Kentucky 6→7, Kansas State absent→9, City College of New York absent→10, Bowling Green 12→11, St. John's 9→12, Villanova 10→13, Cincinnati 11→14, Indiana 13→15, San Francisco 14→16, Duquesne 15→17, Kansas absent→18, Wisconsin 16→19, BYU absent→20, Vanderbilt 18→21, Illinois 17→22, Saint Louis 19→23, UCLA 20→24, Toledo 21→25, Syracuse 22→26, Minnesota 23→27, Louisville 24→28, Oklahoma State 25→29 |
| 1951 | 19 | Kansas State absent→2, Dayton 2→4, BYU absent→5, Cincinnati 5→7, Columbia 4→8, Bradley 7→9, Washington 14→10, NC State 9→11, Long Island University 16→12, Western Kentucky 10→13, Holy Cross 11→14, Kansas absent→15, Iowa 17→16, Villanova 15→17, Oklahoma State 12→18, St. John's 13→19, USC 19→20, Louisville 18→21, La Salle 20→22, UCLA 21→23, Arizona 8→24, Wyoming absent→25, Manhattan 22→27, DePaul 23→28, Minnesota 25→29, Seton Hall 24→32 |
| 1952 | 20 | Kansas State absent→2, Kansas absent→3, Washington 7→4, La Salle 2→5, Illinois 5→6, Duquesne 3→7, St. Bonaventure 4→8, Dayton 6→9, Seton Hall 8→10, Western Kentucky 9→12, Wyoming absent→13, Iowa 12→14, Louisville 10→15, Duke 13→16, West Virginia 14→17, St. John's 15→18, UCLA 17→19, Saint Louis 16→20, DePaul 20→21, Penn State 18→22, Minnesota 24→23, Holy Cross 19→24, Oklahoma State 22→25, Miami (OH) 21→27, Syracuse 25→28, Siena 23→29 |
| 1953 | 20 | Indiana 3→2, La Salle 2→3, Kansas absent→5, Illinois 5→6, Seton Hall 6→7, NC State 7→8, Kansas State absent→9, Duquesne 8→10, Miami (OH) 9→11, Notre Dame 10→12, Seattle U 20→13, Oklahoma State 17→14, Holy Cross 11→15, Minnesota 14→16, BYU absent→17, Western Kentucky 12→18, Dayton 13→19, LSU 15→20, St. John's 16→21, Louisville 18→22, California 19→23, UCLA 22→24, George Washington 21→25, Wisconsin 25→27, Fordham 23→30, Duke 24→31 |
| 1954 | 19 | Illinois 8→5, Notre Dame 5→6, Holy Cross 6→7, Western Kentucky 7→8, UCLA 11→10, NC State 10→11, Iowa 17→12, LSU 14→13, Kansas absent→14, Oklahoma State 19→15, Dayton 12→16, Niagara 15→17, Fordham 13→18, George Washington 16→19, Bowling Green 18→20, Minnesota 20→21, Seattle U 24→22, Wake Forest 21→23, Wisconsin 22→24, Cincinnati 23→26 |
| 1955 | 19 | San Francisco 7→4, Dayton 4→5, Illinois 5→6, UCLA 9→7, Iowa 6→8, Duke 8→9, Louisville 15→14, Utah absent→15, Holy Cross 14→16, Colorado absent→17, Missouri absent→18, Michigan State 17→19, Marquette 16→20, USC 24→21, Cincinnati 18→22, Saint Louis 19→23, Alabama 20→24, Western Kentucky 21→25, Notre Dame 23→26, Northwestern 25→28, Oklahoma State 22→30 |
| 1956 | 19 | Iowa 6→4, Kentucky 4→5, Louisville 5→6, Utah absent→11, Holy Cross 11→12, Cincinnati 12→13, North Carolina 13→14, Temple 14→15, Missouri absent→16, Kansas State absent→17, Ohio State 15→18, SMU absent→19, Saint Louis 16→20, Duquesne 17→21, BYU absent→22, Xavier 19→23, Canisius 21→24, Oklahoma State 18→25, Wake Forest 23→26, Memphis 20→28, George Washington 25→31, La Salle 24→32, Vanderbilt 22→33 |
| 1957 | 19 | Kansas absent→1, Louisville 1→2, Kentucky 2→3, North Carolina 3→4, Kansas State absent→5, SMU absent→8, Dayton 4→9, Michigan State 8→10, Memphis 5→11, Minnesota 14→12, Notre Dame 11→13, St. Bonaventure 10→14, California 16→15, Saint Louis 9→16, Bradley 12→17, Indiana 20→18, Vanderbilt 15→19, Ohio State 17→20, San Francisco 19→21, Iowa State absent→22, Xavier 13→23, Canisius 18→24, West Virginia 21→25, Wake Forest 22→26, Purdue 25→27, Syracuse 24→31, Duquesne 23→32 |
| 1958 | 21 | Kansas absent→4, Seattle U 7→5, Dayton 4→6, Kansas State absent→7, Notre Dame 5→8, West Virginia 6→9, Michigan State 9→10, San Francisco 8→11, North Carolina 10→12, Oklahoma State absent→13, Maryland 11→14, Bradley 12→15, Oregon State 15→16, Niagara 13→17, Xavier 14→18, Duke 16→19, St. Bonaventure 17→20, Iowa State absent→21, Indiana 18→22, Purdue 20→23, Louisville 19→24, California 21→25, Pittsburgh 23→26, Saint Louis 22→27, Western Kentucky 24→31, Fordham 25→32 |
| 1959 | 30 | Kansas State absent→2, Kentucky 2→3, California 3→4, Bradley 4→5, West Virginia 5→7, Saint Louis 7→8, Purdue 10→9, Northwestern 9→10, Auburn 8→11, NC State 18→12, Louisville 12→13, St. John's 15→14, Seattle U 14→15, Indiana 21→16, Illinois 23→17, St. Bonaventure 13→18, Niagara 17→19, Washington 16→20, Michigan 19→21, Mississippi State 11→22, Kansas absent→23, Marquette 20→24, Ohio State 31→25, North Carolina 24→28, Notre Dame 22→30, Virginia Tech 25→32 |
| 1960 | 28 | Cincinnati 2→1, Ohio State 1→2, Saint Louis 11→9, Kentucky 9→10, Providence 10→11, Kansas absent→12, Utah absent→13, Utah State 15→14, Dayton 17→15, Kansas State absent→16, Notre Dame 12→17, St. Bonaventure 13→18, Villanova 14→19, New York University 16→20, USC 20→21, Memphis 19→22, Georgia Tech 18→23, Illinois 21→24, Western Kentucky 22→25, Michigan State 23→27, Washington 25→28, Virginia Tech 24→32 |
| 1961 | 29 | Kansas State absent→6, Kansas absent→7, North Carolina 7→8, Saint Louis 6→9, UCLA 8→10, Louisville 9→11, Dayton 10→12, Iowa 12→13, Utah absent→14, Memphis 11→15, Indiana 20→16, Saint Joseph's absent→17, USC 13→18, Kentucky 14→19, Duke 17→20, Wake Forest 15→21, West Virginia 16→22, Wichita State 18→23, Providence 22→24, Holy Cross 19→25, Eastern Kentucky 24→26, California 25→27, Villanova 21→29, Houston 23→32 |
| 1962 | 29 | Kansas State absent→3, Duke 3→5, Kentucky 5→7, Villanova 7→9, Duquesne 9→10, Wake Forest 10→11, UCLA 11→12, Loyola Chicago 15→13, Utah absent→14, USC 16→15, Holy Cross 12→16, West Virginia 14→17, Mississippi State 13→18, Louisville 17→19, Arizona State absent→20, Wichita State 18→21, Bowling Green 19→22, New York University 26→23, NC State 20→24, Stanford 22→25, Niagara 24→26, Purdue 23→27, Auburn 21→29, Houston 25→37 |
| 1963 | 25 | Colorado absent→8, Kansas State absent→9, Bowling Green 8→10, Stanford 13→11, Illinois 9→12, Arizona State 17→13, Colorado State 10→14, Seattle U 12→15, West Virginia 11→16, New York University 14→17, Utah State 20→18, Marquette 16→19, Kentucky 15→20, Dayton 18→21, Canisius 19→22, Bradley 22→23, Notre Dame 23→24, Saint Louis 31→25, Auburn 25→28, Pittsburgh 21→30, Princeton 24→37 |
| 1964 | 22 | Oregon State 8→7, Kentucky 7→8, Kansas State absent→11, Miami (OH) 11→13, Minnesota 16→14, Oklahoma State absent→15, UTEP 13→16, Seattle U 14→17, Providence 15→18, Colorado absent→19, Drake 21→20, Stanford 22→21, San Francisco 20→22, Vanderbilt 17→23, DePaul 19→24, Utah State 23→25, Ohio 18→26, Davidson 25→28, New Mexico 24→31 |
| 1965 | 23 | Minnesota 9→8, Vanderbilt 8→9, Saint Joseph's absent→11, Providence 15→13, BYU 13→14, Princeton 11→15, Wichita State 17→16, Saint Louis 14→17, Oklahoma State absent→18, Davidson 16→20, Ohio 20→21, Kentucky 18→22, Notre Dame 22→23, Kansas absent→25, Penn State 23→26, DePaul 25→27, UConn 21→28 |
| 1966 | 24 | Saint Joseph's absent→2, UCLA 2→3, Kansas absent→4, BYU 3→5, Duke 4→6, Loyola Chicago 5→7, Michigan 6→8, Western Kentucky 7→10, Dayton 10→11, Tennessee 8→12, Vanderbilt 11→13, UTEP 13→14, Cincinnati 12→15, Syracuse 14→16, Wyoming 15→17, San Francisco 17→18, DePaul 18→19, Houston 16→20, Wichita State 22→21, Illinois 19→22, Iowa 20→23, Villanova 21→25, NC State 25→26, Boston College 23→29 |
| 1967 | 24 | Louisville 3→2, Princeton 2→3, Kansas absent→4, Tennessee 4→5, Duke 5→6, Dayton 6→7, Western Kentucky 7→9, St. John's 14→10, Florida 9→12, North Carolina 10→13, Vanderbilt 12→14, Toledo 13→15, New Mexico 15→16, Michigan State 16→19, Iowa 19→20, Cincinnati 20→21, Temple absent→22, UTEP 27→23, Loyola Chicago 21→24, Pacific 26→25, Utah State 24→26, DePaul 23→28, Kentucky 22→29, Auburn 25→33 |
| 1968 | 25 | Duke 6→5, Princeton 5→6, Dayton 9→7, Boston College 7→8, Louisville 11→9, Tennessee 8→10, Vanderbilt 10→11, Kansas absent→12, Columbia 12→13, Cincinnati 16→15, Ohio State 13→16, Bradley 15→17, USC 17→18, Davidson 18→19, Saint Louis 25→20, Marquette 23→21, Duquesne 20→22, Santa Clara 24→23, New Mexico 19→24, New Mexico State 21→25, Florida 22→27 |
| 1969 | 26 | Drake 6→4, Kentucky 4→5, Boston College 5→6, Illinois 12→10, Villanova 10→11, La Salle absent→12, Tennessee 11→13, Cincinnati 17→14, Ohio State 16→15, Santa Clara 14→16, Columbia 13→17, Temple absent→18, St. Bonaventure 18→19, Kansas absent→20, Princeton 15→21, Louisville 20→22, New Mexico State 19→23, Marquette 21→24, Notre Dame 24→25, Dayton 25→26, USC 23→27, Florida 22→30 |
| 1970 | 27 | Marquette 8→7, Jacksonville 7→8, Cincinnati 14→13, NC State 15→14, Kansas absent→15, Columbia 13→17, Ohio State 17→19, Western Kentucky 19→20, North Carolina 22→21, Washington State 24→22, Houston 20→23, Army 21→24, Davidson 23→28 |
| 1971 | 28 | North Carolina 6→5, Kansas absent→6, Jacksonville 5→7, Kentucky 7→8, South Carolina 8→9, Duke 9→11, Western Kentucky 11→12, Ohio State 12→13, Notre Dame 13→14, Long Beach State 14→15, Fordham 15→16, St. Bonaventure 16→17, Purdue 17→18, Louisville 20→19, Michigan 18→20, Drake 24→22, Tennessee 19→23, Houston 22→24, Pacific 23→25, Hawai'i 25→28 |
| 1972 | 29 | Louisville 6→3, South Carolina 3→5, Louisiana 5→6, Kentucky 12→9, Florida State 9→11, BYU 13→12, Pennsylvania 14→13, St. Bonaventure 16→14, Kansas State absent→16, Houston 11→17, USC 20→18, UTEP 17→19, Washington 24→20, Providence 19→21, Ohio State 21→22, NC State 22→23, New Mexico State 27→24, Oral Roberts 18→25, Tennessee 25→28, Princeton 23→29 |
| 1973 | 27 | Indiana 5→4, Providence 6→5, Maryland 4→6, Saint Joseph's absent→10, Minnesota 10→11, Louisville 11→12, Louisiana 12→13, Memphis 13→14, South Carolina 14→15, Kansas State absent→16, San Francisco 15→17, Notre Dame 17→18, New Mexico 18→19, Houston 19→20, Cincinnati 16→21, Jacksonville 20→22, St. John's 22→23, Arizona State 23→25, Duquesne 21→26, Oral Roberts 25→29 |
| 1974 | 27 | Indiana 7→6, North Carolina 6→7, Marquette 9→8, South Carolina 8→9, Kansas absent→17, Wisconsin 17→19, Vanderbilt 19→20, Kansas State absent→21, Louisville 21→23, Florida State 20→24, Oral Roberts 23→26, UTEP 24→29 |
| 1975 | 27 | Notre Dame 10→7, Arizona State 9→8, Alabama 7→9, North Carolina 8→10, Purdue 15→14, Clemson 14→15, Washington 20→19, Cincinnati 21→20, Oregon State 19→21, Kansas absent→23, Arizona 27→24, UTEP 23→25, UNLV 25→27, Princeton 24→28 |
| 1976 | 35 | UCLA 3→2, North Carolina 2→3, Florida State 16→13, Oregon 15→14, Virginia Tech 13→15, Missouri absent→16, NC State 14→17, Tennessee 19→18, Oregon State 17→19, Western Michigan 18→21, Cincinnati absent→22, Louisville absent→23, Arizona 21→24, Charlotte 22→25, Minnesota 23→26, Wake Forest 24→28, Centenary (LA) 25→38 |
| 1977 | 39 | North Carolina 3→2, UNLV 2→3, Marquette 6→5, UCLA 8→6, Minnesota 5→7, Notre Dame 7→8, Louisville absent→10, Tennessee 10→12, Purdue 12→13, San Francisco 13→14, Indiana 14→15, Kansas State absent→16, Utah 16→18, NC State 15→20, Alabama 18→21, Arkansas absent→22, Houston absent→23, Oral Roberts 20→24, Maryland 21→25, Arizona 23→26, Oregon 25→29, Old Dominion 24→34, Princeton 22→36 |
| 1978 | 40 | Arkansas absent→4, Kansas absent→5, Marquette 5→6, Duke 6→7, Texas absent→8, North Carolina 4→9, Michigan State 7→10, Syracuse 9→11, DePaul 10→12, Wake Forest 12→13, New Mexico 8→14, Indiana 11→15, Louisville absent→16, Houston absent→17, LSU 13→18, NC State 14→19, Florida State absent→20, Purdue 15→21, Minnesota 18→22, Detroit Mercy 16→23, Utah 19→24, Michigan 17→25, San Francisco 21→27, Indiana State 20→28, Pennsylvania 25→29, Rutgers 24→31, Illinois State 23→32, Princeton 22→41 |
| 1979 | 38 | Indiana 9→5, Duke 5→6, Iowa 6→7, Syracuse 7→8, Purdue 8→9, Marquette 12→11, Arkansas absent→12, Louisville absent→13, LSU 11→14, DePaul 13→15, Kentucky 14→16, Texas absent→17, NC State 15→18, San Francisco 17→19, Oregon State 18→20, BYU 16→21, USC 20→22, Ohio State 22→23, Tennessee 21→24, Texas A&M absent→25, Maryland 19→26, Michigan 25→27, Clemson 23→33, Virginia 24→36 |
| 1980 | 34 | Louisville absent→1, Kentucky 1→2, UCLA 2→3, Indiana 5→4, Purdue 3→5, Syracuse 4→6, Ohio State 8→7, Iowa 6→8, North Carolina 7→9, DePaul 12→10, Clemson 9→11, Notre Dame 10→12, NC State 11→13, Illinois 13→14, Duke 14→15, Arizona State 17→16, Maryland 15→17, BYU 20→18, Washington State 18→19, Michigan 19→20, LSU 16→21, Minnesota 21→22, Georgetown 22→23, Missouri absent→24, Michigan State 23→25, Oregon State 24→26, Virginia 25→29 |
| 1981 | 34 | LSU 5→4, Oregon State 4→5, Iowa 7→6, Illinois 9→7, DePaul 6→8, Arizona State 8→9, Louisville absent→11, Notre Dame 11→12, UCLA 12→13, Wyoming 13→14, Maryland 14→15, Kansas absent→18, Wake Forest 15→19, Kansas State absent→20, BYU 18→21, Wichita State 19→22, Tennessee 22→23, Purdue 20→25, Fresno State 21→26, Alabama 25→28, Duke 23→29 |
| 1982 | 34 | Indiana 6→5, DePaul 5→6, Louisville absent→7, UCLA 7→8, Missouri absent→9, Minnesota 8→10, Wichita State 10→11, Wake Forest 9→12, Kentucky 11→13, Iowa 12→14, Kansas State absent→15, Tulsa 15→16, NC State 13→17, Wyoming 14→18, Bradley 20→19, Illinois 16→20, Boston College 18→21, UAB 17→22, Marquette 19→23, Tennessee 21→24, Memphis absent→25, Purdue 24→26, Alabama 23→27, St. John's 25→29, James Madison 22→31 |
| 1983 | 33 | Houston absent→1, Virginia 1→2, Louisville absent→3, North Carolina 2→4, Indiana 3→5, Kentucky 4→6, UCLA 5→7, Missouri absent→8, Iowa 8→9, St. John's 6→10, Arkansas absent→11, NC State 11→12, Syracuse 7→13, Memphis absent→14, Georgetown 9→15, Wichita State 10→16, Fresno State 13→17, Boston College 12→18, Georgia 14→19, UNLV 15→20, Oklahoma absent→21, Alabama 17→22, Ohio State 21→23, LSU 18→24, Villanova 19→25, Oregon State 20→26, Minnesota 22→27, Notre Dame 16→28, Purdue 25→30, Illinois 23→31, Lamar 24→45 |
| 1984 | 33 | Kentucky 3→2, Georgetown 2→3, Houston absent→5, DePaul 5→6, Oklahoma absent→7, UNLV 6→8, Maryland 7→9, Virginia 9→10, Indiana 8→11, Louisville absent→12, Wake Forest 11→13, Purdue 10→14, Michigan 13→15, Arkansas absent→16, Memphis absent→17, Syracuse 12→18, Tulsa 17→19, Fresno State 16→20, Auburn 23→21, Duke 18→23, Temple 15→24, Lamar 14→25, Illinois State 20→26, Villanova 21→27, St. John's 19→28, Boston College 24→32, Notre Dame 25→35 |
| 1985 | 35 | Michigan 4→3, St. John's 3→4, Oklahoma absent→6, Duke 6→7, Memphis absent→8, Georgia Tech 8→9, Iowa 7→10, Villanova 10→12, NC State 9→13, Alabama 12→14, Indiana 13→15, VCU 15→16, Michigan State 18→17, Maryland 14→18, DePaul 16→19, Virginia Tech absent→20, Kansas absent→21, Syracuse 19→22, Kentucky 21→23, Louisiana Tech 17→24, Purdue 22→26, UNLV 20→27, LSU 24→28, Notre Dame 23→32 |
| 1986 | 34 | Kansas absent→2, North Carolina 2→3, Michigan 3→4, Louisville absent→5, Kentucky 5→6, Syracuse 4→7, Illinois 6→9, Georgetown 7→10, Michigan State 9→11, Memphis absent→12, Indiana 11→13, Notre Dame 10→14, St. John's 12→15, Auburn 15→16, Alabama 14→17, Iowa 13→18, Oklahoma absent→20, Purdue 16→21, LSU 21→22, UNLV 20→23, Virginia 17→24, Georgia 23→25, Navy 18→26, Cleveland State 22→27, Maryland 24→28, Temple 25→30 |
| 1987 | 37 | Purdue 8→7, Alabama 7→8, Oklahoma absent→13, Michigan 13→14, Pittsburgh 14→15, Clemson 15→16, Ohio State 16→17, Kansas absent→18, Memphis absent→19, Providence 17→20, Temple 18→21, Notre Dame 19→22, Auburn 21→23, St. John's 20→24, Virginia 22→25, Arizona 23→26, UCLA 24→27, Georgia Tech 25→31 |
| 1988 | 37 | Oklahoma absent→2, Purdue 4→3, Duke 3→4, North Carolina 2→5, Michigan 5→6, Syracuse 6→7, Temple 7→8, Iowa 8→9, Illinois 9→10, Kentucky 10→11, Kansas absent→12, UNLV 11→13, Indiana 12→14, Pittsburgh 13→15, Kansas State absent→16, Louisville absent→17, Missouri absent→18, NC State 14→19, DePaul 15→20, Bradley 16→21, Georgetown 17→22, Florida 18→23, Georgia Tech 21→24, Auburn 20→25, Vanderbilt 19→26, Villanova 22→27, Wyoming 25→28, Rhode Island 24→29, Notre Dame 23→30 |
| 1989 | 37 | Oklahoma absent→6, Syracuse 6→7, Indiana 7→8, Seton Hall 8→9, Georgetown 9→10, Missouri absent→11, NC State 10→13, UNLV 11→14, Stanford 13→15, Louisville absent→16, Purdue 14→17, Florida State absent→18, Providence 16→20, West Virginia 15→21, Arkansas absent→22, Oregon State 22→23, UCLA 23→24, Temple 17→25, Saint Mary's 20→26, Georgia Tech 21→27, Vanderbilt 25→28, South Alabama 24→34, La Salle 18→35 |
| 1990 | 38 | Oklahoma absent→2, Kansas absent→3, Georgetown 2→4, Arizona 3→5, Duke 4→6, Michigan 5→7, Illinois 7→8, Louisville absent→9, UConn 6→10, Arkansas absent→11, North Carolina 8→12, Purdue 10→13, Syracuse 9→14, Georgia Tech 11→15, Minnesota 14→16, Michigan State 15→17, Alabama 13→18, Clemson 12→19, Indiana 19→20, NC State 16→21, Missouri absent→22, Loyola Marymount 18→23, La Salle 17→24, Ohio State 21→25, LSU 20→26, St. John's 22→28, Oregon State 24→29, Providence 23→30, Xavier 25→32 |
| 1991 | 37 | Arkansas absent→4, Kansas absent→5, Indiana 4→6, Arizona 5→7, Oklahoma State absent→8, Ohio State 6→9, LSU 8→10, Syracuse 7→12, UCLA 9→13, Georgia Tech 10→14, Seton Hall 12→15, NC State 14→16, Nebraska 29→17, UConn 13→18, Georgia 15→19, Missouri absent→20, Oklahoma absent→21, Pittsburgh 16→22, Georgetown 18→23, Wake Forest 17→24, Temple 20→25, Michigan State 24→26, Virginia 19→27, Alabama 22→28, St. John's 23→30, DePaul 21→31, Purdue 25→32 |
| 1992 | 33 | Kansas absent→3, Ohio State 3→4, Arizona 4→5, UNLV 5→6, Cincinnati absent→7, Arkansas 6→8, Kentucky 8→9, North Carolina 7→10, Oklahoma State absent→11, UCLA 10→12, Oklahoma absent→13, LSU 9→14, Michigan 11→15, Missouri absent→16, Iowa 14→17, Virginia 13→18, Florida State 12→19, Seton Hall 18→20, Michigan State 16→21, Georgia Tech 15→22, UConn 20→23, Georgetown 19→24, Stanford 23→25, St. John's 22→26, Wake Forest 17→27, Massachusetts 21→28, Alabama 24→29, BYU 25→31 |
| 1993 | 28 | Kansas absent→5, Cincinnati absent→6, Michigan 5→7, Arizona 7→8, Vanderbilt 6→9, Arkansas 8→10, Florida State 10→11, Seton Hall 9→12, Iowa 11→13, Wake Forest 12→14, Oklahoma State absent→15, Minnesota 13→16, Oklahoma absent→17, Iowa State absent→18, Virginia 14→19, Louisville absent→20, BYU 15→21, Marquette absent→22, Western Kentucky 16→23, Syracuse 17→24, Michigan State 19→25, Georgetown 23→26, UNLV 24→27, Utah 22→28, St. John's 25→29, Massachusetts 18→30, New Orleans 20→35, West Virginia 21→39 |
| 1994 | 35 | Purdue 6→5, Kansas absent→6, UConn 5→7, Oklahoma State absent→8, Kentucky 7→9, Missouri absent→10, Louisville absent→11, Minnesota 8→12, Michigan 10→13, Indiana 13→14, Syracuse 9→15, Florida 11→16, Illinois 12→17, Temple 17→18, Boston College 14→19, Providence 15→20, Texas absent→21, Marquette absent→22, Massachusetts 16→23, Michigan State 19→24, UAB absent→25, Georgetown 18→27, Vanderbilt 20→28, UCLA 21→29, Wisconsin 25→30, Maryland 22→31, Wake Forest 24→33, Villanova 23→35 |
| 1995 | 32 | Oklahoma State absent→5, Kansas absent→6, Massachusetts 5→7, Maryland 6→8, Virginia 7→9, Wake Forest 9→10, Arizona 8→11, Purdue 11→14, Mississippi State 14→15, Villanova 10→16, Saint Louis absent→17, Syracuse 15→18, Texas absent→19, Cincinnati absent→20, Indiana 17→21, Iowa 16→22, Oklahoma absent→23, Duke 19→24, Virginia Tech absent→25, Alabama 22→26, Tulsa 21→28, Georgetown 20→29, Utah 18→30, Georgia Tech 24→32, Arizona State 25→34, Minnesota 23→35 |
| 1996 | 18 | Kansas absent→3, Cincinnati 3→4, Massachusetts 4→5, Georgetown 5→6, Purdue 10→7, Villanova 6→10, North Carolina 7→13, Indiana 13→14, Utah 14→15, Georgia Tech 15→16, Iowa 16→17, UCLA 17→18, Texas Tech absent→19, Penn State 18→20, Louisville 22→21, Duke 19→22, Michigan 21→23, Marquette 23→25, Stanford 20→26, Boston College 25→28 |
| 1997 | 0 | Minnesota 4→3, Duke 3→4, Cincinnati 7→6, Wake Forest 6→7, Tulsa 18→17, Villanova 17→18, Illinois 20→19, Florida State 19→20, Iowa State 34→21, Xavier 21→22, Oklahoma 36→23, California 22→24, Purdue 27→25, Indiana 25→26, Providence 23→27, Rhode Island 24→29 |
| 1998 | 0 | Cincinnati 11→10, Illinois 13→11, TCU 10→13, Ole Miss 16→15, Clemson 15→16, Oklahoma State 26→22, New Mexico 22→24, Syracuse 24→25, Indiana 25→26 |
| 1999 | 0 | Michigan State 5→4, Maryland 4→5, Arizona 17→16, Miami 16→17, Iowa 19→18, Indiana 18→19, Arkansas 24→23, Xavier 23→24 |
| 2000 | 0 | Cincinnati 4→3, Stanford 3→4, Tennessee 10→9, Maryland 9→10, Iowa State 16→14, Arizona 14→15, Purdue 15→16, Oklahoma 20→19, North Carolina 19→20, Wisconsin 23→22, UConn 22→23, Kansas 26→24, Gonzaga 24→26 |
| 2001 | 0 | Cincinnati 14→13, Temple 13→14, Charlotte 27→25, Gonzaga 25→27 |
| 2002 | 0 | Marquette 21→18, Pittsburgh 18→20, Notre Dame 20→21, Alabama 24→23, Xavier 23→24, Memphis 26→25, Gonzaga 25→26 |
| 2003 | 0 | Pittsburgh 5→4, Duke 4→5, Texas 11→8, Syracuse 8→9, Florida 9→10, Louisville 10→11, Mississippi State 14→13, Marquette 15→14, Michigan State 13→15, Xavier 19→17, Georgia 17→18, Wisconsin 20→19, UConn 18→20, Oklahoma State 26→25, Saint Joseph's 25→27 |
| 2004 | 0 | Oklahoma State 4→3, Kentucky 3→4, Saint Joseph's 6→5, Wisconsin 5→6, Georgia Tech 8→7, Gonzaga 7→8, Kansas 11→9, Pittsburgh 9→10, Illinois 10→11, Stanford 14→13, Mississippi State 13→14, Texas 19→15, NC State 17→16, Cincinnati 16→17, Louisville 15→18, Wake Forest 18→19, Maryland 22→21, Arizona 21→22 |
| 2005 | 0 | Oklahoma State 8→6, Michigan State 6→8, UConn 13→12, Villanova 12→13, Wisconsin 19→17, Syracuse 20→19, NC State 17→20, Boston College 25→24, Mississippi State 24→25 |
| 2006 | 0 | Memphis 7→6, Kansas 6→7, UCLA 11→10, LSU 10→11, Kentucky 20→19, Arizona 19→20, Tennessee 23→22, West Virginia 22→23, Michigan State 26→24, NC State 24→25, George Mason 25→27 |
| 2007 | 0 | Maryland 12→11, Pittsburgh 11→12, Kentucky 14→13, Villanova 13→14, Texas 18→16, Notre Dame 19→18, Michigan State 16→19, Oregon 22→20, Georgia Tech 20→21, Tennessee 21→22, Arizona 25→23, Mississippi State 23→24, Clemson 26→25, Xavier 24→29 |
| 2008 | 0 | Washington State 19→18, Pittsburgh 18→19 |
| 2009 | 0 | Missouri 11→10, Villanova 10→11 |
| 2010 | 0 | Missouri 25→23, Tennessee 23→24, Clemson 24→25 |
| 2011 | 0 | Kansas State 27→25, UNLV 25→27 |
| 2012 | 0 | Missouri 9→8, Florida 8→9, Indiana 16→15, Vanderbilt 15→16 |
| 2013 | 0 | Indiana 5→4, Duke 4→5, Wisconsin 14→11, Miami 11→14, North Carolina 18→16, Creighton 16→18, Missouri 25→24, NC State 24→25 |
| 2014 | 0 | North Carolina 22→21, San Diego State 21→22 |
| 2017 | 0 | Cincinnati 22→21, Saint Mary's 21→22 |
| 2021 | 0 | Wisconsin 14→13, Colorado 13→14 |
| 2023 | 0 | Marquette 10→9, Arizona 9→10 |
