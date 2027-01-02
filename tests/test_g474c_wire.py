"""The firmware's USB codec (firmware/g474/core/fw_wire.c) against hwc/motor/wire.py, byte for byte: framing, every message
the G474 sends (encoders compared), every message it receives (decoders compared on what hwc/motor/wire.py encodes), and
a corrupted stream. The format is hwc/motor/wire.py's; the C is the second implementation."""

from __future__ import annotations

import math
import random
import struct
from dataclasses import replace
from typing import cast
import zlib

import numpy as np
import pytest

from hwc.motor import wire
from hwc.motor.linkvocab import Status
from host.emu import applib as A
from tests.test_wire_golden_frames import GOLD, _msg
from host.base.machines import STEWART
from hwc.motor.linkvocab import AUX_NEVER, NONE_US, RESETS
from hwc.motor.wireframe import cobs_encode

NAN = math.nan


def status(rng: random.Random, **kw) -> Status:
    f = lambda: rng.choice([NAN, rng.uniform(-3, 3), 0.0, 1e-7, 12345.678901])
    base = dict(
        t=np.array([rng.choice([NAN, rng.uniform(0, 900)]) for _ in range(6)]),
        q=np.array([f() for _ in range(6)]),
        state=rng.choice(wire.STATES),
        drives=tuple(rng.choice(wire.DRIVES) for _ in range(6)),
        fault=rng.choice([None, "x", "legs [1, 2]: no reply 3× 150 ms", "a; b"]),
        clearable=rng.random() < 0.5,
        now=rng.choice([NAN, rng.uniform(0, 900)]),
        off=rng.choice([NAN, rng.uniform(-9, 9)]),
        back=rng.choice(
            [None, (), (0,), (1, 3, 5), tuple(range(6))]
        ),  # (the drive heartbeat's report, #412: None = a firmware without it)
    )
    return Status(**{**base, **kw})


def test_crc16_cobs_and_crc32_are_the_pythons():
    assert A.crc16(b"123456789") == wire.crc16(b"123456789") == 0x29B1
    assert A.crc32(b"123456789") == zlib.crc32(b"123456789") == 0xCBF43926
    rng = random.Random(1)
    for n in [0, 1, 2, 3, 253, 254, 255, 256, 508, 509, 510, 600]:
        for _ in range(6):
            d = bytes(rng.choice([0, 0, 1, 255]) if rng.random() < 0.5 else rng.randrange(256) for _ in range(n))
            assert A.crc16(d) == wire.crc16(d) and A.crc32(d) == zlib.crc32(d)
            assert A.cobs_encode(d) == cobs_encode(d) and A.cobs_decode(cobs_encode(d)) == d
    assert A.cobs_decode(b"\x00") is None and A.cobs_decode(b"\x05ab") is None


def test_status_frames_are_the_pythons_for_every_state_drive_nan_text_and_returned_drive():
    rng = random.Random(2)
    for i in range(300):
        st = status(rng)
        cfg, fw, seq, tgt, ack = (
            rng.getrandbits(32),
            rng.getrandbits(32),
            rng.getrandbits(16),
            rng.getrandbits(16),
            rng.getrandbits(16),
        )
        qok = rng.getrandbits(6)
        assert A.status_bytes(seq, st, fw, cfg, tgt, ack, qok, m=STEWART) == wire.encode(
            wire.StatusMsg(seq, st, fw, cfg, tgt, ack, qok), STEWART
        ), i


def test_a_fault_field_cut_inside_a_character_loses_that_character_whole():
    for n in range(
        193, 200
    ):  # the status field holds more than the wire (FW_STATUS_FAULT_LEN): the wire's MAX_TEXT bytes are the one cut, a character included
        text = "a" * n + "×§" * 4
        cut = text.encode()[: wire.MAX_TEXT].decode("utf-8", "ignore")
        assert len(cut.encode()) <= wire.MAX_TEXT < len(text.encode()), n
        st = status(random.Random(3), fault=text)
        assert A.status_bytes(1, st, 2, 3, m=STEWART) == wire.encode(
            wire.StatusMsg(1, status(random.Random(3), fault=cut), 2, 3, tgt=0, ack=0, qok=0x3F), STEWART
        ), n


