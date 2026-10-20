"""Ray evaluation by root finding (the `root` method of a fidelity level).

Along a ray s ↦ pose(s) = s·d∘half, the IK-side constraints — reach, branch
continuity, every joint inside its swept range (joint_limits.json) — need
no meshes: their first violation is found by a fine march and bisection to
TOL in s (ik_root). Joint margins are continuous (degrees to the nearer
limit); reach and branch are where the closed-form IK stops existing or
jumps.

The meshes then only verify the stretch below that root: collision checks at
s = verify, 2·verify, … (and 0.5, 1 for the stability samples) below the IK
stop, one at the last IK-clear s, and one at the IK stop itself, whose
violated side tells whether a mesh contact is there too (a plate-caused one
is reported first, as in design/coverage.py). A mesh violation found at a
sample is bracketed by the last clear sample and bisected to STEP/2^refine,
as the walk does. With verify = STEP the mesh samples are the walk's own, so
every mesh stop is found in the same bracket; an IK stop gets its exact root
instead of a bisection (refine mesh checks saved per IK-limited ray).

ik_root's s is also an upper bound of the ray's s at any fidelity, within
TOL (a mesh sample can fall in (ik.s, ik.hi)): the IK constraints are a
subset of all constraints.

`refined` (in the result): whether s came out of a bisection, the only step
that uses refine. An unrefined ray is the same at every refine (same
samples, same checks); a refined one at a higher refine continues the same
halvings, so its s there lies in [s, hi) — `hi` (in the result): the
bisection's last violated s, <= s + STEP/2^refine (certbound.py). One
bisection is empty: a clear sample in (ik.s, ik.hi) above a violating ik.s
gives s > hi, the same s at every refine.
P: space.platform.Platform; C: space.collide.Collider; limits:
space.limits.Limits; violation, jacobian: design/coverage.py.
"""

from __future__ import annotations

import math

from space.jsjson import fixed

from .rayconst import S_MAX, STEP, TOL

H = 0.02  # IK march step (s)
DEG = math.pi / 180


def joint_margin(table, q) -> dict:
    """Smallest margin (deg) of any limited joint to its swept range: < 0 = past it."""
    best = {"m": math.inf}
    for leg, row in enumerate(table):
        for j, x in enumerate(q[leg]):
            t, d = row[j], x / DEG
            if t.get("min") and d - t["min"]["q"] < best["m"]:
                best = {"m": d - t["min"]["q"], "leg": leg, "joint": t["joint"], "lim": t["min"]}
            if t.get("max") and t["max"]["q"] - d < best["m"]:
                best = {"m": t["max"]["q"] - d, "leg": leg, "joint": t["joint"], "lim": t["max"]}
    return best


def _failed(r) -> dict:
    jump = bool(r.jump.any())
    return {"type": "branch" if jump else "reach", "cls": "design" if jump else "range",
            "legs": [i for i, ok in enumerate(r.legs_ok) if not ok]}


def ik_violation(P, table, at, s):
    """None if every IK constraint holds at s, else the violation."""
    r = P.solve(at(s))
    if not r.ok:
        return _failed(r)
    j = joint_margin(table, r.q)
    return {"type": "joint", "cls": "range", "leg": j["leg"], "joint": j["joint"], "a": j["lim"]["a"], "b": j["lim"]["b"]} \
        if j["m"] < 0 else None


def _ray(d, half):
    return lambda s: [v * s * half[i] for i, v in enumerate(d)]


def ik_root(P, table, d, half, s_max=S_MAX) -> dict:
    """First IK violation along the ray: {s: last clear s, hi: first violated
    s (s + TOL), stop} or {s: s_max, hi: None, stop: None}. Leaves P at s."""
    at = _ray(d, half)
    P.reset()
    lo, hi, stop, k = 0.0, None, None, 1
    while lo < s_max - 1e-12:
        s = min(k * H, s_max)
        if v := ik_violation(P, table, at, s):
            hi, stop = s, v
            break
        lo, k = s, k + 1
    if not stop:
        return {"s": s_max, "hi": None, "stop": None}
    assert hi is not None  # a stop sets hi
    P.solve(at(lo))  # back to the clear side (a joint violation leaves P past it)
    while hi - lo > TOL:
        mid = (lo + hi) / 2
        if v := ik_violation(P, table, at, mid):
            hi, stop = mid, v
            P.solve(at(lo))
        else:
            lo = mid
    return {"s": lo, "hi": hi, "stop": stop}


def _bisect(P, viol, at, lo, hi, stop, res):
    """Bisect a mesh violation in (lo, hi] (hi violated) to res."""
    while hi - lo > res * (1 + 1e-9):
        P.reset()
        P.solve(at(lo))
        mid = (lo + hi) / 2
        if v := viol(at(mid)):
            hi, stop = mid, v
        else:
            lo = mid
    return {"s": lo, "stop": stop, "hi": hi}


def root_ray(P, C, limits, d, home, refine=3, half=None, clear=1.5, verify=STEP, s_max=S_MAX) -> dict:
    """One ray, root method -> {dir, s, stop, stab, refined, hi} (coverage.walk's shape; hi only when refined)."""
    from design.coverage import jacobian, violation  # noqa: PLC0415
    if home:
        return {"dir": d, "s": 0, "stop": home, "stab": [], "refined": False}
    at, res = _ray(d, half), STEP / 2 ** refine

    def viol(pose):
        return violation(P, C, limits, pose, clear)
    ik = ik_root(P, limits.table, d, half, s_max)

    def below(s):  # strictly below the IK stop, or up to s_max
        return s < ik["hi"] - 1e-9 if ik["hi"] else s <= s_max + 1e-9
    samples, k = [], 1
    while below(k * verify):
        samples.append(float(fixed(k * verify, 12)))
        k += 1
    for s in (0.5, 1, *([] if ik["hi"] else [s_max])):
        if below(s) and not any(abs(x - s) < 1e-9 for x in samples):
            samples.append(s)
    samples.sort()
    P.reset()
    lo, stab = 0, []
    for s in samples:
        if v := viol(at(s)):
            return {"dir": d, **_bisect(P, viol, at, lo, s, v, res), "stab": stab, "refined": True}
        lo = s
        if abs(s - 0.5) < 1e-9 or abs(s - 1) < 1e-9:
            stab.append(jacobian(P, at(s)))
    if not ik["hi"]:
        return {"dir": d, "s": lo, "stop": None, "stab": stab, "refined": False}
    # the meshes over the rest of the stretch: at the last IK-clear s (always solvable)
    P.reset()
    P.solve(at(lo))
    if v0 := viol(at(ik["s"])):
        return {"dir": d, **_bisect(P, viol, at, lo, ik["s"], v0, res), "stab": stab, "refined": True}
    # at the IK stop (within TOL): a mesh contact there is reported first
    v = viol(at(ik["hi"]))
    stop = v if v and v["type"] in ("collision", "clearance") else (v or ik["stop"])
    return {"dir": d, "s": ik["s"], "stop": stop, "stab": stab, "refined": False}


__all__ = ["S_MAX", "STEP", "TOL", "ik_root", "root_ray", "joint_margin"]
