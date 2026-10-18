"""Academic-format figures (~/files/desktop-misc/學術圖表格式規範.md) for the drive
mechanics: servo model fit/validation, gear-ratio trade-off, simulations.

    uv run python -m mech.plots <out_dir> [prefix] [--compare TAG_A,TAG_B]

Inputs: bench raw captures (servo) and web/assets/servo.json; checked before
any figure is written: design/out/mech.json (`npm run mech`) and the sims
sway/fast at 800 Hz with per-leg delays (sim_{sway,fast}_rate800_skew1) of
the current plate (cad/plate_design.json; a sim records its design) and
about the current home (web/assets/motion_space.json; a sim records it):
    npm run sim -- sway:rate=800,skew=1 fast:rate=800,skew=1
(mech/sim.py: the simulated machine). --compare: push rejection of plate designs
(up to 6), on the rigid model (mech/rigid.py: a design variant has no machine),
sim_push{,Tilt}_rate800<TAG>_rigid; TAG = _r<r>_b<beta>_e<e>[_R<radius>] from
`npm run sim -- --rigid --design r,beta,e[,radius] push:rate=800 pushTilt:rate=800`,
empty = the built twin on the same model (`npm run sim -- --rigid push:rate=800
pushTilt:rate=800`). Legends use the design the sim recorded (or the tag).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import numpy as np

from bench.plots import TAB, fig_ax, finish, viridis
from . import servo_fit as F

OUT = F.ROOT / "design" / "out"
PLATE = F.ROOT / "cad" / "plate_design.json"
SPACE = F.ROOT / "web" / "assets" / "motion_space.json"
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


PUSH = (("push", 0, "10 N push along x"), ("pushTilt", 3, r"0.5 N$\cdot$m roll push"))


def _label(tag: str, data: dict, path: Path) -> str:
    """Legend from the design the sim recorded; older sims: from the tag."""
    d = data.get("design")
    if d is None:
        m = re.fullmatch(r"_r([\d.]+)_b([\d.]+)_e([\d.]+)", tag)  # sims before the design was recorded (and before _R)
        if not m:
            raise SystemExit(f"{path.name}: no design recorded, re-run the sim")
        d = {"r": float(m[1]), "beta": float(m[2]), "e": float(m[3])}
    plate = rf", $R = {d['radius']:.4g}$ mm" if "radius" in d else ""  # older sims: the smallest disk
    return (rf"$r = {d['r']:g}$ mm, $\beta = {d['beta']:g}^\circ$, $e = {d['e']:g}$ mm{plate}"
            + (" (built)" if not tag else ""))


def _check_plate(path: Path, data: dict, plate: dict) -> None:
    """A sim of the built twin must be of the current plate design."""
    d = data.get("design")
    if d is None or any(k not in d or abs(d[k] - plate[k]) > 1e-3 for k in ("r", "beta", "e", "radius")):
        raise SystemExit(f"{path.name}: simulated design {d} is not {PLATE.name} {plate}; "
                         "`npm run build` if the plate changed, then re-run the sim")


def _check_home(path: Path, data: dict) -> None:
    """A sim runs about motion_space.json's home: it must be the current one."""
    if not SPACE.exists():
        raise SystemExit(f"missing {SPACE} (`npm run space`; see the header of mech/plots.py)")
    home = json.loads(SPACE.read_text())["home"]["pose"]
    if data.get("home") != home:
        raise SystemExit(f"{path.name}: simulated about home {data.get('home')}, motion_space.json's is {home}; "
                         "re-run the sim")


def _headroom(ax, f: float = 0.5) -> None:
    """Room above the data for the legend."""
    lo, hi = ax.get_ylim()
    ax.set_ylim(lo, hi + f * (hi - lo))


def load_push(tags: list[str], plate: dict) -> dict:
    """{scenario: [(label, log)]} for the compared designs (all files read first)."""
    if len(tags) > len(TAB):
        raise SystemExit(f"--compare: at most {len(TAB)} designs")
    runs, models = {}, {}
    for name, _, _ in PUSH:
        for tag in tags:
            path = OUT / f"sim_{name}_rate800{tag}_rigid.json"
            if not path.exists():
                raise SystemExit(f"missing {path} (see the header of mech/plots.py)")
            data = json.loads(path.read_text())
            models[path.name] = model_of(data)
            if not tag:  # the built twin: must be the current plate
                _check_plate(path, data, plate)
            _check_home(path, data)
            runs.setdefault(name, []).append((_label(tag, data, path), [r for r in data["log"] if r["t"] >= 0]))
    if set(models.values()) != {"mech.rigid"}:  # a design difference must not be a model difference
        raise SystemExit(f"--compare wants every design on the rigid model, got {models} (see the header)")
    return runs


