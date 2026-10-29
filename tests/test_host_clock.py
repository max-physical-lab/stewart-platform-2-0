"""The live session's timescale ceiling (host/clock.py ceiling, host/live.py rt_max): what this
computer can run at most, which the control page's SIM slider marks (hatched past it)."""

import asyncio
import json

import pytest
from aiohttp.test_utils import TestClient, TestServer

from types import SimpleNamespace

from host.clock import FRAME, MAX_CHUNK, ceiling, rates
from host.server import make_app


def test_the_timescale_ceiling_does_not_depend_on_the_timescale_and_a_live_session_reports_it():
    # 1 s simulated costs 0.4 s to advance; 50 µs per chunk; a frame 1 ms. At 1/64× the chunks are
    # 4 ms × 1/64 of simulated time, at 1× 4 ms: the same machine, the same ceiling.
    slow = ceiling(1.0, 0.4, 50e-6 * 16000, 16000, 1e-3)
    fast = ceiling(1.0, 0.4, 50e-6 * 250, 250, 1e-3)
    c = FRAME / (2 * 0.4)  # a chunk advances what half a frame's wall does: 20.8 ms, under MAX_CHUNK
    # 8.4 ms a chunk, a frame every other: frames take their share of the wall
    assert slow == pytest.approx(fast) == pytest.approx((1 - 1e-3 / FRAME) * c / (50e-6 + c * 0.4))
    # a fast computer: 5 ms chunks, frames take their share of the wall
    assert ceiling(1.0, 0.05, 0.0, 10, 1e-3) == pytest.approx((1 - 1e-3 / FRAME) * MAX_CHUNK / (MAX_CHUNK * 0.05))

    async def go():  # hello says the fastest timescale it takes; frames, the ceiling here
        async with TestClient(TestServer(make_app())) as c:
            ws = await c.ws_connect("/ws")
            hello = json.loads((await ws.receive(timeout=30)).data)
            assert hello["sim"]["kMax"] == 4
            sims = []
            while len(sims) < 60:  # a second of frames: both averages settle
                m = json.loads((await ws.receive(timeout=10)).data)
                if m["type"] == "frame" and m["sim"]["rtMax"] is not None:
                    sims.append({**m["sim"], "rt": m["rt"]})  # rt is a top-level key now
            assert sims[-1]["rtMax"] >= 0.95 * sims[-1]["rt"] > 0  # never below what it runs
            await ws.close()
    asyncio.run(go())


def test_only_a_flat_out_window_lowers_the_ceiling():
    def window(k, sim, wall, adv, rt_max):  # one frame's chunks: sim s in wall s, adv s of it advancing
        live = SimpleNamespace(k=k, rt=0.0, rt_max=rt_max, rt_sim=sim, rt_wall=wall, rt_adv=adv,
                               rt_over=0.0, rt_chunks=4, rt_emit=0.0)
        rates(live)
        return live.rt_max
    # kept up at 1/16×, its chunks costing 4 s per simulated s (E-cores): 0.6 measured flat out stays
    assert window(1 / 16, 1 / 960, 1 / 60, 1 / 240, 0.6) == 0.6
    # kept up and cheap: it runs faster than thought, so the ceiling rises
    assert window(1 / 16, 1 / 960, 1 / 60, 1 / 1920, 0.6) > 0.6
    # flat out (asked 4×, ran 0.3×): the ceiling falls toward what it measures
    assert window(4.0, 0.005, 1 / 60, 1 / 60, 0.6) < 0.6
    assert window(4.0, 0.005, 1 / 60, 1 / 60, None) == pytest.approx(0.3)
