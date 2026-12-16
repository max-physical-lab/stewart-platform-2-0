"""hw-console's browser modules reach the pages through this server's own app (host/server.py make_app): /hwc/ is mounted behind
the access guard (hwc.serve.access), so an allowed request gets the module and a refused one (a rebound name, another site's
page) does not. The pages' importmap entry "hwc/" lands here; a pin that moves the module tree or breaks the mount fails this
before a page does."""

import asyncio

from aiohttp.test_utils import TestClient, TestServer

from host.server import make_app

SELECTED_BY = ("hwc-dependency",)  # a new hwc pin reaches this


def test_hwc_modules_are_served_through_the_guard():
    async def go():
        async with TestClient(TestServer(make_app())) as c:
            r = await c.get("/hwc/shared/viewer.js")
            assert r.status == 200 and r.headers["Cache-Control"] == "no-cache" and b"export" in await r.read()
            assert (await c.get("/hwc/look/tokens.css")).status == 200
            assert (await c.get("/hwc/shared/nothing.js")).status == 404
            r = await c.get(
                "/hwc/shared/viewer.js", headers={"Host": f"rebound.example:{c.port}"}
            )  # a DNS-rebound page
            assert r.status == 403 and "not this computer" in await r.text()
            r = await c.get("/hwc/shared/viewer.js", headers={"Origin": "http://evil.example"})  # another site's page
            assert r.status == 403 and "origin" in await r.text()

    asyncio.run(go())
