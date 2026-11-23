"""Pipeline step 3 - Transformation (reshaping and aggregation).

Owner: Dates & transformation lead.

3a  run()             (before cleaning)
    * Wikipedia results grid (wide: home teams in rows, away teams in columns)
      -> one row per match (long). The cell in row i / column j is the match
      'team i at home vs team j'. Diagonal cells (a team against itself) and empty
      cells (not played) are not matches: they go to data/rejected/ with a reason.
    * Scores "4–0" are split into home_goals / away_goals; a footnote "[a]"
      (e.g. a result awarded by the federation) is kept in result_note.
    * Both leagues are stacked into one table with the same columns.
    Output: data/interim/matches_stacked.csv

3b  run_aggregates()  (after cleaning + integration, needs standard team IDs)
    * team-match long table: every match -> 2 rows (one per team, venue H/A)
    * team season table: played, W/D/L, goals for/against, points, rank
    * recent form (last N results) and the running points total per game
    Outputs: data/interim/team_matches.csv, data/final/team_season_table.csv,
             data/interim/points_race.csv
"""
from __future__ import annotations

import pandas as pd

from .common import Changelog, load_config, path, read_interim, save_rejected, stage_logger, write_interim
from .text_features import form_string, parse_score

STAGE = "3_transformation"
log = stage_logger(STAGE)

UNIFIED_COLUMNS = [
    "match_id", "league", "country", "season", "stage", "match_date", "kickoff_utc", "time_known",
    "date_unknown", "home_team_raw", "away_team_raw", "home_goals", "away_goals", "result",
    "result_raw", "result_note", "ht_home_goals", "ht_away_goals", "referee",
    "home_shots", "away_shots", "home_shots_on_target", "away_shots_on_target",
    "home_fouls", "away_fouls", "home_corners", "away_corners",
    "home_yellow", "away_yellow", "home_red", "away_red",
    "source", "source_file", "source_row",
]

FD_RENAME = {
    "HomeTeam": "home_team_raw", "AwayTeam": "away_team_raw", "FTHG": "home_goals", "FTAG": "away_goals",
    "FTR": "result_raw", "HTHG": "ht_home_goals", "HTAG": "ht_away_goals", "Referee": "referee",
    "HS": "home_shots", "AS": "away_shots", "HST": "home_shots_on_target", "AST": "away_shots_on_target",
    "HF": "home_fouls", "AF": "away_fouls", "HC": "home_corners", "AC": "away_corners",
    "HY": "home_yellow", "AY": "away_yellow", "HR": "home_red", "AR": "away_red",
}


def result_from_goals(h, a) -> str | None:
    if pd.isna(h) or pd.isna(a):
        return None
    return "H" if h > a else ("A" if a > h else "D")


