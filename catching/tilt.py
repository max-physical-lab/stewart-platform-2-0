"""The true tilt: per push azimuth, the largest certified θ with x, y, z and yaw free.

The balancer's cap (balance/envelope.py: ~11.9°) tilts about the ball's
pivot at home, x = y = 0, yaw = 0. Here every push azimuth φ (world: the
plate normal leans toward φ) gets a coordinate ascent over the offset
o = (s along φ, q across it, dz, yaw ψ) from home: θ(o) is how far a
polyline from the level pose at o tilts toward φ (rotation about the pose's
origin; (roll, pitch) = envelope.tilt(θ, φ − ψ): φ is the azimuth of
gravity's pull in the plate frame, what the ball feels (the world normal's
azimuth differs by 0.6° at 12°, 7.6° at 40°); yaw adds ψ to it) through the machine's motion space (twin/space.py: certified, the
operational error included; a verdict is the walk's own, never earlier
walks': space/probe.py), reset before each walk (its verdict near the
boundary moves ±0.2° with its chords). The directions spread over worker
processes (coal holds the GIL), one Space each, sized by space/cores.py.
The winner is walked again at STEP_FINE (`theta`; the search's own
STEP walk is `theta_search`, ±0.2° apart by the chords); `converged` is
False when MAX_WALKS stopped the ascent first (then θ is a lower bound, as
it is where an offset sits on BOUNDS). What stopped it is the binding
constraint (`kind`: a clearance pair's class, a joint limit, reach).

Tilt rate: the crank rate cap (catching/machine.py speed_cap: SPEED_SHARE × the host's RPM_MAX)
for the rotation at home, about the pose's origin and about each ball's pivot.

Translation authority (`authority`): plate-frame accel of a rolling ball is
−a_p/(1+k) from a plate accel a_p, g·sinθ/(1+k) from a tilt: a_p ≙ sin θ = a_p/g.
But horizontal forces act at the contact, so the ball's world angular
momentum about it, m·r·v + I·ω, is unchanged by any translation: once the
plate is back at rest a rolling ball has the same plate-frame speed. Only
the tilt (gravity's torque) and the impact take momentum out; the stroke
buys room (a rest-to-rest stroke L moves the ball L/(1+k) on the plate).

    uv run python -m catching.tilt [--dirs 24] [--workers N] [-o design/out/catching]
"""

from __future__ import annotations

import argparse
import json
import math
import multiprocessing as mp
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from balance.ball import BALLS
from balance.certcap import certified
from balance.control import pivot
from balance.envelope import lean, tilt
from balance.kin import pose_rotation
from balance.plant import Plant
from space.cores import count, workers
from twin.space import Space, current_signature

from .flight import G
from .machine import assets, speed_cap

STEP, STEP_FINE, REACH = 0.5, 0.25, 40.0  # deg of θ per chord; past every tilt here
STEPS = (8.0, 4.0, 2.0)  # mm / deg of the offset's coordinate ascent
BOUNDS = np.array([[-40, 40], [-40, 40], [-30, 50], [-30, 30]], float)  # s, q, dz mm; ψ deg
MAX_WALKS = 60


def pose_at(home, phi: float, o, theta: float) -> np.ndarray:
    s, q, dz, psi = o
    c, sn = math.cos(math.radians(phi)), math.sin(math.radians(phi))
    roll, pitch = tilt(theta, phi - psi) if theta > 0 else (0.0, 0.0)
    return np.asarray(home, float) + np.array([s * c - q * sn, s * sn + q * c, dz, roll, pitch, psi])


def walk(space: Space, home, phi: float, o, step: float = STEP) -> tuple[float, dict | None]:
    """θ reached toward φ at offset o (0 if the level pose at o is not reachable) and the stop."""
    space.reset()
    w = space.segment(home)
    if w.stop:
        raise RuntimeError(f"home unreachable: {w.stop['text']}")
    w = space.segment(pose_at(home, phi, o, 0.0))
    if w.stop:
        return 0.0, w.stop
    th = np.append(np.arange(step, REACH, step), REACH)
    pw = space.certify_path([pose_at(home, phi, o, t) for t in th])
    return (REACH, None) if pw.stop is None else (lean(pw.pose), pw.stop)


def kind(stop: dict) -> str:
    """The binding constraint's class: a clearance pair's kind (leg-leg, …), else the stop type (limit, reach)."""
    return f"{stop['type']} {stop['kind']}" if "kind" in stop else stop["type"]


