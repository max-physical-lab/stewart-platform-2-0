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

import math

import llvmlite.binding as llvm
import mujoco
import numba
import numpy as np
from numba import types

from . import canbank as CB
from . import drive, gate, hit, jitcache
from . import kernel as K
from .drive import RX_DEPTH
from .gate import Gate
from .mjlib import LIBMUJOCO

jitcache.fresh(__file__, K.__file__, drive.__file__, CB.__file__, gate.__file__, hit.__file__)  # compiled in: their code, constants


llvm.load_library_permanently(LIBMUJOCO)  # its symbols by name: a cached kernel links to them again
_ptr = types.uintp
_mj_step = types.ExternalFunction("mj_step", types.void(_ptr, _ptr))
_mj_applyFT = types.ExternalFunction("mj_applyFT", types.void(_ptr, _ptr, _ptr, _ptr, _ptr, types.intc, _ptr))

# G (float constants)
RATIO, J0, EFF, DRAG_K, DETENT, DETENTS, FRICTION, OMEGA_C, DT, Q0 = range(10)
# H (ints): has a ball (drag), its dof, its body, the plate body, then a_adr, a_dof
BALL, DOF, BODY, PLATE, ADR = range(5)
# B (the ball's floats): air's k_d, k_m, mass, gravity z, CONTACT_W, ζ, τ, τ's v, the machine's box (R, z_lo, z_hi, table)
KD, KM, MASS, GZ, W0, ZETA, TAU, TAU_V, BOX = range(9)
# HB (the ball's ints): its qpos address, its geom
QADR, GEOM = range(2)
# L (limits): run step s only if t_s < PRE, t_s <= END, t_{s+1} < POST, READY > t_{s+1} + 1e-12 and
# t_s < WAKE (the firmware's); F5s due off the buses are delivered here when nothing else of the
# firmware's is (no reply AMIN + NO_REPLY late, no host silent since USB_T for USB_FAULT: NaN none),
# its wake then W_EXACT (what its _rewake gives: host/firmware.py idle_until)
PRE, END, POST, READY, WAKE, W_EXACT, AMIN, NO_REPLY, USB_T, USB_FAULT = range(10)
# C (ints): s, s_stop, s_post (run step s only if s < s_stop, s + 1 < s_post), resume (drive, or -1), callback id
S, S_STOP, S_POST, RESUME, CBID = range(5)


@numba.njit(inline="always")
def _rx(F, I, rxf, rxi, i, t, x, v, slew):
    """An F5 arriving at clocked drive i at t (DriveBank.send)."""
    if I[i, K.RX_LEN] >= RX_DEPTH:  # full: the newest is lost, unseen
        I[i, K.DROPPED] += 1
        return
    I[i, K.N] += 1
    k = (I[i, K.RX_HEAD] + I[i, K.RX_LEN]) % RX_DEPTH
    rxf[i, k, 0], rxf[i, k, 1], rxf[i, k, 2], rxf[i, k, 3] = t, x, v, slew
    rxi[i, k, 0], rxi[i, k, 1], rxi[i, k, 2] = I[i, K.N], K.F5, 0
    I[i, K.RX_LEN] += 1
    F[i, K.HEARD] = K._max(F[i, K.HEARD], t)


@numba.njit(inline="always")
def _deliver(bf, bk, bi, bs, F, I, rxf, rxi, L, t):
    """The F5s due off the buses at t, bus by bus (G474 _events' Bus.step): False (the firmware's to
    run) if anything else of its is due first."""
    due = False
    for b in range(bf.shape[0]):
        due = due or (bi[b, CB.LEN] > 0 and bf[b, bi[b, CB.HEAD], 0] <= t)
    if not due:
        return True
    if (not math.isnan(L[AMIN]) and t - L[AMIN] > L[NO_REPLY]) or (not math.isnan(L[USB_T]) and t - L[USB_T] > L[USB_FAULT]):
        return False
    for b in range(bf.shape[0]):
        while bi[b, CB.LEN] and bf[b, bi[b, CB.HEAD], 0] <= t:
            h = bi[b, CB.HEAD]
            if bk[b, h, 0] != CB.F5:
                return False
            bi[b, CB.HEAD], bi[b, CB.LEN] = (h + 1) % CB.CAP, bi[b, CB.LEN] - 1
            _rx(F, I, rxf, rxi, bk[b, h, 1], bf[b, h, 0], bf[b, h, 1], bf[b, h, 2], bf[b, h, 3])
        bs[b, CB.NEXT] = bf[b, bi[b, CB.HEAD], 0] if bi[b, CB.LEN] else np.inf
    L[WAKE] = L[W_EXACT]  # its _events ran (the buses only): rewoken
    return True


