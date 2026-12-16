"""External loads on the machine: what the world (host/world/disturb.py) applies
to the plant each step besides the ball's drag and push.

- Profiles, in NSLOT slots: each a table of rows sampled on the plant's clock
  (one row per K steps, held between: the force's integral is the rows' sum ×
  K·dt exactly), applied at a point fixed on the plate (plate frame, m from
  its origin, the platform center), F and M in the world's frame or the
  plate's (they turn with it). A row is F (N) and M (N·m). Summed with
  Plant.wrench into one wrench about the plate's origin, then handed to MuJoCo
  as it expects an external load: `xfrc_applied` on the plate body (force, and
  torque about its center of mass: `to_xfrc`), the hook MJX and RL code use —
  no `mj_applyFT` binding. A slot past its last row ends (ON 0), or holds its
  last row (HOLD) until stopped. The profile table itself is ours, not a
  MuJoCo or Playground facility: a randomised-force hook there is one sample
  per episode, and these are time series replayed bit for bit inside the numba
  step (no per-step Python), with the meter the response metrics read.
- The meter: since the last read, ∫F dt and ∫M dt (world, M about the plate's
  origin: the force's moment arm in), the peak |F| and |M|, and the latest
  row applied (F, M): what the pages draw.
`total` is the step's sum, in numba: the kernel (plant/stepper.py) inlines
it, the Python step (Plant.step_py) calls it: the same bits.
"""

from __future__ import annotations

import math

import mujoco
import numba
import numpy as np

NSLOT = 4
# X (slots × XN): on, first step, steps per row, rows, row offset in T, hold, frame (0 world, 1 plate), the point (plate frame, m)
ON, S0, K, NROW, OFF, HOLD, FRAME, PX, PY, PZ = range(10)
XN = 10
NR = 6  # a row's columns: F (3), M (3)
# E: the scratch wrench (6: F, M), meter: ∫F dt (3), ∫M dt (3), peak |F|, peak |M|, steps metered, latest F, M (6), anything applied last step,
# IPOS (3): the plate body's center of mass in its frame
W, J, H, FPK, MPK, NM, NOW, LIVE, IPOS = 0, 6, 9, 12, 13, 14, 15, 21, 22
EN = 25