def ascend(space: Space, home, phi: float) -> dict:
    o, n, done = np.zeros(4), 1, True
    best, stop = walk(space, home, phi, o)
    origin = best
    for h in STEPS:
        while True:
            if n >= MAX_WALKS:
                done = False
                break
            trials = []
            for i in range(4):
                for sgn in (-1, 1):
                    t = o.copy()
                    t[i] = np.clip(t[i] + sgn * h, *BOUNDS[i])
                    if not np.array_equal(t, o):
                        trials.append((t, *walk(space, home, phi, t)))
                        n += 1
            top = max(trials, key=lambda r: r[1])
            if top[1] <= best + 0.05:
                break
            o, best, stop = top
    theta, stop = walk(space, home, phi, o, STEP_FINE)
    return {"push": phi, "theta": math.floor(theta * 100) / 100, "theta_search": best, "converged": done,
            "theta_origin": origin,
            "offset": {"s": o[0], "q": o[1], "dz": o[2], "yaw": o[3]},
            "pose": pose_at(home, phi, o, theta).round(3).tolist(), "walks": n + 1,
            "stop": stop["text"] if stop else None, "kind": kind(stop) if stop else None}


def rate(home, phi: float, c=(0.0, 0.0, 0.0)) -> float:
    """deg/s of θ toward φ at home, rotating about c (mm, the pose's frame): crank rate cap."""
    c, d = np.asarray(c, float), 1e-3

    def p(th):
        roll, pitch = tilt(th, phi) if th > 0 else (0.0, 0.0)
        return np.asarray(home, float) + np.array([*(c - pose_rotation(roll, pitch, 0) @ c), roll, pitch, 0])

    return speed_cap(home, (p(d) - p(0)) / d)


def authority(home, space: Space) -> dict:
    """The lateral speed cap and certified stroke from home; per ball, the
    equivalent tilts and the stroke's room (see the module doc)."""
    dirs = np.radians(np.arange(0, 360, 15))
    v_lat = min(speed_cap(home, [math.cos(a), math.sin(a), 0, 0, 0, 0]) for a in dirs)
    stroke = {}
    for axis, name in ((0, "x"), (1, "y"), (2, "z")):
        for sign in (-1, 1):
            space.reset()
            if space.segment(home).stop:
                raise RuntimeError("home unreachable")
            stroke[f"{'-+'[sign > 0]}{name}"] = space.slice(axis, sign)["certify"]["value"] - home[axis]
    out = {"v_lateral_mm_s": v_lat, "stroke_mm": stroke}
    for name, b in BALLS.items():
        k = b.k
        out[name] = {"k": k, "world_share": k / (1 + k), "rel_share": 1 / (1 + k),
                     "tilt_equiv_deg_per_m_s2": math.degrees(math.asin(1 / G)),
                     "roll_decel_at_12deg": G * math.sin(math.radians(12)) / (1 + k),
                     "stroke_room_per_mm": 1 / (1 + k)}
    return out


def extras(home, phis, space: Space) -> dict:
    pivots = {n: pivot(Plant(n)).tolist() for n in BALLS}
    return {"authority": authority(home, space),
            "rate_deg_s": {"origin": [rate(home, p) for p in phis],
                           **{n: [rate(home, p, c) for p in phis] for n, c in pivots.items()}},
            "balance_cap": {n: certified(v, n, pivots[n][2]) for n, v in assets()[1]["home"]["balance"]["balls"].items()}}


_space: Space | None = None  # a worker process's own (balance/envelope.py)


def _start(signature: str) -> None:
    global _space
    _space = Space()
    if _space.signature != signature:
        raise SystemExit(f"motion_space.json is of another motion space ({signature} vs {_space.signature})")


def _ascend(job):
    home, phi = job
    assert _space is not None
    return ascend(_space, home, phi)


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--dirs", type=int, default=24)
    ap.add_argument("-j", "--workers", type=count, default=None)
    ap.add_argument("-o", "--out", default="design/out/catching")
    ap.add_argument("--authority", action="store_true", help="only the authority and rates, into tilt.json")
    a = ap.parse_args()
    a.workers = a.workers or workers()  # space/cores.py
    home = assets()[1]["home"]["pose"]
    phis = [360.0 * i / a.dirs for i in range(a.dirs)]
    out = Path(a.out)
    if a.authority:
        res = json.loads((out / "tilt.json").read_text())
        res.update(extras(home, phis, Space()))
        (out / "tilt.json").write_text(json.dumps(res, indent=1))
        print(json.dumps({k: res[k] for k in ("authority", "rate_deg_s")}))
        return
    signature = assets()[1]["signature"]
    if current_signature() != signature:  # here, cheaply: in a worker it only breaks the pool
        raise SystemExit(f"motion_space.json is of another motion space than the assets' "
                         f"({signature} vs {current_signature()}): run `npm run space`")
    with ProcessPoolExecutor(a.workers, mp.get_context("spawn"), initializer=_start, initargs=(signature,)) as ex:
        rows = list(ex.map(_ascend, [(home, p) for p in phis]))
    res = {"home": home, "rows": rows, **extras(home, phis, Space())}
    out.mkdir(parents=True, exist_ok=True)
    (out / "tilt.json").write_text(json.dumps(res, indent=1))
    for r in rows:
        print(f"push {r['push']:5.1f}: θ {r['theta']:5.2f} (origin {r['theta_origin']:5.2f}) "
              f"o {r['offset']} {r['kind']}: {r['stop']}")


if __name__ == "__main__":
    main()
