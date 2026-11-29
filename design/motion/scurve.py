"""M5 candidate, the likely adopt: a jerk-limited S-curve on the path parameter s (Ruckig, one DoF) along the straight pose
path a→b, against min-jerk (host/plan.py plan_move's profile) at the same crank speed caps and the same relaxed torque cap.

Path-general: the path is q(s) (crank) and pose(s) through a spline on s; the limits come from the path, not the leg:
  ṡ_max  = min over s of cap / max_j |q′_j(s)|                       (every joint's crank speed ≤ cap)
  s̈_max  = min over s, j of (τ_cap − max|g_j, b_j ṡ_max² + g_j|) / |a_j|   (conservative: the torque a s̈ + b ṡ² + g
            stays inside τ_cap for every ṡ ≤ ṡ_max, with |s̈| ≤ s̈_max; a_j = (M q′)_j, b = M q″ + h at q′, g = gravity)
  s⃛_max  = s̈_max / t_j                                                 (jerk: the torque rate's budget, t_j swept)
Ruckig (1 DoF, delta time DT) gives s(t), ṡ(t), s̈(t) jerk-limited, rest to rest. Joint trajectory: q̇ = q′ṡ,
q̈ = q″ṡ² + q′s̈. Every profile is measured by common.sample_metrics and checked on the samples against the caps.
Writes design/motion/out/scurve.json."""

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
from host.plan import min_jerk  # noqa: E402
from ruckig import InputParameter, OutputParameter, Result, Ruckig  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
TJ = (0.02, 0.05, 0.1, 0.3, 0.6, 1.0)  # s: the jerk limit is s̈_max / t_j (the torque rate's budget; swept, not tuned)
CAPS = ("vmax60", "vmax250")  # the regimes the coordinator asked for (deg/s crank caps; relaxed.caps)
PTS = 400


def path_of(M, a, b):
    """The straight pose path a→b as q(s) (crank, spline) with the poses and the canonical torque terms on its grid."""
    s, poses = straight(a, b, PTS)
    q = np.array([M.dyn.crank_q(p) for p in poses])
    if any(v is None for v in q):
        return None
    cs = CubicSpline(s, q)
    a_c, b_c, gs = relaxed.path_terms(M, poses, cs, s)
    return s, cs, poses, a_c, b_c, gs


def s_limits(M, s, cs, a_c, b_c, gs, cap: float, tj: float) -> tuple[float, float, float] | None:
    """(ṡ_max, s̈_max, s⃛_max) from the path: constant over the path, conservative over it (see the module docstring)."""
    v = float((cap / np.abs(cs(s, 1)).max(axis=1)).min())
    worst = np.maximum(np.abs(gs), np.abs(b_c * v * v + gs))  # max over ṡ ∈ [0, v] of |b ṡ² + g|: its ends (quadratic in ṡ²)
    room = relaxed.tau_cap(M) - worst
    if (room <= 0).any():
        return None  # the gravity and centripetal part alone exceeds the torque cap somewhere on the path
    ok = np.abs(a_c) > 1e-12
    acc = float((room[ok] / np.abs(a_c[ok])).min())
    return v, acc, acc / tj


def ruckig_s(v: float, acc: float, jm: float, dt: float = DT, max_steps: int = 200000):
    """The jerk-limited rest-to-rest profile s(t) on [0, 1], sampled every dt (Ruckig, 1 DoF)."""
    otg, inp, out = Ruckig(1, dt), InputParameter(1), OutputParameter(1)
    inp.current_position, inp.current_velocity, inp.current_acceleration = [0.0], [0.0], [0.0]
    inp.target_position, inp.target_velocity, inp.target_acceleration = [1.0], [0.0], [0.0]
    inp.max_velocity, inp.max_acceleration, inp.max_jerk = [v], [acc], [jm]
    rec = [(0.0, 0.0, 0.0)]
    for _ in range(max_steps):
        res = otg.update(inp, out)
        rec.append((out.new_position[0], out.new_velocity[0], out.new_acceleration[0]))
        if res == Result.Finished:
            break
        out.pass_to_input(inp)
    r = np.array(rec)
    return r[:, 0], r[:, 1], r[:, 2]


def grid_violations(M, poses, qd, qdd, cap: float) -> dict:
    """Samples over the caps: crank speed > cap, torque > τ_cap (the same grid check as validate_grid.py, on the samples)."""
    tau_cap = relaxed.tau_cap(M)
    vel = int((np.abs(qd) > cap * 1.001).any(axis=1).sum())
    tau = 0
    for k in range(len(qd)):
        m = M.dyn.model(poses[k], qd[k])
        tau += int((np.abs(m["M"] @ qdd[k] + m["h"] + m["g"]) > tau_cap * 1.001).any())
    return {"velocity_violations": vel, "torque_violations": tau}


def scurve_leg(M, a, b, cap: float, tj: float) -> dict | None:
    p = path_of(M, a, b)
    if p is None:
        return None
    s, cs, _, a_c, b_c, gs = p
    lim = s_limits(M, s, cs, a_c, b_c, gs, cap, tj)
    if lim is None:
        return {"infeasible": True}
    v, acc, jm = lim
    st, sd, sdd = ruckig_s(v, acc, jm)
    st = np.clip(st, 0.0, 1.0)
    poses = a + st[:, None] * (b - a)
    q = cs(st)
    qd = cs(st, 1) * sd[:, None]
    qdd = cs(st, 2) * (sd ** 2)[:, None] + cs(st, 1) * sdd[:, None]
    m = sample_metrics(M, poses, q, qd, qdd)
    return m | grid_violations(M, poses, qd, qdd, cap) | {"s_dot_max": v, "s_dd_max": acc, "s_ddd_max": jm}


def minjerk_leg(M, a, b, cap: float) -> dict:
    T = relaxed.minjerk_time(M, a, b, cap)
    if not np.isfinite(T):
        return {"infeasible": True}
    t = np.arange(0.0, T + DT / 2, DT)
    poses = np.array([a + min_jerk(x / T)[0] * (b - a) for x in t])
    q = np.array([M.dyn.crank_q(pp) for pp in poses])
    qd = np.gradient(q, DT, axis=0)
    qdd = np.gradient(qd, DT, axis=0)
    return sample_metrics(M, poses, q, qd, qdd) | grid_violations(M, poses, qd, qdd, cap) | {"T": float(T)}


def main() -> None:
    M = common.load_model()
    home = np.zeros(6)
    out = {"tj": list(TJ), "caps": {c: relaxed.caps(M)[c] for c in CAPS}, "legs": {}}
    for name, e in common.roundtrips():
        for leg, (a, b) in (("out", (home, e)), ("back", (e, home))):
            row = {}
            for cname in CAPS:
                cap = relaxed.caps(M)[cname]
                row[cname] = {"minjerk": minjerk_leg(M, a, b, cap)}
                for tj in TJ:
                    row[cname][f"scurve_tj{tj}"] = scurve_leg(M, a, b, cap, tj)
            out["legs"][f"{name}:{leg}"] = row
        print(name, flush=True)
    OUT.mkdir(exist_ok=True)
    (OUT / "scurve.json").write_text(json.dumps(out, indent=1, default=float))
    print("wrote", OUT / "scurve.json", flush=True)


if __name__ == "__main__":
    main()
