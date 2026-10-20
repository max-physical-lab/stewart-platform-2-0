"""Coverage of one platform rig (design/evaluate.mjs) on the Python collider:
how far it moves from home in every direction before a constraint stops it,
which constraint that is, and how well-conditioned it is on the way.

Pose space is normalized by HALF: s = 1 along a direction is the task
workspace edge (±25 mm, ±15° tilt, ±20° yaw). Along each ray the platform
walks from home (branch continuity, space/platform.py) in STEP and stops at
the first of: a leg out of reach / IK branch jump, a joint past its swept
range, a part collision, or clearance below CLEAR; then `refine`
bisections (s resolution STEP/2^refine). Only the top plate is designed, so
each stop is classed: 'design' = the plate layout's fault (legs hitting
each other, anything touching the plate or a mount, or a branch jump);
'range' = a motion-range limit of the fixed leg/drive design (one leg's own
parts, joint ranges, leg vs frame, reach). Stability is the Jacobian of
crank angles w.r.t. pose (rotations scaled by L): σ_min = worst-direction
stiffness factor (platform stiffness = k_motor·σ²), κ = σ_max/σ_min.

The arithmetic is the JS's step for step (the same s samples, the same
first stop); the collider is coal on the exact meshes (space/collide.py)
where the JS used three-mesh-bvh, and σ comes from numpy's SVD where the JS
ran Jacobi on JᵀJ (≤ 1e-12 relative at these κ).
"""

from __future__ import annotations

import math
import re

import numpy as np

from design.method.poses import HALF
from design.method.rayconst import S_MAX, STEP
from space.collide import CLEAR, on_meshes
from space.jsjson import hypot
from space.platform import Platform

# A study result's coverage fields: evaluate()'s output + the bisection depth it ran with.
COVERAGE = ["valid", "faults", "sMin", "sMean", "sigmaMinWorst", "kappaWorst", "home", "rays", "refine"]
L = 100  # mm, characteristic length for rotations
DEG = math.pi / 180
ZERO = [0, 0, 0, 0, 0, 0]


def directions(n: int = 20, seed: int = 11) -> list:
    """12 axis directions + n seeded random combined ones (unit, normalized space)."""
    out: list[list[float]] = [[s if i == k else 0 for i in range(6)] for k in range(6) for s in (1, -1)]
    x = seed

    def rnd():
        nonlocal x
        x = (x * 16807) % 2147483647
        return x / 2147483647 * 2 - 1
    while len(out) < 12 + n:
        d = [rnd() for _ in range(6)]
        m = hypot(*d)  # V8's Math.hypot: the same unit vectors, bit for bit
        if m > 0.3:
            out.append([v / m for v in d])
    return out


def jacobian(P: Platform, pose) -> dict:
    """σ_min and κ of d(crank angles)/d(pose) at pose (P solved there), by
    central differences from P's state on its branches."""
    h, probes = 1e-3, []
    for k in range(6):
        step = h if k < 3 else h / L / DEG
        for sign in (1, -1):
            p = list(pose)
            p[k] += sign * step
            probes.append(p)
    _, r = P._attempt(np.array(probes, float), P.qs, P.branches)
    if not r["ok"].all():
        raise RuntimeError(f"jacobian probe unreachable at {probes[int(np.argmin(r['ok'].all(-1)))]}")
    q = r["q"][:, :, 0]
    J = ((q[0::2] - q[1::2]) / (2 * h)).T  # legs × pose axes
    sv = np.sort(np.linalg.svd(J, compute_uv=False))
    return {"sigmaMin": float(sv[0]), "kappa": float(sv[5] / sv[0])}


DESIGN_KINDS = {"leg-leg", "leg-plate", "mount-mount", "plate-frame"}
_MOUNT = re.compile(r"^legs/leg_\d+/mount/")


def _on_plate(name: str) -> bool:
    return name.startswith("platform/") or bool(_MOUNT.match(name))


def cls(x: dict) -> str:
    k = x["kind"]
    return "design" if k != "joint" and (k in DESIGN_KINDS or _on_plate(x["a"]) or _on_plate(x["b"])) else "range"


