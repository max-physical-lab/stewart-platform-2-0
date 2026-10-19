"""The two walls compared (a study): what the Stream gate admits (the
kinematic walk: IK, joint and partner tables, the error ball) against the
mesh wall (the Move gate: those and every mesh pair, the error ball) on
random rays from home.

Per ray (a direction uniform on the sphere of [mm, deg·ρ] with ρ the error
ball's, so a degree weighs what it turns a part at ρ by):
  u_k  where the Stream walk stops        u_m  where the Move walk stops
  u_t  the truth: the mesh walk with the partner pairs on the meshes too
       (no partner tables), so u_t > u_k is space the kinematic wall loses
  u_f  where the fast wall's walk stops (space/project.py: the Stream gate
       since phase 2); its stop must pass the mesh test (fast_ok), and u_m − u_f
       is what it gives up; move_ok: the Move gate (the mesh walk from home)
       takes the fast stop as a target
Samples: the Stream stop (the kinematic boundary) and SAMPLES points
uniform on [0, u_k]; each past u_m is judged on the nominal meshes
(Space.report: contact pairs and their depth, clearances under the margin)
and with the error ball (check). Rays go through a pool, a Space each.

    uv run python -m space.wall -n 400 --workers 6 -o design/out/wall/phase1.json
"""

from __future__ import annotations

import argparse
import json
import math
import time
from multiprocessing import get_context
from pathlib import Path

import numpy as np

from .collide import on_meshes
from .error import ERR
from .limits import Limits
from .scene import ASSETS, load_scene
from .space import Space as RawSpace
from .space import run

SAMPLES = 4  # interior samples per ray (plus its kinematic stop)
REACH = 260.0  # scaled length of a ray's target: past every wall (extents ±125 mm, ±60°)
RHO = ERR["rho"] * math.pi / 180  # mm per degree at the error ball's radius


def rays(n: int, seed: int) -> np.ndarray:
    """n directions uniform on the [mm, deg·RHO] sphere, in pose units."""
    g = np.random.default_rng(seed).standard_normal((n, 6))
    g /= np.linalg.norm(g, axis=1, keepdims=True)
    g[:, 3:] /= RHO
    return g


_W = {}


def _init():
    from twin.space import Space, server
    srv = server()
    scene = load_scene()
    file = json.loads((ASSETS / "joint_limits.json").read_text())
    truth = RawSpace(scene.rig, srv.space.collider, Limits(file, scene.rig), err=srv.err)  # no partner tables
    kinds = {(srv.space.collider.names[i], srv.space.collider.names[k]): kind
             for i, k, kind, *_ in srv.space.collider.pairs}
    home = np.array(json.loads((ASSETS / "motion_space.json").read_text())["home"]["pose"], float)
    _W.update(sp=Space(srv), truth=truth, P=truth.platform(), kinds=kinds, home=home, srv=srv)


def _kind(a, b):
    k = _W["kinds"].get((a, b)) or _W["kinds"].get((b, a))
    if k == "leg-leg":
        return "cross-leg"
    return k


def _from_home(sp, pose, meshes):
    sp.reset()
    if sp.check(_W["home"], meshes=False) is not None:
        raise RuntimeError("home refused")
    return sp.segment(pose, meshes=meshes)


def _judge(pose):
    """A pose the Stream gate admits, on the meshes: nominal contacts and clearances, the error-ball verdict."""
    sp = _W["sp"]
    w = _from_home(sp, pose, meshes=False)
    assert w.stop is None or np.allclose(w.pose, pose, atol=1e-6), (w.stop, pose)
    stop = sp.check(pose, meshes=True)
    rep = sp.report(pose)
    m = on_meshes(sp.margin)  # the report's distances are the meshes'
    pairs = [{"a": p["a"], "b": p["b"], "d": round(p["d"], 4), "kind": _kind(p["a"], p["b"])}
             for p in rep.get("pairs", []) if p["d"] < m]
    return {"pose": [round(x, 4) for x in pose], "ball": stop and stop["text"],
            "contact": [p for p in pairs if p["d"] <= 0], "clearance": [p for p in pairs if p["d"] > 0],
            "joints": rep.get("joints", []), "reach": rep.get("reach")}


