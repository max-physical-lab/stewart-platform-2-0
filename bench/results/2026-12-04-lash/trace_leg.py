"""#308 second trace: leg LEG of one boot-flip trial (evals/montecarlo draws, seed 5), every 5 ms through the warmup walk.

Per 5 ms sample (the first host tick at or after each 5 ms grid point): the host's command (the crank target the host returns for the
leg, Host.tick), the drive's servo reference (Drive.servo.r), the drive's shaft (Drive.theta) and the plant's crank (MuJoCo qpos),
all in crank degrees (the drive's reading is motor deg: /RATIO → crank deg; off = the backlash offset the plant's encoders read). Then the first sample where command, reference or
shaft differs from the plant's crank by more than HALF (11.25°, half a motor turn), and which of them starts it.

    PYTHONPATH=. uv run python bench/results/2026-12-04-lash/trace_leg.py lash=1.2 0 2
    (args: perturb, trial index, leg)
"""

from __future__ import annotations

import math
import os
import sys

import numpy as np

from evals import montecarlo as mc
from evals import scenarios
from evals.perturb import parse
from host.session import host as host_mod
from host.session import simtrial
from host.base.linkvocab import RATIO

HALF = 11.25  # deg: half a motor turn (one turn = 22.5 deg of crank)
DT = 0.005

STATE: dict = {"trial": None, "rows": []}


def _deg(x: float) -> float:
    return math.degrees(x)


def install(leg: int):
    """Wrap Trial.__post_init__ (to keep the trial) and Host.tick (to sample the command beside the drive and plant state)."""
    orig_init = simtrial.Trial.__post_init__
    orig_tick = host_mod.Host.tick
    next_t = {"t": None}

    def post_init(self):
        orig_init(self)
        STATE["trial"] = self
        m = self.machine
        print(
            f"[post_init] calib.turns {list(m.calib.turns)} recomputed {list(m._calib().turns)} abs0[leg] {_deg(float(self.plant.drives[leg].abs0)):.3f} off[leg] {_deg(float(self.plant.off[leg])):.3f} cranks[leg] {_deg(float(self.plant.cranks()[0][leg])):.3f}",
            flush=True,
        )

    def tick(self, t, status):
        out = orig_tick(self, t, status)
        tr = STATE["trial"]
        if tr is None:
            return out
        if next_t["t"] is None or t >= next_t["t"] - 1e-9:
            if "logged_cfg" not in STATE:
                STATE["logged_cfg"] = True
                print(
                    f"[first tick t={t:.4f}] calib.turns {list(tr.machine.calib.turns)} recomputed {list(tr.machine._calib().turns)} off[leg] {_deg(float(tr.plant.off[leg])):.3f} cranks[leg] {_deg(float(tr.plant.cranks()[0][leg])):.3f}",
                    flush=True,
                )
            p = tr.plant
            dv = p.drives[leg]
            STATE["rows"].append(
                (
                    float(p.t),
                    _deg(float(out[leg])),
                    _deg(float(dv.servo.r)) / RATIO,  # drive counts motor deg: /RATIO → crank deg
                    _deg(float(dv.theta)) / RATIO,
                    _deg(float(p.d.qpos[p.a_adr[leg]])),
                    _deg(float(p.off[leg])),
                    _deg(float(dv.zero_at)) / RATIO,
                    _deg(float(dv.delta)) / RATIO,
                    _deg(float(dv.frozen)) / RATIO,
                    float(bool(dv.tripped)),
                )
            )
            next_t["t"] = (t if next_t["t"] is None else next_t["t"]) + DT
            while next_t["t"] <= t:
                next_t["t"] += DT
        return out

    simtrial.Trial.__post_init__ = post_init
    host_mod.Host.tick = tick
    return orig_init, orig_tick


def main(pert: str, index: int, leg: int) -> None:
    rng = np.random.default_rng(5)
    draws = [mc.draw(rng) for _ in range(index + 1)]
    case, ball, cam = draws[index]
    orig_init, orig_tick = install(leg)
    orig_draw = scenarios.draw_magnets
    if os.environ.get(
        "FORCE_MAGNETS"
    ):  # controlled: the lash run's magnets (evals/perturb.draw_magnets, seed) at any lash

        def forced(plant, pt, seed):
            for dv, a in zip(plant.drives, np.random.default_rng(seed).uniform(0, 2 * np.pi, 6), strict=True):
                dv.abs0 = float(a)

        scenarios.draw_magnets = forced
    try:
        m, _ = scenarios.run(case, ball, camera=cam, seed=index, perturb=parse(pert))
    finally:
        scenarios.draw_magnets = orig_draw
        simtrial.Trial.__post_init__ = orig_init
        host_mod.Host.tick = orig_tick
    rows = np.array(STATE["rows"])
    print(
        f"{pert} trial {index} leg {leg} case {case['kind']} ball {ball}: samples {len(rows)}, lost {m['lost']}, settle {m['settle']}"
    )
    print(
        "t_s          cmd_deg      ref_deg      shaft_deg    plant_deg  off_deg  d_cmd   d_ref   d_shaft  (crank deg; zero_at, delta, frozen: drive's motor deg / RATIO)"
    )
    for t, c, r, s, q, o, za, de, fz, tr in rows:
        print(
            f"{t:9.4f} {c:12.3f} {r:12.3f} {s:12.3f} {q:12.3f} {o:8.3f} {c - q:8.3f} {r - q:8.3f} {s - q:8.3f} zero_at {za:10.3f} delta {de:10.3f} frozen {fz:10.3f} tripped {tr:.0f}"
        )
    for name, col in (("cmd", 1), ("ref", 2), ("shaft", 3)):  # (crank deg: the drive's motor deg / RATIO)
        bad = np.flatnonzero(np.abs(rows[:, col] - rows[:, 4]) > HALF)
        if bad.size:
            i = bad[0]
            print(
                f"first {name} disagrees with plant by more than {HALF} deg at t={rows[i, 0]:.4f} s (sample {i}): {rows[i, col] - rows[i, 4]:+.3f} deg"
            )
        else:
            print(f"{name} never disagrees with plant by more than {HALF} deg")


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]), int(sys.argv[3]))