@numba.njit(nogil=True, cache=True)
def steps(m, d, qpos, qvel, ctrl, qfrc, xfrc, xpos, solref, tstep, G, H, B, HB, hits, fb, push, wrench, F, I, rxf, rxi, qf, qi, P,
          bf, bk, bi, bs, alpha, load, passive, L, C, gated, margin, margin0, thr, shut, p1, p2, pg, geom, gr,
          gj, gv, jt, ja, qprev, dist, acc, gstate, due, turn, shift, Dg, stats):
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
                    and not L[READY] <= t1 + 1e-12 and t < L[WAKE]) or not _deliver(bf, bk, bi, bs, F, I, rxf, rxi, L, t):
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
        k = 1
        if H[BALL]:  # balance/hit.py: the contact spring for this approach, sub-steps near the machine, the air
            o, b, a = H[DOF], H[BODY], HB[QADR]
            hit.latch(hits, qvel, o, solref, HB[GEOM], B[W0], B[ZETA], B[TAU], B[TAU_V])
            if hit.near(qpos, qvel, o, a, G[DT], B[BOX:]):
                k = hit.subs(hits[0], G[DT])
            fb[3], fb[4], fb[5] = qvel[o], qvel[o + 1], qvel[o + 2]
            hit.air(qpos, qvel, o, a, B[KD], B[KM], push, fb)
            xfrc[b, 0], xfrc[b, 1], xfrc[b, 2] = fb[0], fb[1], fb[2]
        qfrc[:] = 0.0
        if wrench[0] != 0 or wrench[1] != 0 or wrench[2] != 0 or wrench[3] != 0 or wrench[4] != 0 or wrench[5] != 0:
            _mj_applyFT(m, d, wrench.ctypes.data, wrench.ctypes.data + 24, xpos.ctypes.data + 24 * H[PLATE],
                        H[PLATE], qfrc.ctypes.data)
        if anyp:
            for i in range(n):
                qfrc[H[ADR + n + i]] += passive[i] * G[RATIO] / G[EFF]
        if k > 1:
            tstep[0] = G[DT] / k
        for j in range(k):
            if j:  # the drives' torque held, the air anew
                hit.air(qpos, qvel, H[DOF], HB[QADR], B[KD], B[KM], push, fb[6:])
                xfrc[H[BODY], 0], xfrc[H[BODY], 1], xfrc[H[BODY], 2] = fb[6], fb[7], fb[8]
            if gated:  # the declared pairs that cannot touch at this qpos skip the narrowphase (balance/gate.py)
                gate.update(m, d, qpos, s, margin, margin0, thr, shut, p1, p2, pg, geom, gr, gj, gv, jt, ja, qprev,
                            dist, acc, gstate, due, turn, shift, Dg, stats)
            _mj_step(m, d)
        if k > 1:
            tstep[0] = G[DT]
        if H[BALL]:
            hits[1] = 1.0 if hit.touched(fb[3:6], qvel, H[DOF], fb, B[MASS], B[GZ], G[DT]) else 0.0
        C[S] = s + 1
        done += 1
        if C[RESUME] >= 0:  # this step ran a callback: back to the caller
            C[RESUME] = -1
            break
    return done


BIG = 2 ** 62


def timestep(m: mujoco.MjModel) -> np.ndarray:
    """A (1,) float64 view of m.opt.timestep in the model's own memory (the kernel's sub-steps set it),
    found by a sentinel written to it."""
    import ctypes  # noqa: PLC0415

    dt, mark = m.opt.timestep, 0.123456789012345e-3
    m.opt.timestep = mark
    at = bytes((ctypes.c_char * 4096).from_address(m._address)).find(np.float64(mark).tobytes())
    m.opt.timestep = dt
    if at < 0 or at % 8:
        raise RuntimeError("m.opt.timestep not found in the model's memory")
    return np.ctypeslib.as_array((ctypes.c_double * 1).from_address(m._address + at))


