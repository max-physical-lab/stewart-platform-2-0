"""Fidelity of the RL model against the full virtual machine, on identical setpoint streams.

The full machine (host + firmware + clocked CAN + plant + camera) balances a
ball with the phase-1 LQR (balance/scenarios.py's setup, the live machine's
draws); every host tick's setpoint and the truth (plate pose, ball state)
are logged. The RL model (rl/model.py) then gets the same setpoints,
open loop, from the same plate and ball state, and the two are compared:
plate pose error over the whole trace, ball position error at horizons
(open loop the ball's error grows: the plate's tilt integrates twice, so
the horizon numbers say how far apart the two worlds drift per second of
an episode). Also without the fitted delay (ω, ζ kept), the ablation that
says what the delay is worth. A replay that spans the flick misses the kick
(an event of the full machine's, not a setpoint): read the flick from after it.

    uv run python -m rl.fidelity [--law design/out/rl/law.json] [-o design/out/rl/fidelity.json]
"""

from __future__ import annotations

import argparse
import json
from dataclasses import replace
from pathlib import Path

import mujoco
import numpy as np
from mujoco import rollout  # pyright: ignore[reportAttributeAccessIssue]  # the typings/ stubs lack mujoco.rollout

from balance.ball import BALLS
from balance.control import Balancer, ControlSpec, pivot
from balance.loop import Trial
from balance.plant import MM, Plant
from balance.scenarios import WARMUP, lag

from . import law as L
from .model import POSE_OF_JOINT, SI, SUBSTEPS, build
from .kernels import plate_local
from .replay import controls

CASES = {"offset": {"xy": (60.0, -40.0)}, "offset2": {"xy": (-40.0, 30.0)}, "flick": {"speed": 400.0, "angle": 30.0}}
HORIZONS = (0.25, 0.5, 1.0, 2.0)  # s


def record(case: str, duration: float = 3.0, seed: int = 0, ball: str = "golf") -> dict:
    """The full machine's LQR balancing `case`: ticks (t, setpoint), truth samples every MuJoCo step of the plant."""
    p = Plant(ball)
    cap = p.tilt_cap
    if cap is None:
        raise RuntimeError(f"no certified tilt cap for {ball}: run `npm run space`")
    ctl = replace(ControlSpec(), tilt_max=min(12.0, cap))
    tr = Trial(p, Balancer(BALLS[ball].k, pivot(p), ctl), lag=lag(ball), seed=seed, base=tuple(p.home))
    tr.run(tr.t_base - p.t + WARMUP)
    c = CASES[case]
    p.place_ball(c.get("xy", (0.0, 0.0)))
    if "speed" in c:
        u = np.radians(c["angle"])
        tr.runner.at(p.t + 0.3, lambda q: q.kick(c["speed"] * np.array([np.cos(u), np.sin(u)])))
    j = p.m.joint("ball")
    qa, da = j.qposadr[0], j.dofadr[0]
    ticks, truth = [], []
    t_end, last = p.t + duration, None
    while p.t < t_end - 1e-12:
        tr.runner.step()
        if tr.host.t != last:
            last = tr.host.t
            ticks.append((tr.host.t, *tr.host.setpoint))
        if p.s % 5 == 0:
            v = p.view()
            truth.append((p.t, *p.pose(), *v.qpos[qa:qa + 7], *v.qvel[da:da + 6]))
    frames = [(f.t, *f.xy) for f in tr.mode.frames if f.xy is not None]
    return {"ticks": np.array(ticks), "truth": np.array(truth), "frames": np.array(frames).reshape(-1, 3)}


def camera(law: dict, rec: dict) -> dict:
    """The env's reading model (rl/kernels.py expose: the ball's center read onto the plate the host believes in, the
    setpoint `belief_lag` earlier) against the full machine's frames (pixels through both acrylic slabs, back-projected
    by the host): the residual is what the env's camera leaves out besides its noise. mm."""
    tk, tr, fr = rec["ticks"], rec["truth"], rec["frames"]
    fr = fr[(fr[:, 0] >= tr[0, 0]) & (fr[:, 0] <= tr[-1, 0])]
    pl = law["plate"]
    res = []
    for t, x, y in fr:
        i = max(0, int(np.searchsorted(tk[:, 0], t - law["belief_lag"] - 1e-12, side="right")) - 1)
        sp = tk[i, 1:]
        ball = [np.interp(t, tr[:, 0], tr[:, k]) for k in (7, 8, 9)]
        q = np.array([*(sp[:3] * MM), 0.0, np.radians(sp[4]), np.radians(sp[3]), *ball])
        loc = plate_local(q, np.asarray(pl["center"], float), pl["top"], BALLS[law["ball"]].radius / MM, np.empty(3))
        res.append((x - loc[0], y - loc[1]))
    r = np.array(res)
    return {"frames": len(r), "bias_mm": r.mean(0).tolist(), "rms_mm": float(np.sqrt(np.mean(r ** 2))),
            "rms_debiased_mm": float(np.sqrt(np.mean((r - r.mean(0)) ** 2)))}


