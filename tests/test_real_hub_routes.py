"""The real machine's hub runs no simulator in its own process (it would take the GIL from the 800 Hz tick and the G474's 250 ms silence would
fault). It serves /api/simulate for `predict` alone, made in a child process of the utility class (host/routines/predict.py), and plays no
scenario; a simulated hub's runs are made in a child too (host/session/simulate.py), never on its own tick's process."""

import asyncio

from aiohttp.test_utils import TestClient, TestServer

from host.base.worker import UTILITY
from host.session import machsel, simulate
from host.server import make_app


def _simulate_routes(app) -> list:
    return [r for r in app.router.routes() if r.resource is not None and r.resource.canonical == "/api/simulate"]


def test_the_real_hub_predicts_in_a_low_child_and_plays_no_scenario():
    app = make_app(machine=machsel.parse("real:/dev/null"))
    sim = app[simulate.SIMULATOR]
    assert _simulate_routes(app) and not sim.plays and sim._qos == UTILITY and sim._idle

    async def go():
        async with TestClient(TestServer(app)) as c:
            assert (await (await c.get("/api/simulate")).json())["scenarios"] == {}
            r = await c.post("/api/simulate", json={"scenario": "sway"})
            assert r.status == 400 and "plays no scenario" in await r.text()
            assert sim._worker is None  # (no child until a prediction is asked for)
            asked = {"gen": "waypoints", "params": {"points": [{"x": 8, "move": 0.5, "dwell": 0.3}]}}
            r = await c.post("/api/simulate", json={"predict": asked})
            assert r.status == 200, await r.text()
            got = await r.json()
            assert got["track_mm"]["max"] > 0 and len(got["segments"]) == 1 and sim._worker is not None  # (made in the child)

    asyncio.run(go())


def test_the_simulated_hub_makes_its_runs_in_a_child():
    app = make_app(machine=machsel.parse("emu"))
    assert _simulate_routes(app)
    sim = app[simulate.SIMULATOR]
    assert sim._make == sim._in_child  # a run is the worker's (host/base/worker.py), not this process's
