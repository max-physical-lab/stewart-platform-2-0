"""The real machine's hub runs no simulator in its process (13 §A2, 00-R9): /api/simulate is the sim's alone, and the routes the
real hub serves leave no Simulator behind (it would take the GIL from the 800 Hz tick and the G474's 250 ms silence would fault)."""

import asyncio

from aiohttp.test_utils import TestClient, TestServer

from host import machsel, simulate
from host.server import make_app


def test_real_hub_runs_no_inprocess_simulator():
    app = make_app(machine=machsel.parse("emu"))
    assert not [r for r in app.router.routes() if r.resource is not None and r.resource.canonical == "/api/simulate"]
    assert simulate.SIMULATOR not in app

    async def go():
        async with TestClient(TestServer(app)) as c:
            r = await c.post("/api/place", json={"pose": [0, 0, 0, 0, 0, 0]})
            assert r.status in (200, 400), await r.text()
            r = await c.get("/api/simulate")
            assert r.status != 200  # (the static catch-all: no such file)
        assert simulate.SIMULATOR not in app
    asyncio.run(go())
