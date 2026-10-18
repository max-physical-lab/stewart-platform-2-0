"""The parity gate of the Python motion space against the JS one (until the JS
is gone): the two motion_space.json for the same geometry, and the JS's
walks of the Python tasks' certified paths (tests/js_certify.mjs).

    uv run python -m space.parity <python.json> <js.json> <tasks.json> <js_certify.json>
    uv run python -m space.parity limits <python joint_limits.json> <js joint_limits.json>

  signature  equal
  certified  every Python task's path walked by the JS from zero at the
             certify step. The JS's bounds differ (looser pieces and spheres,
             first order at the extremes only), so it may stop short: where
             it does, the oracle below must find that segment clean
  oracle     (the slow part: the space in this process; space/oracle.py)
             from the JS's stop to the path's next point, every 2 mm/deg, the
             real ball's boundary (3 × 200 samples and the 12 extremes): the
             IK and the full exact check (every pair, the joint tables) clean
             at each; at every task's path vertex the same, 3 × 600 at its end
  extents    each a lower bound, so Python's at least the JS's (less SLACK),
             or the oracle refutes the JS's pose (its bounds were first order
             at the twelve extremes only: a leg leaving its reach, or the
             nearest features changing, between them); farther is the better
             search, listed
  home       the same z0 (or a tie); each base's cone and area at least the
             JS's (less CONE, AREA), or the oracle refutes the JS's cone there
             (every direction walked to it)
  crank      the ctrlrange holds every angle the JS certified, unless one of
             its extents was refuted (its poses are the envelope's; which leg's
             angles came from which pose the JS does not record, so any)
  limits     the two joint_limits.json equal in every value but the partner
             tables' centers (midpoints of a free range, from rotations in
             another float order), which agree to CENTER
Exit 1 if a gate fails.
"""

from __future__ import annotations

import json
import sys

import numpy as np

from .home import TIE

POSE = 0.01  # mm / deg: a walk's end, the boundary's resolution (TOL) and its rounding
SLACK = 0.05  # mm / deg an extent may fall short of the JS's: two climbs' stops on one boundary
CONE, AREA = 0.02, 3e-3  # deg; relative
CENTER = 1e-12  # mm / deg
AXES = ["x", "y", "z", "roll", "pitch", "yaw"]


def limits_gate(py: dict, js: dict) -> list:
    fails, worst = [], 0.0

    def same(a, b, at):
        nonlocal worst
        if isinstance(a, dict) and isinstance(b, dict) and a.keys() == b.keys():
            for k in a:
                if at.startswith("partners.table") and k == "center" and isinstance(a[k], float):
                    worst = max(worst, abs(a[k] - b[k]))
                    if not abs(a[k] - b[k]) <= CENTER:
                        fails.append(f"joint_limits {at}.center: {a[k]} vs {b[k]}")
                else:
                    same(a[k], b[k], f"{at}.{k}" if at else k)
        elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
            for n, (x, y) in enumerate(zip(a, b)):
                same(x, y, f"{at}[{n}]")
        elif a != b:
            fails.append(f"joint_limits {at}: {a} vs {b}")

    same(py, js, "")
    print(f"joint_limits: {'equal' if not fails else f'{len(fails)} differences'}; partner centers within {worst:.1e}")
    return fails


