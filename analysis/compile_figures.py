"""Re-render the four figures referenced in tb2_dataset_documentation.tex
as individually named, publication-quality PNGs.

Outputs (in analysis/figures/compiled/):
    figure1_grade_distribution.png
    figure2_grade_x_angle_heatmap.png
    figure3_hold_usage_mirror.png
    figure3_hold_usage_spray.png
    figure4_role_locations_mirror.png
    figure4_role_locations_spray.png
"""

from __future__ import annotations

import os
import re
import sqlite3
from collections import Counter, defaultdict

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "..", "data", "tb2.db")
OUT = os.path.join(HERE, "figures", "compiled")
os.makedirs(OUT, exist_ok=True)

LAYOUT_MIRROR, LAYOUT_SPRAY = 10, 11
LAYOUT_NAMES = {LAYOUT_MIRROR: "Mirror", LAYOUT_SPRAY: "Spray"}
DPI = 220
FRAME_RE = re.compile(r"p(\d+)r(\d+)")

CLIMB_FILTER = (
    "c.layout_id IN (?, ?) AND c.is_listed = 1 AND c.is_draft = 0 "
    "AND c.frames_count = 1"
)
CLIMB_FILTER_PARAMS = (LAYOUT_MIRROR, LAYOUT_SPRAY)


def conn() -> sqlite3.Connection:
    return sqlite3.connect(DB)


