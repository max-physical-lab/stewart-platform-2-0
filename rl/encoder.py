"""The host's view of the drives' encoders (docs/hardware/controller-g474.md §3, §5; host/fwreads.py; host/host.py
Reading), per env and drive, batched:

  slots     each drive is asked one register every READ_P (100 Hz), its slots in turn by host/fwreads.py ROTATION
            (balance/f5cols.py ROT_REGS: 0x31 four of six; the flags between carry no angle); per episode a random
            phase in [0, READ_P) and a random place in the rotation
  sample    a 0x31 is served on the drive's next tick: the crank angle SERVE·U(0, 1) after the slot (rl/drivekern.py
            records q at that MuJoCo substep), quantized to the 0x31's CPR counts per motor turn
  arrival   the G474 forwards each drive's latest read with its own stamp on its USB tick: at the host LINK after
            the sample (the stamp is exact: the age is known, A7)
  frame     the encoders carry the hidden zero error (rl/dr.py level): their pose is the setpoint's frame, not the
            plate's (host/host.py: "an encoder zero error is invisible")

`pose` is the linear FK of the latest reads that reached the host (x = Jx·q, the env's own plant), off the base
(mm, deg); `age` per drive (s). The numbers and their sources: docs/hardware/controller-g474.md §3. The reads
are of different instants (up to 2·READ_P + SERVE apart: a flag slot between two 0x31), as on the host.
"""

from __future__ import annotations

import math

import numpy as np

from balance.f5cols import ROT_REGS
from balance.fwread import POS

READ_P = 0.01  # s: each drive's read slot (100 Hz, §3)
SERVE = 1.0e-3  # s: a request waits up to one drive tick to be served (ASSUMED: the F5 tick ~1 kHz, C1)
LINK = 2.0e-3  # s: the reply on the bus (0.24 ms) + the G474's next USB tick + the USB transfer (ASSUMED)
CPR = 16384  # 0x31 counts per motor turn
IS_POS = np.array([r == POS for r in ROT_REGS])


class Encoders:
    def __init__(self, B: int, policy_period: float, n_gear: float, jx: np.ndarray, si: np.ndarray):
        self.K = int(math.ceil(policy_period / READ_P)) + 1  # slots a step can hold
        self.qcount = n_gear * CPR / (2 * math.pi)  # counts per crank rad
        self.jx, self.si = jx, si
        self.phase, self.rot = np.zeros((B, 6)), np.zeros((B, 6), np.int64)
        self.q, self.t = np.zeros((B, 6)), np.zeros((B, 6))  # the latest reads at the host (crank rad, s)
        self.pq, self.pt = np.zeros((B, 6)), np.full((B, 6), np.nan)  # one sampled, not arrived (NaN: none)
        self.ts = np.zeros((B, 6, self.K))
        self.rs = np.full((B, 6, self.K), -1, np.int64)  # the step's sample substeps (rl/drivekern.py; -1 none)
        self.qs = np.zeros((B, 6, self.K))

    def reset(self, idx: np.ndarray, q: np.ndarray, rng: np.random.Generator) -> None:
        """Envs idx start with a read of q (crank rad) at t 0; a fresh phase and rotation place."""
        self.phase[idx] = rng.uniform(0, READ_P, (len(idx), 6))
        self.rot[idx] = rng.integers(0, len(ROT_REGS), (len(idx), 6))
        self.q[idx], self.t[idx], self.pt[idx] = self.quantize(q), 0.0, np.nan

    def quantize(self, q: np.ndarray) -> np.ndarray:
        return np.round(q * self.qcount) / self.qcount

    def schedule(self, t0: np.ndarray, period: float, h: float, rng: np.random.Generator) -> None:
        """The 0x31 samples in [t0, t0 + period) per env (t0 (B,) s; h the substep): rs, ts."""
        n0 = np.ceil((t0[:, None] - self.phase) / READ_P - 1e-9).astype(np.int64)
        self.rs.fill(-1)
        ns = int(round(period / h))
        for j in range(self.K):
            n = n0 + j
            slot = self.phase + n * READ_P
            ok = (slot < t0[:, None] + period - 1e-12) & IS_POS[(n + self.rot) % len(ROT_REGS)]
            s = np.ceil((slot + SERVE * rng.uniform(size=slot.shape) - t0[:, None]) / h - 1e-9).astype(np.int64) - 1
            s = np.clip(s, 0, ns - 1)
            self.rs[..., j] = np.where(ok, s, -1)
            self.ts[..., j] = t0[:, None] + (s + 1) * h

    def arrive(self, t1: np.ndarray) -> None:
        """After the drive filled qs: the reads at the host by t1 (B,) s; a later one waits as pending."""
        tq = np.concatenate([self.pt[..., None], np.where(self.rs >= 0, self.ts, np.nan)], -1)
        qq = np.concatenate([self.pq[..., None], self.quantize(self.qs)], -1)
        here = np.isfinite(tq) & (tq + LINK <= t1[:, None, None] + 1e-12)
        late = np.isfinite(tq) & ~here
        last = np.where(here.any(-1), here.shape[-1] - 1 - np.argmax(here[..., ::-1], -1), -1)
        got = last >= 0
        li = np.maximum(last, 0)[..., None]
        self.q = np.where(got, np.take_along_axis(qq, li, -1)[..., 0], self.q)
        self.t = np.where(got, np.take_along_axis(tq, li, -1)[..., 0], self.t)
        lp = np.where(late.any(-1), late.shape[-1] - 1 - np.argmax(late[..., ::-1], -1), 0)[..., None]
        self.pq = np.take_along_axis(qq, lp, -1)[..., 0]
        self.pt = np.where(late.any(-1), np.take_along_axis(tq, lp, -1)[..., 0], np.nan)

    def pose(self, idx, level: np.ndarray) -> np.ndarray:
        """(k, 6) the reads' pose off the base (mm, deg, pose order), in the encoders' frame (less the zero error)."""
        off = (self.q[idx] @ self.jx.T) / self.si
        off[:, 3:5] -= level
        return off

    def age(self, idx, t_now: np.ndarray) -> np.ndarray:
        return t_now[:, None] - self.t[idx]
