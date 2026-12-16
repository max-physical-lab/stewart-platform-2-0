"""Impact fidelity at speed (plant/hit.py on the plant): does a fast ball
bounce as it should, and hit what is in its way?

1. A rigid face (the table, beside the machine): the ball thrown straight
   down at v. Measured off the plant steps (crossings interpolated): the
   restitution e = −v_out/v_in, the contact time (gap < 0) and depth;
   against the exact solution of the spring the plant uses at that speed
   (`spring`: x'' = −ω²x − 2ζωx', no pull: it lets go where the force is
   0) and against the ball's nominal e and Hertzian time (3417ee79^:catching/drop.py,
   hw/ball.py tau: ASSUMED). Before plant/hit.py the spring was
   CONTACT_W at any speed: 1.6 ms, 16 mm deep for a 33 m/s golf ball.
2. The plate, held at pose 0 by the drives: the same throws onto its
   center, relative to the plate (it gives: e and the time are the
   machine's, not the ball's), how far the plate is knocked, the drives'
   peak load, and that the ball stays above the plate (no tunneling).
3. The other parts: thrown at a rod, a rod yoke, a motor block, the base's
   top plate from above: the part it touches first (the contact the
   plant finds), how deep, and the speed it leaves that contact with back
   along its way in (a moving part takes some: the leg gives).

    uv run python -m evals.fidelity [-o DIR]  (default: core/paths.out_dir("balance"))   (~1 min)
"""

from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path

import mujoco
import numpy as np

from core import paths
from hw.ball import BALLS, CONTACT_W, damping_ratio
from plant.hit import omega
from plant.plant import Plant
from core.units import MM

SPEEDS = {"golf": [0.5, 1, 2, 3, 5, 9, 18, 25, 33], "pingpong": [0.5, 1, 2, 3, 5, 9]}  # m/s (ping-pong's terminal: 8.6)
PARTS = {"golf": [5.0, 15.0], "pingpong": [5.0, 9.0]}
TARGETS = ("px_rod0", "px_rod_yoke_a0", "px_motor_block0", "px_top_plate")


def spring(v: float, w: float, zeta: float) -> dict:
    """The no-pull spring-damper's bounce from v m/s: e, the contact (gap < 0) time s, the depth m."""
    wd = w * math.sqrt(1 - zeta**2)
    t = np.linspace(0, 2 * math.pi / wd, 200001)
    x = v / wd * np.exp(-zeta * w * t) * np.sin(wd * t)
    xd = v * np.exp(-zeta * w * t) * (np.cos(wd * t) - zeta * w / wd * np.sin(wd * t))
    f = w * w * x + 2 * zeta * w * xd
    k = int(np.argmax((f <= 0) & (t > 0)))  # lets go: the spring would pull
    return {"e": float(-xd[k] / v), "time": float(t[k] + x[k] / max(-xd[k], 1e-12)), "depth": float(x.max())}


def hertz(ball, v: float) -> float:
    return ball.tau * (ball.tau_v / v) ** 0.2


def _crossings(t: np.ndarray, gap: np.ndarray, vz: np.ndarray) -> tuple[float, float, float, float, float]:
    """(t_on, t_off, v_in, v_out, depth) of the first contact in a trace (gap m, vz m/s per step);
    RuntimeError if the ball never touched, or the trace ended in contact."""
    on = int(np.argmax(gap < 0))
    if gap[on] >= 0:
        raise RuntimeError(f"the ball never touched in {len(gap)} steps (least gap {gap.min() / MM:.2f} mm)")
    off = on + int(np.argmax(gap[on:] >= 0))
    if gap[off] < 0:
        raise RuntimeError(f"the contact that began at step {on} had not ended by the trace's {len(gap)} steps")

    def at(i: int):  # linear between steps i-1, i where gap crosses 0
        w = gap[i - 1] / (gap[i - 1] - gap[i])
        return t[i - 1] + w * (t[i] - t[i - 1]), vz[i - 1] + w * (vz[i] - vz[i - 1])

    (t_on, v_in), (t_off, v_out) = at(on), at(off)
    return t_on, t_off, v_in, v_out, float(-gap[on:off].min())


def _trace(p, steps, read):
    t, rows, t0 = [], [], time.perf_counter()
    for _ in range(steps):
        p.step()
        t.append(p.t)
        rows.append(read(p))
    return np.array(t), np.array(rows), (time.perf_counter() - t0) / steps * 1e6


def face(name: str, v: float) -> dict:
    """Thrown down at v onto the table 0.6 m off the machine's axis."""
    p, b = Plant(name), BALLS[name]
    p.release_ball([600.0, 0.0, (p.table + b.radius + 0.03) / MM], [0.0, 0.0, -v / MM])
    j = p.m.joint("ball").qposadr[0]
    steps = int((0.03 / v + 4e-3) / p._dt)
    t, r, us = _trace(p, steps, lambda p: (p.d.qpos[j + 2] - p.table - b.radius, p.d.qvel[p._drag.dof + 2]))
    c = _crossings(t, r[:, 0], r[:, 1])
    w, z = omega(-c[2], CONTACT_W, damping_ratio(b.restitution), b.tau, b.tau_v), damping_ratio(b.restitution)
    ideal = spring(float(-c[2]), w, z)
    return {
        "v": v,
        "v_in": -c[2],
        "e": -c[3] / c[2],
        "time_ms": (c[1] - c[0]) * 1e3,
        "depth_mm": c[4] / MM,
        "w": w,
        "spring": {"e": ideal["e"], "time_ms": ideal["time"] * 1e3, "depth_mm": ideal["depth"] / MM},
        "nominal": {"e": b.restitution, "hertz_ms": hertz(b, float(-c[2])) * 1e3},
        "us_per_step": us,
    }


