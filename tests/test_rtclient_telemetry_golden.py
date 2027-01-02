"""The telemetry payload both codecs are held to (#1331): host/rtclient/protocol.py decodes tests/fixtures/ipc_telemetry.json into the
fields it names, the same bytes rtcore's TelemetrySnapshot writes for them (rtcore/crates/sp2-daemon/tests/telemetry_golden.rs). The board's
clock (each drive's read time, its now and off, #1327) comes before each leg's relabel count (#1507), then the link's counters and the
engine's counts (#1325), the moving-gyro alarm (#1617), the age of the command the plate is following and the board's firmware id (#1860), the
last field: a layout change on either side fails one of the two."""

from __future__ import annotations

import json
import math
import re
import struct
from copy import replace
from pathlib import Path

import pytest

from host.link.calmodel import IDENTITY
from host.rtclient.protocol import (
    BOARD_STATES,
    DRIVE_STATES,
    ENGINE_COUNTS,
    GYRO_STATES,
    LINK_COUNTS,
    MACHINE_STATES,
    MODE_KINDS,
    PROTOCOL,
    telemetry_bytes,
    decode_tape_batch,
    decode_telemetry,
)
from tests.rtstub import rt_machine
from tests.test_rtclient_jumps import FrameFed
from host.base.machines import STEWART

GOLDEN = json.loads((Path(__file__).parent / "fixtures" / "ipc_telemetry.json").read_text())


def test_the_host_decodes_the_golden_telemetry_with_the_boards_config_crc():
    payload, f = bytes.fromhex(GOLDEN["hex"]), GOLDEN["fields"]
    assert len(payload) == telemetry_bytes(STEWART.n) == 476
    t = decode_telemetry(payload, STEWART.n)
    assert (t.t_s, t.state, t.board_state, t.mode_kind) == (
        f["t_s"],
        MACHINE_STATES[f["state"]],
        BOARD_STATES[f["board_state"]],
        MODE_KINDS[f["mode_kind"]],
    )
    assert (t.qok, t.flags, t.drives, t.back) == (f["qok"], f["flags"], (DRIVE_STATES[0],) * 6, None)
    assert (t.pose, t.q_cmd, t.q_read) == (tuple(f["pose"]), tuple(f["q_cmd"]), tuple(f["q_read"]))
    assert (t.theta_s, (t.jitter_p50_ms, t.jitter_p99_ms, t.jitter_max_ms)) == (f["theta_s"], tuple(f["jitter"]))
    assert (t.ticks, t.overruns, t.trips) == (f["ticks"], f["overruns"], f["trips"])
    assert t.cfg == f["cfg"] == 0x8A24F36D
    assert t.spacing_violations == f["spacing_violations"] == 3
    assert (t.t_read, t.board_now_s, t.board_off_s, t.link_s) == (
        tuple(f["t_read"]),
        f["board_now_s"],
        f["board_off_s"],
        f["link_s"],
    )
    assert t.relabels == tuple(f["relabels"]) == (1, 0, 2, 0, 0, 3)
    link = {k: v for k, v in f["link"].items() if k != "max_gap_s"} | {"max_gap": f["link"]["max_gap_s"]}
    assert t.link is not None and t.link == link and t.link["sent"] == 1001 and t.link["max_gap"] == 0.0625
    assert (
        t.engine
        == {
            k: f[k]
            for k in (
                "crank_shortfalls",
                "crank_unverified",
                "crank_budget_out",
                "abandons",
                "resynced",
                "tube_exits",
                "stream_expiries",
            )
        }
        == {
            "crank_shortfalls": 4,
            "crank_unverified": 5,
            "crank_budget_out": 6,
            "abandons": 3,
            "resynced": 2,
            "tube_exits": 7,
            "stream_expiries": 8,
        }
    )


def test_the_host_decodes_the_gyro_alarms_residual_and_state():
    t, f = decode_telemetry(bytes.fromhex(GOLDEN["hex"]), STEWART.n), GOLDEN["fields"]
    assert (
        (t.gyro_resid_deg, t.gyro_state)
        == (f["gyro_resid_deg"], GYRO_STATES[f["gyro_state"]])
        == (0.25, "blind: gyro gap")
    )


def test_the_host_decodes_the_age_of_the_command_the_plate_follows_and_that_its_stream_expired():
    """#1876: the flag's bit was sent and nothing on the host read it. No stream followed is no age (None), never an age of 0."""
    payload, f = bytes.fromhex(GOLDEN["hex"]), GOLDEN["fields"]
    t = decode_telemetry(payload, STEWART.n)
    assert (t.aim_age_ms, t.stream_expired) == (f["aim_age_ms"], True) == (62.5, True)
    none = decode_telemetry(payload[:-20] + struct.pack("<d", float("nan")) + payload[-12:], STEWART.n)
    assert none.aim_age_ms is None and not replace(none, flags=f["flags"] & ~8).stream_expired


def test_the_host_decodes_the_boards_firmware_id():
    assert decode_telemetry(bytes.fromhex(GOLDEN["hex"]), STEWART.n).fw == GOLDEN["fields"]["fw"] == 0x9902286B


def test_the_host_decodes_the_trim_drops():
    t, f = decode_telemetry(bytes.fromhex(GOLDEN["hex"]), STEWART.n), GOLDEN["fields"]
    assert t.trim_drops == f["trim_drops"] == 2


