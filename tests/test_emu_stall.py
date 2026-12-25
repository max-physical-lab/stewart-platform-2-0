"""A stopped emulator (SIGSTOP on its process, the real machine's link unchanged): a short stop is latency, not a loss; a stop past EMU_HANG
loses the link, and the hub reconnects once the emulator runs again. Meanwhile the link clock holds the hub's time (host/base/clock.py Clock)
so the host's budgets are not spent by the emulator's pace. Link seconds on the hub and the emulator's wall seconds are both the test's."""

import asyncio
import fcntl
import math
import os
import signal
import time

import pytest

from host.base.clock import EMU_HANG, HOLD_MAX
from host.base.fwcfg import const
from host.link.wire import QOK_ALL
from host.served.emurate import RateGovernor
from tests import built, realws
from tests.emufix import booted_session
from tests.realws import enable_at_rest


@pytest.fixture
def booted():
    s = booted_session()
    yield s
    s.close()


def _enabled(s) -> None:
    enable_at_rest(s)
    assert s.wait("on", 30), s.status()


def test_a_short_stop_of_the_emulator_is_latency_not_a_loss(booted):
    s = booted
    _enabled(s)
    pid = s.emulator.proc.pid
    for seconds in (0.5, 2.0):  # wall s: both under EMU_HANG
        os.kill(pid, signal.SIGSTOP)
        time.sleep(seconds)
        os.kill(pid, signal.SIGCONT)
        s.clock.sleep(1.0)  # link s: the emulator catches up, the link time moves on again
    lost = [(e["t"], e.get("why")) for e in s.machine.log.events("lost")]
    assert s.machine.stats["losses"] == 0 and s.status().fault is None and s.status().state == "on", lost
    s.drive_power("stop")  # the emulator takes the host's commands again
    assert s.wait("stopped", 30), s.status()


async def _stall(s, expired: bool) -> float:
    clock, pid = s.clock, s.emulator.proc.pid
    try:
        # A writer stopped inside its lock would block the hub's clock rebases too.
        with open(clock.path, "rb") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            os.kill(pid, signal.SIGSTOP)
            os.waitpid(pid, os.WUNTRACED)
        start = clock.now()
        if expired:
            await realws.until(lambda: clock.world_behind() >= HOLD_MAX + 0.23, HOLD_MAX + 5)
        else:
            await asyncio.sleep(0.24)
        gap = clock.now() - start
    finally:
        os.kill(pid, signal.SIGCONT)
    await realws.until(lambda: clock.world_behind() < HOLD_MAX)
    return gap


def _full_speed(live):
    next(x for x in live.companions if isinstance(x, RateGovernor)).stop()
    live.session.clock.set_scale(1.0)


def _lag(start, snap):
    return (snap.link_s - start.link_s) - (snap.board_now_s - start.board_now_s)


@pytest.mark.parametrize("expired", [False, True], ids=["held", "skipped"])
def test_off_drives_still_read_and_enable_after_a_stall(expired, tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))

    async def go():
        async with realws.emu_server() as (c, hub, live):
            ws, _ = await realws.claimed_ws(c, hub)
            s = live.session
            _full_speed(live)
            assert (await realws.frame_where(ws, realws.rested()))["board"]["state"] == "off"
            latest = s.machine.client.latest_telemetry
            start = latest()
            assert start.link_up and start.qok == QOK_ALL
            gaps = []
            for _ in range(5):  # about 1.2 s in gaps below the 400 ms STATUS silence limit
                gaps.append(await _stall(s, expired))
                await asyncio.to_thread(s.clock.sleep, 0.2)
            assert all((gap >= const("READ_FRESH")) == expired for gap in gaps), gaps
            resume = s.clock.now()
            samples = []
            last = start
            for seconds in (0.5, 3.0):
                await realws.until(lambda: s.clock.now() > resume + seconds, 60)
                since = time.perf_counter()
                frame = await realws.frame_where(ws, lambda m: realws.fresh(m, since))
                snap = latest()
                assert snap.link_up and snap.board_state == "off"
                assert all(map(math.isfinite, snap.q_read + snap.t_read))
                assert min(snap.t_read) > last.board_now_s
                last = snap
                samples.append((frame["board"]["state"], frame["power_can"]["enable"], snap.qok, _lag(start, snap)))
                print(expired, seconds, s.clock.scale, sum(gaps), snap.link_up, min(snap.t_read), samples[-1])
            assert s.machine.stats["losses"] == 0
            assert all(
                (state, why, qok) == ("off", None, QOK_ALL) and abs(lag) < const("READ_FRESH")
                for state, why, qok, lag in samples
            ), samples
            await realws.enable_on(ws, live)

    realws.run(go())


def test_a_balance_ends_braked_after_the_emulator_skips_time(tmp_path, monkeypatch):
    built.ball_lag_path()
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))

    async def go():
        async with realws.emu_server(booted=True, camera="emu") as (c, hub, live):
            ws, _ = await realws.claimed_ws(c, hub)
            s = live.session
            await realws.enable_on(ws, live, 60)
            await realws.until(lambda: s.report()["camera"]["state"] == "live", 60)
            await ws.send_json({"type": "mode", "mode": "balance", "secs": 60})
            await realws.frame_where(ws, lambda m: m["mode"] == "balance", 120)
            _full_speed(live)
            latest = s.machine.client.latest_telemetry
            start = latest()
            assert await _stall(s, True) >= const("READ_FRESH")
            trial = await realws.next_msg(ws, "trial", 60)
            assert not trial["ok"] and trial["ended"] != "done", trial
            await realws.until(lambda: s.status().state == "stopped" and s.machine.lost is None, 60, s.status)
            print(
                trial["ended"], s.machine.stats["losses"], s.status().state, s.report()["mode"], _lag(start, latest())
            )
            assert s.machine.stats["losses"] >= 1 and s.machine.stats["reconnects"] >= 1
            assert s.status().fault is None and s.report()["mode"] == "idle"
            assert set(s.status().drives) == {"on"} and abs(_lag(start, latest())) < const("READ_FRESH")

    realws.run(go(), 240)


def test_a_stop_past_emu_hang_loses_the_link_within_a_bound_and_the_hub_reconnects(booted):
    s = booted
    _enabled(s)
    pid = s.emulator.proc.pid
    t0 = time.monotonic()
    os.kill(pid, signal.SIGSTOP)
    try:
        end = t0 + EMU_HANG + 20
        while s.machine.stats["losses"] == 0 and time.monotonic() < end:
            time.sleep(0.05)
        lost_after = time.monotonic() - t0
    finally:
        os.kill(pid, signal.SIGCONT)
    loaded = time.monotonic()
    while time.monotonic() - loaded < 4.0:  # a loaded machine from here on: the emulator runs a twentieth of the time
        os.kill(pid, signal.SIGSTOP)
        time.sleep(0.095)
        os.kill(pid, signal.SIGCONT)
        time.sleep(0.005)
    # caught up with the link at least once since: the stop's time is not simulated, repaid at this pace it never would be (#930)
    assert s.clock.world_behind() < time.monotonic() - loaded
    assert s.machine.stats["losses"] >= 1, s.status()
    # the last world publish was just before the stop: the loss comes EMU_HANG of wall time after it, the watch's own tick on top
    assert EMU_HANG - 1.0 <= lost_after <= EMU_HANG + 3.0, lost_after
    assert s.wait("stopped", 60), s.status()  # the stop the loss wrote reaches the emulator once it runs again
    assert s.status().fault is None and s.machine.stats["reconnects"] >= 1
