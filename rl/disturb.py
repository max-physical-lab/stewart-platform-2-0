"""Disturbances as levels: an arbitrary force on the ball, F(t), from a parametric mixture, vectorized over envs.

The world pushes the ball with F(t) (N, world frame, on its center; any direction: a downward or upward part
too). The ball on a rolling contact feels a_d = F/(m(1+k)) along the plate; vertically F changes the load
(lift-off past m·g up). A level holds one episode's draw, as fixed-size parameter arrays (a `Levels` record:
a bank stores them, the oracle labels them, the env replays them bit for bit):
- impulses: up to IMP Poisson arrivals, each a Δv (mm/s, as a velocity jump of the ball: exact, between steps);
- pushes/steps: up to PUSH windows [t0, t1) of a force whose direction turns at a rate (rad/s);
- band-limited noise: an Ornstein–Uhlenbeck acceleration (σ mm/s², correlation τ s: corner 1/(2πτ), 0.2–10 Hz);
- sinusoids/chirps: up to SIN, amplitude (mm/s²), start frequency, sweep rate (Hz/s), phase, direction;
- base motion (table shake): the machine's base accelerating a_b(t) is, in the plate frame, every body's gravity
  g − a_b (equivalence principle): on the ball a force −m·a_b; given as another sinusoid set (`base`) so the
  oracle and the benchmark can tell it apart (the plate's own reaction to it is the drives' and is left out).
Horizontal accelerations are "ball-equivalent" (mm/s² of a_d) and the vertical one is F_z/m (mm/s², up +:
the load is m(g − F_z/m)), so one difficulty scalar d scales every family; an impulse's vertical Δv is the
ball's (up: a hop of 2Δv_z/g, down: absorbed by the plate).
Units: mm, s; forces in N where a body is involved.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .crng import normals

IMP, PUSH, SIN = 6, 3, 2  # most events of each kind per level
FAMILIES = ("impulse", "push", "noise", "sine", "base")


@dataclass
class Levels:
    """n levels' parameters (arrays, first axis = level)."""
    imp_t: np.ndarray  # (n, IMP) s (inf: none)
    imp_dv: np.ndarray  # (n, IMP, 3) mm/s
    push_t0: np.ndarray  # (n, PUSH) s
    push_t1: np.ndarray  # (n, PUSH)
    push_a: np.ndarray  # (n, PUSH, 3) mm/s² (ball-equivalent, direction at t0)
    push_turn: np.ndarray  # (n, PUSH) rad/s about the vertical
    ou_sigma: np.ndarray  # (n,) mm/s² (stationary σ per horizontal axis)
    ou_tau: np.ndarray  # (n,) s
    ou_seed: np.ndarray  # (n,) int
    sin_a: np.ndarray  # (n, SIN) mm/s²
    sin_f0: np.ndarray  # (n, SIN) Hz
    sin_df: np.ndarray  # (n, SIN) Hz/s (chirp)
    sin_ph: np.ndarray  # (n, SIN) rad
    sin_dir: np.ndarray  # (n, SIN) rad (horizontal direction)
    base_a: np.ndarray  # (n,) mm/s² of table shake (horizontal), 0: none
    base_f: np.ndarray  # (n,) Hz
    base_dir: np.ndarray  # (n,) rad
    x0: np.ndarray  # (n, 2) mm: the ball's start on the plate
    v0: np.ndarray  # (n, 2) mm/s
    family: np.ndarray  # (n,) int bitmask over FAMILIES (what the draw contains: the benchmark's strata)
    d: np.ndarray  # (n,) the difficulty scalar it was drawn at

    def __len__(self) -> int:
        return len(self.d)

    def take(self, i) -> Levels:
        return Levels(**{k: v[i] for k, v in vars(self).items()})

    def put(self, idx, src: Levels) -> None:
        """Rows idx of every array from src's (an env's batch taking new levels)."""
        for k, v in vars(src).items():
            getattr(self, k)[idx] = v

    @classmethod
    def empty(cls, n: int) -> Levels:
        """n levels with nothing in them (no events, ball at the center)."""
        return draw(np.random.default_rng(0), n, 0.0)

    def save(self, path) -> None:
        np.savez_compressed(path, **vars(self))

    @classmethod
    def load(cls, path) -> Levels:
        z = np.load(path)
        return cls(**{k: z[k] for k in cls.__dataclass_fields__})


