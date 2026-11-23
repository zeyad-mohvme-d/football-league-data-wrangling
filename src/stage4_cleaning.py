"""Pipeline step 4 - Cleaning: missing values, team-name standardisation, duplicates.

Owner: Cleaning lead.

Written missing-value policy (also in README):
  M1  Core match fields (both team names, both goal counts) missing -> the row is rejected.
  M2  Optional match statistics (referee, shots, cards, corners, half-time score) are left
      missing (NA). They are never filled: an invented shot count is worse than a gap.
      Egyptian grid matches have no statistics at all -> NA by design (structural missingness).
  M3  The API writes "missing" in several ways ("", " ", null, "None", "N/A", "-", and 0 for
      the founding year). All of them become NA before anything is counted.
  M4  A founding year outside [founded_year_min, current year] becomes NA (not plausible).
  M5  Dates: no imputation. Egyptian matches keep date_unknown = True.

Team names (defense Q5):
  every raw name -> one standard team_id through
    1. the reviewed alias table reference/team_aliases.csv (abbreviations, renamed clubs),
    2. fuzzy matching of the name against TheSportsDB records of the same country
       (score >= fuzzy_auto_accept accepted; review band decided in
       reference/fuzzy_review_decisions.csv; below fuzzy_review_min = no match),
    3. unmatched names are fuzzy-compared with already-resolved names of the same league.
  Results: data/interim/team_name_mapping.csv and reports/team_match_review.csv.

Inputs : data/interim/matches_stacked.csv, data/interim/sportsdb_ingested.csv
Outputs: data/interim/matches_clean.csv, data/interim/teams_clean.csv,
         data/interim/sportsdb_candidates_clean.csv, data/interim/team_name_mapping.csv,
         data/rejected/*.csv, reports/team_match_review.csv
"""
from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd

from .common import Changelog, load_config, path, read_interim, save_rejected, stage_logger, write_interim
from .text_features import (is_arabic, normalize_arabic, normalize_team_name, similarity, slugify,
                            split_alternate_names)

STAGE = "4_cleaning"
log = stage_logger(STAGE)

MISSING_TOKENS = {"", " ", "null", "none", "nan", "n/a", "na", "-", "--", "?"}


# ------------------------------------------------------------------ API team records
def normalize_missing(df: pd.DataFrame, changelog: Changelog) -> pd.DataFrame:
    df = df.copy()
    for col in df.columns:
        if df[col].dtype != object:
            continue
        s = df[col]
        mask = s.notna() & s.astype(str).str.strip().str.lower().isin(MISSING_TOKENS)
        if mask.any():
            changelog.log(STAGE, "normalize_missing_tokens", col, "M3: empty/null-like token -> NA",
                          int(mask.sum()), repr(s[mask].iloc[0]), "NA")
            df.loc[mask, col] = pd.NA
    return df


def clean_sportsdb(changelog: Changelog) -> pd.DataFrame:
    cfg = load_config()
    raw = read_interim("sportsdb_ingested.csv", dtype=str, keep_default_na=False)
    df = normalize_missing(raw, changelog)
    # founding year: 0 means unknown; implausible years -> NA (M3, M4)
    year = pd.to_numeric(df["intFormedYear"], errors="coerce")
    zero = year == 0
    changelog.log(STAGE, "founded_year_zero", "intFormedYear", "M3: 0 means unknown -> NA", int(zero.sum()),
                  "0", "NA")
    year = year.mask(zero)
    lo, hi = cfg["thresholds"]["founded_year_min"], datetime.now(timezone.utc).year
    bad = year.notna() & ((year < lo) | (year > hi))
    changelog.log(STAGE, "founded_year_range", "intFormedYear", f"M4: outside [{lo}, {hi}] -> NA",
                  int(bad.sum()))
    df["founded_year"] = year.mask(bad).astype("Int64")
    df["founded_year_raw"] = raw["intFormedYear"]

    league_of_country = {c: lg for lg, cs in cfg["sources"]["thesportsdb"]["countries"].items() for c in cs}
    countries = set(league_of_country)
    reason = pd.Series(pd.NA, index=df.index, dtype=object)
    reason[df["strSport"] != "Soccer"] = "not_soccer"
    reason[reason.isna() & (df["strGender"].fillna("Male") == "Female")] = "womens_team"
    reason[reason.isna() & ~df["strCountry"].isin(countries)] = "outside_target_countries"
    dup = reason.isna() & df.duplicated("idTeam", keep="first")
    reason[dup] = "duplicate_record_same_idTeam"
    rej = df[reason.notna()].assign(reject_reason=reason[reason.notna()])
    save_rejected(rej, "thesportsdb_records_rejected")
    for r, n in rej["reject_reason"].value_counts().items():
        changelog.log(STAGE, f"api_reject_{r}", "idTeam", f"API record rejected: {r}", int(n),
                      rej.loc[rej["reject_reason"] == r, "strTeam"].iloc[0], "rejected")
    keep = df[reason.isna()].copy()

    # Arabic / English alternate names packed in one cell (text feature)
    alts = keep["strTeamAlternate"].map(split_alternate_names)
    keep["arabic_name"] = alts.map(lambda xs: next((normalize_arabic(x) for x in xs if is_arabic(x)), pd.NA))
    keep["alternate_names_en"] = alts.map(lambda xs: "; ".join(x for x in xs if not is_arabic(x)))
    changelog.log(STAGE, "extract_arabic_name", "strTeamAlternate",
                  "split packed alternates, detect Arabic script, normalise alef/yaa/taa marbuta",
                  int(keep["arabic_name"].notna().sum()),
                  keep.loc[keep["arabic_name"].notna(), "strTeamAlternate"].iloc[0]
                  if keep["arabic_name"].notna().any() else "",
                  keep["arabic_name"].dropna().iloc[0] if keep["arabic_name"].notna().any() else "")
    keep["league"] = keep["strCountry"].map(league_of_country)
    log.info("API records: %d raw -> %d candidates + %d rejected", len(raw), len(keep), len(rej))
    write_interim(keep, "sportsdb_candidates_clean.csv")
    return keep


