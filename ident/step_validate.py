"""Step 12: the sim-vs-real validation suite (docs/bringup.md §6): the machine's scripts, Balance cases and hold-out tap against the
sim refit from this bring-up's own numbers (calibration JSON: the drive, the latency, the camera), every metric inside `suite.TOL`.
`runs/` is the dossier of ident/dossier.py: servo.npz, tap.npz, latency.npz are the earlier steps' files; this step adds the rest.
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import numpy as np

from core import durable
from host.rules.applied import Applied
from host.cal.calfile import Outcome
from host.cal.calibrate import Cal
from .ctx import Ctx
from .dossier import BALANCE, HOLDOUT, SCRIPTS, Dossier
from host.cal.calfile import NeedsData

RECIPE = (
    "With the host trimmed by calibration.json (Cal in force) and the plate level: record into <dir>/runs/ (the dossier of ident/dossier.py)\n"
    "  script_{{heave,tilt,sway,fast,ring}}.npz  host/session/scenarios.py streams about home (ring: suite.EXTRA), marker camera on: Recorder + Run.save\n"
    "  balance_{{offset,offset2,level}}.npz       a ball let go at (60,-40), (-40,30), (0,0) mm: t, est_pos, cmd of the host's Balance for 3 s\n"
    "  tap2.npz                                 the hammer tap 25 mm right, 15 mm back of the centre (ident/dossier.py HOLDOUT, ~60 % of the centre tap)\n"
    "Run each case 3x: a tolerance below 3 sigma of the machine's own repeat is not a test (bringup §6). missing: {m}"
)


def vjob(a) -> Any:
    from .record import job  # lazy: defers coal/cv2/mujoco/numba/scipy

    return job(a)


def record_validate(ctx: Ctx) -> None:
    w, z = ctx.world, ctx.zero
    jobs = [("tap2", "tap2", w, z)] + [("script", n, w, z) for n in SCRIPTS] + [("balance", n, w, z) for n in BALANCE]
    d = Dossier(ctx.runs)
    for (kind, name, _, _), res in zip(jobs, ctx.pool.map(vjob, jobs), strict=True):
        if kind == "balance":
            d.put_balance(name, res)
        else:
            d.put_run(name if kind == "tap2" else f"script_{name}", res)


def refit_run(a) -> Any:
    """The refit sim through the same scripts and cases (top level: a spawn pool takes it)."""
    from .record import job  # lazy: defers coal/cv2/mujoco/numba/scipy

    return job(a)


def analyse_validate(ctx: Ctx) -> Outcome:
    from . import validate as V  # lazy: defers cv2/numba/scipy

    d = Dossier(ctx.runs)
    miss = [
        n
        for n in [f"script_{s}.npz" for s in SCRIPTS]
        + [f"balance_{b}.npz" for b in BALANCE]
        + ["tap2.npz", "servo.npz", "latency.npz"]
        if not ctx.path(n).exists()
    ]
    if miss:
        raise NeedsData(RECIPE.format(m=", ".join(miss)))
    o = Outcome(runs=[f"runs/{n}" for n in sorted(p.name for p in ctx.runs.glob("*.npz"))])
    ap = Applied.load(ctx.cal)
    sv, lat = ctx.cal.get("servo"), ctx.cal.get("latency")
    if sv is None or lat is None:
        raise NeedsData("validate fits its refit machine from the servo and latency steps: run them (passing) first")
    est = {"kp": sv["kp"], "kv": sv["kv"], "td_fit": sv["td_fit"], "j0": sv["j0"], "tau": lat["tau"]}
    cal = Cal(
        np.asarray(ctx.cal.get("zero")),
        np.asarray(ctx.cal.get("zero_cov")),
        ctx.cal.get("vision_zero", {}).get("stills", 0),
    )
    d.put_cal(cal)  # (the dossier's cal JSON: what the host trimmed by)
    from .sim import tap_trace, world_of  # lazy: defers coal/mujoco/numba/scipy

    w = replace(world_of(ap), seed=1)
    jobs = (
        [("tap2", "tap2", w, None)]
        + [("script", n, w, None) for n in SCRIPTS]
        + [("balance", n, w, None) for n in BALANCE]
    )
    sim = Dossier(ctx.dir / "refit")
    for (kind, name, _, _), res in zip(jobs, ctx.pool.map(refit_run, jobs), strict=True):
        if kind == "balance":
            sim.put_balance(name, res)
        else:
            sim.put_run(name if kind == "tap2" else f"script_{name}", res)
    trace = tap_trace(w, **HOLDOUT)
    rep, ok = V.report(V.measure(sim, est["td_fit"], est["tau"], trace), V.measure(d, est["td_fit"], est["tau"], trace))
    n = sum(len(r) for r in rep.values())
    bad = [(c, m, v) for c, r in rep.items() for m, v in sorted(r.items()) if not v["ok"]]
    o.check("metrics inside suite.TOL", n - len(bad), f"== {n}", not bad)
    for c, m, v in bad:
        o.check(
            f"{c} {m}",
            f"sim {v['sim']:.3f} vs machine {v['real']:.3f}",
            f"tol {v['tol']:.3f}",
            False,
            note="points at: " + V.POINTS_AT.get(m, "?"),
        )
    o.values = {"n": n, "failed": [f"{c}:{m}" for c, m, _ in bad], "report": rep}
    o.sections = {"validation": {"ok": ok, "metrics": n, "failed": [f"{c}:{m}" for c, m, _ in bad]}}
    o.next = (
        [
            "The sim is refit and validated against this machine: RL (phase 3) may train on `world_of(ap)` with the randomization of §7."
        ]
        if ok
        else [
            "A metric is outside its tolerance: the step it points at is redone, then validate again. Do not train on this sim."
        ]
    )
    durable.replace_file(ctx.dir / "validation_report.json", json.dumps(rep, default=float, indent=1).encode())
    return o
