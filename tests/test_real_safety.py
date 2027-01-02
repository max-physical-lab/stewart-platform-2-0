"""What keeps the real machine safe in its served session (host/served/reallive.py), through the ws and the lease, on the emulated G474
(no serial device is opened): Stop is never queued behind a slow command, a command that blows up is a refusal and not a dead
thread, a command waiting behind a slow one is checked against the lease again when it runs, a thread that dies ends the session
at once (drives told stop), and frames that keep failing do. The faults are injected at the machine and the frame function (the
hardware's side), the checks are what the pages see."""

import asyncio
import json
import threading
import time

import pytest

from host.calrun.consistency import CAMERA
from host.served import realframe
from hwc.serve.machine.modes import Follow, Hold
from hwc.serve.machine.live import FRAME_FAILS

from tests.realws import SlowEnable, cold_stop_answered, emu_server, frame_where, next_msg, run, until


def ticking(live) -> bool:
    t = live.session.runner.thread
    return t is not None and t.is_alive()


async def _claimed(c, hub):
    ws = await c.ws_connect("/ws")
    me = (await next_msg(ws, "hello"))["you"]
    await ws.send_str(json.dumps({"type": "claim"}))
    await until(lambda: hub.lease.holder == me)
    return ws, me


def test_stop_does_not_wait_behind_an_enable_that_waits_for_its_reply():
    async def go():
        async with emu_server() as (c, hub, live):
            a, me = await _claimed(c, hub)
            enable = SlowEnable(live.session.machine, secs=5.0)  # long: the order, not a clock, is what is checked
            await a.send_str(json.dumps({"type": "power", "action": "enable"}))
            await until(lambda: enable.entered)  # the command thread is inside it now
            since = len(enable.stops())
            await a.send_str(json.dumps({"type": "power", "action": "stop", "ask": 1}))
            # The enqueue completes while Enable is still waiting; the page receives the board's own answer below.
            await until(lambda: "stop" in enable.answered)
            # order, not speed: the stop was answered while the enable is still inside its wait. Queued behind it, the stop would
            # be answered only after the enable had exited.
            assert not enable.exited.is_set()
            assert enable.calls[:2] == ["enable", "stop"]
            await cold_stop_answered(a, enable, since, ask=1)
            enable.release.set()  # the enable goes on now, not after its 5 s
            await a.close()

    run(go())


def test_a_command_that_blows_up_is_refused_and_stop_and_the_hold_still_work():
    async def go():
        async with emu_server() as (c, hub, live):
            a, me = await _claimed(c, hub)
            power = SlowEnable(live.session.machine, boom=KeyError("boom"))
            await a.send_str(json.dumps({"type": "power", "action": "enable"}))
            r = await next_msg(a, "refused", has="KeyError")
            assert r["re"] == "power" and r["to"] == me
            assert all(t.is_alive() for t in live.threads) and not live.fatal
            since = len(power.stops())
            await a.send_str(json.dumps({"type": "power", "action": "stop", "ask": 1}))  # Stop still goes
            await cold_stop_answered(a, power, since, ask=1)
            live.consistency.look(CAMERA, True)  # a fresh rest check precedes installing the Follow mode
            live.drive(me, Follow(lambda t: live.session.host.setpoint))
            await a.close()  # and the leader leaving still ends in a Hold
            await until(lambda: isinstance(live.session.host.mode, Hold) and live.started_by is None)
            assert all(t.is_alive() for t in live.threads)

    run(go())


def test_a_queued_command_is_checked_against_the_lease_when_it_runs():
    async def go():
        async with emu_server() as (c, hub, live):
            a, me = await _claimed(c, hub)
            enable = SlowEnable(live.session.machine, secs=1.0)
            await a.send_str(json.dumps({"type": "power", "action": "enable"}))
            await until(lambda: enable.entered)
            await a.send_str(json.dumps({"type": "mode", "mode": "idle"}))  # waits behind the enable: A leads now
            await asyncio.sleep(0.2)
            hub.lease.last -= 6.0  # A is silent past the lease, B takes the machine
            b = await c.ws_connect("/ws")
            you = (await next_msg(b, "hello"))["you"]
            await b.send_str(json.dumps({"type": "claim"}))
            await until(lambda: hub.lease.holder == you)
            r = await next_msg(a, "refused", re="mode")  # it runs after the enable's second: A no longer leads
            assert "no longer leads" in r["message"]
            await a.close()
            await b.close()

    run(go())


def test_a_thread_that_dies_ends_the_session_at_once_with_the_drives_told_stop():
    async def go():
        async with emu_server() as (c, hub, live):
            ws = await c.ws_connect("/ws")
            await next_msg(ws, "hello")

            def boom():
                raise RuntimeError("the inbox broke")

            live.inbox.empty = (
                boom  # the command thread's loop, outside a command: nothing catches it there but the guard
            )
            live.wake()
            e = await next_msg(ws, "error", fatal=True)
            assert "command thread died" in e["message"] and "RuntimeError" in e["message"]
            await until(
                lambda: live.closed and not live.thread.is_alive() and not ticking(live)
            )  # closed now, not at the next page
            assert live.fatal and not ticking(live)
            with pytest.raises(
                RuntimeError, match="host died"
            ):  # a page joining now is told so (the hub answers it fatally), not given a hello and silence
                live.hello()
            await ws.close()

    run(go())


