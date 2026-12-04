"""The ESP32-C3 tunnel on the host side (host/machine/realesp.py): an answer is the lines after our write, ended by a quiet spell or `wait`;
lines the G474's USB lost show as a gap in its AUXLINE count; and the emulated G474, which has no ESP, refuses through the whole path."""

import os
import threading
from collections import deque
from typing import cast

import pytest

from host.link import wire
from host.link.linkcore import LinkCore
from host.machine import realesp
from host.served.realsession import Session
from host.session import machsel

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
    got = realesp._listen(link, 100.0, 0.5)
    assert [x["text"] for x in got] == ["pong 5", "more"] and got[0]["t"] == 0.001


def test_with_no_line_it_listens_until_wait():
    link = _link([], 100.5)
    assert realesp._listen(link, 100.0, 0.5) == []


def test_recent_lines_are_the_last_n_oldest_first():
    link = _link([(t, wire.AuxLine(i, f"l{i}")) for i, t in enumerate((97.0, 98.0, 99.5))])
    got = realesp.recent(link, 2)
    assert [(x["text"], x["age"]) for x in got] == [("l1", 2.0), ("l2", 0.5)] and realesp.recent(link, 0) == []


def test_a_gap_in_the_g474s_line_count_is_counted_lost_and_a_restart_is_not():
    core = LinkCore.__new__(LinkCore)  # (only what _on reads for an AUXLINE)
    core.lock = threading.Lock()
    core.cond = threading.Condition(core.lock)
    core.aux_rx, core.aux_seq, core.stats = deque(), None, {}
    for seq in (5, 6, 9, 0):  # 7 and 8 lost; 0: the G474 restarted
        core._on(wire.AuxLine(seq, "x"), 1.0)
    assert core.stats == {"aux_lost": 2} and len(core.aux_rx) == 4


@pytest.mark.parametrize("text", ["", "a$b", "x" * (wire.AUX_TEXT + 1)])
def test_a_line_that_is_not_one_is_refused_before_anything_is_sent(text):
    with pytest.raises(ValueError, match="printable ASCII"):
        realesp.send(None, text, 0.5)  # type: ignore[arg-type]  (refused before the link is touched)


@pytest.fixture(scope="module")
def emu():
    s = Session.open(machsel.parse("emu"), scale=SCALE, prepare=False)
    yield s
    s.close()


def test_the_emulated_g474_has_no_esp_and_says_so_through_the_whole_path(emu):
    with pytest.raises(ValueError, match="no ESP link on this machine"):
        emu.machine.esp("ping", 0.1)
    assert emu.machine.esp_lines() == []
    assert emu.machine.status().state in ("off", "stopped", "booting", "fault")  # (the refused line changed nothing)
