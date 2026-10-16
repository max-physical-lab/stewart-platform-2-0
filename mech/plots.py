"""Academic-format figures (~/files/desktop-misc/學術圖表格式規範.md) for the drive
mechanics: servo model fit/validation, gear-ratio trade-off, simulations.

    uv run python -m mech.plots <out_dir> [prefix]

Inputs: bench raw captures (servo), web/assets/servo.json, design/out/
mech.json and sim_<scenario>.json (node design/mech.mjs, design/sim.mjs).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

from bench.plots import TAB, fig_ax, finish, viridis
from . import servo_fit as F

OUT = F.ROOT / "design" / "out"
AXES = ["x", "y", "z", "roll", "pitch", "yaw"]


def _steps(ax, names: list[str], p: dict, sizes: tuple) -> None:
    segs = [s for s in F.load_segs(names) if s["cmd"][3] > 0]
    pick = []
    for size in sizes:  # first positive step of each nominal size
        s = min(segs, key=lambda s: abs(np.degrees(s["size"]) - size))
        if abs(np.degrees(s["size"]) - size) < 0.2 * size:
            pick.append(s)
    for s, c in zip(pick, viridis(len(pick))):
        t, th, _ = F.simulate(p, [s["cmd"]], s["t"][-1] + 0.003, 0.0)
        deg = np.degrees(s["size"])
        ax.plot(s["t"] * 1e3, s["p"] / s["size"], "o", ms=2.5, color=c, alpha=0.6,
                label=rf"{deg:.0f}$^\circ$ measured")
        ax.plot(t * 1e3, th / s["size"], "-", lw=1.5, color=c, label=rf"{deg:.0f}$^\circ$ model")


def servo_figs(out: Path, pre: str) -> None:
    p = json.loads((F.OUT).read_text())["params"]
    fig, ax = fig_ax()
    _steps(ax, ["steps_3000_acc0"], p, (2, 10, 45, 180))
    ax.set_xlim(-5, 120)
    finish(fig, ax, out, f"{pre}servo-fit-steps", r"F5 steps, acc = 0 (fit)", r"Time $t$ (ms)",
           r"Normalized position $\theta/\Delta\theta$", fontsize=9, ncol=2)
    fig, ax = fig_ax()
    _steps(ax, ["steps_3000_acc240"], p, (10, 45, 180))
    finish(fig, ax, out, f"{pre}servo-validation-acc240", r"F5 steps, acc = 240 (fits FF, ACC)",
           r"Time $t$ (ms)", r"Normalized position $\theta/\Delta\theta$", fontsize=9)
    rows = [r for r in json.loads(F.OUT.read_text())["track"] if r["amp_deg"] == 10]
    rows.sort(key=lambda r: r["freq_hz"])
    f = [r["freq_hz"] for r in rows]
    fig, ax = fig_ax()
    ax.plot(f, [r["phase_meas"] for r in rows], "o", color=TAB[0], label="measured")
    ax.plot(f, [r["phase_model"] for r in rows], "-", color=TAB[1], lw=1.5, label="model")
    ax.set_xscale("log")
    finish(fig, ax, out, f"{pre}servo-track-phase", r"Sine tracking, 10$^\circ$ amplitude",
           r"Frequency $f$ (Hz)", r"Phase $\varphi$ (deg)")


def ratio_fig(out: Path, pre: str) -> None:
    m = json.loads((OUT / "mech.json").read_text())
    N = np.array([s["N"] for s in m["sweep"]])
    # speed ∝ 1/N on every axis, so one curve stands for all six
    series = {r"acceleration, translation": [min(s["acc"][:3]) for s in m["sweep"]],
              r"acceleration, rotation": [min(s["acc"][3:]) for s in m["sweep"]],
              r"speed (all axes)": [min(s["vel"]) for s in m["sweep"]]}
    fig, ax = fig_ax()
    for (name, v), c, ls in zip(series.items(), TAB, ("-", "-", "--")):
        v = np.array(v)
        ax.plot(N, v / v.max(), ls, color=c, lw=1.5, label=name)
    ax.axvline(16, color="k", lw=1.0, ls=":")
    ax.text(16.6, 0.12, r"$N = 16$", fontsize=12)
    finish(fig, ax, out, f"{pre}ratio-tradeoff", "Worst-case capability vs gear ratio",
           r"Gear ratio $N$", r"Capability / maximum", fontsize=10, loc="center right")


def sim_figs(out: Path, pre: str) -> None:
    for name, ks in (("sway", (0, 2, 5)), ("fast", (2, 3))):
        d = json.loads((OUT / f"sim_{name}.json").read_text())
        log = [r for r in d["log"] if r["t"] >= 0]
        t = np.array([r["t"] for r in log])
        fig, ax = fig_ax()
        for k, c in zip(ks, TAB):
            unit = "mm" if k < 3 else "deg"
            ax.plot(t, [r["target"][k] for r in log], "--", color=c, lw=1.2, label=f"{AXES[k]} target ({unit})")
            ax.plot(t, [r["pose"][k] for r in log], "-", color=c, lw=1.5, label=f"{AXES[k]} simulated")
        finish(fig, ax, out, f"{pre}sim-{name}-pose", f"Simulated platform pose: {name}",
               r"Time $t$ (s)", "Pose (mm, deg)", fontsize=9, ncol=2)
        fig, ax = fig_ax()
        rng = np.array([r["torqueRange"] for r in log]) * 1e3  # per-ms envelope (no aliasing)
        for i, c in enumerate(viridis(6)):
            ax.fill_between(t, rng[:, i, 0], rng[:, i, 1], color=c, alpha=0.5, lw=0, label=f"motor {i}")
        for s in (1, -1):
            ax.axhline(s * d["saturation"] * 1e3, color="tab:red", ls="--", lw=1.2)
        finish(fig, ax, out, f"{pre}sim-{name}-torque", f"Motor torque: {name}", r"Time $t$ (s)",
               r"Torque $\tau_m$ (mN$\cdot$m)", fontsize=9, ncol=3)


def main(argv: list[str]) -> None:
    out = Path(argv[0])
    pre = argv[1] if len(argv) > 1 else ""
    out.mkdir(parents=True, exist_ok=True)
    servo_figs(out, pre)
    ratio_fig(out, pre)
    sim_figs(out, pre)


if __name__ == "__main__":
    main(sys.argv[1:])
