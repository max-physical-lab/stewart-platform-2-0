"""Domain randomization: what the policy may not assume it knows, per env and episode.

Ranges follow docs/bringup.md §7 (the 1σ left after calibration; draws
truncated at 2σ; a fitted set drawn as one scale) and, where §7 has no
measurement yet, the placeholders' wide priors and phase 1's Monte Carlo
(balance/montecarlo.py: latency 10–40 ms, noise 0.2–1 px, level ±1.5°).
The ball's draws are model variants (rl/model.py Draw) from a pool built
once per env instance; the drive's (rl/cascade.py's gains, ceiling, inertia,
the legs' delays) and the sensing's are per-env arrays, redrawn each episode.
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
    kp: float = 0.05  # 1σ, × the servo's kp (§7 ±5 %)
    kv: float = 0.04  # 1σ, × kv (§7 ±4 %)
    ceiling: float = 0.05  # 1σ, × the torque ceiling (J0 ±5 % §7, as the α ceiling's spread)
    delay_ms: float = 0.15  # 1σ, + every DOF's delay (§7 td on the mean)
    delay_leg_ms: float = 0.1  # 1σ, + each DOF's own (§7: legs ±0.1 ms about the mean)
    inertia: float = 0.1  # uniform ±: × the crank-space inertia (plate mass/inertia [assumed] ±10 %, §7)
    ball_mass: float = 0.05  # uniform ±
    ball_k: float = 0.1  # uniform ±: the inertia ratio (golf's core + cover taken uniform)
    mu: tuple[float, float] = (0.5, 1.5)  # × the impact's μ: not narrowed by any measurement (§7)
    mu_s: tuple[float, float] = (0.5, 1.5)  # × the static friction (rolling, resting), drawn apart from the impact's μ
    ex: float = 0.05  # uniform ±, added to e_x (golf 0.1, ping-pong 0: balance/ball.py; Cross 2002's spread), clipped at 0
    roll: tuple[float, float] = (0.5, 2.0)  # × rolling resistance [placeholder]
    cd: tuple[float, float] = (0.7, 1.3)  # × Cd [placeholder]
    restitution: tuple[float, float] = (0.875, 1.125)  # × e [placeholder: golf 0.80 → 0.70–0.90]
    spin: tuple[float, float] = (0.5, 2.0)  # × torsional friction [placeholder]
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
    ddelay: np.ndarray = field(default_factory=lambda: np.zeros((0, 6)))  # s, per crank
    variant: np.ndarray = field(default_factory=lambda: np.zeros(0, np.int64))
    cam_bias: np.ndarray = field(default_factory=lambda: np.zeros((0, 2)))  # mm, added to every reading
    drop: np.ndarray = field(default_factory=lambda: np.zeros(0))  # probability a frame never reaches the host
    drive: np.ndarray = field(default_factory=lambda: np.ones((0, 4)))  # × kp, kv, ceiling, inertia


def physics(spec: DRSpec, rng: np.random.Generator) -> list[Draw]:
    if not spec.on:
        return [Draw()]
    u = rng.uniform
    return [Draw(ball_mass=1 + u(-spec.ball_mass, spec.ball_mass), ball_k=1 + u(-spec.ball_k, spec.ball_k), mu=u(*spec.mu),
                 roll=u(*spec.roll), cd=u(*spec.cd), restitution=u(*spec.restitution), spin=u(*spec.spin),
                 mu_s=u(*spec.mu_s), ex=u(-spec.ex, spec.ex))
            for _ in range(spec.pool)]


def episode(spec: DRSpec, rng: np.random.Generator, n: int, nvariants: int, cam_dist_mm: float = 0.0) -> Episode:
    if not spec.on:
        mid = 0.5 * (spec.latency_ms[0] + spec.latency_ms[1]) * 1e-3
        return Episode(np.full(n, mid), np.full(n, 0.3), np.zeros((n, 2)), np.zeros(n), np.zeros((n, 6)), np.zeros(n, np.int64),
                       np.zeros((n, 2)), np.zeros(n), np.ones((n, 4)))
    common = _tn(rng, spec.delay_ms * 1e-3, n)
    return Episode(rng.uniform(*spec.latency_ms, n) * 1e-3, rng.uniform(*spec.noise_px, n),
                   rng.uniform(-spec.level_deg, spec.level_deg, (n, 2)), rng.uniform(-1, 1, n) * spec.stamp_ms * 1e-3,
                   common[:, None] + _tn(rng, spec.delay_leg_ms * 1e-3, (n, 6)), rng.integers(nvariants, size=n),
                   rng.uniform(-spec.cam_mm, spec.cam_mm, (n, 2)) + _tilt_offset(rng, spec.cam_deg, cam_dist_mm, n),
                   rng.uniform(0, spec.drop, n),
                   np.stack([1 + _tn(rng, spec.kp, n), 1 + _tn(rng, spec.kv, n), 1 + _tn(rng, spec.ceiling, n),
                             1 + rng.uniform(-spec.inertia, spec.inertia, n)], 1))


def episode_each(spec: DRSpec, rngs: list, nvariants: int, cam_dist_mm: float = 0.0) -> Episode:
    """One env's draws per generator (a benchmark's per-level ones), stacked."""
    eps = [episode(spec, r, 1, nvariants, cam_dist_mm) for r in rngs]
    return Episode(**{f: np.concatenate([getattr(e, f) for e in eps]) for f in Episode.__dataclass_fields__})


def _tilt_offset(rng, deg: float, dist: float, n: int) -> np.ndarray:
    """(n, 2) mm: a camera axis off by up to ±deg reads the ball D·tan δ off, in some direction."""
    r = dist * np.tan(np.radians(rng.uniform(-deg, deg, n)))
    a = rng.uniform(0, 2 * np.pi, n)
    return np.stack([r * np.cos(a), r * np.sin(a)], 1)


ADR_AXES = ("latency", "noise", "level", "delay", "kp", "kv", "ceiling", "inertia")


def adr(ep: Episode, spec: DRSpec, lam: np.ndarray, rng: np.random.Generator, p_boundary: float) -> np.ndarray:
    """ep's draws (k envs) narrowed to the widths lam (per ADR_AXES, × the full range about the nominal), and a
    fraction p_boundary of the envs with one axis at its boundary (±λ of the range): that axis per env (−1: none)."""
    k = len(ep.latency)
    axis = np.where(rng.uniform(size=k) < p_boundary, rng.integers(len(ADR_AXES), size=k), -1)
    sign = rng.choice([-1.0, 1.0], k)

    def squeeze(x, mid, half, a):  # x within mid ± half → λ-scaled, the boundary envs at mid ± λ·half
        u = np.clip((x - mid) / half, -1, 1) * lam[a]
        b = axis == a
        u = np.where(b if u.ndim == 1 else b[:, None], (sign if u.ndim == 1 else sign[:, None]) * lam[a], u)
        return mid + u * half

    lo, hi = spec.latency_ms
    ep.latency = squeeze(ep.latency, 0.5 * (lo + hi) * 1e-3, 0.5 * (hi - lo) * 1e-3, 0)
    lo, hi = spec.noise_px
    ep.noise_px = squeeze(ep.noise_px, 0.5 * (lo + hi), 0.5 * (hi - lo), 1)
    ep.level = squeeze(ep.level, 0.0, spec.level_deg, 2)
    ep.ddelay = squeeze(ep.ddelay, 0.0, 2 * (spec.delay_ms + spec.delay_leg_ms) * 1e-3, 3)
    for j, (a, half) in enumerate(zip(range(4, 8), (2 * spec.kp, 2 * spec.kv, 2 * spec.ceiling, spec.inertia))):
        ep.drive[:, j] = squeeze(ep.drive[:, j], 1.0, half, a)
    return axis
