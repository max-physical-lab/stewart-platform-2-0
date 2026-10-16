"""Design-study figures (academic style, bench/plot_style.py).

    uv run python -m design.plot_study OUT_DIR study.json... [--e E] [--pick R,BETA,E]

Studies are merged per design (r, beta, e): later files add or override
fields, so coverage, full-model and home-only runs of the same design combine.
Figures, versus the pair half-angle beta, one line per joint radius r, at
crank extension E (default 0):
  study_coverage.png    workspace coverage s_min (1 = the whole task workspace)
  study_stiffness.png   worst-case translational stiffness (full model)
  study_accel.png       worst-case translational / rotational acceleration
and over every extension in the data:
  study_threshold.png   smallest beta with a collision-free home, vs r
  study_tradeoff.png    coverage vs stiffness of every valid design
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

CMAP = matplotlib.colormaps["viridis"]
MARKS = "osD^v<>phX*"


def key(x: dict) -> tuple:
    d = x["design"]
    return round(d["r"], 3), round(d["beta"], 3), round(d.get("e", 0.0), 3)


def merged(files: list[Path]) -> dict[tuple, dict]:
    out: dict[tuple, dict] = {}
    for f in files:
        for x in json.loads(f.read_text()):
            if x.get("error") or x["design"].get("baseline"):
                continue
            k = key(x)
            prev = out.get(k, {})
            if x.get("rays") == [] and prev.get("rays"):  # a home-only run never hides a full one
                x = {k2: v for k2, v in x.items() if k2 not in ("rays", "sMin", "sMean", "valid", "faults")}
            out[k] = {**prev, **x}
    return out


def colour(i: int, n: int):
    return CMAP(i / max(1, n - 1))


def save(fig, ax, out: Path, name: str, xlabel: str, ylabel: str, log=False, **leg) -> None:
    if log:
        ax.set_yscale("log")
    style_axes(ax, axis_style=SUMMARY_AXES_STYLE, grid=True)
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    ax.legend(loc=leg.pop("loc", "best"), frameon=False, **leg)
    fig.savefig(out / name, dpi=300)
    print(out / name)


def versus_beta(rows: dict, e: float, out: Path, pick) -> None:
    at_e = [x for k, x in rows.items() if k[2] == e]
    radii = sorted({key(x)[0] for x in at_e})
    series = [("sMin", None, "study_coverage.png", r"Workspace coverage $s_{\min}$", False),
              ("full", "stiffT", "study_stiffness.png", r"Worst-case stiffness $K_t$ (N/mm)", True),
              ("full", "accT", "study_accel.png", r"Worst-case acceleration $a_t$ (m/s$^2$)", False)]
    for field, sub, name, label, log in series:
        fig, ax, _ = create_figure(dpi=300)
        for i, r in enumerate(radii):
            pts = sorted((key(x)[1], x[field][sub] if sub else x[field]) for x in at_e
                         if key(x)[0] == r and field in x and x[field] is not None)
            if pts:
                ax.plot(*zip(*pts), marker="o", ms=2.5, lw=1.5, color=colour(i, len(radii)),
                        label=rf"$r = {r:.0f}$ mm")
        if field == "sMin":
            ax.axhline(1.0, ls="--", lw=1.5, color="black")
        if pick and pick[2] == e and pick in rows and field in rows[pick]:
            y = rows[pick][field][sub] if sub else rows[pick][field]
            ax.plot([pick[1]], [y], marker="o", ms=11, mfc="none", mec="tab:red", mew=1.8, ls="none",
                    label="chosen")
        save(fig, ax, out, name, r"Pair half-angle $\beta$ (deg)", label, log, fontsize=8, ncol=2)


def threshold(rows: dict, out: Path) -> None:
    """Smallest beta whose home pose is collision-free (and all larger ones too)."""
    es = sorted({k[2] for k in rows})
    fig, ax, _ = create_figure(dpi=300)
    for i, e in enumerate(es):
        pts = []
        for r in sorted({k[0] for k in rows if k[2] == e}):
            seq = sorted((k[1], rows[k].get("home", {}).get("violation") is None)
                         for k in rows if k[0] == r and k[2] == e and "home" in rows[k])
            bad = [b for b, ok in seq if not ok]
            free = [b for b, ok in seq if ok and (not bad or b > max(bad))]
            if free:
                pts.append((r, min(free)))
        if pts:
            ax.plot(*zip(*pts), marker=MARKS[i % len(MARKS)], ms=4, lw=1.5, color=colour(i, len(es)),
                    label=rf"$e = {e:.0f}$ mm")
    save(fig, ax, out, "study_threshold.png", r"Plate joint radius $r$ (mm)",
         r"Smallest collision-free $\beta$ (deg)")


def tradeoff(rows: dict, out: Path, pick) -> None:
    """Coverage vs stiffness, every design with both and no plate-caused stop."""
    es = sorted({k[2] for k in rows})
    fig, ax, _ = create_figure(dpi=300)
    for i, e in enumerate(es):
        pts = [(x["sMin"], x["full"]["stiffT"]) for k, x in rows.items()
               if k[2] == e and x.get("valid") and x.get("rays") and x.get("full")]
        if pts:
            ax.plot(*zip(*pts), marker=MARKS[i % len(MARKS)], ms=3.5, ls="none", color=colour(i, len(es)),
                    label=rf"$e = {e:.0f}$ mm")
    ax.axvline(1.0, ls="--", lw=1.5, color="black")
    if pick in rows and rows[pick].get("full") and "sMin" in rows[pick]:
        ax.plot([rows[pick]["sMin"]], [rows[pick]["full"]["stiffT"]], marker="o", ms=12, mfc="none",
                mec="tab:red", mew=1.8, ls="none", label="chosen")
    save(fig, ax, out, "study_tradeoff.png", r"Workspace coverage $s_{\min}$",
         r"Worst-case stiffness $K_t$ (N/mm)", log=True, fontsize=8)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("studies", nargs="+", type=Path)
    ap.add_argument("--e", type=float, default=0.0)
    ap.add_argument("--pick", type=lambda s: tuple(round(float(v), 3) for v in s.split(",")))
    a = ap.parse_args()
    if a.pick is not None and len(a.pick) != 3:
        ap.error("--pick R,BETA,E")
    rows = merged(a.studies)
    if a.pick is not None and a.pick not in rows:
        ap.error(f"--pick {a.pick}: no such design in the data")
    apply_common_style()
    a.out.mkdir(parents=True, exist_ok=True)
    versus_beta(rows, round(a.e, 3), a.out, a.pick)
    threshold(rows, a.out)
    tradeoff(rows, a.out, a.pick)


if __name__ == "__main__":
    main()