def test_replies_are_the_pythons():
    for ok, text in [
        (True, ""),
        (False, "enable: legs [2] are tripped (0x3E): Clear first"),
        (False, "x" * 300),
        (False, "§6" * 120),
    ]:
        assert A.reply_bytes(7, ok, text) == wire.encode(wire.Reply(7, ok, text), STEWART)


def test_esp_lines_up_are_the_pythons_and_lines_down_read_the_same():
    for seq, body in [(0, "pong 123"), (65535, "x" * wire.AUX_TEXT), (7, " ~!#,.")]:
        assert A.auxline_bytes(seq, body) == wire.encode(wire.AuxLine(seq, body), STEWART)
    msgs = [wire.AuxCmd(1, "ping"), wire.AuxCmd(65535, "y" * wire.AUX_TEXT), wire.AuxCmd(2, "rate 50")]
    got = A.decode(b"".join(wire.encode(m, STEWART) for m in msgs))
    assert got.frames == 3 and got.bad == 0
    assert [(g.type, g.seq, g.aux.decode()) for g in got.msgs] == [(wire.T_AUX, m.seq, m.text) for m in msgs]
    too_long = wire.frame(wire.T_AUX, struct.pack("<HB", 3, wire.AUX_TEXT + 1) + b"z" * (wire.AUX_TEXT + 1))
    short = wire.frame(wire.T_AUX, struct.pack("<HB", 3, 5) + b"abcd")  # says 5, carries 4
    assert A.decode(too_long + short).bad == 2
    for text in ("", "a$b", "a*b", "é", "x" * (wire.AUX_TEXT + 1)):
        with pytest.raises(wire.WireError):
            wire.encode(wire.AuxCmd(1, text), STEWART)


def test_what_the_pc_sends_is_read_the_same():
    rng = random.Random(4)
    msgs, stream = [], b""
    for i in range(60):
        q = np.array([rng.uniform(-1, 1) for _ in range(6)])
        m = wire.Target(rng.choice([i * 1.25e-3, 1234.567891, -3.5e-6]), q)
        msgs.append(m)
        stream += wire.encode(m, STEWART)
    for action in wire.ACTIONS:
        msgs.append(wire.PowerCmd(65535, action, 2 if action in wire.DRIVE_ACTIONS else None))
        stream += wire.encode(msgs[-1], STEWART)
    cfg = wire.ConfigCmd(
        9, (3, 1, 2, 4, 5, 6), (1, -1, 1, -1, 1, -1), (0, -3, 5, 0, 1, 40), (3000, 1000, 100, 2500, 1500, 3000)
    )
    msgs.append(cfg)
    stream += wire.encode(cfg, STEWART)
    msgs.append(wire.Target(NAN, np.zeros(6)))
    stream += wire.encode(msgs[-1], STEWART)
    got = A.decode(stream)
    assert got.frames == len(msgs) and got.bad == 0
    for m, g in zip(msgs, got.msgs, strict=True):
        if isinstance(m, wire.Target):
            assert g.type == wire.T_TARGET and g.tag_us == (NONE_US if math.isnan(m.tag) else round(m.tag * 1e6))
            assert [np.float32(x) for x in m.q] == list(g.q)
        elif isinstance(m, wire.PowerCmd):
            assert (g.type, g.seq, g.action, g.leg) == (wire.T_POWER, m.seq, wire.ACTIONS.index(m.action), m.leg or 0)
        else:
            assert (g.type, g.seq, tuple(g.addr), tuple(g.sign), tuple(g.turns), tuple(g.current)) == (
                wire.T_CONFIG,
                m.seq,
                m.addr,
                m.sign,
                m.turns,
                m.current,
            )


