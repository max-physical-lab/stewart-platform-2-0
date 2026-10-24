"""Catch's commanded tilted poses against the collision model, replayed (docs/catching-frontier.md §2).

    uv run python -m catching.posecheck <frontier-*.json> [--ball golf] [-j N] [-o out.json] [--every 4] [--tilt 0.5]

Reruns each trial of a frontier file (its record and the check out: `-o frontier-<name>.json`, a frontier file
catching.compare reads) (the same draw: catching/frontier.py trial) and keeps every `every`-th tick's
setpoint whose tilt (the plate normal from vertical) is past `tilt` deg: steer's before the hand-off, the glide's
Balance after it. Each pose is solved from zero (space/platform.py) and checked on the exact meshes
(space/collide.py Collider.check: nominal, no error ball): unreachable, or the colliding pairs (same-leg
crank_yoke/clamp × rod/end_plate is R1's stop). Out per trial: ticks checked and colliding per phase, the pairs, the
nearest-to-home colliding pose. It wraps SteerCatch._next only, so it replays any commit's Catch (main's too:
copy it beside that checkout and run it with PYTHONPATH=.).
"""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter
from concurrent.futures import ProcessPoolExecutor

FIELDS = ("ball", "h", "r", "phi", "i", "seed", "de", "mu", "cd", "latency", "noise_px", "level", "vh", "psi",
          "planner", "hold", "spec", "world")
_C: dict = {}


def _space() -> dict:
    if not _C:
        from space.collide import Collider
        from space.platform import Placement, Platform
        from space.scene import load_scene

        sc = load_scene()
        _C.update(C=Collider(sc), P=Platform(sc.rig), place=Placement(sc.rig))
    return _C


def _lean(pose) -> float:
    r, p = math.radians(pose[3]), math.radians(pose[4])
    return math.degrees(math.acos(min(1.0, math.cos(r) * math.cos(p))))


def run(job: tuple) -> dict:
    every, tilt, c = job
    import catching.steer as st
    from catching.frontier import trial

    orig = st.__dict__.setdefault("_posecheck_next", st.SteerCatch._next)  # (a worker runs several: wrap once)
    poses: list = []
    k = [0]

    def _next(self, t, host):
        pose = orig(self, t, host)
        if not self.depth and _lean(pose) > tilt:
            k[0] += 1
            if k[0] % every == 0:
                poses.append(("steer" if self.handed is None else "glide", [float(x) for x in pose]))
        return pose

    st.SteerCatch._next = _next
    m = trial(("default", c))  # (the trial's own record: the output is a frontier file catching.compare reads)
    s = _space()
    got = {ph: {"checked": 0, "colliding": 0} for ph in ("steer", "glide")}
    pairs, nearest = Counter(), None
    for ph, p in poses:
        got[ph]["checked"] += 1
        s["P"].reset()
        r = s["P"].solve(p)
        if r.ok:
            hits = s["C"].check(s["place"].pose_state(r))["collisions"]
            names = [f"{x['a']}|{x['b']}" for x in hits]
        else:
            names = ["unreachable"]
        if names:
            got[ph]["colliding"] += 1
            pairs.update(names)
            off = math.hypot(p[0], p[1])
            if nearest is None or off < nearest[0]:
                nearest = (off, ph, p)
    return {**m, "posecheck": {**got, "pairs": dict(pairs), "nearest": nearest}}


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("src")
    ap.add_argument("--ball", nargs="*", default=None)
    ap.add_argument("-j", type=int, default=4)
    ap.add_argument("-o", "--out", default=None, help="frontier-<name>.json: the trials with their posecheck")
    ap.add_argument("--every", type=int, default=4)
    ap.add_argument("--tilt", type=float, default=0.5)
    a = ap.parse_args()
    ts = [t for t in json.load(open(a.src))["trials"] if a.ball is None or t["ball"] in a.ball]
    jobs = [(a.every, a.tilt, {f: t[f] for f in FIELDS if f in t}) for t in ts]
    with ProcessPoolExecutor(a.j) as ex:
        out = list(ex.map(run, jobs, chunksize=1))
    if a.out:
        with open(a.out, "w") as f:
            json.dump({"trials": out}, f, indent=1)
    for ball in sorted({o["ball"] for o in out}):
        ob = [o["posecheck"] for o in out if o["ball"] == ball]
        pairs: Counter = Counter()
        for o in ob:
            pairs.update(o["pairs"])
        line = "; ".join(f"{ph} {sum(bool(o[ph]['colliding']) for o in ob)}/{len(ob)} trials "
                         f"({sum(o[ph]['colliding'] for o in ob)}/{sum(o[ph]['checked'] for o in ob)} ticks)"
                         for ph in ("steer", "glide"))
        print(f"{a.src.split('/')[-1]} {ball}: colliding tilted poses: {line}; pairs {pairs.most_common(4)}")


if __name__ == "__main__":
    main()
