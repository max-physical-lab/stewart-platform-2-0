"""A planned move's report (16-motion-control M2a): each leg's peak crank speed over the move, the speed ceiling, and the limit
that binds the plan (host/plan.py `binding`: the rpm ceiling or the torque share). Sampled outside plan.py (in its closure) from
the plan's own pose path, through the crank angles (Dynamics.crank_q), so it is the plan's peak, not a model of it.
"""

from __future__ import annotations

import numpy as np

from balance.servo import RPM

SAMPLES = 401  # along the move (a 50 ms move: 0.125 ms apart; the peak is a smooth min-jerk one)


def report(dyn, plan, samples: int = SAMPLES) -> dict:
    """{"peak_dps": per-leg largest crank speed (deg/s), "ceiling_dps": the rpm ceiling per leg (deg/s), "binder": {"kind":
    "rpm" | "torque", "leg", "tau"} (None for a move of no length)}. A move leaving the workspace is a ValueError."""
    ceiling = float(np.degrees(dyn.rpm_max * RPM / dyn.drive["ratio"]))
    if not plan.T > 0:
        return {"peak_dps": [0.0] * 6, "ceiling_dps": round(ceiling, 2), "binder": None}
    ts = np.linspace(0.0, plan.T, samples)
    q = []
    for t in ts:
        qq = dyn.crank_q(plan(float(t)))
        if qq is None:
            raise ValueError(f"the planned move leaves the workspace at {t:.3f} s")
        q.append(qq)
    rate = np.gradient(np.asarray(q, float), ts, axis=0)
    peak = np.degrees(np.abs(rate).max(axis=0))
    b = plan.binding
    binder = None if b is None else {"kind": "rpm" if b["kind"] == "speed" else "torque", "leg": int(b["leg"]), "tau": float(b["tau"])}
    return {"peak_dps": [round(float(x), 2) for x in peak], "ceiling_dps": round(ceiling, 2), "binder": binder}


TORQUE_HZ = 100  # the torque share is evaluated on this grid (dynamics.model per sample)


def trajectory_report(dyn, rate: float, times, poses, chatter: bool = True) -> dict:
    """report's shape for a sampled path (a script's trajectory at the host tick, certified in the worker). Per-leg peak crank speed from the
    samples; binder: "rpm" where a leg's speed reaches the ceiling, else "torque" where the plan's torque share (host/plan.py budget: the
    motor acceleration of M·q̈ + h + g and the chatter, against min(a_max, p_max/(N·|q̇|))) is highest, on a TORQUE_HZ grid; `util` is that
    share, always (1 = the plan's bound). A path leaving the workspace is a ValueError."""
    from .plan import budget  # noqa: PLC0415 — the planner's budget (plan.py: read, not changed)

    times = np.asarray(times, float)
    ceiling = dyn.rpm_max * RPM / dyn.drive["ratio"]  # rad/s, per leg
    q = []
    for t, pose in zip(times, poses, strict=True):
        qq = dyn.crank_q(pose)
        if qq is None:
            raise ValueError(f"the trajectory leaves the workspace at {t:.3f} s")
        q.append(qq)
    if len(times) < 2:
        return {"peak_dps": [0.0] * 6, "ceiling_dps": round(float(np.degrees(ceiling)), 2), "binder": None, "util": 0.0}
    qd = np.gradient(np.asarray(q, float), times, axis=0)
    peak = np.abs(qd).max(axis=0)
    out = {"peak_dps": [round(float(x), 2) for x in np.degrees(peak)], "ceiling_dps": round(float(np.degrees(ceiling)), 2),
           "binder": None, "util": 0.0}
    B = budget(dyn, rate)
    step = max(1, round(rate / TORQUE_HZ))
    idx = np.arange(0, len(times), step)
    qdd = np.gradient(qd[idx], times[idx], axis=0)
    best = (0.0, 0, 0)  # (util, leg, sample)
    for j, k in enumerate(idx):
        m = dyn.model(poses[k], qd[k])
        tau = m["M"] @ qdd[j] + m["h"] + m["g"]
        w = np.abs(qd[k])
        # twin of plan.py's torque constraint; extract on the next stamp day (X59)
        util = (B.per_torque * np.abs(tau) + (B.chatter * w if chatter else 0.0)) / np.minimum(B.a_max, B.p_max / np.maximum(B.ratio * w, 1e-9))
        i = int(np.argmax(util))
        if util[i] > best[0]:
            best = (float(util[i]), i, int(k))
    out["util"] = round(best[0], 3)  # the torque share, always (rpm-bound or not: it is the path's, 1 = the plan's bound)
    at_cap = np.argwhere(np.abs(qd) >= ceiling * (1 - 1e-3))
    if len(at_cap):
        k, leg = max(at_cap.tolist(), key=lambda kl: abs(qd[kl[0], kl[1]]))
        out["binder"] = {"kind": "rpm", "leg": int(leg), "tau": float(times[k] / (times[-1] or 1.0))}
    elif best[0] > 0:
        out["binder"] = {"kind": "torque", "leg": best[1], "tau": float(times[best[2]] / (times[-1] or 1.0))}
    return out



