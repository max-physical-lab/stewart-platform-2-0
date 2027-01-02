"""hwc/motor/emu/can.py frame_bits (the numba kernel) against the bit-serial reference it replaced, kept here verbatim: the same integer on
random and structured frames of every length, every standard id's edge ids, and the frames the drives exchange. The kernel is
pure performance (17.6 µs -> ~1 µs a frame); the reference is the model."""

from __future__ import annotations

import random

import numpy as np

from hwc.motor.emu.can import TAIL_BITS, frame_bits


def _crc15(bits: list[int]) -> int:
    crc = 0
    for b in bits:
        top = ((crc >> 14) & 1) ^ b
        crc = (crc << 1) & 0x7FFF
        if top:
            crc ^= 0x4599
    return crc


def _stuffed_length(bits: list[int]) -> int:
    n, last, run = 0, -1, 0
    for b in bits:
        n += 1
        if b == last:
            run += 1
        else:
            last, run = b, 1
        if run == 5:
            n += 1
            last, run = 1 - b, 1
    return n


def reference(ident: int, data: bytes) -> int:
    bits = [0]
    bits += [(ident >> i) & 1 for i in range(10, -1, -1)]
    bits += [0, 0, 0]
    bits += [(len(data) >> i) & 1 for i in range(3, -1, -1)]
    bits += [(byte >> i) & 1 for byte in data for i in range(7, -1, -1)]
    crc = _crc15(bits)
    bits += [(crc >> i) & 1 for i in range(14, -1, -1)]
    return _stuffed_length(bits) + TAIL_BITS


def test_the_kernel_is_the_reference_on_random_frames():
    rng = random.Random(7)
    for _ in range(20000):
        n = rng.randrange(9)
        data = bytes(rng.randrange(256) for _ in range(n))
        ident = rng.randrange(0x800)
        assert frame_bits(ident, data) == reference(ident, data), (ident, data.hex())


def test_the_kernel_is_the_reference_on_awkward_frames():
    rng = random.Random(8)
    for n in range(9):
        for ident in (0, 1, 2, 0x555, 0x2AA, 0x7FE, 0x7FF):
            for fill in (0x00, 0xFF, 0x55, 0xAA, 0x0F, 0xF0, 0x01, 0x80):
                data = bytes([fill] * n)
                assert frame_bits(ident, data) == reference(ident, data), (ident, n, fill)
            for _ in range(50):
                data = bytes(rng.choice([0, 0xFF, 0x55, rng.randrange(256)]) for _ in range(n))
                assert frame_bits(ident, data) == reference(ident, data), (ident, data.hex())


def test_the_kernel_takes_empty_data_and_refuses_what_the_frame_cannot_carry():
    assert frame_bits(0x123, b"") == reference(0x123, b"")
    assert frame_bits(0x123, bytes([1, 2, 3])) == reference(0x123, bytes([1, 2, 3]))
    assert isinstance(frame_bits(1, b"\x01"), int)
    for ident, data in ((0x800, b""), (-1, b""), (1, bytes(9))):
        try:
            frame_bits(ident, data)
        except ValueError:
            continue
        raise AssertionError(f"frame_bits({ident!r}, {len(data)} bytes) did not refuse")


def test_stuffing_is_the_reference_on_the_drives_frames():
    # F5 (8 bytes), a 1-byte command, the 8-byte replies: the lengths the bus model sees most
    rng = np.random.default_rng(9)
    for n in (1, 2, 6, 8):
        for _ in range(500):
            data = bytes(rng.integers(0, 256, size=n, dtype=np.uint8).tolist())
            ident = int(rng.integers(1, 7))
            assert frame_bits(ident, data) == reference(ident, data)
