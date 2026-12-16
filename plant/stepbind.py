"""The plant step's kernel (plant/stepper.py `steps`) bound to a plant: its model's and data's arrays, the drive bank, the gate and the macro.

`run` steps until a limit (the caller's: the next thing outside the plant
that is due) or a drive's Python callback (a frame other than an F5): the
step that ran one is finished and run returns, so the caller sees what the
callback changed (a frame on a bus) before the next step.
"""

from __future__ import annotations

import operator
from collections.abc import Callable

import mujoco
import numba
import numpy as np

from plant.gate import Gate
from plant.macro import Macro
from plant import multirate as MR
from plant.stepper import CBID, END, FORCE, POST, PRE, READY, RESUME, S, S_POST, S_STOP, steps

BIG = 2**62
LREC = (
    1 << 14
)  # steps of per-step peak load kept (`Stepper.lrec`, a power of two: the kernel indexes it by s & (LREC − 1))


def timestep(m: mujoco.MjModel) -> np.ndarray:
    """A (1,) float64 view of m.opt.timestep in the model's own memory (the kernel's sub-steps set it),
    found by a sentinel written to it."""
    import ctypes

    dt, mark = m.opt.timestep, 0.123456789012345e-3
    m.opt.timestep = mark
    at = bytes((ctypes.c_char * 4096).from_address(m._address)).find(np.float64(mark).tobytes())
    m.opt.timestep = dt
    if at < 0 or at % 8:
        raise RuntimeError("m.opt.timestep not found in the model's memory")
    return np.ctypeslib.as_array((ctypes.c_double * 1).from_address(m._address + at))


