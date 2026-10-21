"""Fidelity of the RL model against the full virtual machine, on identical open-loop setpoint streams (no controller).

The full machine (rl/fit.py's wiring: clocked drives, firmware, USB, the host at 800 Hz) follows a full-pose
excitation (rl/excite.py stream; `gentle` = home + 0.3·(stream − home)) from a settled home; its host setpoints are
then fed tick by tick into the RL model's own path (rl/drivekern.py drive → MuJoCo plate and ball, the law's
constants, all DR scales 1, level 0), from the same plate pose.
1. plate: per pose DOF the rms of (reduced − full) pose, bias, and the signal's rms about home (mm, deg), ball parked;
2. ball: a ball placed at rest on the plate at t0 in both worlds, open loop: the plate-frame position error at
   horizons (mm; the travel is the full machine's distance from the start).

    uv run python -m rl.fidelity [--jobs 3] [-o design/out/rl/fidelity.json]
"""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import mujoco
import numpy as np
from mujoco import rollout  # pyright: ignore[reportAttributeAccessIssue]  # the typings/ stubs lack mujoco.rollout

from balance.kin import pose_rotation
from balance.plant import MM, Plant
from balance.whatif import set_j0
from host.host import Follow, Host
from host.machine import machine_clocks, wired
from host.rate import RATE
from host.runner import Runner

from . import law as L
from .cascade import constants
from .drivekern import RING, drive, frame
from .excite import stream
from .kernels import truth
from .model import POSE_OF_JOINT, SI, SUBSTEPS, build, home_qpos

APPROACH, SETTLE = 1.0, 0.6  # s: pose 0 -> home, then held at home before t0
SAMPLE = 5  # plant steps (1e-4 s) between recorded samples
GENTLE = 0.3  # excitation amplitude factor
HORIZONS = (0.5, 1.0, 2.0)  # s
DOFS = ("x", "y", "z", "roll", "pitch", "yaw")
BALL_XY = (30.0, -20.0)  # mm, plate frame


def record(spec: dict, mach: dict, ball: str) -> dict:
    """The full machine from t0 = APPROACH + SETTLE on: t (s from t0), u (host setpoint), x (pose, mm/deg), the ball
    in the plate frame `b` (mm, x y z gap) when spec["ball_xy"] is set; x0, u0 at t0."""
    seed, dur = spec["seed"], spec["duration"]
    rng = np.random.default_rng(seed)
    clocks, tim = machine_clocks(rng)
    p = Plant(ball, clocks=clocks, abs0=rng.uniform(0, 2 * np.pi, 6), servo=mach["servo"])
    if mach["j0"] is not None:
        set_j0(p, mach["j0"])
    machine, link = wired(p, tim, rng)
    base = np.asarray(p.home, float)
    seq = base + spec["amp"] * (stream(seed, dur, base, RATE) - base)
    host = Host(p.rig, RATE)
    t_on = APPROACH + SETTLE

    def f(t: float) -> np.ndarray:
        if t < APPROACH:
            s = t / APPROACH
            return base * (s * s * (3 - 2 * s))
        return seq[min(max(int((t - t_on) * RATE), 0), len(seq) - 1)] if t >= t_on else base

    host.mode = Follow(f)
    run = Runner(host, machine, link=link)
    while p.t < t_on:
        run.step()
    t0, x0, u0 = p.t, p.pose(), host.setpoint.copy()
    pl = p.m.geom("plate")
    plate = {"center": (p.m.body("plate").pos / MM).tolist(), "top": float(p.plate_top), "radius": float(pl.size[0] / MM)}
    xy = spec["ball_xy"]
    if xy is not None:
        p.place_ball(xy)
    j = p.m.joint("ball")
    qa = j.qposadr[0]
    assert p.ball is not None
    rb = p.ball.radius * 1e3
    ts, us, xs, bs = [], [], [], []
    while p.t < t0 + dur:
        run.step()
        if p.s % SAMPLE == 0:
            ts.append(p.t - t0)
            us.append(host.setpoint.copy())
            xs.append(p.pose())
            if xy is not None:
                v = p.view()
                bs.append((*v.qpos[qa:qa + 3] / MM, *xs[-1]))
    return {"spec": spec, "t": np.array(ts), "u": np.array([u0, *us]), "x": np.array(xs), "x0": x0, "base": base,
            "b": np.array(bs), "plate": plate, "rb": rb, "t_u": np.array([0.0, *ts])}


