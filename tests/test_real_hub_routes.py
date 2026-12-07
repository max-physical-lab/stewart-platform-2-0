"""The real machine's hub runs no simulator: /api/simulate is the simulated hub's alone, and the routes the real hub
serves leave no Simulator behind (it would take the GIL from the 800 Hz tick and the G474's 250 ms silence would fault). The simulated
hub's runs are made in a child process (host/session/simulate.py), never on its own tick's process either."""

import asyncio

from aiohttp.test_utils import TestClient, TestServer

from host.session import machsel, simulate
from host.server import make_app


def _simulate_routes(app) -> list:
    return [r for r in app.router.routes() if r.resource is not None and r.resource.canonical == "/api/simulate"]


def test_real_hub_runs_no_simulator():
    app = make_app(machine=machsel.parse("real:/dev/null"))
    assert not _simulate_routes(app) and simulate.SIMULATOR not in app

    async def go():
        async with TestClient(TestServer(app)) as c:
            r = await c.post("/api/place", json={"pose": [0, 0, 0, 0, 0, 0]})
            assert r.status in (200, 400), await r.text()
            r = await c.get("/api/simulate")
            assert r.status != 200  # (the static catch-all: no such file)
        assert simulate.SIMULATOR not in app

    asyncio.run(go())


def test_the_simulated_hub_makes_its_runs_in_a_child():
    app = make_app(machine=machsel.parse("emu"))
    assert _simulate_routes(app)
    sim = app[simulate.SIMULATOR]
    assert sim._make == sim._in_child  # a run is the worker's (host/base/worker.py), not this process's
