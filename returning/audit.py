"""Return's walls, audited densely (offline): the planner checks its strike paths on samples of the certified
sheets (returning/plan.py: 14 a prep, the window's ends, the brake's end, 8 on the way back), not on the
walk the motion space certifies (catching/ traj.meet stays on the centre line, certified as a line). Here,
per trial (returning/trial.py, the live-built machine, the host seeing the ball):
- `plan`: the executed strike's planned path every 1 ms, as poses, walked on the fast wall (twin/space.py
  certify_path: the operating error's ball around every pose and every chord) from home;
- `sheet`: the same 1 ms samples against the sheets (limits.py Sheets.inside): the planner's own region;
- `plate`: the plate's true pose every 1 ms (the plant: tracking lag and error in) walked the same way.
A walk that stops says where (pose) and what (the stop's text). -> design/out/return/audit.json

    sh tools/lane.sh 8 uv run python -m returning.audit [-n 2]
"""

from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import time
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from space import shard
from space.cores import workers
from space.space import FAST

from .bench import TARGETS, case_of
from .reach import INCOMING, OUT, setup

_space = None


def _walk(poses: np.ndarray, home) -> dict:
    sp = _space
    assert sp is not None
    sp.reset()
    w = sp.segment(home, meshes=FAST)  # pyright: ignore[reportArgumentType] — FAST is twin/space.py's third wall
    if w.stop:
        return {"ok": False, "at": 0, "stop": f"home: {w.stop['text']}"}
    pw = sp.certify_path(poses, meshes=FAST)  # pyright: ignore[reportArgumentType] — as above
    return {"ok": pw.stop is None, "at": int(pw.index), "stop": None if pw.stop is None else pw.stop["text"],
            "pose": pw.pose.round(3).tolist()}


def job(args) -> dict:
    global _space
    from twin.space import Space  # noqa: PLC0415

    from host.returner import target_of  # noqa: PLC0415

    from .limits import Sheets, sheet_pose_ab  # noqa: PLC0415
    from .trial import run  # noqa: PLC0415
    if _space is None:
        _space = Space()
    name, inc, (d, az), seed = args
    label, D, H, T = INCOMING[inc]
    cam, z_b = setup()
    m, log = run(case_of(D, H, T), target_of(cam, z_b, d * 1e3, az), name, seed=seed, poses=True)
    st = log["strike"]
    out = {"ball": name, "incoming": label, "d": d, "az": az, "seed": seed, "struck": m["struck"]}
    if st is None:
        return out
    t = np.arange(st.s.segs[0].t0, st.s.t, 1e-3)
    a, b, s = (np.array([p.at(x) for x in t]) for p in (st.a, st.b, st.s))
    poses = sheet_pose_ab(z_b, a, b, s)
    home = poses[0]
    sh = Sheets()
    inside = sh.inside(np.degrees(np.arctan2(b, a)), np.hypot(a, b), s)
    out.update({"plan": _walk(poses, home), "sheet": {"ok": bool(inside.all()), "out": int((~inside).sum()), "n": len(t)},
                "plate": _walk(log["poses"], log["poses"][0]) if len(log["poses"]) else None})
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", type=int, default=1)
    shard.add(ap)
    ap.add_argument("--balls", nargs="*", default=["golf"])
    a = ap.parse_args()
    jobs = shard.take([(b, i, tg, s) for b in a.balls for i in range(len(INCOMING)) for tg in TARGETS
                       for s in range(a.n)], a.shard)
    t0 = time.time()
    with ProcessPoolExecutor(workers(), mp.get_context("spawn")) as ex:
        rows = list(ex.map(job, jobs, chunksize=1))
    OUT.mkdir(parents=True, exist_ok=True)
    out = OUT / f"audit{shard.suffix(a.shard)}.json"
    out.write_text(json.dumps(rows, default=float))
    st = [r for r in rows if "plan" in r]
    for k in ("plan", "sheet", "plate"):
        ok = [r[k]["ok"] for r in st if r.get(k)]
        print(f"{k}: {sum(ok)}/{len(ok)} certified")
        for r in st:
            if r.get(k) and not r[k]["ok"]:
                print(f"   {r['ball']} {r['incoming']} d {r['d']} az {r['az']}: {r[k].get('stop', r[k])}")
    print(f"-> {out} ({len(rows)} trials, {len(st)} strikes, {time.time() - t0:.0f} s)")


if __name__ == "__main__":
    main()