def plate(name: str, v: float) -> dict:
    """Thrown down at v onto the plate's center, the drives holding pose 0."""
    p = Plant(name)
    p.place_ball((0, 0), 30.0, (0, 0, -v / MM))
    steps = int((0.03 / v + 0.015) / p._dt)
    t, r, us = _trace(
        p,
        steps,
        lambda p: (*(lambda s: (s["pos"][2] * MM, s["vel"][2] * MM))(p.ball_state()), p.pose()[2], p.take_load().max()),
    )
    c = _crossings(t, r[:, 0], r[:, 1])
    return {
        "v": v,
        "v_in": -c[2],
        "e": -c[3] / c[2],
        "time_ms": (c[1] - c[0]) * 1e3,
        "depth_mm": c[4] / MM,
        "plate_dz_mm": float(np.abs(r[:, 2]).max()),
        "load": float(r[:, 3].max()),
        "above": bool(r[:, 0].min() > -BALLS[name].radius),
        "us_per_step": us,
    }


def _first(p, steps: int) -> tuple[str | None, float, np.ndarray]:
    """Step until the ball's first contact ends: (the geom it touched, the deepest contact m, its velocity
    as it leaves; None, 0, its velocity at the end if it touched nothing)."""
    m, d, k = p.m, p.d, p.m.geom("ball").id
    first, deepest = None, 0.0
    for _ in range(steps):
        p.step()
        pair, dist = d.contact.geom[: d.ncon], d.contact.dist[: d.ncon]
        mine = np.flatnonzero((pair == k).any(1) & (dist < 0))
        if len(mine):
            first = first or m.geom(int(pair[mine[0]][pair[mine[0]] != k][0])).name
            deepest = max(deepest, float(-dist[mine].min()))
        elif first:
            break
    return first, deepest, d.qvel[p._drag.dof : p._drag.dof + 3].copy()


def _clear(name: str, v: float) -> np.ndarray:
    """A release (m) 40 mm above the base's top plate, under the moving plate, whose fall at v meets it first."""
    for a in np.radians(np.arange(0.0, 360.0, 5.0)):
        for r in (0.09,):  # inside the legs, under the moving plate (beyond ~0.1 m the base is arms, not a plate)
            p = Plant(name)
            x = np.array([r * math.cos(a), r * math.sin(a), 0.06 + BALLS[name].radius + 0.04])
            p.release_ball(x / MM, [0.0, 0.0, -v / MM])
            if p.penetration()[0] == 0 and (_first(p, int(0.05 / v / p._dt) + 20)[0] or "").startswith("px_top_plate"):
                return x
    raise RuntimeError("no clear fall onto the base's top plate")


def part(name: str, target: str, v: float) -> dict:
    """Thrown at the part `target` (its first geom of that name) horizontally from outside."""
    p = Plant(name)
    m, d = p.m, p.d
    ids = [g for g in range(m.ngeom) if m.geom(g).name.startswith(target)]
    mujoco.mj_forward(m, d)
    if target == "px_top_plate":  # the base's top plate: from just above it, between the legs
        start, vel = _clear(name, v), np.array([0.0, 0.0, -v])
    else:
        g = ids[0]
        x = d.geom_xpos[g]
        out = np.array([x[0], x[1], 0.0]) / math.hypot(x[0], x[1])
        start, vel = x + out * 0.15, -out * v
    p.release_ball(start / MM, vel / MM)
    first, deepest, v1 = _first(p, int((0.25 / v + 0.01) / p._dt))
    v0 = vel
    n = v0 / np.linalg.norm(v0)
    return {
        "target": target,
        "v": v,
        "first": first,
        "depth_mm": deepest / MM,
        "v_normal_out": float(-(v1 @ n)),
        "bounced": bool(v1 @ n < 0),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("-o", "--out", type=Path, default=paths.out_dir("balance"))
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    res = {"face": {}, "plate": {}, "parts": {}}
    for name in BALLS:
        res["face"][name] = [face(name, v) for v in SPEEDS[name]]
        res["plate"][name] = [plate(name, v) for v in SPEEDS[name]]
        res["parts"][name] = [part(name, tg, v) for tg in TARGETS for v in PARTS[name]]
        print(name)
        print("  rigid face   v_in  e (spring, nominal)   time ms (spring, Hertz)   depth mm (spring)")
        for r in res["face"][name]:
            s, h = r["spring"], r["nominal"]
            print(
                f"  {r['v_in']:10.2f}  {r['e']:.3f} ({s['e']:.3f}, {h['e']:.2f})   {r['time_ms']:.3f} "
                f"({s['time_ms']:.3f}, {h['hertz_ms']:.3f})   {r['depth_mm']:.2f} ({s['depth_mm']:.2f})"
            )
        print("  plate        v_in  e     time ms  depth mm  plate dz mm  load  above")
        for r in res["plate"][name]:
            print(
                f"  {r['v_in']:10.2f}  {r['e']:.3f}  {r['time_ms']:.3f}  {r['depth_mm']:.2f}  {r['plate_dz_mm']:.2f}  {r['load']:.2f}  {r['above']}"
            )
        for r in res["parts"][name]:
            print(
                f"  {r['target']:<16} {r['v']:5.1f} m/s: first {r['first']}, {r['depth_mm']:.2f} mm deep, leaves at {r['v_normal_out']:.2f} m/s"
            )
        for k in ("face", "plate"):
            print(f"  {k}: {max(r['us_per_step'] for r in res[k][name]):.0f} µs per plant step at most (impacts)")
    (a.out / "impact.json").write_text(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
