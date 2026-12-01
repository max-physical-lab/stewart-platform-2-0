"""plant/plant.py's step in numba: the drives (plant/kernel.py over a
plant/bank.py bank), the glue Plant.step does around them (crank reads,
a disabled drive's passive torque, the load, ctrl, air drag, the platform
wrench and the world's loads: plant/external.py) and MuJoCo's mj_step, called by symbol on the plant's own
mjModel and mjData (the same C function the bindings call). Pure
performance: Plant.step's operations in its order, bit for bit
(tests/test_stepper.py against the Python plant step) at macro 1. Reference: Plant.step_py (plant/plant.py), which is the model;
this module is its compiled mirror, and a change to either is a change to both; at the default 5 MuJoCo steps
every 5 DTs where nothing fast is near (plant/multirate.py: a deliberate model change, validated).

`run` steps until a limit (the caller's: the next thing outside the plant
that is due) or a drive's Python callback (a frame other than an F5): the
step that ran one is finished and run returns, so the caller sees what the
callback changed (a frame on a bus) before the next step.
"""

from __future__ import annotations

import math
import operator
from collections.abc import Callable

import mujoco
import numba
import numpy as np

from source.jitcache import fresh

from plant import external
from plant import kernel as K
from plant import multirate as MR
from plant.gate import Gate
from plant.macro import Macro

fresh(__file__)  # compiled in: kernel's, drive's, external's, multirate's (gate's, hit's) code and constants

# G (float constants)
RATIO, J0, EFF, DETENT, DETENTS, FRICTION, OMEGA_C, DT, Q0 = range(9)
# H (ints): has a ball (its air: B, HB), the plate body, then a_adr, a_dof
BALL, PLATE, ADR = range(3)
# B, HB: the ball's constants (plant/hit.py)
# L (limits): run step s only if t_s < PRE, t_s <= END, t_{s+1} < POST and READY > t_{s+1} + 1e-12
PRE, END, POST, READY = range(4)
# C (ints): s, s_stop, s_post (run step s only if s < s_stop, s + 1 < s_post), resume (drive, or -1), callback id,
# force (1: step s whatever the limits, the work before it done by the caller: Plant.step's step)
S, S_STOP, S_POST, RESUME, CBID, FORCE = range(6)


