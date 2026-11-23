"""Publishing: final datasets, data dictionary and row-count summary.

Owner: Validation & publishing lead.

Outputs in data/final/:
  matches.csv (+ matches.xlsx)   one row per match, both leagues, team details home_/away_
  team_season_table.csv          written by the transformation step (3b)
  teams.csv                      one row per standard team_id
  team_name_mapping.csv          every raw spelling -> team_id (project deliverable)
  data_dictionary.csv            every column of every final file
reports/row_counts.md            raw / rejected / final per source (copied into the README)
"""
from __future__ import annotations

import pandas as pd

from .common import md_table, path, read_interim, stage_logger

log = stage_logger("publishing")

FINAL_MATCH_COLUMNS = [
    "match_id", "league", "country", "season", "stage", "match_date", "kickoff_utc", "time_known", "date_unknown",
    "home_team_id", "home_team_name", "away_team_id", "away_team_name", "home_goals", "away_goals", "total_goals",
    "result", "result_note", "ht_home_goals", "ht_away_goals", "referee",
    "home_shots", "away_shots", "home_shots_on_target", "away_shots_on_target", "home_fouls", "away_fouls",
    "home_corners", "away_corners", "home_yellow", "away_yellow", "home_red", "away_red",
    "home_stadium", "home_founded_year", "home_location", "away_stadium", "away_founded_year", "away_location",
    "home_team_raw", "away_team_raw", "source", "source_file", "source_row", "trace_steps",
]

DESCRIPTIONS = {
    "match_id": "Unique match key: league-season-position in the raw source (traceable to the raw row/cell)",
    "league": "ENG = English Premier League (football-data.co.uk), EGY = Egyptian Premier League (Wikipedia)",
    "country": "Country of the league", "season": "Season label YYYY-YY",
    "stage": "regular_season / championship_round / relegation_round (2024-25 Egypt split format)",
    "match_date": "Match date (UK local calendar date, YYYY-MM-DD); empty for Egyptian grid matches",
    "kickoff_utc": "Kick-off instant in UTC (ISO 8601, ...Z); only where the source gives a time (2019-20 onward)",
    "time_known": "True when kickoff_utc is available", "date_unknown": "True when the source gives no date (Egyptian grid)",
    "home_team_id": "Standard team ID (league-slug) of the home side", "home_team_name": "Standard name of the home side",
    "away_team_id": "Standard team ID of the away side", "away_team_name": "Standard name of the away side",
    "home_goals": "Full-time goals of the home side (count)", "away_goals": "Full-time goals of the away side (count)",
    "total_goals": "home_goals + away_goals (count)", "result": "H home win, D draw, A away win (computed from goals)",
    "result_note": "Footnote letter attached to the score on Wikipedia (e.g. awarded result), else empty",
    "ht_home_goals": "Half-time goals home (ENG only)", "ht_away_goals": "Half-time goals away (ENG only)",
    "referee": "Referee name (ENG only)", "trace_steps": "Pipeline steps that changed or derived this row",
    "home_team_raw": "Home team name exactly as written in the raw source",
    "away_team_raw": "Away team name exactly as written in the raw source",
    "source": "Raw source of the row", "source_file": "Raw snapshot file (see data/raw/MANIFEST.csv)",
    "source_row": "Line number in the raw CSV, or grid/row/column position in the Wikipedia grid",
    "team_id": "Standard team ID", "team_name": "Standard team name (TheSportsDB name when matched)",
    "sportsdb_id": "TheSportsDB idTeam", "founded_year": "Founding year (TheSportsDB; 0 treated as missing)",
    "stadium": "Home stadium (TheSportsDB)", "location": "Club location text (TheSportsDB)",
    "arabic_name": "Normalised Arabic club name extracted from TheSportsDB alternate names",
    "name_variants": "All raw spellings mapped to this team", "rank": "Final position in the season table",
    "points": "League points (3 win, 1 draw)", "recent_form": "Last 5 results, oldest first (dated leagues only)",
    "raw_name": "Team name as written in a raw source", "method": "How the raw name was resolved",
    "match_score": "Fuzzy similarity of the chosen match (0-1)",
}


def _dictionary(name: str, df: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for c in df.columns:
        base = c.replace("home_", "").replace("away_", "") if c not in DESCRIPTIONS else c
        desc = DESCRIPTIONS.get(c) or (f"{'Home' if c.startswith('home_') else 'Away'} side: "
                                       + DESCRIPTIONS.get(base, base.replace('_', ' ')))
        rows.append({"file": name, "column": c, "dtype": str(df[c].dtype),
                     "non_null": int(df[c].notna().sum()), "example": "" if df[c].dropna().empty
                     else str(df[c].dropna().iloc[0])[:60], "description": desc})
    return pd.DataFrame(rows)


def run() -> None:
    final = path("final")
    m = read_interim("matches_integrated.csv", dtype={"source_row": str})
    # counts are whole numbers; nullable Int64 keeps NA instead of turning 10 into 10.0
    count_cols = [c for c in FINAL_MATCH_COLUMNS if c.endswith(("_goals", "_shots", "_shots_on_target", "_fouls",
                                                                 "_corners", "_yellow", "_red", "_founded_year"))]
    m[count_cols] = m[count_cols].apply(lambda s: pd.to_numeric(s, errors="coerce").astype("Int64"))
    m = m[FINAL_MATCH_COLUMNS].sort_values(["league", "season", "match_date", "kickoff_utc", "match_id"],
                                           na_position="last")
    m.to_csv(final / "matches.csv", index=False, encoding="utf-8")
    m.to_excel(final / "matches.xlsx", index=False, engine="openpyxl")
    teams = read_interim("teams_clean.csv")
    teams["founded_year"] = teams["founded_year"].astype("Int64")
    teams["sportsdb_id"] = pd.to_numeric(teams["sportsdb_id"], errors="coerce").astype("Int64")
    teams.to_csv(final / "teams.csv", index=False, encoding="utf-8")
    mapping = read_interim("team_name_mapping.csv")
    mapping.to_csv(final / "team_name_mapping.csv", index=False, encoding="utf-8")
    table = pd.read_csv(final / "team_season_table.csv")
    dd = pd.concat([_dictionary("matches.csv", m), _dictionary("teams.csv", teams),
                    _dictionary("team_season_table.csv", table), _dictionary("team_name_mapping.csv", mapping)])
    dd.to_csv(final / "data_dictionary.csv", index=False, encoding="utf-8")

    recon = pd.read_csv(path("reports") / "row_reconciliation.csv")
    lines = ["# Row counts", "", "Generated by `src/publishing.py`.", "", md_table(recon, index=False), "",
             f"* Final `matches.csv`: {len(m)} rows x {m.shape[1]} columns "
             f"({', '.join(f'{lg} {n}' for lg, n in m['league'].value_counts().sort_index().items())}).",
             f"* `teams.csv`: {len(teams)} rows; `team_season_table.csv`: {len(table)} rows; "
             f"`team_name_mapping.csv`: {len(mapping)} rows.", ""]
    (path("reports") / "row_counts.md").write_text("\n".join(lines), encoding="utf-8")
    log.info("published matches.csv: %d rows x %d columns", len(m), m.shape[1])
