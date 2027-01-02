"""Known answers for the wire codec (hwc/motor/wire.py): the CRC's check value, standard COBS vectors (the 254-byte run) and one golden frame
per message type (tests/fixtures/wire_frames.json: a C firmware tests against the same file)."""

import json
import math
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from hwc.motor import wire, wirefan, wirehealth, wirempwr
from hwc.motor.linkvocab import Status
from host.base.machines import STEWART
from hwc.motor.linkvocab import DiagRead, FAN_QUERY, MPWR_OFF, MPWR_ON, MPWR_QUERY
from hwc.motor.wireframe import cobs_encode

GOLD = json.loads((Path(__file__).parent / "fixtures" / "wire_frames.json").read_text())


def _crc_bitwise(
    data: bytes,
) -> int:  # the definition (poly 0x1021, init 0xFFFF, no reflection, no xorout), independent of binascii
    crc = 0xFFFF
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def test_crc16_is_ccitt_false_check_value_0x29b1():
    assert wire.crc16(b"123456789") == 0x29B1
    for c in GOLD["crc16"]:
        data = bytes.fromhex(c["data"])
        assert wire.crc16(data) == c["crc"] == _crc_bitwise(data)


@pytest.mark.parametrize("case", GOLD["cobs"], ids=lambda c: c["name"])
def test_cobs_matches_the_standard_vectors(case):
    data, enc = bytes.fromhex(case["data"]), bytes.fromhex(case["encoded"])
    assert cobs_encode(data) == enc and wire.cobs_decode(enc) == data and 0 not in enc


def test_cobs_254_run_is_canonical_and_the_non_canonical_form_still_decodes():
    run = bytes(range(1, 255))
    enc = cobs_encode(run)
    assert (
        enc == b"\xff" + run and len(enc) == 255
    )  # (no 0x01 after the full run: the byte-exact form a C encoder writes)
    assert wire.cobs_decode(enc + b"\x01") == run  # (the earlier host encoder's form, still read)
    assert cobs_encode(run + b"\x00") == b"\xff" + run + b"\x01\x01"
    assert wire.cobs_decode(cobs_encode(bytes(range(1, 255)) * 3 + b"\x07")) == bytes(range(1, 255)) * 3 + b"\x07"


def _nan(x):
    return math.nan if x is None else x


_PLAIN = {  # the types whose fields are their constructor's arguments, near enough
    "power": lambda f: wire.PowerCmd(f["seq"], f["action"], f.get("leg")),
    "reply": lambda f: wire.Reply(f["seq"], f["ok"], f["text"]),
    "origin": lambda f: wire.OriginCmd(f["seq"], tuple(f["turns"])),
    "aux": lambda f: wire.AuxCmd(f["seq"], f["text"]),
    "auxline": lambda f: wire.AuxLine(f["seq"], f["text"]),
    "fan": lambda f: wire.FanCmd(f["seq"], f["level"]),
    "fanstate": lambda f: wire.FanState(f["level"], f["pm"], f["duty"], f["kick"], f["seq"]),
    "light": lambda f: wire.LightCmd(f["seq"], f["level"]),
    "lightstate": lambda f: wire.LightState(f["level"], f["seq"]),
    "motion": lambda f: wire.MotionCmd(f["seq"], f["epoch"]),
    "mpwr": lambda f: wire.MpwrCmd(f["seq"], f["level"]),
    "mpwrstate": lambda f: wire.MpwrState(f["on"], f["ms"], f["dwell_ms"], f["seq"]),
}


def _health(f: dict):
    return wire.HealthMsg(
        f["seq"],
        f["f5_deferred"],
        f["f5_clipped"],
        f["stray"],
        f["bad_crc"],
        f["tx_refused"],
        tuple(f["tec"]),
        tuple(f["rec"]),
        tuple(f["asks"]),
        tuple(f["misses"]),
        tuple(f["skips"]),
        tuple(f["slips"]),
        tuple(f["giveups"]),
        f["reset"],
        f["up_ms"],
        tuple(f["turns"]),
        f["turns_crc"],
        tuple(f["aux"]),
        wire.FanState(**f["fan"]) if "fan" in f else None,
        wire.MpwrState(**f["mpwr"]) if "mpwr" in f else None,
        tuple(None if t is None else math.radians(t / 10) for t in f["ambiguous"]) if "ambiguous" in f else None,
        tuple(f["down"]) if "down" in f else None,
        tuple(f["quiet"]) if "quiet" in f else None,
        tuple(f["tgt"]) if "tgt" in f else None,
    )


