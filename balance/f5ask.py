"""A gap's read in the plant kernel (balance/f5slots.py _bus): host/fwslots.py _slot's gap, host/fwreads.py
_read and _kask (the request as data, balance/fwread.py serves and answers it), _expect_reply; the same
operations in the same order. The Python's still where its reads are closures (DI KASK 0: a test's seam)."""

from __future__ import annotations

import math

import numba
import numpy as np

from .canbank import ASK, BITS, FREE, HEAD, LEN, NEXT
from .f5cols import (ASK_TX, ASKED, ASKS, BANK, EPOCH, F5_TX, G, GAPS, KASK, NLOG, QUIET, READ_AT, READ_SLOT, REPLY_C,
                     ROT, ROT_REGS, RW0, RW1, W_HEAD, W_LEN, WANT)


@numba.njit(inline="always")
def _wire_span(BI, WR, bb, a, e):
    """Send._span: bus bb's last frames (start, end), the oldest dropped."""
    w = WR.shape[1]
    if BI[bb, W_LEN] == w:
        BI[bb, W_HEAD] = (BI[bb, W_HEAD] + 1) % w
        BI[bb, W_LEN] -= 1
    k = (BI[bb, W_HEAD] + BI[bb, W_LEN]) % w
    WR[bb, k, 0], WR[bb, k, 1] = a, e
    BI[bb, W_LEN] += 1


@numba.njit(inline="always")
def _ask(t, DF, DI, BI, KF, WR, LG, bf, bk, bi, bs, bb, i, tau, dry):
    """_slot's gap read of drive i at tau (its test passed), as _read, _kask and _expect_reply do it: False
    (the Python's) if its reads are closures. No read while one is out (C2) or in its quiet."""
    if not DI[i, KASK]:
        return False
    DI[i, GAPS], DF[i, READ_AT], DF[i, READ_SLOT] = 0, tau, np.inf
    if t < DF[i, QUIET] or not math.isnan(DF[i, ASKED]):
        return True
    w = DI[i, WANT]
    reg = w if w >= 0 else ROT_REGS[DI[i, ROT] % len(ROT_REGS)]
    DI[i, ASKS] += 1
    DF[i, ASKED] = t
    if w < 0:
        DI[i, ROT] += 1
    b = BI[bb, BANK]
    free = max(t, bs[b, FREE]) + KF[ASK_TX]
    bs[b, FREE] = free
    bs[b, BITS] += KF[ASK_TX]
    if not dry:  # BusView.send_kind, Send._span, _logs
        h, m = bi[b, HEAD], bi[b, LEN]
        if m == bf.shape[1]:
            raise RuntimeError("a CAN bus's frames in flight overflow CAP")
        j = (h + m) % bf.shape[1]
        bf[b, j, 0], bf[b, j, 1], bf[b, j, 2], bf[b, j, 3] = free, float(DI[i, EPOCH]), float(reg), 0.0
        bk[b, j, 0], bk[b, j, 1], bk[b, j, 2] = ASK, i, DI[i, ASKS]
        bi[b, LEN] += 1
        bs[b, NEXT] = min(bs[b, NEXT], free)
        _wire_span(BI, WR, bb, free - KF[ASK_TX], free)
        if LG.shape[0]:  # (_kask logs only a kept log's frames)
            n = int(KF[NLOG])
            if n < LG.shape[0]:
                LG[n, 0], LG[n, 1], LG[n, 2] = i, t, 2.0
            KF[NLOG] = n + 1
    DF[i, READ_SLOT] = tau
    r0 = (tau + KF[REPLY_C]) / KF[G]
    DF[i, RW0], DF[i, RW1] = r0, r0 + KF[F5_TX]
    return True
