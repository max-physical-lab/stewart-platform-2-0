"""The firmware's reads of its clocked drives as data (host/fwreads.py `_ask`; its closures, the
reference, in `_request`): a request goes out as an ASK frame (canbank.py), arrives as a READ in the
drive's RX FIFO (kernel.py `request`), is served on a tick and leaves REPLY_PROC later as a READY
(kernel.py `drive`), whose reply this module puts on the bus (`ready`: BusView.send's wire) as a
REPLY, answered on arrival (`reply`: the closure's `answered`, host/fwsend.py `_reply` and
host/fwreads.py `_got_pos`). Every step is the closures' operations in their order, so the plant's
kernel (balance/stepper.py) runs them where Python did, and Python (canbank.py BusView.step,
host/fwreads.py `_replied`) calls these same functions when it delivers them itself.

A frame's data: ASK (arrival, epoch, register | ASK, leg, request k); READ in the RX FIFO (arrival,
epoch, register | n, READ, k); READY in the in-flight list (due, epoch, register | n, READY, k);
REPLY (arrival, value, epoch, register | REPLY, leg, k). The reads' firmware state: DF/DI columns
(f5slots.py), the drive's tick: tickfit.py arrays.
"""

from __future__ import annotations

import math

import numba
import numpy as np

from source.jitcache import fresh

from . import tickfit as T
from .can import frame_time
from .canbank import ASK, BITS, F5, FREE, HEAD, LEN, NEXT, REPLY
from .drive import REPLY_PROC, RX_DEPTH
from .f5slots import (ASKED, ASKS, BANK, C, ELIG, EPOCH, FITV, G, LAST, LEG0, NLEG, MISSES, ON, PERIOD, PHASE, Q, QD,
                      RATIO, READ_SLOT, RW0, RW1, SLIPS, T_READ, W_HEAD, W_LEN)
from .f5cols import F_EN, F_SUSPECT, F_TRIP, K_EN, WANT
from .kernel import DROPPED, ENABLED, HEARD, N, RX_HEAD, RX_LEN, THETA, TRIPPED, ZERO_AT, _max, _min, _qpop, request

fresh(__file__)

POS, EN, TRIP = 0, 1, 2  # registers: 0x31, 0x3A, 0x3E (host/fwreads.py ROTATION)
REGS = ("pos", "en", "trip")
ANSWER = (8, 3, 3)  # bytes of each register's answer (host/fwreads.py REPLY)
WIRE = (frame_time(8), frame_time(3), frame_time(3))  # their wire times
WIRE_POS, WIRE_FLAG = WIRE[0], WIRE[1]
REPLY_C = REPLY_PROC  # host/fwplay.py's (its tick less this)


@numba.njit(inline="always")
def bus_of(BI, i):
    """Drive i's row of BI (the firmware's buses), -1: none."""
    for k in range(BI.shape[0]):
        for q in range(BI[k, NLEG]):
            if BI[k, LEG0 + q] == i:
                return k
    return -1


@numba.njit(cache=True)
def ready(F, I, qf, qi, i, b, bf, bk, bi, bs):
    """Drive i's READY due (first in its in-flight list): its register read now and its reply on bus b
    (the bank's index) — `served`'s read(dv) and wire.send(ts, answer, …)."""
    due, ep, reg, k = qf[i, 0, 0], qf[i, 0, 1], int(qf[i, 0, 2]), qi[i, 0, 2]
    _qpop(I, qf, qi, i)
    if reg == POS:
        v = F[i, THETA] - F[i, ZERO_AT]
    else:
        v = float(I[i, ENABLED] if reg == EN else I[i, TRIPPED])
    dt = WIRE_POS if reg == POS else WIRE_FLAG
    start = bs[b, FREE] if bs[b, FREE] > due else due  # Python's max(ts, free)
    free = start + dt
    bs[b, FREE] = free
    bs[b, BITS] += dt
    h, m = bi[b, HEAD], bi[b, LEN]
    if m == bf.shape[1]:
        raise RuntimeError("a CAN bus's frames in flight overflow CAP")
    j = (h + m) % bf.shape[1]
    bf[b, j, 0], bf[b, j, 1], bf[b, j, 2], bf[b, j, 3] = free, v, ep, reg
    bk[b, j, 0], bk[b, j, 1], bk[b, j, 2] = REPLY, i, k
    bi[b, LEN] += 1
    bs[b, NEXT] = free if free < bs[b, NEXT] else bs[b, NEXT]  # Python's min(next, free)


