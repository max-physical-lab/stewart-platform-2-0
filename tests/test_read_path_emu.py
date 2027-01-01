"""Observe vs control (the user, 2026-12-13): anyone reads at any time, only control takes the lease. A read (a verb row's `observe`) is answered
while another page's command holds the command thread; a page's own read still waits behind that page's unfinished command."""

import asyncio
import threading
from types import SimpleNamespace
from typing import Any

from host.client.api import Client
from host.served import realcmd
from hwc.serve.control import reads
from tests.realws import emu_server, run

STATUS = {"type": "cal", "action": "status"}


def test_reads_answer_while_another_pages_command_holds_the_command_thread(monkeypatch):
    held, gate = threading.Event(), threading.Event()

    def hold(live: Any, page: Any, msg: dict) -> None:
        held.set()
        gate.wait(60)

    monkeypatch.setitem(realcmd.REAL_HANDLERS, "fan", hold)

    def read(url: str) -> list:
        with Client(url, who="holder") as a, Client(url, who="reader") as b:
            a.command({"type": "fan", "action": "get"}, until=lambda: True)
            assert held.wait(30), "the command thread never took the blocked command"
            asked = [
                STATUS,
                {"type": "cal", "action": "history"},
                {"type": "runs", "action": "list"},
                {"type": "routines", "action": "list"},
            ]
            got = [b.ask(m, 15.0) for m in asked]  # (each within the 60 s the command thread is held: answered off it)
            assert not gate.is_set()
            return got

    async def body() -> list:
        async with emu_server(scale=1.0) as (c, _hub, _live):
            try:
                return await asyncio.to_thread(read, f"http://127.0.0.1:{c.port}")
            finally:
                gate.set()

    status, history, runs, routines = run(body(), timeout=200)
    assert "rev" in status and isinstance(history, list) and "runs" in runs and "routines" in routines


def test_a_pages_read_waits_behind_its_own_unfinished_command():
    ran_now: list = []
    policy = SimpleNamespace(
        key=lambda m: (m["type"], m.get("action")),
        urgent=frozenset({("power", "stop")}),
        observe=frozenset({(STATUS["type"], STATUS.get("action"))}),
    )
    live = type("Live", (), {"policy": policy, "run_command": lambda self, page, msg: ran_now.append(page)})()
    write, stop, mine = {"type": "cal", "action": "apply"}, {"type": "power", "action": "stop"}, dict(STATUS)
    assert not reads.offload(live, write, 1)
    assert not reads.offload(
        live, stop, 1
    )  # (urgent: it runs ahead of the write, and its end must not free page 1's reads)
    reads.ran(live, 1, stop)
    assert not reads.offload(live, mine, 1), "page 1's read would answer ahead of its own write"
    assert reads.offload(live, dict(STATUS), 2), "another page's read waits for nobody"
    reads.ran(live, 1, write)
    assert not reads.offload(live, dict(STATUS), 1), "page 1 still has a command queued"
    last = dict(STATUS)
    assert not reads.offload(live, last, 1)
    reads.ran(live, 1, last)
    assert reads.offload(live, dict(STATUS), 1)
