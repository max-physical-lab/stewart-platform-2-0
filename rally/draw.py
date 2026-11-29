"""One machine sample of the wall rally's Monte Carlo (rally/bench.py), seeded.

The ball, camera, level, the true wall's restitution and friction, the serve: the stream [seed, 31] (rally/bench.py's
head; unchanged since the first bench). The setup and the machine's calibration errors (`machine`, stream [seed, 32],
a separate stream so the first's draws stay paired with the runs before it):
- the wall where it really stands: its distance off the setup's by U(−WALL_MM, WALL_MM) and its azimuth by
  U(−WALL_DEG, WALL_DEG) (docs/bringup.md §5.2: taped to ±5 mm, the azimuth from the camera's +x to about 1°); the host
  plans with the setup's. The wall is a vertical plane without edges (balance/wall.py): its height is not a quantity;
- catching/worlderr.py (the host keeps the nominal model): each crank's encoder zero N(0, ENC_ZERO_SIGMA) (bringup.md §2 plan for
  the real machine: 0.14° rms), pose 0's height N(0, Z_MM) (≤ 0.13 mm over the test poses after §2: ×2.5), the
  camera's mount N(0, CAM_MM) per axis and turned N(0, CAM_DEG) (§4.1's assumed 0.2 mm / 0.1°), the rotor inertia
  × (1 + N(0, J0)) (§3: ±5 %); truncated at 2σ (bringup.md's rule for randomizing what calibration leaves).
`fix` (the sensitivity sweep): every quantity at its nominal but the ones named (rally/bench.py FIX); the machine's
errors and the wall then exact unless named too.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np

from balance.ball import BALLS
from balance.sensor import CameraSpec
from balance.wall import Wall
from catching.worlderr import NOMINAL, WorldErr

LEVEL = 0.05  # deg per axis: the calibrated level's σ
WALL_MM, WALL_DEG = 5.0, 1.0
ENC_ZERO_SIGMA, Z_MM, CAM_MM, CAM_DEG, J0 = 0.14, 0.3, 0.2, 0.1, 0.05


def _tn(rng, sigma: float) -> float:
    """N(0, σ) truncated at 2σ."""
    return float(np.clip(rng.normal(0.0, sigma), -2 * sigma, 2 * sigma))


def ball_camera(seed: int, fix: dict, wall: Wall):
    """(truth ball, camera, level, true wall's e and μ on `wall`, serve offset): stream [seed, 31]."""
    rng = np.random.default_rng([seed, 31])
    nom = BALLS["tennis"]
    truth = replace(nom, restitution=float(nom.restitution * rng.uniform(0.95, 1.05)), mu=float(nom.mu * rng.uniform(0.5, 1.5)))
    px = float(rng.uniform(0.2, 1.0))
    cam = CameraSpec(latency=float(rng.uniform(0.01, 0.04)), noise_px=px, noise_d_px=px * 5 / 3)
    level = tuple(rng.normal(0.0, LEVEL, 2))
    tw = replace(wall, e=float(wall.e * rng.uniform(0.95, 1.05)), mu=float(wall.mu * rng.uniform(0.7, 1.3)))
    serve = tuple(rng.normal(0.0, 15.0, 2))
    if fix:  # the sweep (returning/bench.py's): every quantity at its nominal but the one held, the machine as drawn
        truth = replace(nom, restitution=nom.restitution * fix.get("e", 1.0), mu=nom.mu * fix.get("mu", 1.0),
                        tau=nom.tau * fix.get("tau", 1.0), cd=nom.cd * fix.get("cd", 1.0))
        px = fix.get("px", CameraSpec().noise_px)
        cam = CameraSpec(latency=fix.get("latency", CameraSpec().latency), noise_px=px, noise_d_px=px * 5 / 3)
        level = tuple(np.sign(np.asarray(level)) * fix.get("level", 0.0))
        tw = replace(wall, e=wall.e * fix.get("ew", 1.0), mu=wall.mu * fix.get("muw", 1.0))
    return truth, cam, level, tw, serve


OVER = {"px": "px rms (diameter ×5/3)", "cam_deg": "σ deg, the camera's turn (its drawn direction)",
        "wall_deg": "deg, the wall's azimuth off (its drawn sign)"}


def over(seed: int, ov: dict, cam: CameraSpec, tw: Wall, world: WorldErr, wall: Wall):
    """A stress arm (rally/bench.py --over): the machine as drawn, the quantities named overridden -> (camera, true
    wall, world). wall_deg keeps the drawn azimuth error's sign (stream [seed, 32]'s); cam_deg the drawn direction."""
    if "px" in ov:
        cam = replace(cam, noise_px=ov["px"], noise_d_px=ov["px"] * 5 / 3)
    if "cam_deg" in ov:
        world = replace(world, cam_deg=ov["cam_deg"])
    if "wall_deg" in ov:
        s = np.sign(tw.azimuth - wall.azimuth) or 1.0
        tw = replace(tw, azimuth=wall.azimuth + s * ov["wall_deg"])
    return cam, tw, world


def machine(seed: int, fix: dict, wall: Wall, on: bool = True) -> tuple[Wall, WorldErr]:
    """(the true wall's place on `wall`, the machine's calibration errors): stream [seed, 32]; `on` False: exact."""
    if not on:
        return wall, NOMINAL
    rng = np.random.default_rng([seed, 32])
    dd, da = rng.uniform(-1, 1, 2)
    j0, z = _tn(rng, J0), _tn(rng, Z_MM)
    if fix:  # (the sweep: exact unless named; wall_mm / wall_deg in the drawn direction)
        return (replace(wall, distance=wall.distance + np.sign(dd) * fix.get("wall_mm", 0.0) * 1e-3,
                        azimuth=wall.azimuth + np.sign(da) * fix.get("wall_deg", 0.0)),
                WorldErr(j0=fix.get("j0", 1.0), zero=fix.get("zero", 0.0), z=fix.get("z", 0.0),
                         cam_mm=fix.get("cam_mm", 0.0), cam_deg=fix.get("cam_deg", 0.0)))
    return (replace(wall, distance=wall.distance + dd * WALL_MM * 1e-3, azimuth=wall.azimuth + da * WALL_DEG),
            WorldErr(j0=1.0 + j0, zero=ENC_ZERO_SIGMA, z=z, cam_mm=CAM_MM, cam_deg=CAM_DEG))
