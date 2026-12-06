"""GET /api/hubs (host/tools/hubs.py): the hubs with a page in deploy/endpoints.json, each as its /api/deploy answers; a silent one is down."""

from __future__ import annotations

import asyncio
import json
import socket

from aiohttp import web
from aiohttp.test_utils import TestServer

from host.tools import hubs


def test_the_default_table_path_is_the_one_in_the_repo():
    assert hubs.ENDPOINTS.is_file(), hubs.ENDPOINTS  # host/tools/hubs.py: parent x3 is the repo root (a parent x2 read host/deploy/)


def test_the_table_is_the_sim_and_the_real_hub_and_its_both_view():
    assert [(h["name"], h["url"], h["view"]) for h in hubs.table()] == [
        ("sim", "http://100.118.39.104:8730/control.html", None),
        ("real", "http://100.118.39.104:8731/control.html", None),
        ("both", "http://100.118.39.104:8731/control.html?view=both", "both"),
    ]  # the real machine and its shadow, one console
    assert [h["port"] for h in hubs.table()] == [8730, 8731, 8731] and hubs.siblings(8730) == [8731] and hubs.siblings(8731) == [8730]
    assert hubs.siblings(8710) == [] and hubs.siblings(None) == []  # the dev preview and a scratch port are no hub: no siblings


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_an_answering_hub_says_its_machine_and_a_silent_one_is_down(tmp_path):
    async def deploy(_r):
        return web.json_response({"machine": {"kind": "emu", "device": None}, "power": {"state": "off"}, "sha": "abc", "uptime_s": 3})

    async def go():
        app = web.Application()
        app.router.add_get("/api/deploy", deploy)
        async with TestServer(app, host="127.0.0.1") as srv:
            ep = {
                "hosts": {"me": {"ip": "127.0.0.1"}},
                "services": {
                    "sim": {"host": "me", "port": _free_port(), "page": "/control.html"},
                    "real": {"host": "me", "port": srv.port, "page": "/control.html"},
                    "camd": {"host": "me", "port": 1},
                },
            }
            p = tmp_path / "endpoints.json"
            p.write_text(json.dumps(ep))
            return await hubs.hubs(f"127.0.0.1:{srv.port}", p)

    d = asyncio.run(go())
    sim, real = d["hubs"]
    assert (sim["name"], sim["up"], sim["self"]) == ("sim", False, False)
    assert (real["up"], real["self"], real["kind"], real["power"]) == (True, True, "emu", "off")
