"""The ESP32-C3 tunnel on the host side (host/machine/espaux.py): an answer is the lines after our write, ended by a quiet spell or `wait`;
lines the G474's USB lost show as a gap in its AUXLINE count; and the emulated G474, which has no ESP, refuses through the whole path."""

import threading
from collections import deque
from typing import Any, cast

import numpy as np
import pytest

from host.link import wire
from host.machine.machine import AuxLink
from host.base.linkvocab import aux_lost
from host.clock.latency import LatencyMeter
from host.clock.registry import Clocks
from host.machine import espaux
from host.rtclient.machine import RtMachine
from tests.emufix import cold_fixture
from tests.rtstub import AuxRtMachine


class _Clock:
    def __init__(self, t: float):
        self.t = t

    def now(self) -> float:
        return self.t

    def wall(self, s: float) -> float:
        return s


class _Link:
    """What espaux reads of a AuxLink: the lines, their condition, the clock."""

    def __init__(self, lines, now: float):
        self.cond = threading.Condition()
        self.aux_rx = deque(lines)
        self.clock = _Clock(now)


def _link(lines, now: float = 100.0) -> AuxLink:
    return cast(AuxLink, _Link(lines, now))


def test_an_answer_is_the_lines_from_our_write_until_a_quiet_spell():
    lines = [(99.0, wire.AuxLine(1, "old")), (100.001, wire.AuxLine(2, "pong 5")), (100.002, wire.AuxLine(3, "more"))]
    link = _link(lines, 100.002 + espaux.QUIET)  # (now: the quiet spell has passed)
    got = espaux.listen(link, 100.0, 0.5)
    assert [x["text"] for x in got] == ["pong 5", "more"] and got[0]["t"] == 0.001


def test_with_no_line_it_listens_until_wait():
    link = _link([], 100.5)
    assert espaux.listen(link, 100.0, 0.5) == []


def test_recent_lines_are_the_last_n_oldest_first():
    link = _link([(t, wire.AuxLine(i, f"l{i}")) for i, t in enumerate((97.0, 98.0, 99.5))])
    got = espaux.recent(link, 2)
    assert [(x["text"], x["age"]) for x in got] == [("l1", 2.0), ("l2", 0.5)] and espaux.recent(link, 0) == []


def test_a_gap_in_the_g474s_line_count_is_counted_lost_and_a_restart_is_not():
    prev, lost = None, 0
    for seq in (
        5,
        6,
        9,
        0,
        0xFFFF,
        1,
    ):  # 7 and 8 lost; 0 and 0xFFFF go back (a restart); 0xFFFF -> 1 wraps past 0, one lost
        lost += aux_lost(prev, seq)
        prev = seq
    assert lost == 3


@pytest.mark.parametrize("text", ["", "a$b", "x" * (wire.AUX_TEXT + 1)])
def test_a_line_that_is_not_one_is_refused_before_anything_is_sent(text):
    with pytest.raises(ValueError, match="printable ASCII"):
        espaux.send(None, text, 0.5)  # type: ignore[arg-type]  (refused before the link is touched)


def test_an_imu_stream_above_what_the_g474_carries_is_refused_before_anything_is_sent():
    """#333: at 1 kHz the G474's CAN delivery degraded (tx_refused x5-9); the host asks no more than IMU_RATE_MAX."""
    with pytest.raises(ValueError, match="#333"):
        espaux.send(None, f"imu {espaux.IMU_RATE_MAX + 1}", 0.5)  # type: ignore[arg-type]  (refused before the link is touched)
    with pytest.raises(AttributeError):  # (at the cap it goes on to the link: None here)
        espaux.send(None, f"imu {espaux.IMU_RATE_MAX}", 0.5)  # type: ignore[arg-type]  (a link the cap is reached before)


emu = cold_fixture("emu")


def test_the_emulated_esp_answers_through_the_whole_path(emu):
    """host/emu/espwire.py behind the firmware's own AUX tunnel: a line goes down, its answer comes up, the machine unchanged."""
    got = emu.machine.esp("ping", 0.2)
    said = [ln["text"] for ln in got["lines"] if not ln["text"].startswith(("ESP,", "imu "))]  # (the stream runs)
    assert [x.split()[0] for x in said][:1] == ["pong"], got
    got = emu.machine.esp("imu cfg 1 1 3", 0.2)["lines"]
    assert "ok imu accel=4g gyro=500dps dlpf=3" in [ln["text"] for ln in got]
    assert emu.machine.status().state in ("off", "stopped", "booting", "fault")  # (the lines changed nothing)


def test_the_sim_plate_imu_gravity_matches_the_reads_as_the_bench_does(emu):
    """The IMU's gravity (the emulated plate's) fits the vertical of the FK of the reads: the same residue the tilt watch judges."""
    from host.calrun import tiltwatch
    from host.cal import imucal
    from host.sense import imumount as IM

    st = emu.machine.status()
    q = np.asarray(st.q, float) + emu.calib.zero_error
    v = imucal.plate_vertical(emu.host.ik, np.array([0.0, 0.0, 1.0]), q)
    texts, _ = tiltwatch.read_texts(emu.machine)
    f = np.mean([s[0] for s in (IM.parse(t, IM.RANGE) for t in texts) if s is not None], axis=0)
    assert v @ IM.sensor_axes() @ (f / np.linalg.norm(f)) > np.cos(np.radians(1.0))


class _Rows:
    """The hub log's `add`, kept: (kind, fields) in order."""

    def __init__(self):
        self.rows: list = []

    def add(self, kind, **kw):
        self.rows.append((kind, kw))


def test_rtmachine_esp_carries_the_line_through_the_daemon_and_logs_each_send():
    """The `esp` verb on RtMachine (host/rtclient/auxlink.py `DaemonAuxLink`): the line goes to sp2-daemon's `aux` RPC, the ESP's answer comes
    back on the AUX facade, and the hub log records every send as `esp`, a refused one with the daemon's words (log:esp,
    rtcore migration, in git history). The daemon is stood in for at its RPC (tests/rtstub.py AuxRtMachine): the RPC itself is
    tests/test_rtclient_e2e.py's."""
    log = _Rows()

    said: list[str] = []

    def answer(text: str) -> None:
        said.append(text)
        if text == "nope":
            raise ValueError("no ESP link on this machine")  # (the daemon's refusal)
        m.link.feed(m.clock.now(), len(said), "pong 123")

    m: RtMachine = AuxRtMachine(answer, log=cast(Any, log))
    m.hear(LatencyMeter(Clocks(0.01, 1.0)))  # (asks for the ranges: the daemon's own ask may be answered before this)
    got = m.esp("ping", 0.1)
    assert m.sent == [("aux", {"text": "imu cfg 1 1 3"}), ("aux", {"text": "ping"})]
    assert [x["text"] for x in got["lines"]] == ["pong 123"] and got["lost"] == 0
    with pytest.raises(ValueError, match="no ESP link"):  # (the daemon carries the G474's words)
        m.esp("nope", 0.0)
    assert log.rows == [
        ("esp", {"text": "ping", "ok": True}),
        ("esp", {"text": "nope", "ok": False, "why": "esp: no ESP link on this machine"}),
    ]