def ball_local(world_mm: np.ndarray, pose: np.ndarray, plate: dict, rb: float) -> np.ndarray:
    """Per row the ball's center (world mm) in the plate frame of `pose` (mm, deg): x, y, gap (rl/kernels.py plate_local)."""
    out = np.array([(w - np.asarray(plate["center"]) - x[:3]) @ pose_rotation(*x[3:6]) for w, x in zip(world_mm, pose)])
    out[:, 2] -= plate["top"] + rb
    return out


def replay(law: dict, rec: dict, ball: bool) -> dict:
    """The RL model under rec's setpoints (tick by tick through the ring) from rec's pose at t0: t, pose (mm, deg),
    ball in the plate frame."""
    c, tick = constants(law), 1.0 / law["rate"]
    per, sub = int(law["rate"] // 100), SUBSTEPS
    base, m = np.asarray(law["base"], float), build(law)
    jq, jx = frame(law)
    d = mujoco.MjData(m)
    d.qpos[:] = home_qpos(m, rec["x0"])
    pose = rec["x0"]
    if ball:
        R = pose_rotation(*pose[3:6])
        xy = rec["spec"]["ball_xy"]
        world = np.asarray(law["plate"]["center"]) + pose[:3] + R @ [*xy, law["plate"]["top"] + rec["rb"]]
        d.qpos[6:9] = world * MM
    else:
        d.qpos[6:9] = 50.0  # far off the plate: no contact
    mujoco.mj_forward(m, d)
    sspec = mujoco.mjtState.mjSTATE_FULLPHYSICS
    S = np.empty((1, mujoco.mj_stateSize(m, sspec)))
    mujoco.mj_getState(m, d, S[0], sspec)
    cspec = int(mujoco.mjtState.mjSTATE_CTRL | mujoco.mjtState.mjSTATE_XFRC_APPLIED)
    steps = int(rec["spec"]["duration"] * 100)
    U = np.zeros((1, per * sub, m.nu + 6 * m.nbody))
    st = np.empty((1, per * sub, S.shape[1]))
    ring = np.tile(base, (1, RING, 1))
    q = (((pose - base) * np.array([1e-3, 1e-3, 1e-3, *np.radians([1.0, 1.0, 1.0])])) @ jq.T)[None]
    qd, load, one = np.zeros((1, 6)), np.zeros(1), np.ones(1)
    delays, tick0 = np.full((1, 6), c["td"]), np.zeros(1, np.int64)
    tu = np.arange(steps * per) * tick
    iu = np.clip(np.searchsorted(rec["t_u"], tu + 1e-9, side="right") - 1, 0, len(rec["u"]) - 1)
    ticks = rec["u"][iu]
    rows = []
    for _ in range(steps):
        for j in range(per):
            ti = int(tick0[0]) + j
            ring[0, ti % RING] = ticks[ti]
        drive(ring, tick0, per, sub, tick, base, np.zeros((1, 2)), jq, jx, q, qd, delays, c["kp"] * one, c["kv"] * one,
              c["vcap"], c["amax"], c["dw"], c["acc_t"], c["brk_t"], c["minv"], one.copy(), one.copy(), c["g"], c["n_gear"],
              c["j0"], POSE_OF_JOINT, SI, np.asarray(law["inertia"], float), U, load)
        rollout.rollout([m], d, S, U, control_spec=cspec, skip_checks=True, nstep=per * sub, state=st)
        S = st[:, -1].copy()
        rows.append(st[0].copy())
        tick0 += per
    st_all = np.concatenate(rows)
    h = tick / sub
    pl = np.zeros((len(st_all), 6))
    pl[:, POSE_OF_JOINT] = st_all[:, 1:7] / SI[POSE_OF_JOINT]
    out = {"t": h * np.arange(1, len(st_all) + 1), "x": pl}
    if ball:
        p = law["plate"]
        out["b"] = truth(st_all, 1, np.asarray(p["center"], float), float(p["top"]), rec["rb"], np.empty((len(st_all), 3)))
    return out


def plate_report(rec: dict, rep: dict) -> dict:
    t = rep["t"]
    ok = t <= rec["t"][-1]
    full = np.column_stack([np.interp(t[ok], rec["t"], rec["x"][:, k]) for k in range(6)])
    err = rep["x"][ok] - full
    sig = full - rec["base"]
    return {"err_rms": np.sqrt(np.mean(err ** 2, 0)), "bias": err.mean(0), "sig_rms": np.sqrt(np.mean(sig ** 2, 0))}


def ball_report(rec: dict, rep: dict) -> dict:
    b = rec["b"]
    full = ball_local(b[:, :3], b[:, 3:], rec["plate"], rec["rb"])
    out = {}
    for h in HORIZONS:
        if h <= min(rec["t"][-1], rep["t"][-1]):
            a = np.array([np.interp(h, rec["t"], full[:, k]) for k in range(3)])
            r = np.array([np.interp(h, rep["t"], rep["b"][:, k]) for k in range(3)])
            out[f"{h}s"] = {"err_mm": float(np.hypot(*(r - a)[:2])), "travel_mm": float(np.hypot(*(a[:2] - full[0, :2]))),
                            "full_xy": a[:2].round(2).tolist(), "reduced_xy": r[:2].round(2).tolist()}
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--law", type=Path, default=L.LAW)
    ap.add_argument("--jobs", type=int, default=3)
    ap.add_argument("--duration", type=float, default=4.0)
    ap.add_argument("-o", type=Path, default=L.LAW.parent / "fidelity.json")
    a = ap.parse_args(argv)
    law = L.load(a.law)
    specs = [{"seed": s, "amp": amp, "duration": a.duration, "ball_xy": None, "kind": k} for k, amp in (("gentle", GENTLE), ("full", 1.0))
             for s in (100, 101, 102)]
    specs += [{"seed": s, "amp": GENTLE, "duration": min(a.duration, 3.0), "ball_xy": BALL_XY, "kind": "ball"} for s in (200, 201, 202)]
    cache = a.o.parent / f"fidelity_vm_{law['inputs']}_{int(a.duration * 10)}.npz"  # the full machine's runs: once per law
    if cache.exists():
        recs = list(np.load(cache, allow_pickle=True)["recs"])
    else:
        with ProcessPoolExecutor(a.jobs) as ex:
            recs = list(ex.map(record, specs, [law["machine"]] * len(specs), [law["ball"]] * len(specs)))
        a.o.parent.mkdir(parents=True, exist_ok=True)
        np.savez(cache, recs=np.array(recs, dtype=object))
    out: dict = {"law": law["inputs"], "plate": {}, "ball": []}
    for r in recs:
        k, seed = r["spec"]["kind"], r["spec"]["seed"]
        rep = replay(law, r, k == "ball")
        if k == "ball":
            out["ball"].append({"seed": seed, "plate": {n: float(v) for n, v in zip(DOFS, plate_report(r, rep)["err_rms"])},
                                **ball_report(r, rep)})
        else:
            rpt = plate_report(r, rep)
            out["plate"].setdefault(k, []).append({"seed": seed, **{f: dict(zip(DOFS, v.round(4).tolist())) for f, v in rpt.items()}})
    a.o.parent.mkdir(parents=True, exist_ok=True)
    a.o.write_text(json.dumps(out, indent=1) + "\n")
    print("plate pose error rms / signal rms (mm for x y z, deg for roll pitch yaw)")
    for k, runs in out["plate"].items():
        for r in runs:
            print(f"{k:7s} {r['seed']}  " + "  ".join(f"{n} {r['err_rms'][n]:.3f}/{r['sig_rms'][n]:.3f}" for n in DOFS))
    for r in out["ball"]:
        print(f"ball {r['seed']}  " + "  ".join(f"{h} err {r[h]['err_mm']:.1f} mm (travel {r[h]['travel_mm']:.0f})" for h in
                                                   (f"{x}s" for x in HORIZONS) if h in r))
    print(f"-> {a.o}")


if __name__ == "__main__":
    main()
