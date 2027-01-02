"""firmware/g474/core/fw_canbits.c (a classic CAN frame's exact length on the wire, stuff bits included) against hwc/motor/emu/can.py's frame_bits,
the simulator's own count of the same frame, and against the bounds the stuffing rule allows."""

from __future__ import annotations

import ctypes as C
import random

from host.emu.corebuild import BUILD
from hwc.motor.emu import lib
from hwc.motor.emu.can import frame_bits

L = lib.load(BUILD)
L.fw_can_bits.restype, L.fw_can_bits.argtypes = C.c_uint, [C.c_uint16, C.c_uint8, C.c_char_p]


def c_bits(ident: int, data: bytes) -> int:
    return L.fw_can_bits(ident, len(data), data)


def test_the_length_is_the_simulators_for_every_length_and_awkward_data():
    rng = random.Random(1)
    for n in range(9):
        for _ in range(200):
            data = bytes(rng.choice([0, 0xFF, 0x55, rng.randrange(256)]) for _ in range(n))
            ident = rng.choice([0, 1, 6, 0x7FF, rng.randrange(0x800)])
            assert c_bits(ident, data) == frame_bits(ident, data), (ident, data.hex())


def test_the_frames_the_machine_sends_are_within_the_stuffing_bounds():
    # the drives' frames: F5 (8 bytes), a 1-byte command, the reads' 8-byte replies. CAN stuffs at most one bit per four
    # after the first five alike, so the exact length lies between the unstuffed 47 + 8n and that worst case
    rng = random.Random(2)
    for n in (1, 2, 6, 8):
        worst = (47 + 8 * n) * 1.25
        for _ in range(500):
            data = bytes(rng.randrange(256) for _ in range(n))
            assert 47 + 8 * n <= c_bits(rng.randrange(1, 7), data) <= worst


def test_a_run_of_zeros_stuffs_every_fifth_bit():
    # id 0, all-zero data: SOF + 11 + 3 + DLC + data zeros -> a stuff bit per 4 further zeros
    for n in (0, 8):
        a = c_bits(0, bytes(n))
        assert a > 47 + 8 * n + (15 + 8 * n) // 5
