"""Steps 1-2: the wiring and CAN check, and the H5 power-off back-drive test (docs/bringup.md §1, §1.1, §9 H5).

`poll_can` (host/calrun/canpoll.py) is written against the Machine protocol (host/machine/machine.py), so the real machine's object goes in where the
simulated one does. `record_*` are the `--sim` recordings; `analyse_*` read the files either way.
"""

from __future__ import annotations

import json
from typing import Any

import numpy as np

from core import durable
from host.cal.calfile import Outcome
from host.cal.bringup_steps import H5_PASS, H5_REPEATS
from host.calrun.canpoll import STILL_DEG, poll_can
from .ctx import Ctx
from core.profile import smoothstep
from host.base.rate import HOST_HZ
from host.emu.cmachine import CMachine
from host.safety.powerrules import REST

WINDOW_DEG = 11.25  # half a motor turn through the 16:1 stage: where the landing must stay (bringup.md §1.1)
H5_WARN, H5_FELL = (
    0.5 * WINDOW_DEG,
    2.0,
)  # deg of spread: half the window; deg fallen (H5_PASS: host/cal/bringup_steps.py)

RECIPE_CAN = (
    "Boot the machine with the supply on, plate on its blocks, then (with `m` the real Machine, host/machine/realmachine.py):\n"
    "  from host.calrun.canpoll import poll_can; import time, json\n"
    "  json.dump(poll_can(m, time.sleep, tec=…, rec=…, addresses=[…6 CAN ids…], firmware='…'), open('<dir>/runs/can.json','w'))\n"
    "(TEC/REC from the G474's CAN peripheral; one unanswered request per drive: lessons-from-1.0 A)"
)
RECIPE_H5 = (
    "H5, plate at home, drives enabled: move to home, record 0x35->crank deg of all six, cut the drives' power (`release`),\n"
    "wait until the plate rests, record the six again; 10 repeats (vary the start pose a little). Write\n"
    '  <dir>/runs/h5.json = {"home_deg": [[6]x10], "landing_deg": [[6]x10], "creep_deg_per_h": null | [6]}\n'
    "Hand on the supply."
)


def cold(zero=None, ball=None):
    """(plant, host, runner, landing cranks): an unpowered machine that fell onto its stops, its G474 (the C firmware: host/emu/
    cmachine.py) booted cold by CONFIG, the homing turns of where it landed (`zero`: the encoders' zero error, crank rad, hidden
    from the host: the magnets moved by it; the rest of the magnets' error, known, is none here: the host's cal stays 0;
    `ball`: a plant with a ball in it, which a camera's sight line needs)."""
    from plant.plant import Plant  # lazy: defers coal/mujoco/numba/scipy
    from host.session.host import Host  # lazy: defers numba
    from host.session.runner import Runner  # lazy: defers numba

    p = Plant(ball, powered=False)
    p.advance(1.5)
    land = p.cranks()[0] - p.q0
    m = CMachine(plant=p, booted=False)
    if zero is not None:
        m.set_zero(zero)
    host = Host(p.rig, HOST_HZ)
    return p, host, Runner(host, m.configure()), land


def record_can(ctx: Ctx) -> None:
    p, host, run, _ = cold(ctx.world.zero)
    run.advance(p.t + 0.05)
    poll = poll_can(run.machine, lambda dt: run.advance(p.t + dt))
    addr = list(range(1, 7))
    durable.replace_file(
        ctx.path("can.json"),
        json.dumps(
            {
                **poll,
                "tec": 0,
                "rec": 0,
                "addresses": addr,
                "firmware": "simulated G474 (the C firmware, host/emu/cmachine.py)",
            }
        ).encode(),
    )


def analyse_can(ctx: Ctx) -> Outcome:
    d = json.loads(ctx.need("can.json", RECIPE_CAN).read_text())
    o, polls = Outcome(runs=["runs/can.json"]), d["polls"]
    last = polls[-1]
    q = np.degrees(np.array([x["q"] for x in polls]))
    o.check("firmware state", last["state"], "off or on", last["state"] in ("off", "on"))
    o.check("fault", str(last["fault"]), "none", last["fault"] is None)
    o.check("drives tripped", sum(x == "tripped" for x in last["drives"]), "== 0", "tripped" not in last["drives"])
    o.check(
        "six reads present",
        int(np.isfinite(last["t"]).sum()),
        "== 6",
        bool(np.isfinite(last["t"]).all() and np.isfinite(last["q"]).all()),
    )
    o.under("encoder repeat over the poll (deg)", float(np.ptp(q, axis=0).max()) if len(polls) > 1 else 0.0, STILL_DEG)
    ids = d.get("addresses") or []
    o.check("six distinct drive addresses", len(set(ids)), "== 6", len(set(ids)) == 6)
    for k in ("tec", "rec"):
        v = d.get(k)
        if v is None:
            o.check(
                f"bus {k.upper()}", "not reported", "== 0", True, warn=True, note="read it off the G474 CAN peripheral"
            )
        else:
            o.check(f"bus {k.upper()}", v, "== 0", v == 0)
    o.values = {"state": last["state"], "q_deg": q[-1].tolist(), "firmware": d.get("firmware")}
    o.sections = {
        "can": {
            "addresses": ids,
            "firmware": d.get("firmware"),
            "tec": d.get("tec"),
            "rec": d.get("rec"),
            "landing_q_deg": q[-1].tolist(),
        }
    }
    o.next = [
        "Next: h5 (the power-off back-drive test, hand on the supply). The CAN address <-> leg mapping is still the user's: legmap reports it."
    ]
    return o


