"""The plant multi-rate: the drives at their fitted DT (1e-4 s), MuJoCo at a macro step of K·DT.

Why: the plant's timestep is DT only because the SERVO42D model (hwc/motor/emu/servo.py) was fitted
there; MuJoCo's rigid bodies, the weld (solref 1 ms = 2 steps of 5e-4: twin/mjcf.py, built for
stewart XML's own 5e-4) and the machine's contacts (2 ms) are resolved at 5e-4 as well.
mj_step is ~90 % of the kernel's step (docs/simulation.md), so the macro step divides it.

The coupling (co-simulation with an interface Jacobian: Kübler & Schiehlen 2000; Arnold 2007,
Schweizer et al. 2015; multirate partitioning after Gear & Wells 1984). A naive ZOH coupling would
hold the shaft state a macro long under the drive's 10 kHz cascade (kp 450, kv 389 /s: ω_n·H 0.2
at 5e-4), a delay that eats the loop's phase margin. Instead the drives keep their own fast
subsystem: within a macro each crank advances on a local linear model of the whole machine,
    q̈ = b + A·(τ − τ̄),   τ = gear·J0·α + (N/η)·passive   (crank generalized forces)
where A = ∂q̈_crank/∂τ_crank (6×6) is MuJoCo's own constrained response (armature, platform, weld,
contacts), refreshed by finite differences (mj_forwardSkip from the velocity stage, ~4 µs a column)
every A_EVERY s, and b, τ̄ the last physics step's crank accelerations and forces. The drives read
the predicted shafts at every DT (semi-implicit Euler, MuJoCo's own integrator here); at the macro's
end MuJoCo steps K·DT with the macro's mean torque (each crank's impulse exact) and its state
replaces the prediction (the corrector; `stats` keeps the gap). The world's loads are averaged over
the macro the same way, metered every DT as before.

Event-based refinement. A macro runs coarse only when nothing fast is near: the ball far from
anything (two macros' travel, plant/hit.py `near`), over the plate's inside and not at it, or
resting on it (at it, its normal speed relative to the plate under REST_V: a bounce from there is
under 0.13 mm high, its restitution immaterial); else one
DT (the fine plant, bit for bit the single-rate step, plant/hit.py's sub-steps included). A
resting contact needs no PER_CONTACT steps of an impact, only ω·h ≤ REST_W (0.34: 3 mj_steps a 5e-4 macro;
at 0.5 the rolling ball slips 2.6 % of its speed on a rocking plate, at 1.0 6 %, single-rate 0.18 %).

At rest (#794). An idle machine still stepped MuJoCo 2000 times a second on an unchanging state (1.4 CPU s per plant s on a
cloud node, the emulator's ~0.8 core on oscar). So a coarse macro's mj_step is left out where the state is a fixed point (`still`):
every |qvel| < STILL_V and within STILL_DV of what it was when that began, and the cranks' forces and the plate's load within
STILL_F of theirs then, for STILL_AFTER macros running. The drives go on at every DT (their forces are what is watched), and one macro in STILL_CHECK
is stepped whatever they say: what a change the watch does not cover waits at most. In a step left out the positions go on at the
velocities where those are motion (the released drives' soft friction creeps, 4e-5 rad/s, and goes on creeping; under STILL_CREEP it
is the constraints' noise and is not integrated), which at no acceleration is what the step would have done. Acceleration is judged by the velocity it adds up to, not by qacc: a
step after steps left out reads the welds' correction of 1e-9 m (1-3e-3 on the light links, gone the next step), while a real
1e-4 m/s² passes STILL_DV within STILL_AFTER. A machine that is not at rest is the machine of before, bit for bit.

Layout: MI (ints), MF (floats), MV (rows × n: the predicted crank q, q̇, the bias b, τ̄, the
macro's sums of ctrl and of the passive force), MA (A, n × n), MW (the world's wrench, 6,
summed). Kernel callers: plant/stepper.py (`steps`).
"""

from __future__ import annotations

import math

import llvmlite.binding as llvm
import numba
import numpy as np
from numba import types

