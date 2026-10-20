"""The conditioning of the machine's motion space (mech/singular.py) on rays from home.

    uv run python -m mech.singmap [-n 400] [--seed 7] [--workers N] [-o design/out/singular/map.jsonl]
    uv run python -m mech.singmap --volume 200000 [--seed 7] [--shard i/k] [-o design/out/singular/volume.jsonl]

Each ray leaves home along a direction of the task box (design/method/poses.py
HALF: s = 1 is ±25 mm, ±15° tilt, ±20° yaw; the 12 axis directions, then
seeded uniform ones) and walks the machine's motion space (space/space.py
segment: the operational error ball, certified) to its stop; every pose on the
way is in the space. The ray is sampled every DS in s from home to the stop and
then, past it, on the kinematics alone (IK on the branch, no joint table, no
meshes) until a leg cannot close: how far the nearest singularity lies beyond
the wall. A sample: s, pose, mech/singular.py's metrics, the gravity torque
(mech/dynamics.py g, N·m at the crank) and its share of the crank's ceiling.
One JSON line a ray. --volume N: N poses uniform in the box of the space's
extents (motion_space.json), each checked from zero (the mesh test with the
error ball, space/space.py check), the metrics of those inside: one line a pose.
"""

from __future__ import annotations

import argparse
import json
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from design.method.poses import HALF
from space.cores import count, workers

from .singular import metrics

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "design" / "out" / "singular" / "map.jsonl"
S_FAR, DS, DS_PAST = 8.0, 0.1, 0.05  # s: the ray's target, the sampling inside, past the wall
KEEP = ("sA", "fRod", "tauPerN", "worst", "tauTop", "worstTop", "complTop", "complDir", "tauAxis", "bRel", "bLeg", "upperDeg", "lowerDeg", "sJq", "kJq")
_ctx: dict = {}


def directions(n: int, seed: int) -> np.ndarray:
    """12 axis directions, then n − 12 uniform on the unit 6-sphere (normalized by HALF)."""
    ax = np.concatenate([np.eye(6), -np.eye(6)])
    g = np.random.default_rng(seed).standard_normal((max(0, n - 12), 6))
    return np.concatenate([ax, g / np.linalg.norm(g, axis=1, keepdims=True)])[:n]


def _init() -> None:
    from mech.dynamics import Dynamics  # noqa: PLC0415
    from mech.model import mech_model  # noqa: PLC0415
    from space.collide import Collider  # noqa: PLC0415
    from space.error import ERR  # noqa: PLC0415
    from space.limits import Limits  # noqa: PLC0415
    from space.platform import Platform  # noqa: PLC0415
    from space.scene import ASSETS, load_scene  # noqa: PLC0415
    from space.space import Space  # noqa: PLC0415
    scene = load_scene()
    rig = scene.rig
    limits = Limits(json.loads((ASSETS / "joint_limits.json").read_text()), rig, scene.catalog)
    mech = mech_model(load_scene(meshes="render").meshes, scene.catalog, rig)
    sv = json.loads((ASSETS / "servo.json").read_text())
    fixed = sv["fixed"]
    from .singular import drive_loop  # noqa: PLC0415
    _ctx["kc"] = drive_loop(mech, sv["params"], fixed)
    ms = json.loads((ASSETS / "motion_space.json").read_text())
    home = np.array(ms["home"]["pose"], float)
    K = Platform(rig)
    from .singular import plate_top  # noqa: PLC0415
    _ctx.update(top=plate_top(ASSETS / "stewart.xml"), box=np.array([[e["min"], e["max"]] for e in ms["extents"]]))
    _ctx.update(err=ERR, sp=Space(rig, Collider(scene), limits, err=ERR), K=K, dyn=Dynamics(K, mech), home=home,
                ceiling=fixed["tau_max"] * mech.ratio * mech.efficiency)


def sample(P, pose) -> dict | None:
    """One pose's metrics (P solved there on the walked branch) and its gravity load, or None (no closure)."""
    r = P.solve(pose)
    if not r.ok:
        return None
    try:
        dm = _ctx["dyn"].model(np.asarray(pose, float))
    except Exception:  # noqa: BLE001 — a finite-difference neighbor out of reach: no dynamics there
        dm = None
    k, c = _ctx["kc"]
    m = metrics(P, r, pose, k, None if dm is None else dm["M"], _ctx["top"], c)
    out = {kk: (round(m[kk], 6) if isinstance(m[kk], float) else np.round(m[kk], 4).tolist() if isinstance(m[kk], list)
                else m[kk]) for kk in KEEP if kk in m}
    if dm is not None:
        dx = np.linalg.solve(m["Jq"], dm["g"]) / k  # gravity's sag under the servo springs: Δq = g/k, Δx = Jq⁻¹Δq (SI)
        rho = _ctx["err"]["rho"]
        out["sagMm"] = round(float(1e3 * np.linalg.norm(dx[:3]) + rho * np.abs(dx[3:]).sum()), 4)  # the error ball's measure
        out["sag"] = np.round(np.concatenate([1e3 * dx[:3], np.degrees(dx[3:])]), 4).tolist()
        g = np.abs(dm["g"]).max()
        out.update(gTau=round(float(g), 5), gShare=round(float(g / _ctx["ceiling"]), 5),
                   fLow=round(m["fn"][0], 3), zLow=round(m["zeta"][0], 4))
    return out


