"""host/base/stallwatch.py: a call that blocks the hub's event loop with the interpreter let go is reported with where it was held
(LoopWatch, #807). StallWatch, the Python runner's hub process/thread stall watch, is retired (#1729): the daemon reports its own
process gaps and link/TARGET silences (rtcore link_watch.rs tests; tests/test_rtclient_health.py for the host-side logging), and the
drive gate's stall hold reads the daemon's jitter (tests/test_drive_gate.py). Also kept here: the stallctx Snapshot test for
the picture those daemon stall reports ask for (host/rtclient/machine.py)."""

import asyncio
import time


from host.base.stallctx import Snapshot
from host.base.stallwatch import LoopWatch


def _until(pred, secs: float = 20.0) -> None:
    """Wait (secs at most) until pred() holds: a report comes from another thread, after the fact."""
    end = time.monotonic() + secs
    while not pred() and time.monotonic() < end:
        time.sleep(0.02)


def test_the_hub_stall_watch_stays_retired():
    """#1729 tombstone: StallWatch (the Python runner's hub stall watch, deleted with that runner in #1303) must not come back beside
    LoopWatch. The daemon reports its own process gaps and link/TARGET silences (link_watch.rs, host/rtclient/machine.py); a hub watch
    starting again is a new decision, not a quiet re-add. Covered live by LoopWatch below and the daemon tests named in the commit."""
    from host.base import stallwatch

    assert not hasattr(stallwatch, "StallWatch")


def test_a_held_event_loop_is_reported_with_where_it_was_held_and_an_idle_one_is_not():
    """#807: a call that blocks the loop with the interpreter let go (time.sleep here) is reported with where it was held."""
    seen: list = []

    def blocking_call():
        time.sleep(0.6)

    async def go():
        task = asyncio.create_task(LoopWatch(lambda **f: seen.append(f), beat=0.02, stall_s=0.3).run())
        await asyncio.sleep(0.5)
        assert not seen
        blocking_call()
        await asyncio.sleep(0.2)
        task.cancel()

    asyncio.run(go())
    assert len(seen) == 1 and seen[0]["ms"] >= 500 and any("blocking_call" in row for row in seen[0]["stack"])


def test_a_snapshot_says_our_threads_the_busiest_processes_and_the_pager_once_in_a_while():
    got: list[dict] = []
    s = Snapshot(lambda **kw: got.append(kw))
    s.take("target")
    s.take("process")  # (within EVERY_S: the same picture)
    _until(lambda: got, 10)
    time.sleep(0.2)
    assert len(got) == 1 and got[0]["context"] == "target", got
    assert all(len(got[0][k]) > 1 for k in ("threads", "processes", "vm")), got