from source.jitcache import fresh

from plant import gate, hit, impact, loads, rolling
from plant.mjlib import LIBMUJOCO
from source.terms import MULTIRATE_DEFAULTS

fresh(__file__)

llvm.load_library_permanently(LIBMUJOCO)
_mj_step = types.ExternalFunction("mj_step", types.void(types.uintp, types.uintp))
_fwd = types.ExternalFunction("mj_forwardSkip", types.void(types.uintp, types.uintp, types.intc, types.intc))
_integrate = types.ExternalFunction(
    "mj_integratePos",
    types.void(types.uintp, types.CPointer(types.float64), types.CPointer(types.float64), types.float64),
)
STAGE_VEL = 2  # mjSTAGE_VEL: positions and velocities as they are, the acceleration anew

# MI: on, K, fine steps done in this macro, coarse (this macro), resting (this macro), A valid, flush
# (Python's: close the macro now), counts: coarse macros, fine steps, A refreshes, mj_steps
ON, K, J, COARSE, RESTING, AOK, FLUSH, NCOARSE, NFINE, NFD, NMJ, STILL_N, NHELD = range(13)
NI = 13
# MF: A's last refresh (t), constants (REST_V m/s, REST_W, REST_T s, REST_S m/s (slip), A_EVERY s, DELTA N·m, gear), the gap
# at the macro's end: max |Δθ| (motor rad), Σ Δθ², max |Δω|, count; since when the ball is quiet at the plate (NaN)
(
    TA,
    REST_V,
    REST_W,
    REST_T,
    A_EVERY,
    DELTA,
    GEAR,
    DQMAX,
    DQSS,
    DWMAX,
    NGAP,
    QUIET,
    REST_S,
    STILL_V,
    STILL_DV,
    STILL_F,
    HELD_T,
) = range(17)
NF = 17
QP, VP, BIAS, TREF, SCTRL, SPASS, FSTILL = range(7)  # MV rows
NV = 7
# MW: wrench sums (0:6), any wrench, the plate's xfrc this DT (XNOW, 6) and at the last physics step (XREF, 6); at rest, the load (XSTILL, 6) and every
# dof's velocity (VSTILL, nv) when the quiet began
WON, XNOW, XREF, XSTILL, VSTILL = 6, 7, 13, 19, 25
NW = 25
# at rest: thresholds on |qvel| and its change (m/s, rad/s) and the change of a force (N, N·m), then the macros
STILL = {STILL_V: 2e-4, STILL_DV: 1e-5, STILL_F: 1e-4}
STILL_AFTER, STILL_CHECK = (
    200,
    20,
)  # quiet macros before steps are left out (0.1 s), then one in this many stepped (every 10 ms)
# rad/s: under it a velocity is the stiff constraints' noise (1e-6 powered), not carried into positions (integrating it drifts the welds); the released drives' creep (4.4e-5) is over it
STILL_CREEP = 1e-5
NAMES = {
    REST_V: "rest_v",
    REST_S: "rest_slip",
    REST_W: "rest_wh",
    REST_T: "rest_t",
    A_EVERY: "a_every",
    DELTA: "fd_delta",
}
DEFAULTS = {
    k: MULTIRATE_DEFAULTS[n] for k, n in NAMES.items()
}  # (source/terms.py: the values the delivery was measured on)


def arrays(n: int, nv: int, macro: int, gear: float) -> tuple:
    """(MI, MF, MV, MA, MW) of a plant with n drives and nv dofs, `macro` DT steps per MuJoCo step (1: off)."""
    if macro < 1:
        raise ValueError(f"multirate: macro {macro} < 1")
    MI, MF = np.zeros(NI, np.int64), np.zeros(NF)
    MI[ON], MI[K] = macro > 1, macro
    for k, v in DEFAULTS.items():
        MF[k] = v
    for k, v in STILL.items():
        MF[k] = v
    MF[GEAR], MF[TA], MF[QUIET] = gear, -np.inf, np.nan
    return MI, MF, np.zeros((NV, n)), np.zeros((n, n + 6)), np.zeros(NW + nv)  # MA: A, then ∂q̈/∂(plate xfrc)


