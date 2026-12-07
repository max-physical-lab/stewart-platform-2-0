"""The server's guard (host/server.py, hwc.serve.access): every request, the pages' files and the runs too, is this computer's."""

import asyncio

from aiohttp.test_utils import TestClient, TestServer

from host.server import make_app


def test_every_request_is_guarded_the_pages_files_and_runs_too():
    """hwc.serve.access guards the whole app (the static files and /runs/ skipped the check once):
    no session is built for it."""

    async def go():
        async with TestClient(TestServer(make_app())) as c:
            for path in ("/control.html", "/runs/index.json", "/api/inspect", "/ws"):
                r = await c.get(path, headers={"Host": f"rebound.example:{c.port}"})
                assert r.status == 403 and "not this computer" in await r.text()
                r = await c.get(path, headers={"Origin": "http://evil.example"})
                assert r.status == 403 and "origin" in await r.text()
            assert (await c.get("/control.html")).status == 200

    asyncio.run(go())
