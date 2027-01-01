"""sim.reset and sim.kind on the emulated machine (host/emu/emureset.py): a new emulator opened as the hub's opening says (host/rules/opening.py),
the ball and the power changed, the speed kept; the old session closed through demote (absent until the new one is adopted, held)."""

from host.session.policy import new_lease
import time
from types import SimpleNamespace

import pytest


from tests import built
from host.machine.absent import AbsentMachine
from host.emu import emureset
from host.session import machsel
from host.contract.verbtable import VERBS as verbs
from host.served import reallive
from host.rules.opening import Opening
from hw.ball import BENCH
from tests.livestub import live_stub
from tests.emufix import SCALE, dark_start


def _live(state="on", k=0.5):
    told = []
    live = live_stub(
        opening=Opening(0.25, "/tmp/x.log", "golf", False, "emu"),
        throw={"id": 1},
        session=SimpleNamespace(status=lambda: SimpleNamespace(state=state), clock=SimpleNamespace(k=k), machine=None),
    )
    live.demote = lambda why, first=None, cause="no_board": told.append((why, first))
    return live, told


def test_kind_opens_a_new_emulator_with_the_ball_booted_as_the_machine_was_at_the_pages_speed():
    live, told = _live("on")
    emureset.reopen(live, 1, {"type": "sim", "action": "kind", "kind": "pingpong"})
    assert live.opening == Opening(0.5, "/tmp/x.log", "pingpong", True, "emu") and live.throw is None
    assert len(told) == 1 and told[0][1] == 0.0 and "pingpong" in told[0][0]


def test_reset_is_power_cycled_cold_with_the_same_ball():
    live, told = _live("on")
    live.opening = Opening(0.25, None, "pingpong", True, "emu")
    emureset.reopen(live, 1, {"type": "sim", "action": "reset"})
    assert live.opening == Opening(0.5, None, "pingpong", False, "emu") and "cold" in told[0][0]


def test_an_unknown_ball_or_an_emulator_still_starting_is_refused_and_nothing_is_opened():
    live, told = _live()
    with pytest.raises(ValueError, match="ball 'bowling'"):
        emureset.reopen(live, 1, {"type": "sim", "action": "kind", "kind": "bowling"})
    live.session.machine = AbsentMachine("starting")
    with pytest.raises(ValueError, match="not up yet"):
        emureset.reopen(live, 1, {"type": "sim", "action": "reset"})
    assert told == [] and live.opening.ball == "golf"


def test_a_new_ball_comes_back_as_a_new_emulator_adopted_and_the_old_one_is_gone():
    """End to end on the emulator (lane n = 2): the hub goes absent saying why, the new emulator (pingpong) is adopted, the old process ended."""
    out: list = []
    built.fresh_delivery()
    with dark_start():
        live = reallive.build(
            machsel.parse("emu"),
            Opening(SCALE),
            out.append,
            new_lease(verbs.policy_for("emu")),
        )
    live.start()
    try:
        first = live.session.emulator
        assert first is not None and first.ball_kind == BENCH
        with dark_start():
            emureset.reopen(live, None, {"type": "sim", "action": "kind", "kind": "pingpong"})
            assert live.absent and "pingpong" in live.session.machine.why
            end = time.monotonic() + 120
            while live.absent and time.monotonic() < end:
                time.sleep(0.1)
        now = live.session.emulator
        assert not live.absent and now is not None and now is not first and now.ball_kind == "pingpong"
        assert (
            first.proc.poll() is not None and live.opening.ball == "pingpong" and not live.opening.booted
        )  # (cold: it was not on)
    finally:
        live.stop()
