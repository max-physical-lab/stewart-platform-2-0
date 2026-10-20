"""Tables and figures of the tap study (host/tapsweep.py, host/tapmodes.py) and the conditioning map
(mech/singmap.py).

    uv run python -m host.tapreport --taps DIR [--map volume.jsonl] [-o DIR]

Per ladder: the linear gain (peak per unit J at the smallest J), the J where a
drive first saturates, the margin (the largest J that survived), the first
failure and why. Figures: peak vs J at home (log-log, the J¹ and J² slopes),
settle and saturated time vs J, the margins per pose × direction, a trace
family (the deviation per unit J), the modes (ERA against the servo-spring
model), and the map's distributions over the certified space.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

SERIES = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"]
INK, MUTED, GRID = "#0b0b0b", "#52514e", "#e4e3df"
TRANS = ("+x", "-x", "+y", "-y", "+z", "-z")


def _style(ax) -> None:
    ax.grid(True, color=GRID, lw=0.6)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    ax.tick_params(colors=MUTED, labelsize=8)


def summary(L: dict) -> dict:
    runs = [r for r in L["runs"] if "refused" not in r]
    first = runs[0]
    rot = L["on"] == "torque" or L["dir"].startswith("-z @")
    peak = "peakDeg" if L["on"] == "torque" else "peakMm"
    sat = next((r["J"] for r in runs if r["saturated"]), None)
    return {"pose": L["pose"], "dir": L["dir"], "gain": first[peak] / first["J"], "peakKey": peak, "rot": rot,
            "sat": sat, "margin": L["margin"], "fails": L["fails"], "why": L["why"],
            "settle0": first["settle"], "crank0": first["peakCrank"] / first["J"]}


def table(ladders: list) -> str:
    out = ["| pose | dir | gain (peak/J) | first saturation J | margin J | fails J | why |", "|---|---|---|---|---|---|---|"]
    for L in ladders:
        s = summary(L)
        unit = "°/(N·m·s)" if s["peakKey"] == "peakDeg" else "mm/(N·s)"
        out.append(f"| {s['pose']} | {s['dir']} | {s['gain']:.3g} {unit} | {s['sat']} | {s['margin']} | {s['fails']} | {s['why']} |")
    return "\n".join(out)


def fig_peaks(ladders: list, pose: str, out: Path) -> None:
    fig, axs = plt.subplots(1, 3, figsize=(13, 4), constrained_layout=True)
    for k, (ax, sel, key, unit) in enumerate(zip(axs, (TRANS, ("-z @x110", "-z @y110"), ("roll", "pitch", "yaw")),
                                                  ("peakMm", "peakDeg", "peakDeg"), ("mm", "deg", "deg"))):
        first = []
        for i, L in enumerate([x for x in ladders if x["pose"] == pose and x["dir"] in sel]):
            R = [r for r in L["runs"] if "refused" not in r]
            J = np.array([r["J"] for r in R])
            y = np.array([r[key] for r in R])
            ok = np.array([r["survived"] is True for r in R])
            sat = np.array([bool(r["saturated"]) for r in R])
            c = SERIES[i % len(SERIES)]
            first.append((J[0], y[0], J[-1]))
            ax.plot(J, y, color=c, lw=1.6, label=L["dir"])
            ax.scatter(J[ok & ~sat], y[ok & ~sat], s=14, color=c, zorder=3)
            ax.scatter(J[ok & sat], y[ok & sat], s=16, facecolors="white", edgecolors=c, zorder=3)
            ax.scatter(J[~ok], y[~ok], s=26, marker="x", color=c, zorder=3)
        ax.set_xscale("log")
        ax.set_yscale("log")
        if first:  # the slopes through the lowest series' first rung
            j0, y0, j1 = min(first, key=lambda f: f[1])
            xs = np.geomspace(j0, max(f[2] for f in first), 10)
            for p, ls in ((1, ":"), (2, "--")):
                ax.plot(xs, 0.5 * y0 * (xs / j0) ** p, color=MUTED, ls=ls, lw=0.8)
        ax.set_xlabel("impulse J (N·s)" if k < 2 else "angular impulse (N·m·s)", fontsize=9)
        ax.set_ylabel(f"peak excursion ({unit})", fontsize=9)
        ax.set_title(("force at the top center", "edge tap (110 mm, down)", "pure torque")[k], fontsize=10, color=INK)
        ax.legend(fontsize=8, frameon=False)
        _style(ax)
    fig.suptitle(f"Tap ladders at {pose}: dot = linear, ring = a drive saturated, × = failed; dotted J¹, dashed J²",
                 fontsize=10, color=INK)
    fig.savefig(out, dpi=150)
    plt.close(fig)


def fig_recovery(ladders: list, pose: str, out: Path) -> None:
    fig, axs = plt.subplots(1, 2, figsize=(11, 4), constrained_layout=True)
    for i, L in enumerate([x for x in ladders if x["pose"] == pose]):
        R = [r for r in L["runs"] if "refused" not in r and r["settle"] is not None]
        J = [r["J"] / (0.1 if L["on"] == "torque" else 1) for r in R]
        c = SERIES[i % len(SERIES)]
        axs[0].plot(J, [1e3 * r["settle"] for r in R], color=c, lw=1.4, marker="o", ms=3, label=L["dir"])
        axs[1].plot(J, [max(r["satMs"], 0.5) for r in R], color=c, lw=1.4, marker="o", ms=3)
    for ax, lab in zip(axs, ("settle time (ms, band 0.1 mm / 0.05°)", "time a drive was saturated (ms)")):
        ax.set_xscale("log")
        ax.set_yscale("log")
        ax.set_xlabel("J (N·s; torque taps: N·m·s / 0.1 m)", fontsize=9)
        ax.set_ylabel(lab, fontsize=9)
        _style(ax)
    axs[0].legend(fontsize=7, frameon=False, ncol=2)
    fig.suptitle(f"Recovery at {pose} (survived trials)", fontsize=10, color=INK)
    fig.savefig(out, dpi=150)
    plt.close(fig)


def fig_margins(ladders: list, out: Path) -> None:
    poses = list(dict.fromkeys(L["pose"] for L in ladders))
    dirs = list(dict.fromkeys(L["dir"] for L in ladders))
    M = np.full((len(poses), len(dirs)), np.nan)
    for L in ladders:
        if L["margin"] is not None and L["dir"] in dirs:
            M[poses.index(L["pose"]), dirs.index(L["dir"])] = L["margin"] / (0.1 if L["on"] == "torque" else 1)
    fig, ax = plt.subplots(figsize=(1.0 + 0.75 * len(dirs), 0.9 + 0.38 * len(poses)), constrained_layout=True)
    im = ax.imshow(np.log10(M), cmap="Blues", aspect="auto")
    for i in range(len(poses)):
        for j in range(len(dirs)):
            if np.isfinite(M[i, j]):
                ax.text(j, i, f"{M[i, j]:.2g}", ha="center", va="center", fontsize=7,
                        color="white" if np.log10(M[i, j]) > np.nanmean(np.log10(M)) else INK)
    ax.set_xticks(range(len(dirs)), dirs, fontsize=8, rotation=30)
    ax.set_yticks(range(len(poses)), poses, fontsize=8)
    fig.colorbar(im, ax=ax, label="log10 margin")
    ax.set_title("Largest surviving tap (N·s; torques as N·m·s / 0.1 m)", fontsize=10, color=INK)
    fig.savefig(out, dpi=150)
    plt.close(fig)


def fig_traces(npz: dict, pose: str, d: str, col: int, unit: str, out: Path) -> None:
    keys = sorted((k for k in npz if k.startswith(f"{pose}|{d}|")), key=lambda k: float(k.split("|")[2]))
    keys = keys[::max(1, len(keys) // 7)]
    fig, ax = plt.subplots(figsize=(7, 4), constrained_layout=True)
    cm = plt.get_cmap("Blues")
    for i, k in enumerate(keys):
        tr, J = np.asarray(npz[k], float), float(k.split("|")[2])
        ax.plot(1e3 * tr[:, 0], tr[:, col] / J, color=cm(0.35 + 0.65 * i / max(1, len(keys) - 1)), lw=1.3, label=f"J {J:.3g}")
    ax.set_xlim(0, 300)
    ax.set_xlabel("t after the tap (ms)", fontsize=9)
    ax.set_ylabel(f"deviation / J ({unit})", fontsize=9)
    ax.set_title(f"{pose}, {d}: the response per unit impulse (linear = curves coincide)", fontsize=10, color=INK)
    ax.legend(fontsize=7, frameon=False)
    _style(ax)
    fig.savefig(out, dpi=150)
    plt.close(fig)


def fig_map(rows: list, out: Path, home: dict | None) -> None:
    fig, axs = plt.subplots(1, 4, figsize=(15, 3.6), constrained_layout=True)
    spec = (("sA", "σ_min of the rod lines Ã", True), ("tauTop", "crank torque per N at the top (N·m/N)", True),
            ("gShare", "gravity torque / drive ceiling", True), ("fLow", "lowest mode, servo-spring model (Hz)", False))
    for ax, (k, lab, logx) in zip(axs, spec):
        v = np.sort([r[k] for r in rows if k in r])
        ax.plot(v, np.arange(1, len(v) + 1) / len(v), color=SERIES[0], lw=1.8)
        if home and k in home:
            ax.axvline(home[k], color=SERIES[1], lw=1.2, ls="--", label="home")
        if logx:
            ax.set_xscale("log")
        ax.set_xlabel(lab, fontsize=9)
        ax.set_ylabel("fraction of certified poses", fontsize=9)
        _style(ax)
    axs[0].legend(fontsize=8, frameon=False)
    fig.suptitle(f"Conditioning over the certified motion space ({len(rows)} poses, uniform in the extents' box)",
                 fontsize=10, color=INK)
    fig.savefig(out, dpi=150)
    plt.close(fig)


def fig_modes(modes: dict, model: dict | None, out: Path) -> None:
    poses = list(modes)
    fig, ax = plt.subplots(figsize=(1.5 + 0.8 * len(poses), 4), constrained_layout=True)
    for i, p in enumerate(poses):
        f = [m["f"] for m in modes[p]["modes"]]
        z = [m["zeta"] for m in modes[p]["modes"]]
        ax.scatter([i] * len(f), f, s=[20 + 80 * x for x in z], color=SERIES[0], alpha=0.8, label="ERA (plant)" if i == 0 else None)
        fm = (model or {}).get(p) or (modes[p].get("model") or {}).get("fn")
        if fm:
            ax.scatter([i + 0.18] * len(fm), fm, marker="_", s=120, color=SERIES[1],
                       label="servo-spring model" if i == 0 else None)
    ax.set_xticks(range(len(poses)), poses, fontsize=8, rotation=30)
    ax.set_ylabel("mode frequency (Hz); dot size ∝ damping", fontsize=9)
    ax.legend(fontsize=8, frameon=False)
    _style(ax)
    fig.savefig(out, dpi=150)
    plt.close(fig)


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--taps", type=Path, required=True, nargs="+", help="tapsweep output dirs (shards, seeds): merged")
    ap.add_argument("--map", type=Path, default=None)
    ap.add_argument("--model", type=Path, default=None, help="JSON {pose: [model frequencies]}")
    ap.add_argument("-o", "--out", type=Path, default=None)
    a = ap.parse_args()
    out = a.out or a.taps[0]
    out.mkdir(parents=True, exist_ok=True)
    md, lad, traces = [], [], {}
    for d in a.taps:
        if (d / "ladders.json").exists():
            lad += json.loads((d / "ladders.json").read_text())["ladders"]
        if (d / "traces.npz").exists():
            z = np.load(d / "traces.npz")
            traces.update({k: z[k] for k in z.files})
    if lad:
        md += ["## Ladders", table(lad)]
        fig_peaks(lad, "home", out / "taps_peak_home.png")
        fig_recovery(lad, "home", out / "taps_recovery_home.png")
        fig_margins(lad, out / "taps_margins.png")
        if traces:
            fig_traces(traces, "home", "yaw", 6, "deg per N·m·s", out / "taps_traces_home_yaw.png")
            fig_traces(traces, "home", "+x", 1, "mm per N·s", out / "taps_traces_home_x.png")
    if (a.taps[0] / "modes.json").exists():
        modes = json.loads((a.taps[0] / "modes.json").read_text())
        model = json.loads(a.model.read_text()) if a.model else None
        fig_modes(modes, model, out / "modes.png")
    if a.map:
        rows = [json.loads(x) for x in a.map.read_text().splitlines()]
        fig_map(rows, out / "singular_map.png", None)
    (out / "tapreport.md").write_text("\n\n".join(md) + "\n")
    print(f"-> {out}")


if __name__ == "__main__":
    main()
