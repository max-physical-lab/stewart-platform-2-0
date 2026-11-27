"""Pool worker (design/method/worker.mjs, ported): holds the built twin once
and the last few design scenes (rig, collider, platform; design/ops.py), and
runs tasks on them:
  rays       {design, dirs, refine, half, clear, method, verify, pairs} ->
             {home, rays}: each ray from home by the walk (design/coverage.py)
             or by root finding (rays.py); a violation at home stops every
             ray at s = 0. pairs: check only those part pairs along the rays
             ([a, b, kind], names stripped: pairs.py; the home check is full)
  ik         {design, dirs, half} -> {rays: [{s, stop}]}: each ray's IK-only stop
  worst      {design, seeds, half, clear, refine, verify, mesh} -> {worst}:
             least-reach direction by pattern search (sphere.py) on the IK-only
             s, or with mesh on the root-method s; then walked with the meshes
  home       {design, clear} -> {home}: the home pose only
  stiffness  {design, poses, each} -> worst stiffT, stiffR (IK only); each:
             per pose (design/fullmodel.py stiffness_each)
  full       {design, poses} -> full_model (masses, servo)
  limits     {design, leg} -> {row, joints}: that leg's joint_limits row with
             the joints its stretch invalidates swept again on the variant's meshes
Every task but limits takes `limits` (that table) for a stretched design. A
design that cannot be built answers {infeasible}. run(task) also answers
{ms} (the task's time) or {error}.
"""

from __future__ import annotations

import dataclasses
import json
import time
from collections import OrderedDict
from twin.legnames import root

HOME = [0, 0, 0, 0, 0, 0]
KEEP = 12  # design scenes kept (LRU)
_W: dict = {}  # this process's built twin, ops and scenes (init)


def init():
    from design.fullmodel import crank_stiffness  # noqa: PLC0415 — heavy: only in the workers
    from design.ops import Ops  # noqa: PLC0415
    from mech.model import mech_model  # noqa: PLC0415
    from space.limits import Limits  # noqa: PLC0415
    from space.scene import ASSETS, load_scene  # noqa: PLC0415
    scene = load_scene()
    file = json.loads((ASSETS / "joint_limits.json").read_text())
    Limits(file, scene.rig)  # a stale file -> raises
    servo = json.loads((ASSETS / "servo.json").read_text())["params"]
    _W.update(scene=scene, built=file["table"], servo=servo, ops=Ops(scene), designs=OrderedDict(),
              k=crank_stiffness(mech_model(load_scene(meshes="render").meshes, scene.catalog, scene.rig), servo))


def _get(design, table):
    from space.limits import Limits, leg_signature  # noqa: PLC0415
    from space.platform import Platform  # noqa: PLC0415

    from .spec import PARAMS, design_key  # noqa: PLC0415
    key, same = design_key(design), "/".join(f"{k}={design[k]!r}" for k in PARAMS if k in design)  # exact values
    ds = _W["designs"]
    if key in ds:
        x = ds[key]
        if x["same"] != same:
            raise RuntimeError(f"worker: {same} and {x['same']} share a key (the evaluator gives every task its key's design)")
        ds.move_to_end(key)
        return x
    d = _W["ops"].build(design)
    if isinstance(d, dict):
        x = {**d, "same": same}
    else:
        x = {"d": d, "C": None, "P": Platform(d.rig), "home": {}, "same": same,
             "limits": Limits({"signature": leg_signature(d.rig), "table": table or _W["built"]}, d.rig)}
    ds[key] = x
    if len(ds) > KEEP:
        ds.popitem(last=False)
    return x


def _collider(x):
    from space.collide import Collider  # noqa: PLC0415
    if x["C"] is None:
        x["C"] = Collider(x["d"], cache=_W["ops"].cache)
    return x["C"]


def _home(x, clear):
    from design.coverage import jacobian, violation  # noqa: PLC0415
    if clear not in x["home"]:
        C, P = _collider(x), x["P"]
        P.reset()
        x["home"][clear] = {"violation": violation(P, C, x["limits"], HOME, clear), **jacobian(P, HOME)}
    return x["home"][clear]


