"""C-vs-Python parity of the G474 firmware core's arithmetic (firmware/g474/core): the playout
(host/fwplay.py Playout), each drive's tick fit (balance/tickfit.py), the F5 target's whole counts
(balance/f5slots.py quant) and the SERVO42D frames (bench/servo.py Servo.frame, the encoder the bench
used on the real drives). Same inputs to both, every output compared to the last bit."""

from __future__ import annotations

import math
import struct

import numpy as np
import pytest

from balance import f5slots as S
from balance.tickfit import Tick
from bench.bridge import Bridge
from bench.servo import Servo, i24
from host.fwplay import QUAD, Playout
from tests.g474c import lib as c

N = 6


def bits(x: float) -> bytes:
    return struct.pack("<d", x)


class NullBridge(Bridge):
    def __init__(self):  # no serial port: frames only
        pass


# ---- frames ----

def frame(i: int, *payload: int) -> bytes:
    return Servo(NullBridge(), i).frame(*payload)


def test_f5_frame_is_the_bench_frame_and_the_captured_one():
    assert c.f5(3, 300, 240, 5 * 16384) == bytes.fromhex("f5012cf001400056")  # a frame captured on the real drive
    rng = np.random.default_rng(1)
    for _ in range(500):
        i, rpm, acc = int(rng.integers(1, 7)), int(rng.integers(0, 3001)), int(rng.integers(0, 256))
        n = int(rng.integers(-8388607, 8388608))
        assert c.f5(i, rpm, acc, n) == frame(i, 0xF5, rpm >> 8, rpm & 0xFF, acc, *i24(n))
    assert c.f5(1, 3000, 0, 9_000_000) == frame(1, 0xF5, 3000 >> 8, 3000 & 0xFF, 0, *i24(8388607))  # saturates, never wraps


def test_one_byte_and_config_frames_are_the_bench_frames():
    for i in range(1, 7):
        for code in (0x31, 0x35, 0x3A, 0x3E, 0x40, 0x92, 0xF7, 0x3D):
            assert c.make(i, bytes([code])) == frame(i, code)
        for on in (0, 1):
            assert c.make(i, bytes([0xF3, on])) == frame(i, 0xF3, on)
        assert c.cfg_read(i, 0x9D) == frame(i, 0x00, 0x9D)  # bench/servo.py Servo.cfg
        assert c.cfg_read(i, 0x96, 1) == frame(i, 0x00, 0x96, 1)
        for time_units, err in ((10, 12900), (0, 0), (65535, 65535)):  # bench/tests3.py: 9D, on, time, errors
            assert c.stall(i, True, time_units, err) == frame(i, 0x9D, 1, time_units >> 8, time_units & 0xFF, err >> 8, err & 0xFF)
        for ms in (300, 0, 0xFFFFFFFF):
            assert c.silence(i, ms) == frame(i, 0x98, *ms.to_bytes(4, "big"))


# ---- F5 target counts ----

def py_quant(x: float) -> float:
    DF, KF = np.zeros((1, S.NDF)), np.zeros(S.NKF)
    KF[S.F5Q], KF[S.F5SHAPE] = S.ABS_AXIS / (2 * math.pi), 0.0
    return float(S.quant(DF, KF, 0, x))


def test_quant_is_the_models_whole_counts():
    q = S.ABS_AXIS / (2 * math.pi)
    rng = np.random.default_rng(2)
    xs = list(rng.uniform(-4, 4, 4000)) + [(k + 0.5) / q for k in range(-50, 50)] + [0.0, -0.0, 1e-9, -1e-9]
    for x in xs:
        assert c.quant(x) / q == py_quant(x), x


# ---- playout ----

def test_playout_matches_bit_for_bit_under_jitter_reorder_and_silence():
    rng = np.random.default_rng(3)
    py, cc = Playout(), c.Play()
    local, tag, q = 5.0, 5.0 - 0.001, rng.normal(0, 0.1, N)
    for k in range(3000):
        local += 1.25e-3 + rng.normal(0, 40e-6)
        tag += 1.25e-3
        tag_k = tag - 1.25e-3 * int(rng.integers(0, 3)) if rng.random() < 0.02 else tag  # a repeated or older tag: dropped
        q = q + rng.normal(0, 1e-3, N)
        shift = float(rng.uniform(0.2e-3, 1.2e-3)) if k % 7 == 0 else 0.0
        py.put(local - shift, tag_k, q)
        cc.put(local - shift, tag_k, q)
        if k % 300 == 299:  # a hold or enable: the frames forgotten
            py.reset()
            cc.reset()
        assert bits(py.off) == bits(cc.off) and py.seen == cc.seen and len(py.f) == cc.count
        if not py:
            continue
        for ahead in (-0.002, 0.0, 0.5 * QUAD, QUAD - 1e-9, QUAD, 2 * QUAD, 0.02, 0.1):  # inside, past, held
            t = local + ahead
            qa, _ = py.at(t)
            for i in range(N):
                assert bits(float(qa[i])) == bits(cc.at(i, t)), (k, ahead, i)


# ---- tick fit ----

def same_fit(py: Tick, cc: c.TickC) -> None:
    for a, b in ((py.phase, cc.phase), (py.period, cc.period), (py.last, cc.last)):
        assert bits(a) == bits(b) or (math.isnan(a) and math.isnan(b)), (a, b)
    assert py.good == cc.good and py.locked == cc.locked
    n, x = cc.samples()
    assert [bits(v) for v in py.n] == [bits(v) for v in n] and [bits(v) for v in py.x] == [bits(v) for v in x]


@pytest.mark.parametrize("seed", range(4))
def test_tick_fit_matches_bit_for_bit_through_lock_slip_and_confirm(seed):
    rng = np.random.default_rng(10 + seed)
    nominal = 0.995e-3
    py, cc = Tick(nominal), c.TickC(nominal)
    P, t0 = nominal * (1 + rng.uniform(-0.005, 0.005)), rng.uniform(0, 1)
    k = 0
    for step in range(1500):
        k += int(rng.choice([8, 8, 8, 16, 2, 40]))  # reads every few ticks; a few missed
        tick = t0 + k * P + rng.normal(0, 3e-6) + (3e-4 if rng.random() < 0.01 else 0.0)  # a rare off-tick sample
        py.sample(tick)
        cc.sample(tick)
        same_fit(py, cc)
        if rng.random() < 0.1:  # a reply that waited for the bus
            lo = tick - rng.uniform(0, 4e-4)
            py.confirm(lo, tick)
            cc.confirm(lo, tick)
            same_fit(py, cc)
        if step == 700:  # a machine booted before: locked on a tick known otherwise
            py.known(tick, nominal, tick)
            cc.known(tick, nominal, tick)
            same_fit(py, cc)
        if py.locked:
            for local in (tick, tick + 0.3, tick + 0.6):
                assert py.fresh(local) == cc.fresh(local)
                kk = py.index(local)
                assert kk == cc.index(local) and bits(py.time(kk)) == bits(cc.time(kk))
