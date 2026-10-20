"""Figures of the catching study (academic format, bench/plots.py helpers).

oracle:     hop vs drop height (with drag), plate still vs the oracle catch
force:      first-touch peak force vs drop height: Hertz estimate, the plant's, the acrylic's limit
trace:      plate and ball heights through a 1 m golf catch (touches, then the dock)
capability: the throw map (distance × elevation) per ball and camera, colored by limit

    uv run python -m catching.plots [design/out/catching] [-o docs/process] [--prefix 182]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.colors import ListedColormap
from matplotlib.patches import Rectangle

from balance.ball import BALLS
from bench.plot_style import apply_common_style
from bench.plots import TAB, fig_ax, finish

from .traj import G_MM

KINDS = ["ok", "camera", "vertical", "tangential"]
COLORS = ["#2a9d8f", "#9aa0a6", "#e76f51", "#7b2cbf"]


def oracle(rows: list, out: Path, name: str) -> None:
    fig, ax = fig_ax()
    for c, ball in zip(TAB, BALLS):
        for mode, mk, ls in (("still", "s", "--"), ("catch", "o", "-")):
            rs = sorted((r for r in rows if r["ball"] == ball and r["mode"] == mode and "error" not in r),
                        key=lambda r: r["h_m"])
            ax.plot([r["h_m"] for r in rs], [max(r["hop_mm"], 1e-2) for r in rs], ls, marker=mk, ms=3,
                    color=c, lw=1.0, label=f"{ball}, {'plate still' if mode == 'still' else 'oracle catch'}")
            if mode == "catch":
                for r in rs:
                    ax.annotate(str(r["touches"]), (r["h_m"], max(r["hop_mm"], 1e-2)), fontsize=5,
                                xytext=(2, 3), textcoords="offset points", color=c)
    ax.set_xscale("log")
    ax.set_yscale("log")
    finish(fig, ax, out, name, "Hop after the landing (labels: touches)",
           "Drop height above the plate (m)", "Largest gap after the landing (mm)", fontsize=6)


def force(rows: list, drop: dict, out: Path, name: str) -> None:
    fig, ax = fig_ax()
    for c, ball in zip(TAB, BALLS):
        d = [r for r in drop[ball]["rows"] if r["touch1_peak_N"] > 0]  # 0: the plate outruns the ball
        ax.plot([r["h_m"] for r in d], [r["touch1_peak_N"] for r in d], "-", color=c, lw=1.0,
                label=f"{ball}, Hertz estimate (touch at the plate's top speed)")
        rs = [r for r in rows if r["ball"] == ball and r["mode"] == "catch" and "error" not in r]
        ax.plot([r["h_m"] for r in rs], [r["first_peak_N"] for r in rs], "o", ms=3, color=c,
                label=f"{ball}, plant (contact stiffness placeholder)")
    ax.axhline(drop["golf"]["P_allow_N"], color="k", lw=0.8, ls="--", label="6 mm PMMA at 70 MPa")
    ax.set_xscale("log")
    ax.set_yscale("log")
    finish(fig, ax, out, name, "First-touch peak force", "Drop height above the plate (m)",
           "Peak contact force (N)", fontsize=6)


def trace(tr: dict, out: Path, name: str, title: str) -> None:
    fig, ax = fig_ax()
    t = np.array(tr["t"])
    t = (t - t[0]) * 1e3
    ax.plot(t, tr["ball"], "-", color=TAB[1], lw=1.0, label="ball bottom")
    ax.plot(t, tr["z"], "-", color=TAB[0], lw=1.2, label="plate top (pose z)")
    t0 = tr["t"][0]
    for ev in tr["events"]:
        ax.axvline((ev["t"] - t0) * 1e3, color="k" if ev["kind"] == "dock" else "0.6", lw=0.6, ls=":")
    ax.set_ylim(-25, max(200.0, min(max(tr["ball"]), 600.0)))
    finish(fig, ax, out, name, title, r"Time $t$ (ms)", "Height, pose-z frame (mm)", fontsize=7)


def capability(cap: dict, out: Path, name: str) -> None:
    rows = cap["throws"]
    cams = list(dict.fromkeys(r["camera"] for r in rows))
    fig, axes = plt.subplots(len(BALLS), len(cams), figsize=(3.0 * len(cams), 2.6 * len(BALLS)), dpi=300,
                             sharex=True, sharey=True, squeeze=False)
    Ds = sorted({r["D"] for r in rows})
    As = sorted({r["alpha"] for r in rows})
    for i, ball in enumerate(BALLS):
        for j, cam in enumerate(cams):
            ax = axes[i, j]
            grid = np.full((len(As), len(Ds)), np.nan)
            for r in rows:
                if r["ball"] == ball and r["camera"] == cam:
                    grid[As.index(r["alpha"]), Ds.index(r["D"])] = KINDS.index(r["limits"][0] if r["limits"] else "ok")
            ax.imshow(grid, origin="lower", cmap=ListedColormap(COLORS), vmin=-0.5, vmax=3.5, aspect="auto")
            for r in rows:
                if r["ball"] == ball and r["camera"] == cam and len(r["limits"]) > 1:
                    ax.text(Ds.index(r["D"]), As.index(r["alpha"]), "+".join(k[0] for k in r["limits"][1:]),
                            ha="center", va="center", fontsize=4.5, color="w")
            ax.set_xticks(range(len(Ds)), [f"{d:g}" for d in Ds], fontsize=6)
            ax.set_yticks(range(len(As)), [f"{a:g}" for a in As], fontsize=6)
            ax.set_title(f"{ball}, {cam}", fontsize=7)
            if i == len(BALLS) - 1:
                ax.set_xlabel("Throw distance $D$ (m; 0 = drop)", fontsize=6)
            if j == 0:
                ax.set_ylabel(r"Elevation $\alpha$ (deg)", fontsize=6)
    handles = [Rectangle((0, 0), 1, 1, color=c) for c in COLORS]
    fig.legend(handles, ["catchable", "camera", "vertical speed", "tangential speed"], loc="lower center",
               ncol=4, fontsize=6, frameon=False)
    fig.suptitle(f"Capability map (H = {cap['meta']['H_m']} m, tilt cone {cap['meta']['tilt_max_deg']:.1f}$^\\circ$; "
                 "first limit colored, others lettered)", fontsize=7)
    fig.tight_layout(rect=(0, 0.05, 1, 0.97))
    fig.savefig(out / f"{name}.png", dpi=300)
    plt.close(fig)


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("src", nargs="?", default="design/out/catching")
    ap.add_argument("-o", "--out", default=None, help="figure directory (default: src)")
    ap.add_argument("--prefix", type=int, default=None, help="number the figures from N (docs/process)")
    a = ap.parse_args()
    src = Path(a.src)
    out = Path(a.out or src)
    out.mkdir(parents=True, exist_ok=True)
    apply_common_style()
    n = iter(range(a.prefix, a.prefix + 10)) if a.prefix is not None else None

    def nm(s):
        return f"{next(n)}-catching-{s}" if n else s

    rows = json.loads((src / "oracle.json").read_text())
    oracle(rows, out, nm("oracle"))
    force(rows, json.loads((src / "drop.json").read_text()), out, nm("force"))
    traces = json.loads((src / "oracle_traces.json").read_text())
    trace(traces["golf-1"], out, nm("trace-golf-1m"), "Oracle catch, golf, 1 m drop")
    capability(json.loads((src / "capability.json").read_text()), out, nm("capability"))
    print(f"figures in {out}; g = {G_MM / 1e3} m/s²")


if __name__ == "__main__":
    main()