def _secs(us: int | None) -> float:
    return math.nan if us is None else us * 1e-6


def _followdiag(f: dict):
    reads = tuple(
        DiagRead(r["code"], _secs(r["asked_us"]), _secs(r["answered_us"]), bytes.fromhex(r["data"])) for r in f["reads"]
    )
    return wire.FollowDiag(
        n=f["n"],
        leg=f["leg"],
        end=f["end"],
        hold=f["hold"],
        t=_secs(f["t_us"]),
        done=_secs(f["done_us"]),
        command=_nan(f["command"]),
        read=_nan(f["read"]),
        origin=_nan(f["origin"]),
        reads=reads,
    )


def _msg(f: dict):
    kind = f["type"]
    if kind in _PLAIN:
        return _PLAIN[kind](f)
    if kind == "target":
        return wire.Target(math.nan if f["tag_us"] is None else f["tag_us"] * 1e-6, np.array(f["q"]))
    if kind == "config":
        return wire.ConfigCmd(
            f["seq"],
            tuple(f["addr"]),
            tuple(f["sign"]),
            tuple(f["turns"]),
            tuple(f["current"]),
            tuple(f["q_ref"]) if "q_ref" in f else None,
        )
    if kind == "health":
        return _health(f)
    if kind == "followdiag":
        return _followdiag(f)
    st = Status(
        np.array([_nan(None if t is None else t * 1e-6) for t in f["t_us"]]),
        np.array([_nan(x) for x in f["q"]]),
        f["state"],
        tuple(f["drives"]),
        f["fault"],
        f["clearable"],
        _nan(None if f["now_us"] is None else f["now_us"] * 1e-6),
        _nan(None if f["off_us"] is None else f["off_us"] * 1e-6),
    )
    return wire.StatusMsg(f["seq"], st, f["fw"], f["cfg"], f["tgt"], f["ack"], f["qok"])


@pytest.mark.parametrize("case", GOLD["frames"], ids=lambda c: c["name"])
def test_each_message_type_encodes_to_its_golden_frame_and_decodes_back(case):
    msg, raw = _msg(case["fields"]), bytes.fromhex(case["hex"])
    assert wire.encode(msg, STEWART) == raw and raw[-1] == 0 and 0 not in raw[:-1]
    dec = wire.Decoder(STEWART)
    (got,) = dec.feed(raw)
    assert dec.bad == 0 and wire.encode(got, STEWART) == raw  # (decode then encode: the same bytes)
    if case["fields"]["type"] == "config":
        assert got.crc == case["fields"]["crc32"] and got.q_ref == (
            tuple(case["fields"]["q_ref"]) if "q_ref" in case["fields"] else None
        )
    if case["fields"]["type"] == "status":
        assert got.status.state == case["fields"]["state"] and got.seq == case["fields"]["seq"]
        assert (got.tgt, got.ack, got.qok) == (case["fields"]["tgt"], case["fields"]["ack"], case["fields"]["qok"])
    assert {c["fields"]["type"] for c in GOLD["frames"]} == {
        "target",
        "power",
        "config",
        "origin",
        "reply",
        "status",
        "health",
        "aux",
        "auxline",
        "fan",
        "fanstate",
        "light",
        "lightstate",
        "motion",
        "mpwr",
        "mpwrstate",
        "followdiag",
    }


def _golden(name: str) -> tuple[dict, bytes]:
    (case,) = [c for c in GOLD["frames"] if c["name"] == name]
    return case["fields"], bytes.fromhex(case["hex"])


def test_health_decodes_field_by_field_to_the_golden_fields():
    # (field by field, so a decode that swaps two fields with equal values is still caught)
    f, raw = _golden("health")
    (m,) = wire.Decoder(STEWART).feed(raw)
    scalars = ("seq", "f5_deferred", "f5_clipped", "stray", "bad_crc", "tx_refused", "reset", "up_ms", "turns_crc")
    assert {k: getattr(m, k) for k in scalars} == {k: f[k] for k in scalars}
    tuples = ("asks", "misses", "skips", "slips", "giveups", "tec", "rec", "turns", "aux", "down", "quiet", "tgt")
    assert {k: getattr(m, k) for k in tuples} == {k: tuple(f[k]) for k in tuples}
    assert m.fan == wire.FanState(**f["fan"]) and m.fan.kick is True


