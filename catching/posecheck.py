"""Catch's commanded tilted poses against the collision model, replayed (docs/catching-frontier.md §2).

    uv run python -m catching.posecheck <frontier-*.json> [--ball golf] [-j N] [-o out.json] [--every 4] [--tilt 0.5]

Reruns each trial of a frontier file (its record and the check out: `-o frontier-<name>.json`, a frontier file
catching.compare reads) (the same draw: catching/frontier.py trial) and keeps every `every`-th tick's
setpoint sent whose tilt (the plate normal from vertical) is past `tilt` deg: steer's before the hand-off, the glide's
Balance after it. Each pose is solved from zero (space/platform.py) and checked on the exact meshes
(space/collide.py Collider.check: nominal, no error ball): unreachable, or the colliding pairs (same-leg
crank_yoke/clamp × rod/end_plate is R1's stop). Out per trial: ticks checked and colliding per phase, the pairs, the
nearest-to-home colliding pose. It wraps the filtered Catch's `pose` (catching/filtered.py: what the host sends, after the shield and the drives' filter; the
records before the filter, up to claude/catch-next, wrapped SteerCatch._next).

It replays the COMMANDED poses (what the Catch sends, before the plant's lag and servo error). `--actual` also
replays the ACTUAL plate poses read from the plant (Plant.pose(): the plate's frame in the MuJoCo state, every `every`-th
host tick of the run) the same way, and records the tracking error at the plate per tick (|actual - commanded| at the
plate's origin, and at the rim: the farthest point of a 150 mm ring, translation + rotation): home.tilt and the cone
certify a pose within the operating error E of the commanded one (space/error.py ERR: 1.5 mm, rho 150). Each pose's least
clearance (margin 0, mm: 0 = in contact) is kept per phase beside the collision count (clearance under CLEAR, 1.5 mm).
"""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

FIELDS = ("ball", "h", "r", "phi", "i", "seed", "de", "mu", "cd", "latency", "noise_px", "level", "vh", "psi",
          "planner", "hold", "spec", "world", "ceiling")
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


def _pose_check(s: dict, p) -> tuple[list[str], float]:
    """([colliding pairs at CLEAR, or "unreachable"], the pose's least clearance at margin 0: 0 when in contact)."""
    s["P"].reset()
    r = s["P"].solve(p)
    if not r.ok:
        return ["unreachable"], 0.0
    st_ = s["place"].pose_state(r)
    rep = s["C"].check(st_)
    names = [f"{x['a']}|{x['b']}" for x in rep["collisions"]]
    return names, (min(s["C"].check(st_, 0.0)["min_clearance"], 99.0) if names else min(rep["min_clearance"], 99.0))


def _track(a, c, ring) -> tuple[float, float]:
    """mm: |actual - commanded| at the plate's origin, and the farthest ring point's (a, c: poses, mm and deg)."""
    from balance.kin import pose_rotation

    Ra, Rc = pose_rotation(*a[3:]), pose_rotation(*c[3:])
    d = np.asarray(a[:3]) - np.asarray(c[:3])
    return float(np.linalg.norm(d)), float(np.linalg.norm(d[:, None] + (Ra - Rc) @ ring, axis=0).max())


def run(job: tuple) -> dict:
    every, tilt, c, actual = job
    import catching.filtered as cf
    from catching.frontier import trial

    orig = cf.__dict__.setdefault("_posecheck_pose", cf.FilteredCatch.pose)  # (a worker runs several: wrap once)
    poses: list = []
    k = [0]
    acts: list = []  # (phase, actual pose) per `every`-th host tick; track: (phase, origin mm, rim mm)
    track: list = []
    last: list = [None]  # the commanded pose of the last tick
    ring = np.array([[150 * math.cos(a), 150 * math.sin(a), 0.0] for a in np.linspace(0, 2 * math.pi, 12, endpoint=False)]).T

    def pose_(self, t, host):
        pose = orig(self, t, host)
        last[0] = pose.copy()
        if _lean(pose) > tilt:
            k[0] += 1
            if k[0] % every == 0:
                poses.append(("steer" if self.handed is None else "glide", [float(x) for x in pose]))
        return pose

    def on_step(p, catch, t0):
        if last[0] is None:
            return
        a = p.pose()
        ph = "steer" if catch.handed is None else "glide"
        track.append((ph, *_track(a, last[0], ring)))
        if _lean(a) > tilt and len(track) % every == 0:
            acts.append((ph, [float(x) for x in a]))

    cf.FilteredCatch.pose = pose_
    m = trial(("default", c), on_step if actual else None)  # (the trial's own record: the output is a frontier file catching.compare reads)
    s = _space()
    got = {ph: {"checked": 0, "colliding": 0, "min_clear": 99.0} for ph in ("steer", "glide")}
    pairs, nearest = Counter(), None
    for ph, p in poses:
        got[ph]["checked"] += 1
        names, clear = _pose_check(s, p)
        got[ph]["min_clear"] = min(got[ph]["min_clear"], clear)
        if names:
            got[ph]["colliding"] += 1
            pairs.update(names)
            off = math.hypot(p[0], p[1])
            if nearest is None or off < nearest[0]:
                nearest = (off, ph, p)
    out = {**got, "pairs": dict(pairs), "nearest": nearest}
    if actual:
        out["actual"] = {ph: {"checked": 0, "colliding": 0, "min_clear": 99.0, "pairs": {}} for ph in ("steer", "glide")}
        for ph, p in acts:
            names, clear = _pose_check(s, p)
            g = out["actual"][ph]
            g["checked"] += 1
            g["colliding"] += bool(names)
            g["min_clear"] = min(g["min_clear"], clear)
            for n in names:
                g["pairs"][n] = g["pairs"].get(n, 0) + 1
        out["track"] = [(ph, round(o, 3), round(r, 3)) for ph, o, r in track[::every]]
    return {**m, "posecheck": out}


