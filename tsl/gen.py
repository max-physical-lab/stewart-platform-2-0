"""LAB. gen.py OUTDIR SET: the poses main's law and the new one stream for the same estimates, one JSON a case, for rtcore tests/zz_tsl.rs."""
import json, math, os, sys
from pathlib import Path
import numpy as np
from laws import *

out, what = Path(sys.argv[1]), sys.argv[2]
out.mkdir(parents=True, exist_ok=True)
IK = ik_doc()


def cases(seed):
    """(name, seconds, what the estimate does)"""
    rng = lambda k: np.random.default_rng(1000 * seed + k)
    c = []
    for i in range(6):
        for half in (0.04, 0.07, 0.11, 0.17, 0.26, 0.4):
            c.append((f"across {i * 30} deg every {half}", max(1.2, 3.2 * half), lambda i=i, half=half: across(i * math.pi / 6, half)))
    for hz in (1, 2, 3, 5):
        for way in (1, -1):
            c.append((f"round {hz * way} Hz", 1.6, lambda hz=hz, way=way: round_(hz, way)))
    for k in range(10):
        c.append((f"jumps {k}", 2.0, lambda k=k: jumps(rng(k))))
        c.append((f"slow jumps {k}", 2.4, lambda k=k: jumps(rng(20 + k), lo=0.15, hi=0.4)))
        c.append((f"lost and found {k}", 2.4, lambda k=k: jumps(rng(40 + k), lose=True)))
    for k in range(6):
        c.append((f"noise {k}", 1.5, lambda k=k: noise(rng(60 + k))))
        for j, w in enumerate(("targets", "throws", "pushes", "path")):
            c.append((f"play {w} {k}", 3.0, lambda k=k, w=w, j=j: Play(rng(80 + 10 * j + k), w)))
    return c


def stream(which, ball, level, est_of, dts, spec):
    cone, base, cap = base_of(ball, level)
    law = law_of(which, ball, base, cap, IK, spec)
    t, a, T, R = 0.0, np.zeros(2), [], []
    for dt in dts:
        t += float(dt)
        pose = cone.place(base + law(t, est_of(t, law, a)))
        a = law.a
        T.append(t)
        R.append(pose)
    return law, np.array(T), np.array(R)


def main():
    from control.balancer import ControlSpec
    ball, level, pattern, seed = {"tennis": ("tennis", (0.0, 0.0)), "level": ("tennis", (0.757, -1.51)), "golf": ("golf", (0.0, 0.0)), "pingpong": ("pingpong", (0.0, 0.0))}[what.split(":")[0]] + (what.split(":")[1], int(what.split(":")[2]))
    for n, (name, secs, make) in list(enumerate(cases(seed)))[:: int(os.environ.get("TSL_EVERY", "1"))]:
        for which in os.environ.get("TSL_LAWS", "old new ag").split():
            rng = np.random.default_rng(7 * seed + n)
            dts = ticks(pattern, rng, 4000)
            dts = dts[: int(np.searchsorted(np.cumsum(dts), secs))]
            spec = ControlSpec() if name.startswith("play") else ControlSpec(plan=0.0)
            law, t, poses = stream(which, ball, level, make(), dts, spec)
            q = np.degrees(IK.reach_many(poses)[0])
            dt = np.diff(t)[:, None]
            v = np.diff(q, axis=0) / dt
            acc = np.abs(np.diff(v, axis=0)) / ((dt[1:] + dt[:-1]) / 2)
            z, cap = RIGS[ball]
            g = np.arange(0.52, t[-1], 0.002)  # the gyro 8.5 ms behind the encoders: what the alarm's 0.5 s window sums (engine/gyro.rs, 5 deg)
            at = lambda x: np.degrees(np.stack([np.interp(x, t, poses[:, c]) for c in (3, 4)], 1))
            miss = (at(g) - at(g - 0.0085)) - (at(g - 0.5) - at(g - 0.5085))
            gyro = float(np.hypot(*miss.T).max()) if len(g) else 0.0
            doc = {"name": name, "law": which, "ball": ball, "ticks": pattern, "omega": law.omega, "pivot": [0, 0, z], "cap": cap, "home": DOC["home"], "law_v": float(np.abs(v).max()), "law_a": float(acc.max()), "gyro": gyro,
                   "t": np.round(t, 6).tolist(), "roll": np.round(poses[:, 3], 6).tolist(), "pitch": np.round(poses[:, 4], 6).tolist()}
            (out / f"{what.replace(':', '-')}-{n:03d}-{which}.json").write_text(json.dumps(doc))


main()