def test_health_names_the_legs_the_g474_refused_as_ambiguous_in_its_own_field():
    """#513: the ambiguity is a structured per-leg field (bit i of the tail's mask, each Δ in tenths of a degree), not the fault text: the golden
    frame names legs 1 and 4, and a frame with none named carries no Δ."""
    f, raw = _golden("health")
    (m,) = wire.Decoder(STEWART).feed(raw)
    assert m.ambiguous == (None, pytest.approx(math.radians(-9.0)), None, None, pytest.approx(math.radians(8.0)), None)
    assert wire.encode(m, STEWART) == raw  # (the encoder makes the same bytes from the decoded message)
    clear = replace(m, ambiguous=(None,) * 6)
    (back,) = wire.Decoder(STEWART).feed(wire.encode(clear, STEWART))
    assert back.ambiguous == (None,) * 6  # (a cleared leg is an all-None tail, not a missing one)
    with pytest.raises(wire.WireError):
        wire.encode(replace(m, ambiguous=(0.0,) * 5), STEWART)  # six entries, each None or a finite Δ


def test_health_of_the_layout_before_the_fan_decodes_with_no_fan_and_the_fan_is_the_only_difference():
    f, raw = _golden("health_prefan")
    (m,) = wire.Decoder(STEWART).feed(raw)
    assert (
        m.fan is None and "fan" not in f and m.aux == tuple(f["aux"])
    )  # (the capability is the tail: this board has none)
    _, full = _golden("health")
    (mf,) = wire.Decoder(STEWART).feed(full)
    assert (
        replace(mf, fan=None, mpwr=None, ambiguous=None, down=None, quiet=None, tgt=None) == m
        and len(wire.cobs_decode(full[:-1])) - len(wire.cobs_decode(raw[:-1]))
        == wirefan.TAIL.size + wirempwr.TAIL.size + len(wirehealth.amb_tail((None,) * 6, STEWART)) + 16 + 7 + 12
    )  # (additive: the same fields, the fan's 7 bytes, the motor's 7, the ambiguity's 13, the downlink's 16, the host silences' 7 and the TARGET drops' 12 more (#1158))


def test_health_of_the_layout_before_the_motor_supply_decodes_with_no_motor_and_the_motor_tail_is_the_only_difference():
    f, raw = _golden("health_nomotor")
    (m,) = wire.Decoder(STEWART).feed(raw)
    assert m.mpwr is None and m.fan == wire.FanState(**f["fan"])
    _, full = _golden("health")
    (mf,) = wire.Decoder(STEWART).feed(full)
    assert (
        replace(mf, mpwr=None, ambiguous=None, down=None, quiet=None, tgt=None) == m
    )  # (additive: the same fields, the motor tail's 7 bytes, the ambiguity's 13, the downlink's 16, the host silences' 7 and the TARGET drops' 12 more (#1158))
    assert (
        len(wire.cobs_decode(full[:-1])) - len(wire.cobs_decode(raw[:-1]))
        == wirempwr.TAIL.size + len(wirehealth.amb_tail((None,) * 6, STEWART)) + 16 + 7 + 12
    )
    assert mf.mpwr == wire.MpwrState(False, 4000000000, 2500)


def test_the_motor_supply_frames_decode_field_by_field_and_refuse_a_level_the_firmware_would():
    (c,) = wire.Decoder(STEWART).feed(_golden("mpwr")[1])
    assert (c.seq, c.level) == (21, MPWR_ON)
    (off,) = wire.Decoder(STEWART).feed(_golden("mpwr_off")[1])
    assert (off.seq, off.level) == (22, MPWR_OFF)
    (q,) = wire.Decoder(STEWART).feed(_golden("mpwr_query")[1])
    assert q.level == MPWR_QUERY == 0xFF
    (s,) = wire.Decoder(STEWART).feed(_golden("mpwrstate")[1])
    assert (s.seq, s.on, s.ms, s.dwell_ms) == (21, True, 1500, 0)
    (o,) = wire.Decoder(STEWART).feed(_golden("mpwrstate_off")[1])
    assert (o.seq, o.on, o.ms, o.dwell_ms) == (22, False, 4294967295, 2500)
    for bad in (wire.MpwrCmd(1, 2), wire.MpwrCmd(1, 0xFE)):
        with pytest.raises(wire.WireError):
            wire.encode(bad, STEWART)


