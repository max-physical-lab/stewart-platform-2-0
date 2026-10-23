"""G0 (a): the full machine's impacts (balance/plant.py, multi-rate, the ball's contact as built: CONTACT_W, the Hertz
stiffening and sub-steps of balance/hit.py), one run per (ball, plate), the cases in slots.

The host follows a pose (host/host.py Follow, the wired machine as rl/fidelity.py records it): home, tilted (pitch
−θ), or, for "down", a z profile per slot that reaches 0.3 m/s (quintic ramps of RAMP, held HOLD, back up after).
In each slot the ball is released GAP0 above the plate along its normal (rl/impacts.py), at the slot's RELEASE, with
the case's world velocity and spin; every plant step (1e-4 s) of the impact is a row of `ball_state`. Each case keeps
the pre-contact state (the ball relative to the plate, the plate's pose and velocity) for the reduced models
(rl/impactrl.py) to start from the same instant.

    sh tools/lane.sh -m 1 8 uv run python -m rl.impactfull -j 8 -o design/out/rl/g0/full.json
"""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import mujoco
import numpy as np

from .impacts import GAP0, PLATES, Case, as_dict, cases, metrics

APPROACH, SETTLE, SLOT = 1.0, 0.6, 0.4  # s
RAMP, HOLD = 0.03, 0.04  # s: "down"'s ramp to 0.3 m/s and its hold
DOWN_AT = 0.1  # s into the slot the ramp starts
RELEASE = DOWN_AT + RAMP + 0.012  # s into the slot: the plate at speed (its lag behind the setpoint ~10 ms)
WATCH = 0.03  # s after release


def _smooth(s):
    s = np.clip(s, 0.0, 1.0)
    return s ** 3 * (10 - 15 * s + 6 * s * s)


def down_offset(tau: float, v: float) -> float:
    """mm below the slot's start at slot time tau: a quintic speed ramp to v (m/s), held, ramped off, then home."""
    a, c = DOWN_AT, DOWN_AT + RAMP + HOLD
    ts = np.linspace(0.0, SLOT, 4001)
    sp = v * (_smooth((ts - a) / RAMP) - _smooth((ts - c) / RAMP))
    z = np.concatenate([[0.0], np.cumsum(0.5 * (sp[1:] + sp[:-1]) * np.diff(ts))]) * 1e3
    back = c + RAMP + 0.02
    z = np.where(ts > back, z[np.searchsorted(ts, back)] * (1 - _smooth((ts - back) / (SLOT - back - 0.02))), z)
    return float(np.interp(tau, ts, z))


def run(ball: str, plate: str, todo: list[dict], seed: int = 0) -> list[dict]:
    from balance.plant import MM, Plant
    from host.host import Follow, Host
    from host.machine import machine_clocks, wired
    from host.rate import RATE
    from host.runner import Runner

    rng = np.random.default_rng(seed)
    clocks, tim = machine_clocks(rng)
    p = Plant(ball, clocks=clocks, abs0=rng.uniform(0, 2 * np.pi, 6))
    machine, link = wired(p, tim, rng)
    base = np.asarray(p.home, float)
    tilt, vdown = PLATES[plate]
    target = base + np.array([0, 0, 0, 0, -tilt, 0])
    t_on = APPROACH + SETTLE

    def f(t: float) -> np.ndarray:
        if t < APPROACH:
            return base + (target - base) * _smooth(t / APPROACH)
        if vdown and t >= t_on:
            return target - np.array([0, 0, down_offset((t - t_on) % SLOT, vdown), 0, 0, 0])
        return target

    host = Host(p.rig, RATE)
    host.mode = Follow(f)
    rn = Runner(host, machine, link=link)
    while p.t < t_on:
        rn.step()
    assert p.ball is not None
    r = p.ball.radius
    out = []
    for i, c in enumerate(todo):
        cs = Case(**c)
        t_rel = t_on + i * SLOT + RELEASE
        while p.t < t_rel:
            rn.step()
        R, x = p.plate_frame()
        nrm = R[:, 2]
        world = R @ np.array([0, 0, p.plate_top * MM]) + x + nrm * (r + GAP0)
        p.release_ball(world / MM, np.array([cs.vh, 0.0, -cs.vz]) / MM, cs.spin())
        rows, pre = [], None
        while p.t < t_rel + WATCH:
            s = p.ball_state()
            if pre is None:
                pv = np.zeros(6)
                vw = p.view()
                mujoco.mj_objectVelocity(p.m, vw, mujoco.mjtObj.mjOBJ_XBODY, p.m.body("plate").id, pv, 0)
                Rp, xp = p.plate_frame()
                pre = {"R": Rp.tolist(), "x": xp.tolist(), "pose": p.pose().tolist(), "vplate": pv.tolist()}
            Rn, _ = p.plate_frame()
            rows.append([p.t, s["pos"][2] * MM, *(s["vel"] * MM), *s["spin"], *(Rn.T @ p.m.opt.gravity)])
            rn.step()
        p.park_ball()
        assert pre is not None
        a = np.array(rows)
        m = metrics(a[:, 0], a[:, 1], a[:, 2:5], a[:, 5:8], a[:, 8:11], r)
        i0 = int(np.argmax(a[:, 1] < 0)) if (a[:, 1] < 0).any() else 0
        k = max(0, i0 - 1)
        out.append({"case": c, "m": m, "state0": {**pre, "t_pre": float(a[k, 0] - a[0, 0]), "row_pre": a[k].tolist()},
                    "rows": a.tolist()})
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("-j", type=int, default=8)
    ap.add_argument("--balls", nargs="+", default=["golf", "pingpong"])
    ap.add_argument("--plates", nargs="+", default=list(PLATES))
    ap.add_argument("-o", type=Path, default=Path("design/out/rl/g0/full.json"))
    a = ap.parse_args(argv)
    groups = {}
    for c in cases(tuple(a.balls), tuple(a.plates)):
        groups.setdefault((c.ball, c.plate), []).append(as_dict(c))
    with ProcessPoolExecutor(a.j) as ex:
        futs = {k: ex.submit(run, k[0], k[1], v) for k, v in groups.items()}
        res = [r for k in groups for r in futs[k].result()]
    a.o.parent.mkdir(parents=True, exist_ok=True)
    a.o.write_text(json.dumps(res))
    for r in res:
        m = r["m"]
        print(Case(**r["case"]).key, {k: round(v, 3) for k, v in m.items()}, flush=True)


if __name__ == "__main__":
    main()
