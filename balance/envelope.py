"""The balancer's certified tilt cap at home, per ball -> motion_space.json home.balance.

Balance (host/modes.py) tilts the plate about the ball's pivot c
(balance/control.py `pivot`: (1+k)·r above the plate top), not about the
pose's origin: its pose is home + [c − R·c, roll, pitch, 0], R =
Ry(pitch)·Rx(roll), and its cap bounds the plate normal's tilt θ from
vertical in any direction (`tilt_for`). So it is not home's tilt cone
(web/motion/home.js, (roll, pitch) about the pose's origin): the pivot adds
(I − R)·c, ~16 mm at 12°.

Per ball, DIRECTIONS azimuths φ (the direction the tilt pushes the ball, plate
frame: n = sin θ·(cos φ, sin φ) = (sin pitch, −sin roll·cos pitch)) are each
walked from home through the machine's motion space (twin/space.py: the same
web/motion code, certified, with the operational error) along the balancer's
own poses for θ = 0…REACH in STEP increments: a polyline, whose chords leave
the arc by < 0.001 mm. Then every REFINE degrees within one coarse step of
the narrowest direction. cap = the least θ reached, floored to 0.01°.
Between two azimuths it is sampled, as home's cone is, not proven.

    uv run python -m balance.envelope [--workers N]   (the last step of `npm run space`)

writes home.balance = {directions, refine, step, balls: {name: {pivot (mm
above the pose's origin), cap (deg), phi (deg, where the cap binds), tilt
([roll, pitch] deg there), stop}}}. A consumer checks `pivot` against the
ball's (balance/control.py) before trusting `cap`.
"""

from __future__ import annotations

import argparse
import json
import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from twin.space import Space, _Server

from .ball import BALLS
from .control import pivot
from .kin import pose_rotation
from .plant import Plant

ASSET = Path(__file__).resolve().parent.parent / "web" / "assets" / "motion_space.json"
DIRECTIONS = 72  # 5° apart
REFINE = 1.0  # deg between azimuths around the narrowest
STEP = 0.25  # deg of θ per chord
REACH = 40.0  # deg: past every tilt the machine allows here


def tilt(theta: float, phi: float) -> tuple[float, float]:
    """(roll, pitch) deg whose plate normal leans θ deg toward azimuth φ deg
    (balance/control.py tilt_for's map)."""
    n = math.sin(math.radians(theta)) * np.array([math.cos(math.radians(phi)), math.sin(math.radians(phi))])
    pitch = math.asin(n[0])
    return math.degrees(math.asin(-n[1] / math.cos(pitch))), math.degrees(pitch)


def lean(pose) -> float:
    """θ deg: the plate normal's tilt from vertical at a yaw-free pose."""
    return math.degrees(math.acos(min(1.0, math.cos(math.radians(pose[3])) * math.cos(math.radians(pose[4])))))


def balance_pose(home, c, theta: float, phi: float) -> np.ndarray:
    """The pose Balance commands for a tilt θ toward φ about pivot c (mm, the pose's frame)."""
    roll, pitch = tilt(theta, phi)
    c = np.asarray(c, float)
    return np.asarray(home, float) + np.array([*(c - pose_rotation(roll, pitch, 0) @ c), roll, pitch, 0])


def reach(space: Space, home, c, phi: float, to: float = REACH) -> tuple[float, dict | None]:
    """How far (θ deg) the tilt toward φ walks from home, and what stopped it
    (None: it reached `to`). The space ends where the walk did."""
    space.reset()
    w = space.segment(home)
    if w.stop:
        raise RuntimeError(f"home {list(home)} unreachable: {w.stop['text']}")
    thetas = np.append(np.arange(STEP, to, STEP), to)
    pw = space.certify_path([balance_pose(home, c, t, phi) for t in thetas])
    return (to, None) if pw.stop is None else (lean(pw.pose), pw.stop)


def caps(home, pivots: dict, workers: int) -> dict:
    """{ball: {pivot, cap, phi, tilt, stop}}: DIRECTIONS azimuths each, then
    every REFINE degrees around the narrowest."""
    local, servers = threading.local(), []

    def run(job):
        name, phi = job
        if not hasattr(local, "space"):
            srv = _Server()
            servers.append(srv)
            local.space = Space(srv)
        return name, phi, *reach(local.space, home, pivots[name], phi)

    def least(rows, name):
        return min((r for r in rows if r[0] == name), key=lambda r: r[2])

    gap = 360 / DIRECTIONS
    try:
        with ThreadPoolExecutor(workers) as ex:
            rows = list(ex.map(run, [(b, gap * i) for b in pivots for i in range(DIRECTIONS)]))
            near = np.arange(REFINE, gap, REFINE)
            rows += ex.map(run, [(b, (least(rows, b)[1] + s * d) % 360) for b in pivots for d in near for s in (-1, 1)])
    finally:
        for srv in servers:
            srv.close()
    out = {}
    for name, c in pivots.items():
        _, phi, t, stop = least(rows, name)
        out[name] = {"pivot": round(float(c[2]), 6), "cap": math.floor(t * 100) / 100, "phi": round(phi, 6),
                     "tilt": [round(x, 3) for x in tilt(t, phi)], "stop": stop["text"] if stop else None}
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--workers", type=int, default=6)
    a = ap.parse_args()
    if a.workers < 1:
        ap.error(f"--workers {a.workers}: want a positive integer")
    data = json.loads(ASSET.read_text())
    home = data["home"]["pose"]
    pivots = {}
    for name in BALLS:
        c = pivot(Plant(name))
        if c[0] or c[1]:
            raise ValueError(f"{name}: pivot {c} off the plate's axis")  # home.balance records its height only
        pivots[name] = c
    t0 = time.time()
    balls = caps(home, pivots, a.workers)
    for name, r in balls.items():
        print(f"{name:8} pivot {r['pivot']:.2f} mm: cap {r['cap']:.2f}° (φ {r['phi']:g}°: {r['stop']})")
    data["home"]["balance"] = {"directions": DIRECTIONS, "refine": REFINE, "step": STEP, "balls": balls}
    ASSET.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"-> {ASSET} home.balance in {time.time() - t0:.0f} s ({a.workers} workers)")


if __name__ == "__main__":
    main()