def test_the_fan_frames_decode_field_by_field_and_refuse_a_level_the_firmware_would():
    f, raw = _golden("fan")
    (m,) = wire.Decoder(STEWART).feed(raw)
    assert (m.seq, m.level) == (f["seq"], f["level"])
    (q,) = wire.Decoder(STEWART).feed(_golden("fan_query")[1])
    assert q.level == FAN_QUERY
    (st,) = wire.Decoder(STEWART).feed(_golden("fanstate")[1])
    assert (st.seq, st.level, st.pm, st.duty, st.kick) == (13, 500, 145, 160, True)
    for bad in (
        wire.FanCmd(1, 1001),
        wire.FanCmd(1, 65534),
        wire.FanState(1001, 0, 0, False),
        wire.FanState(0, 1001, 0, False),
        wire.FanState(0, 0, 1001, False),
    ):
        with pytest.raises(wire.WireError):
            wire.encode(bad, STEWART)
    for body in (
        b"\x01\x00\xe9\x03",
        b"\x01\x00\xfe\xff",
        b"\x01\x00\x00",
    ):  # a level 1001, 65534, a short body: not frames
        dec = wire.Decoder(STEWART)
        assert dec.feed(wire.frame(wire.T_FAN, body)) == [] and dec.bad == 1
    dec = wire.Decoder(STEWART)
    assert (
        dec.feed(wire.frame(wire.T_FANST, b"\x01\x00" + bytes([0, 0, 0, 0, 0, 0, 2]))) == [] and dec.bad == 1
    )  # kick 2


def test_origin_decodes_field_by_field_to_the_golden_fields():
    f, raw = _golden("origin")
    (m,) = wire.Decoder(STEWART).feed(raw)
    assert m.seq == f["seq"] and m.turns == tuple(f["turns"])


def test_a_value_the_format_cannot_hold_is_a_wire_error_never_an_overflow():
    with pytest.raises(wire.WireError):
        wire.encode(
            wire.StatusMsg(
                1, Status(np.zeros(6), np.full(6, 1e300), "on", ("on",) * 6, None, False, 0.0, 0.0), 0, 0, 0, 0, 0x3F
            ),
            STEWART,
        )  # float32 overflow
    with pytest.raises(wire.WireError):
        wire.encode(wire.Target(1e300, np.zeros(6)), STEWART)  # int64 µs overflow
    with pytest.raises(wire.WireError):
        wire.encode(wire.Target(1.0, np.array([0, 0, 0, 0, 0, math.nan])), STEWART)  # never a NaN down to a drive
    with pytest.raises(wire.WireError):
        wire.encode(wire.Target(1.0, np.array([0, 0, 0, 0, math.inf, 0])), STEWART)
    with pytest.raises(wire.WireError):
        wire.encode(wire.Target(1.0, np.zeros(5)), STEWART)


def test_qok_names_the_legs_whose_angle_is_not_a_pose_and_reboot_carries_its_leg():
    assert wire.StatusMsg(
        1, Status(np.zeros(6), np.zeros(6), "off", ("off",) * 6, None, False, 0.0, 0.0), 0, 0, 0, 0, qok=0x2F
    ).bad_legs == [4]
    assert (
        wire.StatusMsg(
            1, Status(np.zeros(6), np.zeros(6), "off", ("off",) * 6, None, False, 0.0, 0.0), 0, 0, 0, 0, 0x3F
        ).bad_legs
        == []
    )
    for bad in (wire.PowerCmd(1, "reboot"), wire.PowerCmd(1, "reboot", 6), wire.PowerCmd(1, "stop", 2)):
        with pytest.raises(wire.WireError):
            wire.encode(bad, STEWART)
    good = wire.encode(wire.PowerCmd(5, "reboot", 5), STEWART)
    assert wire.Decoder(STEWART).feed(good) == [wire.PowerCmd(5, "reboot", 5)]
    body = wire.cobs_decode(good[:-1])[
        :-2
    ]  # a reboot with no leg, a leg past 5, a stop with a trailing byte: not frames
    for payload in (
        body[:-1],
        body[:-1] + b"\x06",
        wire.cobs_decode(wire.encode(wire.PowerCmd(5, "stop"), STEWART)[:-1])[:-2] + b"\x00",
    ):
        raw = wire.frame(payload[0], payload[1:])
        dec = wire.Decoder(STEWART)
        assert dec.feed(raw) == [] and dec.bad == 1