def _report(ball: str, src: str, out: list) -> None:
    """The actual poses' collisions and least clearance, and the tracking error's percentiles (mm), per phase."""
    for ph in ("steer", "glide"):
        ac = [o["posecheck"]["actual"][ph] for o in out]
        pairs: Counter = Counter()
        for g in ac:
            pairs.update(g["pairs"])
        tr = np.array([[x[1], x[2]] for o in out for x in o["posecheck"]["track"] if x[0] == ph])
        q = {n: [*np.percentile(tr[:, i], [50, 95, 99, 100]).round(2).tolist(), f"{100 * float((tr[:, i] > 1.5).mean()):.1f} % > 1.5"]
             for i, n in enumerate(("origin", "rim"))} if len(tr) else {}
        print(f"{src.split('/')[-1]} {ball} ACTUAL {ph}: colliding {sum(bool(g['colliding']) for g in ac)}/{len(ac)} trials "
              f"({sum(g['colliding'] for g in ac)}/{sum(g['checked'] for g in ac)} ticks), least clearance "
              f"{min(g['min_clear'] for g in ac):.2f} mm, pairs {pairs.most_common(3)}; tracking mm p50/p95/p99/max/share over E {q}")


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("src")
    ap.add_argument("--ball", nargs="*", default=None)
    ap.add_argument("-j", type=int, default=4)
    ap.add_argument("-o", "--out", default=None, help="frontier-<name>.json: the trials with their posecheck")
    ap.add_argument("--every", type=int, default=4)
    ap.add_argument("--tilt", type=float, default=0.5)
    ap.add_argument("--actual", action="store_true", help="also replay the plant's actual plate poses; the tracking error")
    a = ap.parse_args()
    ts = [t for t in json.load(open(a.src))["trials"] if a.ball is None or t["ball"] in a.ball]
    jobs = [(a.every, a.tilt, {f: t[f] for f in FIELDS if f in t}, a.actual) for t in ts]
    with ProcessPoolExecutor(a.j) as ex:
        out = list(ex.map(run, jobs, chunksize=1))
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)  # (a 3 h run once died here: tools/run.sh does not create the -o directory)
        with open(a.out, "w") as f:
            json.dump({"trials": out}, f, indent=None if a.actual else 1)  # (--actual: the tracking lists, compact)
    for ball in sorted({o["ball"] for o in out}):
        ob = [o["posecheck"] for o in out if o["ball"] == ball]
        pairs: Counter = Counter()
        for o in ob:
            pairs.update(o["pairs"])
        line = "; ".join(f"{ph} {sum(bool(o[ph]['colliding']) for o in ob)}/{len(ob)} trials "
                         f"({sum(o[ph]['colliding'] for o in ob)}/{sum(o[ph]['checked'] for o in ob)} ticks)"
                         for ph in ("steer", "glide"))
        clear = {ph: min(o[ph]["min_clear"] for o in ob) for ph in ("steer", "glide")}
        print(f"{a.src.split('/')[-1]} {ball}: colliding tilted poses: {line}; pairs {pairs.most_common(4)}; "
              f"least clearance {clear}")
        if a.actual:
            _report(ball, a.src, [o for o in out if o["ball"] == ball])


if __name__ == "__main__":
    main()
