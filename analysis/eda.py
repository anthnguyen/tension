"""
Tension Board 2 — exploratory data analysis.

Run:  python3 eda.py
Reads: ../data/tb2.db
Writes: figures/*.png + data/*.csv + REPORT_DATA.md (numeric findings)

Scope: TB2 listed, non-draft, single-frame climbs (the same filter the apps use).
Layouts considered: 10 = TB2 Mirror, 11 = TB2 Spray.
"""

from __future__ import annotations

import os
import re
import sqlite3
import textwrap
from collections import Counter, defaultdict

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(HERE, "..", "data", "tb2.db")
FIG_DIR = os.path.join(HERE, "figures")
DATA_DIR = os.path.join(HERE, "data")
os.makedirs(FIG_DIR, exist_ok=True)
os.makedirs(DATA_DIR, exist_ok=True)

# TB2 constants (read from the DB once if you want to be defensive)
TB2_PRODUCT_ID = 5
LAYOUT_MIRROR = 10
LAYOUT_SPRAY = 11
LAYOUT_NAMES = {LAYOUT_MIRROR: "Mirror", LAYOUT_SPRAY: "Spray"}
SIZE_12X12 = 6  # product_size_id for TB2 12-high x 12-wide

CLIMB_FILTER = (
    "c.layout_id IN (?, ?) AND c.is_listed = 1 AND c.is_draft = 0 "
    "AND c.frames_count = 1"
)
CLIMB_FILTER_PARAMS = (LAYOUT_MIRROR, LAYOUT_SPRAY)


def conn() -> sqlite3.Connection:
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    return c


def fmt(n: int | float) -> str:
    return f"{n:,}" if isinstance(n, int) else f"{n:,.2f}"


