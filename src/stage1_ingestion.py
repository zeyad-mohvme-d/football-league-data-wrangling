"""Pipeline step 1 - Ingestion: read every raw snapshot into a per-source table.

Owners: Files & profiling lead (season files), Scraping & text lead (grid parser),
        API & integration lead (API records).

Inputs : the files listed in data/raw/MANIFEST.csv (never the live sites).
Outputs: data/interim/fd_ingested.csv        football-data rows, shared columns only
         data/interim/wiki_grid_cells.csv    one row per results-grid cell
         data/interim/sportsdb_ingested.csv  one row per team record returned by the API
         reports/dropped_columns.csv         columns a season had that not all seasons share
         data/rejected/football_data_empty_rows.csv
"""
from __future__ import annotations

import json

import pandas as pd
from bs4 import BeautifulSoup

from .common import (Changelog, Manifest, load_config, path, save_rejected, stage_logger,
                     write_interim)
from .text_features import classify_grid_cell, strip_footnotes, wiki_title_to_label

STAGE = "1_ingestion"
log = stage_logger(STAGE)


# ------------------------------------------------------------------ football-data.co.uk
def read_one_season(file_path, season_code: str) -> pd.DataFrame:
    enc = load_config()["sources"]["football_data"]["encoding"]
    df = pd.read_csv(file_path, encoding=enc, dtype=str, on_bad_lines="warn")
    df.columns = [c.replace("﻿", "").replace("ï»¿", "").strip() for c in df.columns]
    # trailing commas create empty 'Unnamed: n' columns -> drop them
    df = df.loc[:, ~df.columns.str.startswith("Unnamed")]
    df.insert(0, "season_code", season_code)
    df.insert(1, "source_file", file_path.name)
    df.insert(2, "source_row", range(2, len(df) + 2))  # line number in the raw CSV (header = 1)
    return df


def ingest_football_data(manifest: Manifest, changelog: Changelog) -> pd.DataFrame:
    files = manifest.files_for_source("football_data")
    seasons = {}
    for _, r in files.iterrows():
        code = r["notes"].split("season ")[1].split(",")[0]
        seasons[code] = read_one_season(manifest.path.parent / r["file"], code)
        log.info("read %s: %d rows x %d columns", r["file"], *seasons[code].shape)

    # keep only the columns every season shares, record what each season loses
    shared = set.intersection(*(set(df.columns) for df in seasons.values()))
    order = [c for c in next(iter(seasons.values())).columns if c in shared]
    dropped = []
    for code, df in seasons.items():
        extra = [c for c in df.columns if c not in shared]
        dropped.append({"season_code": code, "n_columns_in_file": df.shape[1] - 3,
                        "n_dropped": len(extra), "dropped_columns": " ".join(extra)})
    pd.DataFrame(dropped).to_csv(path("reports") / "dropped_columns.csv", index=False)
    all_rows = pd.concat([df[order] for df in seasons.values()], ignore_index=True)
    changelog.log(STAGE, "keep_shared_columns", "*", "keep the columns present in every season file",
                  sum(d["n_dropped"] for d in dropped), f"{max(d['n_columns_in_file'] for d in dropped)} columns",
                  f"{len(order) - 3} shared columns")
    log.info("shared columns across %d seasons: %d (Time is not shared: %s - kept separately for the dates stage)",
             len(seasons), len(order) - 3, "Time" not in shared)

    # 'Time' (kick-off) exists only from 2019-20; keep it even though it is not shared,
    # because the dates stage needs it - the missing seasons simply get NA.
    if "Time" not in shared:
        times = pd.concat([df.get("Time", pd.Series(pd.NA, index=df.index)) for df in seasons.values()],
                          ignore_index=True)
        all_rows.insert(all_rows.columns.get_loc("Date") + 1, "Time", times)

    # fully empty lines at the end of some files are rejected, not silently dropped
    data_cols = [c for c in all_rows.columns if c not in ("season_code", "source_file", "source_row")]
    empty = all_rows[data_cols].isna().all(axis=1)
    if empty.any():
        rej = all_rows[empty].copy()
        rej["reject_reason"] = "empty_row"
        save_rejected(rej, "football_data_empty_rows")
        changelog.log(STAGE, "drop_empty_rows", "*", "row with no values -> rejected", int(empty.sum()))
    else:
        save_rejected(all_rows.head(0).assign(reject_reason=pd.Series(dtype=str)), "football_data_empty_rows")
    all_rows = all_rows[~empty].reset_index(drop=True)
    write_interim(all_rows, "fd_ingested.csv")
    return all_rows


# ------------------------------------------------------------------ Wikipedia results grids
def _stage_label(table) -> str:
    """Stage name from the nearest heading above the grid (2024-25 has three grids)."""
    heading = table.find_previous(["h2", "h3", "h4"])
    text = heading.get_text(" ", strip=True).lower() if heading else ""
    if "championship" in text:
        return "championship_round"
    if "relegation" in text:
        return "relegation_round"
    return "regular_season"