@numba.njit(cache=True)
def ball_coarse(hits, qpos, qvel, xpos, xmat, B, HB, span, t, MF):
    """-> (may the next `span` from t run coarse, is it because the ball rests): far from all it can touch,
    over the plate's inside and not at it, or resting on it: at it, its normal speed relative to the plate
    under REST_V for REST_T (an impact's passes through 0 for a fraction of its contact time; the ball
    hopping clear of the plate starts the clock again) (plant/hit.py's zones at this span)."""
    o, a, q = HB[hit.DOF], HB[hit.QADR], HB[hit.PDOF]
    quiet = MF[QUIET]
    MF[QUIET] = np.nan
    if not hit.near(qpos, qvel, o, a, span, B[hit.BOX : hit.BOX + 4]):
        return True, False
    x, y, z = hit.local(qpos, xpos, xmat, a, HB[hit.PLATE])
    speed = math.sqrt(qvel[o] ** 2 + qvel[o + 1] ** 2 + qvel[o + 2] ** 2)
    pad = (
        2.0
        * span
        * (
            speed
            + math.sqrt(qvel[q] ** 2 + qvel[q + 1] ** 2 + qvel[q + 2] ** 2)
            + B[hit.RP] * math.sqrt(qvel[q + 3] ** 2 + qvel[q + 4] ** 2 + qvel[q + 5] ** 2)
        )
    )
    if not (z > B[hit.TOP] and math.sqrt(x * x + y * y) < B[hit.RIN] - pad):
        return False, False  # by the rim, a part, the table: the fine plant
    if z - B[hit.TOP] - 0.5 * (B[hit.RP] - B[hit.RIN]) > pad:
        return True, False
    if (
        hit.approach(qpos, qvel, xmat, B, HB, x, y, z, speed, span) >= MF[REST_V]
        or slip(qpos, qvel, xpos, xmat, B, HB) >= MF[REST_S]
    ):
        return False, False
    MF[QUIET] = t if math.isnan(quiet) else quiet
    rest = t - MF[QUIET] >= MF[REST_T]
    return rest, rest


@numba.njit(cache=True)
def slip(qpos, qvel, xpos, xmat, B, HB):
    """m/s: the ball's contact point sliding on the plate (≈ 0 rolling; a jolt of the plate faster than
    friction can carry the ball, a tap: the contact's resolution matters again). World frame; the plate's
    and the ball's orientations as MuJoCo last computed them."""
    o, a, q, p, bb = HB[hit.DOF], HB[hit.QADR], HB[hit.PDOF], HB[hit.PLATE], HB[hit.BODY]
    r = 0.5 * (B[hit.RP] - B[hit.RIN])  # the ball's radius
    n0, n1, n2 = xmat[p, 2], xmat[p, 5], xmat[p, 8]  # the plate's normal
    w0, w1, w2 = qvel[q + 3], qvel[q + 4], qvel[q + 5]  # the plate's ω (local) -> world
    pw0 = xmat[p, 0] * w0 + xmat[p, 1] * w1 + xmat[p, 2] * w2
    pw1 = xmat[p, 3] * w0 + xmat[p, 4] * w1 + xmat[p, 5] * w2
    pw2 = xmat[p, 6] * w0 + xmat[p, 7] * w1 + xmat[p, 8] * w2
    w0, w1, w2 = qvel[o + 3], qvel[o + 4], qvel[o + 5]  # the ball's ω (local) -> world
    bw0 = xmat[bb, 0] * w0 + xmat[bb, 1] * w1 + xmat[bb, 2] * w2
    bw1 = xmat[bb, 3] * w0 + xmat[bb, 4] * w1 + xmat[bb, 5] * w2
    bw2 = xmat[bb, 6] * w0 + xmat[bb, 7] * w1 + xmat[bb, 8] * w2
    c0, c1, c2 = qpos[a] - r * n0 - xpos[p, 0], qpos[a + 1] - r * n1 - xpos[p, 1], qpos[a + 2] - r * n2 - xpos[p, 2]
    v0 = qvel[o] + r * (bw2 * n1 - bw1 * n2) - qvel[q] - (pw1 * c2 - pw2 * c1)  # ω_b × (−r n) − ω_p × c
    v1 = qvel[o + 1] + r * (bw0 * n2 - bw2 * n0) - qvel[q + 1] - (pw2 * c0 - pw0 * c2)
    v2 = qvel[o + 2] + r * (bw1 * n0 - bw0 * n1) - qvel[q + 2] - (pw0 * c1 - pw1 * c0)
    vn = v0 * n0 + v1 * n1 + v2 * n2
    return math.sqrt((v0 - vn * n0) ** 2 + (v1 - vn * n1) ** 2 + (v2 - vn * n2) ** 2)