@numba.njit(inline="always")
def total(s, X, T, R, wrench, E, dt):
    """The external wrench at step s (E[W:W+6], about the plate's origin, world), the meter advanced: -> True if there is a wrench to apply."""
    fx, fy, fz = wrench[0], wrench[1], wrench[2]
    mx, my, mz = wrench[3], wrench[4], wrench[5]
    on = fx != 0 or fy != 0 or fz != 0 or mx != 0 or my != 0 or mz != 0
    for j in range(X.shape[0]):
        if X[j, ON] == 0 or s < X[j, S0]:
            continue
        i = int((s - X[j, S0]) // X[j, K])
        if i >= X[j, NROW]:
            if X[j, HOLD] == 0:
                X[j, ON] = 0
                continue
            i = int(X[j, NROW]) - 1
        r = int(X[j, OFF]) + i
        f0, f1, f2, m0, m1, m2 = T[r, 0], T[r, 1], T[r, 2], T[r, 3], T[r, 4], T[r, 5]
        if X[j, FRAME] != 0:  # the plate's frame: turned with it (R row-major, local -> world)
            f0, f1, f2 = (
                R[0] * f0 + R[1] * f1 + R[2] * f2,
                R[3] * f0 + R[4] * f1 + R[5] * f2,
                R[6] * f0 + R[7] * f1 + R[8] * f2,
            )
            m0, m1, m2 = (
                R[0] * m0 + R[1] * m1 + R[2] * m2,
                R[3] * m0 + R[4] * m1 + R[5] * m2,
                R[6] * m0 + R[7] * m1 + R[8] * m2,
            )
        q0, q1, q2 = X[j, PX], X[j, PY], X[j, PZ]
        r0, r1, r2 = (
            R[0] * q0 + R[1] * q1 + R[2] * q2,
            R[3] * q0 + R[4] * q1 + R[5] * q2,
            R[6] * q0 + R[7] * q1 + R[8] * q2,
        )
        fx, fy, fz = fx + f0, fy + f1, fz + f2
        mx, my, mz = mx + m0 + r1 * f2 - r2 * f1, my + m1 + r2 * f0 - r0 * f2, mz + m2 + r0 * f1 - r1 * f0
        on = True
    if not on and E[LIVE] == 0:
        return False
    E[W], E[W + 1], E[W + 2], E[W + 3], E[W + 4], E[W + 5] = fx, fy, fz, mx, my, mz
    E[J], E[J + 1], E[J + 2] = E[J] + fx * dt, E[J + 1] + fy * dt, E[J + 2] + fz * dt
    E[H], E[H + 1], E[H + 2] = E[H] + mx * dt, E[H + 1] + my * dt, E[H + 2] + mz * dt
    E[FPK] = max(E[FPK], math.sqrt(fx * fx + fy * fy + fz * fz))
    E[MPK] = max(E[MPK], math.sqrt(mx * mx + my * my + mz * mz))
    E[NM] += 1 if on else 0
    E[NOW], E[NOW + 1], E[NOW + 2], E[NOW + 3], E[NOW + 4], E[NOW + 5] = fx, fy, fz, mx, my, mz
    E[LIVE] = 1.0 if on else 0.0
    return on


@numba.njit(inline="always")
def to_xfrc(R, E, out):
    """The step's wrench (E[W:W+6], about the plate's origin) as `xfrc_applied` for the plate body:
    the force, and the torque about its center of mass c = origin + R·ipos: M + (origin − c) × F."""
    fx, fy, fz = E[W], E[W + 1], E[W + 2]
    q0, q1, q2 = E[IPOS], E[IPOS + 1], E[IPOS + 2]
    d0, d1, d2 = (
        -(R[0] * q0 + R[1] * q1 + R[2] * q2),
        -(R[3] * q0 + R[4] * q1 + R[5] * q2),
        -(R[6] * q0 + R[7] * q1 + R[8] * q2),
    )
    out[0], out[1], out[2] = fx, fy, fz
    out[3], out[4], out[5] = E[W + 3] + d1 * fz - d2 * fy, E[W + 4] + d2 * fx - d0 * fz, E[W + 5] + d0 * fy - d1 * fx


class External:
    """A plant's external loads: the arrays its step reads."""

    def __init__(self, m: mujoco.MjModel):
        self.X, self.T, self.E = np.zeros((NSLOT, XN)), np.zeros((1, NR)), np.zeros(EN)
        self.E[IPOS : IPOS + 3] = m.body_ipos[m.body("plate").id]
        self.rows: list = [None] * NSLOT  # each slot's rows (T is them end to end)
        self.gen = [0] * NSLOT  # each slot's profiles so far: a stale handle stops nothing

    # ---- profiles ----
    def start(
        self, s0: int, rows: np.ndarray, k: int, point_m=(0, 0, 0), frame: str = "world", hold=False
    ) -> tuple[int, int]:
        """A profile from step s0 (rows n×6: F, M), one row per k steps: -> its handle (slot, generation)."""
        rows, point = np.asarray(rows, float).reshape(-1, NR), np.asarray(point_m, float)
        if (
            not len(rows)
            or not isinstance(k, int)
            or k < 1
            or frame not in ("world", "plate")
            or not np.isfinite(rows).all()
            or point.shape != (3,)
            or not np.isfinite(point).all()
        ):
            raise ValueError("a profile: rows of F, M (finite), an integer k ≥ 1, a finite point, frame world|plate")
        free = [j for j in range(NSLOT) if self.X[j, ON] == 0]
        if not free:
            raise ValueError(f"{NSLOT} disturbances already act: stop one first")
        j = free[0]
        self.rows[j] = rows
        self.X[j] = [1, s0, k, len(rows), 0, bool(hold), frame == "plate", *point]
        self.gen[j] += 1
        self._pack()
        return j, self.gen[j]

    def set_row(self, handle: tuple[int, int], row) -> None:
        """The last row of a held profile replaced now (a live load: the page's hand), between steps."""
        j = handle[0]
        if not self.active(handle):
            raise ValueError("set_row: that profile no longer acts")
        r = np.asarray(row, float).reshape(NR)
        if not np.isfinite(r).all():
            raise ValueError("set_row: a finite row")
        self.rows[j][-1] = r
        self.T[int(self.X[j, OFF]) + len(self.rows[j]) - 1] = r

    def stop(self, handle: tuple[int, int] | None = None) -> None:
        """The profile of `handle` ends now, if it still acts (None: every one)."""
        for i in range(NSLOT) if handle is None else [handle[0]]:
            if handle is not None and self.gen[i] != handle[1]:
                continue  # it ended, and its slot runs another since
            self.X[i, ON] = 0
            self.rows[i] = None
        self._pack()

    def active(self, handle: tuple[int, int]) -> bool:
        return self.gen[handle[0]] == handle[1] and bool(self.X[handle[0], ON])

    def row(self, handle: tuple[int, int], s: int) -> np.ndarray | None:
        """The row `handle` applies at step s (F, M), None if it does not act then."""
        j = handle[0]
        if not self.active(handle) or s < self.X[j, S0]:
            return None
        n = len(self.rows[j])
        i = int((s - self.X[j, S0]) // self.X[j, K])
        return self.rows[j][min(i, n - 1)] if i < n or self.X[j, HOLD] else None

    def _pack(self) -> None:
        """T: the live slots' rows end to end, their offsets in X (between steps only); a slot that
        ended in the step lets its rows go."""
        off, live = 0, []
        for j in range(NSLOT):
            if self.X[j, ON] == 0:
                self.rows[j] = None
            elif self.rows[j] is not None:
                self.X[j, OFF] = off
                off += len(self.rows[j])
                live.append(self.rows[j])
        self.T = np.concatenate(live) if live else np.zeros((1, NR))

    # ---- the meter ----
    def read(self) -> dict:
        """What was applied since the last read (world; N, N·m, s): ∫F dt, ∫M dt, peaks, latest row."""
        E = self.E
        out = {
            "impulse": E[J : J + 3].copy(),
            "angular": E[H : H + 3].copy(),
            "fPeak": float(E[FPK]),
            "mPeak": float(E[MPK]),
            "steps": int(E[NM]),
            "force": E[NOW : NOW + 3].copy(),
            "torque": E[NOW + 3 : NOW + 6].copy(),
        }
        E[J:NOW] = 0
        return out
