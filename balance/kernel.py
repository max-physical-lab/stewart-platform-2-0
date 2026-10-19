"""The drives' step in numba: balance/drive.py Drive.step and balance/servo.py
Servo.step for all of a plant's drives at once, over balance/bank.py's arrays.

Pure performance: every operation is the Python model's, in its order (the
same IEEE double operations give the same bits; Python's min/max are spelled
out, their tie and signed-zero picks included). tests/test_bank.py checks it
step by step against the Python Drive. A frame is data here (an F5: its
target, speed, slew) or a callback (any other: the Python closure of
balance/bank.py, `CB`): the kernel stops at a callback's turn (`out`: the
drive, the callback's id) and the caller runs it, then calls again; the
step goes on from that drive (its loops re-read their state).

Layout: row i of F (float) and I (int) is drive i, columns below; the RX
FIFO a ring of RX_DEPTH (head I[i, RX_HEAD]); the in-flight commands
(Drive.queue, a heap there) a list sorted by (due, n) here: the same pop
order, n being unique. A frame is a float row (t, then an F5's target,
rad/s, slew: `rxf`, `qf`) and an int row (n, kind, callback id: `rxi`, `qi`). NaN stands for None (over_since, reenable_at).
The servo's own queue (Drive feeds it commands due at −inf: all due at its
next step, the last one winning) is one pending command (S_P*).
"""

from __future__ import annotations

import math

import numba
import numpy as np

from source.jitcache import fresh

from .drive import AT_REST, AT_TARGET, REPLY_PROC, RX_DEPTH

fresh(__file__)  # drive's constants are compiled in: keyed to them too (source/jitcache.py)

# F columns
(TD, PERIOD, NEXT_TICK, DEAD, SERVED, BUSY, ABS0, ZERO_AT, DELTA, STALL_ERR, STALL_TIME, SILENCE, OVER_SINCE,
 REENABLE_AT, FROZEN, DEAF0, DEAF1, HEARD, THETA, OMEGA, S_TARGET, S_V, S_SLEW, S_R, S_RD, S_PT, S_PV, S_PS,
 STALL_LAG) = range(29)
NF = 29
# I columns
CLOCKED, ENABLED, TRIPPED, STOPPED, BRAKING, N, DROPPED, REFUSED, PENDING, RX_HEAD, RX_LEN, Q_LEN = range(12)
NI = 12
# servo params (P): the fitted ones, then the dq ceiling's tables (balance/servo.py with_vdc;
# DW 0: none): accelerating P[NP:NP+NDQ], braking P[NP+NDQ:NP+2·NDQ]
KP, FF, KV, AMAX, PACC, PBRK, DT, DW, NDQ = range(9)
NP = 9
SERVO_KEYS = ("kp", "ff", "kv", "amax", "pacc", "pbrk", "dt")
QCAP = 32  # in-flight commands per drive at first (a few in use: an F5's dead time, a 0x9D reply; grown by bank.py)
CB, F5, READ, READY = 0, 1, 2, 3  # frame kinds (READ: a read request, READY: its reply leaving: balance/fwread.py)
ROOM, REPLY_DUE = -1, -2  # `out[1]` for the caller: grow the in-flight list; send drive i's reply (fwread.ready)
INF = math.inf


@numba.njit(inline="always")
def _min(a, b):  # Python's min(a, b): a unless b < a
    return b if b < a else a


@numba.njit(inline="always")
def _max(a, b):  # Python's max(a, b): a unless b > a
    return b if b > a else a


@numba.njit(inline="always")
def _clip(x, lim):
    return _min(_max(x, -lim), lim)


def pack(p: dict) -> np.ndarray:
    """P of a servo's params (balance/servo.py): its fitted values, its dq tables if any."""
    head = [p[k] for k in SERVO_KEYS]
    if "dq" not in p:
        return np.array(head + [0.0, 0.0], float)
    dw, acc, brk = p["dq"]
    if len(acc) != len(brk) or len(acc) < 2:
        raise ValueError("pack: the dq tables must be the same length, at least 2")
    return np.array(head + [dw, len(acc)] + list(acc) + list(brk), float)


@numba.njit(inline="always")
def ceiling(P, a, omega):
    """balance/servo.py ceiling, the same operations."""
    w = abs(omega)
    if P[DW] > 0:
        n = int(P[NDQ])
        last = n - 1
        base = NP if a * omega > 0 else NP + n
        x = w / P[DW]
        if x >= last:  # past the table: its last power, held
            return _min(P[AMAX], P[base + last] * last / x)
        i = int(x)
        return _min(P[AMAX], P[base + i] + (x - i) * (P[base + i + 1] - P[base + i]))
    return _min(P[AMAX], (P[PACC] if a * omega > 0 else P[PBRK]) / _max(w, 1e-6))


