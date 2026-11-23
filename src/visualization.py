"""The 6 required figures, drawn with pandas plotting on data computed by the pipeline.

Owner: Dates & transformation lead.

Project-specific figures
  fig1_points_race.png          running points through the season, top teams (line)
  fig2_home_vs_away_goals.png   average home vs away goals per season (grouped bars)
  fig3_total_goals_hist.png     total goals per match (histogram)
Common figures
  fig4_missing_before_after.png share of missing values per column, before/after cleaning (horizontal bars)
  fig5_numeric_before_after.png main numeric columns before/after cleaning (box plot + histogram)
  fig6_merge_matched.png        rows matched in the main merge vs found in one source only (bars)

Rules followed: title, axis labels with units, sorted categories, no pie charts,
chart type matches the data, numbers never typed by hand. Each figure gets a
1-2 sentence finding in reports/visualization_notes.md, built from computed values.
"""
from __future__ import annotations

import matplotlib

matplotlib.use("Agg")  # no window: figures are only saved
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

from .common import load_config, path, read_interim, stage_logger  # noqa: E402

log = stage_logger("visualization")

# validated categorical palette (fixed order, light surface)
C = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"]
plt.rcParams.update({
    "figure.facecolor": "#fcfcfb", "axes.facecolor": "#fcfcfb", "axes.edgecolor": "#8a8984",
    "axes.labelcolor": "#0b0b0b", "text.color": "#0b0b0b", "xtick.color": "#52514e",
    "ytick.color": "#52514e", "axes.grid": True, "grid.color": "#e6e5e1", "grid.linewidth": 0.6,
    "axes.spines.top": False, "axes.spines.right": False, "axes.titleweight": "bold",
    "font.size": 10, "lines.linewidth": 2,
})


def _save(fig, name: str) -> str:
    out = path("figures") / name
    fig.tight_layout()
    fig.savefig(out, dpi=150)
    plt.close(fig)
    log.info("saved figure %s", out.name)
    return name


