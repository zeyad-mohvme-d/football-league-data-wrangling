# Refresh schedule and retry plan

Owner: Validation & publishing lead.

## When to refresh

Football results change weekly during a season (August to May), so the dataset is refreshed **once a week, every Tuesday at 06:00 UTC** (after the weekend and Monday matches). Outside the season a monthly run is enough.

A refresh means:

1. add the new season code to `config.yaml` (`sources.football_data.seasons` / `sources.wikipedia.seasons`) when a season starts;
2. run `python -m src.pipeline --download` - only URLs not yet in `data/raw/MANIFEST.csv` are fetched. Because "raw is sacred", a changed file for the *current* season is saved as a **new dated snapshot** (the manifest keeps every version); to refresh the current season, remove its manifest line first so the new snapshot is downloaded and recorded, never overwrite an old file;
3. the pipeline re-runs all stages offline, re-validates and republishes `data/final/`.

## Windows Task Scheduler

```powershell
schtasks /Create /TN "Project15_FootballPipeline" /SC WEEKLY /D TUE /ST 08:00 /TR "cmd /c cd /d C:\path\to\team_XX_football_league && python -m src.pipeline --download >> logs\scheduler.log 2>&1"
```

(08:00 Cairo time = 06:00 UTC in winter.)

## cron (Linux / macOS)

```cron
# m h dom mon dow   command          (server clock in UTC)
0 6 * * 2  cd /path/to/team_XX_football_league && python -m src.pipeline --download >> logs/scheduler.log 2>&1
```

## Retry plan

| Level | What happens | Where |
|---|---|---|
| Request | Every HTTP call has a 30 s timeout and up to 5 attempts. On HTTP 429/500/502/503/504 or a connection error it waits 2, 4, 8, 16 s (or the server's `Retry-After`, e.g. TheSportsDB sends 120 s) before retrying. | `src/http_client.py`, `config.yaml -> http` |
| Request fails 5 times | The error is logged and the download step stops with an exception; nothing partial is written to the manifest, so the next run simply tries again. | `PoliteClient.get()` |
| Whole run fails | The scheduler runs again next week. If two runs in a row fail, the team checks `logs/pipeline.log`; if a source is dead, it is replaced with an equivalent source and the change is recorded in `reports/source_evaluation.md`. | team procedure |
| Raw file corrupted | `python -m src.pipeline --verify-only` re-hashes every raw file; a mismatch stops the pipeline before any stage runs. | `src/pipeline.py -> verify_raw()` |
