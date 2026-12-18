"""A pytest plugin for tools/migration_proof.py (#1292): which tests spawned sp2-daemon. A mapped Python test proves the new side only by
running the real daemon; naming RtMachine or RtDaemonProcess is the static gate's pre-filter (tools/migration_gate.py), not a proof:
tests/test_espaux.py's AuxRtMachine names RtMachine and stands the daemon in at its RPC.

RtDaemonProcess (host/rtclient/conn.py) is the one spawner of sp2-daemon (RtMachine spawns through it): a construction that returns has
started the process and seen its socket. With SP2_SPAWN_WITNESS set to a path, the plugin writes {node id: spawns} for every test that ran
to it at the end of the session; without it, it does nothing.

What it does not see, both refusals of a test that does run the daemon (never a pass for one that does not): a daemon a module- or
session-scoped fixture spawns counts for the first test whose setup runs it, and a later test sharing it shows 0 (give a mapped test its
own daemon, a function-scoped fixture); and a daemon spawned in another process (a hub subprocess) or after the test's protocol ended.
And what it cannot tell: a spawn is not proof that the asserted path went through that daemon (a test that spawns one and stands in for
it on the path it asserts passes the witness). That stays review's, with the static gate's pre-filter.
"""

from __future__ import annotations

import json
import os
from collections.abc import Generator
from typing import Any

import pytest

ENV = "SP2_SPAWN_WITNESS"
_spawns: dict[str, int] = {}
_current: list[str] = []


def pytest_configure(config: pytest.Config) -> None:
    if not os.environ.get(ENV):
        return
    from host.rtclient import conn

    spawn = conn.RtDaemonProcess.__init__

    def counted(self: Any, *args: Any, **kwargs: Any) -> None:
        spawn(self, *args, **kwargs)
        if _current:
            _spawns[_current[-1]] += 1

    setattr(conn.RtDaemonProcess, "__init__", counted)  # noqa: B010 (a method replaced on the class, not an attribute write the checker can type)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item: pytest.Item) -> Generator[None]:  # (pluggy passes the arguments a hook names)
    _spawns.setdefault(item.nodeid, 0)
    _current.append(item.nodeid)
    try:
        yield
    finally:
        _current.pop()


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    if path := os.environ.get(ENV):
        with open(path, "w") as f:
            json.dump(_spawns, f)