def test_a_stream_corrupted_or_joined_late_gives_the_same_messages_and_never_a_wrong_one():
    rng = random.Random(5)
    good = [wire.Target(i * 1e-3, np.full(6, 0.001 * i)) for i in range(400)]
    blob = bytearray(b"".join(wire.encode(m, STEWART) for m in good))
    for _ in range(60):
        blob[rng.randrange(len(blob))] ^= 1 << rng.randrange(8)
    stream = b"\x13\x37\x00junk" + bytes(blob)
    py = wire.Decoder(STEWART)
    want = py.feed(stream)
    got = A.decode(stream)
    assert got.frames == len(want) and got.bad > 0 and py.bad > 0
    for w, g in zip(want, got.msgs, strict=True):
        assert g.tag_us == round(w.tag * 1e6) and [np.float32(x) for x in w.q] == list(g.q)
    assert A.decode(bytes(rng.randrange(256) for _ in range(5000))).msgs == []


def test_other_frames_are_dropped_and_counted_not_half_parsed():
    short = wire.frame(wire.T_TARGET, struct.pack("<q5f", 1, *[0.0] * 5))  # a TARGET one angle short
    action0 = wire.frame(wire.T_POWER, struct.pack("<HB", 1, 0))  # no such action
    action7 = wire.frame(wire.T_POWER, struct.pack("<HB", 1, 7))  # (6 is inject)
    reboot_no_leg = wire.frame(wire.T_POWER, struct.pack("<HB", 1, 5))  # reboot needs its leg
    reboot_leg6 = wire.frame(wire.T_POWER, struct.pack("<HBB", 1, 5, 6))
    stop_extra = wire.frame(wire.T_POWER, struct.pack("<HBB", 1, 3, 0))  # only reboot carries a leg
    unknown = wire.frame(0x55, b"\x00\x00")
    up = wire.frame(wire.T_STATUS, b"\x00" * 10)  # an uplink type the G474 does not take
    got = A.decode(
        short
        + action0
        + action7
        + reboot_no_leg
        + reboot_leg6
        + stop_extra
        + unknown
        + up
        + wire.encode(wire.PowerCmd(2, "stop"), STEWART)
        + wire.encode(wire.PowerCmd(3, "reboot", 5), STEWART)
        + wire.encode(wire.PowerCmd(4, "inject"), STEWART)
    )
    assert (
        got.bad == 8
        and got.frames == 3
        and got.msgs[0].action == 2
        and (got.msgs[1].action, got.msgs[1].leg) == (4, 5)
        and got.msgs[2].action == 5
    )


@pytest.mark.parametrize(
    ("clk", "want"),
    [
        (40_000_000, (4, 15, 4, 4, 20)),
        (24_000_000, (2, 18, 5, 4, 24)),
        (80_000_000, (8, 15, 4, 4, 20)),
        (160_000_000, (16, 15, 4, 4, 20)),
    ],
)
def test_bit_timing_hits_500k_and_the_80_percent_sample_point(clk, want):
    bt = A.bittime(clk)
    assert bt is not None and (bt.presc, bt.seg1, bt.seg2, bt.sjw, bt.tq) == want
    assert clk / (bt.presc * bt.tq) == 500_000 and abs(bt.sample - 0.8) < 0.01 and 1 + bt.seg1 + bt.seg2 == bt.tq


def test_a_clock_with_no_exact_500k_is_refused():
    assert A.bittime(25_000_001) is None


# ---- the golden frames (tests/fixtures/wire_frames.json: hwc/motor/wire.py's own known answers) ----
@pytest.mark.parametrize("case", GOLD["crc16"], ids=lambda c: f"{len(c['data']) // 2}B")
def test_crc16_is_the_fixtures(case):
    assert A.crc16(bytes.fromhex(case["data"])) == case["crc"]


