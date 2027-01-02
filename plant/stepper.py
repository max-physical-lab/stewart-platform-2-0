"""plant/plant.py's step in numba: the drives (plant/kernel.py over a
plant/bank.py bank), the glue Plant STEP does around them (crank reads,
a disabled drive's passive torque and the gearbox's hold, the load, ctrl, air drag, the platform
wrench and the world's loads: plant/loads.py) and MuJoCo's mj_step, called by symbol on the plant's own
mjModel and mjData (the same C function the bindings call). Pure
performance: Plant STEP's operations in its order, bit for bit
(tests/test_stepper.py against the Python plant step) at macro 1. Reference: Plant.step_py (plant/plant.py), which is the model;
this module is its compiled mirror, and a change to either is a change to both; at the default 5 MuJoCo steps
every 5 DTs where nothing fast is near (plant/multirate.py: a deliberate model change, validated). Bound to a plant and called by
plant/stepbind.py (Stepper).
"""

from __future__ import annotations

import math

import numba
import numpy as np
from numba.core import types
from numba.experimental import structref

from source.jitcache import fresh

from plant import loads
from plant import kernel as K
from plant import multirate as MR

fresh(__file__)  # compiled in: kernel's, drive's, loads', multirate's (gate's, hit's) code and constants

# G (float constants)
RATIO, J0, EFF, DETENT, DETENTS, HOLD, DT, Q0 = range(8)
# H (ints): has a ball (its air: B, HB), the plate body, then a_adr, a_dof
BALL, PLATE, ADR = range(3)
# B, HB: the ball's constants (plant/hit.py)
# L (limits): run step s only if t_s < PRE, t_s <= END, t_{s+1} < POST and READY > t_{s+1} + 1e-12
PRE, END, POST, READY = range(4)
# C (ints): s, s_stop, s_post (run step s only if s < s_stop, s + 1 < s_post), resume (drive, or -1), callback id,
# force (1: step s whatever the limits, the work before it done by the caller: Plant STEP's step)
S, S_STOP, S_POST, RESUME, CBID, FORCE = range(6)


