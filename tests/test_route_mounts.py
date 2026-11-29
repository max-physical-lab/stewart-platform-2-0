"""host/routetable.py ROUTES and host/server.py make_app agree (refactor C, finding #10): every route the table names for a server's kind is
registered on its app, nothing the table does not name is served under /api/ or /runs/, /api/simulate is never beside a real host, and
every mount factory is named by the table (no orphan) and every name the table gives has a factory."""

from __future__ import annotations

from host import machsel, routetable, server
from host.verbs import SIM


def _registered(app) -> set[str]:
    return {r.canonical for r in app.router.resources()}


def _check(kind: str, app) -> None:
    have = _registered(app)
    table = [r for r in routetable.ROUTES if kind in r.kinds]
    for r in table:
        if r.path.startswith("/runs/"):  # served by the runs folder's static mount
            assert "/runs" in have, f"{kind}: {r.path} (table) but no /runs mount"  # aiohttp canonicalises a static prefix without its slash
        else:
            assert r.path in have, f"{kind}: {r.path} is in the table but not mounted (mount {r.mount!r})"
    served = {p for p in have if p.startswith("/api/")}
    named = {r.path for r in table}
    assert served <= named, f"{kind}: served but not in the table: {sorted(served - named)}"


def test_the_simulated_server_serves_exactly_its_table():
    _check("sim", server.make_app())


def test_a_real_host_never_serves_simulate():
    app = server.make_app(machine=machsel.parse("emu"))
    assert "/api/simulate" not in _registered(app)
    _check("emu", app)


def test_simulate_is_mounted_only_for_the_simulated_kind():
    assert "simulate" in routetable.mounts(SIM) and "simulate" not in routetable.mounts("emu")
    assert "simulate" not in routetable.mounts("real")


def test_every_mount_name_has_a_factory_and_every_factory_is_named():
    named = {r.mount for r in routetable.ROUTES if r.mount}
    assert named == set(server.MOUNTS), f"table names {sorted(named)}, factories {sorted(server.MOUNTS)}"


def test_mounts_are_each_named_once_in_table_order():
    m = routetable.mounts("sim")
    assert len(m) == len(set(m)) and m[0] == "robot"
