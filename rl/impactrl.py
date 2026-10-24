"""G0 (b), (c), (d): the RL env's model (rl/model.py) replaying each impact of rl/impactfull.py from the same instant.

Each case starts at its release in the full machine: the plate's pose and velocity (joint rates from the world
twist), the ball relative to the plate as `ball_state` read it. The plate's trackers hold its velocity (targets
q0 + q̇0·t, feed-forward kv·q̇0 cancelling the tracker's damping); the ball's reaction moves the plate as the env's
does. Variants (`VARIANTS`):
- b: as the env builds it (SUBSTEPS 2: 6.25e-4 s), CONTACT_W 2000 always;
- c16: 16 sub-steps (7.8e-5 s), CONTACT_W;
- c16h: 16 sub-steps with the full machine's contact spring (balance/hit.py omega: Hertz above V_SOFT, from the approach);
- hard: 6.25e-4 s with a ball–plate <pair> whose solreffriction is direct damping b = 1/dt (the friction rows'
  reference acceleration −b·v_slip stops slip in a step; the ball's geom solref keeps the normal);
- soft: 6.25e-4 s with CONTACT_W scaled to the step (SOFT_STEPS steps a contact);
- ev: 6.25e-4 s with an event map: a step that would close the gap at an approach > V_EVENT gets the Routh–Coulomb
  impulse (rl/impacts.py routh) instead, the ball put back on the surface; slower contacts stay MuJoCo's.
- strike: the Catch step itself (rl/catchphys.py): the plant's own balance/impact.py strike, balance/hit.py's contact
  spring, sub-steps and air, on the RL model at 6.25e-4 s (what rl/catchenv.py runs).
(d) is `routh` on (a)'s own incoming state.

    sh tools/lane.sh -m 1 1 uv run python -m rl.impactrl --law <law.json> --full design/out/rl/g0/full.json -o design/out/rl/g0/rl.json
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import mujoco
import numpy as np

from balance import hit
from balance.ball import BALLS, CONTACT_W, damping_ratio
from balance.kin import pose_rotation

from . import model as RM
from .drivekern import OMEGA_T
from .impacts import Case, metrics, routh, routh_metrics

MM = 1e-3
WATCH = 0.03  # s
V_EVENT = 0.05  # m/s: approaches faster than this get the event map (variant ev)
VARIANTS = ("b", "c16", "c16h", "hard", "ev", "soft", "strike")
PHASES = (0.0, 0.25, 0.5, 0.75)  # of a 6.25e-4 step's approach travel, added to the release gap (the coarse variants)
COARSE = ("b", "hard", "ev", "soft", "strike")
SOFT_STEPS = 6  # "soft": CONTACT_W scaled to the step, the contact lasting this many 6.25e-4 steps (ω = π/(n·dt): 838 rad/s)


def build(law: dict, ball: str, substeps: int, fric_b: float | None = None) -> mujoco.MjModel:
    """rl/model.py build for `ball`; fric_b: a ball–plate pair with direct friction damping b (1/s)."""
    lw = {**law, "ball": ball}
    if fric_b is None:
        return RM.build(lw, substeps=substeps)
    orig = RM.add_ball

    def with_pair(spec, b):
        orig(spec, b)
        p = spec.add_pair()
        p.geomname1, p.geomname2, p.condim = "ball", "plate", 6
        p.friction = [b.mu, b.mu, b.spin, b.roll, b.roll]
        g = spec.geom("ball")
        p.solref, p.solimp, p.solreffriction = g.solref, g.solimp, [-1.0, -fric_b]

    RM.add_ball = with_pair
    try:
        return RM.build(lw, substeps=substeps)
    finally:
        RM.add_ball = orig


def joint_rates(pose: np.ndarray, twist: np.ndarray) -> np.ndarray:
    """Joint-order rates (x, y, z, yaw, pitch, roll) of the plate's twist [ω, v] (world, at its origin)."""
    Rz = pose_rotation(0, 0, pose[5])
    Ry = pose_rotation(0, pose[4], 0)
    A = np.column_stack([[0, 0, 1], Rz @ [0, 1, 0], Rz @ Ry @ [1, 0, 0]])  # yaw, pitch, roll axes in the world
    return np.r_[twist[3:6], np.linalg.solve(A, twist[:3])]


