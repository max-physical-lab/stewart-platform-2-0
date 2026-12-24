"""#1117: the hub judges its own move (the frames' `moved`: done, short or stale), the idle park does not move a machine whose last move was not done,
and the client says the hub's verdict rather than its own."""

import asyncio

from host.client.api import Client
from host.served import realmove
from tests.realws import emu_server, rested, run


def test_a_move_that_ends_on_stale_reads_is_not_done_and_is_not_parked_by_itself(monkeypatch):
    def moves(url: str, live) -> None:
        with Client(url, who="mover") as a:
            a.claim()
            assert a.wait_for(rested(), 60.0)
            a.power("enable")
            home = [float(x) for x in a.hello()["home"]]
            low = [*home[:2], home[2] - 3.0, *home[3:]]

            def go(target) -> dict:
                t = a.frame()["t"]
                return a.finish_move(a.move(target), target, t_cmd=t)

            assert go(low)["outcome"] == "done" and a.frame(fresh=True)["host"]["moved"]["outcome"] == "done"
            assert live.idle.pinned is None
            monkeypatch.setattr(
                realmove, "READ_FRESH", -1.0, raising=False
            )  # (every read is past the limit; the client's own rule still says done)
            assert go(home)["outcome"] == "stale"
            a.wait_for(lambda f: "ended stale" in (f["host"]["park"] or {}).get("why_not", ""), 10.0)
            assert live.idle.pinned.startswith("the last move ended stale")

    async def body() -> None:
        async with emu_server(booted=True) as (c, _hub, live):
            await asyncio.to_thread(moves, f"http://127.0.0.1:{c.port}", live)

    run(body(), timeout=200)
