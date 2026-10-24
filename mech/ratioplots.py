"""Figures of the ratio lever (docs/mechanics.md §4): the analytic screen (mech/ratio.py) and the plant arms
(catching/ratioreport.py, mech/ratiopair.py JSON).

    uv run python -m mech.ratioplots analytic design/out/ratio/analytic.json docs/process/NN-ratio-analytic.png
    uv run python -m mech.ratioplots plant design/out/ratio/catch.json design/out/ratio/pairs.json docs/process/NN-ratio-plant.png
"""

from __future__ import annotations

import json
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

SURFACE, INK, MUTED, GRID = "#fcfcfb", "#0b0b0b", "#52514e", "#e4e3df"
SERIES = ["#2a78d6", "#eb6834", "#1baf7a", "#6250d6"]  # the reference categorical order (dataviz palette.md)


def _ax(ax, title: str, ylabel: str) -> None:
    ax.set_facecolor(SURFACE)
    ax.set_title(title, color=INK, fontsize=10, loc="left")
    ax.set_ylabel(ylabel, color=MUTED, fontsize=9)
    ax.set_xlabel("gear ratio N", color=MUTED, fontsize=9)
    ax.grid(color=GRID, lw=0.6)
    ax.tick_params(colors=MUTED, labelsize=8)
    for s in ax.spines.values():
        s.set_color(GRID)


def _lines(ax, x, ys: dict) -> None:
    for (name, y), c in zip(ys.items(), SERIES):
        ax.plot(x, y, color=c, lw=2, marker="o", ms=5, label=name)
    ax.legend(fontsize=8, frameon=False, labelcolor=MUTED)


def analytic(src: str, out: str) -> None:
    R = json.load(open(src))
    N = [r["N"] for r in R]
    fig, axs = plt.subplots(2, 2, figsize=(11, 7.5), facecolor=SURFACE)
    _ax(axs[0, 0], "Physics: time-optimal rest-to-rest stroke at home (24 V)", "ms")
    _lines(axs[0, 0], N, {"x 50 mm": [1e3 * r["home"]["x"]["t"] for r in R], "z 20 mm": [1e3 * r["home"]["z"]["t"] for r in R],
                          "roll 8°": [1e3 * r["home"]["roll"]["t"] for r in R]})
    axs[0, 0].set_ylim(0, 190)
    _ax(axs[0, 1], "Host budget: plan_move T_min, same strokes", "ms")
    _lines(axs[0, 1], N, {k: [1e3 * r["host"]["plan_Tmin"][a] for r in R] for k, a in (("x 50 mm", "x"), ("z 20 mm", "z"),
                                                                                       ("roll 8°", "roll"))})
    axs[0, 1].set_ylim(0, 190)
    _ax(axs[1, 0], "Peak plate acceleration from rest, home (÷ N = 16)", "× N = 16")
    _lines(axs[1, 0], N, {a: [r["home"][a]["acc0"] / R[-1]["home"][a]["acc0"] for r in R] for a in ("x", "z", "roll")})
    _ax(axs[1, 1], "Costs (÷ N = 16)", "× N = 16")
    _lines(axs[1, 1], N, {"crank stiffness": [r["stiffness"]["crank_Nm_rad"] / R[-1]["stiffness"]["crank_Nm_rad"] for r in R],
                          "gravity share = homing window (∝ 1/N)": [r["homing_window_deg"] / R[-1]["homing_window_deg"]
                                                                    for r in R]})
    fig.tight_layout()
    fig.savefig(out, dpi=130, facecolor=SURFACE)


def plant(catch: str, pairs: str, out: str) -> None:
    C, P = json.load(open(catch)), json.load(open(pairs))
    arms = sorted({r["arm"] for r in C["rows"] if r["arm"].startswith("N") and r["arm"][1:].isdigit()}, key=lambda a: int(a[1:]))
    N = [int(a[1:]) for a in arms]
    rows = ["vh500p180", "vh1000p180", "vh500p90", "drop"]
    fig, axs = plt.subplots(1, 3, figsize=(15, 4.6), facecolor=SURFACE)
    for k, ball in enumerate(("golf", "pingpong")):
        ax = axs[k]
        _ax(ax, f"Catch caught, {ball} (level × 0.0577; 112 a throw row, 108 drops)", "%")
        _lines(ax, N, {row: [next((100 * r["caught"] / r["n"] for r in C["rows"] if r["arm"] == a and r["row"] == row
                                   and r["ball"] == ball), float("nan")) for a in arms] for row in rows})
    ax = axs[2]
    _ax(ax, "Balance settled / Return within 300 mm", "%")
    series = {}
    for mode in ("balance", "return"):
        if mode in P:
            series[mode] = [100 * P[mode][a]["arm"] if a in P[mode] else float("nan") for a in arms]
    _lines(ax, N, series)
    fig.tight_layout()
    fig.savefig(out, dpi=130, facecolor=SURFACE)


if __name__ == "__main__":
    {"analytic": analytic, "plant": plant}[sys.argv[1]](*sys.argv[2:])
