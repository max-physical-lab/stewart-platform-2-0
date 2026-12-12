"""The ESP32-C3 tunnel on the host side (host/machine/realesp.py): an answer is the lines after our write, ended by a quiet spell or `wait`;
lines the G474's USB lost show as a gap in its AUXLINE count; and the emulated G474, which has no ESP, refuses through the whole path."""

import os
import threading
from collections import deque
from typing import cast

import numpy as np
import pytest

from host.link import wire
from host.link.linkcore import LinkCore
from host.link.wiremsg import aux_lost
from host.machine import realesp
from host.served.realsession import Session
from host.session import machsel
from tests.emufix import powered

SCALE = float(os.environ.get("SP2_EMU_SCALE", "0.25"))


class _Clock:
    def __init__(self, t: float):
        self.t = t

    def now(self) -> float:
        return self.t

    def wall(self, s: float) -> float:
        return s


class _Link:
    """What realesp reads of a LinkCore: the lines, their condition, the clock."""

    def __init__(self, lines, now: float):
        self.cond = threading.Condition()
        self.aux_rx = deque(lines)
        self.clock = _Clock(now)


def _link(lines, now: float = 100.0) -> LinkCore:
    return cast(LinkCore, _Link(lines, now))


def test_an_answer_is_the_lines_from_our_write_until_a_quiet_spell():
    lines = [(99.0, wire.AuxLine(1, "old")), (100.001, wire.AuxLine(2, "pong 5")), (100.002, wire.AuxLine(3, "more"))]
    link = _link(lines, 100.002 + realesp.QUIET)  # (now: the quiet spell has passed)
    got = realesp.listen(link, 100.0, 0.5)
    assert [x["text"] for x in got] == ["pong 5", "more"] and got[0]["t"] == 0.001


def test_with_no_line_it_listens_until_wait():
    link = _link([], 100.5)
    assert realesp.listen(link, 100.0, 0.5) == []


def test_recent_lines_are_the_last_n_oldest_first():
    link = _link([(t, wire.AuxLine(i, f"l{i}")) for i, t in enumerate((97.0, 98.0, 99.5))])
    got = realesp.recent(link, 2)
    assert [(x["text"], x["age"]) for x in got] == [("l1", 2.0), ("l2", 0.5)] and realesp.recent(link, 0) == []


def test_a_gap_in_the_g474s_line_count_is_counted_lost_and_a_restart_is_not():
    prev, lost = None, 0
    for seq in (5, 6, 9, 0, 0xFFFF, 1):  # 7 and 8 lost; 0 and 0xFFFF go back (a restart); 0xFFFF -> 1 wraps past 0, one lost
        lost += aux_lost(prev, seq)
        prev = seq
    assert lost == 3


@pytest.mark.parametrize("text", ["", "a$b", "x" * (wire.AUX_TEXT + 1)])
def test_a_line_that_is_not_one_is_refused_before_anything_is_sent(text):
    with pytest.raises(ValueError, match="printable ASCII"):
        realesp.send(None, text, 0.5)  # type: ignore[arg-type]  (refused before the link is touched)


def test_an_imu_stream_above_what_the_g474_carries_is_refused_before_anything_is_sent():
    """#333: at 1 kHz the G474's CAN delivery degraded (tx_refused x5-9); the host asks no more than IMU_RATE_MAX."""
    with pytest.raises(ValueError, match="#333"):
        realesp.send(None, f"imu {realesp.IMU_RATE_MAX + 1}", 0.5)  # type: ignore[arg-type]  (refused before the link is touched)
    with pytest.raises(AttributeError):  # (at the cap it goes on to the link: None here)
        realesp.send(None, f"imu {realesp.IMU_RATE_MAX}", 0.5)  # type: ignore[arg-type]  (a link the cap is reached before)


@pytest.fixture(scope="module")
def emu():
    s = Session.open(machsel.parse("emu"), scale=SCALE, prepare=False, emu=powered({}))
    yield s
    s.close()


def test_the_emulated_esp_answers_through_the_whole_path(emu):
    """host/emu/espwire.py behind the firmware's own AUX tunnel: a line goes down, its answer comes up, the machine unchanged."""
    got = emu.machine.esp("ping", 0.2)
    assert [ln["text"].split()[0] for ln in got["lines"] if not ln["text"].startswith("ESP,")][:1] == ["pong"], got
    assert emu.machine.esp("imu cfg 1 1 3", 0.2)["lines"][0]["text"] == "ok imu accel=4g gyro=500dps dlpf=3"
    assert emu.machine.status().state in ("off", "stopped", "booting", "fault")  # (the lines changed nothing)


def test_the_sim_plate_imu_resolves_a_leg_a_turn_off_as_the_bench_does(emu):
    """#311 in the sim: the IMU's gravity (the emulated plate's) and the reads, through imuturn's one judge, put back a whole turn."""
    from host.calrun import imuturn
    from host.link.calmodel import TURN
    from host.sense import imumount as IM

    st = emu.machine.status()
    q = np.asarray(st.q, float) + emu.calib.zero_error
    f = imuturn.gravity(emu.machine)
    off = q.copy()
    off[2] += TURN
    out, table = imuturn.choose(emu.host.ik, off, [2], IM.sensor_axes(), f)
    assert np.allclose(out, q) and table[0][0] < 1.0, table