@numba.njit(cache=True)
def begin(MI, MV, qpos, qvel, adr, dof, coarse, resting):
    """A macro starts here (MuJoCo's state is now's): coarse or one DT."""
    MI[COARSE], MI[RESTING] = coarse, resting
    if coarse:
        for i in range(adr.shape[0]):
            MV[QP, i], MV[VP, i] = qpos[adr[i]], qvel[dof[i]]
            MV[SCTRL, i], MV[SPASS, i] = 0.0, 0.0


@numba.njit(cache=True)
def shafts(F, MV, ratio, q0, theta, omega):
    """The drives' shafts (F[:, theta], F[:, omega], motor side) at the predicted crank state."""
    for i in range(F.shape[0]):
        F[i, theta], F[i, omega] = ratio * (MV[QP, i] - q0[i]), ratio * MV[VP, i]


@numba.njit(cache=True)
def load(MW, E, on, R):
    """One DT's world loads into the macro's sums (loads.total just wrote them; R: the plate's
    xmat), and as the plate's xfrc this DT (the predictor's)."""
    if on:
        for c in range(6):
            MW[c] += E[loads.W + c]
        MW[WON] = 1.0
        loads.to_xfrc(R, E, MW[XNOW : XNOW + 6])
    else:
        MW[XNOW : XNOW + 6] = 0.0


@numba.njit(cache=True)
def tick(MI, MF, MV, MA, MW, alpha, passive, j0, ratio, eff, dt):
    """One DT of the drives' torques: summed, and the predicted cranks advanced on them and on the
    plate's load this DT (a tap within the macro) -> the macro is complete."""
    n, g = MV.shape[1], MF[GEAR]
    for i in range(n):
        MV[SCTRL, i] += j0 * alpha[i]
        MV[SPASS, i] += passive[i] * ratio / eff
    for i in range(n):
        a = MV[BIAS, i]
        for k in range(n):
            a += MA[i, k] * (g * (j0 * alpha[k]) + passive[k] * ratio / eff - MV[TREF, k])
        for c in range(6):
            a += MA[i, n + c] * (MW[XNOW + c] - MW[XREF + c])
        MV[VP, i] += a * dt
        MV[QP, i] += MV[VP, i] * dt
    MI[J] += 1
    return MI[J] >= MI[K]


@numba.njit(cache=True)
def close(MI, MV, MW, ctrl, qfrc, xfrc_plate, E, R, dof, dt):
    """The macro's mean torque, passive force and world wrench for MuJoCo
    -> its span (s): J·DT."""
    j = MI[J]
    for i in range(dof.shape[0]):
        ctrl[i] = MV[SCTRL, i] / j
    qfrc[:] = 0.0
    for i in range(dof.shape[0]):
        qfrc[dof[i]] += MV[SPASS, i] / j
    if MW[WON] != 0.0:
        for c in range(6):
            E[loads.W + c] = MW[c] / j
        loads.to_xfrc(R, E, xfrc_plate)
    else:
        for c in range(6):
            xfrc_plate[c] = 0.0
    MW[:XNOW] = 0.0
    return j * dt


