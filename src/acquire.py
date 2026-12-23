"""Download step: fetch the 3 sources from their public links into data/raw.

Owners: Files & profiling lead (football-data files, manifest),
        Scraping & text lead (Wikipedia scraper + cache),
        API & integration lead (TheSportsDB; Anas-Elsaka).

Rules implemented here
  * Raw is sacred: a URL already listed in MANIFEST.csv is never downloaded again;
    the saved file is the cache that every later run reads (offline).
  * Dated filenames: <name>_<YYYY-MM-DD>.<ext> (retrieval date in UTC).
  * Every snapshot is hashed (sha256) and recorded with its row count.
  * Wikipedia: robots.txt checked, descriptive User-Agent, >= 1 s between requests.
  * TheSportsDB: timeout + retries with increasing waits (see http_client.py).
  * --download-sample N writes N records per source into data/raw_sample/ only.
"""
from __future__ import annotations

import io
import json
from pathlib import Path
from urllib.parse import quote

import pandas as pd

from .common import Manifest, load_config, path, stage_logger, utc_today
from .http_client import PoliteClient
from .text_features import slugify

log = stage_logger("acquire")


# ------------------------------------------------------------------ football-data.co.uk
def football_data_urls() -> list[tuple[str, str]]:
    cfg = load_config()
    src = cfg["sources"]["football_data"]
    league = cfg["project"]["personal_twist"]["european_league_code"]
    return [(s, src["url_template"].format(season_code=s, league_code=league)) for s in src["seasons"]]


def fetch_football_data(manifest: Manifest, client: PoliteClient) -> None:
    league = load_config()["project"]["personal_twist"]["european_league_code"]
    out_dir = path("raw") / "football_data"
    out_dir.mkdir(parents=True, exist_ok=True)
    for season, url in football_data_urls():
        if manifest.has_url(url):
            log.info("cached, not downloading again: %s", url)
            continue
        resp = client.get(url)
        f = out_dir / f"{league}_{season}_{utc_today()}.csv"
        f.write_bytes(resp.content)  # bytes exactly as served
        rows = len(pd.read_csv(io.BytesIO(resp.content), encoding="latin-1", on_bad_lines="skip"))
        manifest.add(f, "football_data", url, rows, f"season {season}, league {league}")
        log.info("saved %s (%d rows)", f.name, rows)


# ------------------------------------------------------------------ Wikipedia
def wikipedia_urls() -> list[tuple[str, str]]:
    src = load_config()["sources"]["wikipedia"]
    return [(t, src["url_template"].format(season_title=t)) for t in src["seasons"]]


def fetch_wikipedia(manifest: Manifest, client: PoliteClient) -> None:
    out_dir = path("raw") / "wikipedia"
    out_dir.mkdir(parents=True, exist_ok=True)
    for title, url in wikipedia_urls():
        if manifest.has_url(url):
            log.info("cache hit, live site not contacted: %s", url)
            continue
        resp = client.get(url)
        f = out_dir / f"egyptian_premier_league_{slugify(title)}_{utc_today()}.html"
        f.write_bytes(resp.content)
        n_grids = resp.text.count(load_config()["sources"]["wikipedia"]["grid_marker"])
        manifest.add(f, "wikipedia", url, n_grids, f"season page {title}; rows = results grids on page")
        log.info("saved %s (%d grids)", f.name, n_grids)


# ------------------------------------------------------------------ TheSportsDB
def sportsdb_base() -> str:
    src = load_config()["sources"]["thesportsdb"]
    return src["base_url"].format(api_key=src["api_key"])


def sportsdb_queries() -> list[tuple[str, str, dict]]:
    """(kind, url, params) for every request: one league listing per league,
    then one team search per distinct API query name (from the reviewed alias table)."""
    src = load_config()["sources"]["thesportsdb"]
    base = sportsdb_base()
    queries = [("league", f"{base}/search_all_teams.php", {"l": name})
               for name in src["league_names"].values()]
    aliases = pd.read_csv(path("reference") / "team_aliases.csv", dtype=str).fillna("")
    for q in sorted(set(aliases["api_query"]) - {""}):
        queries.append(("team", f"{base}/searchteams.php", {"t": q}))
    return queries


