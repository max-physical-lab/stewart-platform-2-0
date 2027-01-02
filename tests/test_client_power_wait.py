"""The platform's `power enable` wait: as long as the G474's check strokes may take, and ok on the emulator after an injected fault. The wait's
own logic is hwc.client's, tested there."""

from __future__ import annotations

from host.session.policy import new_lease
import time
from typing import cast


from host.base.machines import const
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
    power_wait = Client.power_wait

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


def test_an_enable_is_waited_for_as_long_as_the_board_may_take():
    """Every check stroke may last its time limit (firmware/g474/core/fw_prove.c), and one more is made for each leg enabled again."""
    hub = enable([frame("on", None)], start=frame("off", None))
    assert hub.waits >= (1 + const("PROVE_TRIES")) * const("PROVE_CAP")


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
            power_wait = Client.power_wait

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
