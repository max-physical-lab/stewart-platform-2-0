"""tests/waiting.py Awake: a wait's budget is spent by awake wall time. A pause (a SIGSTOP of the whole tree, a starved process) between two looks
costs at most STEP; looks that come at their own pace cost what they took, so a system that does nothing still runs out (#411)."""

import asyncio

import pytest

from tests.waiting import STEP, Awake, patient


class Wall:
    """A wall clock the test moves."""

    def __init__(self) -> None:
        self.t = 100.0

    def __call__(self) -> float:
        return self.t


def test_a_pause_between_two_looks_costs_one_step_not_its_length():
    wall = Wall()
    clock = Awake(wall)
    wall.t += 0.25
    assert clock.now() == pytest.approx(0.25)
    wall.t += 32.0  # the memory watchdog stopped the tree
    assert clock.now() == pytest.approx(0.25 + STEP)


def test_looks_at_their_own_pace_spend_the_budget_in_full():
    wall = Wall()
    clock = Awake(wall)
    for _ in range(40):  # a hung system: nothing happens, a look every 0.25 s
        wall.t += 0.25
        clock.now()
    assert clock.now() == pytest.approx(10.0)


def test_patient_ends_on_the_awaited_thing_and_raises_when_it_never_comes():
    async def quick():
        await asyncio.sleep(0.01)
        return 7

    async def never():
        await asyncio.sleep(3600)

    async def go():
        assert await patient(quick(), 5.0) == 7
        with pytest.raises(TimeoutError):
            await patient(never(), 0.3)

    asyncio.run(go())
