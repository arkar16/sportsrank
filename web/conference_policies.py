"""Conference seeding procedures for the active release. Basketball years are ending years.

Each entry links the league's procedure or a member's published copy. Stop at the
first required input the release cannot establish. A later criterion applies only
when the preceding one is known to be equal.
"""

from dataclasses import dataclass
from enum import Enum


class Step(Enum):
    HEAD = "head-to-head winning percentage"
    ROUND_ROBIN = "head-to-head if all tied teams met"
    UNBEATEN = "round-robin record or a win over every tied team"
    SWEEP = "round-robin record or a sweep of wins or losses"
    DOUBLE_SWEEP = "balanced mini-conference or a two-game sweep of every tied opponent"
    COMMON = "record against all common conference opponents"
    RANKED = "record down the conference standings"
    RANKED_COMMON = "record down the standings against common opponents"
    EQUAL_GAMES = "record down the standings against equally played common groups"
    CATCHABLE = "advantage against ranked opponents after allowing for unequal games"
    RANKED_WINS = "wins down the standings against common opponents"
    SOS = "combined conference record of conference opponents"
    MEAN_SOS = "average conference winning percentage of conference opponents"
    DIVISION = "division record"
    DIVISION_ORDER = "record down the division standings"
    CROSS_DIVISION = "common opponents in the other division"
    WINS = "conference wins"
    GAMES = "conference games played"
    WINS_12 = "wins in a twelve-game season, excluding exempt games"
    ROAD = "conference road record"
    ROAD_ORDER = "conference road record down the standings"
    ROAD_CUTOFF = "conference road record for the final qualifying place"
    NONLEAGUE = "Division I nonconference record"
    D1_RECORD = "record against all Division I opponents"
    POINTS = "head-to-head scoring margin"
    COMMON_POINTS = "scoring margin against common conference opponents"
    SEC_MARGIN = "capped relative scoring margin"
    NET = "the conference-designated NCAA NET ranking"
    CFP = "the pre-final-week CFP ranking"
    COMPOSITE = "the conference computer rankings"
    SSA = "the SportSource Analytics rating"
    SUCCESS = "the SportSource Analytics Team Success Ranking"
    DI_OPP = "the final record of all Division I opponents"
    DRAW = "conference draw"
    UNVERIFIED = "confirmation of the conference procedure"


@dataclass(frozen=True)
class Policy:
    source: str
    steps: tuple[Step, ...]
    multi: tuple[Step, ...] = ()
    # Some leagues seed one team and reconsider the entire remaining pool.
    reduction: str = "split"
    # Standings comparisons use original tied groups, previously seeded teams,
    # or groups separated by head-to-head alone, as specified by the league.
    comparison: str = "group"
    record: str = "percentage"
    alternate: str = ""

    @property
    def seeding_verified(self):
        return self.steps[0] != Step.UNVERIFIED


S = Step
FOOTBALL = {
    "big-ten": Policy(
        "https://bigten.org/sports/2026/11/10/FB_1110261447.aspx",
        (S.UNBEATEN, S.COMMON, S.RANKED_COMMON, S.SOS, S.SSA, S.DRAW), reduction="big-ten"),
    "sec": Policy(
        "https://storage.googleapis.com/secsports-prod/upload/2024/10/29/f6fc7cd9-3031-4357-8754-80bfa4b9c4c0.pdf",
        (S.SWEEP, S.COMMON, S.RANKED_COMMON, S.MEAN_SOS, S.SEC_MARGIN, S.DRAW),
        reduction="football", comparison="head"),
    "acc": Policy(
        "https://s3.amazonaws.com/sidearm.sites/acc.sidearmsports.com/documents/2026/7/15/ACC_Football_Tiebreaker_Policy_Jully_2026.pdf",
        (S.SWEEP, S.SUCCESS, S.DRAW), reduction="one", alternate="acc"),
    "big-12": Policy(
        "https://big12sports.com/sports/2024/9/6/FB_0906243427.aspx?path=football",
        (S.UNBEATEN, S.COMMON, S.RANKED_COMMON, S.SOS, S.WINS_12, S.SSA, S.DRAW),
        reduction="one"),
    "pac-12": Policy(
        "https://pac-12.com/news/2026/9/3/pac-12-announces-commercial-and-operational-updates-ahead-of-its-2026-football-season-kickoff.aspx",
        (S.HEAD, S.RANKED_COMMON, S.COMMON, S.CFP, S.SSA, S.DRAW),
        (S.ROUND_ROBIN, S.COMMON, S.RANKED_COMMON, S.SOS, S.SSA, S.DRAW), reduction="one"),
    "american-athletic": Policy(
        "https://s3.amazonaws.com/sidearm.sites/theamerican.sidearmsports.com/documents/2026/9/30/26_FB_Tiebreakers.pdf",
        (S.UNBEATEN, S.COMPOSITE), reduction="football", alternate="american"),
    "mid-american": Policy(
        "https://getsomemaction.com/sports/2025/11/12/FB_1112255434.aspx",
        (S.SWEEP, S.SOS, S.SSA, S.DRAW), reduction="football"),
    "conference-usa": Policy(
        "https://s3.amazonaws.com/sidearm.sites/conferenceusa.com/documents/2024/9/19/CUSA_FB_Championship_Game_Tiebreaker_Policy.pdf",
        (S.HEAD, S.COMMON, S.EQUAL_GAMES, S.COMPOSITE, S.SOS, S.DRAW), reduction="one", alternate="cusa"),
    "mountain-west": Policy(
        "https://themw.com/documents/2026/11/17/MW_Football_Championship_Tiebreaking_Procedures.pdf",
        (S.SWEEP, S.COMPOSITE), reduction="football"),
    "sun-belt": Policy(
        "https://sunbeltsports.org/sports/2018/8/30/FB_Tie-Breakers.aspx",
        (S.HEAD, S.DIVISION, S.DIVISION_ORDER, S.CROSS_DIVISION, S.COMPOSITE),
        reduction="progressive"),
}

