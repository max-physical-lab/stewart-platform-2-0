"""Workspace-wide mechanics of the drive (was design/mech.mjs): what the 1:16 belt
gearbox has to deliver and what it can, from the twin's dynamics (mech/dynamics.py)
and the fitted servo (web/assets/servo.json). -> design/out/mech.json

    uv run python -m mech.mech

Per workspace sample (zero + the coverage rays at 0.5 and 1 of the built plate's
reach along each: design/method/poses.py reach_poses):
  gravity crank torque g(q); per task axis u (SI units) the acceleration limit
  a(u) = min_i (τ_lim − sgn(c_i)·g_i)/|c_i|, c = M·Jq·u, τ_lim = η·N·τ_m, and the
  speed limit v(u) = min_i (ω_m/N)/|(Jq·u)_i|.
Ratio sweep: the same with N varied (two equal stages, √N each; the mechanism
part of M is fixed, the drive part scales as η²N²·J_motor-shaft + η·N·J_intermediate-shaft).
Output bearings vs crank extension e: the rod force F (crank torque / lever arm,
along the rod) acts at the lower joint L, e further out along A; the outer
(35×47) and inner (15×24, on the motor pulley) bearings, span a, react its moment
about the outer one: |R_in| = |m⟂|/a, R_out = −(F⟂ + R_in), m = (L − O) × F (so the
axial part of F, at the crank radius, counts); F·A is the axial thrust. e is the
total extension; the built rig carries rig.crank_extension of it (the rod forces
are the built rig's); e = 0 is the reference without any spacer.
Crank swing: crank angle range (deg from zero) over the samples; one motor
encoder turn covers 360°/N of crank. tests/test_mech_mech.py pins it to the JS.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

from design.coverage import directions, evaluate
from balance.servo import RPM_MAX  # the machine's motor-speed cap; loaded curve unknown (E4)
from design.method.poses import reach_poses
from design.variant import built_extension
from space.collide import Collider
from space.jsjson import pretty
from space.kin import DEG
from space.limits import Limits
from space.platform import Platform
from space.scene import ASSETS, load_scene

from .bearings import bearings
from .dynamics import SI, Dynamics, ReachBoundary
from .model import mech_model

OUT = Path(__file__).resolve().parent.parent / "design" / "out"
AXES = ["x", "y", "z", "roll", "pitch", "yaw"]
RPM = 2 * math.pi / 60


def capability(s: dict, N: float, mech, tau_motor: float, rpm: float = RPM_MAX) -> tuple[np.ndarray, np.ndarray]:
    """(acceleration, speed) limits per task axis at sample s with ratio N, the motors capped at rpm."""
    eta, gr = math.sqrt(mech.efficiency), mech.groups
    D = (eta ** 2 * N ** 2 * (mech.rotor_inertia + gr["motor"] + gr["belt1"])
         + eta * N * (gr["intermediate"] + gr["belt2"]))
    M = s["Mmech"] + D * np.eye(len(s["g"]))
    tau_lim, w_lim = mech.efficiency * N * tau_motor, rpm * RPM / N
    c, g = M @ s["Jq"], s["g"][:, None]  # column k: c for task axis k
    with np.errstate(divide="ignore"):
        acc = np.minimum((tau_lim - np.sign(c) * g) / np.abs(c), (tau_lim + np.sign(c) * g) / np.abs(c)).min(0)
        vel = (w_lim / np.abs(s["Jq"])).min(0)
    return acc, vel


def _arms(rig: dict, st) -> list:
    """Per leg: lever arm (m) of the rod force about the crank axis, rod direction u, lower joint L (mm)."""
    out = []
    for i, leg in enumerate(rig["legs"]):
        A = np.asarray(leg["joints"][0]["dir"], float)
        R, t = st.bodies[0][i, 0], st.bodies[1][i, 0]
        L = R @ np.asarray(leg["lower"], float) + t
        U = st.mounts[0][i] @ np.asarray(leg["upper"], float) + st.mounts[1][i]
        u = U - L
        n, r = math.hypot(*u), L - np.asarray(leg["pivot"], float)
        arm = np.float64(np.cross(r, u) @ A) / n * 1e-3  # numpy: 0 at a dead point makes forces inf (JS: Infinity)
        out.append({"arm": arm, "u": u / n, "L": L, "along": float(u @ A) / n})
    return out


def samples(rig: dict, dyn: Dynamics, P: Platform, poses) -> tuple[list, int]:
    out, skipped = [], 0
    q0 = P.solve(np.zeros(6)).q[:, 0]
    for pose in poses:
        P.reset()
        if not P.solve(pose).ok:
            skipped += 1
            continue
        try:
            m = dyn.model(pose)
        except ReachBoundary:  # finite differences cross the reach edge
            skipped += 1
            continue
        st = P.solve(pose)
        out.append({"pose": pose, "M": m["M"], "Mmech": m["M"] - dyn.mech.drive_inertia * np.eye(len(m["g"])),
                    "g": m["g"], "Jq": m["Jq"], "arms": _arms(rig, st), "crank": (st.q[:, 0] - q0) / DEG})
    return out, skipped


def mech_json(scene=None, rpm: float = RPM_MAX) -> dict:
    """mech.json's content (numbers as computed: write it with space/jsjson.py, not json.dumps);
    rpm: the motor-speed cap (the frozen JS's was 1500)."""
    masses = (scene or load_scene(meshes="render")).meshes  # the built twin's from the render meshes (main's traces)
    scene = scene or load_scene()
    rig = scene.rig
    servo = json.loads((ASSETS / "servo.json").read_text())["params"]
    mech = mech_model(masses, scene.catalog, rig)
    P = Platform(rig)
    dyn = Dynamics(P, mech)
    tau_motor = mech.rotor_inertia * servo["amax"]  # the drive's torque ceiling as fitted
    limits = Limits(json.loads((ASSETS / "joint_limits.json").read_text()), rig)
    cov = evaluate(rig, Collider(scene), limits, directions())
    S, skipped = samples(rig, dyn, P, reach_poses(cov["rays"]))
    worst = lambda f: np.min([f(s) for s in S], 0).tolist()  # noqa: E731
    at = lambda N: worst(lambda s: capability(s, N, mech, tau_motor, rpm)[0])  # noqa: E731
    v_at = lambda N: worst(lambda s: capability(s, N, mech, tau_motor, rpm)[1])  # noqa: E731
    N0 = mech.ratio
    g_max = max(float(np.abs(s["g"]).max()) for s in S)
    zero = S[0]
    d_mech = np.diag(zero["Mmech"]).tolist()
    st1, st2 = rig["gearbox"]["stages"]
    rp = lambda st, z: z * st["pitch_mm"] * 1e-3 / (2 * math.pi)  # noqa: E731 (pitch radius, m)
    counts = 16384 * N0
    dq, Jx = 2 * math.pi / counts, np.linalg.inv(zero["Jq"])
    limit = mech.efficiency * N0 * tau_motor
    cranks = [x for s in S for x in s["crank"]]
    return {
        "assumptions": {"rotorInertia": mech.rotor_inertia, "efficiency": mech.efficiency, "motorRpm": rpm,
                        "tauMotor": tau_motor, "note": "tauMotor = J0·A_MAX = measured low-speed ceiling; above ~400 "
                        "RPM the drive gives P_ACC/ω (servo.json pacc), not modelled here"},
        "masses": {"platform": mech.platform.m, "legBodies": [b.m for b in mech.legs[0]]},
        "inertia": {"driveAtCrank": mech.drive_inertia, "rotorAtCrank": N0 ** 2 * mech.rotor_inertia,
                    "mechanismDiagZero": d_mech, "groups": mech.groups},
        "optimalRatio": math.sqrt(max(d_mech) / (mech.rotor_inertia + mech.groups["motor"])),
        "gravity": {"crankMax": g_max, "motorMax": g_max / (N0 * mech.efficiency),
                    "motorShareOfLimit": g_max / (N0 * mech.efficiency) / tau_motor},
        "belt": {"stage2AtLimitN": limit / rp(st2, st2["z_driven"]),
                 "stage1AtLimitN": math.sqrt(mech.efficiency) * tau_motor / rp(st1, st1["z_drive"]),
                 "stage2GravityN": g_max / rp(st2, st2["z_driven"])},
        "crankSwingDeg": [min(cranks), max(cranks)],
        "crankPerMotorTurnDeg": 360 / N0,
        "capability": {"axes": AXES, "accWorst": at(N0), "velWorst": v_at(N0), "units": "m/s², rad/s; m/s, rad/s"},
        "sweep": [{"N": N, "acc": at(N), "vel": v_at(N)} for N in range(4, 41)],
        "servoStiffness": {"motorNmPerRad": servo["kp"] * servo["kv"] * mech.rotor_inertia,
                           "crankNmPerRad": servo["kp"] * servo["kv"] * mech.rotor_inertia * N0 ** 2 * mech.efficiency},
        "resolution": {"countsPerCrankRev": counts, "platformPerCount": (np.abs(Jx).max(1) * dq / SI).tolist()},
        "rodForce": {"gravityMaxN": max(abs(gi / a["arm"]) for s in S for gi, a in zip(s["g"], s["arms"])),
                     "limitMaxN": max(limit / abs(a["arm"]) for s in S for a in s["arms"]),
                     "armMinMm": min(abs(a["arm"]) * 1e3 for s in S for a in s["arms"])},
        "bearings": bearings(rig, S, limit, built_extension(rig)),
        "coverage": {"valid": cov["valid"], "sMin": cov["sMin"], "sMean": cov["sMean"]},
        "samples": len(S), "skipped": skipped,
    }


def main() -> None:
    res = mech_json()
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "mech.json").write_text(pretty(res))  # JSON.stringify's: a non-finite number is null
    print(pretty({k: v for k, v in res.items() if k != "sweep"}))


if __name__ == "__main__":
    main()