def fig1_points_race(notes: list) -> None:
    cfg = load_config()["analysis"]
    race = read_interim("points_race.csv")
    teams = read_interim("teams_clean.csv").set_index("team_id")["team_name"]
    r = race[(race["league"] == cfg["points_race_league"]) & (race["season"] == cfg["points_race_season"])]
    final = r.groupby("team_id")["cumulative_points"].max().sort_values(ascending=False)
    top = final.head(cfg["points_race_top_n"]).index
    wide = r[r["team_id"].isin(top)].pivot(index="game_no", columns="team_id", values="cumulative_points")
    wide = wide[list(top)].rename(columns=teams)  # legend sorted by final points
    fig, ax = plt.subplots(figsize=(9, 5))
    wide.plot(ax=ax, color=C[:len(top)], marker="o", markersize=3)
    ax.set_title(f"Points race, {cfg['points_race_league']} {cfg['points_race_season']} "
                 f"(top {len(top)} by final points)")
    ax.set_xlabel("Match number in the season (games played)")
    ax.set_ylabel("Cumulative points (3 win, 1 draw)")
    ax.legend(title="Team (final rank order)", frameon=False)
    _save(fig, "fig1_points_race.png")
    leader, second = final.index[0], final.index[1]
    halfway = wide.loc[len(wide) // 2]
    notes.append(("fig1_points_race.png", "Points race through the season (line chart)",
                  f"{teams[leader]} finished on {int(final.iloc[0])} points, {int(final.iloc[0] - final.iloc[1])} "
                  f"ahead of {teams[second]}; at the halfway mark (game {len(wide) // 2}) the leader was "
                  f"{halfway.idxmax()} with {int(halfway.max())} points. Built from the running total of the "
                  f"team-match table ordered by kick-off time (UTC)."))


def fig2_home_away(notes: list) -> None:
    m = read_interim("matches_integrated.csv", usecols=["league", "season", "home_goals", "away_goals"])
    avg = m.groupby(["league", "season"])[["home_goals", "away_goals"]].mean().sort_index()
    avg.index = [f"{lg} {s}" for lg, s in avg.index]
    avg.columns = ["Home goals", "Away goals"]
    fig, ax = plt.subplots(figsize=(11, 5))
    avg.plot.bar(ax=ax, color=C[:2], width=0.8, edgecolor="#fcfcfb", linewidth=1)
    ax.set_title("Average goals per match: home side vs away side, by league and season")
    ax.set_xlabel("League and season (sorted)")
    ax.set_ylabel("Average goals per match (goals)")
    ax.legend(frameon=False)
    plt.setp(ax.get_xticklabels(), rotation=45, ha="right")
    _save(fig, "fig2_home_vs_away_goals.png")
    adv = (avg["Home goals"] - avg["Away goals"])
    notes.append(("fig2_home_vs_away_goals.png", "Average home vs away goals per season (bar chart)",
                  f"Home sides out-scored away sides in {int((adv > 0).sum())} of {len(adv)} league-seasons; "
                  f"the smallest home advantage was {adv.idxmin()} ({adv.min():+.2f} goals per match"
                  + (", the season played in empty stadiums because of COVID-19" if adv.idxmin() == "ENG 2020-21" else "")
                  + f"), the largest {adv.idxmax()} ({adv.max():+.2f})."))


def fig3_total_goals(notes: list) -> None:
    m = read_interim("matches_integrated.csv", usecols=["league", "total_goals"])
    wide = pd.DataFrame({lg: g["total_goals"].reset_index(drop=True) for lg, g in m.groupby("league")})
    fig, axes = plt.subplots(1, wide.shape[1], figsize=(10, 4.5), sharex=True)
    bins = [x - 0.5 for x in range(0, int(m["total_goals"].max()) + 2)]
    for ax, (lg, col), color in zip(axes, wide.items(), C):
        col.dropna().plot.hist(ax=ax, bins=bins, color=color, edgecolor="#fcfcfb", linewidth=1)
        ax.set_title(f"{lg}: total goals per match (n={col.notna().sum()})")
        ax.set_xlabel("Total goals in the match (goals)")
        ax.set_ylabel("Number of matches")
    _save(fig, "fig3_total_goals_hist.png")
    stats = m.groupby("league")["total_goals"].agg(["mean", lambda s: (s == 0).mean()])
    stats.columns = ["mean", "goalless"]
    txt = "; ".join(f"{lg}: mean {r['mean']:.2f} goals, {r['goalless']:.0%} goalless" for lg, r in stats.iterrows())
    notes.append(("fig3_total_goals_hist.png", "Total goals per match (histogram)",
                  f"{txt}. " + ("The Egyptian league scores fewer goals and has more goalless games."
                               if stats.loc["EGY", "mean"] < stats.loc["ENG", "mean"] else
                               "The English league scores fewer goals.")))


def fig4_missing(notes: list) -> None:
    before_m = read_interim("matches_stacked.csv")
    after_m = read_interim("matches_integrated.csv")
    cols = ["match_date", "kickoff_utc", "referee", "home_shots", "ht_home_goals", "home_goals", "away_goals",
            "home_team_raw"]
    mm = pd.DataFrame({"Before cleaning": before_m[cols].isna().mean(),
                       "After cleaning": after_m[cols].isna().mean()}) * 100
    raw_t = read_interim("sportsdb_ingested.csv", dtype=str, keep_default_na=False)
    raw_t = raw_t[raw_t["strSport"] == "Soccer"]
    clean_t = read_interim("sportsdb_candidates_clean.csv", dtype=str)
    tcols = {"intFormedYear": "founded_year", "strStadium": "strStadium", "strLocation": "strLocation",
             "strTeamAlternate": "strTeamAlternate", "strKeywords": "strKeywords", "strWebsite": "strWebsite"}
    tm = pd.DataFrame({"Before cleaning": [raw_t[c].isna().mean() for c in tcols],
                       "After cleaning": [clean_t[v].isna().mean() for v in tcols.values()]},
                      index=list(tcols)) * 100
    fig, axes = plt.subplots(1, 2, figsize=(12, 5))
    for ax, df, title in [(axes[0], mm, "Match table"), (axes[1], tm, "API team records")]:
        df.sort_values("After cleaning").plot.barh(ax=ax, color=C[:2], width=0.8, edgecolor="#fcfcfb")
        ax.set_title(f"{title}: missing values per column")
        ax.set_xlabel("Missing values (% of rows)")
        ax.set_ylabel("Column")
        ax.legend(frameon=False, loc="lower right")
    _save(fig, "fig4_missing_before_after.png")
    hid = (tm["After cleaning"] - tm["Before cleaning"]).sort_values(ascending=False)
    notes.append(("fig4_missing_before_after.png", "Share of missing values per column, before and after cleaning "
                  "(horizontal bars)",
                  f"In the API data gaps are written as empty strings, so a naive count shows 0% missing; "
                  f"after token normalisation `{hid.index[0]}` is {tm.loc[hid.index[0], 'After cleaning']:.0f}% missing. "
                  f"In the match table date/kick-off/statistics gaps ({mm.loc['match_date', 'After cleaning']:.0f}% "
                  f"without a date) are structural: the Egyptian grid has no dates or statistics."))


def fig5_numeric(notes: list) -> None:
    before = read_interim("matches_stacked.csv", usecols=["home_goals", "away_goals"])
    after = read_interim("matches_integrated.csv", usecols=["total_goals"])
    tg = pd.DataFrame({"Before cleaning": (pd.to_numeric(before["home_goals"], errors="coerce")
                                           + pd.to_numeric(before["away_goals"], errors="coerce")),
                       "After cleaning": after["total_goals"]})
    raw_t = read_interim("sportsdb_ingested.csv", dtype=str, keep_default_na=False)
    raw_t = raw_t[raw_t["strSport"] == "Soccer"]
    clean_t = read_interim("sportsdb_candidates_clean.csv")
    fy = pd.DataFrame({f"Before cleaning ({len(raw_t)} soccer records)":
                       pd.to_numeric(raw_t["intFormedYear"], errors="coerce").reset_index(drop=True),
                       f"After cleaning ({len(clean_t)} records)": clean_t["founded_year"].reset_index(drop=True)})
    fig, axes = plt.subplots(1, 2, figsize=(12, 5))
    tg.plot.box(ax=axes[0], color={"boxes": C[0], "whiskers": C[0], "medians": C[1], "caps": C[0]})
    axes[0].set_title("Total goals per match, before vs after cleaning")
    axes[0].set_ylabel("Total goals per match (goals)")
    axes[0].set_xlabel("Data version")
    fy.plot.hist(ax=axes[1], bins=30, color=C[:2], alpha=0.7)
    axes[1].set_title("Club founding year, before vs after cleaning")
    axes[1].set_xlabel("Founding year (calendar year)")
    axes[1].set_ylabel("Number of team records")
    axes[1].legend(frameon=False)
    _save(fig, "fig5_numeric_before_after.png")
    zeros = int((fy.iloc[:, 0] == 0).sum())
    dup = len(raw_t) - raw_t["idTeam"].nunique()
    other = len(raw_t) - dup - len(clean_t)
    notes.append(("fig5_numeric_before_after.png", "Main numeric columns before and after cleaning (box plot + histogram)",
                  f"Total goals keep the same distribution ({tg['Before cleaning'].count()} -> "
                  f"{tg['After cleaning'].count()} matches, median {tg['Before cleaning'].median():.0f}): the score "
                  f"text was cleaned while parsing, and no parsed score was implausible. The founding-year histogram "
                  f"shrinks from {len(raw_t)} to {len(clean_t)} records because {dup} records were duplicates "
                  f"returned by two queries" + (f" and {other} were out-of-scope clubs" if other else "")
                  + (f"; {zeros} records used 0 as 'unknown'." if zeros else "; its shape does not change.")))


def fig6_merge(notes: list) -> None:
    c = read_interim("merge_counts.csv")
    b = c[c["merge"] == "B_teams_vs_api"].pivot(index="category", columns="league", values="rows").fillna(0)
    order = ["matched (both sources)", "only in match data", "only in TheSportsDB"]
    b = b.reindex([o for o in order if o in b.index])
    fig, ax = plt.subplots(figsize=(9, 5))
    b.plot.bar(ax=ax, color=C[:b.shape[1]], width=0.75, edgecolor="#fcfcfb")
    ax.set_title("Main merge: teams in match data vs TheSportsDB team records")
    ax.set_xlabel("Merge result")
    ax.set_ylabel("Number of teams")
    ax.legend(title="League", frameon=False)
    plt.setp(ax.get_xticklabels(), rotation=0)
    for cont in ax.containers:
        ax.bar_label(cont, fmt="%d", padding=2, color="#52514e", fontsize=9)
    _save(fig, "fig6_merge_matched.png")
    tot = b.sum(axis=1)
    notes.append(("fig6_merge_matched.png", "Rows matched in the main merge vs found in one source only (bar chart)",
                  f"{int(tot.get('matched (both sources)', 0))} teams matched in both sources, "
                  f"{int(tot.get('only in match data', 0))} appear only in the match data (no TheSportsDB record "
                  f"found) and {int(tot.get('only in TheSportsDB', 0))} only in the API (league-pool teams that did "
                  f"not play in the selected seasons) - a coverage finding, not an error."))


def run() -> None:
    notes: list = []
    for f in (fig1_points_race, fig2_home_away, fig3_total_goals, fig4_missing, fig5_numeric, fig6_merge):
        f(notes)
    lines = ["# Visualization notes", "",
             "All figures are produced by `src/visualization.py` from pipeline outputs; the numbers in each "
             "finding are computed, not typed. Times are UTC.", ""]
    for i, (fname, title, finding) in enumerate(notes, 1):
        lines += [f"## Figure {i}. {title}", "", f"![{title}](figures/{fname})", "", f"**Finding.** {finding}", ""]
    (path("reports") / "visualization_notes.md").write_text("\n".join(lines), encoding="utf-8")
