"""The PC <-> G474 wire codec (hwc/motor/wire.py): every message round-trips, a stream joined anywhere or corrupted
anywhere is back in step at the next frame, and the codec's constants are the firmware's."""

import math
import random
import struct

import numpy as np
import pytest

from hwc.motor import fwcfg

from hwc.motor import wire
from host.link.calmodel import IDENTITY
from hwc.motor.linkvocab import Status
from host.base.machines import STEWART
from hwc.motor.linkvocab import DiagRead, NO_TURN, RESETS, config_crc
from host.base.machines import QREF_MAX
from hwc.motor.wireframe import cobs_encode


def _status(**kw):
    base = dict(
        t=np.array([1.5, 1.5001, math.nan, 2.0, 2.5, 3.0]),
        q=np.array([0.1, -0.2, math.nan, 0.3, 0.0, 1.0]),
        state="on",
        drives=("on", "off", "tripped", "clearing", "on", "on"),
        fault="a; b ü",
        clearable=True,
        now=12.345678,
        off=-3.25,
    )
    return Status(**{**base, **kw})


def _status_msg(seq, st, fw=0, cfg=0):
    return wire.StatusMsg(seq, st, fw, cfg, tgt=0, ack=0, qok=0x3F)


def _roundtrip(msg):
    dec = wire.Decoder(STEWART)
    out = dec.feed(wire.encode(msg, STEWART))
    assert dec.bad == 0 and len(out) == 1
    return out[0]


def test_a_target_keeps_its_angles_as_float32_and_its_tag_to_the_microsecond():
    q = np.array([0.1, -0.2, 0.3, 0.4, -0.5, 0.6])
    got = _roundtrip(wire.Target(123.456789123, q))
    assert got.tag == pytest.approx(123.456789, abs=1e-9) and np.abs(got.q - q).max() < 3e-8  # float32 at 0.6 rad


def test_a_status_round_trips_with_its_nans_text_and_flags():
    st = _status()
    got = _roundtrip(_status_msg(65535, st, 0xDEADBEEF, 0x12345678))
    assert (got.seq, got.fw, got.cfg) == (65535, 0xDEADBEEF, 0x12345678)
    g = got.status
    assert (g.state, g.drives, g.fault, g.clearable) == (st.state, st.drives, st.fault, True)
    assert np.isnan(g.t[2]) and np.isnan(g.q[2]) and np.allclose(g.t[[0, 1, 3]], st.t[[0, 1, 3]], atol=1e-6)
    assert (
        np.abs(g.q - st.q)[[0, 1, 3, 4, 5]].max() < 3e-8
        and g.now == pytest.approx(st.now, abs=1e-6)
        and g.off == pytest.approx(-3.25)
    )
    none = _roundtrip(_status_msg(1, _status(now=math.nan, off=math.nan, fault=None, clearable=False))).status
    assert math.isnan(none.now) and math.isnan(none.off) and none.fault is None and not none.clearable


def test_the_drive_heartbeat_report_rides_the_status_flags_and_a_status_without_it_is_the_old_bytes():
    """#412: the legs whose drive is back are bits of STATUS.flags (the byte was already there; bit 0 is `clearable`), so a firmware without the
    heartbeat sends the bytes it always did and decodes to back None, while one with it says `pings` and the legs, possibly none."""
    old = wire.encode(_status_msg(1, _status(clearable=True)), STEWART)
    assert _roundtrip(_status_msg(1, _status(clearable=True))).status.back is None
    for back in [(), (0,), (2, 5), tuple(range(6))]:
        msg = _status_msg(1, _status(clearable=True, back=back))
        got = _roundtrip(msg).status
        assert (
            got.back == back
            and got.clearable
            and len(wire.encode(msg, STEWART)) == len(old)
            and wire.encode(msg, STEWART) != old
        )  # (same length: only the flags byte differs)
    assert wire.ST_PINGS == 0x02 and wire.ST_BACK_SHIFT == 2  # (firmware/g474/core/fw_wire.h)
    with pytest.raises(wire.WireError):
        wire.encode(_status_msg(1, _status(back=(6,))), STEWART)


def test_power_config_and_reply_round_trip():
    for action in wire.ACTIONS:
        cmd = wire.PowerCmd(7, action, 2 if action in wire.DRIVE_ACTIONS else None)
        assert _roundtrip(cmd) == cmd
    cfg = wire.ConfigCmd(
        9, (3, 1, 2, 4, 5, 6), (1, -1, 1, -1, 1, -1), (0, -3, 5, 0, 1, 40), (3000, 1000, 100, 2500, 1500, 3000)
    )
    assert (
        _roundtrip(cfg) == cfg
        and cfg.crc == config_crc(cfg.addr, cfg.sign, cfg.turns, cfg.current) != IDENTITY.config().crc
    )
    assert (
        wire.ConfigCmd(9, cfg.addr, cfg.sign, cfg.turns, (1000,) * 6).crc != cfg.crc
    )  # (the current is in the CRC: another current is another config)
    origin = wire.OriginCmd(5, (2, NO_TURN, -7, 40, NO_TURN, 0))
    assert _roundtrip(origin) == origin
    assert _roundtrip(wire.Reply(3, False, "enable: legs [2] are tripped (0x3E): Clear first")) == wire.Reply(
        3, False, "enable: legs [2] are tripped (0x3E): Clear first"
    )
    assert _roundtrip(wire.Reply(4, True)) == wire.Reply(4, True, "")