def record_h5(ctx: Ctx) -> None:
    from host.session.host import Follow  # lazy: defers numba

    from host.cal.calibrate import HOME  # lazy: defers numba

    p, host, run, _ = cold(ctx.world.zero)
    machine: Any = run.machine  # the C machine (power), not only Runner's Stepped
    run.advance(p.t + 0.1)
    rng = np.random.default_rng([ctx.truth.seed if ctx.truth else 0, 51])
    home, landed = [], []
    for _ in range(H5_REPEATS):
        machine.power("enable")
        by = p.t + 10.0
        while machine.status().state != "on":  # (the board's check stroke first: firmware/g474/core/fw_prove.c)
            if p.t > by:
                raise RuntimeError(f"h5: the drives did not come on in 10 s: {machine.status()}")
            run.advance(p.t + 0.05)
        run.advance(p.t + 0.1)  # (the host's tick that hears `on` puts a Hold in place of its mode)
        start = host.setpoint.copy()
        target = (
            HOME + np.r_[rng.uniform(-3, 3, 2), rng.uniform(-2, 2), rng.uniform(-0.5, 0.5, 2), 0.0]
        )  # a repeat of "home" to a few mm
        host.mode = Follow(lambda s, a=start, b=target: a + (b - a) * smoothstep(s / 1.5), 1.5)
        run.advance(p.t + 2.2)
        home.append(np.degrees(run.machine.status().q))
        machine.power("release")
        run.advance(p.t + 1.8)
        for _ in range(40):  # until it has come to rest on the blocks (an enable is refused while it moves)
            if np.abs(p.cranks()[1]).max() < 0.5 * REST:  # (the plant's: the --sim recording waits as a person would)
                break
            run.advance(p.t + 0.25)
        landed.append(np.degrees(run.machine.status().q))
    durable.replace_file(
        ctx.path("h5.json"),
        json.dumps(
            {"home_deg": np.array(home).tolist(), "landing_deg": np.array(landed).tolist(), "creep_deg_per_h": None}
        ).encode(),
    )


def analyse_h5(ctx: Ctx) -> Outcome:
    d = json.loads(ctx.need("h5.json", RECIPE_H5).read_text())
    home, land = np.array(d["home_deg"]), np.array(d["landing_deg"])
    o = Outcome(runs=["runs/h5.json"])
    spread = float(np.ptp(land, axis=0).max())
    fell = float(np.abs(land - home).max(1).mean())
    o.check("repeats", len(land), f">= {H5_REPEATS}", len(land) >= H5_REPEATS)
    o.check(
        "plate fell to the blocks (deg of crank, mean)",
        fell,
        f">= {H5_FELL}",
        fell >= H5_FELL,
        note="it did not fall: back-drive holds it up -> homing B/D/E (the user's call), not A",
    )
    o.under(
        "landing spread, worst leg (deg)",
        spread,
        H5_PASS,
        warn_at=H5_WARN,
        note=f"the window is +-{WINDOW_DEG:g} deg; above half of it the blocks are not repeatable enough for A",
    )
    creep = d.get("creep_deg_per_h")
    if creep is not None:
        o.under("creep unpowered (deg/h)", float(np.abs(creep).max()), 1.0, note="decides B only if it did not fall")
    o.values = {"spread_deg": spread, "fell_deg": fell, "landing_mean_deg": land.mean(0).tolist()}
    o.sections = {
        "homing": {
            "option": "A+C",
            "landing_deg": land.mean(0).tolist(),
            "landing_spread_deg": spread,
            "h5": {"repeats": len(land), "fell_deg": fell, "creep_deg_per_h": creep},
            "backdrive_nm": None,
        }
    }
    o.next = [
        "The sim's released crank is held by the gearbox's dry friction (hw/params.py HOLD, a lower bound from REAL e5-1205b, #297).",
        "Next: legmap (marker camera on, plate at home; others held, <= 1 A, +-3 deg).",
    ]
    return o
