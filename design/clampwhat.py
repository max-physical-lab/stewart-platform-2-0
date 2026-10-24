"""Tilt-lever study: what the rod yokes' clamp_a is worth. The certified Balance tilt cone (balance/cone.py
certify_cone: golf pivot, FAST wall, E/CLEAR as built) on a motion space with the geometry changed in the
collision model only (design/clampcut.py); nothing is written to web/assets or motion_space.json.

    sh tools/lane.sh 2 uv run python -m design.clampwhat VARIANT... [--modes own cover] [--cap 25] -o out.jsonl

VARIANT: base | excl (no clamp_a × clamp_a pair) | exclall (clamp_a meets nothing of another leg) |
         excl_b / exclab (the same for clamp_b, or both) | cut:D (every clamp_a's facing face D mm back) |
         cutab:D (clamp_a and clamp_b both).
Each line: {variant, own, cap_certified, worst {theta, push}, binder (the stop just past the cap), t, nodes, cells}.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

from balance import cone
from balance.control import pivot
from balance.envelope import balance_pose
from balance.plant import Plant
from space.cleartables import require
from space.collide import CLEAR, Collider
from space.error import ERR
from space.limits import Limits
from space.need import finish
from space.project import ladder
from space.scene import ASSETS, load_scene
from space.space import FAST
from space.space import Space as _Space
from twin.space import _stop

from . import clampcut as cc


THETA = {"a": 11.3, "b": 19.0}  # deg: the tilt at which each clamp's partner contact is located (cut variants)


def _home() -> np.ndarray:
    return np.asarray(json.loads((ASSETS / "motion_space.json").read_text())["home"]["pose"], float)


def _pivot() -> np.ndarray:
    return np.asarray(pivot(Plant("golf", surveyed=False)), float)


def _is(part: str, *tags: str) -> bool:
    return any(part.endswith(f"rod_yoke/{t}") for t in tags)


def _other_legs(a: str, b: str) -> bool:
    return a.split("/")[1] != b.split("/")[1] if a.startswith("legs/") and b.startswith("legs/") else False


def build(variant: str):
    """-> (Space on the changed model, info dict)."""
    scene = load_scene()
    kind, _, arg = variant.partition(":")
    info: dict = {"variant": variant}
    drop = None
    if kind in ("cut", "cutab"):
        C0 = Collider(scene)
        home, c = _home(), _pivot()
        sp0 = _Space(scene.rig, C0)

        def state_at(th, ph):
            return C0.placement.pose_state(sp0.platform().solve(balance_pose(home, c, th, ph)))

        for tag in "a" if kind == "cut" else "ab":
            face = cc.facing(scene, C0, state_at, tag, THETA[tag])
            info[f"face_{tag}"] = {k: {"push": round(v["push"], 2), "d": round(v["d"], 3),
                                       "n": np.round(v["n"], 3).tolist()} for k, v in face.items()}
            scene = cc.shave(scene, face, float(arg), tag)
    elif kind in ("excl", "excl_b", "exclab", "exclall"):
        tags = {"excl": ("clamp_a",), "exclall": ("clamp_a",), "excl_b": ("clamp_b",), "exclab": ("clamp_a", "clamp_b")}[kind]
        if kind == "exclall":
            drop = lambda a, b: _other_legs(a, b) and (_is(a, *tags) or _is(b, *tags))  # noqa: E731
        else:
            drop = lambda a, b: _is(a, *tags) and _is(b, *tags) and _other_legs(a, b)  # noqa: E731
    elif kind != "base":
        raise SystemExit(f"unknown variant {variant}")
    file = json.loads((ASSETS / "joint_limits.json").read_text())
    limits = Limits(file, scene.rig, scene.catalog)
    require(scene, CLEAR)
    C = Collider(scene)
    if drop:
        info["dropped"] = len(cc.drop_pairs(C, drop))
    return _Space(scene.rig, C, limits, err=ERR), info


def certify(sp, own: bool, cap: float) -> dict:
    home, c = _home(), _pivot()
    t0 = time.time()
    res = cone.certify_cone(sp, home, c, cap, own=own)
    out = {"own": own, "t": round(time.time() - t0, 1),
           **{k: res[k] for k in ("ok", "cap_certified", "worst", "nodes", "cells")}}
    if res["worst"]:
        th, ph = res["worst"]["theta"], res["worst"]["push"]
        L, P = ladder(sp), sp.platform()
        assert sp.check(P, home, FAST)["stop"] is None
        s2 = P.save()
        for d in (0.0, 0.02, 0.05, 0.1, 0.2):
            P.restore(s2)
            st = L[1 if own else 0].check(P, balance_pose(home, c, th + d, ph), FAST)["stop"]
            if st is not None:
                out["binder"], out["binder_dth"] = _stop(finish(st))["text"], d
                break
    return out


def geometry(sp, tags="ab") -> dict:
    """Each clamp's volume (mm³, signed mesh volume) and bbox in the variant's collider: what a cut removed."""
    C, out = sp.collider, {}
    for n, p in enumerate(C.parts):
        if C.names[n].endswith(tuple(f"rod_yoke/clamp_{t}" for t in tags)) and \
                any(f"leg_{k}/" in C.names[n] for k in (0, 1)):
            t = p["V"][p["F"]]
            vol = float(np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])).sum() / 6)
            out[C.names[n]] = {"vol": round(vol, 1), "nF": len(p["F"]), "lo": p["V"].min(0).round(2).tolist(),
                               "hi": p["V"].max(0).round(2).tolist()}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("variants", nargs="+")
    ap.add_argument("--modes", nargs="+", choices=("own", "cover"), default=["own", "cover"])
    ap.add_argument("--cap", type=float, default=25.0)
    ap.add_argument("--geom", action="store_true", help="print the clamps' volumes and stop")
    ap.add_argument("-o")
    a = ap.parse_args(argv)
    for v in a.variants:
        sp, info = build(v)
        if a.geom:
            print(json.dumps({**info, "geom": geometry(sp)}), flush=True)
            continue
        for m in a.modes:
            row = {**info, **certify(sp, m == "own", a.cap)}
            print(json.dumps(row), flush=True)
            with Path(a.o or "/dev/null").open("a") as f:
                f.write(json.dumps(row) + "\n")


if __name__ == "__main__":
    sys.exit(main())