def save(fig, name: str) -> str:
    path = os.path.join(FIG_DIR, name)
    fig.savefig(path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    return path


# --------------------------- queries ---------------------------------------

def load_climbs(c: sqlite3.Connection) -> pd.DataFrame:
    """One row per climb (no per-angle stats yet)."""
    sql = f"""
        SELECT c.uuid, c.layout_id, c.setter_username, c.name,
               c.angle AS climb_angle, c.frames, c.created_at
        FROM climbs c
        WHERE {CLIMB_FILTER}
    """
    return pd.read_sql_query(sql, c, params=CLIMB_FILTER_PARAMS)


def load_stats(c: sqlite3.Connection) -> pd.DataFrame:
    """One row per (climb, angle) — this is what climbers actually see."""
    sql = f"""
        SELECT cs.climb_uuid AS uuid, cs.angle, cs.display_difficulty,
               cs.benchmark_difficulty, cs.ascensionist_count,
               cs.quality_average, cs.difficulty_average,
               c.layout_id, c.setter_username
        FROM climb_stats cs
        JOIN climbs c ON c.uuid = cs.climb_uuid
        WHERE {CLIMB_FILTER}
    """
    return pd.read_sql_query(sql, c, params=CLIMB_FILTER_PARAMS)


def load_grade_map(c: sqlite3.Connection) -> dict[int, str]:
    return {r["difficulty"]: r["boulder_name"]
            for r in c.execute("SELECT difficulty, boulder_name FROM difficulty_grades")}


def load_holds(c: sqlite3.Connection, layout_id: int) -> pd.DataFrame:
    """For each placement on the given layout, return its hole's wall (x,y).

    No set filter — every placement on a TB2 layout already belongs to the
    correct hold-set group for that layout (Wood / Plastic for TB2).
    """
    sql = """
        SELECT p.id AS placement_id, p.set_id, h.x, h.y, h.name AS hole_name
        FROM placements p
        JOIN holes h ON h.id = p.hole_id
        WHERE p.layout_id = ?
    """
    return pd.read_sql_query(sql, c, params=(layout_id,))


# --------------------------- frame parsing ---------------------------------

FRAME_RE = re.compile(r"p(\d+)r(\d+)")


def parse_frames(s: str) -> list[tuple[int, int]]:
    """`'p1234r12p9876r15'` → `[(1234, 12), (9876, 15)]`."""
    if not s:
        return []
    return [(int(p), int(r)) for p, r in FRAME_RE.findall(s)]


# --------------------------- analyses --------------------------------------

def overview(climbs: pd.DataFrame, stats: pd.DataFrame, grades: dict[int, str]) -> dict:
    out = {}
    out["climbs_total"] = len(climbs)
    out["climbs_mirror"] = int((climbs.layout_id == LAYOUT_MIRROR).sum())
    out["climbs_spray"] = int((climbs.layout_id == LAYOUT_SPRAY).sum())
    out["unique_setters"] = int(climbs.setter_username.nunique())
    out["stats_rows"] = len(stats)
    out["climbs_with_any_stats"] = int(stats.uuid.nunique())
    out["benchmarks"] = int(stats.benchmark_difficulty.notna().sum())
    out["benchmark_climbs"] = int(stats.loc[stats.benchmark_difficulty.notna(), "uuid"].nunique())
    out["total_ascents"] = int(stats.ascensionist_count.sum())
    out["mean_quality"] = float(stats.quality_average.mean())
    return out


def chart_climbs_by_layout(climbs: pd.DataFrame) -> str:
    counts = climbs.layout_id.value_counts().rename(LAYOUT_NAMES)
    fig, ax = plt.subplots(figsize=(6, 4))
    bars = ax.bar(counts.index, counts.values, color=["#3a7bd5", "#d56a3a"])
    ax.set_title("TB2 climbs by layout")
    ax.set_ylabel("Climbs")
    for b, v in zip(bars, counts.values):
        ax.text(b.get_x() + b.get_width() / 2, v, fmt(int(v)), ha="center", va="bottom")
    return save(fig, "climbs_by_layout.png")


def chart_climbs_per_month(climbs: pd.DataFrame) -> str:
    df = climbs.dropna(subset=["created_at"]).copy()
    df["month"] = pd.to_datetime(df["created_at"], errors="coerce").dt.to_period("M").dt.to_timestamp()
    df = df.dropna(subset=["month"])
    by = df.groupby(["month", "layout_id"]).size().unstack(fill_value=0)
    by = by.rename(columns=LAYOUT_NAMES)
    fig, ax = plt.subplots(figsize=(10, 4))
    by.plot(ax=ax, color={"Mirror": "#3a7bd5", "Spray": "#d56a3a"})
    ax.set_title("Climbs created per month")
    ax.set_ylabel("Climbs")
    ax.set_xlabel("Month")
    ax.legend(title="Layout")
    return save(fig, "climbs_per_month.png")


def chart_grade_distribution(stats: pd.DataFrame, grades: dict[int, str]) -> str:
    """Per-(climb, angle) grade distribution.

    Each climb-angle row counts once at its rounded display_difficulty.
    """
    df = stats.dropna(subset=["display_difficulty"]).copy()
    df["grade_id"] = df["display_difficulty"].round().astype(int)
    df["grade"] = df["grade_id"].map(grades)
    df["layout"] = df["layout_id"].map(LAYOUT_NAMES)
    pivot = (
        df.groupby(["grade_id", "grade", "layout"]).size()
        .unstack(fill_value=0)
        .reset_index()
        .sort_values("grade_id")
    )
    fig, ax = plt.subplots(figsize=(12, 5))
    x = np.arange(len(pivot))
    width = 0.4
    ax.bar(x - width / 2, pivot.get("Mirror", 0), width, label="Mirror", color="#3a7bd5")
    ax.bar(x + width / 2, pivot.get("Spray", 0), width, label="Spray", color="#d56a3a")
    ax.set_xticks(x)
    ax.set_xticklabels(pivot["grade"], rotation=60, ha="right", fontsize=8)
    ax.set_title("Grade distribution (per climb–angle)")
    ax.set_ylabel("Climb–angle rows")
    ax.legend()
    return save(fig, "grade_distribution.png")


def chart_angle_distribution(stats: pd.DataFrame) -> str:
    df = stats.copy()
    df["layout"] = df["layout_id"].map(LAYOUT_NAMES)
    pivot = df.groupby(["angle", "layout"]).size().unstack(fill_value=0).sort_index()
    fig, ax = plt.subplots(figsize=(8, 4))
    pivot.plot(kind="bar", ax=ax, color={"Mirror": "#3a7bd5", "Spray": "#d56a3a"})
    ax.set_title("Climb–angle rows by wall angle")
    ax.set_ylabel("Rows")
    ax.set_xlabel("Wall angle (°)")
    return save(fig, "angle_distribution.png")


def chart_grade_angle_heatmap(stats: pd.DataFrame, grades: dict[int, str]) -> str:
    df = stats.dropna(subset=["display_difficulty"]).copy()
    df["grade_id"] = df["display_difficulty"].round().astype(int)
    pivot = (
        df.pivot_table(index="grade_id", columns="angle", values="uuid", aggfunc="count", fill_value=0)
        .sort_index()
    )
    fig, ax = plt.subplots(figsize=(10, 8))
    im = ax.imshow(pivot.values, aspect="auto", origin="lower", cmap="viridis")
    ax.set_xticks(range(len(pivot.columns)))
    ax.set_xticklabels(pivot.columns)
    ax.set_yticks(range(len(pivot.index)))
    ax.set_yticklabels([grades.get(g, str(g)) for g in pivot.index], fontsize=7)
    ax.set_xlabel("Wall angle (°)")
    ax.set_ylabel("Grade")
    ax.set_title("Climbs per (grade × angle) — combined Mirror + Spray")
    fig.colorbar(im, ax=ax, label="Number of climb–angle rows")
    return save(fig, "grade_x_angle_heatmap.png")


def chart_ascensionists(stats: pd.DataFrame) -> str:
    bins = [0, 1, 5, 20, 100, 1000, 1_000_000]
    labels = ["1", "2-5", "6-20", "21-100", "101-1000", "1000+"]
    s = stats[stats.ascensionist_count > 0].ascensionist_count
    counts = pd.cut(s, bins=bins, labels=labels, right=True).value_counts().reindex(labels)
    fig, ax = plt.subplots(figsize=(7, 4))
    bars = ax.bar(counts.index.astype(str), counts.values, color="#5d9bd5")
    for b, v in zip(bars, counts.values):
        ax.text(b.get_x() + b.get_width() / 2, v, fmt(int(v)), ha="center", va="bottom", fontsize=8)
    ax.set_title("Distribution of ascent counts (per climb–angle)")
    ax.set_ylabel("Climb–angle rows")
    ax.set_xlabel("Ascensionists")
    return save(fig, "ascensionists_distribution.png")


def chart_quality(stats: pd.DataFrame) -> str:
    """Quality distribution, restricted to climb-angles with >=5 ascents."""
    df = stats[(stats.ascensionist_count >= 5) & stats.quality_average.notna()]
    fig, ax = plt.subplots(figsize=(7, 4))
    ax.hist(df.quality_average, bins=40, color="#5d9bd5")
    ax.set_title("Quality average (climbs with ≥5 ascents)")
    ax.set_xlabel("Quality")
    ax.set_ylabel("Climb–angle rows")
    return save(fig, "quality_distribution.png")


def chart_top_setters(climbs: pd.DataFrame) -> str:
    top = climbs.setter_username.value_counts().head(20)
    fig, ax = plt.subplots(figsize=(8, 6))
    ax.barh(top.index[::-1], top.values[::-1], color="#5d9bd5")
    ax.set_title("Top 20 setters by climbs published")
    ax.set_xlabel("Climbs")
    return save(fig, "top_setters.png")


def chart_top_climbs(stats: pd.DataFrame, climbs: pd.DataFrame, grades: dict[int, str]) -> tuple[str, pd.DataFrame]:
    """The 30 most-climbed (climb, angle) pairs."""
    df = stats.merge(climbs[["uuid", "name"]], on="uuid", how="left")
    df["grade"] = df["display_difficulty"].round().astype("Int64").map(grades)
    df["layout"] = df["layout_id"].map(LAYOUT_NAMES)
    top = df.sort_values("ascensionist_count", ascending=False).head(30).copy()
    top = top[["name", "layout", "angle", "grade", "ascensionist_count", "quality_average", "setter_username"]]
    csv_path = os.path.join(DATA_DIR, "top_climbs.csv")
    top.to_csv(csv_path, index=False)

    fig, ax = plt.subplots(figsize=(10, 8))
    labels = [f"{r['name'][:35]} ({r['layout']}, {int(r['angle'])}°, {r['grade']})" for _, r in top.iterrows()]
    ax.barh(labels[::-1], top.ascensionist_count.values[::-1], color="#5d9bd5")
    ax.set_title("Top 30 most-climbed TB2 boulders (per angle)")
    ax.set_xlabel("Ascensionists")
    return save(fig, "top_climbs.png"), top


def hold_usage(climbs: pd.DataFrame, layout_id: int, holds: pd.DataFrame) -> pd.DataFrame:
    """How many climbs use each placement on the given layout."""
    holds = holds.copy()
    holds["placement_id"] = holds["placement_id"].astype("int64")
    valid_ids = set(holds["placement_id"].tolist())
    counter: Counter[int] = Counter()
    sub = climbs[climbs.layout_id == layout_id]
    for fr in sub.frames:
        for placement_id, _role in parse_frames(fr):
            if placement_id in valid_ids:
                counter[placement_id] += 1
    df = pd.DataFrame(
        {
            "placement_id": pd.Series(list(counter.keys()), dtype="int64"),
            "uses": pd.Series(list(counter.values()), dtype="int64"),
        }
    )
    return df.merge(holds, on="placement_id", how="left")


def chart_hold_heatmap(layout_id: int, usage: pd.DataFrame, name: str) -> str:
    """Scatter every placement at its (x, y), size + color = uses."""
    fig, ax = plt.subplots(figsize=(7, 8))
    sc = ax.scatter(
        usage.x, usage.y,
        c=usage.uses, cmap="hot", s=np.clip(usage.uses / usage.uses.max() * 220 + 8, 8, 230),
        edgecolor="#222", linewidths=0.3,
    )
    ax.set_aspect("equal")
    ax.set_title(f"Hold-usage heat — TB2 {name} layout")
    ax.set_xlabel("Wall x (board units)")
    ax.set_ylabel("Wall y (board units)")
    fig.colorbar(sc, ax=ax, label="Times used in a climb")
    return save(fig, f"hold_usage_{name.lower()}.png")


def chart_role_locations(climbs: pd.DataFrame, holds: pd.DataFrame, layout_id: int, name: str) -> str:
    """Where do start (role 5/1), finish (7/3) and foot (8/4) holds fall?

    Roles depend on product_id; for TB2 (product 5): start=5, middle=6, finish=7, foot=8.
    """
    role_names = {5: "start", 6: "middle", 7: "finish", 8: "foot"}
    placements = holds.set_index("placement_id")
    role_counter: dict[int, Counter] = defaultdict(Counter)
    sub = climbs[climbs.layout_id == layout_id]
    for fr in sub.frames:
        for placement_id, role_id in parse_frames(fr):
            if placement_id in placements.index and role_id in role_names:
                role_counter[role_id][placement_id] += 1

    fig, axes = plt.subplots(1, 4, figsize=(20, 6), sharex=True, sharey=True)
    for ax, role_id in zip(axes, [5, 6, 7, 8]):
        c = role_counter[role_id]
        if not c:
            ax.set_title(role_names[role_id])
            continue
        df = pd.DataFrame({"placement_id": list(c.keys()), "uses": list(c.values())}).merge(holds, on="placement_id")
        sc = ax.scatter(
            df.x, df.y,
            c=df.uses, cmap="hot",
            s=np.clip(df.uses / max(df.uses.max(), 1) * 200 + 6, 6, 220),
            edgecolor="#222", linewidths=0.3,
        )
        ax.set_aspect("equal")
        ax.set_title(f"{role_names[role_id]} ({fmt(int(df.uses.sum()))} uses)")
        fig.colorbar(sc, ax=ax)
    fig.suptitle(f"Role-by-role hold usage — TB2 {name}", y=1.02)
    return save(fig, f"role_locations_{name.lower()}.png")


# --------------------------- main ------------------------------------------

def main():
    c = conn()
    grades = load_grade_map(c)
    climbs = load_climbs(c)
    stats = load_stats(c)
    o = overview(climbs, stats, grades)

    paths: list[str] = []
    paths.append(chart_climbs_by_layout(climbs))
    paths.append(chart_climbs_per_month(climbs))
    paths.append(chart_grade_distribution(stats, grades))
    paths.append(chart_angle_distribution(stats))
    paths.append(chart_grade_angle_heatmap(stats, grades))
    paths.append(chart_ascensionists(stats))
    paths.append(chart_quality(stats))
    paths.append(chart_top_setters(climbs))
    top_path, top_df = chart_top_climbs(stats, climbs, grades)
    paths.append(top_path)

    holds_mirror = load_holds(c, LAYOUT_MIRROR)
    holds_spray = load_holds(c, LAYOUT_SPRAY)
    use_mirror = hold_usage(climbs, LAYOUT_MIRROR, holds_mirror)
    use_spray = hold_usage(climbs, LAYOUT_SPRAY, holds_spray)
    use_mirror.to_csv(os.path.join(DATA_DIR, "hold_usage_mirror.csv"), index=False)
    use_spray.to_csv(os.path.join(DATA_DIR, "hold_usage_spray.csv"), index=False)
    paths.append(chart_hold_heatmap(LAYOUT_MIRROR, use_mirror, "Mirror"))
    paths.append(chart_hold_heatmap(LAYOUT_SPRAY, use_spray, "Spray"))
    paths.append(chart_role_locations(climbs, holds_mirror, LAYOUT_MIRROR, "Mirror"))
    paths.append(chart_role_locations(climbs, holds_spray, LAYOUT_SPRAY, "Spray"))

    # Summary text
    summary = textwrap.dedent(
        f"""
        # TB2 EDA — numeric findings

        - **Total TB2 climbs (listed, non-draft, single-frame):** {fmt(o['climbs_total'])}
            - Mirror: {fmt(o['climbs_mirror'])}
            - Spray: {fmt(o['climbs_spray'])}
        - **Unique setters:** {fmt(o['unique_setters'])}
        - **Climb–angle stat rows:** {fmt(o['stats_rows'])} ({fmt(o['climbs_with_any_stats'])} unique climbs have ≥1 ascent)
        - **Total ascents recorded:** {fmt(o['total_ascents'])}
        - **Benchmark stat rows:** {fmt(o['benchmarks'])} (across {fmt(o['benchmark_climbs'])} unique climbs)
        - **Mean quality (across stat rows):** {o['mean_quality']:.2f}

        ## Top 10 most-climbed TB2 boulders
        """
    ).strip() + "\n"
    summary += top_df.head(10).to_markdown(index=False)
    summary += "\n\n## Files written\n"
    for p in paths:
        summary += f"- `figures/{os.path.basename(p)}`\n"

    with open(os.path.join(HERE, "REPORT_DATA.md"), "w") as f:
        f.write(summary)
    print(summary)


if __name__ == "__main__":
    main()