@pytest.mark.parametrize("case", GOLD["cobs"], ids=lambda c: c["name"])
def test_cobs_is_the_fixtures_and_still_reads_the_old_254_run(case):
    data, enc = bytes.fromhex(case["data"]), bytes.fromhex(case["encoded"])
    assert A.cobs_encode(data) == enc and A.cobs_decode(enc) == data
    if data == bytes(range(1, 255)):
        assert A.cobs_decode(enc + b"\x01") == data  # (the earlier encoder's form: read, never written)


def _origin_c(
    f: dict, raw: bytes
) -> None:  # the G474 only reads ORIGIN: the C deframer takes the golden bytes to the same fields
    (m,) = A.decode(raw).msgs
    assert (m.type, m.seq, tuple(m.turns)) == (wire.T_ORIGIN, f["seq"], tuple(f["turns"]))
    assert A.origin_bytes(f["seq"], f["turns"]) == raw


def _aux_c(
    f: dict, raw: bytes
) -> None:  # the G474 only reads AUX: its deframer takes the golden bytes to the same fields
    (m,) = A.decode(raw).msgs
    assert (m.type, m.seq, m.aux.decode()) == (wire.T_AUX, f["seq"], f["text"])


def _auxline_c(f: dict, raw: bytes) -> None:  # the G474 only writes AUXLINE: its encoder makes the golden bytes
    assert A.auxline_bytes(f["seq"], f["text"]) == raw


def _fan_c(
    f: dict, raw: bytes
) -> None:  # the G474 only reads FAN: its deframer takes the golden bytes to the same fields
    (m,) = A.decode(raw).msgs
    assert (m.type, m.seq, m.fan_level) == (wire.T_FAN, f["seq"], f["level"])


def _fanstate_c(f: dict, raw: bytes) -> None:  # the G474 only writes FANST: its encoder makes the golden bytes
    assert A.fanst_bytes(wire.FanState(f["level"], f["pm"], f["duty"], f["kick"], f["seq"])) == raw


def _light_c(
    f: dict, raw: bytes
) -> None:  # the G474 only reads LIGHT: its deframer takes the golden bytes to the same fields
    (m,) = A.decode(raw).msgs
    assert (m.type, m.seq, m.light_level) == (wire.T_LIGHT, f["seq"], f["level"])


def _lightstate_c(f: dict, raw: bytes) -> None:  # the G474 only writes LIGHTST: its encoder makes the golden bytes
    assert A.lightst_bytes(wire.LightState(f["level"], f["seq"])) == raw


def _motion_c(
    f: dict, raw: bytes
) -> None:  # the G474 only reads MOTION (SC3, #1199): its deframer takes the golden bytes to the same fields
    (m,) = A.decode(raw).msgs
    assert (m.type, m.seq, m.epoch) == (wire.T_MOTION, f["seq"], f["epoch"])


def _health_prefan_c(
    f: dict, raw: bytes
) -> (
    None
):  # the layout of a board before the fan: the C encoder always writes the fan tail, so only Python writes this one
    assert A.health_bytes(cast(wire.HealthMsg, _msg(f)), STEWART) != raw


def _mpwr_c(
    f: dict, raw: bytes
) -> None:  # the G474 only reads MPWR: its deframer takes the golden bytes to the same fields
    (m,) = A.decode(raw).msgs
    assert (m.type, m.seq, m.mpwr_level) == (wire.T_MPWR, f["seq"], f["level"])


def _mpwrstate_c(f: dict, raw: bytes) -> None:  # the G474 only writes MPWRST: its encoder makes the golden bytes
    assert A.mpwrst_bytes(wire.MpwrState(f["on"], f["ms"], f["dwell_ms"], f["seq"])) == raw


def _followdiag_c(
    f: dict, raw: bytes
) -> None:  # the G474 only writes FDIAG (#1866): its encoder makes the golden bytes
    assert A.fdiag_bytes(_msg(f)) == raw


def _health_nomotor_c(
    f: dict, raw: bytes
) -> (
    None
):  # the layout before the motor supply: the C encoder always writes the motor tail, so only Python writes this one
    assert A.health_bytes(cast(wire.HealthMsg, _msg(f)), STEWART) != raw


