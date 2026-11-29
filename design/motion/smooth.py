"""M5 reference: the MoveIt pipeline's shape, TOPP-RA then Ruckig (MoveIt's ruckig_traj_smoothing takes a time-optimal
trajectory's waypoints and runs Ruckig's jerk-limited online generator over them). Here on the straight pose legs of
four roundtrip edges (z+120, roll+33, y−54, yaw+57; home → edge), at the speed-1 and vmax-250 caps of relaxed.caps, with
the relaxed torque cap. The TOPP profile (relaxed.solve_scaled) gives ṡ on its grid; its joint reference q(t), q̇(t), q̈(t)
is sampled at DT and tracked by Ruckig (6 DoF, pose-free: the joint targets carry the TOPP velocity and acceleration).
Jerk bound: a_j = 1.05·max|q̈_ref,j| (TOPP saturates the torque cap, so this is its own acceleration), j = a/t_j (t_j = 0.05 s).
Measured as everywhere: sample_metrics (budget torque share, crank peak, jerk, 10–20 Hz band); the pose for the torque is
the reference pose (tracking error is reported, so the approximation is visible). Writes design/motion/out/smooth.json."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
from scipy.interpolate import CubicSpline

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402
import relaxed  # noqa: E402
from common import DT, sample_metrics, straight  # noqa: E402
from ruckig import InputParameter, OutputParameter, Result, Ruckig  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
EDGES = ("z+120", "roll+33", "y-54", "yaw+57")
TJ = 0.05
HEAD = 4.0  # the tracker's limits over the reference's peaks
PTS = 400


def topp_reference(M, a, b, cap: float):
    """TOPP on the straight leg a→b: (t, q, q̇, q̈, poses) sampled every DT, or None when toppra finds no feasible scale."""
    import toppra as ta  # noqa: PLC0415
    s, poses = straight(a, b, PTS)
    q = np.array([M.dyn.crank_q(p) for p in poses])
    if any(v is None for v in q):
        return None
    path = ta.SplineInterpolator(s, q)
    a_c, b_c, gs = relaxed.path_terms(M, poses, path, s)
    T, _, sd = relaxed.solve_scaled(M, path, s, a_c, b_c, gs, cap)
    if not np.isfinite(T):
        return None
    dt_k = 2 * np.diff(s) / np.maximum(sd[:-1] + sd[1:], 1e-9)  # time between grid points (trapezoid in ṡ)
    tk = np.r_[0.0, np.cumsum(dt_k)]
    t = np.arange(0.0, tk[-1] + DT / 2, DT)
    sk = np.interp(t, tk, s)
    sdk = np.interp(t, tk, sd)
    cs = CubicSpline(s, q)
    qr = cs(sk)
    qd = cs(sk, 1) * sdk[:, None]
    qdd = cs(sk, 2) * (sdk ** 2)[:, None] + cs(sk, 1) * np.gradient(sdk, DT)[:, None]
    pose = a + sk[:, None] * (b - a)
    return t, qr, qd, qdd, pose


def ruckig_track(ref_q, ref_qd, ref_qdd, v: float, a: float, jm: float, stride: int = 10, settle_s: float = 1.0):
    """Ruckig through the reference's waypoints, MoveIt's ruckig_traj_smoothing pattern: each waypoint (every `stride` ticks,
    with the reference's position, velocity and acceleration) is reached by one jerk-limited Ruckig segment from the state the
    previous segment ended in; the end is held for settle_s. Returns (q, q̇, q̈) every DT."""
    Q, QD, QDD = [], [], []
    otg, inp, out = Ruckig(6, DT), InputParameter(6), OutputParameter(6)
    inp.max_velocity, inp.max_acceleration, inp.max_jerk = [v] * 6, [a] * 6, [jm] * 6
    q, qd, qdd = ref_q[0].copy(), np.zeros(6), np.zeros(6)
    marks = list(range(stride, len(ref_q), stride)) + [len(ref_q) - 1]
    targets = [(ref_q[i], ref_qd[i], ref_qdd[i]) for i in marks] + [(ref_q[-1], np.zeros(6), np.zeros(6))] * int(settle_s / (stride * DT))
    for tq, tqd, tqdd in targets:
        inp.current_position, inp.current_velocity, inp.current_acceleration = q.tolist(), qd.tolist(), qdd.tolist()
        inp.target_position, inp.target_velocity, inp.target_acceleration = tq.tolist(), tqd.tolist(), tqdd.tolist()
        for _ in range(10 ** 6):
            res = otg.update(inp, out)
            Q.append(out.new_position), QD.append(out.new_velocity), QDD.append(out.new_acceleration)
            out.pass_to_input(inp)
            if res == Result.Finished:
                break
        q, qd, qdd = np.array(out.new_position), np.array(out.new_velocity), np.array(out.new_acceleration)
    return np.array(Q), np.array(QD), np.array(QDD)


def settle_time(Q, end: np.ndarray, tol: float = 1e-4) -> float:
    """The first time after which every sample stays within tol (rad) of the end position."""
    off = np.flatnonzero((np.abs(Q - end) > tol).any(axis=1))
    return float((off[-1] + 1) * DT) if len(off) else 0.0


def leg_row(M, a, b, cap: float) -> dict:
    ref = topp_reference(M, a, b, cap)
    if ref is None:
        return {"infeasible": True}
    t, qr, qdr, qddr, pose = ref
    qddr_max = np.abs(qddr).max(axis=0)
    av = HEAD * float(qddr_max.max())
    jm = av / TJ
    # the tracker's limits are the reference's peaks × HEAD (Ruckig refuses a target it cannot hold within its limit: the lag
    # of a moving target undercuts a limit at the reference's own peak); what the tracker then does is measured, not assumed
    vt = HEAD * float(np.abs(qdr).max())
    Q, QD, QDD = ruckig_track(qr, qdr, qddr, vt, av, jm)
    end = qr[-1]
    pose_ext = np.vstack([pose, np.repeat(pose[-1:], len(Q) - len(pose), axis=0)])
    m_topp = sample_metrics(M, pose, qr, qdr, qddr)
    m_ruck = sample_metrics(M, pose_ext, Q, QD, QDD)
    return {"topp": m_topp | {"T": float(t[-1])},
            "ruckig": m_ruck | {"settle_s": settle_time(Q, end), "track_err_max_rad": float(np.abs(Q[:len(qr)] - qr).max()),
                                "a_bound": av, "j_bound": jm, "speed_share": float(np.abs(QD).max() / cap),
                                "accel_over_ref_peak": float(np.abs(QDD).max() / qddr_max.max())}}


def main() -> None:
    M = common.load_model()
    home = np.zeros(6)
    out = {"tj": TJ, "legs": {}}
    caps = {c: relaxed.caps(M)[c] for c in ("speed1", "vmax250")}
    for name in EDGES:
        e = dict(common.roundtrips())[name]
        for cname, cap in caps.items():
            out["legs"][f"{name}:{cname}"] = leg_row(M, home, e, cap)
            print(name, cname, {k: (round(v, 3) if isinstance(v, float) else v) for k, v in out["legs"][f"{name}:{cname}"].items()}, flush=True)
    OUT.mkdir(exist_ok=True)
    (OUT / "smooth.json").write_text(json.dumps(out, indent=1, default=float))


if __name__ == "__main__":
    main()