def test_frames_that_keep_failing_end_the_session_at_once(monkeypatch):
    async def go():
        async with emu_server() as (c, hub, live):
            ws = await c.ws_connect("/ws")
            await next_msg(ws, "hello")

            def boom(_live):
                raise ValueError("no frame")

            monkeypatch.setattr(realframe, "frame", boom)
            e = await next_msg(ws, "error", fatal=True, timeout=10)
            assert "frames fail" in e["message"] and FRAME_FAILS == 12
            await until(lambda: live.closed)
            await ws.close()

    run(go())


def test_a_stop_with_the_drives_off_still_leaves_the_host_holding():
    async def go():
        async with emu_server() as (c, hub, live):
            a, me = await _claimed(c, hub)
            live.consistency.look(CAMERA, True)
            live.drive(me, Follow(lambda t: live.session.host.setpoint))
            assert not isinstance(live.session.host.mode, Hold)
            power = SlowEnable(live.session.machine)  # a pass-through: it records how the Stop's call ended
            since = len(power.stops())
            await a.send_str(json.dumps({"type": "power", "action": "stop", "ask": 1}))
            await cold_stop_answered(a, power, since, ask=1)
            await until(lambda: isinstance(live.session.host.mode, Hold) and live.started_by is None)
            await a.close()

    run(go())


def test_a_stop_is_not_overtaken_by_an_enable_taken_off_the_queue_before_it():
    async def go():
        async with emu_server() as (c, hub, live):
            a, me = await _claimed(c, hub)
            enable = SlowEnable(
                live.session.machine, secs=0.8
            )  # taken off the queue, not yet written, when the Stop comes
            await a.send_str(json.dumps({"type": "power", "action": "enable"}))
            await until(lambda: enable.entered)
            await a.send_str(json.dumps({"type": "power", "action": "stop"}))
            await until(
                lambda: len(enable.calls) == 3, 5
            )  # the Enable, the Stop, and the Stop said again once the Enable is past it
            await asyncio.sleep(0.3)
            assert enable.calls == ["enable", "stop", "stop"] and isinstance(live.session.host.mode, Hold)
            await a.close()

    run(go())


def test_a_stop_that_waits_for_the_one_in_flight_still_gets_its_answer():
    async def go():
        async with emu_server() as (c, hub, live):
            a, me = await _claimed(c, hub)
            others = []
            for _ in range(2):
                w = await c.ws_connect("/ws")
                await next_msg(w, "hello")
                others.append(w)
            stop = SlowEnable(live.session.machine, secs=0.4, slow="stop")
            since = len(stop.stops())
            await a.send_str(json.dumps({"type": "power", "action": "stop", "ask": 1}))
            await until(lambda: stop.entered)
            for ask, w in enumerate(others, start=2):  # both wait for the next run: one send for the two
                await w.send_str(json.dumps({"type": "power", "action": "stop", "ask": ask}))
            # each has its answer (a page is never left waiting): the one in flight is answered first, the one for the two after it
            await cold_stop_answered(a, stop, since, ask=1)
            for ask, w in enumerate(others, start=2):
                await cold_stop_answered(w, stop, since + 1, ask=ask)
            await until(
                lambda: stop.answered == ["stop", "stop"]
            )  # both sends answered: the one in flight and the one for the two
            assert stop.calls == ["stop", "stop"]
            for w in (a, *others):
                await w.close()

    run(go())


def test_a_burst_of_stops_is_one_thread_and_two_sends_at_most():
    async def go():
        async with emu_server() as (c, hub, live):
            a, me = await _claimed(c, hub)
            stop = SlowEnable(live.session.machine, secs=0.4, slow="stop")  # every Stop waits for its reply
            peak = 0
            for _ in range(40):
                await a.send_str(json.dumps({"type": "power", "action": "stop"}))
                peak = max(peak, sum(t.name == "real-stop" for t in threading.enumerate()))
            await asyncio.sleep(1.6)
            assert peak <= 1 and 1 <= stop.calls.count("stop") <= 3, (peak, stop.calls)
            await until(lambda: not any(t.name == "real-stop" for t in threading.enumerate()), 5)
            await a.close()

    run(go())


def test_a_frame_made_past_its_slot_is_counted_and_told_not_made_up(monkeypatch):
    real, period = realframe.frame, 1 / realframe.FRAME_HZ
    calls = {"n": 0}

    def slow(live):
        calls["n"] += 1
        if calls["n"] <= 3:
            time.sleep(3 * period)  # three frames each a few periods long: their slots have passed when they are made
        return real(live)

    monkeypatch.setattr(realframe, "frame", slow)

    async def go():
        async with emu_server() as (c, hub, live):
            ws = await c.ws_connect("/ws")
            await next_msg(ws, "hello")
            await until(lambda: live.late_frames >= 2, 20)
            f = await frame_where(
                ws, lambda m: m["host"]["late_frames"] >= 2, 20
            )  # (the frames queued meanwhile are from before: realws.frame_where)
            assert isinstance(f["host"]["late_frames"], int)
            await ws.close()

    run(go())