def gate(py: dict, js: dict, tasks: dict, walks: dict, oracle=None, refute=None) -> list:
    """walks: tests/js_certify.mjs's {signature, walks}; oracle(task, walk) ->
    a failure text or None (where the JS stops short); refute(paths, skip) ->
    the oracle's failure on the first of the paths (from zero) its IK walks,
    or None (where the JS claims more; skip: space/oracle.py refute's)."""
    fails, refuted = [], []
    z = np.zeros(6)

    def refuted_by(what, paths, skip=None):
        why = refute(paths, skip) if refute else None
        if why:
            refuted.append(what)
            print(f"  the JS's {what} fails the oracle: {why}")
        return why
    sigs = {py["signature"], js["signature"], tasks["signature"], walks["signature"]}
    if len(sigs) != 1:
        fails.append(f"signature: python {py['signature']}, js {js['signature']}, tasks {tasks['signature']}, "
                     f"js walks {walks['signature']}")
    if [t["task"] for t in tasks["tasks"]] != [w["task"] for w in walks["walks"]]:
        fails.append("the JS walked other tasks than the Python run's (js_certify on another tasks file?)")
        return fails
    for t, w in zip(tasks["tasks"], walks["walks"]):
        off = float(np.abs(np.subtract(w["pose"], t["pose"])).max())
        if w["reached"] == w["of"] and off <= POSE:
            print(f"certified {t['task']:<9} by the JS: all {w['of']} segments")
            continue
        why = oracle(t, w) if oracle else "no oracle run"
        print(f"certified {t['task']:<9} the JS stops at {w['reached']}/{w['of']} ({w['stop'] or 'free'}): "
              f"{why or 'the oracle finds it clear'}")
        if why:
            fails.append(f"certified {t['task']}: {why}")
    print(f"{'axis':<6} {'python':>19} {'js':>19}   Δ (+: python farther)")
    for k, (p, j) in enumerate(zip(py["extents"], js["extents"])):
        lo, hi = j["min"] - p["min"], p["max"] - j["max"]
        print(f"{AXES[k]:<6} {p['min']:9.3f} {p['max']:9.3f} {j['min']:9.3f} {j['max']:9.3f}   {lo:+.3f} {hi:+.3f}"
              f"   by {p['by']['min']}/{p['by']['max']} vs {j['by']['min']}/{j['by']['max']}")
        for side, d in (("min", lo), ("max", hi)):
            q = np.array(j["at"][side], float)
            if d < -SLACK and not refuted_by(f"{side} {AXES[k]} {j[side]}", [[z, q], [z, np.array(js["home"]["pose"]), q]]):
                fails.append(f"extent {side} {AXES[k]}: python {p[side]}, js {j[side]} ({d:+.3f})")
    hp, hj = py["home"], js["home"]
    print(f"home   z0 {hp['pose'][2]} vs {hj['pose'][2]}, cone {hp['cone']} vs {hj['cone']}, "
          f"area {hp['area']} vs {hj['area']}")
    if [b["z0"] for b in hp["bases"]] != [b["z0"] for b in hj["bases"]]:
        fails.append(f"home bases at other z0: {[b['z0'] for b in hp['bases']]} vs {[b['z0'] for b in hj['bases']]}")
    for bp, bj in zip(hp["bases"], hj["bases"]):  # cone and area are walks' stops: lower bounds, as the extents
        short = ("cone" in bp) != ("cone" in bj) or "cone" in bp and (
            bp["cone"] < bj["cone"] - CONE or bp["area"] < bj["area"] * (1 - AREA))
        if short and "cone" in bj and "cone" in bp:  # a base Python cannot reach is no cone to refute
            base = np.array([0, 0, bj["z0"], 0, 0, 0], float)
            cone = [[z, base, base + [0, 0, 0, bj["cone"] * np.cos(f), bj["cone"] * np.sin(f), 0]]
                    for f in np.radians(np.arange(0, 360, 15))]
            short = not any(refuted_by(f"cone {bj['cone']}° at z0 {bj['z0']}", [c], 1) for c in cone)
        if short:
            fails.append(f"home base z0 {bp['z0']}: {bp} vs {bj}")
    if hp["pose"] != hj["pose"]:  # a different pick is a tie decided by noise, or a failure
        at = next((b for b in hp["bases"] if b["z0"] == hj["pose"][2] and "cone" in b), None)
        tie = at is not None and abs(at["cone"] - (hp["cone"] - TIE)) <= CONE or (
            at is not None and abs(at["cone"] - hp["cone"]) <= TIE + CONE and abs(at["area"] / hp["area"] - 1) <= AREA)
        if not tie:
            fails.append(f"home: z0 {hp['pose'][2]} vs the JS's {hj['pose'][2]}, not a tie within the tolerances")
    for leg, (p, j) in enumerate(zip(py["crank"], js["crank"])):
        print(f"crank {leg}  [{p['min']:9.3f} {p['max']:9.3f}]  js [{j['min']:9.3f} {j['max']:9.3f}]")
        m = py["crankMargin"]  # every angle the JS certified lies in Python's ctrlrange
        if not (p["min"] <= j["min"] + m and p["max"] >= j["max"] - m) and \
                not any(r.startswith(("min ", "max ")) for r in refuted):
            fails.append(f"crank {leg}: python [{p['min']}, {p['max']}] leaves out the JS's certified angles "
                         f"[{j['min'] + m:.3f}, {j['max'] - m:.3f}]")
    return fails


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "limits":
        fails = limits_gate(*(json.loads(open(a, encoding="utf-8").read()) for a in sys.argv[2:]))
        print("\n".join(fails[:20]))
        sys.exit(1 if fails else 0)
    if len(sys.argv) != 5:
        sys.exit(__doc__)
    from .oracle import Oracle
    py, js, tasks, walks = (json.loads(open(a, encoding="utf-8").read()) for a in sys.argv[1:])
    o = Oracle()
    fails = gate(py, js, tasks, walks, o.disputed, o.refute)
    for t in tasks["tasks"]:
        why = o.final(t)
        print(f"oracle {t['task']:<9} final pose: {why or 'clean'}", flush=True)
        if why:
            fails.append(f"oracle {t['task']}: {why}")
    print("\n".join(["", *fails]) if fails else "\nparity: pass")
    sys.exit(1 if fails else 0)