class _Sub:
    """The collider checked on the deciding part pairs only (the proxy level).
    A pair naming a part this design lacks (crank/extension_study exists only
    past the built e) decides nothing here, as in the JS."""

    def __init__(self, C, pairs):
        from .pairs import strip  # noqa: PLC0415
        want = {f"{a}|{b}|{k}" for a, b, k in pairs} | {f"{b}|{a}|{k}" for a, b, k in pairs}
        self.C, self.placement = C, C.placement
        self.idx = C.subset(lambda A, B, kind: f"{strip(A['name'])}|{strip(B['name'])}|{kind}" in want)

    def check(self, state, margin, limits=None):
        return self.C.check(state, margin, limits, subset=self.idx)


def _sub(x, pairs):
    key = json.dumps(pairs)
    x.setdefault("sub", {})
    if key not in x["sub"]:
        x["sub"][key] = _Sub(_collider(x), pairs)
    return x["sub"][key]


def _sweep(design, leg):
    from space.collide import Collider  # noqa: PLC0415
    from space.limits import sweep_limits  # noqa: PLC0415
    ops, built = _W["ops"], _W["built"]
    s = ops.shape({**ops.built, **design})
    if isinstance(s, dict):  # infeasible: never used
        return {"row": built[leg], "joints": []}
    joints = list(s.resweep or [])
    own = dataclasses.replace(s, catalog={**s.catalog, "parts": [p for p in s.catalog["parts"]
                                                                 if p["name"].startswith(f"{root(leg)}/")]})
    swept = sweep_limits(Collider(own, cache=ops.cache), which=lambda lg, j: lg == leg and j in joints)
    return {"row": [swept[leg][j] if swept[leg][j] is not None else b for j, b in enumerate(built[leg])], "joints": joints}


def _run(task):
    from design.coverage import walk  # noqa: PLC0415
    from design.fullmodel import full_model, stiffness, stiffness_each  # noqa: PLC0415
    from design.ops import materialize, shape_of  # noqa: PLC0415

    from .rays import ik_root, root_ray  # noqa: PLC0415
    from .sphere import minimize  # noqa: PLC0415
    if task["kind"] == "limits":
        return _sweep(task["design"], task["leg"])
    if bool(task.get("limits")) != bool(shape_of(task["design"], _W["ops"].built)):
        raise RuntimeError("a stretched design needs its swept limits (and only it)")
    x = _get(task["design"], task.get("limits"))
    if "infeasible" in x:
        return {"infeasible": x["infeasible"]}
    d, P, lim = x["d"], x["P"], x["limits"]
    kind = task["kind"]
    if kind == "home":
        return {"home": _home(x, task["clear"]), "plateRadius": d.plate_radius}
    if kind == "rays":
        h = _home(x, task["clear"])
        C = _sub(x, task["pairs"]) if task.get("pairs") is not None else _collider(x)  # [] (as the JS): no pair decides
        o = {"refine": task["refine"], "half": task["half"], "clear": task["clear"]}

        def ray(dr):
            if task["method"] == "root":
                return root_ray(P, C, lim, dr, h["violation"], verify=task["verify"], **o)
            return walk(P, C, lim, dr, h["violation"], **o)
        return {"home": h, "rays": [ray(dr) for dr in task["dirs"]], "plateRadius": d.plate_radius}
    if kind == "worst":
        h = _home(x, task["clear"])
        o = {"refine": task["refine"], "half": task["half"], "clear": task["clear"], "verify": task["verify"]}
        f = ((lambda dr: root_ray(P, _collider(x), lim, dr, h["violation"], **o)["s"]) if task["mesh"]
             else (lambda dr: ik_root(P, lim.table, dr, task["half"])["s"]))
        w = minimize(f, task["seeds"], **({"budget": 150} if task["mesh"] else {}))
        m = root_ray(P, _collider(x), lim, w["dir"], h["violation"], **o)
        return {"worst": {**w, "mesh": {"s": m["s"], "stop": m["stop"]}}}
    if kind == "ik":
        return {"rays": [ik_root(P, lim.table, dr, task["half"]) for dr in task["dirs"]]}
    if kind == "stiffness":
        return {"stiffness": (stiffness_each if task.get("each") else stiffness)(d.rig, task["poses"], _W["k"])}
    if kind == "full":
        return {"full": full_model(materialize(d), d.catalog, d.rig, _W["servo"], task["poses"])}
    raise RuntimeError(f"unknown task kind {kind}")


def run(task: dict) -> dict:
    t = time.perf_counter()
    try:
        out = _run(task)
    except Exception as e:  # noqa: BLE001 — the pool fails the task with it
        out = {"error": f"{type(e).__name__}: {e}"}
    return {**out, "ms": 1e3 * (time.perf_counter() - t)}