@numba.njit(inline="always")
def _servo(F, I, i, P, theta, omega):
    """Servo.step (its queue: the pending command)."""
    if I[i, PENDING]:
        F[i, S_TARGET], F[i, S_V], F[i, S_SLEW] = F[i, S_PT], F[i, S_PV], F[i, S_PS]
        I[i, PENDING] = 0
    if F[i, S_SLEW] == INF:
        F[i, S_R], F[i, S_RD] = F[i, S_TARGET], 0.0
    else:
        e = F[i, S_TARGET] - F[i, S_R]
        sg = 1.0 if e > 0 else (-1.0 if e < 0 else 0.0)
        vdes = sg * _min(F[i, S_V], math.sqrt(2 * F[i, S_SLEW] * abs(e)))
        F[i, S_RD] += _clip(vdes - F[i, S_RD], F[i, S_SLEW] * P[DT])
        F[i, S_R] += F[i, S_RD] * P[DT]
    w = _clip(P[KP] * (F[i, S_R] - theta) + P[FF] * F[i, S_RD], F[i, S_V])
    a = P[KV] * (w - omega)
    return _clip(a, ceiling(P, a, omega))


@numba.njit(inline="always")
def _hold_here(F, I, i, th):
    I[i, PENDING] = 0
    F[i, S_TARGET] = th
    F[i, S_R] = th
    F[i, S_RD], F[i, S_V], F[i, S_SLEW] = 0.0, INF, INF
    I[i, BRAKING] = 0


@numba.njit(inline="always")
def _at_rest(F, i):
    return abs(F[i, S_R] - F[i, S_TARGET]) <= AT_TARGET and abs(F[i, S_RD]) <= AT_REST


@numba.njit(inline="always")
def _copy(qf, qi, i, k, j):
    for c in range(4):
        qf[i, k, c] = qf[i, j, c]
    for c in range(3):
        qi[i, k, c] = qi[i, j, c]


@numba.njit(cache=True)
def qpush(I, qf, qi, i, t, n, kind, cb, p0, p1, p2):
    """Into drive i's in-flight list, sorted by (due, n)."""
    k = I[i, Q_LEN]
    if k == qf.shape[1]:  # the kernel's own (a clocked F5 served: a few at most); Python grows the list first
        raise RuntimeError("a drive's in-flight commands overflow its list")
    while k > 0 and (qf[i, k - 1, 0] > t or (qf[i, k - 1, 0] == t and qi[i, k - 1, 0] > n)):
        _copy(qf, qi, i, k, k - 1)
        k -= 1
    qf[i, k, 0], qf[i, k, 1], qf[i, k, 2], qf[i, k, 3] = t, p0, p1, p2
    qi[i, k, 0], qi[i, k, 1], qi[i, k, 2] = n, kind, cb
    I[i, Q_LEN] += 1


@numba.njit(inline="always")
def _qpop(I, qf, qi, i):
    m = I[i, Q_LEN] - 1
    for k in range(m):
        _copy(qf, qi, i, k, k + 1)
    I[i, Q_LEN] = m


@numba.njit(cache=True)
def request(F, I, rxf, rxi, i, t, k, ep, reg):
    """A read request (the k-th of the firmware's to clocked drive i, its epoch ep, register reg) arriving
    at t: DriveView.request's frame, into the RX FIFO as data (READ) instead of a callback."""
    if I[i, RX_LEN] >= RX_DEPTH:  # full: the newest is lost, unseen
        I[i, DROPPED] += 1
        return
    I[i, N] += 1
    j = (I[i, RX_HEAD] + I[i, RX_LEN]) % RX_DEPTH
    rxf[i, j, 0], rxf[i, j, 1], rxf[i, j, 2], rxf[i, j, 3] = t, ep, reg, 0.0
    rxi[i, j, 0], rxi[i, j, 1], rxi[i, j, 2] = I[i, N], READ, k
    I[i, RX_LEN] += 1
    F[i, HEARD] = _max(F[i, HEARD], t)


@numba.njit(inline="always")
def _f5_act(F, I, i, x, v, slew):
    """An F5 acting (Drive.f5's run)."""
    if I[i, ENABLED]:
        I[i, STOPPED] = 0
        I[i, BRAKING] = 0
        F[i, S_PT], F[i, S_PV], F[i, S_PS] = x + F[i, ZERO_AT] + F[i, DELTA], v, slew
        I[i, PENDING] = 1


