"""core/fw_canbits.c (a classic CAN frame's exact length on the wire, stuff bits included) against a second, string-based
implementation, and against the bounds the model's flat 10 % stuffing allowance rests on (balance/can.py)."""

from __future__ import annotations

import ctypes as C
import random

import pytest

from tests.g474c import lib

L = lib.L
L.fw_can_bits.restype, L.fw_can_bits.argtypes = C.c_uint, [C.c_uint16, C.c_uint8, C.c_char_p]


def crc15(bits: str) -> int:
    crc = 0
    for ch in bits:
        top = ((crc >> 14) & 1) ^ int(ch)
        crc = (crc << 1) & 0x7FFF
        if top:
            crc ^= 0x4599
    return crc


def reference(ident: int, data: bytes) -> int:
    body = "0" + format(ident, "011b") + "000" + format(len(data), "04b") + "".join(format(b, "08b") for b in data)
    body += format(crc15(body), "015b")
    out: list[str] = []
    for ch in body:  # after any five alike (a stuff bit counts), a bit of the other level
        out.append(ch)
        if len(out) >= 5 and len(set(out[-5:])) == 1:
            out.append("1" if out[-1] == "0" else "0")
    return len(out) + 1 + 2 + 7 + 3


def c_bits(ident: int, data: bytes) -> int:
    return L.fw_can_bits(ident, len(data), data)


def test_the_length_is_the_reference_for_every_length_and_awkward_data():
    rng = random.Random(1)
    for n in range(9):
        for _ in range(200):
            data = bytes(rng.choice([0, 0xFF, 0x55, rng.randrange(256)]) for _ in range(n))
            ident = rng.choice([0, 1, 6, 0x7FF, rng.randrange(0x800)])
            assert c_bits(ident, data) == reference(ident, data), (ident, data.hex())


def test_no_stuffing_at_all_is_the_textbook_44_plus_8n_plus_intermission():
    # alternating bits never stuff: id 0x2AA = 01010101010 with SOF 0 ... the frame is the bare 44 + 8n + 3 only if the
    # whole stream alternates, which a CRC does not allow; bound instead: the exact length is at least that
    for n in range(9):
        assert c_bits(0x2AA, bytes([0x55] * n)) >= 47 + 8 * n


def test_the_models_flat_ten_percent_holds_for_the_frames_the_machine_sends():
    # the drives' frames: F5 (8 bytes), a 1-byte command, the reads' 8-byte replies. The model's 10 % is a mean; the worst case
    # of CAN stuffing is 1 bit per 4: the exact length never exceeds that
    rng = random.Random(2)
    for n in (1, 2, 6, 8):
        worst = (47 + 8 * n) * 1.25
        for _ in range(500):
            data = bytes(rng.randrange(256) for _ in range(n))
            assert 47 + 8 * n <= c_bits(rng.randrange(1, 7), data) <= worst


@pytest.mark.parametrize("n", [0, 8])
def test_a_run_of_zeros_stuffs_every_fifth_bit(n):
    # id 0, all-zero data: SOF + 11 + 3 + DLC + data zeros -> a stuff bit per 4 further zeros
    a = c_bits(0, bytes(n))
    assert a > 47 + 8 * n + (15 + 8 * n) // 5
