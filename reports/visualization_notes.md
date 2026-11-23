# Visualization notes

All figures are produced by `src/visualization.py` from pipeline outputs; the numbers in each finding are computed, not typed. Times are UTC.

## Figure 1. Points race through the season (line chart)

![Points race through the season (line chart)](figures/fig1_points_race.png)

**Finding.** Liverpool finished on 84 points, 10 ahead of Arsenal; at the halfway mark (game 19) the leader was Liverpool with 46 points. Built from the running total of the team-match table ordered by kick-off time (UTC).

## Figure 2. Average home vs away goals per season (bar chart)

![Average home vs away goals per season (bar chart)](figures/fig2_home_vs_away_goals.png)

**Finding.** Home sides out-scored away sides in 14 of 14 league-seasons; the smallest home advantage was ENG 2020-21 (+0.01 goals per match, the season played in empty stadiums because of COVID-19), the largest ENG 2022-23 (+0.42).

## Figure 3. Total goals per match (histogram)

![Total goals per match (histogram)](figures/fig3_total_goals_hist.png)

**Finding.** EGY: mean 2.22 goals, 14% goalless; ENG: mean 2.83 goals, 6% goalless. The Egyptian league scores fewer goals and has more goalless games.

## Figure 4. Share of missing values per column, before and after cleaning (horizontal bars)

![Share of missing values per column, before and after cleaning (horizontal bars)](figures/fig4_missing_before_after.png)

**Finding.** In the API data gaps are written as empty strings, so a naive count shows 0% missing; after token normalisation `strKeywords` is 34% missing. In the match table date/kick-off/statistics gaps (23% without a date) are structural: the Egyptian grid has no dates or statistics.

## Figure 5. Main numeric columns before and after cleaning (box plot + histogram)

![Main numeric columns before and after cleaning (box plot + histogram)](figures/fig5_numeric_before_after.png)

**Finding.** Total goals keep the same distribution (4943 -> 4943 matches, median 3): the score text was cleaned while parsing, and no parsed score was implausible. The founding-year histogram shrinks from 76 to 58 records because 18 records were duplicates returned by two queries; its shape does not change.

## Figure 6. Rows matched in the main merge vs found in one source only (bar chart)

![Rows matched in the main merge vs found in one source only (bar chart)](figures/fig6_merge_matched.png)

**Finding.** 54 teams matched in both sources, 4 appear only in the match data (no TheSportsDB record found) and 4 only in the API (league-pool teams that did not play in the selected seasons) - a coverage finding, not an error.