def replay(law: dict, rec: dict, variant: str, phase: float = 0.0) -> dict:
    """`variant`'s metrics; `phase`: the release gap grown by that share of a coarse step's approach travel (where in
    the step the contact begins)."""
    c = Case(**rec["case"])
    b = BALLS[c.ball]
    if variant == "strike":
        return replay_strike(law, rec, phase)
    sub = 16 if variant.startswith("c16") else 2
    dt0 = 1.0 / (law["rate"] * 2)
    m = build(law, c.ball, sub, fric_b=1.0 / dt0 if variant == "hard" else None)
    d = mujoco.MjData(m)
    s0 = rec["state0"]
    pose = np.asarray(s0["pose"], float)
    q0 = pose[RM.POSE_OF_JOINT] * RM.SI[RM.POSE_OF_JOINT]
    qd0 = joint_rates(pose, np.asarray(s0["vplate"], float))
    d.qpos[:] = RM.home_qpos(m, pose)
    d.qvel[:6] = qd0
    mujoco.mj_kinematics(m, d)
    pid, top = m.body("plate").id, (law["plate"]["top"]) * MM
    R, x = d.xmat[pid].reshape(3, 3).copy(), d.xpos[pid].copy()
    row0 = rec["rows"][0]
    local = np.array([0.0, 0.0, top + b.radius + row0[1] + phase * abs(row0[4]) * dt0])
    w_pl, v_pl = np.asarray(s0["vplate"][:3]), np.asarray(s0["vplate"][3:])
    p_w = R @ local + x
    d.qpos[6:9], d.qpos[9:13] = p_w, [1, 0, 0, 0]
    d.qvel[6:9] = R @ np.asarray(row0[2:5]) + v_pl + np.cross(w_pl, p_w - x)
    d.qvel[9:12] = R @ np.asarray(row0[5:8]) + w_pl
    M = np.asarray(law["inertia"], float)[RM.POSE_OF_JOINT]
    d.ctrl[6:12] = 2 * OMEGA_T * M * qd0
    if variant in ("c16h", "soft"):
        z = damping_ratio(b.restitution)
        w = hit.omega(abs(row0[4]), CONTACT_W, z, b.tau, b.tau_v) if variant == "c16h" else math.pi / (SOFT_STEPS * dt0)
        m.geom_solref[m.geom("ball").id] = [-w * w, -2 * z * w]
    mujoco.mj_forward(m, d)
    rows, t, h = [], 0.0, m.opt.timestep

    def state():
        Rn, xn = d.xmat[pid].reshape(3, 3), d.xpos[pid]
        vp = np.zeros(6)
        mujoco.mj_objectVelocity(m, d, mujoco.mjtObj.mjOBJ_XBODY, pid, vp, 0)
        pb = d.qpos[6:9]
        vrel = Rn.T @ (d.qvel[6:9] - vp[3:] - np.cross(vp[:3], pb - xn))
        Rb = np.zeros(9)
        mujoco.mju_quat2Mat(Rb, d.qpos[9:13])
        wrel = Rn.T @ (Rb.reshape(3, 3) @ d.qvel[9:12] - vp[:3])
        gap = (Rn.T @ (pb - xn))[2] - top - b.radius
        return gap, vrel, wrel, Rn

    while t < WATCH:
        gap, vrel, wrel, Rn = state()
        rows.append([t, gap, *vrel, *wrel, *(Rn.T @ m.opt.gravity)])
        if variant == "ev" and vrel[2] < -V_EVENT and gap + vrel[2] * h < 0:
            v2, w2 = routh(vrel, wrel, c.ball)
            vp = np.zeros(6)
            mujoco.mj_objectVelocity(m, d, mujoco.mjtObj.mjOBJ_XBODY, pid, vp, 0)
            pb = d.qpos[6:9]
            d.qvel[6:9] = Rn @ v2 + vp[3:] + np.cross(vp[:3], pb - d.xpos[pid])
            Rb = np.zeros(9)
            mujoco.mju_quat2Mat(Rb, d.qpos[9:13])
            d.qvel[9:12] = Rb.reshape(3, 3).T @ (Rn @ w2 + vp[:3])
            if gap < 0:
                d.qpos[6:9] += Rn[:, 2] * (-gap)
            mujoco.mj_forward(m, d)
            rows.append([t, -1e-12, *v2, *w2, *(Rn.T @ m.opt.gravity)])
        d.ctrl[:6] = q0 + qd0 * t
        mujoco.mj_step(m, d)
        t += h
    a = np.array(rows)
    return metrics(a[:, 0], a[:, 1], a[:, 2:5], a[:, 5:8], a[:, 8:11], b.radius)