# No American, Mountain West, Sun Belt or Pac-12 team appeared in the applicable
# November 24 poll. No CFP-ranked winner or Mountain West immunity can precede
# those conferences' computer comparison in the 2026 final-week scenarios.
# https://collegefootballplayoff.com/news/2026/11/24/rankings
SUN_BELT_EAST = frozenset(("App State", "Coastal Carolina", "Georgia Southern", "Georgia State",
                           "James Madison", "Marshall", "Old Dominion"))
SUN_BELT_WEST = frozenset(("Arkansas State", "Louisiana", "Louisiana Tech", "UL Monroe",
                           "South Alabama", "Southern Miss", "Troy"))

BASKETBALL = {
    "a-10": Policy("https://atlantic10.com/news/2015/2/21/209901106.aspx",
                   (S.HEAD, S.RANKED_COMMON, S.DRAW), record="extremes"),
    "acc": Policy("https://theacc.com/sports/2017/12/15/MBB_1215171609.aspx",
                  (S.HEAD, S.RANKED_COMMON, S.DRAW)),
    "am-east": Policy("https://americaeast.com/news/2024/3/2/MBB_3224.aspx",
                      (S.HEAD, S.RANKED, S.ROAD, S.NET), comparison="seeded"),
    "american": Policy(
        "https://s3.amazonaws.com/sidearm.sites/theamerican.sidearmsports.com/documents/2022/11/7/2022_23_MBB_Media_Guide.pdf",
        (S.HEAD, S.CATCHABLE, S.RANKED, S.DRAW), record="perfect-wins"),
    "asun": Policy("https://asunsports.org/standings.aspx?standings=243",
                   (S.HEAD, S.RANKED, S.NET)),
    "big-12": Policy("https://big12sports.com/sports/2011/6/22/1520896.aspx?path=mbball",
                     (S.HEAD, S.RANKED, S.ROAD, S.ROAD_ORDER, S.DRAW), comparison="pair-head"),
    "big-east": Policy(
        "https://s3.amazonaws.com/sidearm.sites/bigeast.com/documents/2025/2/18/tiebreakers.pdf",
        (S.HEAD, S.RANKED_COMMON, S.WINS, S.RANKED_WINS, S.NET, S.DRAW)),
    "big-sky": Policy(
        "https://s3.amazonaws.com/sidearm.sites/bigskyconf.com/documents/2026/9/29/2026_27_Code_9_29_26.pdf",
        (S.HEAD, S.RANKED, S.NET, S.DRAW), comparison="seeded"),
    "big-south": Policy("https://bigsouthsports.com/news/2015/7/2/MBB_0703150702844.aspx?path=mbball",
                        (S.HEAD, S.RANKED, S.DRAW)),
    "big-ten": Policy("https://img.boostsport.ai/boost-cms/2026-Big-Ten-MBB-Tournament-Tiebreakers.pdf",
                      (S.HEAD, S.RANKED, S.DI_OPP, S.NET), reduction="continue"),
    "big-west": Policy("https://s3.amazonaws.com/bigwest.org/documents/2021/9/13/Section_6_Mens_Basketball.pdf",
                       (S.HEAD, S.RANKED_COMMON, S.ROAD_CUTOFF, S.NET), comparison="seeded"),
    "caa": Policy("https://caasports.com/sports/2022/2/25/MBB_0225223020.aspx",
                  (S.HEAD, S.RANKED_COMMON, S.NET), comparison="seeded"),
    "cusa": Policy(
        "https://s3.amazonaws.com/sidearm.sites/conferenceusa.com/documents/2017/3/1/MBKnotebook17_301.pdf",
        (S.HEAD, S.RANKED, S.DRAW)),
    "horizon": Policy("https://horizonleague.org/sports/2019/2/26/MBB_0226194917.aspx",
                      (S.HEAD, S.RANKED, S.NET), comparison="head-seeded"),
    "ivy": Policy("https://ivyleague.com/sports/2024/2/13/MBB_0213244341.aspx",
                  (S.HEAD, S.RANKED, S.NET, S.DRAW), comparison="head-seeded"),
    "mac": Policy("https://getsomemaction.com/sports/2023/2/24/BSK_0224232059.aspx",
                  (S.HEAD, S.RANKED_COMMON, S.DRAW), comparison="seeded"),
    "meac": Policy(
        "https://s3.amazonaws.com/sidearm.sites/meac.sidearmsports.com/documents/2026/1/26/2026_20Basketball_20Tournament_20Manual_20as_20of_201_2026_2026.pdf",
        (S.HEAD, S.RANKED, S.POINTS, S.DRAW),
        (S.HEAD, S.RANKED, S.COMMON_POINTS, S.NONLEAGUE, S.DRAW), record="extremes"),
    "metro": Policy(
        "https://s3.amazonaws.com/sidearm.sites/maacconf.sidearmsports.com/documents/2024/10/11/Basketball_Tiebreaker.pdf",
        (S.HEAD, S.RANKED_COMMON, S.ROAD, S.NET, S.DRAW), record="wins"),
    "mountain-west": Policy(
        "https://s3.amazonaws.com/sidearm.sites/mountainwest.sidearmsports.com/documents/2026/5/26/9869eda9_2025_26_mw_basketball_tiebreaking_scenarios.pdf",
        (S.HEAD, S.RANKED, S.NET), comparison="seeded", record="extremes", reduction="one"),
    "mvc": Policy(
        "https://s3.amazonaws.com/sidearm.sites/mvc.sidearmsports.com/documents/2025/11/11/Arch_Madness_Tournament_Tiebreaker.pdf",
        (S.DOUBLE_SWEEP, S.NET)),
    "nec": Policy("https://necsports.com/sports/2011/9/22/mbball_741.aspx?path=mbball",
                  (S.HEAD, S.RANKED, S.NET), reduction="one"),
    "ovc": Policy("https://ovcsports.com/news/2024/1/4/mens-womens-basketball-tiebreaker.aspx",
                  (S.HEAD, S.RANKED_COMMON, S.DRAW)),
    "pac-12": Policy(
        "https://s3.amazonaws.com/sidearm.sites/pac-12.com/imported/sports/basketball-m/pdf/2019-20/MBB_Weekly_Release_10_31_19.pdf",
        (S.HEAD, S.RANKED, S.D1_RECORD, S.DRAW), reduction="progressive"),
    "patriot": Policy("https://patriotleague.org/standings.aspx?path=mbball",
                      (S.HEAD, S.RANKED, S.NET), comparison="seeded"),
    "sec": Policy("https://storage.googleapis.com/secsports-prod/upload/2026/09/01/3af52a30-7ca6-4e70-9225-c0500b321ec9.pdf",
                  (S.HEAD, S.RANKED, S.POINTS, S.NET), comparison="seeded"),
    "socon": Policy(
        "https://assets.contentstack.io/v3/assets/blt90a281f2ef4c465c/blt403abf4a32197017/669ead41815b2b06cc92feac/5679-2021_Tie_Breaking_Criteria.pdf",
        (S.GAMES, S.HEAD, S.RANKED, S.NET), comparison="seeded", reduction="one"),
    "southland": Policy("https://www.southland.org/news/2013/2/15/GEN_5636.aspx",
                        (S.HEAD, S.RANKED, S.COMPOSITE, S.DRAW)),
    "summit": Policy("https://tommiesports.com/documents/download/2025/2/28/20250301_MBB_GameNotes.pdf",
                     (S.HEAD, S.RANKED, S.NET)),
    "sun-belt": Policy("https://sunbeltsports.org/sports/2014/1/24/BasketballTieBreakers.aspx",
                       (S.ROUND_ROBIN, S.RANKED, S.NET, S.DRAW), reduction="progressive"),
    "swac": Policy("https://swac.org/sports/2021/11/10/MBB_1110212613.aspx",
                   (S.HEAD, S.POINTS, S.RANKED, S.DRAW), comparison="seeded"),
    "uac": Policy("https://uacsports.com/standings.aspx?path=mbball", (S.UNVERIFIED,)),
    "wcc": Policy("https://wccsports.com/news/2023/2/22/seedings-for-ucu-wcc-mens-and-womens-basketball-tournament.aspx",
                  (S.HEAD, S.CATCHABLE, S.NET)),
}


def policy_for(sport, year, conference):
    seasons = {("cfb", 2026): FOOTBALL, ("cbb", 2027): BASKETBALL}
    return seasons.get((sport, year), {}).get(conference, Policy("", (S.UNVERIFIED,)))