@numba.njit(cache=True)
def rest_k(w, span, MF):
    """mj_steps for a resting contact of spring w over span: stable (ω·h ≤ REST_W), not an impact's."""
    return max(1, int(math.ceil(w * span / MF[REST_W] - 1e-9)))


@numba.njit(cache=True)
def still(MI, MF, MV, MW, qvel, ctrl, qfrc, xplate, dof):
    """A coarse macro is about to step MuJoCo: may the step be left out, the machine at a fixed point?"""
    g = MF[GEAR]
    quiet = True
    for i in range(qvel.shape[0]):
        if not (abs(qvel[i]) < MF[STILL_V] and abs(qvel[i] - MW[VSTILL + i]) <= MF[STILL_DV]):
            quiet = False
            break
    if quiet:
        for i in range(dof.shape[0]):
            if not abs(g * ctrl[i] + qfrc[dof[i]] - MV[FSTILL, i]) <= MF[STILL_F]:
                quiet = False
        for c in range(6):
            if not abs(xplate[c] - MW[XSTILL + c]) <= MF[STILL_F]:
                quiet = False
    if not quiet:
        MI[STILL_N] = 0
        for i in range(qvel.shape[0]):
            MW[VSTILL + i] = qvel[i]
        for i in range(dof.shape[0]):
            MV[FSTILL, i] = g * ctrl[i] + qfrc[dof[i]]
        for c in range(6):
            MW[XSTILL + c] = xplate[c]
        return False
    MI[STILL_N] += 1
    return MI[STILL_N] > STILL_AFTER and MI[STILL_N] % STILL_CHECK != 0


@numba.njit(cache=True)
def hold(m, MI, MF, MV, MW, qpos, qvel, ctrl, qfrc, xplate, dof, span):
    """The step left out: the positions go on at qvel (where it is motion, not noise); the next macro's bias is none, its reference forces these,
    `span` is owed to d.time."""
    for i in range(qvel.shape[0]):
        if abs(qvel[i]) > STILL_CREEP:  # (the whole vector: a creep's smaller components keep the loops closed)
            _integrate(m, qpos.ctypes, qvel.ctypes, span)
            break
    g = MF[GEAR]
    MI[J], MI[COARSE] = 0, 0
    MI[NCOARSE] += 1
    MI[NHELD] += 1
    for i in range(dof.shape[0]):
        MV[BIAS, i], MV[TREF, i] = 0.0, g * ctrl[i] + qfrc[dof[i]]
    for c in range(6):
        MW[XREF + c] = xplate[c]
    MF[HELD_T] += span


@numba.njit(cache=True)
def left_out(coarse, m, MI, MF, MV, MW, qpos, qvel, ctrl, qfrc, xplate, dof, span):
    """A coarse macro at rest: the step is left out (`still`, `hold`) and this is True."""
    if coarse and still(MI, MF, MV, MW, qvel, ctrl, qfrc, xplate, dof):
        hold(m, MI, MF, MV, MW, qpos, qvel, ctrl, qfrc, xplate, dof, span)
        return True
    return False


@numba.njit(cache=True)
def substeps(coarse, MI, MF, k, w, span):
    """A macro's sub-steps: a resting contact's (ω = w) need stability only, not an impact's resolution."""
    return rest_k(w, span, MF) if coarse and MI[RESTING] and k > 1 else k


