"""Figures of balance/validate.py (academic format, bench/plots.py helpers).

plant-vs-js:  the sway scenario, plant (MuJoCo) against the JS sim
ball-roll:    downhill distance on a 5° tilt, simulated against ½·a·t²
ball-bounce:  a 30 mm drop on the plate at home, with the target apex e²·h
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from bench.plot_style import apply_common_style
from bench.plots import TAB, fig_ax, finish


def figures(res: dict, out: Path) -> None:
    apply_common_style()
    sway = res["cross"]["sway"]
    t = np.array(sway["t"]) * 1e3
    js, mj = np.array(sway["js"]), np.array(sway["mj"])
    fig, ax = fig_ax()
    for k, (c, name) in enumerate(zip(TAB, ("x", "z"))):
        axis = (0, 2)[k]
        ax.plot(t, js[:, axis], "-", color=c, lw=1.5, label=f"{name}, JS sim")
        ax.plot(t, mj[:, axis], "--", color="k", lw=0.9, label="MuJoCo plant" if k == 0 else None)
    err = res["cross"]
    lines = [rf"{s}: {max(err[s]['err_max'][:3]):.3f} mm, {max(err[s]['err_max'][3:]):.3f}$^\circ$" for s in err]
    ax.text(0.02, 0.03, r"max $|$MuJoCo $-$ JS$|$" + "\n" + "\n".join(lines), transform=ax.transAxes, fontsize=7,
            va="bottom", bbox={"fc": "white", "alpha": 0.85, "lw": 0.5})
    finish(fig, ax, out, "plant-vs-js", "Plant vs JS sim, sway",
           r"Time $t$ (ms)", r"Platform position (mm)", fontsize=8, loc="upper right")

    fig, ax = fig_ax()
    for c, (name, r) in zip(TAB, res["roll"].items()):
        ts = np.array(r["t"])
        ax.plot(ts * 1e3, r["s"], "o", ms=2.5, color=c, label=f"{name}, simulated")
        ax.plot(ts * 1e3, 0.5 * r["want"] * ts ** 2 * 1e3, "-", color=c, lw=1.0,
                label=rf"{name}, $\frac{{1}}{{2}}at^2$, $a$ = {r['want']:.3f} m/s$^2$")
    finish(fig, ax, out, "ball-roll", r"Rolling down a 5$^\circ$ tilt",
           r"Time $t$ (ms)", r"Downhill distance $s$ (mm)", fontsize=8, loc="upper left")

    fig, ax = fig_ax()
    for c, (name, r) in zip(TAB, res["bounce"].items()):
        ax.plot(np.array(r["t"]) * 1e3, r["gap"], "-", color=c, lw=1.2,
                label=f"{name}: e = {r['e']:.3f} (set {r['target']})")
        ax.axhline(r["target"] ** 2 * 30, color=c, lw=0.8, ls=":")
    finish(fig, ax, out, "ball-bounce", r"30 mm drop (dotted: $e^2h$)",
           r"Time $t$ (ms)", r"Gap under the ball (mm)", fontsize=8, loc="upper right")