def save(fig, name: str) -> str:
    p = os.path.join(OUT, name)
    fig.savefig(p, dpi=DPI, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return p


def parse_frames(s: str) -> list[tuple[int, int]]:
    return [(int(p), int(r)) for p, r in FRAME_RE.findall(s or "")]


# ----- shared loaders ------------------------------------------------------

def load_grade_map(c) -> dict[int, str]:
    return {r[0]: r[1] for r in c.execute(
        "SELECT difficulty, boulder_name FROM difficulty_grades")}


def load_stats(c) -> pd.DataFrame:
    return pd.read_sql_query(f"""
        SELECT cs.climb_uuid AS uuid, cs.angle, cs.display_difficulty,
               c.layout_id
        FROM climb_stats cs
        JOIN climbs c ON c.uuid = cs.climb_uuid
        WHERE {CLIMB_FILTER}
    """, c, params=CLIMB_FILTER_PARAMS)


def load_climbs(c) -> pd.DataFrame:
    return pd.read_sql_query(f"""
        SELECT c.uuid, c.layout_id, c.frames
        FROM climbs c WHERE {CLIMB_FILTER}
    """, c, params=CLIMB_FILTER_PARAMS)


def load_holes(c, layout_id: int) -> pd.DataFrame:
    return pd.read_sql_query("""
        SELECT p.id AS placement_id, p.set_id, h.x, h.y
        FROM placements p
        JOIN holes h ON h.id = p.hole_id
        WHERE p.layout_id = ?
    """, c, params=(layout_id,))


# ----- figure 1: grade distribution (Mirror vs Spray) ----------------------

def figure1_grade_distribution(stats: pd.DataFrame, grades: dict[int, str]) -> str:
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
    fig, ax = plt.subplots(figsize=(13, 5.5))
    x = np.arange(len(pivot))
    w = 0.4
    ax.bar(x - w/2, pivot.get("Mirror", 0), w, label="Mirror", color="#3a7bd5")
    ax.bar(x + w/2, pivot.get("Spray", 0),  w, label="Spray",  color="#d56a3a")
    ax.set_xticks(x)
    ax.set_xticklabels(pivot["grade"], rotation=60, ha="right", fontsize=9)
    ax.set_title("Figure 1 — Grade distribution per (climb, angle)", fontsize=13)
    ax.set_ylabel("Climb–angle rows")
    ax.legend(frameon=False)
    ax.spines["top"].set_visible(False); ax.spines["right"].set_visible(False)
    return save(fig, "figure1_grade_distribution.png")


# ----- figure 2: grade x angle joint heatmap -------------------------------

def figure2_grade_x_angle_heatmap(stats: pd.DataFrame, grades: dict[int, str]) -> str:
    df = stats.dropna(subset=["display_difficulty"]).copy()
    df["grade_id"] = df["display_difficulty"].round().astype(int)
    pivot = (
        df.pivot_table(index="grade_id", columns="angle",
                       values="uuid", aggfunc="count", fill_value=0)
        .sort_index()
    )
    fig, ax = plt.subplots(figsize=(11, 9))
    im = ax.imshow(pivot.values, aspect="auto", origin="lower", cmap="viridis")
    ax.set_xticks(range(len(pivot.columns)))
    ax.set_xticklabels(pivot.columns)
    ax.set_yticks(range(len(pivot.index)))
    ax.set_yticklabels([grades.get(g, str(g)) for g in pivot.index], fontsize=8)
    ax.set_xlabel("Wall angle (°)")
    ax.set_ylabel("Grade")
    ax.set_title("Figure 2 — Climbs per (grade × angle), Mirror + Spray combined", fontsize=13)
    fig.colorbar(im, ax=ax, label="Climb–angle rows")
    return save(fig, "figure2_grade_x_angle_heatmap.png")


# ----- figure 3: hold-usage heatmaps (one file per layout) -----------------

def per_placement_usage(climbs: pd.DataFrame, layout_id: int,
                        holes: pd.DataFrame) -> pd.DataFrame:
    valid = set(holes.placement_id.astype("int64").tolist())
    ctr: Counter[int] = Counter()
    sub = climbs[climbs.layout_id == layout_id]
    for fr in sub.frames:
        for pid, _ in parse_frames(fr):
            if pid in valid:
                ctr[pid] += 1
    df = pd.DataFrame({
        "placement_id": pd.Series(list(ctr.keys()), dtype="int64"),
        "uses":         pd.Series(list(ctr.values()), dtype="int64"),
    })
    return df.merge(holes, on="placement_id", how="left")


def figure3_hold_usage(layout_id: int, name: str, usage: pd.DataFrame) -> str:
    fig, ax = plt.subplots(figsize=(8, 9))
    sizes = np.clip(usage.uses / max(usage.uses.max(), 1) * 260 + 10, 10, 280)
    sc = ax.scatter(
        usage.x, usage.y, c=usage.uses, cmap="hot", s=sizes,
        edgecolor="#222", linewidths=0.4,
    )
    ax.set_aspect("equal")
    ax.set_xlabel("Wall x (board units)")
    ax.set_ylabel("Wall y (board units)")
    ax.set_title(f"Figure 3 — Per-hold usage heat: TB2 {name} layout", fontsize=13)
    cbar = fig.colorbar(sc, ax=ax)
    cbar.set_label("Times used in a climb")
    return save(fig, f"figure3_hold_usage_{name.lower()}.png")


# ----- figure 4: role-by-role heatmap (one file per layout) ----------------

ROLE_NAMES = {5: "start", 6: "middle", 7: "finish", 8: "foot"}


def figure4_role_locations(climbs: pd.DataFrame, holes: pd.DataFrame,
                           layout_id: int, name: str) -> str:
    valid = set(holes.placement_id.astype("int64").tolist())
    by_role: dict[int, Counter] = defaultdict(Counter)
    sub = climbs[climbs.layout_id == layout_id]
    for fr in sub.frames:
        for pid, rid in parse_frames(fr):
            if pid in valid and rid in ROLE_NAMES:
                by_role[rid][pid] += 1

    fig, axes = plt.subplots(1, 4, figsize=(22, 6.5), sharex=True, sharey=True)
    fig.suptitle(f"Figure 4 — Role-by-role hold usage: TB2 {name} layout",
                 fontsize=14, y=1.01)
    for ax, role_id in zip(axes, [5, 6, 7, 8]):
        ctr = by_role[role_id]
        if ctr:
            df = pd.DataFrame({
                "placement_id": pd.Series(list(ctr.keys()), dtype="int64"),
                "uses":         pd.Series(list(ctr.values()), dtype="int64"),
            }).merge(holes, on="placement_id")
            sizes = np.clip(df.uses / max(df.uses.max(), 1) * 250 + 8, 8, 270)
            sc = ax.scatter(df.x, df.y, c=df.uses, cmap="hot", s=sizes,
                            edgecolor="#222", linewidths=0.3)
            ax.set_title(f"{ROLE_NAMES[role_id]} — {int(df.uses.sum()):,} uses")
            fig.colorbar(sc, ax=ax)
        else:
            ax.set_title(ROLE_NAMES[role_id])
        ax.set_aspect("equal")
        ax.set_xlabel("x")
    axes[0].set_ylabel("y")
    return save(fig, f"figure4_role_locations_{name.lower()}.png")


# ----- main ----------------------------------------------------------------

def main():
    c = conn()
    grades = load_grade_map(c)
    stats  = load_stats(c)
    climbs = load_climbs(c)
    holes_m = load_holes(c, LAYOUT_MIRROR)
    holes_s = load_holes(c, LAYOUT_SPRAY)
    use_m = per_placement_usage(climbs, LAYOUT_MIRROR, holes_m)
    use_s = per_placement_usage(climbs, LAYOUT_SPRAY,  holes_s)

    paths = [
        figure1_grade_distribution(stats, grades),
        figure2_grade_x_angle_heatmap(stats, grades),
        figure3_hold_usage(LAYOUT_MIRROR, "Mirror", use_m),
        figure3_hold_usage(LAYOUT_SPRAY,  "Spray",  use_s),
        figure4_role_locations(climbs, holes_m, LAYOUT_MIRROR, "Mirror"),
        figure4_role_locations(climbs, holes_s, LAYOUT_SPRAY,  "Spray"),
    ]
    for p in paths:
        print(f"  wrote {os.path.relpath(p, HERE)}")


if __name__ == "__main__":
    main()