class Stepper:
    """The kernel bound to a plant (plant/plant.py: its model, data, ids,
    the drive bank `bank` whose views are its drives) and its passive-shaft
    constants `shaft` = (DETENT, DETENTS, HOLD)."""

    _entry: Callable[..., int]  # steps' compiled overload for `_held` (`_call`)

    def __init__(self, plant, bank, shaft, gating: bool = True, macro: int = 1):
        m, d, n = plant.m, plant.d, plant.n
        self.gate = Gate(m, d) if gating and m.npair else None
        self.plant, self.bank = plant, bank
        self._bind()
        drag = plant._drag
        self.G = np.array(
            [plant.drive["ratio"], plant.j0, plant.drive["efficiency"], *shaft, m.opt.timestep, *plant.q0], float
        )
        self.H = np.array([bool(drag), plant._plate, *plant.a_adr, *plant.a_dof], np.int64)
        self.B, self.HB = plant.ball_consts()
        self.fb = np.zeros(
            15
        )  # the air's force (0:3), the ball's velocity before the step (3:6), a sub-step's air (6:9),
        #   an impact's wrench on the plate (9:15, plant/impact.py)
        self.passive = np.zeros(n)
        self.lrec = np.zeros(LREC)  # step s's peak load over the drives, at s & (LREC − 1): `load_steps`
        self.mr = Macro(n, m.nv, macro, float(m.actuator_gear[0, 0]), m.opt.timestep)  # plant/macro.py
        self.L, self.C = np.full(4, np.inf), np.array([0, 0, BIG, -1, 0, 0], np.int64)
        # steps' compiled overload for the arguments last checked (`_call`): numba's dispatcher resolves
        # every argument's type on each call (12 vs 8 µs a call, oscar loaded; the same code)
        self._held: tuple | None = None  # (and `_entry`, set with it)

    def _bind(self) -> None:
        """The kernel's handles on the plant's MjModel and MjData (addresses, views of their arrays):
        made again where a snapshot restores the plant (another MjData)."""
        m, d = self.plant.m, self.plant.d
        if self.gate:
            self.gate.m, self.gate.d = m, d
        self._gate = (True, *self.gate.arrays()) if self.gate else (False, *Gate.none())
        self.md = (m._address, d._address)
        self.views = (
            d.qpos,
            d.qvel,
            d.ctrl,
            d.qfrc_applied,
            d.xfrc_applied,
            d.xpos,
            d.xmat,
            m.geom_solref,
            m.geom_contype,
            m.body_contype,
            m.geom_condim,
            timestep(m),
            m.opt.gravity,
            m.dof_frictionloss,
        )
        self._qacc = d.qacc

    def __getstate__(self) -> dict:
        return {
            **self.__dict__,
            "md": None,
            "views": None,
            "_qacc": None,
            "_gate": None,
            "_entry": None,
            "_held": None,
        }  # this process's: _bind, _call

    def _call(self, args: tuple) -> None:
        """steps(*args) through its compiled overload: their types (dtype, layout, read-only)
        checked again whenever any argument is another object than at the last check (identity, in C:
        1.2 µs for the ~80 of them, a tuple of ids 3.2), as numba's dispatcher checks them on every call."""
        held = self._held
        if held is None or len(args) != len(held) or not all(map(operator.is_, args, held)):
            self._entry = steps.compile(tuple(numba.typeof(a) for a in args))
            self._held = args
        self._entry(*args)

    def load_steps(self, s0: int, s1: int) -> tuple[np.ndarray, np.ndarray]:
        """(t, peak load over the drives) of each step s0 … s1 − 1 (t: the clock after it, `Plant.t` once it is done):
        what `Plant.take_load().max()` after each of them would have read, in however long runs the kernel stepped them.
        The newest LREC steps are kept: ask before more than that pass. (Not in plant/plant.py: its bytes are the
        law's stamp, 3417ee79^:returning/strike.py PLANT; this changes no step.)"""
        if s1 < s0 or s1 > self.plant.s or s0 < self.plant.s - LREC:
            raise ValueError(f"load_steps({s0}, {s1}): steps up to {self.plant.s} are done, the last {LREC} are kept")
        k = np.arange(s0, s1)
        return (k + 1) * self.plant._dt, self.lrec[k & (LREC - 1)]

    def open(self) -> None:
        """Every pair back to its own margin: before Python collides the model itself (mj_forward)."""
        if self.gate:
            self.gate.open_all()

    def run(
        self,
        s: int,
        s_stop: int,
        s_post: int = BIG,
        pre: float = np.inf,
        end: float = np.inf,
        post: float = np.inf,
        ready: float = np.inf,
        force: int = 0,
    ) -> int:
        """Steps from s while within the limits (`steps`), up to the end of a step a callback ran in: -> the step reached."""
        if self.md is None:
            self._bind()
        p, b, C, L = self.plant, self.bank, self.C, self.L
        C[S], C[S_STOP], C[S_POST], C[FORCE] = s, s_stop, s_post, force
        L[PRE], L[END], L[POST], L[READY] = pre, end, post, ready
        while True:
            x = p.ext
            args = (
                *self.md,
                *self.views,
                self.G,
                self.H,
                self.B,
                self.HB,
                *p.world.px,
                p.world.hits,
                self.fb,
                p.push,
                p.wrench,
                x.X,
                x.T,
                x.E,
                b.F,
                b.I,
                b.rxf,
                b.rxi,
                b.qf,
                b.qi,
                b.P,
                p.alpha,
                p.load,
                self.lrec,
                self.passive,
                L,
                C,
                *self._gate,
                self._qacc,
                *self.mr.arrays,
            )
            self._call(args)
            if (
                held_s := self.mr.MF[MR.HELD_T]
            ) != 0.0:  # steps the kernel left out at rest (plant/multirate.py): their time
                p.d.time += held_s
                self.mr.MF[MR.HELD_T] = 0.0
            i = int(C[RESUME])
            if i < 0:
                return int(C[S])
            p.s = int(C[S])  # the plant as the callback's step finds it
            p.reads.mark_stale()
            b.callback(i, int(C[CBID]))
