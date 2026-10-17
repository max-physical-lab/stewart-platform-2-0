"""The balancer's certified tilt cap at home, per ball -> motion_space.json home.balance.

Balance (host/modes.py) tilts the plate about the ball's pivot c
(balance/control.py `pivot`: (1+k)·r above the plate top), not about the
pose's origin: its pose is home + [c − R·c, roll, pitch, 0], R =
Ry(pitch)·Rx(roll), and its cap bounds the plate normal's tilt θ from
vertical in any direction (`tilt_for`). So it is not home's tilt cone
(web/motion/home.js, (roll, pitch) about the pose's origin): the pivot adds
(I − R)·c, 15–16 mm at 12°.

Per ball, DIRECTIONS azimuths `push` (the direction the tilt pushes the ball,
plate frame: n = sin θ·(cos push, sin push) = (sin pitch, −sin roll·cos
pitch); not home.js's (roll, pitch) azimuth) are each walked from home
through the machine's motion space (twin/space.py: the same web/motion code,
certified, with the operational error) along the balancer's own poses for
θ = 0…REACH in STEP increments: a polyline, whose chords leave the arc by
< 0.001 mm. Then every REFINE degrees within one coarse step of the
narrowest direction; cap = the least θ reached, floored to 0.01°. Then every
one of those directions is walked to the cap itself (its polyline ends
there, as a consumer's re-walk does): a walk's verdict near the boundary
depends on its chords (the error's certificates, web/collide/probe.js), so
one that stops short lowers the cap to its stop and all are walked again,
until every direction reaches it. Between two azimuths it is sampled, as
home's cone is, not proven.

    uv run python -m balance.envelope [--workers N]   (the last step of `npm run space`)

writes home.balance = {directions, refine, step, balls: {name: {pivot (mm
above the pose's origin), cap (deg), push (deg, where the cap binds), tilt
([roll, pitch] deg at the cap there), stop, walk: {to, at} (the binding
walk: toward push to θ = to, it stopped at θ = at; cap = at floored)}}} into the motion_space.json it
walked (same signature and home, checked before and after). A consumer
checks `pivot` against the ball's (balance/control.py) before trusting `cap`.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import queue
import tempfile
import time
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from pathlib import Path

import numpy as np

from twin.space import Space, own_server

from .ball import BALLS
from .control import pivot
from .kin import pose_rotation
from .plant import Plant

ASSET = Path(__file__).resolve().parent.parent / "web" / "assets" / "motion_space.json"
DIRECTIONS = 72  # 5° apart
REFINE = 1.0  # deg between azimuths around the narrowest
STEP = 0.25  # deg of θ per chord
REACH = 40.0  # deg: past every tilt the machine allows here (checked)


def tilt(theta: float, push: float) -> tuple[float, float]:
    """(roll, pitch) deg whose plate normal leans θ deg toward azimuth `push`
    deg (balance/control.py tilt_for's map)."""
    n = math.sin(math.radians(theta)) * np.array([math.cos(math.radians(push)), math.sin(math.radians(push))])
    pitch = math.asin(n[0])
    return math.degrees(math.asin(-n[1] / math.cos(pitch))), math.degrees(pitch)


def lean(pose) -> float:
    """θ deg: the plate normal's tilt from vertical at a yaw-free pose."""
    return math.degrees(math.acos(min(1.0, math.cos(math.radians(pose[3])) * math.cos(math.radians(pose[4])))))


def balance_pose(home, c, theta: float, push: float) -> np.ndarray:
    """The pose Balance commands for a tilt θ toward `push` about pivot c (mm, the pose's frame)."""
    roll, pitch = tilt(theta, push)
    c = np.asarray(c, float)
    return np.asarray(home, float) + np.array([*(c - pose_rotation(roll, pitch, 0) @ c), roll, pitch, 0])


def reach(space: Space, home, c, push: float, to: float = REACH) -> tuple[float, dict | None]:
    """How far (θ deg) the tilt toward `push` walks from home, and what
    stopped it (None: it reached `to`), history-free (the server's memo
    forgotten first: Space.forget). The space ends where the walk did."""
    space.reset()
    space.forget()
    w = space.segment(home)
    if w.stop:
        raise RuntimeError(f"home {list(home)} unreachable: {w.stop['text']}")
    thetas = np.append(np.arange(STEP, to, STEP), to)
    pw = space.certify_path([balance_pose(home, c, t, push) for t in thetas])
    return (to, None) if pw.stop is None else (lean(pw.pose), pw.stop)


def _all(ex: ThreadPoolExecutor, f, jobs: list) -> list:
    """f over jobs, in order; the first failure (whichever job) cancels the
    jobs not yet started, then is raised."""
    futures = [ex.submit(f, j) for j in jobs]
    try:
        done, _ = wait(futures, return_when=FIRST_EXCEPTION)
        if any(fu.exception() for fu in done):
            raise next(fu.exception() for fu in done if fu.exception())
        return [fu.result() for fu in futures]
    except BaseException:
        for fu in futures:
            fu.cancel()
        raise


def floor2(t: float) -> float:
    return math.floor(t * 100) / 100


def caps(home, pivots: dict, spaces: list[Space]) -> dict:
    """{ball: {pivot, cap, push, tilt, stop, walk}}: DIRECTIONS azimuths each,
    then every REFINE degrees around the narrowest, then all of them to the
    cap until each reaches it; one walk per space at a time."""
    free: queue.SimpleQueue = queue.SimpleQueue()
    for s in spaces:
        free.put(s)

    def run(job):  # -> (ball, push, to, θ reached, stop)
        name, push, to = job
        space = free.get()
        try:
            return name, push, to, *reach(space, home, pivots[name], push, to)
        finally:
            free.put(space)

    def least(rows, name):
        return min((r for r in rows if r[0] == name), key=lambda r: r[3])

    gap = 360 / DIRECTIONS
    out = {}
    with ThreadPoolExecutor(len(spaces)) as ex:
        rows = _all(ex, run, [(b, gap * i, REACH) for b in pivots for i in range(DIRECTIONS)])
        near = np.arange(REFINE, gap, REFINE)
        rows += _all(ex, run, [(b, (least(rows, b)[1] + s * d) % 360, REACH)
                               for b in pivots for d in near for s in (-1, 1)])
        for name, c in pivots.items():
            bind = least(rows, name)
            if bind[4] is None:
                raise RuntimeError(f"{name}: every direction tilts past REACH {REACH}°; raise it")
            dirs = sorted({r[1] for r in rows if r[0] == name})
            while True:  # every direction to the cap itself
                short = [r for r in _all(ex, run, [(name, p, floor2(bind[3])) for p in dirs]) if r[4]]
                if not short:
                    break
                bind = min(short, key=lambda r: r[3])  # stopped short of floor2(t) ≤ t: the cap drops
            _, push, to, t, stop = bind
            out[name] = {"pivot": float(c[2]), "cap": floor2(t), "push": float(push),
                         "tilt": [round(x, 3) for x in tilt(floor2(t), push)], "stop": stop["text"],
                         "walk": {"to": float(to), "at": float(t)}}
    return out


def _space_of(data: dict) -> tuple:
    return data["signature"], data["home"]["pose"]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--workers", type=int, default=6)
    a = ap.parse_args()
    if a.workers < 1:
        ap.error(f"--workers {a.workers}: want a positive integer")
    data = json.loads(ASSET.read_text())
    signature, home = _space_of(data)
    pivots = {}
    for name in BALLS:
        c = pivot(Plant(name))
        if c[0] or c[1]:
            raise ValueError(f"{name}: pivot {c} off the plate's axis")  # home.balance records its height only
        pivots[name] = c
    t0, servers = time.time(), []

    def start(_):  # each kept to be closed; each of the asset's motion space
        servers.append(srv := own_server())
        if srv.signature != signature:
            raise SystemExit(f"{ASSET.name} is of another motion space than the assets' "
                             f"({signature} vs {srv.signature}): run `npm run space`")

    try:
        start(0)  # one first: a stale asset fails once, here
        with ThreadPoolExecutor(a.workers - 1 or 1) as ex:  # the rest in parallel
            _all(ex, start, range(a.workers - 1))
        balls = caps(home, pivots, [Space(s) for s in servers])
    finally:
        for s in servers:
            s.close()
    for name, r in balls.items():
        print(f"{name:8} pivot {r['pivot']:.2f} mm: cap {r['cap']:.2f}° (push {r['push']:g}°: {r['stop']})")
    data = json.loads(ASSET.read_text())  # again: written meanwhile?
    if _space_of(data) != (signature, home):
        raise SystemExit(f"{ASSET.name} changed while the caps were walked: run `npm run space`")
    data["home"]["balance"] = {"directions": DIRECTIONS, "refine": REFINE, "step": STEP, "balls": balls}
    fd, tmp = tempfile.mkstemp(dir=ASSET.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(data, indent=1, ensure_ascii=False))
        os.chmod(tmp, ASSET.stat().st_mode & 0o777)  # mkstemp's 0600 otherwise
        os.replace(tmp, ASSET)  # readers see the old file or the new one
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    print(f"-> {ASSET} home.balance in {time.time() - t0:.0f} s ({a.workers} workers)")


if __name__ == "__main__":
    main()
