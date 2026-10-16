"""Design-study figures (academic style, bench/plot_style.py).

    uv run python -m design.plot_study OUT_DIR study.json... [--pick R,BETA[,E]] [--e E]

Two figures versus the pair half-angle beta, one line per joint radius r, for
crank extension E (default 0): workspace coverage sMin (1 = the whole task
workspace collision-free) and the worst-case stability sigma_min over that
workspace. With several extensions in the data, a third figure: the
sMin–sigma_min trade-off of every design, coloured by e.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

from bench.plot_style import (  # noqa: E402
    SUMMARY_AXES_STYLE,
    apply_common_style,
    create_figure,
    style_axes,
)

FIGURES = {
    "sMin": (r"Workspace coverage $s_{\min}$", "study_coverage.png", False),
    "sigmaMinWorst": (r"Worst-case $\sigma_{\min}$ (rad/mm)", "study_stability.png", True),
}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("studies", nargs="+", type=Path)
    ap.add_argument("--pick", type=lambda s: tuple(map(float, s.split(","))))
    ap.add_argument("--e", type=float, default=0.0)
    a = ap.parse_args()
    every = [x for f in a.studies for x in json.loads(f.read_text())
             if "error" not in x and not x["design"].get("baseline")]
    ext = lambda x: x["design"].get("e", 0.0)  # noqa: E731
    rows = [x for x in every if ext(x) == a.e]
    pick = a.pick[:2] if a.pick and (len(a.pick) < 3 or a.pick[2] == a.e) else None
    radii = sorted({x["design"]["r"] for x in rows})
    cmap = matplotlib.colormaps["viridis"]
    apply_common_style()
    a.out.mkdir(parents=True, exist_ok=True)
    for key, (label, name, log) in FIGURES.items():
        fig, ax, _ = create_figure(dpi=300)
        for i, r in enumerate(radii):
            pts = sorted((x["design"]["beta"], x[key]) for x in rows if x["design"]["r"] == r)
            ax.plot(*zip(*pts), marker="o", ms=3, lw=1.5, color=cmap(i / max(1, len(radii) - 1)),
                    label=rf"$r = {r:.0f}$ mm")
        if key == "sMin":
            ax.axhline(1.0, ls="--", lw=1.5, color="black")
        if pick:
            hit = [x[key] for x in rows if (x["design"]["r"], x["design"]["beta"]) == pick]
            ax.plot([pick[1]], hit, marker="o", ms=11, mfc="none", mec="tab:red", mew=1.8, ls="none",
                    label="chosen")
        if log:
            ax.set_yscale("log")
        style_axes(ax, axis_style=SUMMARY_AXES_STYLE, grid=True)
        ax.set_xlabel(r"Pair half-angle $\beta$ (deg)")
        ax.set_ylabel(label)
        ax.legend(loc="best", frameon=False)
        fig.savefig(a.out / name, dpi=300)
        print(a.out / name)
    es = sorted({ext(x) for x in every})
    if len(es) > 1:
        tradeoff(a, every, es, ext, cmap)


def tradeoff(a, rows, es, ext, cmap) -> None:
    """sMin (reach in the worst direction) vs worst sigma_min, every design."""
    fig, ax, _ = create_figure(dpi=300)
    marks = {r: m for r, m in zip(sorted({x["design"]["r"] for x in rows}), "osD^v")}
    for i, e in enumerate(es):
        for r, m in marks.items():
            pts = [(x["sMin"], x["sigmaMinWorst"]) for x in rows if ext(x) == e and x["design"]["r"] == r]
            if pts:
                ax.plot(*zip(*pts), marker=m, ms=4, ls="none", color=cmap(i / max(1, len(es) - 1)),
                        label=rf"$e = {e:.0f}$, $r = {r:.0f}$")
    ax.axvline(1.0, ls="--", lw=1.5, color="black")
    if a.pick and len(a.pick) == 3:
        hit = [(x["sMin"], x["sigmaMinWorst"]) for x in rows
               if (x["design"]["r"], x["design"]["beta"], ext(x)) == a.pick]
        ax.plot(*zip(*hit), marker="o", ms=12, mfc="none", mec="tab:red", mew=1.8, ls="none", label="chosen")
    ax.set_yscale("log")
    style_axes(ax, axis_style=SUMMARY_AXES_STYLE, grid=True)
    ax.set_xlabel(r"Workspace coverage $s_{\min}$")
    ax.set_ylabel(r"Worst-case $\sigma_{\min}$ (rad/mm)")
    ax.legend(loc="best", frameon=False, fontsize=8, ncol=2)
    fig.savefig(a.out / "study_tradeoff.png", dpi=300)
    print(a.out / "study_tradeoff.png")


if __name__ == "__main__":
    main()
