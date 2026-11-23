# Source evaluation (Discovery)

Owner: Files & profiling lead. Each source is judged on **reliability, readability, cleanliness and longevity**, plus why it was chosen and its main defects. Numbers come from `reports/data_quality_report.md`.

| | football-data.co.uk | Wikipedia (Egyptian Premier League season pages) | TheSportsDB API |
|---|---|---|---|
| Type | Downloadable CSV file per season | Scraped HTML page per season | JSON REST API (free test key `123`) |
| What it gives us | Every English Premier League match 2015-16 to 2024-25: date, kick-off time (from 2019-20), teams, full-time and half-time score, referee, shots, cards, corners, betting odds | Egyptian Premier League results 2021-22 to 2024-25 as a results grid (home teams in rows, away teams in columns) | Team details: stadium, founding year, location, alternate names (including Arabic) |
| **Reliability** | High. Maintained since 2000 by one publisher, widely used in research; scores agree with official results (our computed champions and points match the official tables). | Medium. Community-edited; grids are usually complete after the season but can contain footnotes, awarded results and edits. We save a dated snapshot so our result is reproducible. | Medium-low. Crowd-sourced; some fields empty; free key returns at most 10 teams per league listing and only the top hit per search; a search can return the wrong club ("Man United" -> "Manly United", "Nottingham Forest" -> a netball team). |
| **Readability** | Good: plain CSV, one row per match. | Poor: wide grid, header uses 3-letter abbreviations, names only in row headers; several grids on one page in 2024-25. | Good: JSON, but nested and with ~60 fields per team. |
| **Cleanliness** | Columns change between seasons (62 to 120 columns; only 38 shared); one season uses two-digit years (`13/08/16`); team names abbreviated (`Man United`, `Nott'm Forest`, `Wolves`). | En-dash scores, em-dash diagonal, empty cells for fixtures not played, footnote markers (`2–0[a]`), club renamed between seasons (Future -> Modern Future -> Modern Sport). | Missing values written as empty strings; duplicate records when two queries hit the same club; non-soccer and out-of-country results; Welsh clubs (Cardiff, Swansea) listed under Wales. |
| **Longevity** | High: same URL pattern (`/mmz4281/<season>/<league>.csv`) for 20+ years. | High for the page, but content may be edited; snapshot frozen in `data/raw`. | Uncertain: the old free key `3` was disabled during this project and replaced by `123` (documented in `config.yaml`). |
| robots.txt / terms | robots.txt fetched by the client before downloading; files are offered for free download. | `/wiki/` pages allowed for our User-Agent; we send a descriptive User-Agent with contact e-mail, wait 1.5 s between requests and download each page once (cache). | API: no scraping; we respect the rate limit (2.2 s between calls, back-off on HTTP 429 using `Retry-After`). |
| Why chosen | The project page names it; best free match-level source for a European league. | The project page names it; only free source of complete Egyptian results. | The project page names it; free, no sign-up, has stadium and founding year. |

## Dead / changed source log

* **TheSportsDB free key**: the key `3` used in most tutorials now returns *"The old '3' Free Sports API key is permanently disabled"*. Switched to the new public test key `123` (same API, same defects). No other source changed.
* **Team coverage**: four clubs (Nottingham Forest, Tala'ea El Gaish, Eastern Company, Baladiyat El Mahalla) have no usable TheSportsDB soccer record with the free key. They stay in the dataset without stadium/founding details and are listed in `reports/integration_report.md`.
