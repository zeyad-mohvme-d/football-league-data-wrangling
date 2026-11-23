"""Pipeline step 6 - Validation: named checks with a pass/fail report.

Owner: Validation & publishing lead.

Each check returns the failing rows (empty = passed). The report lists
name | passed | failing_rows | what it means, and failing rows are saved to
reports/validation_failures/<check>.csv so they can be inspected.
A failed check does not stop the pipeline: some failures are real findings
(e.g. the 2024-25 Egyptian season used a split format, so not every pair of
teams met twice) and must be reported, not hidden.

Inputs : data/interim/matches_integrated.csv, matches_clean.csv, teams_clean.csv,
         data/final/team_season_table.csv, rejected files, MANIFEST.csv
Output : reports/validation_report.md, reports/validation_results.csv
"""
from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd

from .common import Manifest, load_config, md_table, path, read_interim, stage_logger
from .stage2_dates import season_window

STAGE = "6_validation"
log = stage_logger(STAGE)


def _rej(name: str) -> pd.DataFrame:
    f = path("rejected") / f"{name}.csv"
    return pd.read_csv(f, dtype=str) if f.exists() and f.stat().st_size > 0 else pd.DataFrame()


# --------------------------------------------------------------- checks (each returns failing rows)
def check_goals_non_negative(m):
    return m[(m["home_goals"] < 0) | (m["away_goals"] < 0)]


def check_goals_plausible(m):
    mx = load_config()["thresholds"]["max_goals_one_team"]
    return m[(m["home_goals"] > mx) | (m["away_goals"] > mx)]


def check_match_id_unique(m):
    return m[m["match_id"].duplicated(keep=False)]


def check_no_self_match(m):
    return m[m["home_team_id"] == m["away_team_id"]]


def check_no_duplicate_fixture(m):
    return m[m.duplicated(["league", "season", "stage", "home_team_id", "away_team_id"], keep=False)]


def check_result_matches_goals(m):
    exp = m.apply(lambda r: "H" if r.home_goals > r.away_goals else "A" if r.away_goals > r.home_goals else "D",
                  axis=1)
    bad = (m["result"] != exp) | (m["result_raw"].notna() & (m["result_raw"] != exp))
    return m[bad]


def check_every_pair_meets_twice(m):
    """Each team plays every other team twice per season (once at home, once away)."""
    fails = []
    for (lg, season), g in m.groupby(["league", "season"]):
        teams = sorted(set(g["home_team_id"]) | set(g["away_team_id"]))
        counts = g.groupby(["home_team_id", "away_team_id"]).size()
        for h in teams:
            for a in teams:
                if h == a:
                    continue
                n = int(counts.get((h, a), 0))
                if n != 1:
                    fails.append({"league": lg, "season": season, "home_team_id": h, "away_team_id": a,
                                  "times_played_at_home": n})
    return pd.DataFrame(fails)


def check_team_ids_known(m, teams):
    known = set(teams["team_id"])
    return m[~m["home_team_id"].isin(known) | ~m["away_team_id"].isin(known)]


def check_dates_in_season(m):
    d = m[m["match_date"].notna()].copy()
    win = d["season"].map(season_window)
    dt = pd.to_datetime(d["match_date"])
    ok = [(s <= x <= e) for x, (s, e) in zip(dt, win)]
    return d[[not o for o in ok]]


def check_date_flags(m):
    """Dated rows must not be flagged unknown, undated rows must be flagged."""
    unknown = m["date_unknown"].astype(str) == "True"
    return m[(unknown & m["match_date"].notna()) | (~unknown & m["match_date"].isna())]