@numba.njit(cache=True)
def after(m, d, MI, MF, MV, MA, MW, qacc, qpos, qvel, ctrl, qfrc, xplate, dof, adr, ratio, t):
    """After MuJoCo's step of `span`: the gap to the prediction (a coarse macro), the bias and τ̄ for
    the next one, A refreshed when due (MuJoCo's acceleration stage again with
    each crank's force nudged: m, d as the kernel's mj_step takes them)."""
    n, g = dof.shape[0], MF[GEAR]
    if MI[COARSE]:
        MI[NCOARSE] += 1
        for i in range(n):
            e, w = ratio * abs(qpos[adr[i]] - MV[QP, i]), ratio * abs(qvel[dof[i]] - MV[VP, i])
            MF[DQMAX], MF[DWMAX] = max(MF[DQMAX], e), max(MF[DWMAX], w)
            MF[DQSS] += e * e
        MF[NGAP] += n
    else:
        MI[NFINE] += 1
    MI[J], MI[COARSE] = 0, 0
    for i in range(n):
        MV[BIAS, i], MV[TREF, i] = qacc[dof[i]], g * ctrl[i] + qfrc[dof[i]]
    for c in range(6):
        MW[XREF + c] = xplate[c]
    if MI[AOK] and t - MF[TA] < MF[A_EVERY]:
        return
    delta = MF[DELTA]
    for k in range(n):
        keep = qfrc[dof[k]]
        qfrc[dof[k]] = keep + delta
        _fwd(m, d, STAGE_VEL, 1)
        for i in range(n):
            MA[i, k] = (qacc[dof[i]] - MV[BIAS, i]) / delta
        qfrc[dof[k]] = keep
    for c in range(6):  # the plate's load: force (N), torque (N·m) at its center of mass
        keep = xplate[c]
        xplate[c] = keep + delta
        _fwd(m, d, STAGE_VEL, 1)
        for i in range(n):
            MA[i, n + c] = (qacc[dof[i]] - MV[BIAS, i]) / delta
        xplate[c] = keep
    _fwd(m, d, STAGE_VEL, 1)  # d's acceleration stage as the step left it
    MI[AOK], MI[NFD], MF[TA] = 1, MI[NFD] + 1, t


@numba.njit(cache=True)
def physics(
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
    ball,
    ratio,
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
    xplate,
    adr,
    dof,
    s,
    span,
    coarse,
):
    """MuJoCo over `span` (one step, or a coarse macro's) on the torques, forces and loads set: the ball's
    spring, sub-steps and air (plant/hit.py), its impacts (plant/impact.py: fb[9:15] the plate's share), the gate,
    mj_step; then the multi-rate bookkeeping. dt: the
    plant's DT (tstep's value between steps), ball: it has one, ratio: the gear's N."""
    if left_out(coarse, m, MI, MF, MV, MW, qpos, qvel, ctrl, qfrc, xplate, dof, span):
        return
    k, fired = 1, False
    if ball:  # plant/hit.py: the contact spring for this approach, sub-steps near the machine, the air
        k = hit.before(hits, qpos, qvel, xpos, xmat, solref, gct, bct, B, HB, PXG, PXB, span, push, fb)
        xfrc[HB[hit.BODY], 0], xfrc[HB[hit.BODY], 1], xfrc[HB[hit.BODY], 2] = fb[0], fb[1], fb[2]
        k = substeps(coarse, MI, MF, k, hits[0], span)
    if k > 1 or coarse:
        tstep[0] = span / k
    for j in range(k):
        if ball:  # the drives' torque held; the air anew, the ball's breakaway and rolling resistance on top
            rolling.substep(j, hits, qpos, qvel, B, HB, push, fb, grav, xfrc, span / k)
        fired = ball and impact.strike(hits, qpos, qvel, cdim, xplate, B, HB, span / k, fb[9:15])
        if gated:  # the declared pairs that cannot touch at this qpos skip the narrowphase (plant/gate.py)
            gate.update(
                m,
                d,
                qpos,
                s,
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
            )
        _mj_step(m, d)
        if fired and j < k - 1:  # the plate's reaction was this step's only
            impact.unload(xplate, fb)
    if k > 1 or coarse:
        tstep[0] = dt
    if ball:
        hit.after(hits, qpos, qvel, B, HB, span, fb, grav)
    if MI[ON]:
        MI[NMJ] += k
        # the last step's reaction stays on the plate through `after`: the bias (qacc), XREF and A's refresh then
        # all see the load that step had (the bias with it and A without made a bogus MA within the impact's window)
        after(m, d, MI, MF, MV, MA, MW, qacc, qpos, qvel, ctrl, qfrc, xplate, dof, adr, ratio, s * dt)
    if fired:
        impact.unload(xplate, fb)