def test_config_q_ref_is_a_tail_the_legacy_frame_does_not_have():
    base = ((3, 1, 2, 4, 5, 6), (1,) * 6, (0, -1, -1, -1, 0, -1), (1000,) * 6)
    legacy = wire.ConfigCmd(9, *base)
    assert (
        legacy.q_ref is None and wire.ConfigCmd(9, *base, (None,) * 6) == legacy
    )  # nothing named = the old frame, byte for byte
    assert wire.encode(wire.ConfigCmd(9, *base, (None,) * 6), STEWART) == wire.encode(legacy, STEWART)
    ref = wire.ConfigCmd(9, *base, (0.5, None, -0.25, None, 1.0, None))
    assert _roundtrip(ref) == ref and ref.crc == legacy.crc  # not part of the wiring's identity
    assert len(wire.encode(ref, STEWART)) == len(wire.encode(legacy, STEWART)) + 25 and _roundtrip(legacy).q_ref is None
    for bad in (
        (math.nan,) + (None,) * 5,
        (math.inf,) + (None,) * 5,
        (QREF_MAX * 1.01,) + (None,) * 5,
        (0.0,) * 5,
    ):
        with pytest.raises(wire.WireError):
            wire.encode(wire.ConfigCmd(9, *base, bad), STEWART)
    head = struct.pack("<H6B6b6h6H", 9, *base[0], *base[1], *base[2], *base[3])
    for tail in (
        struct.pack("<B6f", 0x01, *([0.0] * 6))[:-1],
        struct.pack("<B6f", 0x41, *([0.0] * 6)),
        b"\x00",
    ):  # a tail cut short; a mask naming a seventh leg; a mask without legs
        dec = wire.Decoder(STEWART)
        assert dec.feed(wire.frame(wire.T_CONFIG, head + tail)) == [] and dec.bad == 1


def test_a_follow_diagnosis_with_a_leg_a_length_or_a_count_that_cannot_be_is_dropped():
    reads = (DiagRead(0x39, 1.0, 1.5, b"\x01\x02\x03\x04"), DiagRead(0x34, math.nan, math.nan))
    good = wire.encode(wire.FollowDiag(1, 5, 1, 1, 1.0, 2.0, 0.5, 0.25, 0.125, reads), STEWART)
    payload = wire.cobs_decode(good[:-1])[1:-2]
    head, dec = 34, wire.Decoder(STEWART)
    assert len(payload) == head + 2 * 24
    # a seventh leg; a register fewer and one more than its length holds; a register of 7 data bytes
    for at, byte in ((2, 6), (head - 1, 1), (head - 1, 3), (head + 17, 7)):
        broken = payload[:at] + bytes([byte]) + payload[at + 1 :]
        assert dec.feed(wire.frame(wire.T_FDIAG, broken)) == []
    assert dec.bad == 4 and dec.feed(good)[0].leg == 5
    with pytest.raises(wire.WireError):
        wire.encode(
            wire.FollowDiag(1, 0, 1, 1, 1.0, 2.0, 0.5, 0.25, 0.125, (DiagRead(0x39, 1.0, 1.5, b"1234567"),)),
            STEWART,
        )


def test_what_cannot_be_on_the_wire_is_refused_not_truncated():
    with pytest.raises(wire.WireError):
        wire.encode(wire.PowerCmd(1, "explode"), STEWART)
    with pytest.raises(wire.WireError):
        wire.encode(wire.ConfigCmd(1, (1, 2, 3, 4, 5, 300), (1,) * 6, (0,) * 6, (1000,) * 6), STEWART)
    with pytest.raises(wire.WireError):
        wire.encode(_status_msg(1, _status(state="levitating")), STEWART)


def test_cobs_round_trips_every_awkward_length_and_zeros():
    rng = random.Random(1)
    for n in [0, 1, 2, 253, 254, 255, 256, 508, 509, 600]:
        for _ in range(5):
            data = bytes(rng.choice([0, 0, 1, 255]) if rng.random() < 0.5 else rng.randrange(256) for _ in range(n))
            enc = cobs_encode(data)
            assert 0 not in enc and wire.cobs_decode(enc) == data
        data = bytes(range(1, 256)) * 2 if n else b""
        assert wire.cobs_decode(cobs_encode(data)) == data


def _old_cobs_encode(
    data: bytes,
) -> bytes:  # the pure-Python codec hwc/motor/wireframe.py had until #494: the oracle, kept only here
    out, block, start, full = bytearray(), bytearray(), 1, False
    for b in data:
        full = False
        if b == 0:
            out.append(start)
            out += block
            block.clear()
            start = 1
        else:
            block.append(b)
            start += 1
            if start == 0xFF:
                out.append(start)
                out += block
                block.clear()
                start, full = 1, True
    if not full:
        out.append(start)
        out += block
    return bytes(out)