def replay_strike(law: dict, rec: dict, phase: float = 0.0) -> dict:
    """The "strike" variant: rl/catchphys.py's World (one env), the plate's trackers as in `replay`."""
    from .catchphys import NS, World

    c = Case(**rec["case"])
    b = BALLS[c.ball]
    w = World(law, 1, balls=(c.ball,))
    w.put_pair(0, c.ball, RM.ball_of({**law, "ball": c.ball}))
    p = w.cur[0]
    assert p is not None
    m, d = p.m, p.d
    dt0 = w.span
    s0 = rec["state0"]
    pose = np.asarray(s0["pose"], float)
    q0 = pose[RM.POSE_OF_JOINT] * RM.SI[RM.POSE_OF_JOINT]
    qd0 = joint_rates(pose, np.asarray(s0["vplate"], float))
    qpos, qvel = RM.home_qpos(m, pose), np.zeros(m.nv)
    qvel[:6] = qd0
    d.qpos[:], d.qvel[:] = qpos, qvel
    mujoco.mj_kinematics(m, d)
    pid, top = m.body("plate").id, law["plate"]["top"] * MM
    R, x = d.xmat[pid].reshape(3, 3).copy(), d.xpos[pid].copy()
    row0 = rec["rows"][0]
    local = np.array([0.0, 0.0, top + b.radius + row0[1] + phase * abs(row0[4]) * dt0])
    w_pl, v_pl = np.asarray(s0["vplate"][:3]), np.asarray(s0["vplate"][3:])
    p_w = R @ local + x
    qpos[6:9], qpos[9:13] = p_w, [1, 0, 0, 0]
    qvel[6:9] = R @ np.asarray(row0[2:5]) + v_pl + np.cross(w_pl, p_w - x)
    qvel[9:12] = R @ np.asarray(row0[5:8]) + w_pl
    w.set_state(0, qpos, qvel)
    M = np.asarray(law["inertia"], float)[RM.POSE_OF_JOINT]
    rows, t = [], 0.0
    U, st = np.zeros((1, 1, 12)), np.zeros((1, 1, NS))
    U[0, 0, 6:12] = 2 * OMEGA_T * M * qd0
    while t < WATCH:
        Rn, xn = d.xmat[pid].reshape(3, 3), d.xpos[pid]
        vp = np.zeros(6)
        mujoco.mj_objectVelocity(m, d, mujoco.mjtObj.mjOBJ_XBODY, pid, vp, 0)
        pb = d.qpos[6:9]
        vrel = Rn.T @ (d.qvel[6:9] - vp[3:] - np.cross(vp[:3], pb - xn))
        Rb = np.zeros(9)
        mujoco.mju_quat2Mat(Rb, d.qpos[9:13])
        wrel = Rn.T @ (Rb.reshape(3, 3) @ d.qvel[9:12] - vp[:3])
        gap = (Rn.T @ (pb - xn))[2] - top - b.radius
        rows.append([t, gap, *vrel, *wrel, *(Rn.T @ m.opt.gravity)])
        U[0, 0, :6] = q0 + qd0 * t
        w.step(1, U, st)
        t += dt0
    a = np.array(rows)
    return metrics(a[:, 0], a[:, 1], a[:, 2:5], a[:, 5:8], a[:, 8:11], b.radius)


def analytic(rec: dict) -> dict:
    """(d) on (a)'s incoming state: its last row before contact."""
    c = Case(**rec["case"])
    r = np.asarray(rec["state0"]["row_pre"], float)
    return routh_metrics(r[2:5], r[5:8], c.ball)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--law", type=Path, required=True)
    ap.add_argument("--full", type=Path, default=Path("design/out/rl/g0/full.json"))
    ap.add_argument("--variants", nargs="+", default=list(VARIANTS))
    ap.add_argument("-o", type=Path, default=Path("design/out/rl/g0/rl.json"))
    a = ap.parse_args(argv)
    law = json.loads(a.law.read_text())
    out = []
    for rec in json.loads(a.full.read_text()):
        row = {"case": rec["case"], "a": rec["m"], "d": analytic(rec)}
        for v in a.variants:
            row[v] = [replay(law, rec, v, ph) for ph in (PHASES if v in COARSE else (0.0,))]
        out.append(row)
        first = {k: row[k] if k in ("a", "d") else row[k][0] for k in ("a", "d", *a.variants)}
        print(Case(**rec["case"]).key, {k: (round(r["e"], 3), round(r["removal"], 3)) for k, r in first.items()}, flush=True)
    a.o.parent.mkdir(parents=True, exist_ok=True)
    a.o.write_text(json.dumps(out))


if __name__ == "__main__":
    main()
