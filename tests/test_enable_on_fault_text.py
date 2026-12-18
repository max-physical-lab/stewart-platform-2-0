"""`enable_on` (tests/realws.py) gives up with the machine's fault text, not only the word `fault` (#1448: a flake whose text was lost)."""

import asyncio
from types import SimpleNamespace

import pytest

from tests.livestub import live_stub
from tests.realws import enable_on


class _Session:
    def __init__(self, state: str, fault: str | None):
        self._st = SimpleNamespace(state=state, fault=fault)

    def status(self):
        return self._st


def _give_up(state: str, fault: str | None) -> str:
    live = live_stub(session=_Session(state, fault))
    with pytest.raises(AssertionError) as e:
        asyncio.run(enable_on(None, live, timeout=0.0))
    return str(e.value)


def test_a_fault_is_given_up_with_its_text():
    why = _give_up("fault", "TARGET: leg 0 crank acceleration 6080 deg/s^2 > 5000 deg/s^2")
    assert "it is fault: TARGET: leg 0 crank acceleration 6080 deg/s^2" in why


def test_a_state_that_is_not_a_fault_is_given_up_with_the_state_only():
    assert _give_up("off", None).endswith("(it is off)")
