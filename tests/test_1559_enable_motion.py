"""#1559: the zeros gate MOTION, never Enable. Enable with the zeros doubted reaches the daemon and the machine holds where its cranks are; a
motion is refused with the named fix (a still of the board or the stickers); a whole-turn doubt lifted at rest admits motion; an injected doubt
still refuses motion. Mutants: the zeros gate back on Enable (host/rtclient/machine.py power), the gate dropped from motion (host/cal/zerogate.py gate)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from host.cal import zerogate
from host.link.calmodel import Calib
from host.rtclient import machine as rtmachine
from host.rtclient.env import Binary
from host.rtclient.machine import RtMachine
from host.rules import zeros
from tests.livestub import live_stub, session_stub
from tests.manualclock import ManualClock

DOUBT = "re-zeroed legs [4]: a camera still must verify them"


class _Recording(RtMachine):
    sent: list[tuple[str, dict[str, Any] | None]]

    """The rtcore machine with its RPC recorded instead of sent: `sent` is every (cmd, params) the machine would have sent, in order."""

    def _call_rpc(self, cmd: str, params: dict[str, Any] | None = None) -> str:
        self.sent.append((cmd, params))
        return "ok"


def _doubted():
    cal = Calib(legmap=(0, 1, 2, 3, 4, 5), sign=(1,) * 6, turns=(0,) * 6, zero=(0.0,) * 6)
    m = _Recording("/dev/null", cal, Binary("env", Path("sp2-daemon"), present=False), clock=ManualClock())
    m.sent = []
    m.zeros_unverified = zeros.Zeros(zeros.DOUBTED, reason="re-zeroed legs [4]", legs=(4,)).refusal()
    m.zeros_injected = None
    m.turns_proven = False
    return m


def _live(m):
    return live_stub(session=session_stub(machine=m))


def test_enable_with_zeros_doubted_reaches_the_daemon_and_is_not_refused_for_the_zeros(monkeypatch):
    m = _doubted()
    monkeypatch.setattr(rtmachine, "enable_held_refusal", lambda qok, owed: None)
    sent = m.sent
    m.power("enable")  # no ValueError: the zeros do not refuse Enable
    assert sent == [("power", {"action": "enable"})]


def test_enable_with_an_injected_doubt_is_not_refused_for_the_zeros_either(monkeypatch):
    m = _doubted()
    m.zeros_injected = "injected: test"
    monkeypatch.setattr(rtmachine, "enable_held_refusal", lambda qok, owed: None)
    sent = m.sent
    m.power("enable")
    assert sent == [("power", {"action": "enable"})]


def test_a_motion_is_refused_with_the_named_fix_while_the_zeros_are_doubted():
    why = zerogate.gate(_live(_doubted()))
    assert why is not None
    assert "motion refused" in why and "the board or the plate's stickers" in why


def test_a_whole_turn_doubt_lifted_at_rest_admits_motion_and_an_injected_doubt_still_refuses_it():
    m = _doubted()
    m.turns_proven = (
        True  # what a camera still at rest that puts every leg under SAFE_DEG leaves (host/calrun/zerocheck.py)
    )
    assert zerogate.gate(_live(m), "move_home") is None
    m.zeros_injected = "injected: test"
    assert zerogate.gate(_live(m), "move_home") is not None  # an injected doubt is lifted by calrun.zeros.clear alone


def test_the_remedy_names_a_still_and_no_board_placement():
    assert "place the board" not in zeros.REFUSAL and "board vision calibration" not in zeros.REMEDIES[zeros.DOUBT][0]
    assert zeros.REMEDIES[zeros.DOUBT][0].startswith("a camera still of the board or the plate's stickers")


def test_a_turn_doubt_hold_lets_enable_hold_in_place_and_refuses_the_first_move(monkeypatch):
    """#1559 (lastpose turn_doubt): the keeper's whole-turn hold does not refuse Enable. Enable commands only `power enable` (the machine holds
    where the encoders read); the first move is refused by the motion gate while the hold stands. Mutant: the Enable refusal back for turn_doubt
    (host/machine/machine.py check_enable)."""
    m = _doubted()
    m.hold_enable = "turn_doubt: guard trip (drive): confirm the landing, or calibrate"
    monkeypatch.setattr(rtmachine, "enable_held_refusal", lambda qok, owed: None)
    sent = m.sent
    m.power("enable")
    assert sent == [("power", {"action": "enable"})]  # Enable commands no motion
    why = zerogate.drive_gate(_live(m), action="move")
    assert why is not None and why.startswith("turn_doubt")


def test_another_hold_still_refuses_enable(monkeypatch):
    """Only the motion-only holds (MOTION_ONLY_HOLDS) lose their Enable refusal: a calibration write in doubt still refuses Enable."""
    m = _doubted()
    m.hold_enable = "cal_pending: rezero 7 outcome unknown"
    monkeypatch.setattr(rtmachine, "enable_held_refusal", lambda qok, owed: None)
    sent = m.sent
    import pytest

    from host.machine.machine import EnableHeld

    with pytest.raises(EnableHeld):
        m.power("enable")
    assert sent == []
