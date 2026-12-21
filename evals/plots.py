"""Figures of evals/validate.py (academic format, bench/plots.py helpers).

plant-vs-rigid: the sway scenario about home, plant (MuJoCo) against the rigid model (mech/rigid.py)
ball-roll:    downhill distance on a 5° tilt, simulated against ½·a·t²
ball-bounce:  a 30 mm drop on the level plate at zero, with the target apex e²·h
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from host.base.plot_style import apply_common_style
from bench.plots import TAB, fig_ax, finish
from hw.drop import SETTLE_MM


def figures(res: dict, out: Path) -> None:
    apply_common_style()
    sway = res["cross"]["sway"]
    t = np.array(sway["t"]) * 1e3
    rigid, mj = np.array(sway["rigid"]), np.array(sway["mj"])
    fig, ax = fig_ax()
    for k, (c, name) in enumerate(zip(TAB, ("x", "z"), strict=False)):
        axis = (0, 2)[k]
        ax.plot(t, rigid[:, axis], "-", color=c, lw=1.5, label=f"{name}, rigid model")
        ax.plot(t, mj[:, axis], "--", color="k", lw=0.9, label="MuJoCo plant" if k == 0 else None)
    err = res["cross"]
    lines = [rf"{s}: {max(err[s]['err_max'][:3]):.3f} mm, {max(err[s]['err_max'][3:]):.3f}$^\circ$" for s in err]
    ax.text(
        0.02,
        0.03,
        r"max $|$MuJoCo $-$ rigid$|$" + "\n" + "\n".join(lines),
        transform=ax.transAxes,
        fontsize=7,
        va="bottom",
        bbox={"fc": "white", "alpha": 0.85, "lw": 0.5},
    )
    finish(
        fig,
        ax,
        out,
        "plant-vs-rigid",
        "Plant vs rigid model, sway",
        r"Time $t$ (ms)",
        r"Offset from home (mm)",
        fontsize=8,
        loc="upper right",
    )

    fig, ax = fig_ax()
    for c, (name, r) in zip(TAB, res["roll"].items(), strict=False):
        ts = np.array(r["t"])
        ax.plot(ts * 1e3, r["s"], "o", ms=2.5, color=c, label=f"{name}, simulated")
        ax.plot(
            ts * 1e3,
            0.5 * r["want"] * ts**2 * 1e3,
            "-",
            color=c,
            lw=1.0,
            label=rf"{name}, $\frac{{1}}{{2}}at^2$, $a$ = {r['want']:.3f} m/s$^2$",
        )
    finish(
        fig,
        ax,
        out,
        "ball-roll",
        r"Rolling down a 5$^\circ$ tilt",
        r"Time $t$ (ms)",
        r"Downhill distance $s$ (mm)",
        fontsize=8,
        loc="upper left",
    )

    fig, ax = fig_ax()
    for c, (name, r) in zip(TAB, res["bounce"].items(), strict=False):
        ax.plot(
            np.array(r["t"]) * 1e3,
            r["gap"],
            "-",
            color=c,
            lw=1.2,
            label=f"{name}: e = {r['e']:.3f} (set {r['target']})",
        )
        ax.axhline(r["target"] ** 2 * 30, color=c, lw=0.8, ls=":")
    finish(
        fig,
        ax,
        out,
        "ball-bounce",
        r"30 mm drop (dotted: $e^2h$)",
        r"Time $t$ (ms)",
        r"Gap under the ball (mm)",
        fontsize=8,
        loc="upper right",
    )


def sensing_figure(r: dict, out: Path) -> None:
    """One axis of the open-loop trial: truth, frames (when they arrive), estimate (now)."""
    apply_common_style()
    tr = r["trace"]
    t = np.array(tr["t"]) * 1e3
    fr = np.array(tr["frames"])
    fig, ax = fig_ax()
    ax.plot(t, tr["pos"], "-", color="k", lw=1.6, label="ball (truth)")
    ax.plot(
        fr[:, 1] * 1e3,
        fr[:, 2],
        ".",
        color=TAB[1],
        ms=3,
        label=rf"frame, when it arrives ({r['latency'] * 1e3:.0f} ms late)",
    )
    ax.plot(t, tr["est"], "--", color=TAB[0], lw=1.2, label="Kalman estimate (now)")
    ax.set_xlim(600, 1100)
    win = (t >= 600) & (t <= 1100)
    y = np.array(tr["pos"])[win]
    ax.set_ylim(y.min() - 2, y.max() + 2)
    finish(
        fig,
        ax,
        out,
        "sensing",
        f"Camera + filter, {r['ball']} ball",
        r"Time $t$ (ms)",
        r"Ball $x$ on the plate (mm)",
        fontsize=8,
        loc="best",
    )


def scenario_figure(res: dict, out: Path, ball: str = "golf") -> None:
    """Distance from the target after each disturbance (evals/scenarios.py)."""
    apply_common_style()
    fig, ax = fig_ax()
    for c, (key, r) in zip(TAB, ((k, v) for k, v in res.items() if k.startswith(ball + "/")), strict=False):
        tr = r["trace"]
        d = np.hypot(*(np.array(tr["pos"]) - r["target"]).T)
        name = key.split("/")[1]
        if name == "level":  # nothing to settle: where the unseen level error leaves the ball
            label = f"level error: rests {r['final_rms']:.1f} mm off"
        else:
            label = f"{name}: settles in " + ("never" if r["settle"] is None else f"{r['settle']:.2f} s")
        ax.plot(np.array(tr["t"]) * 1e3, d, "-", color=c, lw=1.1, label=label)
    ax.axhline(SETTLE_MM, color="k", lw=0.7, ls=":")
    finish(
        fig,
        ax,
        out,
        "balance-scenarios",
        f"Balancer, {ball} ball (dotted: {SETTLE_MM:g} mm)",
        r"Time $t$ (ms)",
        r"Ball's distance from the target (mm)",
        fontsize=8,
        loc="upper right",
    )


def montecarlo_figure(res: dict, out: Path) -> None:
    """Settle time of every Monte Carlo trial, by disturbance (evals/montecarlo.py)."""
    apply_common_style()
    fig, ax = fig_ax()
    kinds = sorted({r["case"]["kind"] for r in res["trials"]})
    labels = []
    for i, (c, kind) in enumerate(zip(TAB, kinds, strict=False)):
        rs = [r for r in res["trials"] if r["case"]["kind"] == kind]
        ok = [r["settle"] * 1e3 for r in rs if r["settle"] is not None and not r["lost"]]
        ax.plot(ok, np.full(len(ok), i) + np.linspace(-0.25, 0.25, len(ok)), "o", ms=2.5, color=c)
        labels.append(f"{kind}\n{len(ok)}/{len(rs)}")
    ax.set_yticks(range(len(kinds)), labels)
    finish(
        fig,
        ax,
        out,
        "balance-montecarlo",
        f"Monte Carlo, {len(res['trials'])} trials",
        r"Settle time to 5 mm (ms)",
        "Disturbance",
        legend=False,
    )
