"""Two faults at once on an emulated hub: the cold agent that follows `next` still gets back (#865, #866). The cells and the agent are
tests/test_fault_matrix_emu.py's; here two cells hurt the machine one after the other, then the first is mended.
"""

from __future__ import annotations

import asyncio

import pytest

from tests.realws import emu_server
from tests.test_fault_matrix_emu import CELLS, HURT_S, client, follow_next, healthy, inject, seen, settled

pytestmark = pytest.mark.slow

PAIRS = (  # (first, second): what used to leave the agent with a command refused every time, or with none
    ("g474_reboot", "trip"),
    ("supply_left_off", "turn_flip"),
    ("supply_left_off", "trip"),  # (the Enable that runs into the trip says so at once, #873)
)


@pytest.mark.parametrize("first,second", PAIRS)
def test_two_faults_at_once_leave_a_way_back(first: str, second: str) -> None:
    async def run() -> None:
        async with emu_server(scale=1.0) as (c, _hub, live):
            port = c.port
            assert port is not None
            clock = live.session.clock
            ready = await settled(port, clock, 60.0, lambda s: "power enable" in s["next"])
            s, ran = await follow_next(port, clock, ready)
            assert healthy(s), f"the fed machine did not come on: {seen(s)} after {ran}"
            await inject(live, port, CELLS[first][0])
            await asyncio.sleep(HURT_S)
            await inject(live, port, CELLS[second][0])
            await asyncio.sleep(HURT_S)
            await inject(live, port, CELLS[first][1])
            s = await settled(port, live.session.clock, 30.0)
            for _ in range(2):  # (`sim reset` opens another emulator: its clock is another)
                s, more = await follow_next(port, live.session.clock, s)
                ran += more
                if healthy(s):
                    break
            assert healthy(s), f"{seen(s)} after {ran}"
            # (some refusals are the way on, not a dead end: the off-dwell says how long it wants, and an Enable is where a doubt is judged
            # and where a tripped drive shows)
            on_the_way = ("off-dwell", "turn_doubt", "the machine faulted")
            assert not [x for x in ran if " -> " in x and not any(w in x for w in on_the_way)], (
                f"`next` named a refused command: {ran}"
            )
            doc = await client(port, "move --target home")
            assert doc["ok"], doc

    asyncio.run(run())