def test_a_telemetry_payload_of_the_old_layout_is_refused_and_never_read_as_the_new():
    """A daemon that speaks sp2.rt/18 (468 bytes, no trim drops) or sp2.rt/16 (464 bytes, no firmware id) or sp2.rt/15 (448 bytes, no command age) or sp2.rt/12 (432 bytes, no gyro alarm) or sp2.rt/6 (424 bytes, no ticks outside the tube) or sp2.rt/5 (416 bytes, no re-aimed holds) or sp2.rt/4 (312 bytes, no link or engine counts) is already refused
    by its ping reply when the host opens (tests/test_rtclient_health.py); the length check is the second line: an old frame is no prefix
    of the new."""
    payload = bytes.fromhex(GOLDEN["hex"])
    with pytest.raises(ValueError, match=rf"length 468 != 476 \({re.escape(PROTOCOL)}\)"):
        decode_telemetry(payload[:-8], STEWART.n)
    with pytest.raises(ValueError, match=r"length 464 != 476"):
        decode_telemetry(payload[:-12], STEWART.n)
    with pytest.raises(ValueError, match=r"length 448 != 476"):
        decode_telemetry(payload[:-28], STEWART.n)
    with pytest.raises(ValueError, match=r"length 312 != 476"):
        decode_telemetry(payload[:-164], STEWART.n)
    with pytest.raises(ValueError, match=r"length 484 != 476"):
        decode_telemetry(payload + bytes(8), STEWART.n)


def test_a_tape_sample_decodes_the_fields_of_its_tail() -> None:
    """Each drive's read time and the tick's link time (#1327), the setpoint (#1614) and the age of the command followed, as rtcore's
    protocol/tape.rs TapeSample writes them (NaN: no stream followed)."""
    t_read = (1.0, 1.5, 1.25, 1.75, 1.125, 1.875)
    pose = (1.125, 2.25, 3.5, 4.75, 5.0, 6.0)
    row = struct.pack("<d6f6fHBB13df", 9.0, *(0.0,) * 12, 7, 3, 0x3F, *t_read, 2.25, *pose, 62.5)
    (s, none) = decode_tape_batch(row + row[:-4] + struct.pack("<f", float("nan")), STEWART.n)
    assert (s.t_s, s.status_seq, s.board_state, s.qok, s.t_read, s.link_s) == (9.0, 7, 3, 0x3F, t_read, 2.25)
    assert s.pose == pose
    assert s.aim_age_ms == 62.5 and math.isnan(none.aim_age_ms)


def test_the_golden_names_the_protocol_the_host_speaks():
    """The Rust side asserts the same name against its `PROTOCOL` (telemetry_golden.rs): a layout change that forgets the version fails one."""
    # (the last version it names: the ones before are the layout's history)
    assert re.findall(r"sp2\.rt/\d+", GOLDEN["_"])[-1] == PROTOCOL


def test_the_stats_of_a_machine_with_no_telemetry_are_none_and_never_zero():
    """Before the daemon's first telemetry (and while none is held) its counts are not measured: None, so no reader takes them for a
    measured 0. The host's own facts (the link time, the log's health) are real and stay."""
    s = rt_machine(IDENTITY).stats
    counted = (
        "ticks",
        "overruns",
        "trips",
        "spacing_violations",
        "max_gap",
        *LINK_COUNTS,
        *ENGINE_COUNTS,
        "gyro_resid_deg",
        "gyro_state",
        "aim_age_ms",
        "stream_expired",
    )
    assert {k: s[k] for k in counted} == dict.fromkeys(counted)
    assert s["link_time_unknown"] is not None and s["untimed_ticks"] == 0


def test_the_stats_of_a_machine_with_telemetry_are_the_telemetry_counts():
    f = GOLDEN["fields"]
    s = FrameFed(decode_telemetry(bytes.fromhex(GOLDEN["hex"]), STEWART.n)).stats
    assert (s["ticks"], s["overruns"], s["trips"], s["spacing_violations"]) == (
        f["ticks"],
        f["overruns"],
        f["trips"],
        f["spacing_violations"],
    )
    assert s["jitter_max_ms"] == f["jitter"][2]
    assert s["sent"] == f["link"]["sent"] and s["max_gap"] == f["link"]["max_gap_s"]
    assert {k: s[k] for k in ENGINE_COUNTS} == {k: f[k] for k in ENGINE_COUNTS}
    assert (s["gyro_resid_deg"], s["gyro_state"]) == (0.25, "blind: gyro gap")
    assert (s["aim_age_ms"], s["stream_expired"]) == (62.5, True)


def test_target_gap_is_none_until_the_daemon_measures_its_tick_lateness():
    """jobdesk reads target_gap_ms as the host-load signal: a missing measurement is None (not measured), never 0.0 (not late)."""
    m = FrameFed(decode_telemetry(bytes.fromhex(GOLDEN["hex"]), STEWART.n))
    m.reader.frame = None
    assert m.link.target_gap_ms() is None
    m.reader.frame = decode_telemetry(bytes.fromhex(GOLDEN["hex"]), STEWART.n)
    assert m.link.target_gap_ms() == GOLDEN["fields"]["jitter"][2]
