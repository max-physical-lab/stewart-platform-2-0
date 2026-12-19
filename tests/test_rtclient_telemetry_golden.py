"""The telemetry payload both codecs are held to (#1331): host/rtclient/protocol.py decodes tests/fixtures/ipc_telemetry.json into the
fields it names, the same bytes rtcore's TelemetrySnapshot writes for them (rtcore/crates/sp2-daemon/tests/telemetry_golden.rs). The board's
clock (each drive's read time, its now and off, #1327) comes before each leg's relabel count (#1507), the last field: a layout change on
either side fails one of the two."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from host.rtclient.protocol import (
    BOARD_STATES,
    DRIVE_STATES,
    MACHINE_STATES,
    MODE_KINDS,
    PROTOCOL,
    TELEMETRY_BYTES,
    decode_telemetry,
)

GOLDEN = json.loads((Path(__file__).parent / "fixtures" / "ipc_telemetry.json").read_text())


def test_the_host_decodes_the_golden_telemetry_with_the_boards_config_crc():
    payload, f = bytes.fromhex(GOLDEN["hex"]), GOLDEN["fields"]
    assert len(payload) == TELEMETRY_BYTES == 312
    t = decode_telemetry(payload)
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


def test_a_telemetry_payload_of_the_old_layout_is_refused_and_never_read_as_the_new():
    """A daemon that speaks sp2.rt/3 (288 bytes, no relabel counts) is already refused by its ping reply when the host opens
    (tests/test_rtclient_health.py); the length check is the second line: the old frame is no prefix of the new."""
    payload = bytes.fromhex(GOLDEN["hex"])
    with pytest.raises(ValueError, match=r"length 288 != 312 \(sp2\.rt/4\)"):
        decode_telemetry(payload[:-24])
    with pytest.raises(ValueError, match=r"length 320 != 312"):
        decode_telemetry(payload + bytes(8))


def test_the_golden_names_the_protocol_the_host_speaks():
    """The Rust side asserts the same name against its `PROTOCOL` (telemetry_golden.rs): a layout change that forgets the version fails one."""
    assert PROTOCOL in GOLDEN["_"]