def _old_cobs_decode(data: bytes) -> bytes:
    out, i, n = bytearray(), 0, len(data)
    while i < n:
        code = data[i]
        if code == 0 or i + code > n:
            raise wire.WireError("bad COBS block")
        out += data[i + 1 : i + code]
        i += code
        if code != 0xFF and i < n:
            out.append(0)
    return bytes(out)


def _outcome(fn, x):
    try:
        return ("ok", fn(x))
    except wire.WireError as e:
        return ("WireError", str(e))


def test_the_c_cobs_is_bit_equal_to_the_pure_python_codec_it_replaced():
    """#494: the C codec (the cobs package) answers what the pure-Python one did on random bodies (runs of 252..256 and 507..509 non-zero
    bytes between zeros, random and zero-heavy bytes): the encodings, the decodings of those, and arbitrary bytes a reader may be handed
    (a 0x00 inside a block is data, a bad block is WireError, a 0x01 after a full run is read)."""
    rng = random.Random(494)
    for _ in range(4000):
        if rng.random() < 0.3:
            runs = [
                bytes([rng.randrange(1, 256)]) * rng.choice([252, 253, 254, 255, 256, 507, 508, 509])
                for _ in range(rng.randrange(1, 4))
            ]
            data = b"\x00".join(runs) if rng.random() < 0.7 else b"".join(runs)
        else:
            data = bytes(
                rng.choice([0, 0, 0, 1, 255, 254, 253]) if rng.random() < 0.5 else rng.randrange(256)
                for _ in range(rng.randrange(0, 700))
            )
        enc = _old_cobs_encode(data)
        assert cobs_encode(data) == enc and wire.cobs_decode(enc) == _old_cobs_decode(enc) == data
        raw = bytes(
            rng.randrange(256) if rng.random() < 0.7 else rng.choice([0, 1, 2, 254, 255])
            for _ in range(rng.randrange(0, 40))
        )
        assert _outcome(wire.cobs_decode, raw) == _outcome(_old_cobs_decode, raw)
        assert _outcome(wire.cobs_decode, enc + b"\x01") == _outcome(_old_cobs_decode, enc + b"\x01")


def test_a_stream_split_anywhere_gives_the_same_frames():
    msgs = [wire.Target(i * 1.25e-3, np.full(6, 0.01 * i)) for i in range(20)] + [
        _status_msg(1, _status(), 5, 6),
        wire.PowerCmd(1, "stop"),
    ]
    blob = b"".join(wire.encode(m, STEWART) for m in msgs)
    whole = wire.Decoder(STEWART).feed(blob)
    for cut in (1, 2, 3, 7, 50, len(blob) - 1):
        dec, got = wire.Decoder(STEWART), []
        got += dec.feed(blob[:cut]) + dec.feed(blob[cut:])
        assert len(got) == len(whole) == len(msgs) and dec.bad == 0
    one_by_one = wire.Decoder(STEWART)
    assert sum(len(one_by_one.feed(bytes([b]))) for b in blob) == len(msgs)


def test_a_corrupt_or_foreign_stream_costs_frames_never_a_wrong_message():
    rng = random.Random(2)
    good = [wire.Target(i * 1e-3, np.full(6, 0.001 * i)) for i in range(400)]
    clean = b"".join(wire.encode(m, STEWART) for m in good)
    sent = {(m.tag, tuple(m.q)) for m in wire.Decoder(STEWART).feed(clean)}
    blob = bytearray(clean)
    for _ in range(60):  # flip bits anywhere
        blob[rng.randrange(len(blob))] ^= 1 << rng.randrange(8)
    dec = wire.Decoder(STEWART)
    out = dec.feed(b"\x13\x37\x00junk" + bytes(blob))  # joined mid-way, too
    assert all((m.tag, tuple(m.q)) in sent for m in out)  # what gets through is what was sent, bit for bit
    assert dec.bad > 0 and len(out) > 300
    assert (
        wire.Decoder(STEWART).feed(bytes(rng.randrange(256) for _ in range(5000))) == []
    )  # noise: nothing, no exception


def test_pure_noise_without_a_delimiter_is_dropped_not_buffered_forever():
    dec = wire.Decoder(STEWART)
    assert dec.feed(b"\x01" * 3000) == [] and len(dec.buf) < 2 * wire.MAX_FRAME and dec.bad == 1


def test_the_codecs_names_are_the_firmwares():
    """The states, actions, resets and types are read from the headers (hwc/motor/fwcfg.py enum); the drives' names are written in the
    wire's own order, so their set is pinned to fw_dv's."""
    assert wire.STATES[:2] == ("booting", "off") and set(wire.ACTIONS) == {
        "enable",
        "release",
        "stop",
        "clear",
        "reboot",
        "inject",
    }
    assert (wire.T_TARGET, wire.T_STATUS, wire.T_HEALTH) == (0x01, 0x81, 0x83) and RESETS[3] == "watchdog"
    assert set(wire.DRIVES) == {n for n, _ in fwcfg.enum("fw_core.h", "DV_OFF", "DV_")}