def violation(P: Platform, C, limits, pose, clear: float = CLEAR):
    """First violated constraint at pose (None if fine); design faults first."""
    r = P.solve(pose)
    if not r.ok:
        jump = bool(r.jump.any())
        return {"type": "branch" if jump else "reach", "cls": "design" if jump else "range",
                "legs": [i for i, ok in enumerate(r.legs_ok) if not ok]}
    rep = C.check(C.placement.pose_state(r), clear, limits)
    first = lambda xs: sorted(xs, key=lambda x: cls(x) != "design")[0] if xs else None  # noqa: E731 (stable)
    c, n = first(rep["collisions"]), first([x for x in rep["near"] if x["d"] < on_meshes(clear, x.get("slack"))])  # mesh distances
    if c and (cls(c) == "design" or not n or cls(n) != "design"):
        if c["kind"] == "joint":
            return {"type": "joint", "cls": "range", "leg": c["leg"], "joint": c["joint"], "a": c["a"], "b": c["b"]}
        return {"type": "collision", "cls": cls(c), "kind": c["kind"], "a": c["a"], "b": c["b"]}
    if n:
        return {"type": "clearance", "cls": cls(n), "kind": n["kind"], "a": n["a"], "b": n["b"], "d": float(n["d"])}
    return None


def reclassify(res: dict) -> dict:
    """Stop classes, validity and fault count of a stored result re-derived
    with the current rule. Only each ray's stored stop is reclassified: where
    the old rule picked a range stop and a design stop sat at the same pose,
    the design stop is lost, so a reused result can undercount faults."""
    fix = lambda st: {**st, "cls": cls(st)} if st and st["type"] in ("collision", "clearance") else st  # noqa: E731
    home = res.get("home") and {**res["home"], "violation": fix(res["home"]["violation"])}
    rays = [{**r, "stop": fix(r["stop"])} for r in res["rays"]]
    faults = sum(1 for r in rays if r["stop"] and r["stop"]["cls"] == "design")
    return {**res, "home": home, "rays": rays, "faults": faults,
            "valid": not (home and home["violation"]) and faults == 0}


def walk(P: Platform, C, limits, d, home, refine: int = 3, half=HALF, clear: float = CLEAR) -> dict:
    """One ray from home (home = the home violation, None if clear): out in
    STEP to the first violation, then `refine` bisections; the stop is the
    violation at the last violated sample. Stability at s = 0.5 and 1."""
    P.reset()
    at = lambda s: [v * s * h for v, h in zip(d, half)]  # noqa: E731
    ok, stop, stab = 0, home, []
    if not home:
        s = STEP
        while s <= S_MAX + 1e-9:  # accumulated as the JS's: the same samples
            v = violation(P, C, limits, at(s), clear)
            if v:
                stop = v
                break
            ok = s
            if abs(s - 0.5) < 1e-9 or abs(s - 1) < 1e-9:
                stab.append(jacobian(P, at(s)))
            s += STEP
        if stop:
            lo, hi = ok, ok + STEP
            for _ in range(refine):
                P.reset()
                P.solve(at(lo))
                mid = (lo + hi) / 2
                v = violation(P, C, limits, at(mid), clear)
                if v:
                    hi, stop = mid, v
                else:
                    lo = mid
            ok = lo
    return {"dir": list(d), "s": ok, "stop": stop, "stab": stab}


def _plain_sum(xs) -> float:
    """Left to right, as JS's reduce (Python's sum compensates: other last bits)."""
    t = 0
    for x in xs:
        t += x
    return t


def evaluate(rig: dict, C, limits, dirs=None, refine: int = 3) -> dict:
    """Every ray of dirs (default directions()) from home -> the coverage
    fields (COVERAGE but refine). limits: space.limits.Limits on the leg
    tables (no partners: a variant moves the plate and the frame)."""
    dirs = directions() if dirs is None else dirs
    P = Platform(rig)
    home = violation(P, C, limits, ZERO)
    home_j = jacobian(P, ZERO)
    rays = [walk(P, C, limits, d, home, refine) for d in dirs]
    stab = [home_j, *(x for r in rays for x in r["stab"])]
    faults = sum(1 for r in rays if r["stop"] and r["stop"]["cls"] == "design")
    return {
        "valid": (not home and faults == 0) if rays else None,  # None: home only, no verdict
        "faults": faults,
        "sMin": min(r["s"] for r in rays) if rays else None,
        "sMean": _plain_sum(r["s"] for r in rays) / len(rays) if rays else None,
        "sigmaMinWorst": min(x["sigmaMin"] for x in stab),
        "kappaWorst": max(x["kappa"] for x in stab),
        "home": {"violation": home, **home_j},
        "rays": rays,
    }
