"""The live session's timescale ceiling (host/clock.py ceiling, host/live.py rt_max): what this
computer can run at most, which the control page's SIM slider stops at."""

import asyncio
import json

import pytest
from aiohttp.test_utils import TestClient, TestServer

from host.clock import FRAME, MAX_CHUNK, ceiling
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
                    sims.append(m["sim"])
            assert sims[-1]["rtMax"] >= 0.95 * sims[-1]["rt"] > 0  # never below what it runs
            await ws.close()
    asyncio.run(go())
