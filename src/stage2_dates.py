"""Pipeline step 2 - Dates: explicit day-first formats per season, UTC kick-off times.

Owner: Dates & transformation lead.

* Every season file is parsed with the format written in config.yaml
  (sources.football_data.date_formats). pandas is never allowed to guess:
  '05/08/2022' guessed month-first would become 8 May instead of 5 August.
* 2016-17 uses a two-digit year ('13/08/16'); its format is '%d/%m/%y'.
* Kick-off 'Time' exists only from 2019-20. It is UK local time, so it is localised
  to Europe/London (handles BST/GMT) and converted to UTC. Seasons without a time
  keep the date only and time_known = False.
* Rows whose date cannot be parsed, or that fall outside their season window, are
  logged and saved to data/rejected/football_data_invalid_dates.csv.
* Egyptian grid matches have no date at all: they keep the season only and get
  date_unknown = True later in the transformation step.

Input : data/interim/fd_ingested.csv
Output: data/interim/fd_dated.csv, reports/date_parsing_log.csv
"""
from __future__ import annotations

import pandas as pd

from .common import Changelog, load_config, path, read_interim, save_rejected, stage_logger, write_interim
from .text_features import season_code_to_label, season_start_year

STAGE = "2_dates"
log = stage_logger(STAGE)


def parse_dates_for_season(dates: pd.Series, fmt: str) -> pd.Series:
    return pd.to_datetime(dates, format=fmt, errors="coerce")


def season_window(label: str) -> tuple[pd.Timestamp, pd.Timestamp]:
    cfg = load_config()["dates"]
    y = season_start_year(label)
    return (pd.Timestamp(f"{y}-{cfg['season_window_start']}"),
            pd.Timestamp(f"{y + 1}-{cfg['season_window_end']}"))


def to_utc(local_dates: pd.Series, times: pd.Series, tz: str) -> tuple[pd.Series, pd.Series]:
    """Combine local date + 'HH:MM', localise to `tz`, convert to UTC.
    Non-existent/ambiguous local times (clock-change night) become NaT and are counted."""
    has_time = times.notna() & times.astype(str).str.match(r"^\d{1,2}:\d{2}$")
    local = pd.to_datetime(local_dates.dt.strftime("%Y-%m-%d") + " " + times.where(has_time, "00:00"),
                           format="%Y-%m-%d %H:%M", errors="coerce")
    localized = local.dt.tz_localize(tz, ambiguous="NaT", nonexistent="NaT")
    utc = localized.dt.tz_convert("UTC")
    utc = utc.where(has_time)  # no time -> no UTC instant (date only)
    return utc, has_time


def run() -> pd.DataFrame:
    cfg = load_config()["sources"]["football_data"]
    changelog = Changelog()
    changelog.reset_stage(STAGE)
    df = read_interim("fd_ingested.csv", dtype=str)
    df["season"] = df["season_code"].map(season_code_to_label)

    parsed = pd.Series(pd.NaT, index=df.index, dtype="datetime64[ns]")
    report = []
    for code, grp in df.groupby("season_code"):
        fmt = cfg["date_formats"][code]
        p = parse_dates_for_season(grp["Date"], fmt)
        parsed.loc[grp.index] = p
        # how many dates a month-first guess would have read differently (or not at all)
        guess = pd.to_datetime(grp["Date"], format="mixed", dayfirst=False, errors="coerce")
        differ = int(((guess != p) & p.notna()).sum())
        report.append({"season_code": code, "format": fmt, "rows": len(grp),
                       "parsed": int(p.notna().sum()), "failed": int(p.isna().sum()),
                       "would_differ_if_month_first": differ,
                       "example_raw": grp["Date"].iloc[0], "example_parsed": p.iloc[0].date()})
        log.info("season %s format %s: %d parsed, %d failed, %d would be wrong month-first",
                 code, fmt, p.notna().sum(), p.isna().sum(), differ)
    pd.DataFrame(report).to_csv(path("reports") / "date_parsing_log.csv", index=False)

    df["match_date"] = parsed
    changelog.log(STAGE, "parse_dates", "Date", "explicit day-first format per season (config)",
                  int(parsed.notna().sum()), df["Date"].iloc[380], parsed.iloc[380].date())

    # dates outside the season window are suspicious (wrong format / wrong file)
    starts_ends = df["season"].map(season_window)
    in_window = [(d >= s) and (d <= e) if pd.notna(d) else False
                 for d, (s, e) in zip(df["match_date"], starts_ends)]
    df["in_season_window"] = in_window
    bad = df["match_date"].isna() | ~df["in_season_window"]
    rej = df[bad].copy()
    rej["reject_reason"] = rej["match_date"].isna().map({True: "invalid_date", False: "date_outside_season"})
    save_rejected(rej, "football_data_invalid_dates")
    for _, r in rej.iterrows():
        log.warning("invalid date rejected: file %s line %s value '%s' (%s)",
                    r["source_file"], r["source_row"], r["Date"], r["reject_reason"])
    changelog.log(STAGE, "reject_invalid_dates", "Date", "unparseable or outside season window -> rejected",
                  len(rej))
    df = df[~bad].copy()

    # kick-off time: UK local -> UTC
    utc, has_time = to_utc(df["match_date"], df["Time"], cfg["local_timezone"])
    df["kickoff_local"] = (df["match_date"].dt.strftime("%Y-%m-%d") + " " + df["Time"]).where(has_time)
    df["kickoff_utc"] = utc.dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    df["time_known"] = has_time & utc.notna()
    nat = int((has_time & utc.isna()).sum())
    bst = int((has_time & (df["kickoff_local"].str[11:16] != utc.dt.strftime("%H:%M"))).sum())
    log.info("kick-off times converted to UTC: %d rows (%d during British Summer Time, shifted -1 h); "
             "%d rows without a time; %d ambiguous/non-existent local times", int(df["time_known"].sum()),
             bst, int((~has_time).sum()), nat)
    changelog.log(STAGE, "kickoff_to_utc", "Time", "Europe/London local -> UTC (BST shift -1 h)",
                  int(df["time_known"].sum()), df.loc[df["time_known"], "kickoff_local"].iloc[0],
                  df.loc[df["time_known"], "kickoff_utc"].iloc[0])
    df["match_date"] = df["match_date"].dt.strftime("%Y-%m-%d")
    write_interim(df, "fd_dated.csv")
    return df