def replay(law: dict, rec: dict, no_delay: bool = False, t_from: float | None = None, **model) -> np.ndarray:
    """The RL model's truth rows (t, pose 6, ball qpos 7, qvel 6) under rec's setpoints from its truth sample at t_from.
    `no_delay`: without the fitted delay (the ablation: what the delay is worth)."""
    m = build(law, **model)
    d = mujoco.MjData(m)
    tk, tr = rec["ticks"], rec["truth"]
    i0 = 0 if t_from is None else int(np.searchsorted(tr[:, 0], t_from))
    row = tr[i0]
    t0 = row[0]
    pose = row[1:7]
    d.qpos[:6] = pose[POSE_OF_JOINT] * SI[POSE_OF_JOINT]
    d.qpos[6:13], d.qvel[6:12] = row[7:14], row[14:20]
    if i0 > 0:  # the plate's rate from the truth's own difference
        prev = tr[i0 - 1]
        d.qvel[:6] = ((pose - prev[1:7]) / (t0 - prev[0]))[POSE_OF_JOINT] * SI[POSE_OF_JOINT]
    dt = m.opt.timestep
    nstep = int((tr[-1, 0] - t0) / dt)
    delays = [0.0 if no_delay else law["dofs"][n]["delay"] for n in ("x", "y", "z", "yaw", "pitch", "roll")]
    u = controls(tk[:, 1:][:, POSE_OF_JOINT] * SI[POSE_OF_JOINT], tk[0, 0], 1 / law["rate"], t0, nstep, dt, delays)
    state0 = np.empty(mujoco.mj_stateSize(m, mujoco.mjtState.mjSTATE_FULLPHYSICS))
    mujoco.mj_getState(m, d, state0, mujoco.mjtState.mjSTATE_FULLPHYSICS)
    st, _ = rollout.rollout(m, d, state0[None], u[None])
    q = st[0, :, 1:1 + m.nq]
    v = st[0, :, 1 + m.nq:1 + m.nq + m.nv]
    t = t0 + dt * np.arange(1, nstep + 1)
    pose_r = np.zeros((nstep, 6))
    pose_r[:, POSE_OF_JOINT] = q[:, :6] / SI[POSE_OF_JOINT]
    return np.column_stack([t, pose_r, q[:, 6:13], v[:, 6:12]])


def compare(rec: dict, rows: np.ndarray, t_from: float) -> dict:
    tr = rec["truth"]
    tr = tr[tr[:, 0] >= t_from - 1e-9]
    sim = np.column_stack([np.interp(tr[:, 0], rows[:, 0], rows[:, k]) for k in range(1, rows.shape[1])])
    ok = tr[:, 0] <= rows[-1, 0]
    tr, sim = tr[ok], sim[ok]
    dpose = sim[:, :6] - tr[:, 1:7]
    dball = (sim[:, 6:9] - tr[:, 7:10]) / MM
    out = {"plate_mm_rms": float(np.sqrt(np.mean(dpose[:, :3] ** 2))), "plate_deg_rms": float(np.sqrt(np.mean(dpose[:, 3:5] ** 2))),
           "plate_deg_max": float(np.abs(dpose[:, 3:5]).max()), "tilt_signal_deg_rms": float(np.sqrt(np.mean((tr[:, 4:6] - tr[:, 4:6].mean(0)) ** 2)))}
    for h in HORIZONS:
        k = np.searchsorted(tr[:, 0], t_from + h)
        if k < len(tr):
            out[f"ball_mm_at_{h}s"] = float(np.hypot(*dball[k, :2]))
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--law", type=Path, default=L.LAW)
    ap.add_argument("--starts", type=float, nargs="+", default=[0.0, 0.5, 1.0, 1.5], help="s into the trace where open-loop replays start")
    ap.add_argument("--substeps", type=int, default=SUBSTEPS)
    ap.add_argument("--implicit", action="store_true", help="implicitfast instead of Euler")
    ap.add_argument("-o", type=Path, default=L.LAW.parent / "fidelity.json")
    a = ap.parse_args(argv)
    law = L.load(a.law)
    out = {"law": law["inputs"], "substeps": a.substeps, "euler": not a.implicit, "cases": {}}
    for case in CASES:
        cache = a.o.parent / f"fidelity_{case}_{law['inputs']}.npz"  # the full machine's trace: once per law
        if cache.exists():
            rec = dict(np.load(cache))
        else:
            rec = record(case)
            a.o.parent.mkdir(parents=True, exist_ok=True)
            np.savez(cache, **rec)
        t_place = rec["truth"][0, 0]
        res = {}
        for s in a.starts:
            t_from = t_place + s
            mk = {"substeps": a.substeps, "euler": not a.implicit}
            res[f"from_{s}s"] = {"fitted": compare(rec, replay(law, rec, t_from=t_from, **mk), t_from),
                                 "no_delay": compare(rec, replay(law, rec, no_delay=True, t_from=t_from, **mk), t_from)}
        res["camera"] = camera(law, rec)
        out["cases"][case] = res
        print(case, json.dumps(res["from_0.0s"]))
    a.o.parent.mkdir(parents=True, exist_ok=True)
    a.o.write_text(json.dumps(out, indent=1) + "\n")
    print(f"-> {a.o}")


if __name__ == "__main__":
    main()