@numba.njit
def drive(F, I, rxf, rxi, qf, qi, P, i, t, alpha, out):
    """Drive.step of drive i at t on its shaft (F[i, THETA], F[i, OMEGA]):
    alpha[i]; False if a callback is due first (out: drive, id)."""
    theta, omega = F[i, THETA], F[i, OMEGA]
    if I[i, CLOCKED]:
        while F[i, NEXT_TICK] <= t:  # one frame per tick (C1)
            if I[i, RX_LEN] and rxi[i, I[i, RX_HEAD], 1] == READ and I[i, Q_LEN] == qf.shape[1]:
                out[0], out[1] = i, ROOM  # (bank.py grows it, as its push would: then on from here)
                return False
            tk = F[i, NEXT_TICK]
            F[i, NEXT_TICK] += F[i, PERIOD]
            h = I[i, RX_HEAD]
            if I[i, RX_LEN] and rxf[i, h, 0] <= tk and tk >= F[i, BUSY] and not F[i, DEAF0] <= tk < F[i, DEAF1]:
                I[i, RX_HEAD] = (h + 1) % RX_DEPTH
                I[i, RX_LEN] -= 1
                if rxi[i, h, 1] == F5:
                    qpush(I, qf, qi, i, tk + F[i, DEAD], rxi[i, h, 0], F5, 0, rxf[i, h, 1], rxf[i, h, 2], rxf[i, h, 3])
                elif rxi[i, h, 1] == READ:  # DriveView.request's run: served now, its reply REPLY_PROC on
                    F[i, SERVED] = tk
                    I[i, N] += 1
                    qpush(I, qf, qi, i, tk + REPLY_PROC, I[i, N], READY, rxi[i, h, 2], rxf[i, h, 1], rxf[i, h, 2], 0.0)
                else:
                    F[i, SERVED] = tk
                    out[0], out[1] = i, rxi[i, h, 2]
                    return False
    while I[i, Q_LEN] and qf[i, 0, 0] <= t:
        due = qf[i, 0, 0]
        if F[i, DEAF0] <= due < F[i, DEAF1] and t < F[i, DEAF1]:
            break  # deaf: served once it hears again, in order
        kind, cb, x, v, s = qi[i, 0, 1], qi[i, 0, 2], qf[i, 0, 1], qf[i, 0, 2], qf[i, 0, 3]
        if kind == READY:  # its reply goes on the bus: the caller's (fwread.ready pops it)
            out[0], out[1] = i, REPLY_DUE
            return False
        _qpop(I, qf, qi, i)
        if kind == F5:
            _f5_act(F, I, i, x, v, s)
        else:
            out[0], out[1] = i, cb
            return False
    if not math.isnan(F[i, REENABLE_AT]) and t >= F[i, REENABLE_AT]:  # 1.32 s after 0x3D
        F[i, REENABLE_AT] = np.nan
        F[i, DELTA] += F[i, FROZEN]
        _hold_here(F, I, i, theta)
        I[i, ENABLED], I[i, STOPPED] = 1, 0
    alpha[i] = 0.0
    if not I[i, ENABLED]:
        return True
    if F[i, SILENCE] and not I[i, STOPPED] and t - F[i, HEARD] > F[i, SILENCE]:
        _hold_here(F, I, i, theta)  # 0x98: hard stop, still enabled, the target dropped
        I[i, STOPPED] = 1
    a = _servo(F, I, i, P, theta, omega)
    if I[i, BRAKING] and _at_rest(F, i):
        _hold_here(F, I, i, F[i, S_TARGET])
    if F[i, STALL_ERR] and abs(theta - F[i, S_R]) > F[i, STALL_ERR]:
        if math.isnan(F[i, OVER_SINCE]):
            F[i, OVER_SINCE] = t
        if t - F[i, OVER_SINCE] >= F[i, STALL_TIME] + F[i, STALL_LAG]:
            F[i, FROZEN] = theta - F[i, S_R]
            I[i, ENABLED], I[i, TRIPPED] = 0, 1  # latched until 0x3D
            return True
    else:
        F[i, OVER_SINCE] = np.nan
    alpha[i] = a
    return True


@numba.njit(nogil=True, cache=True)
def drives(F, I, rxf, rxi, qf, qi, P, t, start, alpha, out):
    """Drives start.. at t: the index of the first with a callback due (out), or len (all stepped)."""
    for i in range(start, F.shape[0]):
        if not drive(F, I, rxf, rxi, qf, qi, P, i, t, alpha, out):
            return i
    return F.shape[0]