class Stepper:
    """The kernel bound to a plant (balance/plant.py: its model, data, ids,
    the drive bank `bank` whose views are its drives) and its passive-shaft
    constants `shaft` = (DETENT, DETENTS, FRICTION, OMEGA_C)."""

    def __init__(self, plant, bank, shaft, gating: bool = True):
        m, d, n = plant.m, plant.d, plant.n
        self.gate = Gate(m, d) if gating and m.npair else None
        self.plant, self.bank = plant, bank
        self._bind()
        drag = plant._drag
        self.G = np.array([plant.drive["ratio"], plant.j0, plant.drive["efficiency"], drag.k if drag else 0.0, *shaft,
                           m.opt.timestep, *plant.q0], float)
        self.H = np.array([bool(drag), drag.dof if drag else 0, drag.body if drag else 0, plant._plate,
                           *plant.a_adr, *plant.a_dof], np.int64)
        self.B, self.HB = plant.ball_consts()
        self.fb = np.zeros(9)  # the air's force (0:3), the ball's velocity before the step (3:6), a sub-step's air (6:9)
        self.passive = np.zeros(n)
        self.L, self.C = np.full(10, np.inf), np.array([0, 0, BIG, -1, 0], np.int64)
        self.L[[AMIN, USB_T]] = np.nan
        self.no_buses = (np.zeros((0, CB.CAP, 4)), np.zeros((0, CB.CAP, 3), np.int64), np.zeros((0, 2), np.int64),
                         np.zeros((0, 3)))

    def _bind(self) -> None:
        """The kernel's handles on the plant's MjModel and MjData (addresses, views of their arrays):
        made again where a snapshot restores the plant (host/snapshot.py: another MjData)."""
        m, d = self.plant.m, self.plant.d
        if self.gate:
            self.gate.m, self.gate.d = m, d
        self._gate = (True, *self.gate.arrays()) if self.gate else (False, *Gate.none())
        self.md = (m._address, d._address)
        self.views = (d.qpos, d.qvel, d.ctrl, d.qfrc_applied, d.xfrc_applied, d.xpos, m.geom_solref, timestep(m))

    def __getstate__(self) -> dict:
        return {**self.__dict__, "md": None, "views": None, "_gate": None}  # this process's pointers: _bind

    def open(self) -> None:
        """Every pair back to its own margin: before Python collides the model itself (mj_forward)."""
        if self.gate:
            self.gate.open_all()

    def run(self, s: int, s_stop: int, s_post: int = BIG, pre: float = np.inf, end: float = np.inf,
            post: float = np.inf, ready: float = np.inf, fw=None) -> int:
        """Steps from s while within the limits (`steps`; `fw`: the firmware's, WAKE … USB_FAULT,
        none: no firmware), up to the end of a step a callback ran in: -> the step reached
        (`wake`: the firmware's as it left it)."""
        if self.md is None:
            self._bind()
        p, b, C, L = self.plant, self.bank, self.C, self.L
        C[S], C[S_STOP], C[S_POST] = s, s_stop, s_post
        L[PRE], L[END], L[POST], L[READY] = pre, end, post, ready
        if fw is None:
            L[WAKE:] = np.inf, np.inf, np.nan, np.inf, np.nan, np.inf
        else:
            L[WAKE:] = fw
        w = getattr(b, "wires", None)
        buses = self.no_buses if w is None or fw is None else (w.f, w.k, w.i, w.s)
        while True:
            steps(*self.md, *self.views, self.G, self.H, self.B, self.HB, p.hits, self.fb, p.push, p.wrench, b.F, b.I, b.rxf, b.rxi, b.qf, b.qi, b.P,
                  *buses, p.alpha, p.load, self.passive, L, C, *self._gate)
            i = int(C[RESUME])
            if i < 0:
                self.wake = float(L[WAKE])
                return int(C[S])
            p.s, p.synced = int(C[S]), False  # the plant as the callback's step finds it
            b.cbs.pop(int(C[CBID]))(float(b.F[i, K.THETA]))
