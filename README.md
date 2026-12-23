# Project 15 — Football League Results & Team Dataset

Team XX · Data Wrangling course · HNU · personal twist: European league **E0 (English Premier League)**, set in `config.yaml`.

## 1. Question

Which teams win, score and concede the most in the **Egyptian Premier League** and the **English Premier League**, how strong is home advantage, and where does each club play? The dataset gives one clean row per match (4,943 matches, 2 leagues, 14 league-seasons) with standardised team IDs and stadium/founding details.

## 2. Sources

Full evaluation: [`reports/source_evaluation.md`](reports/source_evaluation.md).

| Source | Contents | Main defects |
|---|---|---|
| **football-data.co.uk** season CSV files (download) | 10 English seasons 2015-16 → 2024-25, 380 matches each: date, time, teams, scores, referee, match statistics | columns change between seasons (62–120, only 38 shared); two-digit year in 2016-17; abbreviated team names (`Man United`, `Nott'm Forest`, `Wolves`) |
| **Wikipedia** Egyptian Premier League season pages (scraped) | results grid for 2021-22 → 2024-25 | wide grid (home rows × away columns), 3-letter column abbreviations, no dates, footnotes after scores, club renamed between seasons, 2024-25 split into three grids |
| **TheSportsDB API** (JSON) | stadium, founding year, location, alternate (incl. Arabic) names | missing values as empty strings, duplicate records, wrong-sport/wrong-club hits, Welsh clubs listed under Wales, rate limit (HTTP 429) |

## 3. How to run

```powershell
pip install -r requirements.txt
python -m src.pipeline                       # one command: verifies raw hashes, runs every stage offline
```

* No API key needed (TheSportsDB public test key `123` is in `config.yaml`).
* `python -m src.pipeline --download` fetches raw files that are not yet in `data/raw/MANIFEST.csv` (already-saved URLs are never re-downloaded).
* `python -m src.pipeline --download-sample 10` — examiner check: downloads 10 records per source into `data/raw_sample/` without touching `data/raw/`.
* `python -m src.pipeline --stage cleaning` re-runs one stage from saved interim files; `--from-stage cleaning` re-runs it and everything after; `--verify-only` only re-hashes the raw files.
* Tests: `python -m unittest discover -s tests -t .` (21 tests of the score, name, Arabic, date and grid functions).
* Before the defense put the team's contact e-mail in `config.yaml → http.user_agent`.

## 4. Row counts

Generated in [`reports/row_counts.md`](reports/row_counts.md) and checked by validation check `raw_equals_final_plus_rejected`.

| Source | Raw records | Rejected | Final | Reconciles |
|---|---|---|---|---|
| football-data.co.uk (match rows) | 3,800 | 0 | 3,800 | 3,800 = 3,800 + 0 |
| Wikipedia (grid cells) | 1,458 | 315 (225 empty "not played" cells, 90 diagonal "team vs itself" cells) | 1,143 matches | 1,458 = 1,143 + 315 |
| TheSportsDB (team records) | 77 | 19 (18 duplicates of the same `idTeam`, 1 netball team) | 58 teams | 77 = 58 + 19 |

Final `data/final/matches.csv`: **4,943 rows × 45 columns** (ENG 3,800 + EGY 1,143). Also published: `teams.csv` (58), `team_season_table.csv` (272), `team_name_mapping.csv` (61 raw spellings → 58 team IDs), `data_dictionary.csv`, `matches.xlsx`. Rejected rows are in `data/rejected/` with a `reject_reason` column.

## 5. Key cleaning decisions

1. **Missing-value policy.** Rows missing a team or a goal count are rejected (none were). Optional statistics (referee, shots, cards, half-time score) are left missing, never filled. API "missing" spellings (`""`, `null`, `N/A`, `-`, founding year `0`) become NA before counting. Egyptian rows have no date/statistics by design: `date_unknown = True`.
2. **Explicit date format per season** (`config.yaml`): `%d/%m/%y` for 2016-17, `%d/%m/%Y` otherwise. Parsing month-first would have silently produced 1,337 wrong dates (`reports/date_parsing_log.csv`). Kick-off times are UK local time, localised to Europe/London and converted to UTC (1,115 BST kick-offs shifted −1 h).
3. **Keep only shared columns** across all season files (38 of up to 120); dropped columns per season are recorded in `reports/dropped_columns.csv`. `Time` is kept separately because the dates stage needs it.
4. **Grid → matches.** Cell (row *i*, column *j*) = team *i* at home against team *j*; the column order is the row order (checked against the header links: 0 mismatches). Diagonal and empty cells are rejected with a reason, footnotes move to `result_note`.
5. **Team names → one `team_id`.** The raw name (not the search term) is fuzzy-scored against TheSportsDB names: score ≥ **0.90** accepted, **0.75–0.90** decided by a human in `reference/fuzzy_review_decisions.csv` (11 reviewed, e.g. `Hull` → `Hull City`, `Al Ittihad` → `Al Ittihad Alexandria`), < 0.75 no match. Renamed clubs (`Future`, `Modern Future` → `Modern Sport`) and nicknames (`Wolves`) are reviewed exceptions in `reference/team_aliases.csv`.
6. **League membership, not country.** Cardiff and Swansea are Welsh clubs in the English league, so the API filter accepts England *and* Wales.
7. **Duplicates.** 18 API records returned by two queries were removed by `idTeam`; a fixture may appear only once per league/season/stage (0 duplicates found).
8. **Joins never change the match count.** Team details are joined twice (`home_*`, `away_*`) with `validate='m:1'` and an assert: 4,943 rows before and after.

