"""Steps 5 and 9: the plate's level, tilt and the homing residual (docs/bringup.md §2), coarse at first power-on and final after the
drive, latency and camera are known. A ball held at rest by Balance says the plate is level at that setpoint
(host/cal/levelhold.py); the holds at the bases of `calibrate.PLAN` fix the six encoder zero errors (host/cal/homing.py).
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np

from core import durable
from host.cal import calibrate as C
from host.cal import levelhold as level
from host.cal.calfile import Outcome
from .ctx import Ctx
from host.cal.homing import Homing

N_HOLDS = {"level": len(C.BASES), "level-final": len(C.PLAN)}  # coarse: 7 bases (0.07 deg rms in the driver), final: all 14 (0.057)
TILT_DEG = 0.1  # the target: residual tilt 1 sigma over the test poses
GATES = {"level": (1.0, 0.25), "level-final": (0.5, 0.12)}  # (mm, deg) of plate pose, 1 sigma over the test poses: coarse, final
CRANK_SD_DEG = 0.25  # Catch's pingpong tolerance on a crank's zero (half of it, 0.125, is the aim: a warning)
RECIPE = (
    "{n} holds, one per base of host.cal.calibrate.PLAN[:{n}] (`uv run python -m ident.bringup level --plan`): move to the base, put the\n"
    "golf ball (levelhold.BALL) at the plate's centre by hand, let go, Balance for {s:.1f} s. Per hold write <dir>/runs/hold_{tag}_<k>.npz with t (s from the\n"
    "release), cmd (n x 6 setpoints), est_pos, est_vel (n x 2, the host's ball estimate) and trim (6, the host's Host.cal in force: zeros\n"
    "before the first calibration). Hand within reach of the ball; the ball is the only thing that moves the plate off its base."
)


def hold_job(a) -> dict:
    from . import sim  # lazy: defers coal/mujoco/numba/scipy

    w, k, cal = a
    log = sim.balance_at(replace(w, ball=level.BALL), C.PLAN[k], C.HOLD_S + 0.2, cal)
    return {"t": log["t"], "cmd": log["cmd"], "est_pos": log["est_pos"], "est_vel": log["est_vel"]}


def tag(step: str) -> str:
    return "coarse" if step == "level" else "final"


def record_level(ctx: Ctx, step: str) -> None:
    w, n = ctx.world, N_HOLDS[step]
    cal = ctx.zero if step == "level-final" else None  # the host trims by what the coarse pass found: the final one corrects it
    jobs = [(replace(w, seed=w.seed + 1000 * (k + 1)), k, cal) for k in range(n)]
    for k, log in enumerate(ctx.pool.map(hold_job, jobs)):
        durable.write_file(ctx.path(f"hold_{tag(step)}_{k}.npz"), lambda f, log=log: np.savez_compressed(f, **log, trim=np.zeros(6) if cal is None else cal))


def analyse_level(ctx: Ctx, step: str) -> Outcome:
    n, ik = N_HOLDS[step], ctx.ik
    t = tag(step)
    o = Outcome(runs=[f"runs/hold_{t}_{k}.npz" for k in range(n)])
    h, held, bad = Homing(ik), 0, []
    for k in range(n):
        d = np.load(ctx.need(f"hold_{t}_{k}.npz", RECIPE.format(n=n, s=C.HOLD_S + 0.2, tag=t)))
        eq = level.equilibrium(d["t"], d["cmd"], d["est_pos"], d["est_vel"])
        if eq is None:
            bad.append(k)
            continue
        trim = np.asarray(d["trim"], float)
        h.add_tilt(eq["sp"], np.zeros(2), float(np.radians(eq["sd"].max())), trim if trim.any() else None)
        held += 1
    o.check("holds with the ball held", held, f"== {n}", held == n, note=f"redo the holds at bases {bad} (the ball was not held in the window)")
    if held < 5:
        return o
    z, cov = h.solve()
    cal = C.Cal(z, cov, held)
    c = C.check(ik, cal)
    pos, rpy = GATES[step]
    sd = np.degrees(np.sqrt(np.diag(cov)))
    o.under("residual tilt, 1 sigma over the test poses (deg)", c["tilt_deg"], TILT_DEG)
    o.under("residual plate position (mm)", c["pos_mm"], pos)
    o.under("residual plate attitude (deg)", c["rpy_deg"], rpy)
    o.under(
        "crank zero sd, worst (deg)",
        float(sd.max()),
        CRANK_SD_DEG,
        warn_at=1.0,
        note="half of Catch's tolerance (0.125) is the aim; the cov is 2-3x conservative",
    )
    o.check(
        "zero error plausible (largest, deg)",
        float(np.degrees(np.abs(z)).max()),
        "<= 3.4 (2 sigma of the prior)",
        bool(np.degrees(np.abs(z)).max() <= 3.4),
        warn=True,
    )
    o.values = {**c, "zero_deg": np.degrees(z).tolist(), "sd_deg": sd.tolist(), "holds": held}
    o.sections = {"zero": z.tolist(), "zero_cov": cov.tolist(), "level": {"pass": t, "holds": held, **c, "dead_band_deg": level.FLOOR}}
    o.next = (
        ["Next: servo. Dry runs first (scale 0.25, then 0.5), check the peak motor speed; plate level, hand on the supply, 0x9D at 129 deg."]
        if step == "level"
        else ["Next: ball (golf, pingpong: >= 72 throws each, level held plate). The rolling dead band (level.FLOOR 0.03 deg) is still assumed: [open] §8 #4."]
    )
    return o
