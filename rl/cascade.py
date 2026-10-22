"""The reduced drive: balance/servo.py's SERVO42D cascade on each crank, the cranks coupled through the machine's
inertia, numba (one env offline for the fit, every env per step in rl/env.py).

Per drive (motor shaft θ = N·q, q the crank angle from home, linearized: q = Jq·(pose − base)): the F5 target r
jumps on arrival (acc = 0: host/machine.py ACC), the speed reference w = clip(kp·(r − θ), v_cap) (ff·ṙ = 0
then), the no-load acceleration command α = kv·(w − ω) within the ceiling at |ω| (the dq motor's at the
machine's supply: balance/servo.py `ceiling`, tabulated every dw). The drives' torques τ = η·N·J0·α (η the gear
train's efficiency, as the plant's: balance/plant.py; M's armature carries η² on the rotor, mech/model.py) move the
cranks through the crank-space inertia at home (rotors reflected; host/dynamics.py model):
    q̈ = M⁻¹·(τ − g),
the plate's own coupling of the cranks (M's off-diagonal) kept, its change with pose and the velocity terms
left out. Stepped at ~the servo's DT (INNER steps per MuJoCo substep). The five shared corrections rl/fit.py
fits on the full machine (`CORR`: extra delay, kp, kv, ceiling, inertia scales) are applied by the caller.
Units: SI (rad, s); pose (mm, deg) only where it says so.
"""

from __future__ import annotations

import numba
import numpy as np

from source.jitcache import fresh

fresh(__file__)

CORR = ("td_extra", "kp", "kv", "ceiling", "inertia")


@numba.njit(cache=True, inline="always")
def ceiling(a, w, amax, dw, acc_t, brk_t):
    """balance/servo.py ceiling: the acceleration cap at shaft speed w for a command of sign a."""
    x = abs(w) / dw
    tab = acc_t if a * w > 0 else brk_t
    last = tab.shape[0] - 1
    if x >= last:
        return min(amax, tab[last] * last / x)
    i = int(x)
    return min(amax, tab[i] + (x - i) * (tab[i + 1] - tab[i]))


@numba.njit(cache=True, inline="always")
def drive_step(q, qd, qdd, r, h, kp, kv, vcap, amax, dw, acc_t, brk_t, minv, g, n_gear, j0):
    """One step h of the six drives: q, qd (crank rad, rad/s) in place, qdd out; r (6,) the targets (crank rad).
    Returns Σ_k (α_k/amax)²/6: the drives' torque use (τ = N·J0·α against its maximum N·J0·amax)."""
    tau = np.empty(6)
    use = 0.0
    for k in range(6):
        th, om = n_gear * q[k], n_gear * qd[k]
        w = min(max(kp * (n_gear * r[k] - th), -vcap), vcap)
        a = kv * (w - om)
        c = ceiling(a, om, amax, dw, acc_t, brk_t)
        a = min(max(a, -c), c)
        use += (a / amax) ** 2
        tau[k] = n_gear * j0 * a - g[k]
    for k in range(6):
        s = 0.0
        for m in range(6):
            s += minv[k, m] * tau[m]
        qdd[k] = s
    for k in range(6):
        qd[k] += qdd[k] * h
        q[k] += qd[k] * h
    return use / 6


@numba.njit(cache=True)
def run(r, dt_r, td, inner, kp, kv, vcap, amax, dw, acc_t, brk_t, minv, g, n_gear, j0, q0, out):
    """Offline, one machine: out[i] (6,) = q at sample i (dt_r apart, `inner` steps each) fed targets r[i] (held
    per sample, crank rad), each td late."""
    n = r.shape[0]
    q, qd, qdd = q0.copy(), np.zeros(6), np.zeros(6)
    h = dt_r / inner
    for i in range(n):
        out[i] = q
        for s in range(inner):
            j = min(max(int(np.floor((i * dt_r + s * h - td) / dt_r)), 0), n - 1)
            drive_step(q, qd, qdd, r[j], h, kp, kv, vcap, amax, dw, acc_t, brk_t, minv, g, n_gear, j0)
    return out


def constants(law: dict) -> dict:
    """The drive's arrays from law["drive"] (rl/fit.py), the corrections applied."""
    d = law["drive"]
    c = dict(zip(CORR, d["corr"]))
    return {"td": d["td"] + c["td_extra"], "kp": d["kp"] * c["kp"], "kv": d["kv"] * c["kv"], "vcap": d["vcap"],
            "amax": d["amax"] * c["ceiling"], "dw": d["dw"], "acc_t": np.asarray(d["acc"]) * c["ceiling"],
            "brk_t": np.asarray(d["brk"]) * c["ceiling"], "minv": np.asarray(d["minv"]) / c["inertia"],
            "g": np.asarray(d["g"]), "n_gear": d["n_gear"], "j0": d["j0"] * d["eta"],  # "j0": the torque scale η·J0
            "jq": np.asarray(law["jq"])}