def model_of(data: dict) -> str:
    """Which simulator wrote a sim file: mech.sim (the machine), mech.rigid (the rigid model)
    or web/sim (the deleted design/sim.mjs, which recorded none: such a file is refused)."""
    return data.get("simulator") or (data.get("machine") or {}).get("model", "web/sim")


def push_figs(out: Path, pre: str, runs: dict) -> None:
    """Pose error under a held external push, plate designs overlaid."""
    for name, k, what in PUSH:
        fig, ax = fig_ax()
        for (label, log), c in zip(runs[name], TAB):
            ax.plot([r["t"] for r in log], [(r["pose"][k] - r["target"][k]) * 1e3 for r in log], color=c, lw=1.5,
                    label=label)
        unit = r"$\mu$m" if k < 3 else r"$10^{-3}$ deg"  # short tick labels: the y label stays on the page
        _headroom(ax)
        finish(fig, ax, out, f"{pre}sim-{name}", f"Push rejection: {what}", r"Time $t$ (s)",
               f"{AXES[k]} error ({unit})", fontsize=7, loc="upper right")


def sim_figs(out: Path, pre: str) -> None:
    for name, ks in (("sway", (0, 2, 5)), ("fast", (2, 3))):
        d = json.loads((OUT / f"sim_{name}_rate800_skew1.json").read_text())
        log, home = [r for r in d["log"] if r["t"] >= 0], d["home"]  # the run is about home
        t = np.array([r["t"] for r in log])
        fig, ax = fig_ax()
        for k, c in zip(ks, TAB):
            unit = "mm" if k < 3 else "deg"
            ax.plot(t, [r["target"][k] - home[k] for r in log], "--", color=c, lw=1.2,
                    label=f"{AXES[k]} target ({unit})")
            ax.plot(t, [r["pose"][k] - home[k] for r in log], "-", color=c, lw=1.5, label=f"{AXES[k]} simulated")
        _headroom(ax)
        finish(fig, ax, out, f"{pre}sim-{name}-pose", f"Pose about home: {name}",
               r"Time $t$ (s)", "Offset from home (mm, deg)", fontsize=9, ncol=2)
        fig, ax = fig_ax()
        rng = np.array([r["torqueRange"] for r in log]) * 1e3  # per-ms envelope (no aliasing)
        for i, c in enumerate(viridis(6)):
            ax.fill_between(t, rng[:, i, 0], rng[:, i, 1], color=c, alpha=0.5, lw=0, label=f"motor {i}")
        for s in (1, -1):
            ax.axhline(s * d["saturation"] * 1e3, color="tab:red", ls="--", lw=1.2)
        finish(fig, ax, out, f"{pre}sim-{name}-torque", f"Motor torque: {name}", r"Time $t$ (s)",
               r"Torque $\tau_m$ (mN$\cdot$m)", fontsize=9, ncol=3)


def main(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(prog="mech.plots")
    ap.add_argument("out", type=Path)
    ap.add_argument("prefix", nargs="?", default="")
    ap.add_argument("--compare", type=lambda s: s.split(","), help="TAG_A,TAG_B (sim tags; empty = built twin)")
    a = ap.parse_args(argv)
    out, pre = a.out, a.prefix
    sims = [OUT / f"sim_{n}_rate800_skew1.json" for n in ("sway", "fast")]
    if missing := [str(p) for p in [OUT / "mech.json", *sims] if not p.exists()]:
        raise SystemExit(f"missing {missing} (see the header of mech/plots.py)")
    plate = json.loads(PLATE.read_text())
    for p in sims:
        data = json.loads(p.read_text())
        if model_of(data) != "mech.sim":  # the deleted design/sim.mjs wrote the same name
            raise SystemExit(f"{p.name}: simulated by {model_of(data)}, not the machine: re-run `npm run sim` "
                             "(see the header of mech/plots.py)")
        _check_plate(p, data, plate)
        _check_home(p, data)
    runs = load_push(a.compare, plate) if a.compare else None
    out.mkdir(parents=True, exist_ok=True)
    servo_figs(out, pre)
    ratio_fig(out, pre)
    sim_figs(out, pre)
    if runs:
        push_figs(out, pre, runs)


if __name__ == "__main__":
    main(sys.argv[1:])