@numba.njit(nogil=True, cache=True)
def steps(m, d, qpos, qvel, ctrl, qfrc, xfrc, xpos, xmat, solref, gct, bct, cdim, tstep, grav, G, H, B, HB, PXG, PXB, hits, fb, push,
          wrench, X, T, E, F, I, rxf, rxi, qf, qi, P, alpha, load, LR, passive, L, C, gated, margin, margin0, thr, shut, p1, p2, pg, geom, gr,
          gj, gv, jt, ja, qprev, dist, acc, gstate, due, turn, shift, Dg, stats, qacc, MI, MF, MV, MA, MW):
    """Plant steps from C[S] (C[S] advanced past each): -> steps done; C[RESUME] ≥ 0 when a
    callback (C[CBID]) of that drive is due within step C[S] (the caller runs it, then calls again).
    MI…MW: plant/multirate.py (MI[ON] 0: MuJoCo every step, as ever)."""
    n, dt, done = F.shape[0], G[DT], 0
    out = np.empty(2, np.int64)
    adr, dof = H[ADR:ADR + n], H[ADR + n:ADR + 2 * n]
    while True:
        s = C[S]
        t = s * dt
        if MI[MR.FLUSH]:  # Python's (Plant.flush): the macro's MuJoCo step now, over the steps it has
            MI[MR.FLUSH] = 0
            if MI[MR.J] and MI[MR.COARSE] and C[RESUME] < 0:
                span = MR.close(MI, MV, MW, ctrl, qfrc, xfrc[H[PLATE]], E, xmat[H[PLATE]], grav, dof, dt)
                MR.physics(m, d, qpos, qvel, ctrl, qfrc, xfrc, xpos, xmat, solref, gct, bct, cdim, tstep, grav, dt, H[BALL],
                           G[RATIO], B, HB, PXG, PXB, hits, fb, push, gated, margin, margin0, thr, shut, p1, p2, pg, geom,
                           gr, gj, gv, jt, ja, qprev, dist, acc, gstate, due, turn, shift, Dg, stats, qacc, MI, MF, MV, MA,
                           MW, xfrc[H[PLATE]], adr, dof, s, span, True)
            break
        start = C[RESUME]
        if start < 0:  # a new step: within the limits?
            t1 = (s + 1) * dt
            force, C[FORCE] = C[FORCE], 0
            if force != 1 and not (s < C[S_STOP] and s + 1 < C[S_POST] and t < L[PRE] and t <= L[END] and t1 < L[POST]
                                   and not L[READY] <= t1 + 1e-12):
                break
            if MI[MR.J] == 0:  # MuJoCo's state is now's
                for i in range(n):  # the shafts (motor side) now
                    q = qpos[H[ADR + i]] - G[Q0 + i]
                    F[i, K.THETA], F[i, K.OMEGA] = G[RATIO] * q, G[RATIO] * qvel[H[ADR + n + i]]
                if MI[MR.ON]:  # a macro starts: coarse only with A known and the ball where it may
                    co, re = MI[MR.AOK] != 0, False
                    if co and H[BALL]:
                        co, re = MR.ball_coarse(hits, qpos, qvel, xpos, xmat, B, HB, MI[MR.K] * dt, t, MF)
                    MR.begin(MI, MV, qpos, qvel, adr, dof, co, re)
            else:  # within a coarse macro: the predicted shafts
                MR.shafts(F, MV, G[RATIO], G[Q0:Q0 + n], K.THETA, K.OMEGA)
            start = 0
        i = K.drives(F, I, rxf, rxi, qf, qi, P, t, start, alpha, out)
        if i < n:
            C[RESUME], C[CBID] = i, out[1]
            return done
        anyp = False
        pk = 0.0  # this step's peak load over the drives: LR's record of it (plant/plant.py `load_steps`)
        for i in range(n):
            a, om = alpha[i], F[i, K.OMEGA]
            passive[i] = 0.0
            if a:
                x = abs(a) / K.ceiling(P, a, om)
                load[i] = K._max(load[i], x)
                pk = K._max(pk, x)
            elif not I[i, K.ENABLED]:
                anyp = True
                passive[i] = (-G[DETENT] * math.sin(G[DETENTS] * (F[i, K.THETA] + F[i, K.ABS0]))
                              - G[FRICTION] * math.tanh(om / G[OMEGA_C]))
        if MI[MR.COARSE]:  # the world's loads metered every step, MuJoCo at the macro's end on its means
            MR.load(MW, E, external.total(s, X, T, xmat[H[PLATE]], wrench, grav, E, dt), grav, xmat[H[PLATE]])
            if MR.tick(MI, MF, MV, MA, MW, alpha, passive, G[J0], G[RATIO], G[EFF], dt):
                span = MR.close(MI, MV, MW, ctrl, qfrc, xfrc[H[PLATE]], E, xmat[H[PLATE]], grav, dof, dt)
                MR.physics(m, d, qpos, qvel, ctrl, qfrc, xfrc, xpos, xmat, solref, gct, bct, cdim, tstep, grav, dt, H[BALL],
                           G[RATIO], B, HB, PXG, PXB, hits, fb, push, gated, margin, margin0, thr, shut, p1, p2, pg, geom,
                           gr, gj, gv, jt, ja, qprev, dist, acc, gstate, due, turn, shift, Dg, stats, qacc, MI, MF, MV, MA,
                           MW, xfrc[H[PLATE]], adr, dof, s, span, True)
        else:
            for i in range(n):
                ctrl[i] = G[J0] * alpha[i]
            qfrc[:] = 0.0
            if external.total(s, X, T, xmat[H[PLATE]], wrench, grav, E, dt):  # the world's loads (plant/external.py)
                external.to_xfrc(xmat[H[PLATE]], E, xfrc[H[PLATE]])
            else:
                xfrc[H[PLATE], 0], xfrc[H[PLATE], 1], xfrc[H[PLATE], 2] = 0.0, 0.0, 0.0
                xfrc[H[PLATE], 3], xfrc[H[PLATE], 4], xfrc[H[PLATE], 5] = 0.0, 0.0, 0.0
            if anyp:
                for i in range(n):
                    qfrc[H[ADR + n + i]] += passive[i] * G[RATIO] / G[EFF]
            MR.physics(m, d, qpos, qvel, ctrl, qfrc, xfrc, xpos, xmat, solref, gct, bct, cdim, tstep, grav, dt, H[BALL], G[RATIO],
                       B, HB, PXG, PXB, hits, fb, push, gated, margin, margin0, thr, shut, p1, p2, pg, geom, gr, gj, gv, jt,
                       ja, qprev, dist, acc, gstate, due, turn, shift, Dg, stats, qacc, MI, MF, MV, MA, MW, xfrc[H[PLATE]],
                       adr, dof, s, dt, False)
        LR[s & (LR.shape[0] - 1)] = pk
        C[S] = s + 1
        done += 1
        if C[RESUME] >= 0:  # this step ran a callback: back to the caller
            C[RESUME] = -1
            break
    return done