def at(offsets: dict) -> dict:
    """sample() at home + each offset (a study's reached setpoints), from zero on the walked branch: {name: metrics}."""
    if not _ctx:
        _init()
    out = {}
    for name, off in offsets.items():
        _ctx["K"].reset()
        m = sample(_ctx["K"], _ctx["home"] + np.asarray(off, float))
        if m is not None:
            out[name] = {k: v for k, v in m.items() if k not in ("worst", "worstTop", "complDir")}
    return out


def ray(job) -> dict:
    i, d = job
    sp, K, home = _ctx["sp"], _ctx["K"], _ctx["home"]
    span = d * np.array(HALF)
    P = sp.platform()
    P.reset()
    if not P.solve(home).ok:
        raise RuntimeError("home does not close")
    w0 = time.perf_counter()
    got = sp.segment(P, home + S_FAR * span)
    s_stop = float(got["u"]) * S_FAR
    from space.kinematic import stop_text  # noqa: PLC0415
    rows = []
    K.reset()
    K.solve(home)
    for s in np.append(np.arange(0.0, s_stop, DS), s_stop):  # inside: certified
        m = sample(K, home + s * span)
        if m is None:
            break
        rows.append({"s": round(float(s), 4), "in": True, **m})
    s = s_stop
    while s < S_FAR * 2:  # past the wall: the kinematics alone, until a leg cannot close
        s += DS_PAST
        m = sample(K, home + s * span)
        if m is None:
            break
        rows.append({"s": round(float(s), 4), "in": False, **m})
    _ctx["dyn"].P.reset()
    return {"i": i, "dir": d.round(6).tolist(), "sStop": round(s_stop, 4), "stop": stop_text(got["stop"]),
            "sReach": round(float(s), 4), "wall": round(time.perf_counter() - w0, 2), "samples": rows}


def point(job) -> list:
    """A chunk of the volume sample: (seed, n) -> the lines of the poses inside the space."""
    seed, n = job
    sp, box = _ctx["sp"], _ctx["box"]
    P, out = sp.platform(), []
    rng = np.random.default_rng(seed)
    for pose in box[:, 0] + rng.random((n, 6)) * (box[:, 1] - box[:, 0]):
        P.reset()
        if sp.check(P, pose)["stop"] is None:
            _ctx["K"].reset()
            m = sample(_ctx["K"], pose)
            if m is not None:
                out.append({"pose": pose.round(4).tolist(), **m})
    return out


def volume(a) -> None:
    chunks = [(a.seed * 100003 + k, 500) for k in range((a.volume + 499) // 500)][a.shard[0]::a.shard[1]]
    w0, n = time.perf_counter(), 0
    with ProcessPoolExecutor(a.workers or workers(), initializer=_init) as ex, a.out.open("w") as f:
        for k, rows in enumerate(ex.map(point, chunks)):
            for r in rows:
                f.write(json.dumps(r) + "\n")
            n += len(rows)
            print(f"chunk {k + 1}/{len(chunks)}: {n} inside of {(k + 1) * 500} ({time.perf_counter() - w0:.0f} s)", flush=True)
    print(f"-> {a.out}")


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("-n", type=int, default=400)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--workers", type=count, default=None)
    ap.add_argument("--volume", type=int, default=0, help="N poses uniform in the extents' box (not rays)")
    ap.add_argument("--shard", type=lambda x: tuple(int(v) for v in x.split("/")), default=(0, 1),
                    help="i/k: this run takes chunks (rays) i, i + k, … (0-based): the shards' lines are disjoint")
    ap.add_argument("-o", "--out", type=Path, default=OUT)
    a = ap.parse_args()
    a.out.parent.mkdir(parents=True, exist_ok=True)
    if a.volume:
        return volume(a)
    jobs = list(enumerate(directions(a.n, a.seed)))[a.shard[0]::a.shard[1]]
    w0 = time.perf_counter()
    with ProcessPoolExecutor(a.workers or workers(), initializer=_init) as ex, a.out.open("w") as f:
        for r in ex.map(ray, jobs):
            f.write(json.dumps(r) + "\n")
            f.flush()
            print(f"ray {r['i']:4} s {r['sStop']:.2f} ({r['stop'][:40]}) reach {r['sReach']:.2f} "
                  f"sA min {min(x['sA'] for x in r['samples']):.3f} ({r['wall']:.0f} s)", flush=True)
    print(f"-> {a.out} ({time.perf_counter() - w0:.0f} s)")


if __name__ == "__main__":
    main()
