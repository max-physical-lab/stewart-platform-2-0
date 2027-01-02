"""host/tools/routetable.py ROUTES and host/server.py make_app agree (refactor C, finding #10): every route the table names for a server's kind is
registered on its app, nothing the table does not name is served under /api/ or /runs/, /api/simulate is every kind's, and
every mount factory is named by the table (no orphan) and every name the table gives has a factory."""

from __future__ import annotations

import asyncio
import dataclasses

import pytest
from aiohttp.test_utils import TestClient, TestServer

from host.session import machsel
from host.tools import routetable
from host import server
from hwc.serve.routes import mount_names


def _registered(app) -> set[str]:
    return {r.canonical for r in app.router.resources()}


def _check(kind: str, app) -> None:
    have = _registered(app)
    table = [r for r in routetable.ROUTES if kind in r.kinds]
    for r in table:
        if r.path.startswith("/runs/"):  # served by the runs folder's gzipped handler (host/server.py STATIC_MOUNTS)
            assert "/runs/{name}" in have, f"{kind}: {r.path} (table) but no /runs mount"
        else:
            assert r.path in have, f"{kind}: {r.path} is in the table but not mounted (mount {r.mount!r})"
    served = {p for p in have if p.startswith("/api/")}
    named = {r.path for r in table}
    assert served <= named, f"{kind}: served but not in the table: {sorted(served - named)}"


def test_the_simulated_server_serves_exactly_its_table():
    app = server.make_app()  # the default machine: the emulated one
    assert "/api/simulate" in _registered(app)
    _check("emu", app)


def test_simulate_is_mounted_for_every_kind():
    assert "simulate" in mount_names(routetable.ROUTES, "emu") and "simulate" in mount_names(
        routetable.ROUTES, "real"
    )  # (the real hub's predicts only: test_real_hub_routes)


def test_every_mount_name_has_a_factory_and_every_factory_is_named():
    named = {r.mount for r in routetable.ROUTES if r.mount}
    factories = set(server.MOUNTS) | set(server.STATIC_MOUNTS)
    assert named == factories, f"table names {sorted(named)}, factories {sorted(factories)}"


@pytest.mark.parametrize("kind", ["emu", "real"])
def test_the_api_serves_each_table_method_and_no_other(kind):
    """The server registers each row's methods (hwc.serve.routes serve_table), so the methods served on /api/ are the table's."""
    app = server.make_app() if kind == "emu" else server.make_app(machine=machsel.parse("real:/dev/null"))
    served = {
        (r.method, r.resource.canonical)
        for r in app.router.routes()
        if r.resource is not None and r.method != "HEAD" and r.resource.canonical.startswith("/api/")
    }
    want = {(m, r.path) for r in routetable.ROUTES if kind in r.kinds and r.path.startswith("/api/") for m in r.methods}
    assert served == want, f"{kind}: served {sorted(served ^ want)} differ from the table"


def test_a_method_the_table_drops_is_not_served(monkeypatch):
    """The table is the one list of methods: dropping POST from /api/place in it must fail the mount, not leave the POST served."""
    dropped = tuple(
        dataclasses.replace(r, methods=("GET",)) if r.path == "/api/place" else r for r in routetable.ROUTES
    )
    monkeypatch.setattr(routetable, "ROUTES", dropped)
    with pytest.raises(RuntimeError, match="place"):
        server.make_app()


def test_mounts_are_each_named_once_in_table_order():
    m = mount_names(routetable.ROUTES, "emu")
    assert len(m) == len(set(m)) and m[0] == "robot"


def test_the_address_alone_opens_the_control_page():
    """One page for a person: a second front page would say the same machine in other words (the monitor page did)."""

    async def go():
        async with TestClient(TestServer(server.make_app())) as c:
            r = await c.get("/", allow_redirects=False)
            assert r.status == 302 and r.headers["Location"] == "/control.html"
            assert (await c.get("/")).status == 200

    asyncio.run(go())
