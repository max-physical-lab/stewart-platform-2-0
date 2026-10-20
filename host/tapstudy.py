"""Hammer taps on the held plate (host/disturb.py's Tap and Twist), at a pose
of Stream-hold: the response sampled every SAMPLE s, against an undisturbed
run of the same pose and seed (the session is deterministic), so a tap's
deviation is its alone (host/trial.py's method, at any pose of the space).

    hold(off, seed)              a Stream session holding home + off (mm, deg), at rest by t0
    reference(off, seed, T)      the undisturbed pose and cranks at the samples (T s from t0)
    tap(off, dist, seed, ref)    one disturbance's trace and metrics

A trace row: t (s from the tap), deviation (6: mm, deg), crank deviation from
the reference (6, mrad, crank side), drive following error (6, mrad, crank
side: 0x39's shaft less its reference over the ratio), the drives' peak torque
share since the last row (6), the applied force (3 N) and torque (3 N·m) as
means over the row, the deepest part-to-part contact (mm, < 0: none, the
plant's contact proxies; the ball's and the puck's left out).

Metrics: host/response.py's (peak, settle, load, fault, in the space) and
the trace's: per-axis peaks, peak crank deviation and following error, the
time any drive spent saturated, the tripped legs, the deepest contact and its
pair, the residual (mean deviation over the last RESID s: a leg that gave way
and stayed, or a jump to another assembly), the impulse actually applied.
"""

from __future__ import annotations

from typing import Any

import numpy as np


from . import trial as T
from .response import Response

SAMPLE = T.SAMPLE  # s
SETTLE_S, STILL, TRAVEL = 1.0, 0.3, 15.0  # s: the plate at rest after its setpoint stopped (hold)
RESID = 0.2  # s: the residual's window at the end of the trace
SKIP = ("ball", "puck", "floor", "weight")  # geoms whose contacts are not the machine's own


def hold(off, seed: int) -> Any:
    """A Stream session holding home + off, at rest: when off is not zero, streamed there and run until the
    host's setpoint has not moved for STILL s (it reached the target or the wall stopped it; at most
    TRAVEL s), then SETTLE_S more."""
    s: Any = T.session("stream", seed)
    off = np.asarray(off, float)
    if np.any(off):
        s._apply({"type": "stream", "pose": (s.plant.home + off).tolist()})
        last, still, t0 = s.host.setpoint.copy(), 0.0, s.plant.t
        while still < STILL and s.plant.t - t0 < TRAVEL:
            T._run(s, 0.05)
            now = s.host.setpoint.copy()
            still = still + 0.05 if np.abs(now - last).max() < 1e-6 else 0.0
            last = now
        T._run(s, SETTLE_S)
    return s


def _cranks(s: Any) -> np.ndarray:
    return s.plant.cranks()[0]


def _ferr(s: Any) -> np.ndarray:
    p = s.plant
    return np.array([dv.read_err() for dv in p.drives]) / p.ratio


def reference(off, seed: int, horizon: float) -> dict:
    """{pose n×6, q n×6 (rad), target (the host's setpoint), at (the reached pose)}."""
    s = hold(off, seed)
    t0, poses, qs = s.plant.t, [], []
    for i in range(int(round(horizon / SAMPLE)) + 1):
        T._run(s, t0 + i * SAMPLE - s.plant.t)
        poses.append(s.plant.pose())
        qs.append(_cranks(s))
    out = {"pose": np.array(poses), "q": np.array(qs), "target": s.host.setpoint.copy(), "at": poses[0].copy(),
           "home": s.plant.home.copy()}
    s.stop()
    return out


def _skip_ids(m) -> set:
    return {g for g in range(m.ngeom) if any(k in m.geom(g).name for k in SKIP)}


def _contact(p, skip: set) -> tuple[float, tuple | None]:
    """The deepest contact of the machine's own parts now (mm of penetration, its geom pair)."""
    d, worst, pair = p.d, 0.0, None
    for k in range(d.ncon):
        c = d.contact[k]
        if c.geom1 in skip or c.geom2 in skip or c.dist >= 0:
            continue
        if -c.dist > worst:
            worst, pair = -c.dist, (int(c.geom1), int(c.geom2))
    return worst * 1e3, pair


def tap(off, dist: dict, seed: int, ref: dict, trace: bool = True) -> dict:
    """The response to `dist` (a disturb command's fields) at home + off."""
    s = hold(off, seed)
    p, t0 = s.plant, s.plant.t
    from . import disturb  # noqa: PLC0415 — after the session: its Disturber, its Space
    d = disturb.of(s)
    ev = d.start({"type": "sim", "action": "disturb", **dist}, s.rng, None)
    r: Response = ev["response"]
    check = (lambda q: disturb.nominal(d.space, q)) if d.space is not None else None
    skip, rows, t_last = _skip_ids(p.m), [], p.t
    deep, deep_pair, sat, tripped, imp = 0.0, None, 0.0, set(), np.zeros(6)
    p.ext.read()
    for i in range(1, len(ref["pose"])):
        T._run(s, t0 + i * SAMPLE - p.t)
        pose, m = p.pose(), p.ext.read()
        dev = pose - ref["pose"][i]
        st = s.runner.machine.status()
        load = s.runner.machine.take_load()
        r.sample(p.t, dev, float(load.max()), st.fault, None, pose, check)
        pen, pair = _contact(p, skip)
        if pen > deep:
            deep, deep_pair = pen, pair
        if load.max() >= 0.999:
            sat += p.t - t_last
        tripped |= {k for k, x in enumerate(st.drives) if x == "tripped"}
        span, t_last = p.t - t_last, p.t
        imp += np.concatenate([m["impulse"], m["angular"]])
        rows.append([p.t - t0, *dev, *(1e3 * (_cranks(s) - ref["q"][i])), *(1e3 * _ferr(s)), *load,
                     *(m["impulse"] / span), *(m["angular"] / span), pen if pen > 0 else -1.0])
        if r.done and i * SAMPLE > 1.0:
            break
    s.stop()
    tr = np.array(rows)
    names = None if deep_pair is None else [p.m.geom(g).name for g in deep_pair]
    k = max(1, int(round(RESID / SAMPLE)))
    met = {**r.metrics(), "peakAxis": np.abs(tr[:, 1:7]).max(0).round(4).tolist(),
           "peakCrank": float(np.abs(tr[:, 7:13]).max().round(3)), "peakFerr": float(np.abs(tr[:, 13:19]).max().round(3)),
           "satMs": round(1e3 * sat, 1), "tripped": sorted(tripped), "contactMm": round(deep, 3), "contactPair": names,
           "residual": tr[-k:, 1:7].mean(0).round(4).tolist(),
           "impulse": imp[:3].round(5).tolist(), "angular": imp[3:].round(5).tolist()}
    out = {"off": list(map(float, off)), "dist": {k: v for k, v in ev.items() if k not in ("response", "slot")},
           "metrics": met}
    if trace:
        out["trace"] = tr
    return out