def check_kickoff_utc_format(m):
    k = m[m["time_known"].astype(str) == "True"]
    return k[~k["kickoff_utc"].astype(str).str.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:00Z$")]


def check_join_kept_rows(m, clean):
    return pd.DataFrame() if len(m) == len(clean) else pd.DataFrame([{"before": len(clean), "after": len(m)}])


def check_raw_reconciles(m):
    """raw records = final rows + rejected rows, per source."""
    man = Manifest()
    fd_raw = pd.to_numeric(man.files_for_source("football_data")["rows"]).sum()
    cells = read_interim("wiki_grid_cells.csv", usecols=["season"])
    api_raw = len(read_interim("sportsdb_ingested.csv", usecols=["idTeam"]))
    clean_rej = _rej("matches_rejected_in_cleaning")
    by_src = lambda df, s: int((df["source"] == s).sum()) if len(df) else 0  # noqa: E731
    rows = [
        {"source": "football_data", "raw": int(fd_raw),
         "final": int((m["source"] == "football-data.co.uk").sum()),
         "rejected": len(_rej("football_data_empty_rows")) + len(_rej("football_data_invalid_dates"))
         + by_src(clean_rej, "football-data.co.uk")},
        {"source": "wikipedia (grid cells)", "raw": len(cells), "final": int((m["source"] == "wikipedia").sum()),
         "rejected": len(_rej("wikipedia_grid_cells_rejected")) + by_src(clean_rej, "wikipedia")},
        {"source": "thesportsdb (team records)", "raw": api_raw,
         "final": len(read_interim("sportsdb_candidates_clean.csv", usecols=["idTeam"])),
         "rejected": len(_rej("thesportsdb_records_rejected"))},
    ]
    df = pd.DataFrame(rows)
    df["difference"] = df["raw"] - df["final"] - df["rejected"]
    df.to_csv(path("reports") / "row_reconciliation.csv", index=False)
    return df[df["difference"] != 0]


def check_season_table(table):
    cfg = load_config()["thresholds"]
    bad_pts = table[table["points"] != cfg["points_win"] * table["won"] + cfg["points_draw"] * table["drawn"]]
    sums = table.groupby(["league", "season"])[["goals_for", "goals_against"]].sum()
    bad_sum = sums[sums["goals_for"] != sums["goals_against"]].reset_index()
    return pd.concat([bad_pts, bad_sum], ignore_index=True)


def check_founded_year(teams):
    lo, hi = load_config()["thresholds"]["founded_year_min"], datetime.now(timezone.utc).year
    y = pd.to_numeric(teams["founded_year"], errors="coerce")
    return teams[y.notna() & ((y < lo) | (y > hi))]


def check_eng_380_per_season(m):
    eng = m[m["league"] == "ENG"].groupby("season").size()
    return eng[eng != 380].rename("matches").reset_index()


CHECKS = [
    ("goals_not_negative", "Goals are never negative.", lambda c: check_goals_non_negative(c["m"])),
    ("goals_plausible", "No side scores more than the configured maximum.", lambda c: check_goals_plausible(c["m"])),
    ("match_id_unique", "Every match_id appears once.", lambda c: check_match_id_unique(c["m"])),
    ("no_self_match", "Home team differs from away team.", lambda c: check_no_self_match(c["m"])),
    ("no_duplicate_fixture", "A fixture appears once per league/season/stage.",
     lambda c: check_no_duplicate_fixture(c["m"])),
    ("result_matches_goals", "H/D/A agrees with the goals (and with the file's FTR).",
     lambda c: check_result_matches_goals(c["m"])),
    ("every_pair_meets_twice", "Each team plays every other team twice per season (home and away).",
     lambda c: check_every_pair_meets_twice(c["m"])),
    ("team_ids_known", "Every home/away team_id exists in the team table.",
     lambda c: check_team_ids_known(c["m"], c["teams"])),
    ("dates_inside_season", "Dated matches fall inside their season window.", lambda c: check_dates_in_season(c["m"])),
    ("date_unknown_flag_consistent", "date_unknown is True exactly when match_date is missing.",
     lambda c: check_date_flags(c["m"])),
    ("kickoff_utc_iso_format", "Known kick-offs are ISO-8601 UTC strings ending in Z.",
     lambda c: check_kickoff_utc_format(c["m"])),
    ("double_join_kept_row_count", "Joining team details twice did not change the number of matches.",
     lambda c: check_join_kept_rows(c["m"], c["clean"])),
    ("raw_equals_final_plus_rejected", "Per source: raw records = final rows + rejected rows.",
     lambda c: check_raw_reconciles(c["m"])),
    ("season_table_consistent", "points = 3W + D and total goals for = total goals against per season.",
     lambda c: check_season_table(c["table"])),
    ("founded_year_in_range", "Founding years are plausible.", lambda c: check_founded_year(c["teams"])),
    ("eng_380_matches_per_season", "Every English season has 20 x 19 = 380 matches.",
     lambda c: check_eng_380_per_season(c["m"])),
]


def run() -> pd.DataFrame:
    ctx = {
        "m": read_interim("matches_integrated.csv", dtype={"source_row": str}),
        "clean": read_interim("matches_clean.csv", usecols=["match_id"]),
        "teams": read_interim("teams_clean.csv"),
        "table": pd.read_csv(path("final") / "team_season_table.csv"),
    }
    fail_dir = path("reports") / "validation_failures"
    fail_dir.mkdir(exist_ok=True)
    for f in fail_dir.glob("*.csv"):
        f.unlink()
    results = []
    for name, desc, fn in CHECKS:
        failing = fn(ctx)
        passed = len(failing) == 0
        if not passed:
            failing.to_csv(fail_dir / f"{name}.csv", index=False)
        results.append({"check": name, "passed": passed, "failing_rows": len(failing), "description": desc})
        (log.info if passed else log.warning)("check %-32s %s (%d failing rows)", name,
                                              "PASS" if passed else "FAIL", len(failing))
    res = pd.DataFrame(results)
    res.to_csv(path("reports") / "validation_results.csv", index=False)

    lines = ["# Validation report", "",
             f"Generated by `src/stage6_validation.py`. {int(res['passed'].sum())} of {len(res)} checks passed.",
             "Failing rows of each failed check are saved in `reports/validation_failures/<check>.csv`.", "",
             md_table(res, index=False), ""]
    pair = fail_dir / "every_pair_meets_twice.csv"
    if pair.exists():
        p = pd.read_csv(pair)
        lines += ["## Why `every_pair_meets_twice` fails", "",
                  "Failing ordered pairs by league and season:", "",
                  md_table(p.groupby(["league", "season"]).size().rename("failing_pairs").to_frame()), "",
                  "The 2024–25 Egyptian Premier League was played in a different format: one single round "
                  "(each pair met once, so for every pair one of the two home fixtures is missing), then the "
                  "table was split into a championship group and a relegation group of 9 clubs each that played "
                  "one more single round. Clubs in different groups therefore met only once. This is a property "
                  "of the competition, not a data error, so the rows are kept and the check is reported as failed.",
                  ""]
    recon = path("reports") / "row_reconciliation.csv"
    if recon.exists():
        lines += ["## Row reconciliation (raw = final + rejected)", "",
                  md_table(pd.read_csv(recon), index=False), ""]
    (path("reports") / "validation_report.md").write_text("\n".join(lines), encoding="utf-8")
    return res
