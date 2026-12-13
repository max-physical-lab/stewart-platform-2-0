"""The simulated machine, run through the whole procedure and left as a Dossier (ident/dossier.py): what the real
machine's logs would be, from a machine with a hidden truth (docs/bringup.md §6). The only module besides ident/sim.py
that runs the sim stack; jobs are top-level functions so a process pool (spawn) can take them."""

from __future__ import annotations

from dataclasses import replace

from host.cal import calibrate as C
from .dossier import BALANCE, BALANCE_S, HOLDOUT, SCRIPTS, Dossier
from .sim import World
from host.cal import levelhold as level
from host.rules import excite as stream


def job(a):
    kind, name, w, cal = a

    from . import sim, suite  # lazy: defers coal/cv2/mujoco/numba/scipy
    from host.sense.marker import MARKS  # lazy: defers cv2/numba

    if kind == "hold":
        log = sim.balance_at(replace(w, ball=level.BALL), C.PLAN[name], C.HOLD_S + 0.2)
        return level.equilibrium(log["t"], log["cmd"], log["est_pos"], log["est_vel"])
    if kind == "servo":
        return sim.stream(w, stream.excite, stream.T_END + 0.5, cal)
    if kind == "latency":
        return sim.shake(w, 5.0, None, cal)[0]
    if kind == "script":
        pose_of_t, T = suite.scripted(name)
        return sim.stream_marked(w, pose_of_t, T, MARKS, cal)[0]
    if kind == "tap":
        return sim.tap(w, cal)
    if kind == "tap2":
        return sim.tap(w, cal, **HOLDOUT)
    if kind == "balance":
        return sim.balance_at(w, C.HOME, BALANCE_S, cal, BALANCE[name])
    raise ValueError(kind)


def calibrate(w: World, ik, pool, holds: int = len(C.PLAN)) -> C.Cal:
    """Step 2 on the machine `w`: the first `holds` of the default plan (`calibrate.PLAN`, 14: the seven bases twice), each
    its own run of the sim (a seed per hold: a repeated base is a fresh reading, not the same one), solved."""
    eqs = list(pool.map(job, [("hold", k, replace(w, seed=w.seed + 1000 * (k + 1)), None) for k in range(holds)]))
    if any(e is None for e in eqs):
        raise RuntimeError("a ball was not held")
    return C.solve(ik, eqs)


def record(w: World, out, pool, ik, cal: C.Cal | None = None, calibrated: bool = True, holds: int = len(C.PLAN)) -> Dossier:
    """Machine `w` through steps 2–6 into the directory `out`. `calibrated`: run step 2 first and let the host trim by it
    (else `cal`, or none: a machine not told its zero error)."""
    d = Dossier(out)
    cal = calibrate(w, ik, pool, holds) if calibrated and cal is None else cal
    cz = None if cal is None else cal.zero
    d.put_cal(cal)
    jobs = (
        [("servo", "servo", w, cz), ("latency", "latency", w, cz), ("tap", "tap", w, cz), ("tap2", "tap2", w, cz)]
        + [("script", n, w, cz) for n in SCRIPTS]
        + [("balance", n, w, cz) for n in BALANCE]
    )
    for (kind, name, _, _), res in zip(jobs, pool.map(job, jobs), strict=True):
        if kind == "balance":
            d.put_balance(name, res)
        else:
            d.put_run(name if kind in ("servo", "latency", "tap", "tap2") else f"script_{name}", res)
    return d