def draw(rng: np.random.Generator, n: int, d, duration: float = 10.0, families=FAMILIES, hold_out=()) -> Levels:
    """n random levels at difficulty d (scalar or (n,)): each family present with probability ½ (at least one),
    magnitudes ∝ d (d = 1: phase 1's hardest nominal kinds, e.g. a 600 mm/s flick, an 800 mm/s² push)."""
    d = np.broadcast_to(np.asarray(d, float), (n,)).copy()
    allowed = [f for f in families if f not in hold_out]
    on = rng.uniform(size=(n, len(FAMILIES))) < 0.5
    on[:, [FAMILIES.index(f) for f in FAMILIES if f not in allowed]] = False
    none = ~on.any(1)
    on[none, rng.choice([FAMILIES.index(f) for f in allowed], none.sum())] = True
    fam = (on * (1 << np.arange(len(FAMILIES)))).sum(1)

    def ang(*shape):
        return rng.uniform(0, 2 * np.pi, shape)

    # impulses: Poisson with mean 1.5 events per level, Δv up to 600·d mm/s, a vertical part up to ±30 %
    k = np.minimum(rng.poisson(1.5, n), IMP) * on[:, 0]
    imp_t = np.where(np.arange(IMP) < k[:, None], np.sort(rng.uniform(0.3, duration - 0.5, (n, IMP)), 1), np.inf)
    mag = rng.uniform(0.2, 1.0, (n, IMP)) * 600 * d[:, None]
    a = ang(n, IMP)
    imp_dv = np.stack([mag * np.cos(a), mag * np.sin(a), mag * rng.uniform(-0.3, 0.3, (n, IMP))], -1)
    # pushes: 1–3 windows, 0.05 s .. the rest of the episode, up to 800·d mm/s², turning up to ±2 rad/s
    kp = rng.integers(1, PUSH + 1, n) * on[:, 1]
    t0 = rng.uniform(0.2, duration - 0.2, (n, PUSH))
    dur = np.exp(rng.uniform(np.log(0.05), np.log(duration), (n, PUSH)))
    live = np.arange(PUSH) < kp[:, None]
    push_t0 = np.where(live, t0, np.inf)
    push_t1 = np.where(live, np.minimum(t0 + dur, duration), np.inf)
    pm = rng.uniform(0.2, 1.0, (n, PUSH)) * 800 * d[:, None]
    pa = ang(n, PUSH)
    push_a = np.stack([pm * np.cos(pa), pm * np.sin(pa), pm * rng.uniform(-0.2, 0.2, (n, PUSH))], -1)
    push_turn = rng.uniform(-2, 2, (n, PUSH)) * (rng.uniform(size=(n, PUSH)) < 0.5)
    # OU: σ up to 400·d mm/s², corner 0.2–10 Hz
    ou_sigma = rng.uniform(0.2, 1.0, n) * 400 * d * on[:, 2]
    ou_tau = 1 / (2 * np.pi * np.exp(rng.uniform(np.log(0.2), np.log(10.0), n)))
    # sines/chirps near the loop's bandwidth (0.5–4 Hz), up to 600·d mm/s²
    sin_a = rng.uniform(0.2, 1.0, (n, SIN)) * 600 * d[:, None] * on[:, 3:4] * (rng.uniform(size=(n, SIN)) < [1.0, 0.5])
    sin_f0 = np.exp(rng.uniform(np.log(0.5), np.log(4.0), (n, SIN)))
    sin_df = np.where(rng.uniform(size=(n, SIN)) < 0.3, rng.uniform(-0.3, 0.3, (n, SIN)), 0.0)
    # table shake: 0.5–8 Hz, up to 1000·d mm/s²
    base_a = rng.uniform(0.2, 1.0, n) * 1000 * d * on[:, 4]
    base_f = np.exp(rng.uniform(np.log(0.5), np.log(8.0), n))
    r0 = 60 * np.sqrt(rng.uniform(size=n)) * np.minimum(1, d)
    a0 = ang(n)
    return Levels(imp_t, imp_dv, push_t0, push_t1, push_a, push_turn, ou_sigma, ou_tau, rng.integers(2**62, size=n),
                  sin_a, sin_f0, sin_df, ang(n, SIN), ang(n, SIN), base_a, base_f, ang(n),
                  np.stack([r0 * np.cos(a0), r0 * np.sin(a0)], 1), np.zeros((n, 2)), fam, d)