def grid_to_matches(cells: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Wide grid cells -> long matches. Returns (matches, rejected_cells)."""
    is_score = cells["cell_type"] == "score"
    rejected = cells[~is_score].copy()
    rejected["reject_reason"] = rejected["cell_type"].map({
        "diagonal": "diagonal_cell_team_vs_itself", "empty": "empty_cell_match_not_played",
        "unparsed": "unparsed_score_text"})
    m = cells[is_score].copy()
    parsed = m["cell_raw"].map(parse_score)
    m["home_goals"] = parsed.map(lambda t: t[0])
    m["away_goals"] = parsed.map(lambda t: t[1])
    m["result_note"] = parsed.map(lambda t: t[2])
    m["league"], m["country"] = "EGY", "Egypt"
    m["match_date"], m["kickoff_utc"] = pd.NA, pd.NA
    m["time_known"], m["date_unknown"] = False, True
    m["source"] = "wikipedia"
    m["source_row"] = ("grid" + m["grid_no"].astype(str) + "_r" + m["grid_row"].astype(str)
                       + "_c" + m["grid_col"].astype(str))
    stage_code = m["stage"].map({"regular_season": "RS", "championship_round": "CH",
                                 "relegation_round": "RL"})
    m["match_id"] = "EGY-" + m["season"] + "-" + stage_code + "-R" + m["grid_row"].astype(str).str.zfill(2) \
        + "C" + m["grid_col"].astype(str).str.zfill(2)
    m["result"] = [result_from_goals(h, a) for h, a in zip(m["home_goals"], m["away_goals"])]
    m["result_raw"] = pd.NA
    return m, rejected


def fd_to_unified(fd: pd.DataFrame) -> pd.DataFrame:
    m = fd.rename(columns=FD_RENAME).copy()
    m["league"] = "ENG"
    m["country"] = load_config()["project"]["personal_twist"]["european_country"]
    m["stage"] = "regular_season"
    m["date_unknown"] = False
    m["source"] = "football-data.co.uk"
    m["result_note"] = ""
    m["match_id"] = "ENG-" + m["season"] + "-L" + m["source_row"].astype(str).str.zfill(3)
    for c in ["home_goals", "away_goals", "ht_home_goals", "ht_away_goals"]:
        m[c] = pd.to_numeric(m[c], errors="coerce")
    m["result"] = [result_from_goals(h, a) for h, a in zip(m["home_goals"], m["away_goals"])]
    return m


def run() -> pd.DataFrame:
    changelog = Changelog()
    changelog.reset_stage(STAGE)
    cells = read_interim("wiki_grid_cells.csv", dtype=str, keep_default_na=False)
    for c in ["grid_no", "grid_row", "grid_col"]:
        cells[c] = cells[c].astype(int)
    egy, rejected = grid_to_matches(cells)
    save_rejected(rejected, "wikipedia_grid_cells_rejected")
    log.info("grid -> matches: %d cells = %d matches + %d rejected cells %s", len(cells), len(egy),
             len(rejected), rejected["reject_reason"].value_counts().to_dict())
    changelog.log(STAGE, "grid_to_long", "cell_raw", "wide results grid -> one row per match",
                  len(egy), "row 'Al Ahly' / column 'CCL' = '4–0'", "Al Ahly 4-0 Ceramica Cleopatra")
    changelog.log(STAGE, "reject_diagonal_cells", "cell_raw", "diagonal cell (team vs itself) is not a match",
                  int((rejected["reject_reason"] == "diagonal_cell_team_vs_itself").sum()), "—", "rejected")
    changelog.log(STAGE, "reject_empty_cells", "cell_raw", "empty cell = fixture not played in this format",
                  int((rejected["reject_reason"] == "empty_cell_match_not_played").sum()), "", "rejected")
    changelog.log(STAGE, "split_score", "cell_raw", r"regex (\d+)[–-](\d+)(\[x\])? -> home_goals, away_goals",
                  len(egy), egy["cell_raw"].iloc[0], f"{egy['home_goals'].iloc[0]} / {egy['away_goals'].iloc[0]}")
    noted = egy[egy["result_note"] != ""]
    changelog.log(STAGE, "strip_score_footnote", "cell_raw", "footnote marker moved to result_note",
                  len(noted), noted["cell_raw"].iloc[0] if len(noted) else "",
                  f"score + note '{noted['result_note'].iloc[0]}'" if len(noted) else "")

    fd = read_interim("fd_dated.csv", dtype=str)
    eng = fd_to_unified(fd)
    stacked = pd.concat([eng.reindex(columns=UNIFIED_COLUMNS), egy.reindex(columns=UNIFIED_COLUMNS)],
                        ignore_index=True)
    log.info("stacked matches: %d ENG + %d EGY = %d rows", len(eng), len(egy), len(stacked))
    assert len(stacked) == len(eng) + len(egy)
    write_interim(stacked, "matches_stacked.csv")
    return stacked


# ====================================================================== 3b aggregates
def build_team_matches(matches: pd.DataFrame) -> pd.DataFrame:
    """Reshape one row per match -> one row per team per match (tidy long format)."""
    cfg = load_config()["thresholds"]
    common = ["match_id", "league", "season", "stage", "match_date", "kickoff_utc", "date_unknown"]
    home = matches[common].assign(team_id=matches["home_team_id"], opponent_id=matches["away_team_id"],
                                  venue="H", goals_for=matches["home_goals"],
                                  goals_against=matches["away_goals"])
    away = matches[common].assign(team_id=matches["away_team_id"], opponent_id=matches["home_team_id"],
                                  venue="A", goals_for=matches["away_goals"],
                                  goals_against=matches["home_goals"])
    tm = pd.concat([home, away], ignore_index=True)
    tm["outcome"] = [("W" if f > a else "L" if f < a else "D") for f, a in zip(tm["goals_for"], tm["goals_against"])]
    tm["points"] = tm["outcome"].map({"W": cfg["points_win"], "D": cfg["points_draw"], "L": 0})
    assert len(tm) == 2 * len(matches)
    return tm


def build_season_table(tm: pd.DataFrame, teams: pd.DataFrame) -> pd.DataFrame:
    window = load_config()["thresholds"]["form_window"]
    g = tm.groupby(["league", "season", "team_id"])
    table = g.agg(played=("match_id", "size"),
                  won=("outcome", lambda s: (s == "W").sum()),
                  drawn=("outcome", lambda s: (s == "D").sum()),
                  lost=("outcome", lambda s: (s == "L").sum()),
                  goals_for=("goals_for", "sum"), goals_against=("goals_against", "sum"),
                  points=("points", "sum")).reset_index()
    table["goal_difference"] = table["goals_for"] - table["goals_against"]
    table = table.sort_values(["league", "season", "points", "goal_difference", "goals_for"],
                              ascending=[True, True, False, False, False])
    table["rank"] = table.groupby(["league", "season"]).cumcount() + 1
    # recent form needs match order -> only for dated matches
    dated = tm[~tm["date_unknown"].astype(bool)].sort_values(["match_date", "kickoff_utc", "match_id"])
    form = dated.groupby(["league", "season", "team_id"])["outcome"].apply(
        lambda s: form_string(list(s), window)).rename("recent_form").reset_index()
    table = table.merge(form, on=["league", "season", "team_id"], how="left", validate="1:1")
    table["recent_form"] = table["recent_form"].fillna("")  # Egyptian grids have no dates
    table = table.merge(teams[["team_id", "team_name"]], on="team_id", how="left", validate="m:1")
    cols = ["league", "season", "rank", "team_id", "team_name", "played", "won", "drawn", "lost",
            "goals_for", "goals_against", "goal_difference", "points", "recent_form"]
    return table[cols]


def build_points_race(tm: pd.DataFrame) -> pd.DataFrame:
    """Running points total: sort each team's matches by kick-off, cumulative sum of points."""
    dated = tm[~tm["date_unknown"].astype(bool)].copy()
    dated = dated.sort_values(["league", "season", "team_id", "match_date", "kickoff_utc", "match_id"])
    dated["game_no"] = dated.groupby(["league", "season", "team_id"]).cumcount() + 1
    dated["cumulative_points"] = dated.groupby(["league", "season", "team_id"])["points"].cumsum()
    return dated[["league", "season", "team_id", "game_no", "match_date", "points", "cumulative_points"]]


def run_aggregates() -> None:
    matches = read_interim("matches_integrated.csv", dtype={"source_row": str})
    teams = read_interim("teams_clean.csv")
    tm = build_team_matches(matches)
    write_interim(tm, "team_matches.csv")
    table = build_season_table(tm, teams)
    table.to_csv(path("final") / "team_season_table.csv", index=False, encoding="utf-8")
    race = build_points_race(tm)
    write_interim(race, "points_race.csv")
    log.info("team-match rows: %d (= 2 x %d matches); season table rows: %d; points-race rows: %d",
             len(tm), len(matches), len(table), len(race))
