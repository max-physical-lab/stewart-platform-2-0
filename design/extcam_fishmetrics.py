"""Per-layout numbers for the fisheye study (design/extcam_fish.py) that the throw proxy does not give.

- `ray_sigma`: σ (mm rms) of the ball's position where ≥ 2 cameras see it, from their rays: the least-squares point of the
  rays has precision Σ (I − d dᵀ) / (D σ_a)², σ_a = noise_px / f rad per axis (f px/rad: the radial scale; the tangential one of a
  fisheye is finer, f·θ/sin θ, so this is a little pessimistic off-axis). Same formula for pinhole and fisheye, plate level.
- `px_at`: the ball's apparent diameter on the optical axis at d mm, per mode (balance/extcam.py `ExtCam.diameter`).
- `blind`: over the plate's axis (the ball's center h mm above the top face): the lowest h seen by each camera, and by ≥ 2 of
  them (occluders included: the plate, the leg mounts, the other cameras), and the elevation (deg above the horizon) of the line from
  each camera to its lowest visible axis point; the blind height above the plate center is that h.
"""

from __future__ import annotations

import math

import numpy as np

from balance.ball import BALLS
from balance.extcam import ExtCam, ExtRig, ExtSpec
from balance.extvis import PLATE_TOP

R_BALL = BALLS["golf"].radius * 1e3
GRID = [(a, b) for a in (-100.0, 0.0, 100.0) for b in (-100.0, 0.0, 100.0)]
MODES2 = ("1280x960@120", "320x240@480")


def ray_sigma(rig: ExtRig, z: float) -> dict:
    """rms σ (x, y, z mm) of the triangulated ball at heights z over the top face, on a 3 × 3 grid of ±100 mm; `covered`: the share
    of the grid seen by ≥ 2 cameras. (The ball's z over the top face is z.)"""
    P = np.array([[a, b, PLATE_TOP + z] for a, b in GRID])
    seen = rig.seen(P, R_BALL)
    out, n = [], 0
    for i, p in enumerate(P):
        use = [c for c, ok in zip(rig.cams, seen[:, i]) if ok]
        if len(use) < 2:
            continue
        A = np.zeros((3, 3))
        for c in use:
            u = p - c.pos
            D = float(np.linalg.norm(u))
            d = u / D
            A += (np.eye(3) - np.outer(d, d)) / (D * c.spec.noise_px / c.spec.f) ** 2
        if np.linalg.cond(A) < 1e12:
            out.append(np.sqrt(np.diag(np.linalg.inv(A))))
            n += 1
    s = np.sqrt(np.mean(np.square(out), 0)) if out else [math.nan] * 3
    return {"sx": float(s[0]), "sy": float(s[1]), "sz": float(s[2]), "covered": n / len(P)}


def px_at(spec: ExtSpec, d: float) -> float:
    """px: the ball's diameter at distance d mm on the optical axis."""
    cam = ExtCam.look([0, 0, 0], [0, 0, 1000.0], 0.0, spec)
    return float(cam.diameter(np.array([[0.0, 0.0, d]]), R_BALL)[0])


def blind(rig: ExtRig) -> dict:
    h = np.arange(0.0, 402.0, 2.0)
    P = np.stack([np.zeros_like(h), np.zeros_like(h), PLATE_TOP + R_BALL + h], 1)
    seen = rig.seen(P, R_BALL)
    low = [float(h[np.argmax(s)]) if s.any() else math.nan for s in seen]
    two = (seen.sum(0) >= 2)
    eps = [math.degrees(math.atan2(P[np.argmax(s), 2] - c.pos[2], float(np.hypot(*c.pos[:2])))) if s.any() else math.nan for c, s in zip(rig.cams, seen)]
    return {"h_cam": low, "h_two": float(h[np.argmax(two)]) if two.any() else math.nan, "elev_low": eps}


def extras(rig: ExtRig, mode: str) -> dict:
    s0 = rig.cams[0].spec
    px = {m: {f"{d / 1000:g}m": px_at(s0.mode(m), d) for d in (1000.0, 3000.0)} for m in MODES2}
    return {"sigma": {str(z): ray_sigma(rig, float(z)) for z in (300, 1000)}, "px": px, "blind": blind(rig), "f_px": s0.f, "mode_used": mode}

