"""A fault under a running script ends the script (#870): the `run` command that started it returns and says why, and the lease is free for the
way back. A script's progress stands still while the drives are not on, so without that it never ended.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys

import pytest

from tests.realws import emu_server
from tests.test_fault_matrix_emu import CELLS, client, follow_next, healthy, inject, seen, settled, status

pytestmark = pytest.mark.slow

ENDS_S = 30.0  # wall s for `run` to return once the fault is in


async def a_running_routine(port: int) -> subprocess.Popen[str]:
    """`run --routine long-sweep` (compiled and saved first), returned once the host reports the script."""
    for command in ("move --target home", 'routines compile sweep --params {"secs":90}'):
        doc = await client(port, command)
        assert doc["ok"], (command, doc["error"])
    saved = await client(port, f"routines save long-sweep --compiled {doc['result']['id']}")
    assert saved["ok"] or "is taken" in saved["error"]["message"], saved  # (the state dir outlives a run)
    argv = [sys.executable, "-m", "host.client", "--hub", f"emu:{port}", "run", "--routine", "long-sweep", "--full"]
    run = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    for _ in range(120):
        if (at := await status(port)).get("script"):
            return run
        assert run.poll() is None, run.communicate()[0][-800:]
        await asyncio.sleep(0.5)
    run.kill()
    raise AssertionError(f"the script never started: {at}")


async def its_end(port: int, run: subprocess.Popen[str]) -> dict:
    """The document `run` ends with, within ENDS_S."""
    try:
        out, _ = await asyncio.to_thread(run.communicate, None, ENDS_S)
    except subprocess.TimeoutExpired:
        raise AssertionError(f"`run` has not returned {ENDS_S:g} s after the fault: {await status(port)}") from None
    finally:
        if run.poll() is None:
            run.kill()
            run.wait()
    return json.loads(out.strip().splitlines()[-1])


@pytest.mark.parametrize("cell", ("trip", "lose_enable"))
def test_a_fault_ends_the_run_and_frees_the_lease(cell: str) -> None:
    async def scenario() -> None:
        async with emu_server(scale=1.0) as (c, _hub, live):
            port = c.port
            assert port is not None
            clock = live.session.clock
            ready = await settled(port, clock, 60.0, lambda s: "power enable" in s["next"])
            s, ran = await follow_next(port, clock, ready)
            assert healthy(s), f"the fed machine did not come on: {seen(s)} after {ran}"
            run = await a_running_routine(port)
            await inject(live, port, CELLS[cell][0])
            doc = await its_end(port, run)
            assert not doc["ok"] and "the run ended" in doc["error"]["message"], doc
            after = await status(port)
            assert "script" not in after and "lease" not in after, after
            s, ran = await follow_next(port, clock, after)
            assert healthy(s), f"{seen(s)} after {ran}"
            assert not [x for x in ran if " -> " in x], f"`next` named a refused command: {ran}"

    asyncio.run(scenario())