@numba.njit(nogil=True, cache=True)
def steps(
    m,
    d,
    qpos,
    qvel,
    ctrl,
    qfrc,
    xfrc,
    xpos,
    xmat,
    solref,
    gct,
    bct,
    cdim,
    tstep,
    grav,
    frl,
    G,
    H,
    B,
    HB,
    PXG,
    PXB,
    hits,
    fb,
    push,
    wrench,
    X,
    T,
    E,
    F,
    I,
    rxf,
    rxi,
    qf,
    qi,
    P,
    alpha,
    load,
    LR,
    passive,
    L,
    C,
    gated,
    margin,
    margin0,
    thr,
    shut,
    p1,
    p2,
    pg,
    geom,
    gr,
    gj,
    gv,
    jt,
    ja,
    qprev,
    dist,
    acc,
    gstate,
    due,
    turn,
    shift,
    Dg,
    stats,
    qacc,
    MI,
    MF,
    MV,
    MA,
    MW,
):
    """Plant steps from C[S] (C[S] advanced past each): -> steps done; C[RESUME] ≥ 0 when a
    callback (C[CBID]) of that drive is due within step C[S] (the caller runs it, then calls again).
    MI…MW: plant/multirate.py (MI[ON] 0: MuJoCo every step, as ever)."""
    n, dt, done = F.shape[0], G[DT], 0
    out = np.empty(2, np.int64)
    adr, dof = H[ADR : ADR + n], H[ADR + n : ADR + 2 * n]
    while True:
        s = C[S]
        t = s * dt
        if MI[MR.FLUSH]:  # Python's (Plant.flush): the macro's MuJoCo step now, over the steps it has
            MI[MR.FLUSH] = 0
            if MI[MR.J] and MI[MR.COARSE] and C[RESUME] < 0:
                span = MR.close(MI, MV, MW, ctrl, qfrc, xfrc[H[PLATE]], E, xmat[H[PLATE]], dof, dt)
                MR.physics(
                    m,
                    d,
                    qpos,
                    qvel,
                    ctrl,
                    qfrc,
                    xfrc,
                    xpos,
                    xmat,
                    solref,
                    gct,
                    bct,
                    cdim,
                    tstep,
                    grav,
                    dt,
                    H[BALL],
                    G[RATIO],
                    B,
                    HB,
                    PXG,
                    PXB,
                    hits,
                    fb,
                    push,
                    gated,
                    margin,
                    margin0,
                    thr,
                    shut,
                    p1,
                    p2,
                    pg,
                    geom,
                    gr,
                    gj,
                    gv,
                    jt,
                    ja,
                    qprev,
                    dist,
                    acc,
                    gstate,
                    due,
                    turn,
                    shift,
                    Dg,
                    stats,
                    qacc,
                    MI,
                    MF,
                    MV,
                    MA,
                    MW,
                    xfrc[H[PLATE]],
                    adr,
                    dof,
                    s,
                    span,
                    True,
                )
            break
        start = C[RESUME]
        if start < 0:  # a new step: within the limits?
            t1 = (s + 1) * dt
            force, C[FORCE] = C[FORCE], 0
            if force != 1 and not (
                s < C[S_STOP]
                and s + 1 < C[S_POST]
                and t < L[PRE]
                and t <= L[END]
                and t1 < L[POST]
                and not L[READY] <= t1 + 1e-12
            ):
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
                MR.shafts(F, MV, G[RATIO], G[Q0 : Q0 + n], K.THETA, K.OMEGA)
            start = 0
        i = K.drives(F, I, rxf, rxi, qf, qi, P, t, start, alpha, out)
        if i < n:
            C[RESUME], C[CBID] = i, out[1]
            return done
        anyp = False
        pk = 0.0  # this step's peak load over the drives: LR's record of it (plant/plant.py `load_steps`)
        for i in range(n):
            a, om = alpha[i], F[i, K.OMEGA]
            passive[i], frl[dof[i]] = (
                0.0,
                G[HOLD] * (1 - I[i, K.ENABLED] * math.isnan(F[i, K.PHASE_OFF])),
            )  # (frl: the gearbox's hold, on a released drive and on one with one phase only: hw/params.py HOLD)
            if a:
                x = abs(a) / K.ceiling(P, a, om)
                load[i] = K._max(load[i], x)
                pk = K._max(pk, x)
            elif not I[i, K.ENABLED]:
                anyp = True
                passive[i] = -G[DETENT] * math.sin(G[DETENTS] * (F[i, K.THETA] + F[i, K.ABS0]))
        if MI[MR.COARSE]:  # the world's loads metered every step, MuJoCo at the macro's end on its means
            MR.load(MW, E, loads.total(s, X, T, xmat[H[PLATE]], wrench, E, dt), xmat[H[PLATE]])
            if MR.tick(MI, MF, MV, MA, MW, alpha, passive, G[J0], G[RATIO], G[EFF], dt):
                span = MR.close(MI, MV, MW, ctrl, qfrc, xfrc[H[PLATE]], E, xmat[H[PLATE]], dof, dt)
                MR.physics(
                    m,
                    d,
                    qpos,
                    qvel,
                    ctrl,
                    qfrc,
                    xfrc,
                    xpos,
                    xmat,
                    solref,
                    gct,
                    bct,
                    cdim,
                    tstep,
                    grav,
                    dt,
                    H[BALL],
                    G[RATIO],
                    B,
                    HB,
                    PXG,
                    PXB,
                    hits,
                    fb,
                    push,
                    gated,
                    margin,
                    margin0,
                    thr,
                    shut,
                    p1,
                    p2,
                    pg,
                    geom,
                    gr,
                    gj,
                    gv,
                    jt,
                    ja,
                    qprev,
                    dist,
                    acc,
                    gstate,
                    due,
                    turn,
                    shift,
                    Dg,
                    stats,
                    qacc,
                    MI,
                    MF,
                    MV,
                    MA,
                    MW,
                    xfrc[H[PLATE]],
                    adr,
                    dof,
                    s,
                    span,
                    True,
                )
        else:
            for i in range(n):
                ctrl[i] = G[J0] * alpha[i]
            qfrc[:] = 0.0
            if loads.total(s, X, T, xmat[H[PLATE]], wrench, E, dt):  # the world's loads (plant/loads.py)
                loads.to_xfrc(xmat[H[PLATE]], E, xfrc[H[PLATE]])
            else:
                xfrc[H[PLATE], 0], xfrc[H[PLATE], 1], xfrc[H[PLATE], 2] = 0.0, 0.0, 0.0
                xfrc[H[PLATE], 3], xfrc[H[PLATE], 4], xfrc[H[PLATE], 5] = 0.0, 0.0, 0.0
            if anyp:
                for i in range(n):
                    qfrc[H[ADR + n + i]] += passive[i] * G[RATIO] / G[EFF]
            MR.physics(
                m,
                d,
                qpos,
                qvel,
                ctrl,
                qfrc,
                xfrc,
                xpos,
                xmat,
                solref,
                gct,
                bct,
                cdim,
                tstep,
                grav,
                dt,
                H[BALL],
                G[RATIO],
                B,
                HB,
                PXG,
                PXB,
                hits,
                fb,
                push,
                gated,
                margin,
                margin0,
                thr,
                shut,
                p1,
                p2,
                pg,
                geom,
                gr,
                gj,
                gv,
                jt,
                ja,
                qprev,
                dist,
                acc,
                gstate,
                due,
                turn,
                shift,
                Dg,
                stats,
                qacc,
                MI,
                MF,
                MV,
                MA,
                MW,
                xfrc[H[PLATE]],
                adr,
                dof,
                s,
                dt,
                False,
            )
        LR[s & (LR.shape[0] - 1)] = pk
        C[S] = s + 1
        done += 1
        if C[RESUME] >= 0:  # this step ran a callback: back to the caller
            C[RESUME] = -1
            break
    return done


@structref.register
class PackType(types.StructRef):
    """`steps`' arguments as one object."""


class Pack(structref.StructRefProxy):
    pass


# numba's dispatcher unboxes each argument on every call (~80 of them, 8 µs a call); one struct of them costs 0.7
structref.define_proxy(Pack, PackType, ["args"])


@numba.njit(cache=True)
def pack(args):
    """A Pack of `args`, compiled and cached (`Pack(args)` from Python compiles its constructor in every process)."""
    return Pack(args)


@numba.njit(nogil=True, cache=True)
def packed(held):
    """`steps` on a Pack's arguments (arrays by reference: what is written in place is seen; another object needs
    another Pack)."""
    return steps(*held.args)