def parse_wiki_page(html: str, season_title: str, source_file: str) -> pd.DataFrame:
    """Return one row per grid cell. The grid header holds 3-letter abbreviations in
    the same order as the row names, so column j is the team of row j."""
    marker = load_config()["sources"]["wikipedia"]["grid_marker"]
    soup = BeautifulSoup(html, "lxml")
    grids = [t for t in soup.select("table.wikitable")
             if t.find("tr") and marker in t.find("tr").get_text(" ", strip=True)]
    records = []
    for g_no, table in enumerate(grids, start=1):
        stage = _stage_label(table)
        rows = table.find_all("tr")
        header = rows[0].find_all(["th", "td"])[1:]
        abbrs = [h.get_text(strip=True) for h in header]
        titles = [(h.find("a") or {}).get("title", "") if h.find("a") else "" for h in header]
        body = [r for r in rows[1:] if len(r.find_all(["th", "td"])) == len(header) + 1]
        names = [strip_footnotes(r.find_all(["th", "td"])[0].get_text(" ", strip=True)) for r in body]
        if len(names) != len(abbrs):
            log.warning("%s grid %d: %d rows but %d columns - skipped", season_title, g_no,
                        len(names), len(abbrs))
            continue
        for i, r in enumerate(body):
            cells = r.find_all(["th", "td"])[1:]
            for j, c in enumerate(cells):
                raw = c.get_text("", strip=True)
                ctype = "diagonal" if i == j else classify_grid_cell(raw)
                records.append({
                    "season": wiki_title_to_label(season_title), "stage": stage, "grid_no": g_no,
                    "grid_row": i + 1, "grid_col": j + 1,
                    "home_team_raw": names[i], "away_team_raw": names[j],
                    "away_abbr": abbrs[j], "away_link_title": titles[j],
                    "cell_raw": raw, "cell_type": ctype, "source_file": source_file,
                })
    return pd.DataFrame(records)


def check_positional_alignment(cells: pd.DataFrame) -> int:
    """The column header link (e.g. 'Al Ahly SC') must describe the same club as the
    row name in the same position; returns the number of suspicious columns."""
    from .text_features import similarity
    cols = cells.drop_duplicates(["season", "grid_no", "grid_col"])
    bad = cols[cols.apply(lambda r: r["away_link_title"] != "" and
                          similarity(r["away_team_raw"], r["away_link_title"]) < 0.5, axis=1)]
    for _, r in bad.iterrows():
        log.warning("alignment check: %s col %d row-name '%s' vs header link '%s'",
                    r["season"], r["grid_col"], r["away_team_raw"], r["away_link_title"])
    return len(bad)


def ingest_wikipedia(manifest: Manifest) -> pd.DataFrame:
    frames = []
    for _, r in manifest.files_for_source("wikipedia").iterrows():
        title = r["notes"].split("season page ")[1].split(";")[0]
        html = (manifest.path.parent / r["file"]).read_text(encoding="utf-8")
        df = parse_wiki_page(html, title, r["file"].split("/")[-1])
        log.info("parsed %s: %d grid(s), %d cells (%s)", r["file"], df["grid_no"].nunique(), len(df),
                 df["cell_type"].value_counts().to_dict())
        frames.append(df)
    cells = pd.concat(frames, ignore_index=True)
    n_bad = check_positional_alignment(cells)
    log.info("positional alignment check: %d suspicious columns", n_bad)
    write_interim(cells, "wiki_grid_cells.csv")
    return cells


# ------------------------------------------------------------------ TheSportsDB
API_FIELDS = ["idTeam", "strTeam", "strTeamAlternate", "strTeamShort", "intFormedYear", "strSport",
              "strGender", "strCountry", "strLeague", "idLeague", "strStadium", "idVenue", "strLocation",
              "strKeywords", "strWebsite"]


def ingest_sportsdb(manifest: Manifest) -> pd.DataFrame:
    rows = []
    for _, r in manifest.files_for_source("thesportsdb").iterrows():
        payload = json.loads((manifest.path.parent / r["file"]).read_text(encoding="utf-8"))
        kind, query = r["notes"].split(" query ")
        for k, team in enumerate(payload.get("teams") or []):
            rec = {f: team.get(f) for f in API_FIELDS}  # nested JSON -> flat row
            rec.update({"query_kind": kind, "query": query.strip("'"),
                        "source_file": r["file"].split("/")[-1], "record_index": k})
            rows.append(rec)
    df = pd.DataFrame(rows)
    log.info("API records read: %d from %d responses", len(df),
             len(manifest.files_for_source("thesportsdb")))
    write_interim(df, "sportsdb_ingested.csv")
    return df


def run() -> None:
    changelog = Changelog()
    changelog.reset_stage(STAGE)
    manifest = Manifest()
    ingest_football_data(manifest, changelog)
    ingest_wikipedia(manifest)
    ingest_sportsdb(manifest)