# the frames only one end of the G474 has (by the golden's name, else its type)
_ONE_WAY = {
    "origin": _origin_c,
    "aux": _aux_c,
    "auxline": _auxline_c,
    "fan": _fan_c,
    "fanstate": _fanstate_c,
    "light": _light_c,
    "lightstate": _lightstate_c,
    "motion": _motion_c,
    "health_prefan": _health_prefan_c,
    "health_nomotor": _health_nomotor_c,
    "mpwr": _mpwr_c,
    "mpwrstate": _mpwrstate_c,
    "followdiag": _followdiag_c,
}


@pytest.mark.parametrize("case", GOLD["frames"], ids=lambda c: c["name"])
def test_each_golden_frame_is_what_c_encodes_or_decodes(case):
    f, raw = case["fields"], bytes.fromhex(case["hex"])
    if f["type"] == "status":
        assert (
            A.status_bytes(
                f["seq"],
                cast(wire.StatusMsg, _msg(f)).status,
                f["fw"],
                f["cfg"],
                f["tgt"],
                f["ack"],
                f["qok"],
                m=STEWART,
            )
            == raw
        )
    elif f["type"] == "reply":
        assert A.reply_bytes(f["seq"], f["ok"], f["text"]) == raw
    elif one_way := _ONE_WAY.get(case["name"], _ONE_WAY.get(f["type"])):
        one_way(f, raw)
    elif f["type"] == "health":  # the C encoder (fw_wire_health) makes these bytes from the fields
        assert A.health_bytes(cast(wire.HealthMsg, _msg(f)), STEWART) == raw
    else:
        got = A.decode(raw)
        assert got.frames == 1 and got.bad == 0
        (g,) = got.msgs
        if f["type"] == "target":
            assert g.tag_us == (NONE_US if f["tag_us"] is None else f["tag_us"]) and [
                np.float32(x) for x in f["q"]
            ] == list(g.q)
        elif f["type"] == "power":
            assert (g.seq, g.action) == (f["seq"], wire.ACTIONS.index(f["action"]))
            assert g.leg == (f["leg"] if f["action"] == "reboot" else 0)
        else:
            assert (g.seq, list(g.addr), list(g.sign), list(g.turns), list(g.current)) == (
                f["seq"],
                f["addr"],
                f["sign"],
                f["turns"],
                f["current"],
            )
            assert A.crc32(struct.pack("<6B6b6h6H", *f["addr"], *f["sign"], *f["turns"], *f["current"])) == f["crc32"]
            ref = f.get("q_ref") or [None] * 6  # the tail (wire rev 2): the mask names the legs, the others are 0
            assert g.ref_mask == sum(1 << i for i, x in enumerate(ref) if x is not None)
            assert list(g.q_ref) == [np.float32(0.0 if x is None else x) for x in ref]


def _health(**kw):
    return wire.HealthMsg(
        9,
        1,
        2,
        3,
        4,
        5,
        (37, 200),
        (5, 127),
        tuple(range(6)),
        tuple(range(6, 12)),
        tuple(range(12, 18)),
        tuple(range(18, 24)),
        tuple(range(24, 30)),
        **kw,
    )