def admissible_decel(dyn, rate: float, pose, qdot, chatter: bool = False) -> np.ndarray:
    """rad/s² per leg: the largest deceleration against its own crank speed `qdot` (rad/s) that the torque budget allows at `pose`:
    per_torque·|τ_i| ≤ min(a_max, p_max/(N·|q̇_i|)) − chatter·|q̇_i|, τ = M q̈ + h + g (host/plan.py budget). The braking q̈ is taken on the
    diagonal (M_ii; the coupling is what trajectory_report checks), the worst sign of h + g.
    `chatter` (default off): the chatter term is excluded, because it is the model's own and unverified (doc 16 §7.2, (d)). Turn it on
    when the FW-next 0x39 data verifies it."""
    from .plan import budget  # noqa: PLC0415 — the planner's budget (plan.py: read, not changed)

    B = budget(dyn, rate)
    m = dyn.model(np.asarray(pose, float), np.asarray(qdot, float))
    w = np.abs(np.asarray(qdot, float))
    cap = np.minimum(B.a_max, B.p_max / np.maximum(B.ratio * w, 1e-9))
    if chatter:
        cap = cap - B.chatter * w
    room = cap / B.per_torque  # the torque (crank N·m) left for the inertia and gravity
    return np.maximum((room - np.abs(m["h"] + m["g"])) / np.diag(m["M"]), 0.0)


SMOOTH = "torque (smooth; chatter excluded, unverified)"  # the bound recorded while the chatter term is off (doc 16 §7.2)
NO_SMOOTH_ROOM = "torque: no smooth room (inertia + gravity exceed a_max), amax used"


def ease_for_path(dyn, rate: float, th_deg, dth_deg, amax_crank_rad: float, chatter: bool = False) -> tuple[float, str]:
    """(ease s, the bound that set it): a pause or a resume changes each leg's crank speed at peak/ease, which must stay within what the
    drive can decelerate at that pose: min(amax, the torque budget's admissible deceleration at the pose). th_deg (K×6) are the path's
    crank readings (the rig's θ, deg) at K samples, dth_deg their speeds (deg per s of path). The worst sample and leg set the ease, and the
    bound there is the tighter one. The torque budget is the smooth part only (inertia + gravity) unless `chatter` is on: the chatter term is
    the model's own and unverified (doc 16 §7.2). Where the smooth part leaves no room at all, amax is used and the bound says so."""
    from host.crankrig.crankmap import th_q  # noqa: PLC0415 — the rig's crank convention (pure)

    th_deg, dth_deg = np.asarray(th_deg, float), np.asarray(dth_deg, float)
    ease, bound, guess = 0.0, "amax", np.zeros(6)
    for k in range(len(th_deg)):
        q = np.radians([th_q(i, th_deg[k, i]) for i in range(6)])
        guess = dyn.ik.forward(q, guess=guess if k else np.array([0, 0, 32.5, 0, 0, 0.0]), chord=False)
        qdot = np.radians(dth_deg[k])
        a_t = admissible_decel(dyn, rate, guess, qdot, chatter=chatter)
        moving = np.abs(qdot) > 1e-9
        no_room = moving & (a_t <= 0)
        a_eff = np.minimum(amax_crank_rad, np.where(a_t > 0, a_t, np.inf))
        e = np.where(moving, np.abs(qdot) / np.where(moving, a_eff, 1.0), 0.0)
        i = int(np.argmax(e))
        if e[i] > ease:
            if no_room[i]:  # the smooth part leaves this leg no room: amax there, and the bound says why
                ease, bound = float(e[i]), NO_SMOOTH_ROOM
            else:
                ease = float(e[i])
                bound = "amax" if amax_crank_rad <= a_t[i] else (SMOOTH if not chatter else "torque")
    return max(ease, 1e-4), bound
