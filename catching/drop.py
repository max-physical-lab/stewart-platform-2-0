"""A ball dropped onto the plate from any height: what limits the catch.

- Impact speed vs drop height with drag (flight.fly from rest), and the
  terminal speed v_t = √(g/c_d) (Cd 0.47: balance/ball.py, ASSUMED; a dimpled
  golf ball's Cd falls to ~0.25 at high Re, raising its v_t ~1.4×).
- (a) one velocity-matched dock from rest: zero impact only while the ball
  reaches the dock no faster than the plate can go, V(z), after the plate
  itself got there: h ≤ V²/2g − c·V²/A, the plate's ramp to V covering
  c·V²/A (c = 0.75: a quintic smoothstep ramp, peak accel A, as the
  planners' ramps; the dock itself ends at −g, so approximate; 0.5 is the
  bang-bang bound). With V the planners' cap (catching/machine.py), A = 30 m/s²: the crossover height.
- Impact force: impulse J = m(1+e)·v_rel; peak ≈ (π/2)·J/τ for a
  half-sine contact of duration τ, Hertzian: τ = τ_ref·(v_ref/v)^(1/5)
  (ASSUMED: golf 0.45 ms at 40 m/s on a rigid face, ping-pong 1.0 ms at
  8 m/s; the plate's own give lengthens it). MuJoCo's contact (balance/
  ball.py CONTACT_W 2000 rad/s) lasts π/ω = 1.6 ms at any speed, so its
  peaks are lower: forces from the plant are placeholders, impulses are not.
- The acrylic plate (6 mm PMMA, mounts at r ≈ 117 mm): simply supported
  circular plate under a central load over radius r0 (Roark): σ = 3P/(2πt²)·
  ((1+ν)·ln(a/r0) + 1); PMMA flexural strength ~70–100 MPa (ASSUMED, impact
  lower): the force, and the drop height, that stresses it to σ_allow.
  ASSUMED: a continuous edge (the plate sits on discrete seats: the real
  center stress is higher) and quasi-static (the plate's first mode, ~6 ms,
  is slower than τ: the dynamic factor < 1, conservative).
- Seeing it: the image diameter d = f·2r/range; detection needs d ≥ MIN_PX
  (observe.MIN_PX, ASSUMED); a ball falling at r off the camera axis moves across the image
  at f·v·r/Z² (blur per exposure), straight above it only grows.

    uv run python -m catching.drop [-o design/out/catching]
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import numpy as np

from balance.ball import BALLS, Ball

from .flight import G, crossing, drag_c, fly
from .machine import assets, heave_table, wait_z
from .observe import MIN_PX, Onboard, crb

HEIGHTS = [0.01, 0.02, 0.04, 0.1, 0.3, 1.0, 2.0, 5.0, 10.0, 20.0, 50.0, 100.0]  # m above the plate top
TAU = {b.name: (b.tau, b.tau_v) for b in BALLS.values()}  # (s, at m/s): contact time on a rigid face (ASSUMED: balance/ball.py)
PMMA = {"t": 6e-3, "a": 0.117, "r0": 3e-3, "nu": 0.37, "sigma": 70e6}  # m, Pa (ASSUMED strength)
EXPOSURE = 1e-3  # s (ASSUMED; the camera's exposure is not specified)


def terminal(ball: Ball) -> float:
    return math.sqrt(G / drag_c(ball))


def impact_speed(heights, ball: Ball) -> np.ndarray:
    """m/s at the plate after falling from rest h m above it (drag)."""
    h = np.atleast_1d(np.asarray(heights, float))
    t, p, v = fly(np.column_stack([np.zeros_like(h), np.zeros_like(h), h]), np.zeros((len(h), 3)), ball,
                  dt=1e-3, t_max=60.0, z_stop=-1e-3)
    return -crossing(t, p, v, 0.0)["v"][:, 2]


def dock_ceiling(V: float, A: float, c: float = 0.75) -> float:
    """m: the highest drop above the plate's start a single dock from rest catches without impact."""
    return V ** 2 / (2 * G) - c * V ** 2 / A


def peak_force(ball: Ball, v_rel) -> np.ndarray:
    """N: half-sine peak of the impulse m(1+e)·v_rel over the ball's (Hertzian) contact time."""
    v = np.maximum(np.asarray(v_rel, float), 1e-9)
    tau, v_ref = TAU[ball.name]
    return math.pi / 2 * ball.mass * (1 + ball.restitution) * v / (tau * (v_ref / v) ** 0.2)