def _ray(job):
    k, d, seed = job
    sp, truth, P, home = _W["sp"], _W["truth"], _W["P"], _W["home"]
    t0 = time.time()
    to = home + REACH * d
    wk = _from_home(sp, to, meshes=False)
    wm = _from_home(sp, to, meshes=True)
    P.reset()
    if truth.check(P, home.tolist(), meshes=False)["stop"]:
        raise RuntimeError("home refused (truth)")
    wt = run(truth.walk(P, to))
    wf = _from_home(sp, to, meshes="fast")
    fast_ok = sp.check(wf.pose, meshes=True) is None  # the platform is at wf.pose, on its branch
    wmv = _from_home(sp, wf.pose, meshes=True)
    rng = np.random.default_rng(seed)
    us = [wk.u, *sorted(rng.uniform(0, wk.u, SAMPLES))]
    samples = []
    for u in us:
        pose = home + u * (to - home)
        s = {"u": u, "mesh_ok": bool(u <= wm.u + 1e-9)}
        if not s["mesh_ok"]:
            s.update(_judge(pose))
        samples.append(s)
    txt = lambda s: s and s["text"]  # noqa: E731
    return {"k": k, "dir": d.tolist(), "u_k": wk.u, "u_m": wm.u, "u_t": float(wt["u"]), "u_f": wf.u,
            "fast_ok": fast_ok, "stop_f": txt(wf.stop), "move_ok": wmv.stop is None, "stop_mv": txt(wmv.stop),
            "stop_k": txt(wk.stop), "stop_m": txt(wm.stop),
            "stop_m_kind": wm.stop and wm.stop.get("kind"), "stop_t": wt["stop"] and wt["stop"].get("type"),
            "len": float(np.linalg.norm((to - home) * np.r_[1, 1, 1, RHO, RHO, RHO])),
            "samples": samples, "s": time.time() - t0}


def summary(rows) -> dict:
    """The study's numbers (see the module docstring)."""
    samples = [s for r in rows for s in r["samples"]]
    bad = [s for s in samples if not s["mesh_ok"]]
    contact = [s for s in bad if s["contact"]]
    nominal = [s for s in bad if not s["contact"] and s["clearance"]]
    by_pair, deep = {}, []
    for s in contact:
        for p in s["contact"]:
            key = f"{p['kind']}: {_short(p['a'])} × {_short(p['b'])}"
            e = by_pair.setdefault(key, {"n": 0, "depth": 0.0})
            e["n"] += 1
            e["depth"] = max(e["depth"], -p["d"])
        deep.append((max(-p["d"] for p in s["contact"]), s["pose"]))
    kinds = {}
    for s in contact:
        for kd in {p["kind"] for p in s["contact"]}:
            kinds[kd] = kinds.get(kd, 0) + 1
    L = np.array([r["len"] for r in rows])
    uk, um, ut = (np.array([r[k] for r in rows]) for k in ("u_k", "u_m", "u_t"))
    uf = np.array([r.get("u_f", np.nan) for r in rows])
    return {
        "rays": len(rows), "samples": len(samples),
        "admitted_mesh_refused": len(bad), "admitted_in_contact": len(contact),
        "admitted_clearance_only": len(nominal), "admitted_ball_only": len(bad) - len(contact) - len(nominal),
        "contact_by_kind": kinds,
        "contact_by_pair": dict(sorted(by_pair.items(), key=lambda kv: -kv[1]["n"])),
        "deepest": sorted(deep, reverse=True)[:10],
        "rays_past_mesh": int((uk > um + 1e-9).sum()),
        "excess_mm_median": float(np.median((uk - um) * L)), "excess_mm_max": float(((uk - um) * L).max()),
        "rays_lost": int((ut > uk + 1e-6).sum()), "lost_mm_max": float(((ut - uk) * L).max()),
        "rays_move_short_of_truth": int((ut > um + 1e-6).sum()),
        "move_vs_truth_mm_max": float(((ut - um) * L).max()),
        "fast_refused_by_mesh": int(sum(not r["fast_ok"] for r in rows)),
        "move_refuses_fast_stop": int(sum(not r["move_ok"] for r in rows)),
        "rays_fast_past_mesh": int((uf > um + 1e-6).sum()),
        "fast_short_of_mesh_mm": {"median": float(np.median((um - uf) * L)), "p90": float(np.percentile((um - uf) * L, 90)),
                                  "max": float(((um - uf) * L).max()), "rays": int((um > uf + 1e-6).sum())},
        "stop_m_kinds": {k: int(sum(r["stop_m_kind"] == k for r in rows)) for k in {r["stop_m_kind"] for r in rows}},
    }


def _short(name: str) -> str:
    if name.startswith("legs/leg_"):
        leg, _, rest = name[len("legs/leg_"):].partition("/")
        return f"L{leg} {rest}"
    return name


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("-n", type=int, default=400)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("-o", "--out", default="design/out/wall/phase1.json")
    a = ap.parse_args(argv)
    D = rays(a.n, a.seed)
    jobs = [(k, D[k], a.seed * 100003 + k) for k in range(a.n)]
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    rows, t0 = [], time.time()
    with get_context("spawn").Pool(a.workers, initializer=_init) as pool:
        for r in pool.imap_unordered(_ray, jobs):
            rows.append(r)
            if len(rows) % 20 == 0:
                print(f"{len(rows)}/{a.n} rays, {time.time() - t0:.0f} s", flush=True)
    rows.sort(key=lambda r: r["k"])
    s = summary(rows)
    out.write_text(json.dumps({"summary": s, "rays": rows}, indent=1))
    print(json.dumps(s, indent=1))


if __name__ == "__main__":
    main()