def full_url(url: str, params: dict) -> str:
    return url + "?" + "&".join(f"{k}={quote(v)}" for k, v in params.items())


def fetch_thesportsdb(manifest: Manifest, client: PoliteClient) -> None:
    out_dir = path("raw") / "thesportsdb"
    out_dir.mkdir(parents=True, exist_ok=True)
    for kind, url, params in sportsdb_queries():
        u = full_url(url, params)
        if manifest.has_url(u):
            continue
        resp = client.get(url, params=params)
        payload = resp.json()
        teams = payload.get("teams") or []
        label = list(params.values())[0]
        f = out_dir / f"{kind}_{slugify(label)}_{utc_today()}.json"
        f.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        manifest.add(f, "thesportsdb", u, len(teams), f"{kind} query '{label}'")
        log.info("saved %s (%d team records)", f.name, len(teams))


# ------------------------------------------------------------------ entry points
def download_all() -> None:
    """Fetch whatever is missing from the raw folder (already-saved URLs are skipped)."""
    http = load_config()["http"]
    manifest = Manifest()
    scraper = PoliteClient(min_delay=http["scrape_delay_seconds"], respect_robots=True)
    fetch_football_data(manifest, scraper)
    fetch_wikipedia(manifest, scraper)
    api = PoliteClient(min_delay=http["api_delay_seconds"], respect_robots=False)
    fetch_thesportsdb(manifest, api)
    log.info("download finished: %d scraper requests, %d API requests",
             scraper.request_count, api.request_count)


def download_sample(n: int = 10) -> Path:
    """Examiner's live check: download n records per source into data/raw_sample/ only."""
    http = load_config()["http"]
    out = path("raw_sample")
    manifest = Manifest(out / "MANIFEST.csv")
    client = PoliteClient(min_delay=http["scrape_delay_seconds"])
    # 1) football-data: first n rows of the latest season
    season, url = football_data_urls()[-1]
    raw = client.get(url).content
    df = pd.read_csv(io.BytesIO(raw), encoding="latin-1").head(n)
    f = out / f"football_data_{season}_sample_{utc_today()}.csv"
    df.to_csv(f, index=False)
    manifest.add(f, "football_data", url, len(df), f"first {n} rows (sample)")
    # 2) Wikipedia: latest season page, first n played grid cells
    from .stage1_ingestion import parse_wiki_page  # local import avoids a cycle
    title, url = wikipedia_urls()[-1]
    html = client.get(url).text
    cells = parse_wiki_page(html, title, source_file="sample")
    cells = cells[cells["cell_type"] == "score"].head(n)
    f = out / f"wikipedia_{slugify(title)}_sample_{utc_today()}.csv"
    cells.to_csv(f, index=False, encoding="utf-8")
    manifest.add(f, "wikipedia", url, len(cells), f"first {n} score cells (sample)")
    # 3) TheSportsDB: league listing (the free key returns at most 10 teams)
    api = PoliteClient(min_delay=http["api_delay_seconds"], respect_robots=False)
    league = list(load_config()["sources"]["thesportsdb"]["league_names"].values())[0]
    payload = api.get(f"{sportsdb_base()}/search_all_teams.php", params={"l": league}).json()
    teams = (payload.get("teams") or [])[:n]
    f = out / f"thesportsdb_{slugify(league)}_sample_{utc_today()}.json"
    f.write_text(json.dumps({"teams": teams}, ensure_ascii=False, indent=1), encoding="utf-8")
    manifest.add(f, "thesportsdb", full_url(f"{sportsdb_base()}/search_all_teams.php", {"l": league}),
                 len(teams), f"first {n} teams (sample)")
    log.info("sample download written to %s", out)
    return out
