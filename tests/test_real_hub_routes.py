"""The real machine's hub runs no simulator in its own process (it would take the GIL from the 800 Hz tick and the G474's 250 ms silence would
fault). It serves /api/simulate's `predict` from a child process of the utility class (host/routines/predict.py)."""

import asyncio

from aiohttp.test_utils import TestClient, TestServer

from host.base.worker import UTILITY
from host.session import machsel, simulate
from host.server import make_app


def _simulate_routes(app) -> list:
    return [r for r in app.router.routes() if r.resource is not None and r.resource.canonical == "/api/simulate"]


def test_the_real_hub_predicts_in_a_low_child():
    app = make_app(machine=machsel.parse("real:/dev/null"))
    sim = app[simulate.SIMULATOR]
    assert _simulate_routes(app) and sim.qos == UTILITY and sim.idle

    async def go():
        async with TestClient(TestServer(app)) as c:
            r = await c.post(
                "/api/simulate", json={"scenario": "sway"}
            )  # (an agent page from before the playback went)
            assert r.status == 400 and "predict" in await r.text()
            assert not sim.has_child  # (no child until a prediction is asked for)
            asked = {"gen": "waypoints", "params": {"points": [{"x": 8, "move": 0.5, "dwell": 0.3}]}}
            r = await c.post("/api/simulate", json={"predict": asked})
            assert r.status == 200, await r.text()
            got = await r.json()
            assert got["track_mm"]["max"] > 0 and len(got["segments"]) == 1 and sim.has_child  # (made in the child)

    asyncio.run(go())