def test_health_carries_each_buss_tec_and_rec_the_reset_cause_and_the_uptime():
    m = _health(reset=3, up_ms=123456)
    back = wire.decode(
        wire.encode(m, STEWART)[:-1], STEWART
    )  # (decode takes one frame's body, the bytes before its 0x00)
    assert isinstance(back, wire.HealthMsg) and back.tec == (37, 200) and back.rec == (5, 127) and back.slips == m.slips
    assert (
        back.giveups == (24, 25, 26, 27, 28, 29)
        and back.reset == 3
        and RESETS[back.reset] == "watchdog"
        and back.up_ms == 123456
    )
    assert back.turns is None and back.turns_crc is None  # (the layout before the turns tail)
    t = _health(reset=0, up_ms=7, turns=(0, -1, -1, 0, 40, -40), turns_crc=0xDEADBEEF)
    assert (
        wire.decode(wire.encode(t, STEWART)[:-1], STEWART) == t
    )  # the turns each origin took and their CRC (fw_turn.c, 2026-11-28)
    assert wire.decode(wire.encode(t, STEWART)[:-1], STEWART).aux is None  # (the layout before the ESP link's tail)
    a = _health(
        reset=0, up_ms=7, turns=(0, -1, -1, 0, 40, -40), turns_crc=0xDEADBEEF, aux=(1, 2, 3, 4, 5, 6, AUX_NEVER)
    )
    assert wire.decode(wire.encode(a, STEWART)[:-1], STEWART) == a  # the ESP32-C3 link on USART3 (fw_aux.h, 2026-12-04)
    assert wire.decode(wire.encode(a, STEWART)[:-1], STEWART).fan is None  # (the layout before the fan's tail)
    f = replace(
        a,
        fan=wire.FanState(1000, 180, 160, True),
        mpwr=wire.MpwrState(True, 1500, 0),
        ambiguous=(None, math.radians(-9.0), None, None, math.radians(8.0), None),
        down=(7, 8, 9, 10),
        quiet=(3, 1, 450),
        tgt=(21, 22, 23),
    )
    # the cooling fan (fw_fan.h, 2026-12-07), the motor supply's tail after it, the ambiguity (wire rev 3) and the downlink drops (#519)
    assert wire.decode(wire.encode(f, STEWART)[:-1], STEWART) == f
    assert A.health_bytes(f, STEWART) == wire.encode(f, STEWART)  # the C encoder agrees, byte for byte
    assert (
        wire.decode(wire.encode(replace(f, down=None, quiet=None, tgt=None), STEWART)[:-1], STEWART).down is None
    )  # the layout before the downlink tail: no tail, None
    assert (
        wire.decode(wire.encode(replace(f, quiet=None, tgt=None), STEWART)[:-1], STEWART).quiet is None
    )  # the layout before the host-silence tail (#945)
    assert (
        wire.decode(wire.encode(replace(f, tgt=None), STEWART)[:-1], STEWART).tgt is None
    )  # the layout before the TARGET-drops tail (#1158): late, rejected, slewed since boot


def test_health_of_the_layout_before_the_reset_cause_still_reads_with_no_cause_and_other_lengths_are_refused():
    back = wire.decode(
        wire.encode(_health(), STEWART)[:-1], STEWART
    )  # no reset / up_ms: the layout the board ran before 2026-11-28
    assert (
        isinstance(back, wire.HealthMsg)
        and back.reset is None
        and back.up_ms is None
        and back.giveups == (24, 25, 26, 27, 28, 29)
    )
    older = struct.pack("<H5I24I4B", 9, 1, 2, 3, 4, 5, *range(24), 37, 200, 5, 127)  # before the giveups
    full = struct.pack("<H5I30I4BBI6hI", 9, 1, 2, 3, 4, 5, *range(30), 1, 2, 3, 4, 0, 1, *range(6), 0)
    for bad in (
        older,
        wire.encode(_health(reset=0, up_ms=1), STEWART)[1:-1] + b"\x00",
        struct.pack("<H5I30I4BB", 9, 1, 2, 3, 4, 5, *range(30), 1, 2, 3, 4, 0),
        full[:-1],
        full + b"\x00",
        full + bytes(27),
        full + bytes(29),
    ):
        with pytest.raises(wire.WireError):
            wire._decode(wire.T_HEALTH, bad, STEWART)
    with pytest.raises(wire.WireError, match="out of range"):
        wire._decode(
            wire.T_HEALTH,
            struct.pack("<H5I30I4BBI", 9, 1, 2, 3, 4, 5, *range(30), 1, 2, 3, 4, len(RESETS), 0),
            STEWART,
        )
