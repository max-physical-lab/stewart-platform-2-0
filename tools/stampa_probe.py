"""Stamp A probe (untracked): replays the contacts gate's runs and prints each refusal (balance/through.py judge's
rule: meshes through each other while their proxies are apart or press past SINK_MM) with the walker's signed mesh
distance d (mm, <0 penetrating), the proxies' gap, and whether the pose is certified reachable (twin/space.py check)."""

import json
import sys
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path

import mujoco
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from balance import contacts as C  # noqa: E402
from balance.plant import ASSETS  # noqa: E402
from balance.through import held, samples  # noqa: E402
from space.cores import workers  # noqa: E402
from space.trajectory import place  # noqa: E402
from twin.proxies import covering  # noqa: E402
from twin.space import Space  # noqa: E402


def refused(gap) -> bool:
    return gap is None or gap > 0 or -gap > 2.0


def main() -> None:
    xml = ASSETS / "stewart.xml"
    rig = json.loads((ASSETS / "rig.json").read_text())
    ids = {e["name"]: e["id"] for e in json.loads((ASSETS / "catalog.json").read_text())["parts"]}
    m = mujoco.MjModel.from_xml_path(str(xml))
    body, space = C._body(rig, ids), json.loads((ASSETS / "motion_space.json").read_text())
    jobs = C.scenarios(space, log=lambda s: None)
    ats = place([p for _, p, _ in jobs])
    d, limited = mujoco.MjData(m), C.enforced(m)
    handled = [[a, b] for a in ids for b in ids if a < b and covering(a) and covering(b)]
    procs = workers()
    pool = C.walkers(procs)
    try:
        with ProcessPoolExecutor(procs, mp_context=get_context("spawn")) as ex:
            runs = list(ex.map(C._run, [(xml, legs, at) for (_, _, legs), at in zip(jobs, ats)]))
            runs += list(ex.map(C._drag, [(xml, p, C.DRAG_N * np.r_[u, 0.0]) for p, u in C.DRAGS]))
        names = [n for n, _, _ in jobs] + [f"dragged {C.DRAG_N:.0f} N at {np.round(p, 1).tolist()} toward "
                                           f"{np.round(u, 2).tolist()}" for p, u in C.DRAGS]
        walked = C._walk(pool, [samples(m, rig, f) for f in runs], handled, limited)
    finally:
        pool.shutdown(cancel_futures=True)
    walk = Space()
    seen = set()
    for name, f, run in zip(names, runs, walked):
        for k, (r, qpos, t) in enumerate(zip(run, f["qpos"], f["t"])):
            for h in r["hits"]:
                if h["kind"] == "joint" or h["d"] > 0 or body[h["a"]] == body[h["b"]]:
                    continue
                pose = np.round(f["poses"][k], 2).tolist()
                pa, pb = covering(h["a"]), covering(h["b"])
                if not (pa and pb):
                    print(f"MISSING | {h['a']} x {h['b']} | d {h['d']:.3f} | {name} | t {t:.2f} | pose {pose}")
                    continue
                gap = held(m, d, qpos, pa, pb)
                if not refused(gap):
                    continue
                key = (h["a"], h["b"], name, round(t, 2))
                if key in seen:
                    continue
                seen.add(key)
                walk.reset()
                cert = walk.check(f["poses"][k]) is None
                g = "never-collide" if gap is None else f"{gap:.3f}"
                print(f"{h['a']} x {h['b']} | d {h['d']:.3f} | proxy {g} | certified {cert} | {name} | t {t:.2f} | pose {pose}")
    walk.close()


if __name__ == "__main__":
    main()
