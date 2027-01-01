"""#984: `power enable` sent from a fault (#953). The frames keep saying that fault until the machine answers, so the client's wait (host/client/powerwait.py)
is over on `on`, on another fault, or when the hub's count of processed Enables (host/rtclient/machine.py enables_acked) has risen: with the count a
fault of the same text is a new fault, said as a refusal, and a slow Enable that has not been processed yet is never taken for a refusal, however long it takes."""

from __future__ import annotations

from host.session.policy import new_lease
import time
from typing import cast

import pytest


from host.base.fwcfg import const
from hwc.serve.refused import Refused
from host.client.api import Client
from host.rules.opening import Opening
from host.served import reallive
from host.session import machsel
from host.session.policy import REAL_POLICY
from tests import built
from tests.waiting import first_value
from tests.emufix import SCALE

FAULT = "injected: a test fault"


def frame(state: str, fault: str | None, acked: int | None = 5) -> dict:
    link = None if acked is None else {"enables_acked": acked}
    return {"t": 1.0, "power_can": {"enable": None}, "host": {"power": {"state": state, "fault": fault}, "link": link}}


class Hub:
    """A client whose frames are `later` (in order) after the command: `until` is asked on the frame the Enable was sent on, then on each later one, as the client's wait does."""

    who = None

    def __init__(self, later: list[dict], start: dict | None = None):
        self._frame, self.later, self.asked = start or frame("fault", FAULT), later, []
        self.waits = 0.0

    def wait_for(self, pred, timeout=20.0):
        return pred(self._frame)

    def command(self, msg, until=None, timeout=5.0):
        assert until is not None
        self.waits = timeout
        self.asked.append(until())  # (the frame the Enable was sent on)
        for f in self.later:
            self._frame = f
            self.asked.append(until())
            if self.asked[-1]:
                return
        raise TimeoutError(f"{msg} did not take effect within {timeout:g} s")


def enable(later: list[dict], start: dict | None = None) -> Hub:
    hub = Hub(later, start)
    Client.power(cast(Client, hub), "enable")
    return hub


def test_an_enable_from_a_fault_is_over_when_the_machine_is_on_not_on_the_fault_it_left():
    hub = enable([frame("fault", FAULT), frame("fault", FAULT), frame("on", None, acked=6)])
    assert hub.asked == [False, False, False, True]


def test_an_enable_is_waited_for_as_long_as_the_board_may_take():
    """Every check stroke may last its time limit (firmware/g474/core/fw_prove.c), and one more is made for each leg enabled again."""
    hub = enable([frame("on", None)], start=frame("off", None))
    assert hub.waits >= (1 + const("PROVE_TRIES")) * const("PROVE_CAP")


def test_an_enable_from_a_fault_that_faults_by_another_cause_is_refused_at_once_with_it():
    with pytest.raises(Refused, match="drive 3 stalled"):
        enable([frame("fault", "drive 3 stalled", acked=6)])


def test_an_enable_that_faults_again_with_the_same_text_is_refused_once_the_count_says_it_was_processed_not_timed_out():
    hub = Hub([frame("fault", FAULT), frame("fault", FAULT), frame("fault", FAULT, acked=6)])
    with pytest.raises(Refused, match=FAULT):
        Client.power(cast(Client, hub), "enable")
    assert hub.asked == [False, False, False, True]


@pytest.mark.parametrize(
    ("left", "then"), [(FAULT, None), (None, FAULT)], ids=["the text goes first", "the text comes late"]
)
def test_a_fault_whose_text_is_not_there_is_not_another_fault(left: str | None, then: str | None):
    """The daemon tells a fault's text apart from the state (its `board_fault` event), so on some frames the machine is in a fault without one."""
    hub = enable([frame("fault", then), frame("on", None, acked=6)], start=frame("fault", left))
    assert hub.asked == [False, False, True]


def test_a_slow_enable_is_never_taken_for_a_refusal_however_many_frames_say_the_old_fault():
    """Not a time bound: 10 000 frames (minutes of them) of the same fault and the same count, then the machine is on."""
    hub = enable([frame("fault", FAULT)] * 10_000 + [frame("on", None, acked=6)])
    assert not any(hub.asked[:-1]) and hub.asked[-1]


def test_a_hub_that_does_not_count_answers_on_on_or_on_another_fault_only():
    old = frame("fault", FAULT, acked=None)
    assert enable([old, frame("on", None, acked=None)], start=old).asked == [False, False, True]
    with pytest.raises(Refused, match="drive 3 stalled"):
        enable([old, frame("fault", "drive 3 stalled", acked=None)], start=old)


def test_an_enable_on_the_emulator_after_an_injected_fault_is_reported_as_done():
    """The live emulated session (frames as the hub tells them): inject, then the client's Enable says nothing but ok, the machine is on again, and the hub's count rose."""
    built.fresh_delivery()
    out: list = []
    lease = new_lease(REAL_POLICY)
    live = reallive.build(
        machsel.parse("emu"),
        Opening(SCALE, camera="emu", powered=True),
        out.append,
        lease,
    )
    live.start()
    live.gate.watch(True)
    try:
        lease.take(7, {"type": "claim"})

        def last() -> dict | None:
            return next((m for m in reversed(list(out)) if m.get("type") == "frame"), None)

        def power() -> dict:
            f = last()
            return {} if f is None else f["host"]["power"]

        class Emu:
            who = None

            @property
            def _frame(self):
                return last()

            def wait_for(self, pred, timeout=20.0):
                return first_value(
                    lambda: True if (f := self._frame) is not None and pred(f) else None, timeout, "a frame"
                )

            def command(self, msg, until=None, timeout=5.0):
                assert live.command(msg, 7) is True
                if until is not None:
                    first_value(lambda: True if until() else None, timeout, "the command's effect")

        assert (
            live.command({"type": "power", "action": "enable"}, 7) is True
        )  # (the cold machine comes on: not what is tested)
        first_value(lambda: True if power().get("state") == "on" else None, 90.0, "the drives on")
        time.sleep(1.0)  # (at rest)
        assert live.command({"type": "power", "action": "inject"}, 7) is True
        first_value(lambda: True if power().get("state") == "fault" else None, 20.0, "the injected fault")
        before = (last() or {})["host"]["link"]["enables_acked"]
        Client.power(cast(Client, Emu()), "enable", timeout=20.0)  # (returns: no Refused, no timeout)
        now = last() or {}
        assert (
            power().get("state") == "on"
            and power().get("fault") is None
            and now["host"]["link"]["enables_acked"] > before
        )
    finally:
        live.stop()


def test_a_stop_is_answered_by_stopped_or_by_nothing_left_to_stop():
    """A Stop the hub took on a machine with nothing driven (released, or the motor supply off) is over at once: the board refuses it there and
    the state never becomes `stopped`; it used to wait out its whole timeout (30 s) and say the board did not stop. A driven or faulted machine
    still waits for `stopped`. Mutant: only `stopped` answers (the supply-off frame waits)."""
    from host.client.powerwait import stop_answered

    assert stop_answered(frame("stopped", None))
    assert stop_answered(frame("off", None))
    assert stop_answered({**frame("fault", "motor power off (the host)"), "motor_supply": "off"})
    assert not stop_answered({**frame("on", None), "motor_supply": "on"})
    assert not stop_answered({**frame("fault", FAULT), "motor_supply": "on"})
