"""balance/plant.py's step in numba: the drives (balance/kernel.py over a
balance/bank.py bank), the glue Plant.step does around them (crank reads,
a disabled drive's passive torque, the load, ctrl, air drag, the platform
wrench) and MuJoCo's mj_step, called by symbol on the plant's own
mjModel and mjData (the same C function the bindings call). Pure
performance: Plant.step's operations in its order, bit for bit
(tests/test_stepper.py against the Python plant step).

`run` steps until a limit (the caller's: the next thing outside the plant
that is due) or a drive's Python callback (a frame other than an F5): the
step that ran one is finished and run returns, so the caller sees what the
callback changed (a frame on a bus) before the next step.
"""

from __future__ import annotations

import glob
import math
import os

import llvmlite.binding as llvm
import mujoco
import numba
import numpy as np
from numba import types

from . import kernel as K


def _libmujoco() -> str:
    """The library the bindings load (one image: dlopen hands back the same)."""
    here = os.path.dirname(mujoco.__file__)
    found = sorted(glob.glob(os.path.join(here, "libmujoco*.dylib")) + glob.glob(os.path.join(here, "libmujoco.so*")))
    if not found:
        raise RuntimeError(f"no libmujoco next to {mujoco.__file__}")
    return found[0]


llvm.load_library_permanently(_libmujoco())  # its symbols by name: a cached kernel links to them again
_ptr = types.uintp
_mj_step = types.ExternalFunction("mj_step", types.void(_ptr, _ptr))
_mj_applyFT = types.ExternalFunction("mj_applyFT", types.void(_ptr, _ptr, _ptr, _ptr, _ptr, types.intc, _ptr))

# G (float constants)
RATIO, J0, EFF, DRAG_K, DETENT, DETENTS, FRICTION, OMEGA_C, DT, Q0 = range(10)
# H (ints): has a ball (drag), its dof, its body, the plate body, then a_adr, a_dof
BALL, DOF, BODY, PLATE, ADR = range(5)
# L (limits): run step s only if t_s < PRE, t_s <= END, t_{s+1} < POST, READY > t_{s+1} + 1e-12
PRE, END, POST, READY = range(4)
# C (ints): s, s_stop, s_post (run step s only if s < s_stop, s + 1 < s_post), resume (drive, or -1), callback id
S, S_STOP, S_POST, RESUME, CBID = range(5)


@numba.njit(nogil=True, cache=True)
def steps(m, d, qpos, qvel, ctrl, qfrc, xfrc, xpos, G, H, push, wrench, F, I, rxf, rxi, qf, qi, P,
          alpha, load, passive, L, C):
    """Plant steps from C[S] (C[S] advanced past each): -> steps done; C[RESUME] ≥ 0 when a
    callback (C[CBID]) of that drive is due within step C[S] (the caller runs it, then calls again)."""
    n, dt, done = F.shape[0], G[DT], 0
    out = np.empty(2, np.int64)
    while True:
        s = C[S]
        t = s * dt
        start = C[RESUME]
        if start < 0:  # a new step: within the limits?
            t1 = (s + 1) * dt
            if not (s < C[S_STOP] and s + 1 < C[S_POST] and t < L[PRE] and t <= L[END] and t1 < L[POST]
                    and not L[READY] <= t1 + 1e-12):
                break
            for i in range(n):  # the shafts (motor side) now
                q = qpos[H[ADR + i]] - G[Q0 + i]
                F[i, K.THETA], F[i, K.OMEGA] = G[RATIO] * q, G[RATIO] * qvel[H[ADR + n + i]]
            start = 0
        i = K.drives(F, I, rxf, rxi, qf, qi, P, t, start, alpha, out)
        if i < n:
            C[RESUME], C[CBID] = i, out[1]
            return done
        anyp = False
        for i in range(n):
            a, om = alpha[i], F[i, K.OMEGA]
            passive[i] = 0.0
            if a:
                load[i] = K._max(load[i], abs(a) / K.ceiling(P, a, om))
            elif not I[i, K.ENABLED]:
                anyp = True
                passive[i] = (-G[DETENT] * math.sin(G[DETENTS] * (F[i, K.THETA] + F[i, K.ABS0]))
                              - G[FRICTION] * math.tanh(om / G[OMEGA_C]))
        for i in range(n):
            ctrl[i] = G[J0] * alpha[i]
        if H[BALL]:
            o, b = H[DOF], H[BODY]
            v0, v1, v2 = qvel[o], qvel[o + 1], qvel[o + 2]
            c = -G[DRAG_K] * math.sqrt(v0 * v0 + v1 * v1 + v2 * v2)
            xfrc[b, 0], xfrc[b, 1], xfrc[b, 2] = c * v0 + push[0], c * v1 + push[1], c * v2 + push[2]
        qfrc[:] = 0.0
        if wrench[0] != 0 or wrench[1] != 0 or wrench[2] != 0 or wrench[3] != 0 or wrench[4] != 0 or wrench[5] != 0:
            _mj_applyFT(m, d, wrench.ctypes.data, wrench.ctypes.data + 24, xpos.ctypes.data + 24 * H[PLATE],
                        H[PLATE], qfrc.ctypes.data)
        if anyp:
            for i in range(n):
                qfrc[H[ADR + n + i]] += passive[i] * G[RATIO] / G[EFF]
        _mj_step(m, d)
        C[S] = s + 1
        done += 1
        if C[RESUME] >= 0:  # this step ran a callback: back to the caller
            C[RESUME] = -1
            break
    return done


BIG = 2 ** 62


class Stepper:
    """The kernel bound to a plant (balance/plant.py: its model, data, ids,
    the drive bank `bank` whose views are its drives) and its passive-shaft
    constants `shaft` = (DETENT, DETENTS, FRICTION, OMEGA_C)."""

    def __init__(self, plant, bank, shaft):
        m, d, n = plant.m, plant.d, plant.n
        self.plant, self.bank = plant, bank
        self.md = (m._address, d._address)
        self.views = (d.qpos, d.qvel, d.ctrl, d.qfrc_applied, d.xfrc_applied, d.xpos)
        drag = plant._drag
        self.G = np.array([plant.drive["ratio"], plant.j0, plant.drive["efficiency"], drag.k if drag else 0.0, *shaft,
                           m.opt.timestep, *plant.q0], float)
        self.H = np.array([bool(drag), drag.dof if drag else 0, drag.body if drag else 0, plant._plate,
                           *plant.a_adr, *plant.a_dof], np.int64)
        self.passive = np.zeros(n)
        self.L, self.C = np.full(4, np.inf), np.array([0, 0, BIG, -1, 0], np.int64)

    def run(self, s: int, s_stop: int, s_post: int = BIG, pre: float = np.inf, end: float = np.inf,
            post: float = np.inf, ready: float = np.inf) -> int:
        """Steps from s while within the limits (`steps`), up to the end of a step a callback ran
        in: -> the step reached."""
        p, b, C, L = self.plant, self.bank, self.C, self.L
        C[S], C[S_STOP], C[S_POST] = s, s_stop, s_post
        L[PRE], L[END], L[POST], L[READY] = pre, end, post, ready
        args = (*self.md, *self.views, self.G, self.H, p.push, p.wrench, b.F, b.I, b.rxf, b.rxi, b.qf, b.qi, b.P,
                p.alpha, p.load, self.passive, L, C)
        while True:
            steps(*args)
            i = int(C[RESUME])
            if i < 0:
                return int(C[S])
            b.cbs.pop(int(C[CBID]))(float(b.F[i, K.THETA]))