def plate_stress(P) -> np.ndarray:
    """Pa under a central point load P (N) on the plate (Roark, simply supported)."""
    m = PMMA
    return 3 * np.asarray(P) / (2 * math.pi * m["t"] ** 2) * ((1 + m["nu"]) * math.log(m["a"] / m["r0"]) + 1)


def allowed_force() -> float:
    return float(PMMA["sigma"] / plate_stress(1.0))


def seen(ball: Ball, cam: Onboard, heights, offset: float = 0.05) -> dict:
    """Detection range and blur of a drop `offset` m off the camera axis, per height (m above the top)."""
    h = np.asarray(heights, float)
    rng = cam.top + h - cam.eye[2]
    d_px = cam.f * 2 * ball.radius / rng
    v = impact_speed(h, ball)  # the speed there, at the end of the fall: the worst blur
    return {"d_px_at_release": d_px.tolist(), "detect_height_m": float(cam.f * 2 * ball.radius / MIN_PX - (cam.top - cam.eye[2])),
            "blur_px_off_axis": (cam.f * v * offset / (cam.top - cam.eye[2] + ball.radius) ** 2 * EXPOSURE).tolist(),
            "radial_px_change_per_exposure": (cam.f * 2 * ball.radius * v * EXPOSURE / (cam.top - cam.eye[2]) ** 2).tolist()}


def drops(heights, top: float) -> dict:
    """observe.throws-shaped states of balls at rest h m above the plate top, on the camera's axis."""
    h = np.asarray(heights, float)
    n = len(h)
    return {"D": np.zeros(n), "alpha": np.full(n, 90.0), "speed": np.zeros(n), "v0": np.zeros((n, 3)),
            "p0": np.column_stack([np.zeros(n), np.zeros(n), top + h])}


def table(ball_name: str, lead: float = 0.085, pose_z: float | None = None) -> dict:
    """pose_z: where the plate waits (None: machine.wait_z, the oracle's z0)."""
    b = BALLS[ball_name]
    rig, _ = assets()
    cam = Onboard.from_rig(rig, pose_z_mm=wait_z() if pose_z is None else pose_z)
    _, V = heave_table()
    vmax, A = V.max() / 1e3, 30.0
    v = impact_speed(HEIGHTS, b)
    rows = []
    P_allow = allowed_force()
    for h, vi in zip(HEIGHTS, v):
        r = crb(drops([h], cam.top), cam, b, cam.top, lead, t_max=12.0)
        P = float(peak_force(b, max(vi - vmax, 0.0))) if vi > vmax else 0.0  # touch 1 at the plate's top speed
        rows.append({"h_m": h, "v_imp": float(vi), "latency_travel_m": float(vi * 0.02),
                     "frames_used": int(r["frames_used"][0]), "sd_t_ms": float(r["sd_t_ms"][0]),
                     "sd_xy_mm": float(r["sd_xy_mm"][0]), "sd_speed_pct": float(r["sd_speed_pct"][0]),
                     "touch1_peak_N": P, "plate_stress_MPa": float(plate_stress(P) / 1e6),
                     "plate_ok": P <= P_allow})
    return {"ball": ball_name, "terminal_m_s": terminal(b), "dock_ceiling_mm": 1e3 * dock_ceiling(vmax, A),
            "V_max": vmax, "P_allow_N": P_allow, "seen": seen(b, cam, HEIGHTS), "rows": rows}


def main() -> None:
    ap = argparse.ArgumentParser(description="drops from any height")
    ap.add_argument("-o", "--out", default="design/out/catching")
    out = Path(ap.parse_args().out)
    out.mkdir(parents=True, exist_ok=True)
    res = {b: table(b) for b in BALLS}
    (out / "drop.json").write_text(json.dumps(res, indent=1))
    for b, r in res.items():
        print(b, "v_t", round(r["terminal_m_s"], 1), "dock ceiling mm", round(r["dock_ceiling_mm"], 1),
              "P_allow", round(r["P_allow_N"]), "detect m", round(r["seen"]["detect_height_m"], 2))
        for row in r["rows"]:
            print(" ", {k: (round(x, 3) if isinstance(x, float) else x) for k, x in row.items()})


if __name__ == "__main__":
    main()