# ------------------------------------------------------------------ team-name resolution
def best_candidate(names: list[str], cands: pd.DataFrame) -> tuple[pd.Series | None, float, str]:
    """Highest similarity between any of `names` and a candidate's name/short/alternates."""
    best, best_score, best_on = None, 0.0, ""
    for _, c in cands.iterrows():
        alternates = c["alternate_names_en"] if pd.notna(c["alternate_names_en"]) else ""
        options = [c["strTeam"]] + [x for x in alternates.split("; ") if x]
        for n in names:
            for o in options:
                s = similarity(n, o)
                if s > best_score:
                    best, best_score, best_on = c, s, o
    return best, best_score, best_on


def load_review_decisions() -> pd.DataFrame:
    f = path("reference") / "fuzzy_review_decisions.csv"
    if f.exists():
        return pd.read_csv(f, dtype=str).fillna("")
    return pd.DataFrame(columns=["league", "raw_name", "candidate_team", "decision", "reviewer_note"])


def resolve_team_names(matches: pd.DataFrame, cands: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    th = load_config()["thresholds"]
    aliases = pd.read_csv(path("reference") / "team_aliases.csv", dtype=str).fillna("")
    reviews = load_review_decisions()
    raw_names = pd.concat([
        matches[["league", "home_team_raw", "source"]].rename(columns={"home_team_raw": "raw_name"}),
        matches[["league", "away_team_raw", "source"]].rename(columns={"away_team_raw": "raw_name"}),
    ]).groupby(["league", "raw_name"])["source"].first().reset_index()

    rows, review_rows = [], []
    for _, r in raw_names.iterrows():
        al = aliases[(aliases["league"] == r["league"]) & (aliases["raw_name"] == r["raw_name"])]
        api_query = al["api_query"].iloc[0] if len(al) else r["raw_name"]
        override = al["canonical_override"].iloc[0] if len(al) else ""
        manual = al["manual_match"].iloc[0] if len(al) else ""
        pool = cands[cands["league"] == r["league"]]
        # The search term (api_query) is NOT evidence of identity: we score the raw name
        # itself (and a reviewed rename override) against the API names.
        names = [r["raw_name"]] + ([override] if override else [])
        cand, score, on = best_candidate(names, pool)
        decision, method = "no_match", "unmatched"
        if manual:
            hit = pool[pool["strTeam"] == manual]
            if len(hit):  # reviewed exception, e.g. nickname 'Wolves'
                cand, on, decision, method = hit.iloc[0], manual, "accept", "manual_match"
        if decision == "accept":
            pass
        elif cand is not None and score >= th["fuzzy_auto_accept"]:
            decision = "accept"
            method = "exact" if normalize_team_name(on) in {normalize_team_name(n) for n in names} else "fuzzy_auto"
        elif cand is not None and score >= th["fuzzy_review_min"]:
            hit = reviews[(reviews["league"] == r["league"]) & (reviews["raw_name"] == r["raw_name"])
                          & (reviews["candidate_team"] == cand["strTeam"])]
            decision = hit["decision"].iloc[0] if len(hit) else "pending_review"
            method = "fuzzy_reviewed" if decision == "accept" else "unmatched"
            review_rows.append({"league": r["league"], "raw_name": r["raw_name"], "api_query": api_query,
                                "candidate_team": cand["strTeam"], "matched_on": on, "score": score,
                                "decision": decision,
                                "reviewer_note": hit["reviewer_note"].iloc[0] if len(hit) else ""})
            if decision == "pending_review":
                log.warning("fuzzy match needs review: %s '%s' -> '%s' (%.2f)", r["league"], r["raw_name"],
                            cand["strTeam"], score)
        accepted = decision == "accept"
        if override:
            method = "rename_override+" + method
        rows.append({
            "league": r["league"], "raw_name": r["raw_name"], "first_seen_in": r["source"],
            "normalized_name": normalize_team_name(r["raw_name"]), "api_query": api_query,
            "canonical_override": override,
            "sportsdb_id": cand["idTeam"] if accepted else pd.NA,
            "sportsdb_name": cand["strTeam"] if accepted else pd.NA,
            "best_candidate": cand["strTeam"] if cand is not None else pd.NA,
            "match_score": score, "method": method,
        })
    mapping = pd.DataFrame(rows)

    # step 3: names still unmatched -> fuzzy against resolved names of the same league
    for i, r in mapping[mapping["sportsdb_id"].isna()].iterrows():
        resolved = mapping[(mapping["league"] == r["league"]) & mapping["sportsdb_id"].notna()]
        scores = resolved["raw_name"].map(lambda n: similarity(n, r["raw_name"]))
        if len(scores) and scores.max() >= th["fuzzy_auto_accept"]:
            j = scores.idxmax()
            mapping.loc[i, ["sportsdb_id", "sportsdb_name"]] = mapping.loc[j, ["sportsdb_id", "sportsdb_name"]]
            mapping.loc[i, "method"] = "fuzzy_variant_of:" + mapping.loc[j, "raw_name"]
            mapping.loc[i, "match_score"] = scores.max()

    # standard team name and ID
    def std_name(r):
        if pd.notna(r["sportsdb_name"]):
            return r["sportsdb_name"]
        return r["canonical_override"] or r["api_query"] or r["raw_name"]
    mapping["team_name"] = mapping.apply(std_name, axis=1)
    mapping["team_id"] = mapping["league"] + "-" + mapping["team_name"].map(slugify)
    review = pd.DataFrame(review_rows, columns=["league", "raw_name", "api_query", "candidate_team",
                                                "matched_on", "score", "decision", "reviewer_note"])
    return mapping, review


# ------------------------------------------------------------------ match rows
def clean_matches(matches: pd.DataFrame, mapping: pd.DataFrame, changelog: Changelog) -> pd.DataFrame:
    th = load_config()["thresholds"]
    m = matches.copy()
    m["trace_steps"] = ""

    def trace(mask, step):
        m.loc[mask, "trace_steps"] = m.loc[mask, "trace_steps"].where(m.loc[mask, "trace_steps"] == "",
                                                                       m.loc[mask, "trace_steps"] + ";") + step

    trace(m["source"] == "wikipedia", "grid_to_long;split_score")
    trace((m["source"] == "wikipedia") & m["result_note"].fillna("").ne(""), "strip_score_footnote")
    trace(m["source"] == "football-data.co.uk", "keep_shared_columns;parse_dates")
    trace(m["time_known"].astype(str) == "True", "kickoff_to_utc")

    # M1: core fields
    core = ["home_team_raw", "away_team_raw", "home_goals", "away_goals"]
    miss = m[core].isna().any(axis=1)
    reasons = pd.Series(pd.NA, index=m.index, dtype=object)
    reasons[miss] = "missing_core_field"
    hg, ag = pd.to_numeric(m["home_goals"], errors="coerce"), pd.to_numeric(m["away_goals"], errors="coerce")
    implausible = ~miss & ((hg < 0) | (ag < 0) | (hg > th["max_goals_one_team"]) | (ag > th["max_goals_one_team"]))
    reasons[implausible] = "implausible_goals"

    # team IDs (mapping is many raw names -> one team_id)
    key = mapping.set_index(["league", "raw_name"])
    assert key.index.is_unique, "a raw name must map to exactly one team"
    for side in ("home", "away"):
        idx = pd.MultiIndex.from_arrays([m["league"], m[f"{side}_team_raw"]])
        m[f"{side}_team_id"] = key["team_id"].reindex(idx).to_numpy()
        m[f"{side}_team_name"] = key["team_name"].reindex(idx).to_numpy()
    renamed = (m["home_team_raw"] != m["home_team_name"]) | (m["away_team_raw"] != m["away_team_name"])
    trace(renamed, "team_name_mapped")
    ex = m[m["home_team_raw"] != m["home_team_name"]].iloc[0]
    changelog.log(STAGE, "team_name_mapped", "home_team_raw/away_team_raw",
                  "raw name -> standard team_id via alias table + fuzzy match", int(renamed.sum()),
                  ex["home_team_raw"], f"{ex['home_team_name']} ({ex['home_team_id']})")

    # self-match is impossible
    same = reasons.isna() & (m["home_team_id"] == m["away_team_id"])
    reasons[same] = "home_equals_away"

    # duplicates: the same fixture twice in the same league/season/stage
    dup = reasons.isna() & m.duplicated(["league", "season", "stage", "home_team_id", "away_team_id"], keep="first")
    reasons[dup] = "duplicate_fixture"
    changelog.log(STAGE, "deduplicate_fixtures", "league+season+stage+home+away",
                  "second copy of the same fixture -> rejected", int(dup.sum()))

    # result letter from the file vs. result computed from goals
    mismatch = m["result_raw"].notna() & (m["result_raw"] != m["result"])
    changelog.log(STAGE, "check_result_letter", "result_raw", "FTR must agree with goals; computed value kept",
                  int(mismatch.sum()))

    # referee: empty text -> NA (M2), whitespace trimmed
    ref = m["referee"].astype("string").str.strip()
    changed = ref.ne(m["referee"].astype("string")) & ref.notna()
    m["referee"] = ref
    changelog.log(STAGE, "trim_referee", "referee", "strip surrounding spaces", int(changed.sum()))

    rej = m[reasons.notna()].assign(reject_reason=reasons[reasons.notna()])
    save_rejected(rej, "matches_rejected_in_cleaning")
    for r, n in rej["reject_reason"].value_counts().items():
        changelog.log(STAGE, f"reject_{r}", "*", f"match row rejected: {r}", int(n))
    m = m[reasons.isna()].copy()
    m["home_goals"], m["away_goals"] = m["home_goals"].astype(int), m["away_goals"].astype(int)
    m["total_goals"] = m["home_goals"] + m["away_goals"]
    log.info("matches: %d in -> %d clean + %d rejected", len(matches), len(m), len(rej))
    return m


def build_teams(mapping: pd.DataFrame, cands: pd.DataFrame) -> pd.DataFrame:
    teams = mapping.groupby("team_id").agg(
        team_name=("team_name", "first"), league=("league", "first"),
        sportsdb_id=("sportsdb_id", "first"),
        name_variants=("raw_name", lambda s: "; ".join(sorted(set(s)))),
        n_name_variants=("raw_name", "nunique")).reset_index()
    details = cands.drop_duplicates("idTeam")[["idTeam", "founded_year", "strStadium", "strLocation",
                                               "arabic_name", "alternate_names_en", "strTeamShort", "strWebsite"]]
    details = details.rename(columns={"idTeam": "sportsdb_id", "strStadium": "stadium", "strLocation": "location",
                                      "strTeamShort": "short_name", "strWebsite": "website"})
    teams = teams.merge(details, on="sportsdb_id", how="left", validate="m:1")
    country = {lg: cs[0] for lg, cs in load_config()["sources"]["thesportsdb"]["countries"].items()}
    teams["country"] = teams["league"].map(country)
    return teams


def run() -> None:
    changelog = Changelog()
    changelog.reset_stage(STAGE)
    cands = clean_sportsdb(changelog)
    matches = read_interim("matches_stacked.csv", dtype={"source_row": str, "result_note": str})
    mapping, review = resolve_team_names(matches, cands)
    review.to_csv(path("reports") / "team_match_review.csv", index=False, encoding="utf-8")
    write_interim(mapping, "team_name_mapping.csv")
    log.info("team names: %d raw variants -> %d team IDs; methods %s", len(mapping), mapping["team_id"].nunique(),
             mapping["method"].str.split(":").str[0].value_counts().to_dict())
    clean = clean_matches(matches, mapping, changelog)
    write_interim(clean, "matches_clean.csv")
    teams = build_teams(mapping, cands)
    write_interim(teams, "teams_clean.csv")
