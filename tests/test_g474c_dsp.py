"""The G474 firmware core's arithmetic (firmware/g474/core): the F5 target's whole counts (the nearest, halves up), the playout
(fw_play.c: pinned per platform, recorded 12-01 while it matched the retired Python one bit for bit) and the
SERVO42D frames (the MKS spec: payload + (id + Σpayload) & 0xFF, pinned by a frame captured on the real drive). Each drive's tick
fit: tests/test_tickfit.py."""

from __future__ import annotations

import hashlib
import math
import struct

import numpy as np

from hwc.motor.emu.drive import ABS_AXIS
from host.emu.corebuild import BUILD
from hwc.motor.emu import lib as c
from hwc.motor.fwcfg import const

N = 6

L = c.load(BUILD)


def bits(x: float) -> bytes:
    return struct.pack("<d", x)


# ---- frames ----


def i24(v: int) -> bytes:
    return (v & 0xFFFFFF).to_bytes(3, "big")


def frame(i: int, *payload: int) -> bytes:  # SERVO42D frame body + checksum (the captured frame below pins it)
    body = bytes(payload)
    return body + bytes([(i + sum(body)) & 0xFF])


def test_f5_frame_is_the_bench_frame_and_the_captured_one():
    assert c.f5(L, 3, 300, 240, 5 * 16384) == bytes.fromhex("f5012cf001400056")  # a frame captured on the real drive
    rng = np.random.default_rng(1)
    for _ in range(500):
        i, rpm, acc = int(rng.integers(1, 7)), int(rng.integers(0, 3001)), int(rng.integers(0, 256))
        n = int(rng.integers(-8388607, 8388608))
        assert c.f5(L, i, rpm, acc, n) == frame(i, 0xF5, rpm >> 8, rpm & 0xFF, acc, *i24(n))
    assert c.f5(L, 1, 3000, 0, 9_000_000) == frame(
        1, 0xF5, 3000 >> 8, 3000 & 0xFF, 0, *i24(8388607)
    )  # saturates, never wraps


def test_one_byte_and_config_frames_are_the_bench_frames():
    for i in range(1, 7):
        for code in (0x31, 0x35, 0x3A, 0x3E, 0x40, 0x92, 0xF7, 0x3D):
            assert c.make(L, i, bytes([code])) == frame(i, code)
        for on in (0, 1):
            assert c.make(L, i, bytes([0xF3, on])) == frame(i, 0xF3, on)
        assert c.cfg_read(L, i, 0x9D) == frame(i, 0x00, 0x9D)
        assert c.cfg_read(L, i, 0x96, 1) == frame(i, 0x00, 0x96, 1)
        for time_units, err in ((10, 12900), (0, 0), (65535, 65535)):  # 9D: on, time, errors
            assert c.stall(L, i, True, time_units, err) == frame(
                i, 0x9D, 1, time_units >> 8, time_units & 0xFF, err >> 8, err & 0xFF
            )
        for ms in (300, 0, 0xFFFFFFFF):
            assert c.silence(L, i, ms) == frame(i, 0x98, *ms.to_bytes(4, "big"))


# ---- F5 target counts ----


def test_quant_is_the_nearest_whole_count_halves_up():
    q = ABS_AXIS / (2 * math.pi)
    rng = np.random.default_rng(2)
    xs = list(rng.uniform(-4, 4, 4000)) + [(k + 0.5) / q for k in range(-50, 50)] + [0.0, -0.0, 1e-9, -1e-9]
    for x in xs:
        assert c.quant(L, x) == math.floor(x * q + 0.5), x


# ---- playout ----


def test_playout_under_jitter_reorder_and_silence(golden):
    QUAD = const("QUAD")
    rng = np.random.default_rng(3)
    cc, h = c.Play(L), hashlib.sha256()
    local, tag, q = 5.0, 5.0 - 0.001, rng.normal(0, 0.1, N)
    for k in range(3000):
        local += 1.25e-3 + rng.normal(0, 40e-6)
        tag += 1.25e-3
        tag_k = (
            tag - 1.25e-3 * int(rng.integers(0, 3)) if rng.random() < 0.02 else tag
        )  # a repeated or older tag: dropped
        q = q + rng.normal(0, 1e-3, N)
        shift = float(rng.uniform(0.2e-3, 1.2e-3)) if k % 7 == 0 else 0.0
        cc.put(local - shift, tag_k, q)
        if k % 300 == 299:  # a hold or enable: the frames forgotten
            cc.reset()
        h.update(bits(cc.off) + bits(cc.seen) + cc.count.to_bytes(4, "little"))
        if not cc.count:
            continue
        for ahead in (-0.002, 0.0, 0.5 * QUAD, QUAD - 1e-9, QUAD, 2 * QUAD, 0.02, 0.1):  # inside, past, held
            t = local + ahead
            qa = [cc.at(i, t) for i in range(N)]
            assert all(math.isfinite(v) for v in qa), (k, ahead)
            h.update(b"".join(bits(v) for v in qa))
    golden("playout", h.hexdigest())