@numba.njit(cache=True)
def tick_reply(i, tr, wire, current, DF, DI, BI, KF, WR, TF, TI, TN, TX, buf):
    """host/fwsend.py _reply: a read's reply from drive i in at tr (plant s), `wire` s on it: its first
    bit gives the drive's tick, unless it waited for the bus (an interval). Not `current`: the tick
    only, not that request's slot."""
    kb = bus_of(BI, i)
    w, h, m = WR.shape[1], BI[kb, W_HEAD], BI[kb, W_LEN]
    start = lo = tr - wire
    found = True
    while found:  # the bus busy back to there without a break (the spans as they were)
        found = False
        for j in range(m):
            e = (h + j) % w
            if abs(WR[kb, e, 1] - lo) < 1e-9:
                lo, found = WR[kb, e, 0], True
                break
    if m == w:  # _span: the oldest dropped
        BI[kb, W_HEAD] = (h + 1) % w
        BI[kb, W_LEN] = m - 1
    e = (BI[kb, W_HEAD] + BI[kb, W_LEN]) % w
    WR[kb, e, 0], WR[kb, e, 1] = start, tr
    BI[kb, W_LEN] += 1
    gap = DF[i, READ_SLOT] if current else math.inf
    if current:
        DF[i, READ_SLOT], DF[i, RW0], DF[i, RW1] = math.inf, math.inf, math.inf
    tick = start * KF[G] - REPLY_C
    if lo < start:  # it waited for the bus: its tick where that busy run began, or later
        T.confirm(TF, TI, i, lo * KF[G] - REPLY_C, tick)
        return
    if tick - gap > 0.5 * TF[i, T.PERIOD]:  # asked for a gap, served a tick or more after it
        DI[i, SLIPS] += 1
    T.sample(TF, TI, TN, TX, i, tick, buf)


@numba.njit(cache=True)
def reply(i, tr, v, k, ep, DF, DI, BI, KF, WR, TF, TI, TN, TX, buf):
    """A position read's reply in (the closure's `answered` with done = _got_pos)."""
    tick_reply(i, tr, WIRE_POS, k == DI[i, ASKS], DF, DI, BI, KF, WR, TF, TI, TN, TX, buf)
    if k != DI[i, ASKS]:  # given up on: a newer request is out (or none)
        return
    DF[i, ASKED], DI[i, MISSES] = np.nan, 0
    if ep == DI[i, EPOCH]:
        q = v / KF[RATIO] + DF[i, C]
        if tr > DF[i, T_READ]:
            DF[i, QD] = (q - DF[i, Q]) / (tr - DF[i, T_READ])
        DF[i, T_READ], DF[i, Q] = tr, q


@numba.njit(inline="always")
def flag_mine(i, v, k, ep, reg, DI, FB):
    """A flag's reply (0x3A, 0x3E) the kernel may take: one Python's _got_en or _got_trip would only
    record (enabled, not tripped; no check waiting for that register; not a 0x3A = 0 being told apart)."""
    if k != DI[i, ASKS] or ep != DI[i, EPOCH]:  # given up on, or asked before a 0x92 or 0x3D: its tick, nothing
        return True  # read, whatever its value (host/fwreads.py _replied looks at v only past both: tests/test_kflag.py)
    if reg == EN:
        return v != 0.0 and DI[i, WANT] != EN
    return v == 0.0 and DI[i, WANT] != TRIP and not FB[i, F_SUSPECT]


@numba.njit(inline="always")
def flag(i, tr, v, k, ep, reg, DF, DI, BI, KF, WR, TF, TI, TN, TX, buf, FB):
    """`flag_mine`'s reply in: host/fwreads.py _replied for a flag (its tick, C2 cleared, the flag read)."""
    tick_reply(i, tr, WIRE_FLAG, k == DI[i, ASKS], DF, DI, BI, KF, WR, TF, TI, TN, TX, buf)
    if k != DI[i, ASKS]:
        return
    DF[i, ASKED], DI[i, MISSES] = np.nan, 0
    if ep == DI[i, EPOCH]:
        if reg == EN:
            FB[i, F_EN], DI[i, K_EN] = True, DI[i, ASKS]
        else:
            FB[i, F_TRIP] = False


@numba.njit(inline="always")
def amin(DF):
    """The oldest request still unanswered (host/firmware.py _amin; nan: none)."""
    a = np.nan
    for i in range(DF.shape[0]):
        x = DF[i, ASKED]
        if x == x and (a != a or x < a):
            a = x
    return a


@numba.njit(inline="always")
def bank_index(BI, i):
    k = bus_of(BI, i)
    if k < 0:
        raise RuntimeError("a drive on no bus of the firmware's")
    return BI[k, BANK]


# ---- the firmware's bus deliveries in the plant's kernel (balance/stepper.py) ----
WAKE, W_EXACT, AMIN, NO_REPLY, USB_T, USB_FAULT, REWOKE, REST0, BOOTW = range(4, 13)  # stepper.py L


@numba.njit(inline="always")
def _rx(F, I, rxf, rxi, i, t, x, v, slew):
    """An F5 arriving at clocked drive i at t (DriveBank.send)."""
    if I[i, RX_LEN] >= RX_DEPTH:  # full: the newest is lost, unseen
        I[i, DROPPED] += 1
        return
    I[i, N] += 1
    k = (I[i, RX_HEAD] + I[i, RX_LEN]) % RX_DEPTH
    rxf[i, k, 0], rxf[i, k, 1], rxf[i, k, 2], rxf[i, k, 3] = t, x, v, slew
    rxi[i, k, 0], rxi[i, k, 1], rxi[i, k, 2] = I[i, N], F5, 0
    I[i, RX_LEN] += 1
    F[i, HEARD] = _max(F[i, HEARD], t)