def accel(lv: Levels, t: np.ndarray, ou: np.ndarray) -> np.ndarray:
    """(n, 3) mm/s² ball-equivalent acceleration of every level at its time t (n,), the impulses excluded (`kicks`);
    ou (n, 2): the OU state at t (advance it with `ou_step`)."""
    n = len(lv)
    out = np.zeros((n, 3))
    live = (t[:, None] >= lv.push_t0) & (t[:, None] < lv.push_t1)
    rot = lv.push_turn * np.where(live, t[:, None] - lv.push_t0, 0.0)
    c, s = np.cos(rot), np.sin(rot)
    pa = lv.push_a
    out[:, 0] += np.sum(live * (c * pa[..., 0] - s * pa[..., 1]), 1)
    out[:, 1] += np.sum(live * (s * pa[..., 0] + c * pa[..., 1]), 1)
    out[:, 2] += np.sum(live * pa[..., 2], 1)
    out[:, :2] += ou
    phase = 2 * np.pi * (lv.sin_f0 * t[:, None] + 0.5 * lv.sin_df * t[:, None] ** 2) + lv.sin_ph
    amp = lv.sin_a * np.sin(phase)
    out[:, 0] += np.sum(amp * np.cos(lv.sin_dir), 1)
    out[:, 1] += np.sum(amp * np.sin(lv.sin_dir), 1)
    b = -lv.base_a * np.sin(2 * np.pi * lv.base_f * t)  # −a_b on the ball
    out[:, 0] += b * np.cos(lv.base_dir)
    out[:, 1] += b * np.sin(lv.base_dir)
    return out


def ou_step(lv: Levels, ou: np.ndarray, dt: float, z: np.ndarray) -> np.ndarray:
    """The OU state dt later (exact discretization); z (n, 2) standard normals."""
    a = np.exp(-dt / lv.ou_tau)[:, None]
    return a * ou + lv.ou_sigma[:, None] * np.sqrt(1 - a * a) * z


def kicks(lv: Levels, t0: np.ndarray, t1: np.ndarray) -> np.ndarray:
    """(n, 3) mm/s: the sum of the impulses' Δv with arrival in [t0, t1)."""
    due = (lv.imp_t >= t0[:, None]) & (lv.imp_t < t1[:, None])
    return np.sum(due[..., None] * lv.imp_dv, 1)


def ou_noise(lv: Levels, steps: int, start: int = 0) -> np.ndarray:
    """(n, steps, 2) the standard normals of each level's OU process at steps start.. (rl/crng.py: a pure function of
    the level's seed and the step, so a level replays the same in any backend, from any step)."""
    return normals(lv.ou_seed.astype(np.uint64), start, steps, 2, np.empty((len(lv), steps, 2)))


def series(lv: Levels, rate: float, duration: float) -> tuple[np.ndarray, np.ndarray]:
    """The levels on the canonical grid (rate Hz, the host's 800): (n, steps, 3) mm/s² of `accel` at the steps'
    midpoints (the OU advanced at that grid from the level's seed) and (n, steps, 3) mm/s of `kicks` due in each
    step. Every consumer (env, oracle) reads this, so a level is one F(t) whatever its own step."""
    steps, dt = int(round(duration * rate)), 1.0 / rate
    z, ou = ou_noise(lv, steps), np.zeros((len(lv), 2))
    acc, kick = np.empty((len(lv), steps, 3)), np.empty((len(lv), steps, 3))
    for i in range(steps):
        ou = ou_step(lv, ou, dt, z[:, i])
        t = np.full(len(lv), (i + 0.5) * dt)
        acc[:, i] = accel(lv, t, ou)
        kick[:, i] = kicks(lv, t - 0.5 * dt, t + 0.5 * dt)
    return acc, kick