BIG = 2 ** 62
LREC = 1 << 14  # steps of per-step peak load kept (`Stepper.lrec`, a power of two: the kernel indexes it by s & (LREC − 1))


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
    constants `shaft` = (DETENT, DETENTS, FRICTION, OMEGA_C)."""

    _entry: Callable[..., int]  # steps' compiled overload for `_held` (`_call`)

    def __init__(self, plant, bank, shaft, gating: bool = True, macro: int = 1):
        m, d, n = plant.m, plant.d, plant.n
        self.gate = Gate(m, d) if gating and m.npair else None
        self.plant, self.bank = plant, bank
        self._bind()
        drag = plant._drag
        self.G = np.array([plant.drive["ratio"], plant.j0, plant.drive["efficiency"], *shaft, m.opt.timestep, *plant.q0],
                          float)
        self.H = np.array([bool(drag), plant._plate, *plant.a_adr, *plant.a_dof], np.int64)
        self.B, self.HB = plant.ball_consts()
        self.fb = np.zeros(15)  # the air's force (0:3), the ball's velocity before the step (3:6), a sub-step's air (6:9),
        #   an impact's wrench on the plate (9:15, plant/impact.py)
        self.passive = np.zeros(n)
        self.lrec = np.zeros(LREC)  # step s's peak load over the drives, at s & (LREC − 1): `load_steps`
        self.mr = Macro(n, macro, float(m.actuator_gear[0, 0]), m.opt.timestep)  # plant/macro.py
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
        self.views = (d.qpos, d.qvel, d.ctrl, d.qfrc_applied, d.xfrc_applied, d.xpos, d.xmat, m.geom_solref, m.geom_contype,
                      m.body_contype, m.geom_condim, timestep(m), m.opt.gravity)
        self._qacc = d.qacc

    def __getstate__(self) -> dict:
        return {**self.__dict__, "md": None, "views": None, "_qacc": None, "_gate": None, "_entry": None,
                "_held": None}  # this process's: _bind, _call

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

    def run(self, s: int, s_stop: int, s_post: int = BIG, pre: float = np.inf, end: float = np.inf,
            post: float = np.inf, ready: float = np.inf, force: int = 0) -> int:
        """Steps from s while within the limits (`steps`), up to the end of a step a callback ran in: -> the step reached."""
        if self.md is None:
            self._bind()
        p, b, C, L = self.plant, self.bank, self.C, self.L
        C[S], C[S_STOP], C[S_POST], C[FORCE] = s, s_stop, s_post, force
        L[PRE], L[END], L[POST], L[READY] = pre, end, post, ready
        while True:
            x = p.ext
            args = (*self.md, *self.views, self.G, self.H, self.B, self.HB, *p.world.px, p.world.hits, self.fb, p.push, p.wrench,
                    x.X, x.T, x.E, b.F, b.I, b.rxf, b.rxi, b.qf, b.qi, b.P,
                    p.alpha, p.load, self.lrec, self.passive, L, C, *self._gate, self._qacc, *self.mr.arrays)
            self._call(args)
            i = int(C[RESUME])
            if i < 0:
                return int(C[S])
            p.s = int(C[S])  # the plant as the callback's step finds it
            p.reads.mark_stale()
            b.callback(i, int(C[CBID]))