@numba.njit(inline="always")
def _answer(i, tr, v, k, ep, L, DF, DI, BI, KF, WR, TF, TI, TN, TX, buf):
    """A position read's reply, as the firmware's _events would take it, then its rewake: the drive's
    fit copied for the kernel's slots (host/fwkernel.py _elig) and the oldest request again."""
    reply(i, tr, v, k, ep, DF, DI, BI, KF, WR, TF, TI, TN, TX, buf)
    fit(i, DF, DI, TF, TI)
    oldest(L, DF)


@numba.njit(inline="always")
def fit(i, DF, DI, TF, TI):
    """Drive i's tick fit copied for the kernel's slots if a reply moved it (host/fwkernel.py _elig)."""
    if TI[i, T.V] != DI[i, FITV]:
        DI[i, FITV] = TI[i, T.V]
        DF[i, PHASE], DF[i, PERIOD] = TF[i, T.PHASE] + TF[i, T.LOW], TF[i, T.PERIOD]  # (the tick: the line's lower envelope)
        DF[i, LAST] = TF[i, T.LAST] if TI[i, T.LOCKED] else -np.inf


@numba.njit(inline="always")
def oldest(L, DF):
    """The oldest request out (a reply took one, a gap's read asked one: balance/f5ask.py) and _next_wake's
    term for it in the wake its _rewake gives (a booting firmware's wake is now anyway)."""
    a = amin(DF)
    L[AMIN] = a
    if not L[BOOTW]:
        L[W_EXACT] = L[REST0] if a != a else _min(L[REST0], a + L[NO_REPLY])


@numba.njit(inline="always")
def deliver(bf, bk, bi, bs, F, I, rxf, rxi, L, t, DF, DI, BI, KF, WR, TF, TI, TN, TX, buf, FB):
    """The frames due off the buses at t, bus by bus (G474 _events' Bus.step): F5s and read requests into
    their drives, a position read's reply answered if its bus is the kernel's (its drives locked and on:
    the firmware's Python has nothing more to do for it); False (the firmware's to run) if anything
    else of its is due first."""
    due = False
    for b in range(bf.shape[0]):
        due = due or (bi[b, LEN] > 0 and bf[b, bi[b, HEAD], 0] <= t)
    if not due:
        return True
    if (not math.isnan(L[AMIN]) and t - L[AMIN] > L[NO_REPLY]) or (not math.isnan(L[USB_T]) and t - L[USB_T] > L[USB_FAULT]):
        return False
    for b in range(bf.shape[0]):
        while bi[b, LEN] and bf[b, bi[b, HEAD], 0] <= t:
            h = bi[b, HEAD]
            kind, leg = bk[b, h, 0], bk[b, h, 1]
            if kind == REPLY:
                kb = bus_of(BI, leg)
                reg = int(bf[b, h, 3])
                if not (KF[ON] and kb >= 0 and BI[kb, ELIG] and (reg == POS or flag_mine(
                        leg, bf[b, h, 1], bk[b, h, 2], bf[b, h, 2], reg, DI, FB))):
                    bs[b, NEXT] = bf[b, h, 0]  # (the frames before it delivered: the Python's from this one)
                    return False
            elif kind != F5 and kind != ASK:
                bs[b, NEXT] = bf[b, h, 0]
                return False
            bi[b, HEAD], bi[b, LEN] = (h + 1) % bf.shape[1], bi[b, LEN] - 1
            if kind == F5:
                _rx(F, I, rxf, rxi, leg, bf[b, h, 0], bf[b, h, 1], bf[b, h, 2], bf[b, h, 3])
            elif kind == ASK:
                request(F, I, rxf, rxi, leg, bf[b, h, 0], bk[b, h, 2], bf[b, h, 1], bf[b, h, 2])
            elif bf[b, h, 3] == POS:
                _answer(leg, bf[b, h, 0], bf[b, h, 1], bk[b, h, 2], bf[b, h, 2], L, DF, DI, BI, KF, WR, TF, TI, TN,
                        TX, buf)
            else:
                flag(leg, bf[b, h, 0], bf[b, h, 1], bk[b, h, 2], bf[b, h, 2], int(bf[b, h, 3]), DF, DI, BI, KF, WR, TF,
                     TI, TN, TX, buf, FB)
                fit(leg, DF, DI, TF, TI)
                oldest(L, DF)
        bs[b, NEXT] = bf[b, bi[b, HEAD], 0] if bi[b, LEN] else np.inf
    L[WAKE], L[REWOKE] = L[W_EXACT], 1.0  # its _events ran (the buses only): rewoken
    return True
