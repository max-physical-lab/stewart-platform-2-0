"""Domain randomization: what the policy may not assume it knows, per env and episode.

Ranges follow docs/bringup.md §7 (the 1σ left after calibration; draws
truncated at 2σ; a fitted set drawn as one scale) and, where §7 has no
measurement yet, the placeholders' wide priors and phase 1's Monte Carlo
(balance/montecarlo.py: latency 10–40 ms, noise 0.2–1 px, level ±1.5°).
Physics draws (drive, inertia, ball) are model variants (rl/model.py Draw)
from a pool built once per env instance; the rest are per-env arrays.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .model import Draw


def _tn(rng, sigma: float, n: int | tuple[int, ...] | None = None):
    """N(0, σ) truncated at 2σ."""
    return np.clip(rng.normal(0, sigma, n), -2 * sigma, 2 * sigma)


@dataclass(frozen=True)
class DRSpec:
    latency_ms: tuple[float, float] = (10.0, 40.0)  # montecarlo LATENCY_MS (≥ 10: a frame lands after its policy step)
    noise_px: tuple[float, float] = (0.2, 1.0)  # montecarlo NOISE_PX
    level_deg: float = 1.5  # montecarlo LEVEL: each of roll, pitch uniform within ±
    stamp_ms: float = 1.0  # exposure-stamp error, uniform within ± (§7: ±0.5 ms after the latency fit; doubled)
    omega: float = 0.05  # 1σ, × ω: kp ±5 %, J0 ±5 % (§7), ω² ∝ kp·kv/J0-like
    zeta: float = 0.04  # 1σ, × ζ: kv ±4 % (§7)
    delay_ms: float = 0.15  # 1σ, + every DOF's delay (§7 td on the mean)
    delay_leg_ms: float = 0.1  # 1σ, + each DOF's own (§7: legs ±0.1 ms about the mean)
    inertia: float = 0.1  # uniform ±: plate mass/inertia [assumed] ±10 % (§7)
    ball_mass: float = 0.05  # uniform ±
    ball_k: float = 0.1  # uniform ±: the inertia ratio (golf's core + cover taken uniform)
    mu: tuple[float, float] = (0.5, 1.5)  # × μ: not narrowed by any measurement (§7)
    roll: tuple[float, float] = (0.5, 2.0)  # × rolling resistance [placeholder]
    cd: tuple[float, float] = (0.7, 1.3)  # × Cd [placeholder]
    restitution: tuple[float, float] = (0.875, 1.125)  # × e [placeholder: golf 0.80 → 0.70–0.90]
    spin: tuple[float, float] = (0.5, 2.0)  # × torsional friction [placeholder]
    friction_nm: tuple[float, float] = (0.0, 0.15)  # per crank [assumed]: §7's back-drive friction prior (0.146 N·m = gravity at home)
    cam_mm: float = 0.5  # uniform ±, per axis: the ball camera's position error (§7: 0.2 mm assumed real; balance/perturb.py cam_mm)
    cam_deg: float = 0.2  # uniform ±: its axis error (§7: 0.1° assumed real; perturb's cam_deg), as the reading's offset D·tan δ
    #   (D the camera-to-ball distance) in a random direction
    drop: float = 0.02  # per-episode frame-drop probability, uniform in [0, drop] (USB loss 1e-4 ASSUMED, missed detections unknown)
    pool: int = 64  # physics variants per env instance
    on: bool = True  # False: every env the nominal law (evaluation of the nominal)


@dataclass
class Episode:
    """Per-env draws besides the physics variant."""
    latency: np.ndarray = field(default_factory=lambda: np.zeros(0))  # s
    noise_px: np.ndarray = field(default_factory=lambda: np.zeros(0))
    level: np.ndarray = field(default_factory=lambda: np.zeros((0, 2)))  # deg
    stamp: np.ndarray = field(default_factory=lambda: np.zeros(0))  # s
    ddelay: np.ndarray = field(default_factory=lambda: np.zeros((0, 6)))  # s, per joint
    variant: np.ndarray = field(default_factory=lambda: np.zeros(0, np.int64))
    cam_bias: np.ndarray = field(default_factory=lambda: np.zeros((0, 2)))  # mm, added to every reading
    drop: np.ndarray = field(default_factory=lambda: np.zeros(0))  # probability a frame never reaches the host


def physics(spec: DRSpec, rng: np.random.Generator) -> list[Draw]:
    if not spec.on:
        return [Draw()]
    u = rng.uniform
    return [Draw(omega=1 + float(_tn(rng, spec.omega)), zeta=1 + float(_tn(rng, spec.zeta)),
                 inertia=1 + u(-spec.inertia, spec.inertia), ball_mass=1 + u(-spec.ball_mass, spec.ball_mass),
                 ball_k=1 + u(-spec.ball_k, spec.ball_k), mu=u(*spec.mu), roll=u(*spec.roll), cd=u(*spec.cd),
                 restitution=u(*spec.restitution), spin=u(*spec.spin), friction=u(*spec.friction_nm))
            for _ in range(spec.pool)]


def episode(spec: DRSpec, rng: np.random.Generator, n: int, nvariants: int, cam_dist_mm: float = 0.0) -> Episode:
    if not spec.on:
        mid = 0.5 * (spec.latency_ms[0] + spec.latency_ms[1]) * 1e-3
        return Episode(np.full(n, mid), np.full(n, 0.3), np.zeros((n, 2)), np.zeros(n), np.zeros((n, 6)), np.zeros(n, np.int64),
                       np.zeros((n, 2)), np.zeros(n))
    common = _tn(rng, spec.delay_ms * 1e-3, n)
    return Episode(rng.uniform(*spec.latency_ms, n) * 1e-3, rng.uniform(*spec.noise_px, n),
                   rng.uniform(-spec.level_deg, spec.level_deg, (n, 2)), rng.uniform(-1, 1, n) * spec.stamp_ms * 1e-3,
                   common[:, None] + _tn(rng, spec.delay_leg_ms * 1e-3, (n, 6)), rng.integers(nvariants, size=n),
                   rng.uniform(-spec.cam_mm, spec.cam_mm, (n, 2)) + _tilt_offset(rng, spec.cam_deg, cam_dist_mm, n),
                   rng.uniform(0, spec.drop, n))


def _tilt_offset(rng, deg: float, dist: float, n: int) -> np.ndarray:
    """(n, 2) mm: a camera axis off by up to ±deg reads the ball D·tan δ off, in some direction."""
    r = dist * np.tan(np.radians(rng.uniform(-deg, deg, n)))
    a = rng.uniform(0, 2 * np.pi, n)
    return np.stack([r * np.cos(a), r * np.sin(a)], 1)