Every step is logged in [`reports/cleaning_changelog.csv`](reports/cleaning_changelog.csv); each final row carries `source_file`, `source_row` and `trace_steps` so it can be traced to its raw record.

## 6. Figures

Notes with computed findings: [`reports/visualization_notes.md`](reports/visualization_notes.md).

1. `fig1_points_race.png` — Liverpool led the 2024-25 English race (by games played) from game 10 onward and finished on 84 points, 10 ahead of Arsenal.
2. `fig2_home_vs_away_goals.png` — home sides out-scored away sides in all 14 league-seasons; the gap almost vanished (+0.01) in ENG 2020-21, played without crowds.
3. `fig3_total_goals_hist.png` — Egyptian matches average 2.22 goals (14% goalless) vs 2.83 (6% goalless) in England.
4. `fig4_missing_before_after.png` — API gaps hidden as empty strings become visible after cleaning (`strKeywords` 0% → 34% missing); match-table gaps are structural (Egyptian grid has no dates/stats).
5. `fig5_numeric_before_after.png` — total goals keep the same distribution; founding-year records drop from 76 to 58 because of duplicates.
6. `fig6_merge_matched.png` — 54 teams matched in both sources, 4 only in the match data, 4 only in TheSportsDB.

## 7. Limitations

* Egyptian matches have **no dates**: no recent form or points race for Egypt, and kick-off analyses cover England only (2019-20 onward for times).
* The 2024-25 Egyptian season used a split format, so the check "every team plays every other twice" fails for it (81 missing ordered pairs) — a property of the competition, documented in the validation report.
* Egyptian season tables count only the grids on Wikipedia; points deductions or awarded results are visible only as footnotes (`result_note`).
* Four clubs have no TheSportsDB soccer record (free-key search limits), so 305 matches lack stadium/founding details for one or both sides.
* Wikipedia is a snapshot of a community-edited page (dated in the manifest); later edits are not reflected.
* No statistics (shots, cards, referee) exist for Egypt, so cross-league comparisons are limited to goals and results.

## 8. Team roles

| Member | Role | Files owned |
|---|---|---|
| Member 1 | Files & profiling lead | `src/acquire.py` (football-data part), `src/stage1_ingestion.py` (season files), `src/profiling.py`, `data/raw/MANIFEST.csv`, `reports/source_evaluation.md`, `reports/data_quality_report.md` |
| Anas-Elsaka (Member 2) | API & integration lead | `src/http_client.py`, `src/acquire.py` (TheSportsDB part), `src/stage5_integration.py`, `reports/integration_report.md` |
| Member 3 | Scraping & text lead | `src/acquire.py` (Wikipedia part), `src/stage1_ingestion.py` (grid parser), `src/text_features.py`, `tests/test_text_features.py` |
| Member 4 | Cleaning lead | `src/stage4_cleaning.py`, `reference/team_aliases.csv`, `reference/fuzzy_review_decisions.csv`, `reports/cleaning_changelog.csv`, `data/rejected/` |
| Member 5 | Dates & transformation lead | `src/stage2_dates.py`, `src/stage3_transformation.py`, `src/visualization.py`, `reports/visualization_notes.md` |
| Member 6 | Validation & publishing lead | `src/common.py`, `src/stage6_validation.py`, `src/publishing.py`, `src/pipeline.py`, `config.yaml`, `schedule.md`, `README.md`, `data/final/` |

A full academic walkthrough of every stage and file is in [`PROJECT_EXPLANATION.md`](PROJECT_EXPLANATION.md).
A simpler study version (PDF, with examples, figures, defense answers and a self-test) is [`Study_Guide.pdf`](Study_Guide.pdf).
To see all the code run stage by stage with its results, open
[`notebooks/02_full_pipeline_walkthrough.ipynb`](notebooks/02_full_pipeline_walkthrough.ipynb).
